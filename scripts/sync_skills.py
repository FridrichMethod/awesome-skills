#!/usr/bin/env python3
"""Sync skills from upstream repos into ./skills/.

Run from the repo root. Clones each upstream shallow, finds every SKILL.md,
de-duplicates nested skill dirs, and copies the skill roots into ./skills/
with content-based deduplication and explicit, source-qualified variants on
frontmatter name conflicts. library_sources.json records the revision that
provided each packaged tree. Unregistered skills stop the sync for review.

Filters out:
- .git/, __pycache__/, *.pyc, node_modules/, .DS_Store
- .gitattributes (prevents LFS issues on push)
- Files >40 MB (GitHub warns >50 MB; stay under threshold)
- Bundled vector DBs and dataset blobs (**/repo/src/db/, **/repo/dataset/)
- Anything referenced by an upstream .gitattributes as Git LFS
"""

from __future__ import annotations

import argparse
import copy
import functools
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from collections.abc import Callable
from itertools import groupby
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DEST = REPO_ROOT / "skills"
LIBRARY_SOURCES_PATH = REPO_ROOT / "library_sources.json"
LIBRARY_INDEX_PATH = REPO_ROOT / "library_index.json"
CATALOG = Path("docs/catalog.md")
# Codex copies use the directory ID as their name.
ID_MAX = 64
# Codex parses YAML as libyaml does, which refuses some of what PyYAML's own scanner reads: an emoji
# escaped as two surrogates (as JSON tools write it), or a tab that starts a block scalar's text. Run
# safe_load first: it stops at deep nesting, where an older libyaml overflows the stack.
STRICT_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

