"""Only current IDs are selectable. Saved choices must not transfer between sources."""

import json

import pytest

from scripts import install_skills as installer
from tests import test_visibility as visibility
from tests.test_install import codex_copy, skill
from tests.test_visibility import name_of, run, state

sandbox = visibility.sandbox
ORIGIN = {"repository": "https://example.test/a.git", "path": "skills/one", "current": True}
OTHER = dict(ORIGIN, repository="https://example.test/b.git")


def catalog(source, **owners):
    data = {key: {"origins": [origin]} for key, origin in owners.items()}
    (source.parent / installer.PROVENANCE).write_text(json.dumps(data))


@pytest.mark.parametrize("client", ["codex", "claude"])
@pytest.mark.parametrize("manual", ["alpha", "@all"])
def test_renames_never_transfer_visibility(sandbox, client, manual, capsys):
    home, source = sandbox
    catalog(source, alpha=ORIGIN)
    flag = f"--{client}-only"
    run(source, flag, "--selection", "@library,alpha", "--manual", manual)
    (source / "alpha").rename(source / "replacement")
    catalog(source, replacement=ORIGIN)
    capsys.readouterr()
    assert run(source, flag) == 0
    assert "dropping saved IDs" in capsys.readouterr().err
    saved = state(home, client)
    assert saved["selection"] == ["@library"]
    assert "alpha" not in saved["managed"]
    if manual == "@all":
        assert saved["managed"]["replacement"]["invocation"] == "manual"
    else:
        assert saved["manual"] == [] and "replacement" not in saved["managed"]
    with pytest.raises(installer.InstallError, match="Unknown source IDs to disable"):
        run(source, flag, "--disable", "alpha")
    assert run(source, flag) == 0 and state(home, client) == saved


@pytest.mark.parametrize("client", ["claude", "codex"])
@pytest.mark.parametrize("flag", ["--selection", "--manual"])
def test_a_reused_id_needs_an_explicit_choice(sandbox, client, flag):
    home, source = sandbox
    catalog(source, alpha=ORIGIN)
    only = f"--{client}-only"
    run(source, only, flag, "alpha")
    before = installer.fingerprint(home)
    (source / "alpha").rename(source / "alpha-other")
    skill(source, "alpha", body="different source")
    catalog(source, alpha=OTHER, **{"alpha-other": ORIGIN})
    with pytest.raises(installer.PersonNeeded, match="different source"):
        run(source, only)
    assert installer.fingerprint(home) == before
    assert run(source, only, "--selection", "alpha-other", "--manual", "") == 0
    assert state(home, client)["selection"] == ["alpha-other"]


@pytest.mark.parametrize("client", ["claude", "codex"])
def test_a_reused_id_holds_back_only_the_client_that_saved_it(sandbox, client):
    home, source = sandbox
    catalog(source, alpha=ORIGIN)
    run(source)
    run(source, f"--{client}-only", "--manual", "alpha")
    skill(source, "alpha", body="different source")
    catalog(source, alpha=OTHER)
    held = state(home, client)
    with pytest.raises(installer.PersonNeeded, match=f"Saved {client} IDs have a different source"):
        run(source)
    assert state(home, client) == held
    other = home / ".claude/skills/alpha" if client == "codex" else codex_copy(home, "alpha")
    assert "different source" in (other / "SKILL.md").read_text(), "the other client still updates"


def test_a_claude_alias_cannot_shadow_another_skill_after_narrowing(sandbox):
    home, source = sandbox
    skill(source, "alpha-writer", name="alpha")
    assert run(source, "--claude-only", "--selection", "alpha", "--manual", "@all") == 0
    for key in ("alpha", "alpha-writer"):
        assert name_of(home / ".claude/skills" / key) == key
    assert run(source, "--claude-only", "--selection", "alpha-writer", "--manual", "") == 0
    assert name_of(home / ".claude/skills/alpha-writer") == "alpha-writer"
    assert not (home / ".claude/skills/alpha").exists()


def test_an_edited_copy_cannot_stand_in_for_a_new_source(sandbox):
    home, source = sandbox
    catalog(source, alpha=ORIGIN)
    run(source, "--claude-only", "--selection", "alpha")
    edited = home / ".claude/skills/alpha/helper.txt"
    edited.write_text("user changes")
    before = installer.fingerprint(home)
    skill(source, "alpha", body="different source")
    catalog(source, alpha=OTHER)
    with pytest.raises(installer.PersonNeeded, match="modified or protected"):
        run(source, "--claude-only", "--selection", "alpha")
    assert installer.fingerprint(home) == before


def test_failed_replacement_does_not_remove_the_previous_copy(sandbox, monkeypatch):
    home, source = sandbox
    catalog(source, alpha=ORIGIN)
    run(source, "--claude-only", "--selection", "alpha", "--manual", "")
    before = installer.fingerprint(home / ".claude/skills")
    old = state(home, "claude")
    (source / "alpha").rename(source / "replacement")
    catalog(source, replacement=ORIGIN)

    def fail(self, skill_id, target):
        raise installer.InstallError("unreadable replacement")

    monkeypatch.setattr(installer.DirLibrary, "materialize", fail)
    with pytest.raises(installer.InstallError, match="unreadable replacement"):
        run(source, "--claude-only", "--selection", "replacement")
    assert state(home, "claude") == old
    assert installer.fingerprint(home / ".claude/skills") == before
