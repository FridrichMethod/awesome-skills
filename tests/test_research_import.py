"""Source selection, automatic updates and license checks for the standalone skills."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import sync_skills as sync

ROOT = Path(__file__).resolve().parents[1]


def put(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def license_text(source: str, holder: str | None = None) -> bytes:
    """The packaged notice, whose terms are approved, with its own copyright lines or a fixture one."""
    name = "LICENSE.txt" if source == "anthropic-research" else "LICENSE"
    data = (ROOT / "skills" / sync.STANDALONE_SKILLS[source][1] / name).read_bytes()
    if holder is None:
        return data
    lines = data.decode("utf-8").splitlines(keepends=True)
    return "".join(f"Copyright (c) {holder}\n" if x.startswith("Copyright") else x for x in lines).encode()


@pytest.fixture
def standalone(tmp_path, monkeypatch):
    """An upstream with the same layout policy as the selected source, and the package it should produce."""
    expected = tmp_path / "expected"
    library = sync.LibrarySources(tmp_path / "skills", tmp_path / "provenance.json")

    def setup(source):
        repo = tmp_path / source
        path, skill_id = sync.STANDALONE_SKILLS[source]
        notice = license_text(source)
        folder = repo / path
        text = f"---\nname: {skill_id}\ndescription: A test skill.\n---\nContent\n".encode()
        for root in [folder, expected]:
            put(root / "SKILL.md", text)
        put(repo / "LICENSE", notice)
        if source == "anthropic-research":
            for root in [folder, expected]:
                put(root / "LICENSE.txt", notice)
        else:
            put(expected / "LICENSE", notice)
        if source == "drawio":
            put(folder / "LICENSE", notice)
            for root in [folder, expected]:
                put(root / sync.SHAPE_INDEX_NOTICE, b"shape index")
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
        monkeypatch.setattr(sync, "UPSTREAMS", [("https://example.org/project.git", source, "fixture")])
        monkeypatch.setattr(sync, "shallow_clone", lambda _url, dest: dest == repo)

        def run(revision):
            stats = {}
            monkeypatch.setattr(sync, "run", lambda *_a, **_kw: SimpleNamespace(stdout=revision))
            sync.sync_sources(tmp_path, stats, library)
            return stats[source]

        return library, repo, folder, run

    setup.expected = expected
    return setup


@pytest.mark.parametrize("source", sorted(sync.STANDALONE_SKILLS))
def test_packaged_content_includes_only_the_expected_material(standalone, source):
    library, _, _, run = standalone(source)
    path, skill_id = sync.STANDALONE_SKILLS[source]
    assert run("first")["new"] == 1
    assert run("second")["deduplicated"] == 1
    assert list(library.entries) == [skill_id]
    assert sync.skill_tree_digest(library.skills_dest / skill_id) == sync.skill_tree_digest(standalone.expected)
    assert library.entries[skill_id]["origins"] == [
        {"repository": "https://example.org/project.git", "path": path, "revision": "first", "current": True}
    ]


@pytest.mark.parametrize("source", sorted(sync.STANDALONE_SKILLS))
def test_upstream_content_updates_without_a_pin(standalone, source):
    library, _, folder, run = standalone(source)
    _, skill_id = sync.STANDALONE_SKILLS[source]
    assert run("first")["new"] == 1
    put(folder / "SKILL.md", (folder / "SKILL.md").read_bytes() + b"new content\n")
    stats = run("second")
    assert (stats["updated"], stats["rejected"]) == (1, 0)
    assert list(library.entries) == [skill_id]
    assert library.entries[skill_id]["origins"][0]["revision"] == "second"
    installed = library.skills_dest / skill_id
    assert (installed / "SKILL.md").read_bytes().endswith(b"new content\n")
    assert library.entries[skill_id]["digest"] == sync.skill_tree_digest(installed)


@pytest.mark.parametrize("source", ["humanizer", "drawio"])
def test_a_new_copyright_line_updates_the_packaged_notice(standalone, source):
    library, repo, _, run = standalone(source)
    _, skill_id = sync.STANDALONE_SKILLS[source]
    assert run("first")["new"] == 1
    renewed = license_text(source, holder="2025-2027 New Maintainer")
    put(repo / "LICENSE", renewed)
    stats = run("second")
    assert stats["rejected"] == 0
    # draw.io carries its own copy, so a change to the repository notice alone does not touch it.
    current = license_text(source) if source == "drawio" else renewed
    assert (library.skills_dest / skill_id / "LICENSE").read_bytes() == current


@pytest.mark.parametrize(
    ("source", "change"),
    [
        ("humanizer", "missing"),
        ("humanizer", "no-license"),
        ("humanizer", "terms"),
        ("humanizer", "link"),
        ("drawio", "skill-terms"),
        ("drawio", "attribution"),
        ("paper-writing", "excerpt"),
        ("anthropic-research", "skill-terms"),
    ],
)
def test_rejected_changes_never_replace_a_previous_copy(standalone, capsys, source, change):
    library, repo, folder, run = standalone(source)
    path, skill_id = sync.STANDALONE_SKILLS[source]
    assert run("first")["new"] == 1
    before = sync.skill_tree_digest(library.skills_dest / skill_id)
    changed = license_text(source) + b"Commercial use requires a separate agreement.\n"
    if change == "missing":
        (folder / "SKILL.md").unlink()
    elif change == "no-license":
        (repo / "LICENSE").unlink()
    elif change == "terms":
        put(repo / "LICENSE", changed)
    elif change == "skill-terms":
        put(folder / ("LICENSE.txt" if source == "anthropic-research" else "LICENSE"), changed)
    elif change == "attribution":
        (folder / sync.SHAPE_INDEX_NOTICE).unlink()
    elif change == "excerpt":
        (folder / sync.PAPER_EXCERPT).rename(folder / "references/renamed.md")
    else:
        folder.rename(repo.parent / "external")
        try:
            folder.symlink_to(repo.parent / "external", target_is_directory=True)
        except OSError:
            pytest.skip("directory symlinks unavailable")
    assert run("second")["rejected"] == 1
    assert f"REJECTED {path}" in capsys.readouterr().err
    assert list(library.entries) == [skill_id]
    assert library.entries[skill_id]["origins"][0]["revision"] == "first"
    assert sync.skill_tree_digest(library.skills_dest / skill_id) == before


def test_the_packaged_notice_is_never_written_through_an_upstream_link(standalone, tmp_path):
    library, _, folder, run = standalone("humanizer")
    outside = tmp_path / "outside"
    try:
        (folder / "LICENSE").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable")
    assert run("first")["rejected"] == 1
    assert not outside.exists() and not library.entries


def test_license_digest_ignores_only_copyright_notices_and_wrapping():
    text = sync.APACHE_NOTICE.read_text(encoding="utf-8")
    digest = sync.license_terms_digest(text)
    assert digest == sync.APACHE_TERMS
    assert sync.license_terms_digest(text.replace("Copyright [yyyy] [name", "Copyright 2027 Someone [name")) == digest
    assert sync.license_terms_digest("\n\n".join(text.splitlines())) == digest
    # Wrapped grant text also starts a line with "copyright". It is part of the terms.
    assert "\n      copyright license to reproduce" in text
    assert (
        sync.license_terms_digest(text.replace("copyright license to reproduce", "copyright license to read")) != digest
    )


@pytest.mark.parametrize(
    ("holder", "approved"),
    [
        ("2027 Upstream Author", True),
        ("2025-2027 Example Labs, Inc.", True),
        ("2025, 2027 Ana \u6b78\u85cf <ana@example.org>", True),
        ("2025-2027, Example Labs", True),
        ("2025-present The Example Contributors", True),
        ("2026 Author. Commercial use prohibited.", False),
        ("2026 Author; redistribution needs approval", False),
        ("2026 Author, noncommercial use only", False),
        ("2026, Author. Commercial use prohibited.", False),
        ("2026 Author requires a separate agreement", False),
        ("2026 Author under the Example License", False),
        ("2026 " + "Author " * 20, False),
    ],
)
def test_a_copyright_line_cannot_carry_new_terms(holder, approved):
    text = license_text("humanizer", holder=holder).decode()
    assert f"Copyright (c) {holder}" in text
    assert (sync.license_terms_digest(text) == sync.MIT_TERMS) is approved


@pytest.mark.parametrize("source", sorted(sync.STANDALONE_SKILLS))
def test_shipped_licenses_carry_the_approved_terms(source):
    name = "LICENSE.txt" if source == "anthropic-research" else "LICENSE"
    assert sync.has_approved_license(ROOT / "skills" / sync.STANDALONE_SKILLS[source][1] / name, source)
