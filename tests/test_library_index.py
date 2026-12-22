"""The committed library_index.json must describe skills/ exactly as the installer reads it."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from scripts import install_skills as installer
from scripts import sync_skills

ROOT = Path(__file__).resolve().parents[1]
WINDOWS_INVALID = re.compile(r'[<>:"|?*\x00-\x1f\\]|[. ]$|^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$', re.IGNORECASE)


def test_committed_index_matches_the_skill_tree():
    expected = sync_skills.index_text(sync_skills.build_index(ROOT / "skills"))
    actual = (ROOT / installer.INDEX).read_text(encoding="utf-8")
    assert actual == expected, "regenerate it: python scripts/sync_skills.py --index-only"


def test_catalog_covers_the_tree_and_starter_is_curated():
    index = installer.read_json(ROOT / installer.INDEX, {})
    groups = installer.subset_groups(index["subsets"])
    assert "archive" not in groups
    assert groups["catalog"] == set(index["skills"])
    topics = set().union(*(groups[name] for name in ("bio", "ml", "research", "general")))
    assert groups["starter"] <= topics <= groups["catalog"]
    assert groups["general/documents"] == {"docx", "pdf", "pptx", "xlsx"}
    assert {"peft", "tensorboard", "pytorch-fsdp2"} <= groups["ml/training"]
    assert len({index["skills"][i]["name"].casefold() for i in topics}) == len(topics)


def test_the_index_limits_exactly_the_skills_of_a_limited_source():
    index = installer.read_json(ROOT / installer.INDEX, {})["skills"]
    limits = {sync_skills.STANDALONE_SKILLS[source][1]: only for source, only in sync_skills.CLIENTS.items()}
    assert {i: info["clients"] for i, info in index.items() if "clients" in info} == limits
    assert limits["drawio-skill"] == ["codex"], "its license grants no rights to Anthropic's products"


def test_topics_follow_the_exact_current_source_and_reject_missing_or_ambiguous_origins(monkeypatch):
    monkeypatch.setattr(sync_skills, "UPSTREAMS", [("repo", "source", "")])
    config = {"topics": {"tools": ["source/path"]}, "catalog": {"general": ["source"]}}
    origin = {"repository": "repo", "path": "path", "current": True, "revision": "a"}
    provenance = {"new": {"origins": [origin]}}
    skills = {i: {"name": "shared"} for i in provenance}
    groups = sync_skills.build_subsets(config, provenance, skills)
    assert groups["tools"] == groups["catalog/general/source"] == ["new"]
    config["topics"]["tools"] = ["source/unknown"]
    with pytest.raises(ValueError, match="one current ID"):
        sync_skills.build_subsets(config, provenance, skills)
    config["topics"]["tools"] = ["source/path"]
    provenance["other"] = {"origins": [origin]}
    skills["other"] = {"name": "shared"}
    with pytest.raises(ValueError, match="one current ID"):
        sync_skills.build_subsets(config, provenance, skills)


@pytest.mark.parametrize(
    "record",
    [
        {},
        {"origins": [{"repository": "repo", "path": "path", "current": True}]},
        {"origins": [{"repository": "repo", "path": "path", "revision": "a", "current": False}]},
        {"origins": [{"repository": "removed", "path": "path", "revision": "a", "current": True}]},
        {
            "origins": [{"repository": "repo", "path": "path", "revision": "a", "current": True}],
            "locally_modified": True,
        },
    ],
)
def test_unverified_skills_stop_publication_instead_of_creating_an_archive(monkeypatch, record):
    monkeypatch.setattr(sync_skills, "UPSTREAMS", [("repo", "source", "")])
    config = {"topics": {}, "catalog": {"general": ["source"]}}
    with pytest.raises(ValueError, match="review-me"):
        sync_skills.build_subsets(config, {"review-me": record}, {"review-me": {"name": "demo"}})


def test_provenance_cannot_outlive_its_skill_directory(monkeypatch):
    monkeypatch.setattr(sync_skills, "UPSTREAMS", [("repo", "source", "")])
    config = {"topics": {}, "catalog": {"general": ["source"]}}
    with pytest.raises(ValueError, match="Missing skill directories.*gone"):
        sync_skills.build_subsets(config, {"gone": {}}, {})


def test_published_ids_use_readable_short_names_and_unique_client_commands():
    index = installer.read_json(ROOT / installer.INDEX, {})
    assert index["schema"] == installer.INDEX_SCHEMA
    assert all(re.fullmatch("[a-z0-9]+(?:-[a-z0-9]+)*", k) and len(k) <= 64 for k in index["skills"])
    library = installer.Library()
    # Stand in for distinct Git trees so an accidental alias is always reported.
    library.skills = {k: dict(info, tree=k) for k, info in index["skills"].items()}
    library.configure_aliases()
    groups = installer.subset_groups(index["subsets"])
    selected = set().union(*(groups[k] for k in ("bio", "ml", "research", "general")))
    assert {"pymol", "academic-humanizer", "scientific-writing", "peer-review", "literature-search-arxiv"} <= selected
    for client in ("codex", "claude"):
        desired, conflicts, _ = installer.desired_entries(client, sorted(selected), ["@all"], library, {})
        assert not conflicts
        assert desired.keys() == {i for i in library.skills if library.offers(client, i)}
        assert len({v["name"].casefold() for v in desired.values()}) == len(desired)
        assert all(v["name"] == k or v["name"].casefold() not in desired for k, v in desired.items())


def test_every_library_name_reads_the_same_without_pyyaml():
    """A remote install checks each copy's name with the standard-library reader against the index."""
    index = installer.read_json(ROOT / installer.INDEX, {})["skills"]
    names = {}
    for skill_id in installer.skill_ids(ROOT / "skills"):
        try:
            names[skill_id] = installer.frontmatter_name(
                (ROOT / "skills" / skill_id / "SKILL.md").read_bytes(), skill_id
            )
        except installer.InstallError as error:
            names[skill_id] = str(error)
    differing = {skill_id: name for skill_id, name in names.items() if name != index[skill_id]["name"]}
    assert not differing, list(differing.items())[:20]


