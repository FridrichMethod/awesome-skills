"""Subset selection on a local checkout and a blobless file:// remote, with temporary homes."""

import json
import re
import shutil

import pytest

from scripts import install_skills as installer
from scripts.sync_skills import build_index
from tests import test_git_transport as transport
from tests import test_visibility as visibility
from tests.gitfixtures import missing_objects, snapshot
from tests.test_install import codex_copy, hidden_from_codex
from tests.test_visibility import run, state

sandbox, remote = visibility.sandbox, transport.remote
SUBSETS = {"starter": ["alpha"], "bio/structure": ["alpha"], "bio/seq": ["beta"]}


def catalog(source, subsets=SUBSETS, codex_only=()):
    index = dict(build_index(source), subsets=subsets)
    for skill_id in codex_only:
        index["skills"][skill_id]["clients"] = ["codex"]
    (source.parent / installer.INDEX).write_text(json.dumps(index), encoding="utf-8")


def test_list_subsets_and_filter_without_installing(sandbox, capsys):
    home, source = sandbox
    catalog(source)
    assert run(source, "--list-subsets") == 0
    listing = capsys.readouterr().out
    assert re.search(r"(?m)^\s*bio\s+2\b", listing)
    assert "bio/structure" in listing and "bio/seq" in listing
    assert run(source, "--list", "--subset", "bio/structure") == 0
    assert set(json.loads(capsys.readouterr().out)["skills"]) == {"alpha"}
    assert not snapshot(home)


def test_starter_is_only_a_first_install_default(sandbox):
    home, source = sandbox
    catalog(source)
    assert run(source) == 0
    for client in ("codex", "claude"):
        saved = state(home, client)
        assert saved["selection"] == ["@library"] and saved["manual"] == ["alpha"]
        assert set(saved["managed"]) == {installer.ROUTER, "alpha"}
    catalog(source, dict(SUBSETS, starter=["alpha", "beta"]))
    assert run(source) == 0
    assert not codex_copy(home, "beta").exists() and not (home / ".claude/skills/beta").exists()


def test_local_library_without_starter_saves_the_manual_set(sandbox):
    home, source = sandbox
    catalog(source, {"bio/seq": ["beta"]})
    assert run(source) == 0
    catalog(source)
    assert run(source) == 0
    assert state(home, "codex")["manual"] == ["@all"]


def test_subset_replaces_only_one_manual_set_and_stores_expanded_ids(sandbox):
    home, source = sandbox
    catalog(source)
    run(source)
    claude = state(home, "claude")
    run(source, "--codex-only", "--subset", "bio/seq")
    assert hidden_from_codex(codex_copy(home, "beta")) and not codex_copy(home, "alpha").exists()
    assert state(home, "codex")["manual"] == ["beta"]
    run(source, "--codex-only", "--selection", "@library,@bio/structure", "--manual", "@bio,alpha")
    assert state(home, "codex")["manual"] == ["alpha", "beta"]
    run(source, "--codex-only", "--subset", "bio/seq")
    catalog(source, {"bio/seq": ["alpha", "beta"], "bio/structure": ["beta"]})
    run(source)
    saved = state(home, "codex")
    assert saved["selection"] == ["@library", "alpha"] and saved["manual"] == ["beta"]
    assert saved["managed"]["alpha"]["invocation"] == "auto" and hidden_from_codex(codex_copy(home, "beta"))
    assert state(home, "claude") == claude


@pytest.mark.parametrize("args", [("bio",), ("bio/seq,bio/structure",), ("bio/seq", "--subset", "bio/structure")])
def test_union_of_subsets(sandbox, args):
    home, source = sandbox
    catalog(source)
    run(source, "--claude-only", "--subset", *args)
    assert state(home, "claude")["manual"] == ["alpha", "beta"]


