"""Source selection and review boundaries for the standalone research skills."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import sync_skills as sync


def put(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


@pytest.fixture
def reviewed(tmp_path, monkeypatch):
    """A package with the same layout policy as the selected source, with a fixture digest."""
    expected = tmp_path / "expected"
    library = sync.LibrarySources(tmp_path / "skills", tmp_path / "provenance.json")

    def setup(source):
        repo = tmp_path / source
        path, skill_id, _ = sync.REVIEWED_SKILLS[source]
        folder = repo / path
        text = f"---\nname: {skill_id}\ndescription: A test skill.\n---\nContent\n".encode()
        for root in [folder, expected]:
            put(root / "SKILL.md", text)
        put(repo / "LICENSE", b"repository license")
        if source == "anthropic-research":
            for root in [folder, expected]:
                put(root / "LICENSE.txt", b"skill license")
        else:
            put(expected / "LICENSE", b"repository license")
        if source == "drawio":
            put(folder / "LICENSE", b"repository license")
            for root in [folder, expected]:
                put(root / "data/SHAPE-INDEX-NOTICE.md", b"shape index")
            put(expected / "data/LICENSE-APACHE-2.0.txt", sync.APACHE_NOTICE.read_bytes())
        if source == "paper-writing":
            put(folder / sync.PAPER_EXCERPT, b"third-party text omitted from the package")
            put(expected / sync.PAPER_EXCERPT, sync.PAPER_ATTRIBUTION.encode("ascii"))
        if source == "scipilot":
            for root in [folder, expected]:
                for name in ("references/chart.md", "scripts/check.py", "requirements.txt"):
                    put(root / name, b"fixture")
        if path != ".":
            put(repo / "SKILL.md", b"Another skill at the repository root")
        put(repo / "README.md", b"unrelated material")
        put(repo / "other/SKILL.md", b"do not collect this either")
        digest = sync.skill_tree_digest(expected)
        monkeypatch.setitem(sync.REVIEWED_SKILLS, source, (path, skill_id, digest))
        monkeypatch.setattr(sync, "UPSTREAMS", [("https://example.org/project.git", source, "fixture")])
        monkeypatch.setattr(sync, "shallow_clone", lambda _url, dest: dest == repo)

        def run(revision):
            stats = {}
            monkeypatch.setattr(sync, "run", lambda *_a, **_kw: SimpleNamespace(stdout=revision))
            sync.sync_sources(tmp_path, stats, library)
            return stats[source]

        return library, repo, folder, run

    return setup


@pytest.mark.parametrize("source", sorted(sync.REVIEWED_SKILLS))
def test_packaged_content_includes_only_the_expected_material(reviewed, source):
    library, _, _, run = reviewed(source)
    path, skill_id, digest = sync.REVIEWED_SKILLS[source]
    assert run("first")["new"] == 1
    assert run("second")["deduplicated"] == 1
    assert list(library.entries) == [skill_id]
    assert sync.skill_tree_digest(library.skills_dest / skill_id) == digest
    assert library.entries[skill_id]["origins"] == [
        {"repository": "https://example.org/project.git", "path": path, "revision": "first", "current": True}
    ]


@pytest.mark.parametrize("change", ["missing", "license", "payload", "extra", "link"])
def test_unreviewed_changes_never_replace_a_previous_copy(reviewed, capsys, change):
    library, repo, folder, run = reviewed("humanizer")
    assert run("first")["new"] == 1
    if change == "missing":
        (folder / "SKILL.md").unlink()
    elif change == "license":
        put(repo / "LICENSE", b"new terms")
    elif change == "payload":
        put(folder / "SKILL.md", (folder / "SKILL.md").read_bytes() + b"new content")
    elif change == "extra":
        put(folder / "scripts/new.py", b"script")
    else:
        folder.rename(repo.parent / "external")
        try:
            folder.symlink_to(repo.parent / "external", target_is_directory=True)
        except OSError:
            pytest.skip("directory symlinks unavailable")
    assert run("second")["rejected"] == 1
    assert "REJECTED skills/humanizer" in capsys.readouterr().err
    assert list(library.entries) == ["humanizer"]
    assert library.entries["humanizer"]["origins"][0]["revision"] == "first"
    assert sync.skill_tree_digest(library.skills_dest / "humanizer") == sync.REVIEWED_SKILLS["humanizer"][2]