def test_sync_writes_the_index_only_when_it_changes(tmp_path):
    skills = tmp_path / "skills"
    (skills / "alpha").mkdir(parents=True)
    (skills / "alpha/SKILL.md").write_text("---\nname: alpha\ndescription: First.\n---\n")
    (skills / ".hidden").mkdir()
    index = tmp_path / installer.INDEX
    assert sync_skills.write_library_index(skills, index)
    assert json.loads(index.read_text())["schema"] == installer.INDEX_SCHEMA
    first = index.stat().st_mtime_ns
    assert not sync_skills.write_library_index(skills, index)
    assert index.stat().st_mtime_ns == first
    (skills / "beta").mkdir()
    (skills / "beta/SKILL.md").write_text("---\nname: beta\ndescription: Second.\n---\n")
    assert sync_skills.write_library_index(skills, index)
    assert sync_skills.build_index(skills)["skills"] == {
        "alpha": {"name": "alpha", "description": "First."},
        "beta": {"name": "beta", "description": "Second."},
    }
    assert index.read_text(encoding="utf-8") == sync_skills.index_text(sync_skills.build_index(skills))


def test_skill_paths_check_out_on_windows():
    """Git on Windows refuses reserved or invalid names and collapses case-only differences."""
    paths = [p.relative_to(ROOT).as_posix() for p in (ROOT / "skills").rglob("*")]
    invalid = [p for p in paths if any(WINDOWS_INVALID.search(part) for part in p.split("/"))]
    assert not invalid, invalid[:20]
    folded = {}
    collisions = [p for p in paths if folded.setdefault(p.lower(), p) != p]
    assert not collisions, collisions[:20]


def test_committed_library_passes_the_sync_rules():
    """What the weekly sync would refuse to commit: portability, name parity, frontmatter Claude
    Code cannot parse, skills the installer could not hide, and reserved IDs."""
    assert sync_skills.library_problems(ROOT / "skills") == []


def test_committed_library_holds_nothing_the_sync_leaves_out():
    """A recorded path that is excluded stops the next sync, and a filtered file would change its digest."""
    names = {url: name for url, name, _ in sync_skills.UPSTREAMS}
    records = installer.read_json(ROOT / installer.PROVENANCE, {})
    origins = [(names[o["repository"]], o["path"]) for entry in records.values() for o in entry["origins"]]
    assert [o for o in origins if o[1] in sync_skills.EXCLUDE.get(o[0], ())] == []
    files = [p.relative_to(ROOT) for p in (ROOT / "skills").rglob("*") if p.is_file()]
    assert [p.as_posix() for p in files if sync_skills.should_skip_path(p, set())] == []


def test_committed_provenance_digests_match_the_skill_tree():
    """A recorded digest that drifted from its tree would mark the copy locally modified, and the
    next sync would add a duplicate variant instead of updating or deduplicating it."""
    provenance = json.loads((ROOT / installer.PROVENANCE).read_text(encoding="utf-8"))
    ids = installer.skill_ids(ROOT / "skills")
    assert sorted(provenance) == ids
    drifted = [
        skill_id
        for skill_id in ids
        if not provenance[skill_id].get("locally_modified")
        and provenance[skill_id]["digest"] != sync_skills.skill_tree_digest(ROOT / "skills" / skill_id)
    ]
    assert not drifted, drifted[:20]


def flush_quoted_lines(text: str) -> str:
    """The shape canonicalization B repairs: every line of a multi-line quoted scalar at column 0."""
    lines = text.split("\n")
    for token in yaml.scan(text):
        if isinstance(token, yaml.ScalarToken) and token.style in ('"', "'"):
            for row in range(token.start_mark.line + 1, token.end_mark.line + 1):
                lines[row] = lines[row].lstrip(" ")
    return "\n".join(lines)


@pytest.mark.parametrize("quote", ['"', "'"])
def test_flush_quoted_lines_exercises_multiline_repair(quote):
    text = f"name: example\ndescription: {quote}first\n  second{quote}"
    flush = flush_quoted_lines(text)
    assert flush != text
    assert sync_skills._indent_flow_lines(flush) == text
    assert yaml.safe_load(flush) == yaml.safe_load(text)


def test_canonicalization_b_reads_every_library_frontmatter_the_same():
    """For every SKILL.md: PyYAML's whole frontmatter and the standard-library name stay the same
    when B repairs the column-0 form of each multi-line quoted scalar, and B leaves no line that
    Claude Code would reject."""
    for skill_id in installer.skill_ids(ROOT / "skills"):
        text = installer.frontmatter((ROOT / "skills" / skill_id / "SKILL.md").read_bytes(), skill_id)
        assert sync_skills._indent_flow_lines(text) == text, skill_id
        flush = flush_quoted_lines(text)
        if flush == text:
            continue
        repaired = sync_skills._indent_flow_lines(flush)
        assert sync_skills._shallow_flow_lines(repaired) == [], skill_id
        for variant in (flush, repaired):
            assert yaml.safe_load(variant) == yaml.safe_load(text), skill_id
            assert installer.NameReader(variant).read() == installer.NameReader(text).read(), skill_id