def test_bad_subset_requests_leave_the_install_intact(sandbox):
    home, source = sandbox
    catalog(source)
    run(source)
    before = snapshot(home)
    with pytest.raises(SystemExit):
        run(source, "--codex-only", "--subset", "")
    with pytest.raises(SystemExit):
        run(source, "--codex-only", "--subset", "bio", "--manual", "")
    with pytest.raises(installer.InstallError):
        run(source, "--codex-only", "--subset", "bio/typo")
    catalog(source, {"stale": ["beta", "missing"]})
    with pytest.raises(installer.InstallError):
        run(source, "--codex-only", "--subset", "stale")
    assert snapshot(home) == before


@pytest.mark.skipif(shutil.which("git") is None, reason="git unavailable")
def test_remote_fetches_only_the_requested_skill_blobs(remote, capsys):
    home, upstream = remote
    catalog(upstream.work / "skills")
    upstream.commit("add subsets", index=False)
    assert transport.run("--codex-only", "--subset", "bio/seq") == 0
    capsys.readouterr()
    assert transport.run("--list-subsets") == 0
    assert "bio/structure" in capsys.readouterr().out
    assert transport.run("--list", "--subset", "bio/structure") == 0
    assert list(json.loads(capsys.readouterr().out)["skills"]) == ["alpha"]
    missing = missing_objects(transport.clone(home))
    assert upstream.blobs("alpha") <= missing
    assert upstream.blobs("beta").isdisjoint(missing)
    assert hidden_from_codex(codex_copy(home, "beta"))


CODEX_ONLY = "claude: not available for this client: alpha"


@pytest.mark.parametrize(
    "args",
    [(), ("--profile", "full-manual"), ("--subset", "bio"), ("--selection", "@library,@bio"), ("--selection", "@all")],
    ids=lambda args: " ".join(args) or "first install",
)
def test_groups_leave_a_skill_out_of_a_client_it_is_not_for(sandbox, capsys, args):
    home, source = sandbox
    catalog(source, dict(SUBSETS, starter=["alpha", "beta"]), codex_only=["alpha"])
    for client in ("--codex-only", "--claude-only"):
        assert run(source, client, *args) == 0
    assert codex_copy(home, "alpha").is_dir() and not (home / ".claude/skills/alpha").exists()
    assert codex_copy(home, "beta").is_dir() and (home / ".claude/skills/beta").is_dir()
    assert "clients" not in state(home, "codex")["managed"]["alpha"]
    assert run(source) == 0
    assert "alpha" not in state(home, "claude")["managed"]
    assert "not available" not in capsys.readouterr().err, "nobody named it"


def test_a_new_client_limit_removes_the_managed_copy_and_is_reported_once(sandbox, capsys):
    home, source = sandbox
    catalog(source)
    assert run(source) == 0
    assert (home / ".claude/skills/alpha").is_dir()
    catalog(source, codex_only=["alpha"])
    capsys.readouterr()
    assert run(source) == 0
    assert capsys.readouterr().err.count(CODEX_ONLY) == 1
    assert codex_copy(home, "alpha").is_dir() and not (home / ".claude/skills/alpha").exists()
    assert state(home, "claude")["manual"] == [] and state(home, "codex")["manual"] == ["alpha"]
    assert run(source) == 0
    assert "not available" not in capsys.readouterr().err


def test_a_new_client_limit_keeps_an_edited_copy(sandbox):
    home, source = sandbox
    catalog(source)
    assert run(source) == 0
    edited = home / ".claude/skills/alpha/SKILL.md"
    edited.write_text(edited.read_text() + "my notes\n")
    catalog(source, codex_only=["alpha"])
    assert run(source) == 0
    assert edited.read_text().endswith("my notes\n")