# Codex skill loader caps `description` at 1024 chars and rejects any
# top-level frontmatter value containing an unquoted mid-line `: ` (which
# YAML reads as a mapping). Both `sanitize_skill_frontmatter` and the
# `--sanitize-only` CLI mode enforce these constraints.
DESCRIPTION_MAX = 1024
DESCRIPTION_TRIM_TARGET = 1020  # leave room for "..." if we have to add it
_FIELD_LINE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*): (.+)$")
_YAML_PROBLEM_PREFIXES = ("{", "[", "!", "&", "*", ">", "|", "%", "@", "`")
# A `description` block that opens with a quoted folded/literal indicator
# (e.g. `description: ">"`, `description: ">-"`, `description: "|"`) is a
# common upstream typo: the author meant the YAML scalar style indicator,
# but the quotes turn the marker into the literal value and the body lines
# below become a nested mapping. We collapse those into one quoted scalar.
# Valid unquoted block scalars with these headers are collapsed the same way,
# and that output should stay byte-for-byte what it has been: library_sources.json
# pins every sanitized tree's digest, so any change to the sanitized form of an
# upstream skill replaces its copies at the next sync. A multi-line result keeps its raw
# line breaks; `_indent_flow_lines` then indents its continuation lines, which
# Claude Code requires and YAML folding ignores.
_FOLDED_SCALAR_MARKERS = {">", ">-", ">+", "|", "|-", "|+"}
# Characters a double-quoted YAML scalar must not hold raw: those YAML forbids,
# a carriage return, and the line breaks only YAML 1.1 (PyYAML) folds. Tabs and
# line feeds stay raw.
_DQ_ESCAPE = re.compile("[^\t\n\x20-\x7e\xa0-\u2027\u202a-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_DQ_NAMED_ESCAPES = {"\0": "\\0", "\r": "\\r", "\x1b": "\\e", "\x85": "\\N", "\u2028": "\\L", "\u2029": "\\P"}

# (url, local_name, description). Order only determines which new variant gets
# the plain directory ID; no source wins a frontmatter name conflict.
UPSTREAMS = [
    # --- bio / scientific / medical libraries (volume baseline) ---
    ("https://github.com/K-Dense-AI/scientific-agent-skills.git", "kdense-sci", "K-Dense scientific agent skills"),
    ("https://github.com/K-Dense-AI/claude-scientific-writer.git", "kdense-writer", "K-Dense scientific-writer"),
    ("https://github.com/jamditis/claude-skills-journalism.git", "journalism", "Journalism / academia"),
    # --- specialized bio / academic curations ---
    ("https://github.com/lishix520/academic-paper-skills.git", "lishix-paper", "lishix academic-paper"),
    ("https://github.com/Imbad0202/academic-research-skills.git", "imbad-academic", "Imbad academic-research"),
    ("https://github.com/Yuan1z0825/nature-skills.git", "nature-skills", "Nature journal writing and figures"),
    (
        "https://github.com/AIScientists-Dev/academic-humanizer.git",
        "academic-humanizer",
        "Academic-humanizer — clarify & de-AI academic prose and grant proposals",
    ),
    (
        "https://github.com/google-deepmind/science-skills.git",
        "gdm-science",
        "Google DeepMind Science Skills — genomics, structural bio, cheminformatics, literature DBs",
    ),
    ("https://github.com/adaptyvbio/protein-design-skills.git", "adaptyv-protein", "Adaptyv protein design"),
    # --- general-purpose dev/productivity collections ---
    ("https://github.com/wshobson/agents.git", "wshobson-agents", "wshobson development skills"),
    (
        "https://github.com/anthropics/claude-plugins-official.git",
        "anthropics-plugins",
        "Anthropic official plugins",
    ),
    # --- foundational / official collections ---
    (
        "https://github.com/multica-ai/andrej-karpathy-skills.git",
        "karpathy-skills",
        "Andrej Karpathy CLAUDE.md skill",
    ),
    ("https://github.com/anthropics/skills.git", "anthropics-skills", "Anthropic official skills"),
    ("https://github.com/obra/superpowers.git", "obra-superpowers", "Superpowers methodology framework"),
    ("https://github.com/Orchestra-Research/AI-Research-SKILLs.git", "orchestra", "ML training and diagnostics"),
    ("https://github.com/affaan-m/ECC.git", "ecc", "Data pipeline performance and reconciliation"),
    # Standalone skills, each imported from the exact path below.
    ("https://github.com/blader/humanizer.git", "humanizer", "English prose editing"),
    ("https://github.com/op7418/Humanizer-zh.git", "humanizer-zh", "Chinese prose editing"),
    ("https://github.com/Master-cai/Research-Paper-Writing-Skills.git", "paper-writing", "Research paper writing"),
    ("https://github.com/Haojae/scipilot-figure-skill.git", "scipilot", "Scientific data visualization"),
    ("https://github.com/Agents365-ai/drawio-skill.git", "drawio", "Editable draw.io diagrams"),
    ("https://github.com/917Dhj/DeepPaperNote.git", "deeppapernote", "Single-paper reading notes"),
    ("https://github.com/zarazhangrui/frontend-slides.git", "frontend-slides", "HTML presentations"),
    ("https://github.com/anthropics/knowledge-work-plugins.git", "anthropic-research", "Scientific problem selection"),
]

# Match upstream paths, never an ambiguous frontmatter name or basename.
EXCLUDE = {
    "anthropics-skills": {"template"},
    "anthropics-plugins": {
        "plugins/example-plugin/skills/example-command",
        "plugins/example-plugin/skills/example-skill",
        # These need scripts, contracts or agents from their plugin root, which a copied skill lacks.
        "plugins/claude-for-manufacturing/skills/breakdown-diagnosis",
        "plugins/claude-for-manufacturing/skills/breakdown-to-next-report",
        "plugins/claude-for-manufacturing/skills/custom-connector",
        "plugins/claude-for-manufacturing/skills/customer-inquiry-intake",
        "plugins/claude-for-manufacturing/skills/daily-production-report",
        "plugins/claude-for-manufacturing/skills/data-consolidate",
        "plugins/claude-for-manufacturing/skills/design-space-explore",
        "plugins/claude-for-manufacturing/skills/inspection-to-capa",
        "plugins/claude-for-manufacturing/skills/morning-plant-pulse",
        "plugins/claude-for-manufacturing/skills/ncr-writeup",
        "plugins/claude-for-manufacturing/skills/onboarding",
        "plugins/claude-for-manufacturing/skills/quote-build",
        "plugins/claude-for-manufacturing/skills/rfq-to-quote",
        "plugins/claude-for-manufacturing/skills/root-cause-capa",
        "plugins/claude-for-manufacturing/skills/supplier-escape-to-alternate-source",
        "plugins/claude-for-manufacturing/skills/supplier-quote-request",
        "plugins/claude-for-manufacturing/skills/trade-study-report",
        "plugins/claude-security/skills/attack-surface-analysis",
        "plugins/claude-security/skills/ci-review",
        "plugins/claude-security/skills/claude-security",
        "plugins/claude-security/skills/install-cli",
        # Claude Code runs the !`command` examples in this guide when the skill loads.
        "plugins/plugin-dev/skills/command-development",
    },
    "kdense-writer": {"skill-overrides/pdf", "skill-overrides/xlsx"},
}
INCLUDE = {
    "orchestra": {"03-fine-tuning/peft", "08-distributed-training/pytorch-fsdp2", "13-mlops/tensorboard"},
    "ecc": {"skills/data-throughput-accelerator"},
}

# Exact skill path and local ID. Content follows upstream every week, like any
# other source. License terms, layout and attribution are still checked.
STANDALONE_SKILLS = {
    "humanizer": ("skills/humanizer", "humanizer"),
    "humanizer-zh": (".", "humanizer-zh"),
    "paper-writing": ("research-paper-writing", "research-paper-writing"),
    "scipilot": (".", "scipilot-figure-skill"),
    "drawio": ("skills/drawio-skill", "drawio-skill"),
    "deeppapernote": ("skills/deeppapernote", "deeppapernote"),
    "frontend-slides": ("plugins/frontend-slides/skills/frontend-slides", "frontend-slides"),
    "anthropic-research": ("bio-research/skills/scientific-problem-selection", "scientific-problem-selection"),
}

# Sources whose skills only some clients get. The draw.io license grants no rights to Anthropic's products.
CLIENTS = {"drawio": ["codex"]}

# Approved terms per source, as license_terms_digest reads them. New terms stop
# the sync until someone reviews them. A new copyright year or holder does not.
MIT_TERMS = "7c9b48b52decb9837c70f608678129e1ac79e056829c8d1e82e8cdd8aed562f8"
APACHE_TERMS = "0649bc87ac07c40d996369e9e058b11734e3eedb25ae8be9e6293f1efb340353"
LICENSE_TERMS = {
    **dict.fromkeys((*INCLUDE, *STANDALONE_SKILLS), MIT_TERMS),
    "anthropic-research": APACHE_TERMS,
    "drawio": "bc8d0643b011cede4a1d27c413a438071597829b7492bf761d0a4c99ba44c8e9",  # MITNC-1.0
}
# The whole line must be years and a short holder name. A second sentence or a
# word that could state a condition leaves the line in the digest.
COPYRIGHT_LINE = re.compile(
    r"\s*copyright\s+(?:(?:\(c\)|\u00a9)\s*)?"
    r"(?:\d{4}(?:\s*[-,\u2013]\s*(?:\d{4}|present))*|\[yyyy\]),?\s+"
    r"(?!.*[.;:]\s+\S)"
    r"(?!.*\b(?:(?:use|only|not?|without)\b|licen[cs]|permi|prohibit|requir|agree|(?:non-?)?commerc|restrict))"
    r"\S.{0,79}",
    re.IGNORECASE,
)
ROOT_MEMBERS = {
    "humanizer-zh": {"SKILL.md", "LICENSE"},
    "scipilot": {"SKILL.md", "LICENSE", "references", "scripts", "requirements.txt"},
}
APACHE_NOTICE = Path(__file__).with_name("licenses") / "Apache-2.0.txt"
SHAPE_INDEX_NOTICE = "data/SHAPE-INDEX-NOTICE.md"
PAPER_EXCERPT = "references/does-my-writing-flow-source.md"
PAPER_ATTRIBUTION = """# Does My Writing Flow?

The [upstream writing guide](https://github.com/Master-cai/Research-Paper-Writing-Skills/blob/main/research-paper-writing/references/does-my-writing-flow-source.md)
includes text extracted from a PDF. This copy omits that text. The skill also
draws on [Prof. Peng Sida's research notes](https://github.com/pengsida/learning_research).
Consult the external sources only if the user asks.
"""

MAX_FILE_BYTES = 40 * 1024 * 1024  # 40 MB — under GitHub's 50 MB warning threshold

IGNORE_FILE_NAMES = {".gitattributes", ".DS_Store"}
IGNORE_DIR_NAMES = {".git", "__pycache__", "node_modules"}
IGNORE_PATH_PARTS = (
    ("repo", "src", "db"),
    ("repo", "dataset"),
    # nature-figure's notice for these third-party files grants no right to redistribute them.
    ("assets", "figures4papers"),
)
SKIP_TOPLEVEL_NAMES = {"agents", "scripts", "docs", "examples", "tests", "node_modules"}


def run(cmd: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    """A command in `cwd`; git finds no repository above that folder (a shared temporary directory may
    hold another user's .git, whose url.*.insteadOf or core.sshCommand git would honor)."""
    env = None if cwd is None else {**os.environ, "GIT_CEILING_DIRECTORIES": str(Path(cwd).resolve().parent)}
    return subprocess.run(cmd, cwd=cwd, check=check, capture_output=True, text=True, env=env)


def shallow_clone(url: str, dest: Path) -> bool:
    try:
        run(["git", "clone", "--depth", "1", "--single-branch", url, str(dest)], cwd=dest.parent)
        return True
    except subprocess.CalledProcessError as e:
        print(f"  clone failed for {url}: {e.stderr.strip()}", file=sys.stderr)
        return False


def find_lfs_pointer_files(repo: Path) -> set[Path]:
    """Read any .gitattributes inside repo and return files marked as LFS-tracked. A linked one is
    never read: it may lead to any file of the runner (a FIFO, /dev/zero)."""
    lfs_paths: set[Path] = set()
    for gattr in repo.rglob(".gitattributes"):
        if gattr.is_symlink() or not gattr.resolve().is_relative_to(repo.resolve()) or not gattr.is_file():
            continue
        try:
            text = gattr.read_text(errors="ignore")
        except OSError:
            continue
        if "filter=lfs" not in text:
            continue
        base = gattr.parent
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "filter=lfs" not in line:
                continue
            # Git reads ** inside a name as *, where Python 3.11 raises, and anchors a pattern that holds a
            # slash. Before Python 3.13 a final ** finds only folders.
            pattern = "/".join(p if p == "**" else re.sub(r"\*+", "*", p) for p in line.split()[0].split("/"))
            find = base.glob if "/" in pattern else base.rglob
            for match in find(pattern.lstrip("/") + ("/*" if pattern.split("/")[-1] == "**" else "")):
                if match.is_file():
                    lfs_paths.add(match.resolve())
    return lfs_paths


def find_skill_roots(repo: Path) -> list[Path]:
    """Return directories containing SKILL.md, not nested inside another skill dir."""
    skill_dirs = sorted(
        {m.parent.resolve() for m in repo.rglob("SKILL.md")}, key=lambda p: (len(p.parts), p.as_posix())
    )
    roots: list[Path] = []
    for d in skill_dirs:
        if any(str(d).startswith(str(r) + os.sep) for r in roots):
            continue
        roots.append(d)
    return roots


def should_skip_path(path: Path, lfs_paths: set[Path]) -> bool:
    if path.resolve() in lfs_paths:
        return True
    if path.name in IGNORE_FILE_NAMES or path.suffix == ".pyc":
        return True
    parts = path.parts
    if any(p in IGNORE_DIR_NAMES for p in parts):
        return True
    for needles in IGNORE_PATH_PARTS:
        for i in range(len(parts) - len(needles) + 1):
            if tuple(parts[i : i + len(needles)]) == needles:
                return True
    return False


def _smart_trim(text: str, target: int = DESCRIPTION_TRIM_TARGET) -> str:
    """Trim `text` to <= `target` chars, preferring sentence then word boundary.

    Adds an ellipsis when falling back to a word boundary so the truncation
    is visible. The returned string is guaranteed to be <= target + 3 chars.
    """
    if len(text) <= target:
        return text
    truncated = text[:target]
    for boundary in (". ", "! ", "? "):
        idx = truncated.rfind(boundary)
        if idx >= target * 0.5:
            return truncated[: idx + 1]  # keep punctuation, no ellipsis
    idx = truncated.rfind(" ")
    if idx > 0:
        return truncated[:idx].rstrip(",;:") + "..."
    return truncated.rstrip(",;:") + "..."


def _yaml_double_quote(value: str) -> str:
    """Wrap `value` in YAML double-quotes, escaping `\\`, `"` and the characters a quoted scalar
    must not hold raw (`_DQ_ESCAPE`). Line feeds stay raw line breaks, which YAML folds."""

    def escape(match: re.Match) -> str:
        char = match.group()
        if char in _DQ_NAMED_ESCAPES:
            return _DQ_NAMED_ESCAPES[char]
        return f"\\x{ord(char):02x}" if ord(char) < 0x100 else f"\\u{ord(char):04x}"

    escaped = _DQ_ESCAPE.sub(escape, value.replace("\\", "\\\\").replace('"', '\\"'))
    return f'"{escaped}"'


def _is_yaml_quoted(value: str) -> bool:
    """True if value is already a balanced double- or single-quoted YAML scalar."""
    stripped = value.strip()
    if len(stripped) < 2:
        return False
    if stripped[0] == '"' and stripped[-1] == '"':
        return True
    if stripped[0] == "'" and stripped[-1] == "'":
        return True
    return False


def _is_balanced_flow_collection(value: str) -> bool:
    """True if value is a YAML flow sequence `[...]` or mapping `{...}`.

    Used to keep `tags: [a, b, c]` and `metadata: {x: 1}` intact — without this
    guard, `_needs_yaml_quoting` would flag the leading `[`/`{` and convert
    the collection into a quoted string, changing its parsed type.
    """
    stripped = value.strip()
    return (stripped.startswith("[") and stripped.endswith("]") and len(stripped) >= 2) or (
        stripped.startswith("{") and stripped.endswith("}") and len(stripped) >= 2
    )


def _opens_multiline_quoted(value: str) -> bool:
    """True if the value starts a quoted scalar that does not close on the same line.

    A `key: "first half ... <newline> ... second half"` block parses fine in
    PyYAML but my line-by-line sanitizer would only see `"first half ...` —
    treating it as an unbalanced quote and double-wrapping it. We detect that
    case and skip the value entirely, leaving the multi-line scalar intact.
    """
    stripped = value.strip()
    if not stripped:
        return False
    if stripped[0] == '"':
        escaped = False
        for ch in stripped[1:]:
            if escaped:
                escaped = False
                continue
            if ch == "\\":
                escaped = True
            elif ch == '"':
                return False  # closes on the same line
        return True
    if stripped[0] == "'":
        i = 1
        while i < len(stripped):
            if stripped[i] == "'":
                if i + 1 < len(stripped) and stripped[i + 1] == "'":
                    i += 2  # YAML single-quote escape: `''`
                    continue
                return False
            i += 1
        return True
    return False


def _unquote_yaml(value: str) -> str:
    """Reverse of `_yaml_double_quote` / single-quote form. Returns raw text.

    A double-quoted value is decoded as YAML reads it, so escapes count as the one character
    they stand for in the length cap and are not escaped a second time when it is re-quoted."""
    stripped = value.strip()
    if stripped.startswith('"') and stripped.endswith('"') and len(stripped) >= 2:
        try:
            loaded = yaml.safe_load(stripped)
        except yaml.YAMLError:
            loaded = None
        if isinstance(loaded, str):
            return loaded
        return stripped[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if stripped.startswith("'") and stripped.endswith("'") and len(stripped) >= 2:
        return stripped[1:-1].replace("''", "'")
    return stripped


def _needs_yaml_quoting(value: str) -> bool:
    """True when an unquoted YAML scalar would be misparsed.

    The biggest hazard upstream skills hit is an unquoted `description`
    containing `: ` mid-value (YAML parses it as a nested mapping). Balanced
    flow collections (`[a, b]`, `{x: 1}`) and balanced quoted scalars are
    explicitly excluded so their parsed type is preserved.
    """
    stripped = value.strip()
    if not stripped:
        return False
    if _is_yaml_quoted(stripped):
        return False
    if _is_balanced_flow_collection(stripped):
        return False
    if ": " in stripped:
        return True
    if stripped.startswith(_YAML_PROBLEM_PREFIXES):
        return True
    if stripped.endswith(":"):
        return True
    return False


def _sanitize_field_value(key: str, raw_value: str) -> str:
    """Return the new RHS for `key: <rhs>`. Conservative — only touch values
    that would otherwise fail the Codex strict loader.

    Modifications:
      - `description` over `DESCRIPTION_MAX` chars: truncate then double-quote.
      - Any field with unquoted mid-value `: ` (a YAML mapping hazard):
        double-quote.
      - Any other YAML-problem prefix or trailing colon: double-quote.

    Values that are already well-formed are returned unchanged so the
    sanitizer doesn't churn the entire tree on every run.
    """
    stripped = raw_value.strip()
    inner = _unquote_yaml(raw_value)

    if key == "description" and len(inner) > DESCRIPTION_MAX:
        return _yaml_double_quote(_smart_trim(inner))

    if _is_yaml_quoted(stripped):
        return raw_value

    if _needs_yaml_quoting(raw_value):
        return _yaml_double_quote(inner)

    return raw_value


def _collect_indented_body(lines: list[str], start_idx: int, end_idx: int) -> tuple[list[str], int]:
    """Collect indented continuation lines starting at `start_idx`, up to `end_idx`.

    Stops at the first non-indented non-blank line, the closing `---`, or
    `end_idx`. Returns (stripped body lines, index just past the block).
    """
    body: list[str] = []
    j = start_idx
    while j < end_idx:
        line = lines[j]
        stripped = line.strip()
        if stripped == "---":
            break
        if stripped and not line.startswith((" ", "\t")):
            break
        body.append(stripped)
        j += 1
    while body and not body[-1]:
        body.pop()
    return body, j


def _fold_scalar(body_lines: list[str], style: str) -> str:
    """Approximate YAML folded (`>`) / literal (`|`) scalar joining.

    Folded: consecutive non-blank lines join with a single space; a blank line
    becomes a real newline. Literal: every line break is preserved.
    """
    if style.startswith("|"):
        return "\n".join(body_lines).rstrip()
    out: list[str] = []
    buf: list[str] = []
    for line in body_lines:
        if not line:
            if buf:
                out.append(" ".join(buf))
                buf = []
            out.append("")
        else:
            buf.append(line)
    if buf:
        out.append(" ".join(buf))
    folded = "\n".join(out)
    while "\n\n\n" in folded:
        folded = folded.replace("\n\n\n", "\n\n")
    return folded.strip()


def _extract_description_from_body(body: str) -> str:
    """Heuristic pick of a description from a markdown body.

    Order of preference: first `## Overview` / `## Description` / `## About`
    section body, otherwise the first non-empty paragraph that isn't a heading
    or a list. Returns an empty string if nothing usable is found.
    """
    lines = body.splitlines()

    # Preferred sections (case-insensitive header match).
    preferred_headers = {"overview", "description", "about", "summary"}
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("## ") and stripped[3:].strip().lower() in preferred_headers:
            paragraph: list[str] = []
            for follow in lines[i + 1 :]:
                fstrip = follow.strip()
                if fstrip.startswith("#"):
                    break
                if not fstrip:
                    if paragraph:
                        break
                    continue
                if fstrip.startswith(("-", "*", ">", "|", "```")):
                    if paragraph:
                        break
                    continue
                paragraph.append(fstrip)
            if paragraph:
                return " ".join(paragraph)

    # Otherwise: first non-empty plain paragraph that isn't a heading/list/code.
    paragraph = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            if paragraph:
                return " ".join(paragraph)
            continue
        if stripped.startswith(("#", "-", "*", ">", "|", "```")):
            if paragraph:
                return " ".join(paragraph)
            continue
        paragraph.append(stripped)
    return " ".join(paragraph)


def _synthesize_frontmatter(skill_file: Path) -> str:
    """Generate `---\\nname: ...\\ndescription: ...\\n---` from filename + body.

    Used when a SKILL.md is pure markdown with no `---`-delimited block at all.
    """
    text = skill_file.read_text(encoding="utf-8", errors="ignore")
    name = skill_file.parent.name

    # Strip a leading H1 (`# Title`) — keep it as a fallback description and
    # remove it from the synthesized body so we don't double-print.
    body = text
    h1_fallback = ""
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("# ") and not s.startswith("## "):
            h1_fallback = s[2:].strip()
        break

    description = _extract_description_from_body(body) or h1_fallback or name
    if len(description) > DESCRIPTION_MAX:
        description = _smart_trim(description)
    quoted = _yaml_double_quote(description)
    new_frontmatter = f"---\nname: {name}\ndescription: {quoted}\n---\n\n"
    skill_file.write_text(new_frontmatter + text, encoding="utf-8")
    return "synthesized"


def _reorder_preamble(lines: list[str]) -> list[str] | None:
    """If frontmatter is preceded by a preamble, move the preamble below.

    Returns the reordered line list, or None if frontmatter is absent.
    """
    if lines and lines[0].strip() == "---":
        return lines

    marker_indices = [i for i, line in enumerate(lines) if line.strip() == "---"]
    if len(marker_indices) < 2:
        return None

    start, end = marker_indices[0], marker_indices[1]
    fm_body = "".join(lines[start + 1 : end])
    if "description:" not in fm_body and "name:" not in fm_body:
        return None

    preamble = lines[:start]
    frontmatter = lines[start : end + 1]
    body = lines[end + 1 :]

    reordered = list(frontmatter)
    if reordered and not reordered[-1].endswith("\n"):
        reordered[-1] += "\n"
    if preamble:
        reordered.append("\n")
        reordered.extend(preamble)
    reordered.extend(body)
    return reordered


def _shallow_flow_lines(text: str) -> list[tuple[int, int]]:
    """(offset, spaces to add) for each line of a multi-line quoted scalar or flow collection in
    YAML `text` that is not indented deeper than the block collection holding it. PyYAML ignores
    that indentation, but YAML requires it, and Claude Code rejects such frontmatter as a whole
    (it then drops every field, disable-model-invocation included). Adding spaces brings the line
    two columns past its block; YAML folding drops leading whitespace, so values stay the same."""
    try:
        tokens = list(yaml.scan(text))
    except yaml.YAMLError:
        return []
    spans, blocks, depth, start = [], [-1], 0, 0
    for token in tokens:
        if isinstance(token, yaml.BlockMappingStartToken | yaml.BlockSequenceStartToken):
            blocks.append(token.start_mark.column)
        elif isinstance(token, yaml.BlockEndToken):
            blocks.pop()
        elif isinstance(token, yaml.FlowSequenceStartToken | yaml.FlowMappingStartToken):
            start = token.start_mark.index if depth == 0 else start
            depth += 1
        elif isinstance(token, yaml.FlowSequenceEndToken | yaml.FlowMappingEndToken):
            depth -= 1
            if depth == 0:
                spans.append((start, token.end_mark.index, blocks[-1]))
        elif depth == 0 and isinstance(token, yaml.ScalarToken) and token.style in ('"', "'"):
            spans.append((token.start_mark.index, token.end_mark.index, blocks[-1]))
    found = []
    for begin, end, column in spans:
        k = text.find("\n", begin, end)
        while k != -1:
            j = k + 1
            while text[j : j + 1] == " ":
                j += 1
            if text[j : j + 1] not in ("", "\r", "\n") and j - k - 1 <= column:
                found.append((k + 1, column + 3 - (j - k)))
            k = text.find("\n", k + 1, end)
    return found


def _indent_flow_lines(text: str) -> str:
    """Canonicalization B: indent the lines `_shallow_flow_lines` finds, so that a column-0 line
    under a top-level key gains two spaces. Claude Code then parses what PyYAML always read."""
    out, last = [], 0
    for offset, spaces in _shallow_flow_lines(text):
        out += [text[last:offset], " " * spaces]
        last = offset
    return "".join(out) + text[last:]


def sanitize_skill_frontmatter(skill_file: Path) -> str:
    """Fix common SKILL.md frontmatter issues that break Codex's strict loader.

    Returns one of:
      - "valid"               nothing to change
      - "sanitized"           file rewritten with fixes
      - "missing_frontmatter" no parseable `---`-delimited block at top

    Fixes applied:
      1. Drop a byte order mark and move any preamble (e.g. copyright header)
         below the frontmatter so the file starts with `---`.
      2. Cap `description` at 1024 characters with a sentence-aware trim.
      3. Double-quote any top-level value that contains a bare mid-value `: `
         (which YAML otherwise treats as a nested mapping) or other
         indicator characters.
      4. Indent the lines of multi-line quoted scalars and flow collections
         that are not deeper than their block (`_indent_flow_lines`), which
         Claude Code cannot parse.
    """
    try:
        text = skill_file.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        text = skill_file.read_text(errors="ignore")

    lines = text.removeprefix("\ufeff").splitlines(keepends=True)
    reordered = _reorder_preamble(lines)
    if reordered is None:
        # No recoverable frontmatter at all — synthesize minimal one so the
        # strict Codex loader can pick it up. Falls back to dir name + first
        # markdown paragraph.
        _synthesize_frontmatter(skill_file)
        return "synthesized"
    lines = reordered

    if not lines or lines[0].strip() != "---":
        return "missing_frontmatter"

    end_idx = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end_idx is None:
        return "missing_frontmatter"

    try:
        readable = yaml.compose("".join(lines[1:end_idx])) is not None
    except yaml.YAMLError:
        readable = False

    i = 1
    while i < end_idx:
        line = lines[i]
        stripped = line.strip()
        if not stripped or line.startswith((" ", "\t", "#")):
            i += 1
            continue
        match = _FIELD_LINE.match(line.rstrip("\n"))
        if not match:
            i += 1
            continue
        key, value = match.group(1), match.group(2)

        # A `key: "..."` that doesn't close on the same line is a legitimate
        # multi-line quoted scalar — line-by-line rewriting would corrupt it,
        # so skip the field entirely and let YAML handle it.
        if _opens_multiline_quoted(value):
            i += 1
            continue

        # Detect the broken `key: ">"` (or `"|"`, `">-"`, etc.) pattern where
        # the author quoted the YAML scalar style indicator and put the body
        # on the indented lines below. Collapse the body into a real quoted
        # scalar.
        unquoted = _unquote_yaml(value)
        if unquoted in _FOLDED_SCALAR_MARKERS:
            body, next_i = _collect_indented_body(lines, i + 1, end_idx)
            if body:
                folded = _fold_scalar(body, unquoted)
                if key == "description" and len(folded) > DESCRIPTION_MAX:
                    folded = _smart_trim(folded)
                lines[i:next_i] = [f"{key}: {_yaml_double_quote(folded)}\n"]
                end_idx -= next_i - i - 1
                i += 1
                continue

        # A quoted, flow or block value of readable frontmatter may end in a comment or go on below:
        # quoting this line would change its type or cut it off. Only an overlong description is.
        too_long = key == "description" and len(unquoted) > DESCRIPTION_MAX
        if readable and not too_long and value.lstrip().startswith(('"', "'", "[", "{", ">", "|")):
            i += 1
            continue

        new_value = _sanitize_field_value(key, value)
        if new_value != value:
            lines[i] = f"{key}: {new_value}\n"
        i += 1

    frontmatter = "".join(lines[1:end_idx])
    lines[1:end_idx] = [_indent_flow_lines(frontmatter)]
    new_text = "".join(lines)
    if new_text != text:
        skill_file.write_text(new_text, encoding="utf-8")
        return "sanitized"
    return "valid"


def copy_skill(
    src: Path,
    dest: Path,
    lfs_paths: set[Path],
    within: Path | None = None,
    *,
    members: set[str] | None = None,
    omit: str | None = None,
) -> tuple[int, int, int]:
    """Copy src tree into dest, filtering.

    A file link is followed only to a regular file of `within` (the upstream checkout; by default
    src) outside its .git: any other is copied as the link it is, which candidate_problems rejects,
    so no file of the runner (its .git/config, /dev/zero) ever becomes library content.

    Returns (files copied, frontmatter blocks normalized, missing frontmatter).
    """
    if dest.exists():
        shutil.rmtree(dest)
    base = (within or src).resolve()
    files_copied = 0
    frontmatter_normalized = 0
    missing_frontmatter = 0
    for root, dirs, files in os.walk(src):
        rel_root = Path(root).relative_to(src)
        if members is not None and not rel_root.parts:
            # Root-level skills can share a repository with unrelated files.
            dirs[:] = [d for d in dirs if d in members]
            files = [f for f in files if f in members]
        dirs[:] = [d for d in dirs if d not in IGNORE_DIR_NAMES]
        # Filter dirs by path-part pattern
        dirs[:] = [d for d in dirs if not should_skip_path(Path(root) / d, lfs_paths)]
        # os.walk lists a linked directory but never enters it.
        files += [d for d in dirs if (Path(root) / d).is_symlink()]
        target_root = dest / rel_root
        target_root.mkdir(parents=True, exist_ok=True)
        for f in files:
            if omit and (rel_root / f).as_posix() == omit:
                continue
            src_file = Path(root) / f
            if should_skip_path(src_file, lfs_paths):
                continue
            target_file = target_root / f
            if src_file.is_symlink():
                resolved = src_file.resolve()
                inside = resolved.is_relative_to(base) and not set(resolved.relative_to(base).parts) & IGNORE_DIR_NAMES
                if not (inside and resolved.is_file()):
                    os.symlink(os.readlink(src_file), target_file)
                    files_copied += 1
                    continue
            try:
                if src_file.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            shutil.copy2(src_file, target_file)
            if f == "SKILL.md":
                status = sanitize_skill_frontmatter(target_file)
                if status == "sanitized":
                    frontmatter_normalized += 1
                elif status == "missing_frontmatter":
                    missing_frontmatter += 1
            files_copied += 1
    return files_copied, frontmatter_normalized, missing_frontmatter


def skill_frontmatter_name(skill_root: Path) -> str:
    """Read the loader's identity, rather than assuming the directory name."""
    lines = (skill_root / "SKILL.md").read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"Missing frontmatter: {skill_root / 'SKILL.md'}")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError(f"Unclosed frontmatter: {skill_root / 'SKILL.md'}")
    metadata = yaml.safe_load("\n".join(lines[1:end]))
    name = metadata.get("name") if isinstance(metadata, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"Missing string name: {skill_root / 'SKILL.md'}")
    return name


def skill_tree_digest(root: Path) -> str:
    """Hash the complete copied tree, including paths, empty dirs and links.

    Links are hashed as links and never traversed. Executable bits matter;
    timestamps and other host-specific permissions do not.
    """
    digest = hashlib.sha256()

    def visit(path: Path, relative: str) -> None:
        if path.is_symlink():
            kind, content = b"link", os.readlink(path).encode()
        elif path.is_dir():
            kind, content = b"dir", b""
        elif path.is_file():
            kind = b"executable" if path.stat().st_mode & 0o111 else b"file"
            content = path.read_bytes()
        else:
            raise ValueError(f"Unsupported tree entry: {path}")
        for part in (kind, relative.encode(), content):
            digest.update(len(part).to_bytes(8, "big"))
            digest.update(part)
        if kind == b"dir":
            for child in sorted(path.iterdir(), key=lambda p: p.name):
                visit(child, f"{relative}/{child.name}")

    visit(root, ".")
    return digest.hexdigest()


def _valid_origin(origin: dict) -> bool:
    return (
        isinstance(origin, dict)
        and isinstance(origin.get("current"), bool)
        and all(isinstance(origin.get(k), str) and origin[k] for k in ("repository", "path", "revision"))
    )


def _origin_key(origin: dict) -> tuple[str, str]:
    return origin["repository"], origin["path"]


def _reserved(skill_id: str) -> str | None:
    """What a library ID would shadow, if anything: a bundled Codex system skill (a plain `$ID` then
    matches two skills and injects neither) or a Claude Code command or bundled skill (its /ID would
    run the library copy). Such a skill gets a source-qualified variant ID."""
    installer, folded = _installer(), skill_id.casefold()
    if folded == installer.ROUTER:
        return "the library router"
    if folded in installer.CODEX_SYSTEM_SKILLS:
        return "a bundled Codex system skill"
    return "a Claude Code command or bundled skill" if folded in installer.CLAUDE_COMMANDS else None


def _slug(text: str) -> str:
    value = re.sub("[^a-z0-9]+", "-", text.lower()).strip("-")
    if not value:
        raise ValueError(f"No usable skill ID in {text!r}")
    return value


def _qualified_id(base: str, source: str, taken: Callable[[str], bool]) -> str:
    """Keep the source legible and leave space for any numeric tie-breaker."""
    base = _slug(base)
    source = _slug(source)[: ID_MAX // 2].rstrip("-")
    n = 1
    while True:
        tail = f"-{source}" + ("" if n == 1 else f"-{n}")
        candidate = base[: ID_MAX - len(tail)].rstrip("-") + tail
        if not taken(candidate):
            return candidate
        n += 1


class LibrarySources:
    """Protect unproven content and track each observation without guessing.

    A matching repository/path can update its unmodified recorded copy in place if it is the sole
    owner or every other owner delivers the same new tree in this pass. A modified copy, or one
    whose owners diverge, is preserved and the new tree gets a variant.
    A completed upstream pass retires superseded copies after checking both trees.
    """

    def __init__(self, skills_dest: Path, metadata_path: Path):
        self.skills_dest = skills_dest
        self.metadata_path = metadata_path
        self.entries: dict = {}
        self.actual: dict[str, tuple[str | None, str]] = {}
        self.observed: dict[tuple[str, str], str] = {}
        self.incoming: dict[tuple[str, str], str] = {}  # the digest each path delivers this pass
        if metadata_path.exists():
            self.entries = json.loads(metadata_path.read_text(encoding="utf-8"))
            if not isinstance(self.entries, dict):
                raise ValueError("library_sources.json must be an object")
            for skill_id, entry in self.entries.items():
                if (
                    not isinstance(skill_id, str)
                    or skill_id in {".", ".."}
                    or Path(skill_id).name != skill_id
                    or not isinstance(entry, dict)
                    or not isinstance(entry.get("origins"), list)
                    or not entry["origins"]
                    or not all(map(_valid_origin, entry["origins"]))
                ):
                    raise ValueError(f"Invalid library provenance record: {skill_id!r}")
        if not skills_dest.exists():
            return
        for root in sorted(skills_dest.iterdir()):
            if root.is_symlink() or (root / "SKILL.md").is_symlink():
                raise ValueError(f"Linked skill directory or SKILL.md: skills/{root.name}")
            if not (root / "SKILL.md").is_file():
                continue
            if root.name not in self.entries:
                raise ValueError(f"Unregistered skill: skills/{root.name}")
            self._refresh(root.name)

    def _refresh(self, skill_id: str) -> None:
        """Recheck a destination immediately before deduplication/replacement."""
        root = self.skills_dest / skill_id
        if not os.path.lexists(root):
            self.actual.pop(skill_id, None)
            return
        name = None
        if not root.is_symlink() and not (root / "SKILL.md").is_symlink():
            try:
                name = skill_frontmatter_name(root)
            except (OSError, UnicodeError, ValueError, yaml.YAMLError):
                pass
        tree_digest = skill_tree_digest(root)
        self.actual[skill_id] = name, tree_digest
        if self.entries[skill_id].get("digest") != tree_digest:
            self.entries[skill_id]["locally_modified"] = True

    def _observe(self, skill_id: str, origin: dict) -> None:
        key = _origin_key(origin)
        for other_id, entry in self.entries.items():
            if other_id == skill_id:
                continue
            for previous in entry["origins"]:
                if _origin_key(previous) == key:
                    previous["current"] = False
        origins = self.entries[skill_id]["origins"]
        existing = next((o for o in origins if _origin_key(o) == key), None)
        if existing is None:
            origins.append(dict(origin))
        elif not existing["current"]:
            existing.update(origin)
        # An in-place content update starts with empty origins. A duplicate
        # keeps the revision that supplied these bytes, even if HEAD advanced.
        self.observed[key] = skill_id

    def _pristine(self, skill_id: str) -> bool:
        root = self.skills_dest / skill_id
        entry = self.entries[skill_id]
        if root.is_symlink() or not root.is_dir() or (root / "SKILL.md").is_symlink() or entry.get("locally_modified"):
            return False
        self._refresh(skill_id)
        return self.actual.get(skill_id) == (entry.get("name"), entry.get("digest"))

    def retire_superseded(self) -> list[str]:
        """Keep all current owners. Only a replacement observed at the same
        repository and path this pass can release an owner's previous tree.
        Missing sources and edited copies authorize no removal.
        """
        retired = []
        for skill_id, entry in sorted(self.entries.items()):
            origins = entry["origins"]
            stale = [o for o in origins if o.get("current") is False]
            if not stale:
                continue
            replacements = {self.observed.get(_origin_key(o)) for o in stale}
            if None in replacements or skill_id in replacements:
                continue
            if not all(self._pristine(other) for other in replacements) or not self._pristine(skill_id):
                continue
            if len(stale) < len(origins):
                entry["origins"] = [o for o in origins if o.get("current") is not False]
                continue

            # Move on the same filesystem, then check again before disposal.
            # Retain any late edit in the private folder if its original path is taken.
            root = self.skills_dest / skill_id
            staging = Path(tempfile.mkdtemp(prefix=".retired-", dir=self.skills_dest.parent))
            moved = staging / skill_id
            root.rename(moved)
            try:
                if moved.is_symlink() or skill_tree_digest(moved) != entry["digest"]:
                    raise ValueError("tree changed during retirement")
            except (OSError, ValueError) as error:
                if not os.path.lexists(root) and os.path.lexists(moved):
                    moved.rename(root)
                    staging.rmdir()
                    moved = root
                raise ValueError(f"{error}, preserved at {moved}") from error
            shutil.rmtree(staging)
            del self.actual[skill_id], self.entries[skill_id]
            retired.append(skill_id)
        return retired

    def _taken(self, skill_id: str) -> bool:
        """An ID is taken by an exact or case-only match: Windows and macOS cannot hold both.
        The reserved names (`_reserved`) are always taken."""
        if skill_id in self.entries or os.path.lexists(self.skills_dest / skill_id) or _reserved(skill_id):
            return True
        folded = skill_id.casefold()
        return any(other.casefold() == folded for other in (*self.entries, *self.actual))

    def release_reserved(self) -> list[tuple[str, str]]:
        """Move each library skill whose ID is reserved (`_reserved`) to the variant ID its
        current upstream origin gives it, with its provenance. Returns (old, new) ID pairs."""
        sources = {url: name for url, name, _ in UPSTREAMS}
        moved = []
        for skill_id in sorted(self.actual):
            root = self.skills_dest / skill_id
            if not _reserved(skill_id) or root.is_symlink() or skill_id not in self.entries:
                continue
            origins = self.entries[skill_id]["origins"]
            current = [sources[o["repository"]] for o in origins if o["current"] and o["repository"] in sources]
            if not current:
                continue
            new_id = _qualified_id(skill_id, current[0], self._taken)
            root.rename(self.skills_dest / new_id)
            self.entries[new_id] = self.entries.pop(skill_id)
            self.actual[new_id] = self.actual.pop(skill_id)
            moved.append((skill_id, new_id))
        return moved

    def accept_sanitized(self, skill_ids) -> None:
        """Record the sanitizer's own rewrite of unmodified copies: their recorded digest follows
        the new content, as if a sync had installed the newly sanitized upstream tree."""
        for skill_id in skill_ids:
            root = self.skills_dest / skill_id
            if skill_id not in self.actual or root.is_symlink():
                continue
            entry = self.entries[skill_id]
            unmodified = entry.get("digest") == self.actual[skill_id][1] and not entry.get("locally_modified")
            try:
                name = skill_frontmatter_name(root)
            except (OSError, UnicodeError, ValueError, yaml.YAMLError):
                name = None
            self.actual[skill_id] = name, skill_tree_digest(root)
            if unmodified:
                entry["name"], entry["digest"] = self.actual[skill_id]

    def install(self, candidate: Path, source_name: str, origin: dict) -> tuple[str, str]:
        name = skill_frontmatter_name(candidate)
        tree_digest = skill_tree_digest(candidate)
        same_content = sorted(skill_id for skill_id, actual in self.actual.items() if actual == (name, tree_digest))
        for skill_id in same_content:
            self._refresh(skill_id)
            if self.actual.get(skill_id) == (name, tree_digest):
                self._observe(skill_id, origin)
                return skill_id, "deduplicated"

        key = _origin_key(origin)
        previous = [
            skill_id
            for skill_id, entry in self.entries.items()
            if skill_id in self.actual and any(_origin_key(o) == key and o["current"] for o in entry["origins"])
        ]
        for skill_id in previous:
            self._refresh(skill_id)
        replaceable = [
            skill_id
            for skill_id in previous
            if skill_id in self.actual
            and not self.entries[skill_id].get("locally_modified")
            and self.entries[skill_id].get("digest") == self.actual[skill_id][1]
            and all(
                _origin_key(o) == key or self.incoming.get(_origin_key(o)) == tree_digest
                for o in self.entries[skill_id]["origins"]
            )
            and not (self.skills_dest / skill_id).is_symlink()
        ]
        if len(replaceable) == 1:
            skill_id = replaceable[0]
            action = "updated"
        else:
            skill_id = _slug(candidate.name)[:ID_MAX].rstrip("-")
            same_name = any(actual[0] == name for actual in self.actual.values())
            if same_name or self._taken(skill_id) or _installer().name_problem(skill_id):
                skill_id = _qualified_id(skill_id, source_name, self._taken)
            action = "new"

        # Overwrite is reachable only if every recorded repository/path delivers
        # this tree and the full-tree digest is unchanged. Unproven roots always
        # get a variant.
        copy_skill(candidate, self.skills_dest / skill_id, set())
        self.actual[skill_id] = name, tree_digest
        self.entries[skill_id] = {"name": name, "digest": tree_digest, "origins": []}
        self._observe(skill_id, origin)
        conflicts = self.conflicts().get(name, [])
        if conflicts:
            print(f"  NAME CONFLICT {name!r}: {', '.join(conflicts)}", file=sys.stderr)
        return skill_id, action

    def conflicts(self) -> dict[str, list[str]]:
        names: dict[str, list[str]] = {}
        for skill_id, (name, _) in self.actual.items():
            if name is not None:
                names.setdefault(name, []).append(skill_id)
        return {
            name: sorted(ids) for name, ids in names.items() if len({self.actual[skill_id][1] for skill_id in ids}) > 1
        }

    def save(self) -> None:
        conflicts = self.conflicts()
        for skill_id, entry in self.entries.items():
            entry.pop("conflicts", None)
            if skill_id in self.actual and self.actual[skill_id][0] in conflicts:
                entry["conflicts"] = conflicts[self.actual[skill_id][0]]
        content = json.dumps(self.entries, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        if self.metadata_path.exists() and self.metadata_path.read_text(encoding="utf-8") == content:
            return
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=self.metadata_path.parent,
            prefix=f".{self.metadata_path.name}.",
            delete=False,
        ) as temporary:
            temporary.write(content)
            temporary_path = Path(temporary.name)
        try:
            temporary_path.replace(self.metadata_path)
        finally:
            temporary_path.unlink(missing_ok=True)


def candidate_problems(prepared: Path, skill_id: str) -> list[str]:
    """Why a filtered, sanitized upstream skill must not enter skills/: the installer's own
    portability rules (Windows names, case-only collisions, links, git metadata files)
    plus frontmatter it can parse and Codex loads. Checked before anything is copied into the library.

    A remote install verifies each copy's name with the installer's standard-library reader
    against library_index.json, which PyYAML wrote, so both must read the same name."""
    installer = _installer()
    kinds = {}
    for path in sorted(prepared.rglob("*")):
        if path.is_symlink():
            kinds[path.relative_to(prepared).as_posix()] = "link"
        elif path.is_file():
            kinds[path.relative_to(prepared).as_posix()] = "file"
    problems = installer.skill_problems(skill_id, kinds)
    if "link" in kinds.values():
        return problems  # never read through a link: it may lead to any file of the runner
    if (
        "LICENSE.txt" in kinds
        and b"Distribute, sublicense, or transfer these materials to any third party"
        in (prepared / "LICENSE.txt").read_bytes()
    ):
        problems.append("LICENSE.txt contains the retired document skill distribution restriction")
    try:
        data = (prepared / "SKILL.md").read_bytes()
        metadata = installer.metadata(data, skill_id)
    except (installer.InstallError, OSError) as error:
        problems.append(str(error))
        return problems
    name = metadata["name"]
    try:
        plain = installer.frontmatter_name(data, skill_id)
    except installer.InstallError as error:
        problems.append(f"remote installs cannot read the frontmatter name without PyYAML ({error})")
    else:
        if plain != name:
            problems.append(f"frontmatter name {name!r} reads as {plain!r} without PyYAML")
    # Only what makes Codex skip the skill: it accepts a number, a null `metadata` and any other repeated key.
    # It also reads a mapping such as `{a: b}` as text, but the index would hold an object.
    description, unread = metadata.get("description"), []
    if description is None or isinstance(description, dict | list) or not str(description).strip():
        unread.append("description is missing, blank, a list or a mapping")
    if not isinstance(metadata.get("metadata"), dict | None):
        unread.append("metadata is not a mapping")
    keys = [key.value for key, _ in yaml.compose(installer.frontmatter(data, skill_id)).value]
    unread += [f"{key} is set twice" for key in ("description", "metadata") if keys.count(key) > 1]
    problems += [f"Codex does not load the skill: {reason}" for reason in unread]
    return problems + copy_problems(prepared, skill_id, data, metadata)


def copy_problems(prepared: Path, skill_id: str, data: bytes, metadata: dict | None = None) -> list[str]:
    """Why the installer could not make this skill's hidden or Codex copies safely: the frontmatter
    Claude Code or Codex cannot parse (Claude Code then ignores disable-model-invocation), then
    `hidden_copy_problems`. The installer asks this of every skill it edits from a local tree."""
    try:
        return _copy_problems(prepared, skill_id, data, metadata)
    except RecursionError:  # PyYAML loads a node that is its own child; comparing it never ends
        return [f"frontmatter or {_installer().POLICY_FILE} holds a recursive YAML alias (or nests too deep)"]


def _copy_problems(prepared: Path, skill_id: str, data: bytes, metadata: dict | None) -> list[str]:
    installer = _installer()
    metadata = installer.metadata(data, skill_id) if metadata is None else metadata
    problems = []
    text = installer.frontmatter(data, skill_id)
    if _shallow_flow_lines(text):
        problems.append(
            "frontmatter has a multi-line quoted scalar or flow collection with a line not indented past "
            "its key, which Claude Code cannot parse"
        )
    # Claude Code 2.1.316 takes the frontmatter as /^---\s*\n([\s\S]*?)---\s*\n?/: it starts at the
    # first byte and ends at the first `---` anywhere, even inside a value, and what is left rarely parses.
    if not data.startswith(b"---"):
        problems.append("frontmatter does not open with `---` at column 0, where Claude Code then finds none")
    if "---" in text:
        problems.append(
            "frontmatter holds `---` before its closing line, where Claude Code ends it and then drops "
            "every field, disable-model-invocation included"
        )
    try:
        yaml.compose(text, STRICT_LOADER)
    except yaml.YAMLError as error:
        problems.append(f"frontmatter is not valid YAML to Codex ({' '.join(str(error).split())})")
    return problems + hidden_copy_problems(prepared, skill_id, data, metadata)


def hidden_copy_problems(prepared: Path, skill_id: str, data: bytes, metadata: dict) -> list[str]:
    """Why the installer could not hide this skill from the model safely: its line-by-line edits
    of SKILL.md (disable-model-invocation) and of each skill directory's agents/openai.yaml
    (policy.allow_implicit_invocation) must succeed and leave everything else as PyYAML read it."""
    installer = _installer()
    problems = []
    try:
        hidden = installer.hidden_skill_md(data, skill_id)
        same = installer.metadata(hidden, skill_id) == {**metadata, installer.HIDDEN_KEY: True}
        try:
            plain = installer.frontmatter_name(data, skill_id)
        except installer.InstallError:
            plain = None  # reported by candidate_problems
        if not same or plain is not None and installer.frontmatter_name(hidden, skill_id) != plain:
            problems.append(f"adding `{installer.HIDDEN_KEY}: true` changes how the rest of the frontmatter reads")
    except installer.InstallError as error:
        problems.append(str(error))
    if metadata.get("user-invocable", True) is not True:
        # Claude Code reads any value it cannot take as true as false; with the key, a hidden copy
        # could then be run neither by the model nor with /ID.
        problems.append("user-invocable is not true: its hidden copy could not be run at all")
    for directory in sorted({prepared, *(p.parent for p in prepared.rglob("SKILL.md"))}):
        path = directory / installer.POLICY_FILE
        if os.path.lexists(path):
            label = "/".join([skill_id, *directory.relative_to(prepared).parts])
            problems += policy_problems(path, label)
    return problems + codex_copy_problems(prepared, skill_id)


def codex_copy_problems(prepared: Path, skill_id: str) -> list[str]:
    """Why the installer could not make this skill's Codex copy: every SKILL.md, the nested ones
    included, must take its new name line by line and otherwise read as before, and each
    agents/openai.yaml it gives the policy must keep everything else."""
    installer = _installer()
    files = {p.relative_to(prepared).as_posix(): ("100644", "") for p in prepared.rglob("*") if p.is_file()}
    try:
        edits = installer.copy_edits("codex", skill_id, "auto", files, lambda rel: (prepared / rel).read_bytes())
    except installer.InstallError as error:
        return [str(error)]
    problems = []
    for rel, data in sorted(edits.items()):
        if rel.endswith(installer.POLICY_FILE):
            original = prepared / rel
            try:
                expected = (yaml.safe_load(original.read_bytes()) or {}) if original.is_file() else {}
                expected = {**expected, "policy": {**expected.get("policy", {}), "allow_implicit_invocation": False}}
                same = yaml.safe_load(data) == expected
            except (yaml.YAMLError, AttributeError, TypeError):
                same = False
            if not same:
                problems.append(f"giving {skill_id}/{rel} the Codex policy changes how the rest of it reads")
            continue
        name = skill_id if rel == "SKILL.md" else installer.nested_name(skill_id, rel)
        try:
            before = yaml.safe_load(installer.frontmatter((prepared / rel).read_bytes(), rel))
            after = yaml.safe_load(installer.frontmatter(data, rel))
        except (installer.InstallError, yaml.YAMLError):
            before = after = None
        if not isinstance(before, dict) or after != {**before, "name": name}:
            problems.append(f"naming {skill_id}/{rel} {name!r} for Codex changes how its frontmatter reads")
    return problems


def _duplicate_keys(node, path: str = "") -> list[str]:
    """Each key repeated within one mapping, at any depth, as a dotted path (`a.b[0].c`). A cyclic
    node graph (a recursive alias) raises RecursionError, which copy_problems reports."""
    if isinstance(node, yaml.SequenceNode):
        return [d for i, item in enumerate(node.value) for d in _duplicate_keys(item, f"{path}[{i}]")]
    if not isinstance(node, yaml.MappingNode):
        return []
    prefix = f"{path}." if path else ""
    keys = [key.value for key, _ in node.value if isinstance(key, yaml.ScalarNode)]
    found = [prefix + key for key in sorted({key for key in keys if keys.count(key) > 1})]
    for key, value in node.value:
        if isinstance(key, yaml.ScalarNode):
            found += _duplicate_keys(value, prefix + key.value)
    return found


# The typed fields Codex 0.165 reads from agents/openai.yaml (probed: an unknown key is ignored, any
# scalar reads as a string). A known field of another shape, or a product it does not know, makes
# Codex ignore the whole file, the policy included, so the skill would stay in the model's catalog.
CODEX_INTERFACE_FIELDS = (
    "display_name",
    "short_description",
    "icon_small",
    "icon_large",
    "brand_color",
    "default_prompt",
)
CODEX_TOOL_FIELDS = ("type", "value", "description", "transport", "command", "url")
CODEX_PRODUCTS = frozenset({"atlas", "chatgpt", "codex", "ATLAS", "CHATGPT", "CODEX"})


def codex_metadata_problems(value: dict) -> list[str]:
    """The fields of a loaded agents/openai.yaml that Codex cannot read into its typed schema."""
    problems = []

    def section(node, where: str) -> dict:  # absent or null: empty
        if node is not None and not isinstance(node, dict):
            problems.append(f"{where} is not a mapping")
        return node if isinstance(node, dict) else {}

    def scalars(node: dict, where: str, keys: tuple):
        problems.extend(
            f"{where}.{key} is not a single value" for key in keys if isinstance(node.get(key), dict | list)
        )

    scalars(section(value.get("interface"), "interface"), "interface", CODEX_INTERFACE_FIELDS)
    tools = section(value.get("dependencies"), "dependencies").get("tools")
    if tools is not None and not isinstance(tools, list):
        problems.append("dependencies.tools is not a list")
    for i, tool in enumerate(tools if isinstance(tools, list) else []):
        where = f"dependencies.tools[{i}]"
        if not isinstance(tool, dict):
            problems.append(f"{where} is not a mapping")
            continue
        scalars(tool, where, CODEX_TOOL_FIELDS)
        oauth = section(tool.get("oauth"), f"{where}.oauth")
        ports = [oauth[key] for key in ("callback_port", "callbackPort") if key in oauth]  # one is an alias
        if len(ports) > 1 or any(p is not None and (type(p) is not int or not 0 <= p <= 65535) for p in ports):
            problems.append(f"{where}.oauth.callbackPort is not one port number")
    products = section(value.get("policy"), "policy").get("products")
    if products is not None and (
        not isinstance(products, list) or any(not isinstance(p, str) or p not in CODEX_PRODUCTS for p in products)
    ):
        problems.append(f"policy.products is not a list of {', '.join(sorted(CODEX_PRODUCTS))}")
    return problems


def policy_problems(path: Path, label: str) -> list[str]:
    """Why setting policy.allow_implicit_invocation to false in this agents/openai.yaml is unsafe.
    Codex reads the file with serde_yaml, which refuses duplicate keys, and ignores a file it
    cannot read as a whole, policy included: the skill would silently stay in the catalog."""
    installer = _installer()
    prefix = f"Cannot hide {label}: {installer.POLICY_FILE}"
    try:
        data = path.read_bytes()
        original, before = yaml.safe_load(data), yaml.compose(data, STRICT_LOADER)
    except OSError as error:
        return [f"{prefix} cannot be read ({error})"]
    except yaml.YAMLError as error:
        return [f"{prefix} is not valid YAML ({str(error).splitlines()[0]})"]
    if not isinstance(before, yaml.MappingNode) or before.flow_style:
        return [f"{prefix} is not a block-style mapping"]
    try:
        merged = installer.hidden_policy(data, label)
        result, after = yaml.safe_load(merged), yaml.compose(merged, STRICT_LOADER)
    except installer.InstallError as error:
        return [str(error)]
    except yaml.YAMLError:
        after = result = None
    expected = copy.deepcopy(original)
    if isinstance(expected.get("policy", {}), dict):
        expected.setdefault("policy", {})["allow_implicit_invocation"] = False
    duplicates = _duplicate_keys(before)
    problems = [f"{prefix} has duplicate keys: {', '.join(duplicates)}"] if duplicates else []
    if result != expected or _duplicate_keys(after) != _duplicate_keys(before):
        problems.append(f"{prefix} would read differently once policy.allow_implicit_invocation is false")
    unread = codex_metadata_problems(result) if isinstance(result, dict) else []
    if unread:
        problems.append(f"{prefix} is ignored as a whole by Codex, its policy included: {'; '.join(unread)}")
    return problems


def library_problems(skills: Path) -> list[str]:
    """The same rules over the whole tree, including content synced before they existed."""
    installer = _installer()
    ids = installer.skill_ids(skills)
    problems = [f"{skill_id}: {reason}" for skill_id, reason in installer.case_collisions(ids).items()]
    problems += [f"{skill_id}: reserved for {why}" for skill_id in ids if (why := _reserved(skill_id))]
    for skill_id in ids:
        found = candidate_problems(skills / skill_id, skill_id)
        problems += [f"{skill_id}: {p}" for p in found if not p.startswith("Invalid frontmatter")]
    return problems


def sync_sources(staging: Path, stats: dict, library: LibrarySources) -> bool:
    """Check every source and its recorded paths before changing the library."""
    pending = {}
    for url, name, description in UPSTREAMS:
        repo = staging / name
        print(f"\n[{name}] {description}\n  cloning {url} ...")
        if not shallow_clone(url, repo):
            stats[name] = {"error": "clone failed"}
            continue
        revision = run(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
        expected = {
            o["path"]
            for entry in library.entries.values()
            for o in entry["origins"]
            if o["current"] and o["repository"] == url
        }
        pending[name] = prepare_skills(repo, url, name, revision, staging, stats, expected)
    if any(s.get("error") or s["rejected"] for s in stats.values()):
        return False

    for old, new in library.release_reserved():
        print(f"Moved skills/{old} to skills/{new}: {old} is {_reserved(old)}")
    library.incoming = {
        _origin_key(origin): skill_tree_digest(prepared)
        for candidates in pending.values()
        for prepared, origin in candidates
    }
    for name, candidates in pending.items():
        for prepared, origin in candidates:
            _, action = library.install(prepared, name, origin)
            stats[name][action] += 1
    return True


def license_terms_digest(text: str) -> str:
    """Hash license terms, ignoring line wrapping and the lines that name a year or holder."""
    terms = " ".join(line for line in text.splitlines() if not COPYRIGHT_LINE.fullmatch(line))
    return hashlib.sha256(" ".join(terms.split()).encode()).hexdigest()


def has_approved_license(notice: Path, source: str) -> bool:
    if notice.is_symlink() or not notice.is_file() or notice.stat().st_size > 65536:
        return False
    return license_terms_digest(notice.read_text(encoding="utf-8", errors="replace")) == LICENSE_TERMS[source]


def prepare_standalone(repo: Path, name: str, prepared: Path, lfs_paths: set[Path]) -> tuple[int, int, int]:
    """Package exactly the selected subtree, even under another SKILL.md."""
    path, _ = STANDALONE_SKILLS[name]
    root = repo / path
    if root.resolve() != repo.resolve() / path or not (root / "SKILL.md").is_file():
        raise ValueError("selected upstream skill is missing or linked")
    # Scientific Problem Selection ships its own LICENSE.txt. Other selected
    # roots either carry a copy of the repository notice or need one added.
    notice = root / "LICENSE.txt" if name == "anthropic-research" else repo / "LICENSE"
    if not has_approved_license(notice, name):
        raise ValueError(f"{notice.name} is missing or its terms changed, review before updating LICENSE_TERMS")
    # Upstream may move these files. Stop instead of shipping the excerpt under
    # another name or the shape index without its attribution.
    required = {"drawio": SHAPE_INDEX_NOTICE, "paper-writing": PAPER_EXCERPT}.get(name)
    if required and not (root / required).is_file():
        raise ValueError(f"{required} moved, review third-party material and attribution")
    stats = copy_skill(
        root,
        prepared,
        lfs_paths,
        members=ROOT_MEMBERS.get(name),
        omit=PAPER_EXCERPT if name == "paper-writing" else None,
    )
    # Never write through an upstream link, even while preparing a candidate.
    if any(p.is_symlink() for p in prepared.rglob("*")):
        raise ValueError("symbolic link in standalone package")
    if name != "anthropic-research":
        target = prepared / "LICENSE"
        if not target.exists():
            shutil.copyfile(notice, target)
        elif not has_approved_license(target, name):
            raise ValueError("skill LICENSE terms differ from the approved terms")
    if name == "drawio":
        # The bundled shape index has a separate notice and Apache license.
        with (prepared / "data/LICENSE-APACHE-2.0.txt").open("xb") as output:
            output.write(APACHE_NOTICE.read_bytes())
    if name == "paper-writing":
        (prepared / PAPER_EXCERPT).write_bytes(PAPER_ATTRIBUTION.encode("ascii"))
    return stats


def prepare_skills(
    repo_dir: Path, url: str, name: str, revision: str, staging: Path, stats: dict, expected: set[str]
) -> list[tuple[Path, dict]]:
    """Filter and validate the selected skills from an upstream checkout."""
    lfs_paths = find_lfs_pointer_files(repo_dir)
    if lfs_paths:
        print(f"  flagged {len(lfs_paths)} LFS pointer files to skip")
    if name in STANDALONE_SKILLS:
        selected, local_id = STANDALONE_SKILLS[name]
        roots = {selected: repo_dir / selected}
    else:
        roots = {root.relative_to(repo_dir).as_posix(): root for root in find_skill_roots(repo_dir)}
    candidates = []
    rejected = 0
    frontmatter_normalized = 0
    missing_frontmatter = 0
    missing = expected | INCLUDE.get(name, set())
    if name in INCLUDE:
        roots = {path: root for path, root in roots.items() if path in INCLUDE[name]}
    for path, root in roots.items():
        if path in EXCLUDE.get(name, ()):
            continue
        skill_name = local_id if name in STANDALONE_SKILLS else root.name
        if skill_name.startswith(".") or skill_name in SKIP_TOPLEVEL_NAMES:
            continue
        missing.discard(path)
        # Compare the final filtered/sanitized content, not the raw upstream.
        if name in STANDALONE_SKILLS:
            prepared = staging / "prepared" / name / skill_name
            try:
                _, normalized_count, missing_count = prepare_standalone(repo_dir, name, prepared, lfs_paths)
            except (OSError, ValueError, yaml.YAMLError) as error:
                print(f"  REJECTED {path}: {error}", file=sys.stderr)
                rejected += 1
                continue
        else:
            prepared = staging / "prepared" / name / path
            _, normalized_count, missing_count = copy_skill(root, prepared, lfs_paths, repo_dir)
        if name in INCLUDE:
            # Both selected sources license at repository level. Keep the notice
            # in each standalone copy and stop if the license or packaging changes.
            notice = repo_dir / "LICENSE"
            if not has_approved_license(notice, name) or any(
                p.is_symlink() or (p.is_file() and p.suffix != ".md") for p in prepared.rglob("*")
            ):
                print(f"  REJECTED {path}: check upstream MIT license and Markdown-only layout", file=sys.stderr)
                rejected += 1
                continue
            shutil.copyfile(notice, prepared / "LICENSE")
        frontmatter_normalized += normalized_count
        missing_frontmatter += missing_count
        # Git ships no empty folder, so one that the filters emptied would never match its digest.
        # One that is empty upstream is an unfetched submodule: keep it for the digest check to stop.
        for folder, _, _ in os.walk(prepared, topdown=False):
            if not os.listdir(folder) and os.listdir(root / Path(folder).relative_to(prepared)):
                os.rmdir(folder)
        origin = {
            "repository": url,
            "revision": revision,
            "path": root.relative_to(repo_dir).as_posix(),
            "current": True,
        }
        problems = candidate_problems(prepared, skill_name)
        if problems:
            rejected += 1
            print(f"  REJECTED {origin['path']}: {'; '.join(problems[:5])}", file=sys.stderr)
            continue
        candidates.append((prepared, origin))
    for path in sorted(missing):
        print(f"  REJECTED {name}/{path}: recorded or required skill disappeared from {url}", file=sys.stderr)
        rejected += 1
    if not candidates and not rejected:
        print(f"  REJECTED {name}: no skills selected from {url}", file=sys.stderr)
        rejected += 1
    print(f"  prepared: {len(candidates)} skills, {rejected} rejected")
    if frontmatter_normalized or missing_frontmatter:
        print(f"  frontmatter: {frontmatter_normalized} normalized, {missing_frontmatter} missing")
    stats[name] = {
        "new": 0,
        "updated": 0,
        "deduplicated": 0,
        "rejected": rejected,
        "total": len(roots),
        "frontmatter_normalized": frontmatter_normalized,
        "missing_frontmatter": missing_frontmatter,
    }
    return candidates


def write_summary(stats: dict, before: int, after: int) -> str:
    lines = [
        "Per-repo sync summary:",
        "",
        "| Source | New | Updated | Deduplicated | Rejected | Total roots |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for repo, s in stats.items():
        if "error" in s:
            lines.append(f"| {repo} | - | - | - | - | error: {s['error']} |")
        else:
            lines.append(
                f"| {repo} | {s['new']} | {s['updated']} | {s['deduplicated']} | {s['rejected']} | {s['total']} |"
            )
            if s.get("frontmatter_normalized") or s.get("missing_frontmatter"):
                lines.append(
                    f"| frontmatter | {s.get('frontmatter_normalized', 0)} normalized | "
                    f"{s.get('missing_frontmatter', 0)} missing |  |  |  |"
                )
    lines.append("")
    lines.append(f"Skills before: {before}, after: {after} (delta: {after - before:+d})")
    return "\n".join(lines)


@functools.cache
def _installer():
    """The installer defines how SKILL.md frontmatter is read; the index must agree with it."""
    path = Path(__file__).with_name("install_skills.py")
    spec = importlib.util.spec_from_file_location("awesome_skills_installer", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_subsets(config: dict, provenance: dict, index: dict) -> dict:
    """Publish only skills with verified owners. Git retains earlier versions."""
    sources = {url: name for url, name, _ in UPSTREAMS}
    groups = {source: group for group, entries in config["catalog"].items() for source in entries}
    if set(groups) != set(sources.values()) or len(groups) != sum(map(len, config["catalog"].values())):
        raise ValueError("subsets.json must assign each upstream to exactly one catalog group")
    missing = provenance.keys() - index.keys()
    if missing:
        raise ValueError(f"Missing skill directories for recorded sources: {', '.join(sorted(missing))}")
    catalog = defaultdict(set)
    current = defaultdict(set)
    for skill_id in index:
        entry = provenance.get(skill_id, {})
        origins = entry.get("origins", [])
        if entry.get("locally_modified"):
            raise ValueError(f"Review locally modified skill before publishing: {skill_id}")
        if not origins or not all(_valid_origin(o) and o["current"] for o in origins):
            raise ValueError(
                f"Missing or stale upstream provenance for {skill_id}. Review the skill before publishing."
            )
        for origin in origins:
            source = sources.get(origin["repository"])
            if not source:
                raise ValueError(f"Unclassified origin for {skill_id}: {origin['repository']}")
            current[f"{source}/{origin['path']}"].add(skill_id)
            catalog[f"catalog/{groups[source]}/{source}"].add(skill_id)
    chosen = {}
    for topic, paths in config["topics"].items():
        if topic.split("/")[0] in {"catalog", "archive"} or not isinstance(paths, list) or not paths:
            raise ValueError(f"Invalid topic in subsets.json: {topic}")
        for path in paths:
            if len(current[path]) != 1:
                raise ValueError(f"Expected one current ID in {topic} for {path}, found {sorted(current[path])}")
            skill_id = next(iter(current[path]))
            name = index[skill_id]["name"].casefold()
            if chosen.setdefault(name, skill_id) != skill_id:
                raise ValueError(f"Conflicting curated variants: {chosen[name]} and {skill_id}")
            catalog[topic].add(skill_id)
    result = {key: sorted(ids) for key, ids in catalog.items()}
    _installer().subset_groups(result)
    return result


def build_index(skills: Path) -> dict:
    """Index each skill's metadata and client-specific invocation restrictions."""
    installer = _installer()
    index = {skill_id: installer.index_entry(skills / skill_id) for skill_id in installer.skill_ids(skills)}
    result = {"schema": installer.INDEX_SCHEMA, "skills": index}
    config = installer.read_json(skills.parent / "subsets.json", {})
    if config:
        provenance = installer.read_json(skills.parent / installer.PROVENANCE, {})
        result["subsets"] = build_subsets(config, provenance, index)
        sources = {url: name for url, name, _ in UPSTREAMS}
        for skill_id, entry in index.items():
            limits = [CLIENTS.get(sources[o["repository"]]) for o in provenance[skill_id]["origins"]]
            if all(limits):  # the same package from an unlimited source is free of the limit
                entry["clients"] = limits[0]
    optional = installer.read_json(skills.parent / "optional_skills.json", {})
    if optional:
        if optional.get("schema") != installer.SCHEMA or not optional.get("skills"):
            raise ValueError("Invalid optional_skills.json")
        result["optional"] = installer.optional_catalog(optional["skills"], index)
    return result


def index_text(index: dict) -> str:
    return json.dumps(index, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def catalog_text(index: dict) -> str:
    """Render the public directory from IDs and reviewed config. Never interpolate upstream prose."""
    installer = _installer()
    skills, subsets, optional = index["skills"], index["subsets"], index.get("optional", {})
    groups = installer.subset_groups(subsets)
    if groups.get("catalog") != skills.keys() or not all(re.fullmatch("[a-z0-9]+(?:-[a-z0-9]+)*", n) for n in skills):
        raise ValueError("Every bundled skill needs a valid ID and a catalog source")
    missing = {"starter", *installer.CURATED_TOPICS} - groups.keys()
    if missing:
        raise ValueError(f"Missing catalog topics: {', '.join(sorted(missing))}")
    curated = set().union(*(groups[key] for key in installer.CURATED_TOPICS))
    topics = sorted(k for k in subsets if k.partition("/")[0] in installer.CURATED_TOPICS and "/" in k)
    sources = sorted(
        k
        for k in subsets
        if k.startswith("catalog/") and k.count("/") == 2 and k.split("/")[1] in installer.CURATED_TOPICS
    )
    if set(subsets) != {"starter", *topics, *sources} or not groups["starter"] <= curated <= skills.keys():
        raise ValueError("Review unclassified subsets or unknown skill IDs before publishing the catalog")
    repos = {key: url.removesuffix(".git") for url, key, _ in UPSTREAMS}
    if {path.split("/")[-1] for path in sources} != repos.keys():
        raise ValueError("The catalog must include every configured source")
    titles = {"bio": "Biology", "ml": "Machine learning", "research": "Research", "general": "General tools"}
    figures = {"research/figures", "research/schematics", "research/presentations", "research/posters"}

    def links(ids):
        return ", ".join(f"[`{n}`](../skills/{n}/SKILL.md)" for n in sorted(ids))

    def topic_table(paths):
        lines.extend(["| Subset | Skill IDs |", "| --- | --- |"])
        for path in paths:
            lines.append(f"| `{path}` | {links(groups[path])} |")
        lines.append("")

    lines = [
        "# Skill catalog",
        "",
        "<!-- Generated by python scripts/sync_skills.py --index-only. -->",
        "",
        f"**{len(skills)} bundled skills** from {len(sources)} repositories. "
        f"The {len(topics)} curated subtopics include **{len(curated)} distinct skills**. "
        "A skill can belong to several topics.",
        "",
        "[Starter](#starter) | [Biology](#biology) | [Machine learning](#machine-learning) | "
        "[Research](#research) | [Figures and slides](#figures-and-slides) | [General tools](#general-tools)",
        "",
        "[Client restrictions](#client-restrictions) | [Optional downloads](#optional-downloads) | "
        "[All skills by source](#all-skills-by-source)",
        "",
        "Follow an ID to read its instructions. [Install a topic](install.md#choose-topics) "
        "or [search offline](discovery.md#search-the-catalog). "
        "Invoke an installed skill with `$ID` in Codex or `/ID` in Claude Code.",
        "",
        "From a checkout, preview a topic or search the whole library.",
        "",
        "```bash",
        "./install.sh --list --subset bio/structure",
        "python3 scripts/search_skills.py slides",
        "```",
        "",
        "## Starter",
        "",
        f"Starter installs the search router and {len(groups['starter'])} manual skills.",
        "",
        links(groups["starter"]),
        "",
    ]
    for key in installer.CURATED_TOPICS:
        lines.extend([f"## {titles[key]}", "", f"Choose `{key}` for all {len(groups[key])} distinct skills.", ""])
        topic_table(p for p in topics if p.startswith(key + "/") and p not in figures)
        if key == "research":
            lines.extend(["### Figures and slides", "", "These subsets are part of `research`.", ""])
            topic_table(p for p in topics if p in figures)

    lines.extend(
        [
            "## Client restrictions",
            "",
            "Workstation installs the router and every bundled skill available for the client. The automatic counts "
            "include the router. [Upstream restrictions](discovery.md#control-automatic-discovery) apply even to "
            "curated skills.",
            "",
            "| Client | Automatic | Manual | Always manual on this client | Not available |",
            "| --- | ---: | ---: | --- | --- |",
        ]
    )
    clients = {"codex": "Codex", "claude": "Claude Code"}
    for key, label in clients.items():
        offered = {n for n, info in skills.items() if key in info.get("clients", clients)}
        manual = {n for n in offered if key in skills[n].get("manual_only", [])}
        automatic = len(curated & offered - manual)
        lines.append(
            f"| {label} | {automatic + 1} | {len(offered) - automatic} | {links(manual) or 'None'} "
            f"| {links(skills.keys() - offered) or 'None'} |"
        )
    lines.extend(
        [
            "",
            "## Optional downloads",
            "",
            f"These {len(optional)} manual skills require a [separate download](install.md#optional-downloads). "
            "Check [requirements and licenses](sources.md#optional-downloads) before use.",
            "",
            "| Pinned package | Clients |",
            "| --- | --- |",
        ]
    )
    for name, spec in sorted(optional.items()):
        url = f"{spec['repository'].removesuffix('.git')}/tree/{spec['revision']}/{spec['path']}"
        available = ", ".join(clients[c] for c in spec.get("clients", clients))
        lines.append(f"| [`{name}`]({url}) | {available} |")
    lines.extend(
        [
            "",
            "## All skills by source",
            "",
            "Expand a collection for every ID and its subset path. See [sources and licenses](sources.md) "
            "or [the provenance manifest](../library_sources.json) for the origin of each packaged skill.",
            "",
        ]
    )
    for key in installer.CURATED_TOPICS:
        lines.extend([f"### {titles[key]} collections", ""])
        for path in sources:
            if not path.startswith(f"catalog/{key}/"):
                continue
            url = repos[path.split("/")[-1]]
            repo = url.removeprefix("https://github.com/")
            ids = groups[path]
            lines.extend(
                ["<details>", f"<summary>{repo} ({len(ids)})</summary>", "", f"Subset `{path}` | [Upstream]({url})", ""]
            )
            if len(ids) <= 12:
                lines.append(links(ids))
            else:
                for initial, members in groupby(sorted(ids), key=lambda n: n[0].upper()):
                    lines.append(f"- **{initial}** {links(members)}")
            lines.extend(["", "</details>", ""])
    return "\n".join(lines)


def _write_changed(path: Path, content: str) -> bool:
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as temporary:
        temporary.write(content)
        temporary_path = Path(temporary.name)
    try:
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)
    return True


def write_library_index(skills: Path | None = None, path: Path | None = None) -> bool:
    """Keep the search index and topic catalog in sync. Bare skill trees have no topics."""
    path = path or LIBRARY_INDEX_PATH
    index = build_index(skills or SKILLS_DEST)
    catalog_path = path.parent / CATALOG
    catalog = catalog_text(index) if "subsets" in index else None
    if catalog is not None and (catalog_path.parent.is_symlink() or catalog_path.is_symlink()):
        raise ValueError(f"Refusing to publish through a symbolic link: {catalog_path}")
    changed = _write_changed(path, index_text(index))
    if catalog is not None:
        changed = _write_changed(catalog_path, catalog) or changed
    return changed


def sanitize_only(target: Path) -> int:
    """Walk `target` and apply `sanitize_skill_frontmatter` to every SKILL.md.

    Used both as a one-shot cleanup of the in-tree `skills/` directory and as
    a unit-friendly entry point for tests. Returns the process exit code.

    On the library itself it also leaves what a sync would: skills moved off
    reserved IDs, provenance digests that follow the sanitizer's rewrites of
    unmodified copies, and a regenerated index.
    """
    if not target.exists():
        print(f"sanitize-only: {target} does not exist", file=sys.stderr)
        return 1
    library = None
    if target.resolve() == SKILLS_DEST.resolve():
        try:
            library = LibrarySources(SKILLS_DEST, LIBRARY_SOURCES_PATH)
        except (OSError, ValueError, yaml.YAMLError) as error:
            print(f"Cannot safely load library provenance: {error}", file=sys.stderr)
            return 1
        for old, new in library.release_reserved():
            print(f"  moved: skills/{old} -> skills/{new} ({old} is {_reserved(old)})")

    total = sanitized = synthesized = invalid = 0
    invalid_files: list[Path] = []
    rewritten: set[str] = set()
    for skill_md in sorted(target.rglob("SKILL.md")):
        total += 1
        status = sanitize_skill_frontmatter(skill_md)
        if status in ("sanitized", "synthesized"):
            rewritten.add(skill_md.relative_to(target).parts[0])
        if status == "sanitized":
            sanitized += 1
            print(f"  sanitized: {skill_md.relative_to(target.parent)}")
        elif status == "synthesized":
            synthesized += 1
            print(f"  synthesized frontmatter: {skill_md.relative_to(target.parent)}")
        elif status == "missing_frontmatter":
            invalid += 1
            invalid_files.append(skill_md)

    print()
    print(f"sanitize-only: scanned {total}, rewrote {sanitized}, synthesized {synthesized}, {invalid} unrecoverable")
    if invalid_files:
        for f in invalid_files[:20]:
            print(f"  unrecoverable: {f.relative_to(target.parent)}", file=sys.stderr)
        if len(invalid_files) > 20:
            print(f"  ... and {len(invalid_files) - 20} more", file=sys.stderr)
    if library is not None:
        library.accept_sanitized(sorted(rewritten))
        library.save()
        if write_library_index():
            print("Updated library index and catalog")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sanitize-only",
        action="store_true",
        help="skip upstream sync; only normalize/sanitize existing SKILL.md files in ./skills/ (there also move "
        "skills off reserved IDs and refresh provenance, index and catalog)",
    )
    parser.add_argument(
        "--index-only",
        action="store_true",
        help="regenerate library_index.json and docs/catalog.md from the local library",
    )
    parser.add_argument(
        "--target",
        type=Path,
        default=SKILLS_DEST,
        help="directory to sanitize when --sanitize-only is set (default: ./skills/)",
    )
    args = parser.parse_args(argv)

    if args.sanitize_only:
        return sanitize_only(args.target)
    if args.index_only:
        print("Updated library index and catalog" if write_library_index() else "Library index and catalog are current")
        return 0

    SKILLS_DEST.mkdir(parents=True, exist_ok=True)
    try:
        library = LibrarySources(SKILLS_DEST, LIBRARY_SOURCES_PATH)
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"Cannot safely load library provenance: {error}", file=sys.stderr)
        return 1
    before = sum(1 for p in SKILLS_DEST.iterdir() if p.is_dir())
    print(f"Skills before: {before}")
    stats: dict = {}
    try:
        with tempfile.TemporaryDirectory(prefix="awesome-skills-staging-") as tmpdir:
            if not sync_sources(Path(tmpdir).resolve(), stats, library):
                print(write_summary(stats, before, before))
                print("::error::Incomplete upstream sync. No changes applied.", file=sys.stderr)
                return 1
        retired = library.retire_superseded()
    except (OSError, ValueError, yaml.YAMLError, subprocess.CalledProcessError) as error:
        print(f"::error::Cannot sync upstream skills: {error}", file=sys.stderr)
        return 1
    library.save()
    problems = library_problems(SKILLS_DEST)
    if problems:
        for problem in problems[:50]:
            print(f"::error::skills/{problem}", file=sys.stderr)
        print(f"{len(problems)} library entries break installer rules; nothing should be committed.", file=sys.stderr)
        return 1
    try:
        if write_library_index():
            print("Updated library index and catalog")
    except (_installer().InstallError, OSError, ValueError) as error:
        print(f"::error::Could not regenerate {LIBRARY_INDEX_PATH.name}: {error}", file=sys.stderr)
        return 1
    after = sum(1 for p in SKILLS_DEST.iterdir() if p.is_dir())
    print()
    summary = write_summary(stats, before, after)
    if retired:
        summary += f"\n\nRetired {len(retired)} superseded skill IDs: {', '.join(retired)}"
    conflicts = library.conflicts()
    if conflicts:
        summary += "\n\nFrontmatter name conflicts (variants preserved):\n"
        summary += "\n".join(f"- `{name}`: {', '.join(ids)}" for name, ids in sorted(conflicts.items()))
    print(summary)
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        Path(step_summary).write_text(summary + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
