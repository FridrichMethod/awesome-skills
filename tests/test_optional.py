"""Exercise optional installs through the real planner and transaction with a local fetch stub."""

import json
import shutil

import pytest

from scripts import install_skills as installer
from scripts.sync_skills import build_index
from tests import test_visibility as visibility
from tests.gitfixtures import snapshot
from tests.test_install import backups, codex_copy, hidden_from_claude, hidden_from_codex, skill
from tests.test_visibility import run, state

sandbox = visibility.sandbox


@pytest.fixture
def optional(sandbox, tmp_path, monkeypatch):
    home, source = sandbox
    sample = skill(tmp_path / "upstream", "sample")
    spec = {
        "repository": "https://github.com/foo/repo.git",
        "revision": "a" * 40,
        "tree": installer.tree_id(installer.local_listing(sample)),
        "path": "skills/sample",
        "name": "sample",
        "description": "Use sample",
        "license": "MIT",
        "requires": "Python",
    }
    index = dict(build_index(source), optional={"sample": spec})
    (source.parent / installer.INDEX).write_text(json.dumps(index), encoding="utf-8")
    calls = []

    def fetch(requested, target):
        assert requested["revision"] == spec["revision"] and requested["tree"] == spec["tree"]
        calls.append(requested["name"])
        shutil.copytree(sample, target)

    monkeypatch.setattr(installer, "fetch_optional", fetch)
    return home, source, calls


def test_optional_listing_and_preview_never_download(optional, capsys):
    home, source, calls = optional
    assert run(source, "--list-optional") == 0
    listed = json.loads(capsys.readouterr().out)["skills"]
    assert listed["sample"]["revision"] == "a" * 40
    assert run(source, "--codex-only", "--optional", "sample", "--dry-run") == 0
    client = json.loads(capsys.readouterr().out)["clients"][0]
    assert "sample" in {a["entry"] for a in client["actions"]}
    assert not calls and not snapshot(home)


@pytest.mark.parametrize("client", ["codex", "claude"])
def test_optional_is_separate_from_both_regular_sets(optional, client):
    home, source, calls = optional
    other = "claude" if client == "codex" else "codex"
    flag = f"--{client}-only"
    target = codex_copy(home, "sample") if client == "codex" else home / ".claude/skills/sample"
    hidden = hidden_from_codex if client == "codex" else hidden_from_claude
    assert run(source) == 0
    untouched = state(home, other)
    assert run(source, flag, "--selection", "@all", "--manual", "@all") == 0
    assert not calls and not target.exists()
    assert run(source, flag, "--optional", "sample") == 0
    assert calls == ["sample"] and hidden(target)
    assert state(home, client)["managed"]["sample"]["invocation"] == "manual"
    before = snapshot(target)
    assert run(source, flag, "--selection", "@library", "--manual", "") == 0
    assert run(source) == 0
    assert calls == ["sample"] and snapshot(target) == before
    assert set(state(home, client)["managed"]) == {installer.ROUTER, "sample"}
    assert run(source, flag, "--remove-optional", "sample") == 0
    assert run(source) == 0
    assert not target.exists() and calls == ["sample"]
    assert state(home, other) == untouched


def test_optional_removal_preserves_user_edits(optional):
    home, source, calls = optional
    assert run(source, "--codex-only", "--optional", "sample") == 0
    target = codex_copy(home, "sample")
    (target / "helper.txt").write_text("user edit")
    assert run(source, "--codex-only", "--remove-optional", "sample") == 0
    assert run(source) == 0
    assert (target / "helper.txt").read_text() == "user edit"
    assert calls == ["sample"]


def test_optional_never_claims_a_foreign_copy(optional):
    home, source, calls = optional
    foreign = skill(home / ".claude/skills", "sample")
    before = snapshot(foreign)
    with pytest.raises(installer.InstallError, match="protected"):
        run(source, "--claude-only", "--optional", "sample")
    assert snapshot(foreign) == before and not calls
    assert not (visibility.state_dir(home) / "claude.json").exists()


def test_missing_optional_does_not_block_updates_or_fetch(optional, capsys):
    home, source, calls = optional
    run(source, "--codex-only", "--optional", "sample")
    shutil.rmtree(codex_copy(home, "sample"))
    assert run(source) == 0
    assert "--optional sample" in capsys.readouterr().err
    assert "sample" not in state(home, "codex")["managed"]
    assert "alpha" in state(home, "claude")["managed"]
    assert calls == ["sample"]
    assert run(source, "--codex-only", "--optional", "sample") == 0
    assert calls == ["sample", "sample"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("repository", "file:///tmp/other"),
        ("path", "../sample"),
        ("revision", "main"),
        ("tree", "abc"),
        ("notices", {"../NOTICE": "a" * 40}),
        ("clients", ["codex"]),
    ],
)
def test_invalid_or_incompatible_pin_fails_before_fetch(optional, field, value):
    home, source, calls = optional
    path = source.parent / installer.INDEX
    index = json.loads(path.read_text())
    index["optional"]["sample"][field] = value
    path.write_text(json.dumps(index))
    with pytest.raises(installer.InstallError):
        run(source, "--claude-only", "--optional", "sample")
    assert not calls and not snapshot(home)


def test_optional_requests_need_a_client_and_a_known_matching_identity(optional):
    home, source, calls = optional
    for flag in ("--optional", "--remove-optional"):
        with pytest.raises(SystemExit):
            run(source, flag, "sample")
    with pytest.raises(installer.InstallError):
        run(source, "--claude-only", "--optional", "unknown")
    path = source.parent / installer.INDEX
    index = json.loads(path.read_text(encoding="utf-8"))
    index["optional"]["sample"]["name"] = "alpha"
    path.write_text(json.dumps(index), encoding="utf-8")
    with pytest.raises(installer.InstallError):
        run(source, "--claude-only", "--optional", "sample")
    assert not calls and not snapshot(home)


def test_failed_optional_fetch_preserves_other_pending_changes(optional, monkeypatch):
    home, source, _ = optional
    assert run(source) == 0
    previous = state(home, "codex")
    before = snapshot(codex_copy(home, "alpha"))

    def fail(spec, target):
        target.mkdir(parents=True)
        (target / "partial").write_text("interrupted")
        raise installer.InstallError("simulated transfer failure")

    monkeypatch.setattr(installer, "fetch_optional", fail)
    with pytest.raises(installer.InstallError, match="simulated transfer failure"):
        run(source, "--codex-only", "--manual", "", "--optional", "sample")
    assert state(home, "codex") == previous and snapshot(codex_copy(home, "alpha")) == before
    assert not codex_copy(home, "sample").exists()
    assert run(source) == 0


def test_restore_recovers_optional_copy_without_download(optional):
    home, source, calls = optional
    assert run(source, "--claude-only", "--optional", "sample") == 0
    saved = state(home, "claude")
    assert run(source, "--claude-only", "--remove-optional", "sample") == 0
    assert run(source, "--restore", str(backups(home)[-1])) == 0
    assert run(source, "--claude-only") == 0
    assert state(home, "claude") == saved
    assert hidden_from_claude(home / ".claude/skills/sample") and calls == ["sample"]