def test_naming_a_skill_for_the_wrong_client(sandbox, capsys):
    home, source = sandbox
    catalog(source, dict(SUBSETS, starter=["beta"]), codex_only=["alpha"])
    assert run(source) == 0
    before = snapshot(home)
    with pytest.raises(installer.InstallError, match="Not available for claude: alpha"):
        run(source, "--claude-only", "--enable", "alpha")
    assert snapshot(home) == before
    capsys.readouterr()
    assert run(source, "--claude-only", "--manual", "alpha,beta") == 0
    assert capsys.readouterr().err.count(CODEX_ONLY) == 1
    assert state(home, "claude")["manual"] == ["beta"] and not (home / ".claude/skills/alpha").exists()
    assert run(source, "--codex-only", "--enable", "alpha") == 0
    assert state(home, "codex")["managed"]["alpha"]["invocation"] == "auto"


@pytest.mark.skipif(shutil.which("git") is None, reason="git unavailable")
def test_a_remote_library_applies_the_client_limit(remote):
    home, upstream = remote
    catalog(upstream.work / "skills", codex_only=["alpha"])
    upstream.commit("limit alpha", index=False)
    assert transport.run("--profile", "full-manual") == 0
    assert codex_copy(home, "alpha").is_dir() and not (home / ".claude/skills/alpha").exists()
    assert (home / ".claude/skills/beta").is_dir()


def test_subset_switch_preview_and_restore_leave_other_clients_alone(sandbox, capsys):
    home, source = sandbox
    catalog(source)
    run(source)
    original = state(home, "codex")
    other = state(home, "claude")
    capsys.readouterr()
    args = ("--codex-only", "--subset", "bio/seq")
    run(source, *args, "--dry-run")
    preview = json.loads(capsys.readouterr().out)["clients"][0]
    assert preview["counts"] == {"visible": 1, "hidden": 1}
    assert preview["manual"] == ["beta"] and state(home, "codex") == original
    run(source, *args)
    backup = sorted((visibility.state_dir(home) / "backups").iterdir())[-1]
    assert run(source, "--restore", str(backup)) == 0
    assert state(home, "codex") == original and state(home, "claude") == other


@pytest.mark.parametrize("args", [(), ("--subset", "bio"), ("--selection", "@library,@bio")])
@pytest.mark.parametrize("client", ["codex", "claude"])
def test_groups_never_take_another_tools_raw_copy(sandbox, args, client):
    home, source = sandbox
    catalog(source)
    external = home / f".{client}/skills/alpha"
    shutil.copytree(source / "alpha", external)
    before = snapshot(external)
    flag = f"--{client}-only"
    assert run(source, flag, *args) == 0
    assert run(source, flag) == 0
    assert "alpha" not in state(home, client)["managed"]
    assert run(source, flag, "--selection", "@library", "--subset", "bio/seq") == 0
    assert snapshot(external) == before


def test_starter_skips_foreign_name_and_explicit_enable_still_reports_it(sandbox):
    home, source = sandbox
    catalog(source)
    external = home / ".codex/skills/other"
    external.mkdir(parents=True)
    (external / "SKILL.md").write_text("---\nname: alpha\ndescription: Another skill\n---\n")
    assert run(source) == run(source) == 0
    assert "alpha" not in state(home, "codex")["managed"]
    with pytest.raises(installer.InstallError, match="conflict with preserved"):
        run(source, "--codex-only", "--enable", "alpha")


def test_list_subsets_cannot_restore_or_overwrite_a_selection(sandbox):
    home, source = sandbox
    catalog(source)
    with pytest.raises(SystemExit):
        run(source, "--list-subsets", "--restore", str(home / "backup"))
    for token in ["@all", "all", "library", "bio,", ","]:
        with pytest.raises(SystemExit):
            run(source, "--codex-only", "--subset", token)
    assert not snapshot(home)


def test_no_reserved_tokens_or_invalid_members_in_subset_index():
    for invalid in [{"all": ["alpha"]}, {"bio": ["@all"]}, {"ml": []}, {"bad path": ["x"]}, {"bad": "a"}]:
        with pytest.raises(installer.InstallError):
            installer.subset_groups(invalid)
