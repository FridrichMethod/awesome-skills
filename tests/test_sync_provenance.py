"""Content conflicts must remain reviewable, with observed source provenance."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import sync_skills as ss


def skill(parent: Path, directory: str, name: str = "shared", body: str = "body") -> Path:
    root = parent / directory
    root.mkdir(parents=True)
    (root / "SKILL.md").write_text(f'---\nname: "{name}"\ndescription: Useful description.\n---\n{body}\n')
    return root


def origin(repository: str = "https://example.test/one.git", path: str = "skills/example", revision: str = "a") -> dict:
    return {"repository": repository, "path": path, "revision": revision, "current": True}


def library(tmp_path: Path) -> ss.LibrarySources:
    destination = tmp_path / "library"
    destination.mkdir(exist_ok=True)
    return ss.LibrarySources(destination, tmp_path / "library_sources.json")


def reload(index: ss.LibrarySources) -> ss.LibrarySources:
    index.save()
    return ss.LibrarySources(index.skills_dest, index.metadata_path)


def test_new_copy_records_actual_repository_revision_and_path(tmp_path: Path) -> None:
    index = library(tmp_path)
    source = skill(tmp_path / "incoming", "different-directory", "loader-name")
    source_origin = origin()
    skill_id, action = index.install(source, "one", source_origin)
    assert (skill_id, action) == ("different-directory", "new")
    index = reload(index)
    entry = index.entries[skill_id]
    assert entry["name"] == "loader-name"
    assert entry["digest"] == ss.skill_tree_digest(source)
    assert entry["origins"] == [source_origin]


def test_distinct_frontmatter_name_conflict_preserves_both_contents(tmp_path: Path, capsys) -> None:
    index = library(tmp_path)
    first = skill(tmp_path / "one", "one-dir", body="first content")
    second = skill(tmp_path / "two", "two-dir", body="second content")
    first_id, _ = index.install(first, "one", origin())
    second_id, _ = index.install(second, "two", origin("https://example.test/two.git"))
    assert second_id == "two-dir-two"
    assert ss.skill_tree_digest(index.skills_dest / first_id) == ss.skill_tree_digest(first)
    assert ss.skill_tree_digest(index.skills_dest / second_id) == ss.skill_tree_digest(second)
    assert ss.skill_frontmatter_name(index.skills_dest / second_id) == "shared"
    index = reload(index)
    assert index.entries[first_id]["conflicts"] == sorted([first_id, second_id])
    assert "NAME CONFLICT 'shared'" in capsys.readouterr().err


def test_deduplication_keeps_all_origins_and_is_idempotent(tmp_path: Path) -> None:
    index = library(tmp_path)
    first = skill(tmp_path / "one", "one-dir")
    second = skill(tmp_path / "two", "two-dir")
    first_id, _ = index.install(first, "one", origin())
    assert index.install(second, "two", origin("https://example.test/two.git")) == (first_id, "deduplicated")
    index = reload(index)
    snapshot = index.metadata_path.read_bytes()
    assert index.install(second, "two", origin("https://example.test/two.git", revision="b")) == (
        first_id,
        "deduplicated",
    )
    assert index.observed == {("https://example.test/two.git", "skills/example"): first_id}
    index.save()
    assert index.metadata_path.read_bytes() == snapshot
    assert len(index.entries[first_id]["origins"]) == 2
    assert len(list(index.skills_dest.iterdir())) == 1


def test_whole_tree_differs_even_when_skill_md_is_identical(tmp_path: Path) -> None:
    index = library(tmp_path)
    first = skill(tmp_path / "one", "example")
    second = skill(tmp_path / "two", "example")
    (first / "helper.py").write_text("old helper")
    (second / "helper.py").write_text("new helper")
    first_id, _ = index.install(first, "one", origin())
    second_id, action = index.install(second, "two", origin("https://example.test/two.git"))
    assert first_id != second_id and action == "new"
    assert "shared" in index.conflicts()


def test_upstream_can_update_its_own_unmodified_copy(tmp_path: Path) -> None:
    index = library(tmp_path)
    old = skill(tmp_path / "old", "example", body="old")
    new = skill(tmp_path / "new", "example", body="new")
    skill_id, _ = index.install(old, "one", origin())
    index = reload(index)
    assert index.install(new, "one", origin(revision="b")) == (skill_id, "updated")
    assert len(list(index.skills_dest.iterdir())) == 1
    assert index.entries[skill_id]["origins"][0]["revision"] == "b"


def test_revision_tracks_packaged_files_including_support_files(tmp_path: Path) -> None:
    index = library(tmp_path)
    candidate = skill(tmp_path / "incoming", "example")
    helper = candidate / "helper.py"
    helper.write_text("first\n")
    index.install(candidate, "one", origin())
    index = reload(index)
    baseline = index.metadata_path.read_bytes()
    index.install(candidate, "one", origin(revision="b"))
    index.save()
    assert index.metadata_path.read_bytes() == baseline
    helper.write_text("second\n")
    assert index.install(candidate, "one", origin(revision="c")) == ("example", "updated")
    index = reload(index)
    assert index.entries["example"]["origins"] == [origin(revision="c")]
    assert (index.skills_dest / "example/helper.py").read_text() == "second\n"


def test_distinct_paths_in_one_repository_do_not_override_each_other(tmp_path: Path) -> None:
    index = library(tmp_path)
    first = skill(tmp_path / "one", "example", body="path one")
    second = skill(tmp_path / "two", "example", body="path two")
    first_id, _ = index.install(first, "one", origin(path="one/example"))
    second_id, _ = index.install(second, "one", origin(path="two/example"))
    index = reload(index)
    updated = skill(tmp_path / "new", "example", body="updated path one")
    assert index.install(updated, "one", origin(path="one/example", revision="b")) == (first_id, "updated")
    assert ss.skill_tree_digest(index.skills_dest / second_id) == ss.skill_tree_digest(second)


def test_unregistered_directory_blocks_sync_without_adoption_or_replacement(tmp_path: Path) -> None:
    index = library(tmp_path)
    old = skill(index.skills_dest, "example")
    before = ss.skill_tree_digest(old)
    with pytest.raises(ValueError, match="Unregistered skill: skills/example"):
        library(tmp_path)
    assert ss.skill_tree_digest(old) == before
    assert not index.metadata_path.exists()


def test_locally_modified_support_file_is_not_overwritten(tmp_path: Path) -> None:
    index = library(tmp_path)
    old = skill(tmp_path / "old", "example")
    skill_id, _ = index.install(old, "one", origin())
    (index.skills_dest / skill_id / "user.py").write_text("local change")
    index = reload(index)
    new = skill(tmp_path / "new", "example", body="new version")
    assert index.install(new, "one", origin(revision="b"))[0] != skill_id
    assert (index.skills_dest / skill_id / "user.py").read_text() == "local change"
    assert index.entries[skill_id]["locally_modified"] is True


def test_shared_copy_is_preserved_when_one_source_advances(tmp_path: Path) -> None:
    index = library(tmp_path)
    old = skill(tmp_path / "old", "example")
    skill_id, _ = index.install(old, "one", origin())
    index.install(old, "two", origin("https://example.test/two.git"))
    index = reload(index)
    new = skill(tmp_path / "new", "example", body="new version")
    new_id, action = index.install(new, "one", origin(revision="b"))
    assert action == "new" and new_id != skill_id
    origins = index.entries[skill_id]["origins"]
    assert origins[0]["current"] is False
    assert origins[1]["current"] is True
    assert ss.skill_tree_digest(index.skills_dest / skill_id) == ss.skill_tree_digest(old)


def test_shared_sources_can_split_and_converge_across_syncs(tmp_path: Path) -> None:
    index = library(tmp_path)
    old = skill(tmp_path / "old", "example")
    new = skill(tmp_path / "new", "example", body="new version")
    second = "https://example.test/two.git"
    shared, _ = index.install(old, "one", origin())
    index.install(old, "two", origin(second))
    index = reload(index)

    # Source two is unavailable. Its content must survive this run.
    split, _ = index.install(new, "one", origin(revision="b"))
    assert index.retire_superseded() == []
    assert index.entries[shared]["origins"] == [origin(second)]
    index = reload(index)
    assert set(index.actual) == {shared, split}

    assert index.install(new, "two", origin(second, revision="c")) == (split, "deduplicated")
    assert index.retire_superseded() == [shared]
    assert not (index.skills_dest / shared).exists()
    index = reload(index)
    assert set(index.actual) == set(index.entries) == {split}
    assert "conflicts" not in index.entries[split]
    assert index.entries[split]["origins"] == [origin(revision="b"), origin(second, revision="c")]
    assert index.retire_superseded() == []


def test_all_paths_of_a_shared_tree_diverge_in_one_sync(tmp_path: Path) -> None:
    index = library(tmp_path)
    old = skill(tmp_path / "old", "example")
    new = {path: skill(tmp_path / path, "example", body=f"new version of {path}") for path in ("b", "a")}
    shared, _ = index.install(old, "one", origin(path="a/example"))
    index.install(old, "one", origin(path="b/example"))
    index = reload(index)
    arrivals = [index.install(new[path], "one", origin(path=f"{path}/example", revision="b"))[0] for path in new]
    assert index.retire_superseded() == [shared]
    assert set(index.actual) == set(arrivals) and len(set(arrivals)) == 2
    assert index.retire_superseded() == []


def test_a_shared_tree_keeps_its_id_while_all_its_paths_deliver_the_same_update(tmp_path, monkeypatch):
    bodies = {}

    def clone(_url, destination):
        for path, body in bodies.items():
            skill(destination / path, "example", body=body)
        return True

    monkeypatch.setattr(ss, "shallow_clone", clone)
    monkeypatch.setattr(ss, "UPSTREAMS", [(origin()["repository"], "one", "fixture")])

    def sync(revision, **update):
        bodies.update(update)
        monkeypatch.setattr(ss, "run", lambda *_a, **_kw: SimpleNamespace(stdout=revision))
        index = library(tmp_path)
        staging = tmp_path / revision
        staging.mkdir()
        assert ss.sync_sources(staging, {}, index)
        index.retire_superseded()
        return reload(index).entries

    def origins(paths, revision):
        return [origin(path=f"{path}/example", revision=revision) for path in paths]

    for body in ("first", "second", "third"):
        entries = sync(body, a=body, b=body, c=body)
        assert {k: v["origins"] for k, v in entries.items()} == {"example": origins("abc", body)}
    # One path moves ahead: the others still own the old tree, so the new one gets a variant.
    entries = sync("fourth", b="fourth")
    assert {k: v["origins"] for k, v in entries.items()} == {
        "example": origins("ac", "third"),
        "example-one": origins("b", "fourth"),
    }


def test_weekly_sync_publishes_only_current_ids_after_deduplication(tmp_path, monkeypatch):
    index = library(tmp_path)
    old = skill(tmp_path / "old", "example")
    new = skill(tmp_path / "new", "example", body="new version")
    first, _ = index.install(old, "one", origin())
    second, _ = index.install(new, "two", origin("https://example.test/two.git"))
    index.save()
    published = tmp_path / "library_index.json"
    monkeypatch.setattr(ss, "SKILLS_DEST", index.skills_dest)
    monkeypatch.setattr(ss, "LIBRARY_SOURCES_PATH", index.metadata_path)
    monkeypatch.setattr(ss, "LIBRARY_INDEX_PATH", published)
    monkeypatch.setattr(ss, "UPSTREAMS", [(origin()["repository"], "one", "fixture")])
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    def clone(_url, destination):
        skill(destination / "skills", "example", body="new version")
        return True

    monkeypatch.setattr(ss, "shallow_clone", clone)
    monkeypatch.setattr(ss, "run", lambda *_a, **_kw: SimpleNamespace(stdout="b"))
    assert ss.main([]) == 0
    assert not (index.skills_dest / first).exists()
    assert set(json.loads(published.read_text())["skills"]) == {second}
    assert set(json.loads(index.metadata_path.read_text())) == {second}


def test_concurrent_edit_during_retirement_is_restored(tmp_path, monkeypatch):
    index = library(tmp_path)
    old = skill(tmp_path / "old", "example")
    new = skill(tmp_path / "new", "example", body="new version")
    first, _ = index.install(old, "one", origin())
    index.install(new, "two", origin("https://example.test/two.git"))
    index.install(new, "one", origin(revision="b"))
    root = index.skills_dest / first
    rename = Path.rename

    def edit_then_rename(source, destination):
        if source == root:
            (root / "local.txt").write_text("late edit")
        return rename(source, destination)

    monkeypatch.setattr(Path, "rename", edit_then_rename)
    with pytest.raises(ValueError, match="tree changed during retirement"):
        index.retire_superseded()
    assert (root / "local.txt").read_text() == "late edit"
    assert first in index.entries


@pytest.mark.parametrize("protected", ["late-edit", "changed-successor", "link", "unobserved"])
def test_retirement_requires_fresh_observation_and_both_unchanged_trees(tmp_path: Path, protected: str) -> None:
    index = library(tmp_path)
    old = skill(tmp_path / "old", "example")
    new = skill(tmp_path / "new", "example", body="new version")
    shared, _ = index.install(old, "one", origin())
    replacement, _ = index.install(new, "two", origin("https://example.test/two.git"))
    index = reload(index)
    index.install(new, "one", origin(revision="b"))
    root = index.skills_dest / shared
    if protected == "unobserved":
        index = reload(index)
    elif protected == "late-edit":
        (root / "user.txt").write_text("local change")
    elif protected == "changed-successor":
        (index.skills_dest / replacement / "user.txt").write_text("local change")
    elif protected == "link":
        root.rename(tmp_path / "moved")
        try:
            root.symlink_to(tmp_path / "moved", target_is_directory=True)
        except OSError:
            pytest.skip("directory symlinks unavailable")
    before = ss.skill_tree_digest(root)
    assert index.retire_superseded() == []
    assert ss.skill_tree_digest(root) == before
    assert set(index.entries) == {shared, replacement}


def test_edit_after_initial_scan_is_rechecked_before_replacement(tmp_path: Path) -> None:
    index = library(tmp_path)
    old = skill(tmp_path / "old", "example")
    skill_id, _ = index.install(old, "one", origin())
    index = reload(index)
    (index.skills_dest / skill_id / "late-edit.txt").write_text("edited while sync ran")
    new = skill(tmp_path / "new", "example", body="new version")
    assert index.install(new, "one", origin(revision="b"))[0] != skill_id
    assert (index.skills_dest / skill_id / "late-edit.txt").read_text() == "edited while sync ran"


def test_symlink_and_unknown_directory_are_not_replaced(tmp_path: Path) -> None:
    index = library(tmp_path)
    external = skill(tmp_path / "external", "first-party")
    (index.skills_dest / "example").symlink_to(external, target_is_directory=True)
    (index.skills_dest / "unknown").mkdir()
    (index.skills_dest / "unknown" / "user.txt").write_text("owned by user")
    with pytest.raises(ValueError, match="Linked skill"):
        library(tmp_path)
    one = skill(tmp_path / "one", "example")
    two = skill(tmp_path / "two", "unknown", name="different")
    assert index.install(one, "one", origin())[0] != "example"
    assert index.install(two, "two", origin(path="skills/unknown"))[0] != "unknown"
    assert (index.skills_dest / "example").is_symlink()
    assert (index.skills_dest / "unknown" / "user.txt").read_text() == "owned by user"


def test_tree_digest_includes_paths_empty_directories_and_executable_bits(tmp_path: Path) -> None:
    root = skill(tmp_path, "example")
    baseline = ss.skill_tree_digest(root)
    (root / "empty").mkdir()
    assert ss.skill_tree_digest(root) != baseline
    baseline = ss.skill_tree_digest(root)
    os.chmod(root / "SKILL.md", 0o755)
    assert ss.skill_tree_digest(root) != baseline


@pytest.mark.parametrize(
    ("skill_id", "origins"),
    [("../escape", [origin()]), ("..", [origin()]), ("example", []), ("example", [origin(revision="")])],
)
def test_bad_manifest_fails_closed(tmp_path: Path, skill_id: str, origins: list) -> None:
    metadata = tmp_path / "library_sources.json"
    metadata.write_text(json.dumps({skill_id: {"origins": origins}}))
    with pytest.raises(ValueError, match="Invalid library provenance"):
        ss.LibrarySources(tmp_path / "library", metadata)


def test_sync_pipeline_filters_and_sanitizes_before_comparing(tmp_path: Path, monkeypatch) -> None:
    index = library(tmp_path)
    staging = tmp_path / "staging"
    staging.mkdir()

    def clone(_url: str, destination: Path) -> bool:
        root = skill(destination, "example")
        (root / "SKILL.md").write_text("---\nname: shared\ndescription: words: need quoting\n---\nbody\n")
        (root / ".gitattributes").write_text("*.bin filter=lfs")
        (root / "vector.bin").write_text("LFS pointer fixture")
        (root / "helper.pyc").write_text("do not copy")
        (root / "large.txt").write_text("x" * 201)
        for folder in ("node_modules", "__pycache__"):
            (root / folder).mkdir()
            (root / folder / "cached.js").write_text("do not copy")
        (root / "repo" / "dataset").mkdir(parents=True)
        (root / "repo" / "dataset" / "blob.txt").write_text("do not copy")
        (root / "submodule").mkdir()
        return True

    monkeypatch.setattr(ss, "shallow_clone", clone)
    monkeypatch.setattr(ss, "run", lambda *_args, **_kwargs: SimpleNamespace(stdout="fixture-revision\n"))
    stats: dict = {}
    monkeypatch.setattr(ss, "UPSTREAMS", [("https://example.test/one.git", "one", "fixture")])
    monkeypatch.setattr(ss, "MAX_FILE_BYTES", 200)
    assert ss.sync_sources(staging, stats, index)
    destination = index.skills_dest / "example"
    # Git cannot ship the folder that the filters emptied. One that upstream left empty stays, so
    # the digest check stops a skill that lacks its submodule.
    assert {p.name for p in destination.iterdir()} == {"SKILL.md", "submodule"}
    assert 'description: "words: need quoting"' in (destination / "SKILL.md").read_text()
    assert index.entries["example"]["origins"][0]["revision"] == "fixture-revision"
    assert stats["one"]["frontmatter_normalized"] == 1
