#!/usr/bin/env python3
"""Search the awesome-skills library offline: read-only, standard library only, no git.

The routers run it through the launcher the installer writes (`awesome-skills search WORDS`).
It reads library_index.json next to its own directory and matches every word against each
skill's ID, frontmatter name and description, treating '-', '_', '/' and spaces alike. Matches
are ranked (exact ID first, then relevance, with preference for installed and curated skills) and printed as
`ID - description`, at most --limit of them. With --state and --client, the IDs that client
shows the model are marked [visible], for Codex each match gets its installed SKILL.md, and for
Claude Code a match with no installed copy says so.
Exit status: 0 with matches, 1 with none, 2 on a usage or index error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

INDEX = Path(__file__).resolve().parent.parent / "library_index.json"
INDEX_SCHEMA = 2
STATE_SCHEMA = 1
SELECTION_VERSION = 2
SEPARATORS = re.compile(r"[-_/\s]+")
LIMIT, MAX_LIMIT, WIDTH = 12, 50, 150


def words(text: str) -> list[str]:
    return SEPARATORS.sub(" ", text.lower()).split()


def score(query: list[str], skill_id: str, info: dict) -> int | None:
    """None unless every word occurs in the ID, name or description; higher ranks first."""
    head = " " + " ".join(words(f"{skill_id} {info.get('name', '')}")) + " "
    body = " " + " ".join(words(str(info.get("description", "")))) + " "
    if not all(word in head or word in body for word in query):
        return None
    points = 1000 if query and query in (words(skill_id), words(info.get("name", ""))) else 0
    for word in query:
        # Inside another word ("RNA" in "journalism") a match counts least; one may end a compound name
        # ("ligandmpnn"). Prose has punctuation: "(RNA, DNA)".
        points += 20 * (f" {word} " in head) + 10 * (f" {word}" in head or f"{word} " in head) + (word in head)
        starts = re.search(rf"(?<!\w){re.escape(word)}", body) is not None
        points += 3 * (f" {word} " in body) + 4 * starts + (word in body)
    return points


def read_state(directory: Path | None, client: str | None) -> dict:
    if directory is None or client is None:
        return {}
    try:
        value = json.loads((directory / f"{client}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if (
        not isinstance(value, dict)
        or value.get("schema") != STATE_SCHEMA
        or value.get("client") != client
        or value.get("selection_version") != SELECTION_VERSION
        or not isinstance(value.get("managed"), dict)
    ):
        return {}
    return value


def installed_path(state: dict, skill_id: str) -> Path | None:
    """Use only the recorded copy. Another tool may own the same ID in a different root."""
    record = state.get("managed", {}).get(skill_id)
    if not isinstance(record, dict) or record.get("invocation") not in ("auto", "manual"):
        return None
    slot = record.get("root", 0)
    if slot not in (0, 1):
        return None
    root = state.get("destination2" if slot else "destination")
    if not isinstance(root, str) or not Path(root).is_absolute():
        return None
    path = Path(root) / skill_id / "SKILL.md"
    return path if path.is_file() else None


def display(path: Path) -> str:
    """Without the extended-length prefix of a saved Windows path: PowerShell's -Path rejects it."""
    text = str(path)
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    return text[4:] if text.startswith("\\\\?\\") else text


def shorten(text: str) -> str:
    text = "".join(c if c.isprintable() else " " for c in str(text))  # upstream text: no terminal controls
    text = " ".join(text.split())
    return text if len(text) <= WIDTH else text[: WIDTH - 3].rstrip() + "..."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("words", nargs="*", metavar="WORD")
    parser.add_argument("--subset", help="restrict to one topic or source path, including descendants")
    parser.add_argument("--client", choices=["claude", "codex"], help="mark this client's visible skills")
    parser.add_argument("--state", type=Path, help="the installer's state directory")
    parser.add_argument("--limit", type=int, default=LIMIT, help=f"matches to print (at most {MAX_LIMIT})")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    query = words(" ".join(args.words))
    if not query and not args.subset:
        parser.error("give at least one word or --subset")
    try:
        index = json.loads(INDEX.read_text(encoding="utf-8"))
        if not isinstance(index, dict) or index.get("schema") != INDEX_SCHEMA:
            raise ValueError("unsupported library index")
        skills = index["skills"]
        groups = index.get("subsets", {})
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"awesome-skills search: cannot read {INDEX}: {error}", file=sys.stderr)
        return 2
    curated, selected = set(), set()
    for path, members in groups.items():
        if not path.startswith("catalog/"):
            curated.update(members)
        if args.subset and (path == args.subset or path.startswith(args.subset + "/")):
            selected.update(members)
    if args.subset and not selected:
        parser.error(f"unknown subset {args.subset!r}")
    state = read_state(args.state, args.client)

    def offered(entries: dict) -> dict:
        """The skills this client can get."""
        return {i: e for i, e in entries.items() if not args.client or args.client in e.get("clients", [args.client])}

    optional = offered(index.get("optional", {}) | state.get("optional", {}))
    skills = offered(skills) | optional
    managed = state.get("managed", {})
    ranked = []
    for skill_id, info in skills.items():
        if args.subset and skill_id not in selected:
            continue
        points = score(query, skill_id, info)
        if points is None:
            continue
        if query:
            if args.words == [skill_id]:
                points += 1000
            # Each is worth more than one word of the description (8).
            points += 10 * (skill_id in managed) + 9 * (skill_id in curated)
        ranked.append((-points, skill_id))
    ranked.sort()
    limit = max(1, min(args.limit, MAX_LIMIT))
    print(
        f"{len(ranked)} match(es) for {' '.join(args.words) or args.subset!r}"
        + (f"; the best {limit}:" if len(ranked) > limit else ":")
    )
    for _, skill_id in ranked[:limit]:
        path = installed_path(state, skill_id)
        mark = " [visible]" if path and managed[skill_id]["invocation"] == "auto" else ""
        if skill_id in optional:
            mark = " [optional]"
        print(f"{skill_id}{mark} - {shorten(skills[skill_id].get('description', ''))}")
        if skill_id in optional:
            print(f"  {optional[skill_id]['license']} / {shorten(optional[skill_id]['requires'])}")
        if args.client == "codex":
            print(f"  {display(path)}" if path else "  (not installed for Codex)")
        elif args.client == "claude" and args.state and not path:
            print("  (not installed for Claude Code)")
    if len(ranked) > limit:
        print(f"... {len(ranked) - limit} more; add a word to narrow the search")
    return 0 if ranked else 1


if __name__ == "__main__":
    raise SystemExit(main())
