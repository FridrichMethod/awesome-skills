"""Check first-party documentation in a checkout or a staged weekly export."""

import json
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

from scripts import install_skills as installer
from scripts.sync_skills import UPSTREAMS

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
INDEX = json.loads((ROOT / installer.INDEX).read_bytes())
README = (ROOT / "README.md").read_text(encoding="utf-8")
BOOTSTRAP = "curl -fsSL https://raw.githubusercontent.com/FridrichMethod/awesome-skills/main/install.sh | bash"


def test_first_command_opens_the_menu():
    lead, fence, body = README.partition("```bash\n")
    assert fence and body.partition("\n```")[0] == BOOTSTRAP
    # The wordmark may replace the title. Keep badges and sections below the command.
    lead = re.sub(r"^# !\[awesome-skills\]\(docs/assets/[\w.-]+\.svg\)$", "", lead, count=1, flags=re.M)
    assert "```" not in lead and "## " not in lead and "![" not in lead
    assert BOOTSTRAP in (DOCS / "install.md").read_text(encoding="utf-8")


def test_examples_match_the_catalog():
    examples = re.findall(r"\[`([\w-]+)`\]\(skills/([^/]+)/SKILL.md\)", README)
    assert examples
    for label, skill_id in examples:
        assert label == skill_id and skill_id in INDEX["skills"]
    starter = set(INDEX["subsets"]["starter"])
    assert len(starter) == 8
    invocations = re.findall(r"`(?:\$|/)([\w-]+)", README.partition("## Try it")[2])
    assert invocations and set(invocations) <= starter | {installer.ROUTER}


def test_documented_options_and_profiles_match_the_installer(capsys):
    reference = (DOCS / "reference.md").read_text(encoding="utf-8")
    options = reference.split("## Options\n", 1)[1].split("\n## ", 1)[0]
    with pytest.raises(SystemExit) as stopped:
        installer.main(["--help"])
    assert stopped.value.code == 0
    # The usage line can contain the test runner's own flags, e.g. python -m pytest.
    flags = [line for line in capsys.readouterr().out.splitlines() if line.startswith("  -")]
    public = set(re.findall(r"(?<![\w-])--?[a-z][a-z-]*", "\n".join(flags)))
    documented = set(re.findall(r"`(--?[a-z][a-z-]*)", options))
    assert public == documented
    guide = (DOCS / "install.md").read_text(encoding="utf-8")
    for profile in installer.PROFILES:
        assert f"`{profile}`" in options
        assert f"`{profile}`" in guide
    assert set(re.findall(r"--profile ([a-z-]+)", guide)) <= installer.PROFILES.keys()


def test_sources_include_all_bundled_and_optional_repositories():
    sources = (DOCS / "sources.md").read_text(encoding="utf-8")
    urls = {url for url, _, _ in UPSTREAMS} | {entry["repository"] for entry in INDEX["optional"].values()}
    missing = sorted(url for url in urls if url.removesuffix(".git") not in sources)
    assert not missing


def markdown_prose(path):
    text = path.read_text(encoding="utf-8")
    return re.sub(r"^```[^\n]*\n.*?^```[ \t]*$", "", text, flags=re.M | re.S)


def heading_ids(path):
    headings = re.findall(r"^#{1,6} +(.+)$", markdown_prose(path), re.M)
    return {re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-") for title in headings}


def test_local_documentation_links_and_headings():
    pages = [*ROOT.glob("*.md"), *DOCS.rglob("*.md"), *(ROOT / ".github").rglob("*.md")]
    missing = []
    for page in pages:
        for href in re.findall(r"\]\(([^\s)]+)\)", markdown_prose(page)):
            url = urlsplit(href)
            if url.scheme or url.netloc:
                continue
            target = (page.parent / unquote(url.path)).resolve() if url.path else page
            if not target.is_relative_to(ROOT) or not target.exists():
                missing.append((str(page.relative_to(ROOT)), href))
            elif url.fragment and unquote(url.fragment) not in heading_ids(target):
                missing.append((str(page.relative_to(ROOT)), href))
    assert not missing
