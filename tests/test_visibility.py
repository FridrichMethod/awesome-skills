"""Test visibility, ownership, Codex folder limits and transaction recovery in temporary homes."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import install_skills as installer
from tests.gitfixtures import snapshot
from tests.test_install import can_symlink, codex_copy, hidden_from_claude, hidden_from_codex, skill, state_dir

ROOT = Path(__file__).resolve().parents[1]
ROUTER = installer.ROUTER
CODEX = f".agents/skills/{installer.AGENTS_FOLDER}"  # Codex's copies, below where other tools look


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    previous = os.umask(0o022)  # canonical modes, so exact copies can be adopted
    home = tmp_path / "home"
    home.mkdir()
    source = tmp_path / "repo/skills"
    for skill_id in ("alpha", "beta"):
        skill(source, skill_id)
    for key in list(os.environ):
        if key.startswith("SKILLS_"):
            monkeypatch.delenv(key)
    for key in ("XDG_DATA_HOME", "CODEX_HOME"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData/Local"))
    yield home, source
    os.umask(previous)


def run(source, *args):
    return installer.main(["--source", str(source), *args])


def state(home, client):
    return json.loads((state_dir(home) / f"{client}.json").read_text())


def plan(capsys) -> dict:
    """The JSON plan a run printed first (a "Recovery backup:" line follows when its backup keeps copies)."""
    return json.JSONDecoder().raw_decode(capsys.readouterr().out)[0]


def name_of(path: Path) -> str:
    return installer.frontmatter_name((path / "SKILL.md").read_bytes(), str(path))


# --- Visible and hidden ------------------------------------------------------------------


def test_enable_and_disable_change_only_what_the_model_sees(sandbox, capsys):
    home, source = sandbox
    run(source)
    claude = home / ".claude/skills"
    beta = installer.fingerprint(claude / "beta")
    capsys.readouterr()
    run(source, "--claude-only", "--enable", "alpha")
    assert [a["entry"] for a in plan(capsys)["clients"][0]["actions"]] == ["alpha"]
    assert not hidden_from_claude(claude / "alpha") and installer.fingerprint(claude / "beta") == beta
    assert state(home, "claude")["managed"]["alpha"]["invocation"] == "auto"
    run(source, "--claude-only", "--disable", "alpha")
    assert hidden_from_claude(claude / "alpha"), "a deselected skill stays installed, hidden"
    assert state(home, "claude")["selection"] == ["@library"]


def test_disable_from_a_visible_all_shows_the_rest(sandbox):
    home, source = sandbox
    run(source)
    assert run(source, "--claude-only", "--selection", "@all") == 0
    claude = home / ".claude/skills"
    assert not hidden_from_claude(claude / "alpha") and not hidden_from_claude(claude / "beta")
    assert run(source, "--claude-only", "--disable", "alpha") == 0
    assert state(home, "claude")["selection"] == ["beta"]
    assert hidden_from_claude(claude / "alpha") and not hidden_from_claude(claude / "beta")
    assert not (claude / ROUTER).exists()


def test_the_manual_set_decides_what_else_is_installed(sandbox):
    home, source = sandbox
    run(source)
    claude = home / ".claude/skills"
    run(source, "--claude-only", "--manual", "beta")
    assert sorted(os.listdir(claude)) == [ROUTER, "beta"] and hidden_from_claude(claude / "beta")
    run(source)
    assert state(home, "claude")["manual"] == ["beta"], "kept by later runs without flags"
    run(source, "--claude-only", "--manual", "")
    assert sorted(os.listdir(claude)) == [ROUTER]
    run(source, "--claude-only", "--manual", "@all")
    assert sorted(os.listdir(claude)) == ["alpha", ROUTER, "beta"]
    with pytest.raises(SystemExit):
        run(source, "--manual", "")  # selection changes need a client
    with pytest.raises(installer.InstallError, match="Unknown source IDs"):
        run(source, "--claude-only", "--manual", "missing")


def test_a_user_edit_to_a_hidden_copy_survives_toggles_and_updates(sandbox):
    home, source = sandbox
    run(source)
    alpha = home / ".claude/skills/alpha"
    (alpha / "helper.txt").write_text("user edit\n")
    edited, record = installer.fingerprint(alpha), state(home, "claude")["managed"]["alpha"]["sha256"]
    run(source, "--claude-only", "--enable", "alpha")
    run(source, "--claude-only", "--disable", "alpha")
    (source / "alpha/helper.txt").write_text("upstream change\n")
    run(source)
    assert installer.fingerprint(alpha) == edited
    assert state(home, "claude")["managed"]["alpha"]["sha256"] == record


def test_a_local_policy_file_that_cannot_take_the_key_fails_its_skill(sandbox, capsys):
    home, source = sandbox
    gamma = skill(source, "gamma")  # a --source tree, which the sync never checked
    (gamma / "agents").mkdir()
    (gamma / "agents/openai.yaml").write_text("interface:\n  display_name: Gamma\n...\n")
    capsys.readouterr()
    assert run(source, "--codex-only") == 1, "not installed as if hidden while Codex would list it"
    err = capsys.readouterr().err
    assert "codex:gamma (Cannot hide gamma/SKILL.md: agents/openai.yaml is not one block mapping at column 0)" in err
    assert not codex_copy(home, "gamma").exists() and hidden_from_codex(codex_copy(home, "alpha"))


# Local shapes the line-by-line edits take but whose copies would not read as hidden: an explicit or
# escaped key later turns the inserted `true` back to false; Claude Code ignores frontmatter with a
# column-0 continuation line (PyYAML does not) or with `---` before its closing line (Claude ends it
# there); the policy block lands inside a quoted string.
LOCAL_SHAPES = {
    "explicit-key": ("---\nname: gamma\ndescription: g\n? disable-model-invocation\n: false\n---\n", None),
    "escaped-key": ('---\nname: gamma\ndescription: g\n"disable\\x2dmodel-invocation": false\n---\n', None),
    "column-0-line": ('---\nname: gamma\ndescription: "Spans lines,\nthe next at column 0"\n---\n', None),
    "dashes-in-a-value": ('---\nname: gamma\ndescription: "Format: split notes on --- lines"\n---\n', None),
    "policy-in-a-string": (
        "---\nname: gamma\ndescription: g\n---\n",
        'interface:\n  prompt: "Draft a\npolicy:\n  plan"\n',
    ),
    "recursive-alias": ("---\nname: gamma\ndescription: g\n---\n", "interface: &x\n  self: *x\n"),
}


@pytest.mark.parametrize("skill_md, policy", LOCAL_SHAPES.values(), ids=list(LOCAL_SHAPES))
def test_a_local_skill_the_sync_would_reject_gets_no_edited_copy(sandbox, capsys, skill_md, policy):
    home, source = sandbox
    gamma = source / "gamma"  # a --source tree, which the sync never checked
    gamma.mkdir()
    (gamma / "SKILL.md").write_text(skill_md)
    if policy:
        (gamma / "agents").mkdir()
        (gamma / "agents/openai.yaml").write_text(policy)
    capsys.readouterr()
    assert run(source) == 1
    err = capsys.readouterr().err
    assert "claude:gamma (Cannot install gamma: " in err and "codex:gamma (Cannot " in err
    assert not (home / ".claude/skills/gamma").exists() and not codex_copy(home, "gamma").exists()
    assert hidden_from_claude(home / ".claude/skills/alpha") and hidden_from_codex(codex_copy(home, "alpha"))
    assert run(source, "--claude-only", "--selection", "@library,gamma") == 0, "a visible Claude copy is not edited"
    assert (home / ".claude/skills/gamma/SKILL.md").read_text() == skill_md


def test_an_upstream_change_is_installed_still_hidden(sandbox):
    home, source = sandbox
    run(source)
    (source / "alpha/helper.txt").write_text("upstream change\n")
    run(source)
    for copy in (home / ".claude/skills/alpha", codex_copy(home, "alpha")):
        assert (copy / "helper.txt").read_text() == "upstream change\n"
    assert hidden_from_claude(home / ".claude/skills/alpha") and hidden_from_codex(codex_copy(home, "alpha"))


def test_an_upstream_change_that_leaves_the_copies_as_they_are_moves_nothing(sandbox, capsys):
    """A changed tree is copied again without being compared first; a copy that comes out the
    same (the change was in a dropped plugin folder) is recorded, and the transaction restores."""
    home, source = sandbox
    (source / "alpha/.claude-plugin").mkdir()
    (source / "alpha/.claude-plugin/plugin.json").write_text("{}\n")
    run(source)
    copies = [home / ".claude/skills/alpha", codex_copy(home, "alpha")]
    before = [snapshot(copy) for copy in copies]
    records = {client: state(home, client) for client in ("claude", "codex")}
    (source / "alpha/.claude-plugin/plugin.json").write_text('{"version": "2"}\n')
    capsys.readouterr()
    assert run(source) == 0
    assert all(not client["actions"] and not client["failed"] for client in plan(capsys)["clients"])
    assert [snapshot(copy) for copy in copies] == before
    tree = installer.tree_id(installer.local_listing(source / "alpha"))
    assert all(state(home, client)["managed"]["alpha"]["tree"] == tree for client in records)
    assert run(source) == 0 and "Already current" in capsys.readouterr().out
    backup = sorted((state_dir(home) / "backups").iterdir())[-1]
    assert installer.main(["--restore", str(backup)]) == 0
    assert {client: state(home, client) for client in records} == records


def test_exact_client_copies_are_adopted_and_raw_trees_only_when_named(sandbox, capsys):
    home, source = sandbox
    run(source)
    for client in ("claude", "codex"):
        (state_dir(home) / f"{client}.json").unlink()
    claude = home / ".claude/skills"
    shutil.rmtree(claude / "beta")
    shutil.copytree(source / "beta", claude / "beta")  # the library tree, which any tool may copy
    alpha, beta = installer.fingerprint(claude / "alpha"), installer.fingerprint(claude / "beta")
    capsys.readouterr()
    run(source, "--claude-only")
    claude_plan = plan(capsys)["clients"][0]
    assert not claude_plan["actions"], "the exact hidden alpha is recorded, and @all names no raw tree"
    assert {"entry": "beta", "reason": "protected, modified, or unproven ownership"} in claude_plan["preserved"]
    assert installer.fingerprint(claude / "alpha") == alpha and installer.fingerprint(claude / "beta") == beta
    assert set(state(home, "claude")["managed"]) == {"alpha", installer.ROUTER}, "the exact router is ours too"
    run(source, "--claude-only", "--manual", "alpha,beta")
    actions = [a["entry"] for a in plan(capsys)["clients"][0]["actions"]]
    assert actions == ["beta"], "a raw tree whose ID is named is claimed and copied again"
    assert hidden_from_claude(claude / "beta")
    assert set(state(home, "claude")["managed"]) == {"alpha", "beta", installer.ROUTER}


def test_codex_copies_are_claimed_as_claudes_are(sandbox, capsys):
    home, source = sandbox
    run(source, "--codex-only")
    codex = home / CODEX
    assert hidden_from_codex(codex / "beta")
    (state_dir(home) / "codex.json").unlink()
    run(source, "--codex-only")
    assert "beta" in state(home, "codex")["managed"], "an exact hidden Codex copy is this installer's"
    shutil.rmtree(codex / "beta")
    shutil.copytree(source / "beta", codex / "beta")  # the library tree, which any tool may copy
    (state_dir(home) / "codex.json").unlink()
    raw = installer.fingerprint(codex / "beta")
    capsys.readouterr()
    run(source, "--codex-only")
    assert installer.fingerprint(codex / "beta") == raw and "beta" not in state(home, "codex")["managed"]
    assert any(item["entry"] == "beta" for item in plan(capsys)["clients"][0]["preserved"])
    run(source, "--codex-only", "--manual", "beta")
    assert hidden_from_codex(codex / "beta") and "beta" in state(home, "codex")["managed"], "named, it is claimed"


def test_a_new_form_of_the_copies_reaches_installs_whose_tree_is_unchanged(sandbox, monkeypatch, capsys):
    home, source = sandbox
    run(source)
    assert state(home, "claude")["managed"]["alpha"]["form"] == installer.FORM
    original = installer.copy_edits

    def revised(client, skill_id, invocation, listing, read, rename=False):  # a later fix of the transforms
        edits = original(client, skill_id, invocation, listing, read, rename)
        return dict(edits, **{"NOTICE.txt": b"revised\n"}) if skill_id == "alpha" else edits

    monkeypatch.setattr(installer, "copy_edits", revised)
    run(source)
    assert not (home / ".claude/skills/alpha/NOTICE.txt").exists(), "the same form keeps the unchanged shortcut"
    monkeypatch.setattr(installer, "FORM", installer.FORM + 1)
    capsys.readouterr()
    run(source)
    assert [a["entry"] for c in plan(capsys)["clients"] for a in c["actions"]] == ["alpha", "alpha"]
    assert all((copy / "NOTICE.txt").is_file() for copy in (home / ".claude/skills/alpha", codex_copy(home, "alpha")))
    assert state(home, "codex")["managed"]["beta"]["form"] == installer.FORM, "recorded, not copied again"


def test_state_versions_and_records_are_validated(tmp_path):
    record = {"sha256": "0" * 64, "tree": "1" * 40, "invocation": "manual"}
    current = {
        "schema": installer.SCHEMA,
        "client": "codex",
        "destination": str(tmp_path / "x"),  # "/x" has no drive, so is relative on Windows
        "selection_version": 3,
        "selection": ["@library"],
        "manual": ["@all"],
        "managed": {"a": record},
    }
    installer.validate_state(current, "codex")
    installer.validate_state(dict(current, client="claude", selection_version=2), "claude")
    for bad in (
        {},
        dict(current, manual="@all"),
        dict(current, selection_version=2),
        dict(current, destination="x"),
        {k: v for k, v in current.items() if k != "manual"},
        {k: v for k, v in current.items() if k != "destination"},
        dict(current, managed={"a": dict(record, tree=None)}),
        dict(current, managed={"a": dict(record, invocation=None)}),
        dict(current, managed={"a": dict(record, invocation="hidden")}),
    ):
        with pytest.raises(installer.InstallError):
            installer.validate_state(bad, "codex")


@pytest.mark.parametrize("client", ["claude", "codex"])
@pytest.mark.parametrize("args", [(), ("--dry-run",), ("--claude-only", "--selection", "@all")])
def test_unsupported_state_is_refused_without_writes(sandbox, args, client):
    home, source = sandbox
    assert run(source) == 0
    saved = dict(state(home, client), selection_version=installer.STATE_VERSION[client] - 1)
    (state_dir(home) / f"{client}.json").write_text(json.dumps(saved))
    before = installer.fingerprint(home)
    with pytest.raises(installer.PersonNeeded, match=f"Unsupported {client} installation state"):
        run(source, *args)
    assert installer.fingerprint(home) == before


# --- Codex's folder ---------------------------------------------------------------------------


def test_codex_copies_share_one_folder_which_the_state_keeps(sandbox, monkeypatch):
    home, source = sandbox
    skill(source, "delta", name="shared-name")
    codex = home / "custom-agents/skills"
    monkeypatch.setenv("SKILLS_CODEX_DEST", str(codex))
    run(source, "--codex-only")
    assert sorted(os.listdir(codex)) == sorted([ROUTER, "alpha", "beta", "delta"])
    assert not (home / ".codex").exists() and not (home / ".agents").exists()
    assert all(name_of(codex / s) == s and hidden_from_codex(codex / s) for s in ("alpha", "beta", "delta"))
    assert state(home, "codex")["destination"] == str(installer.native(codex))
    monkeypatch.delenv("SKILLS_CODEX_DEST")
    before = installer.fingerprint(home)
    run(source, "--codex-only")
    assert installer.fingerprint(home) == before, "the saved folder is kept"


def test_no_codex_copy_lies_where_other_tools_list_skills(sandbox):
    """Gemini CLI reads ~/.agents/skills/SKILL.md and ~/.agents/skills/*/SKILL.md only (0.63's glob),
    and lists every skill there to its model, which neither hiding key stops; Codex walks six levels
    deep. So Codex's copies sit one folder deeper, where only Codex finds them."""
    home, source = sandbox
    for i in range(6):
        skill(source, f"extra-{i}")
    run(source)
    agents = home / ".agents/skills"
    assert not list(agents.glob("SKILL.md")) and not list(agents.glob("*/SKILL.md"))
    managed = state(home, "codex")["managed"]
    assert len(managed) == 9 and all((home / CODEX / entry / "SKILL.md").is_file() for entry in managed)
    assert state(home, "codex")["destination"] == str(installer.native(agents / installer.AGENTS_FOLDER))


def test_codex_finds_its_folder_however_home_is_spelled(sandbox, monkeypatch, capsys):
    home, source = sandbox
    monkeypatch.setenv("HOME", str(home / "../home"))
    skill(source, "delta")
    run(source, "--codex-only")
    assert all((home / CODEX / s).is_dir() for s in ("alpha", "beta", "delta"))
    capsys.readouterr()
    assert run(source, "--codex-only") == 0
    assert capsys.readouterr().out == "Already current; selection preserved.\n", "its own copies are not foreign"


@pytest.mark.parametrize("target", [".agents", ".agents/skills"])
def test_folders_shared_with_other_tools_are_no_destination(sandbox, monkeypatch, target):
    home, source = sandbox
    monkeypatch.setenv("SKILLS_CODEX_DEST", str(home / target))
    with pytest.raises(installer.InstallError, match="This installer does not own"):
        run(source, "--codex-only")
    assert not os.listdir(home)


@pytest.mark.parametrize("target", [".agents/skills/claude", CODEX, ".codex/skills", ".codex/skills/claude", ".codex"])
@pytest.mark.parametrize("args", [(), ("--claude-only",)])
def test_claudes_copies_never_go_where_codex_reads(sandbox, monkeypatch, target, args):
    home, source = sandbox
    monkeypatch.setenv("SKILLS_CLAUDE_DEST", str(home / target))
    with pytest.raises(installer.InstallError, match="destinations overlap"):
        run(source, *args)
    assert not os.listdir(home)


def test_a_linked_agents_folder_is_never_written_through_and_holds_back_codex_alone(
    sandbox, tmp_path, monkeypatch, capsys
):
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    shared = home / "shared-skills"  # ~/.agents/skills shared with other tools through a link
    skill(shared, "mine", body="the user's own")
    (home / ".agents").mkdir()
    (home / ".agents/skills").symlink_to(shared, target_is_directory=True)
    outside, there = installer.fingerprint(shared), shared / installer.AGENTS_FOLDER
    with pytest.raises(installer.PersonNeeded, match="Refusing symlink directory or ancestor") as held:
        run(source)
    fix = f"with a folder of its own, or set SKILLS_CODEX_DEST={installer.display(there.resolve())} to write there, or"
    assert "Codex is left as it is" in str(held.value) and fix in str(held.value)
    assert installer.fingerprint(shared) == outside and not (home / ".codex").exists()
    assert not (state_dir(home) / "codex.json").exists()
    assert all(hidden_from_claude(home / ".claude/skills" / s) for s in ("alpha", "beta")), "Claude is updated"
    monkeypatch.setenv("SKILLS_CODEX_DEST", str(home / CODEX))  # the link itself, spelled out
    with pytest.raises(installer.InstallError, match="symlink"):
        run(source, "--codex-only")
    monkeypatch.setenv("SKILLS_CODEX_DEST", str(there))
    assert run(source) == 0 and sorted(os.listdir(there)) == ["alpha", ROUTER, "beta"]
    monkeypatch.delenv("SKILLS_CODEX_DEST")
    skill(source, "alpha", body="changed upstream")
    assert run(source) == 0 and "changed upstream" in (there / "alpha/SKILL.md").read_text(), "the state keeps it"
    assert sorted(os.listdir(shared)) == [installer.AGENTS_FOLDER, "mine"]


@pytest.mark.parametrize("recorded", [False, True])
def test_a_link_into_claudes_folder_names_only_the_fix_that_works(sandbox, tmp_path, monkeypatch, recorded):
    """Also while Claude has no copy of this installer's: Codex's folder may not lie in Claude's, the
    default one or a recorded one, so naming it in SKILLS_CODEX_DEST would be refused."""
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    claude = home / ("claude-skills" if recorded else ".claude/skills")
    if recorded:
        monkeypatch.setenv("SKILLS_CLAUDE_DEST", str(claude))
        assert run(source, "--claude-only", "--selection", "", "--manual", "") == 0
        monkeypatch.delenv("SKILLS_CLAUDE_DEST")
    skill(claude, "mine", body="the user's own Claude skill")
    (home / ".agents").mkdir()
    (home / ".agents/skills").symlink_to(claude, target_is_directory=True)
    with pytest.raises(installer.PersonNeeded, match="Replace the link with a folder of its own, or stop") as held:
        run(source, "--codex-only")
    assert "SKILLS_CODEX_DEST" not in str(held.value) and os.listdir(claude) == ["mine"]
    assert run(source, *NO_CODEX) == 0 and run(source, "--codex-only") == 0, "the other way out"
    assert os.listdir(claude) == ["mine"]


def test_a_link_to_itself_blocks_no_update(sandbox, tmp_path):
    """Path.resolve() raises on such a loop before Python 3.13."""
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    (home / ".agents/skills").mkdir(parents=True)
    (home / ".agents/skills/loop").symlink_to("loop", target_is_directory=True)
    assert run(source) == 0
    assert os.path.islink(home / ".agents/skills/loop") and codex_copy(home, "alpha").is_dir()


INTO_CLAUDE = "leads into Claude's skills"
NO_CODEX = ["--codex-only", "--selection", "", "--manual", ""]  # the remedies that keep the link
SEEN_ONLY = ["--claude-only", "--manual", ""]


def link_agents_into(home, link: str, target: Path):
    """~/.agents/skills (or ~/.agents) made a link into Claude's skills folder (or its parent)."""
    (home / link).parent.mkdir(parents=True, exist_ok=True)
    (home / link).symlink_to(target if link.endswith("skills") else target.parent, target_is_directory=True)


@pytest.mark.parametrize("link", [".agents/skills", ".agents"])
def test_an_agents_folder_linked_into_claudes_holds_back_codex_and_hidden_claude_copies(sandbox, tmp_path, link):
    """Codex reads ~/.agents/skills, so through a link into Claude's skills it would list every Claude
    copy, hidden ones included (it ignores disable-model-invocation), and find most names twice ($ID
    would load neither). Neither client fills that folder then: Codex installs nothing, Claude no
    hidden copy, and the run exits 3 naming the remedies, each of which works on its own."""
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    claude = home / ".claude/skills"
    skill(claude, "mine", body="the user's own Claude skill")
    link_agents_into(home, link, claude)
    with pytest.raises(installer.PersonNeeded, match=INTO_CLAUDE) as held:
        run(source)
    assert "Replace the link with a folder" in str(held.value) and " ".join(NO_CODEX[:2]) in str(held.value)
    assert "--codex-only --selection '' --manual ''" in str(held.value) and "--claude-only --manual ''" in str(
        held.value
    )
    assert sorted(os.listdir(claude)) == ["mine"] and not (home / ".codex/skills").exists()
    assert "SKILLS_CODEX_DEST" not in str(held.value), "no advice that would not help here"
    for args in ([], ["--claude-only"]):  # --codex-only alone is fine while Claude has no copy there
        before = installer.fingerprint(home)
        with pytest.raises(installer.PersonNeeded, match=INTO_CLAUDE):
            run(source, *args)
        assert installer.fingerprint(home) == before, f"nothing written for {args}"
    assert run(source, "--dry-run") == 0
    assert run(source, *SEEN_ONLY) == 0 and sorted(os.listdir(claude)) == sorted(["mine", ROUTER])
    before = installer.fingerprint(home)
    with pytest.raises(installer.PersonNeeded, match="Codex is left as it is"):
        run(source, "--codex-only")
    assert installer.fingerprint(home) == before, "now Claude's router is there: Codex alone writes nothing"
    assert run(source, "--claude-only", "--enable", "alpha") == 0 and not hidden_from_claude(claude / "alpha")
    assert run(source, "--claude-only", "--selection", "", "--manual", "") == 0, "an uninstall is never held"
    assert sorted(os.listdir(claude)) == ["mine"]


@pytest.mark.parametrize(
    "where, above",
    [
        (".agents/skills/shared", False),
        (".codex/skills/shared", False),
        (".agents/skills", False),
        (".codex/skills", False),
        (".codex", True),
        (".agents/skills/shared", True),
        (".codex/skills/shared", True),
    ],
    ids=["in-agents", "in-codex", "agents", "codex", "codex-home", "above-in-agents", "above-in-codex"],
)
def test_a_folder_codex_reads_that_leads_into_claudes_gets_no_hidden_claude_copy(sandbox, tmp_path, where, above):
    """Codex follows links in the folders it reads. Through one onto Claude's skills folder or above it
    (the folder itself, or a link in a real ~/.agents/skills or ~/.codex/skills; Codex walks several
    levels) it would list every Claude copy, which carries no Codex policy, and with the whole library
    hidden that is the overflow this design prevents. So Claude writes no hidden copy there and Codex
    nothing: nothing is written at all."""
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    claude = home / ".claude/skills"
    skill(claude, "mine", body="the user's own Claude skill")
    (home / where).parent.mkdir(parents=True, exist_ok=True)
    (home / where).symlink_to(claude.parent if above else claude, target_is_directory=True)
    before = installer.fingerprint(home)
    with pytest.raises(installer.PersonNeeded, match=INTO_CLAUDE) as held:
        run(source)
    assert "--claude-only --manual ''" in str(held.value) and " ".join(NO_CODEX[:2]) in str(held.value)
    assert installer.fingerprint(home) == before, "neither client wrote anything"
    assert sorted(os.listdir(claude)) == ["mine"]


def test_a_link_to_one_claude_skill_holds_nothing_back(sandbox, tmp_path):
    """A link that shares one skill of the user's own with Codex shows Codex that skill alone."""
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    mine = skill(home / ".claude/skills", "mine", body="the user's own Claude skill")
    (home / ".agents/skills").mkdir(parents=True)
    (home / ".agents/skills/mine").symlink_to(mine, target_is_directory=True)
    assert run(source) == 0
    assert hidden_from_claude(home / ".claude/skills/alpha") and hidden_from_codex(codex_copy(home, "alpha"))


def test_the_ways_out_that_keep_the_link(sandbox, tmp_path, capsys):
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    claude = home / ".claude/skills"
    link_agents_into(home, ".agents/skills", claude)
    with pytest.raises(installer.PersonNeeded, match=INTO_CLAUDE):
        run(source)
    assert run(source, *SEEN_ONLY) == 0
    with pytest.raises(installer.PersonNeeded, match="Codex is left as it is"):
        run(source)
    assert run(source, *NO_CODEX) == 0
    capsys.readouterr()
    assert run(source) == 0, "the no-argument update is not held any more"
    assert capsys.readouterr().out == "Already current; selection preserved.\n"
    assert not (home / ".codex/skills").exists() and os.listdir(claude) == [ROUTER]


def test_the_claude_way_out_that_keeps_the_link_says_what_it_removes(sandbox, tmp_path):
    """Once Claude has hidden copies, the link makes Codex list them; `--manual ''` removes them."""
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    assert run(source, "--claude-only") == 0 and hidden_from_claude(home / ".claude/skills/alpha")
    link_agents_into(home, ".agents/skills", home / ".claude/skills")
    with pytest.raises(installer.PersonNeeded, match=INTO_CLAUDE) as held:
        run(source)
    assert "keep Claude to the skills the model sees, which removes its 2 hidden copies: --claude-only --manual ''" in (
        str(held.value)
    )
    assert run(source, *SEEN_ONLY) == 0 and os.listdir(home / ".claude/skills") == [ROUTER]


def test_replacing_the_link_with_a_folder_lets_codex_install(sandbox, tmp_path):
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    link_agents_into(home, ".agents/skills", home / ".claude/skills")
    with pytest.raises(installer.PersonNeeded, match=INTO_CLAUDE):
        run(source)
    (home / ".agents/skills").unlink()
    (home / ".agents/skills").mkdir()  # a folder of Codex's own
    assert run(source) == 0
    assert all(hidden_from_codex(codex_copy(home, s)) for s in ("alpha", "beta"))
    assert all(hidden_from_claude(home / ".claude/skills" / s) for s in ("alpha", "beta"))
    assert not (home / ".codex").exists()


def test_only_claudes_own_folder_holds_back_its_hidden_copies(sandbox, tmp_path, monkeypatch):
    """Claude installed in a custom folder, which the state saves: ~/.agents/skills leading into
    ~/.claude/skills (only the user's own skill there) holds back Codex alone, while a link into the
    saved folder holds back both."""
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    custom = home / "claude-config/skills"
    monkeypatch.setenv("SKILLS_CLAUDE_DEST", str(custom))
    assert run(source, "--claude-only") == 0
    monkeypatch.delenv("SKILLS_CLAUDE_DEST")
    skill(home / ".claude/skills", "mine")
    link_agents_into(home, ".agents/skills", home / ".claude/skills")
    skill(source, "alpha", body="changed upstream")
    with pytest.raises(installer.PersonNeeded, match="Refusing symlink") as held:
        run(source)
    assert INTO_CLAUDE not in str(held.value) and "changed upstream" in (custom / "alpha/SKILL.md").read_text()
    (home / ".agents/skills").unlink()
    link_agents_into(home, ".agents/skills", custom)
    before = installer.fingerprint(home)
    for args in ([], ["--codex-only"], ["--codex-only", "--enable", "alpha"]):
        with pytest.raises(installer.PersonNeeded, match=INTO_CLAUDE):
            run(source, *args)
    assert installer.fingerprint(home) == before


def test_copies_in_a_folder_that_became_a_link_stay_owned(sandbox, tmp_path, monkeypatch, capsys):
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    run(source)
    agents, shared = home / ".agents/skills", home / "shared-skills"
    agents.rename(shared)  # shared with other tools from now on
    agents.symlink_to(shared, target_is_directory=True)
    before, copies = state(home, "codex"), installer.fingerprint(shared)
    skill(source, "alpha", body="changed upstream")
    for args in ([], NO_CODEX):
        with pytest.raises(installer.PersonNeeded, match="Codex is left as it is") as held:
            run(source, *args)
        assert "stop installing" not in str(held.value), "its copies are not removed through the link either"
    assert run(source, *NO_CODEX, "--dry-run") == 0 and "Codex is left as it is" in capsys.readouterr().err
    assert state(home, "codex") == before and installer.fingerprint(shared) == copies
    target = shared / installer.AGENTS_FOLDER
    monkeypatch.setenv("SKILLS_CODEX_DEST", str(target))  # the message's way to update them again
    assert run(source, "--codex-only") == 0
    assert "changed upstream" in (target / "alpha/SKILL.md").read_text() and hidden_from_codex(target / "alpha")
    value = state(home, "codex")
    assert value["destination"] == str(installer.native(target.resolve()))
    assert set(value["managed"]) == set(before["managed"])
    monkeypatch.delenv("SKILLS_CODEX_DEST")
    assert run(source, *NO_CODEX) == 0 and not os.listdir(target), "from then on they can be uninstalled"


def test_copies_merged_into_claudes_folder_name_only_the_fix_that_works(sandbox, tmp_path):
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    run(source)
    (home / CODEX).rename(home / ".claude/skills" / installer.AGENTS_FOLDER)
    (home / ".agents/skills").rmdir()
    link_agents_into(home, ".agents/skills", home / ".claude/skills")
    before = installer.fingerprint(home)
    for args in (["--codex-only"], NO_CODEX):
        with pytest.raises(installer.PersonNeeded, match=INTO_CLAUDE) as held:
            run(source, *args)
        assert str(held.value).endswith("Replace the link with a folder of its own")
    assert installer.fingerprint(home) == before


@pytest.mark.parametrize("where", [".agents/skills", ".codex/skills"])
def test_a_visible_copy_another_tool_left_where_codex_reads_is_never_claimed(sandbox, capsys, where):
    """Another tool's copy of a library tree is never claimed or rewritten: Codex reads it already,
    so none of ours joins it."""
    home, source = sandbox
    theirs = home / where / "beta"
    shutil.copytree(source / "beta", theirs)  # identical to beta's visible Codex copy
    raw = installer.fingerprint(theirs)
    assert installer.DirLibrary(source).derived("codex", "beta", "auto")[1] == {}, "nothing tells it apart"
    capsys.readouterr()
    assert run(source, "--codex-only", "--manual", "", "--selection", "@library,beta") == 0
    assert "beta" not in state(home, "codex")["managed"] and installer.fingerprint(theirs) == raw
    assert any(item["entry"] == "beta" for item in plan(capsys)["clients"][0]["preserved"])
    with pytest.raises(installer.InstallError, match="Frontmatter name conflict"):
        run(source, "--codex-only", "--selection", "@library", "--manual", "beta")
    assert installer.fingerprint(theirs) == raw, "never rewritten as a hidden copy"


def test_codex_copies_drop_plugin_folders_and_neutralize_nested_skills(sandbox):
    home, source = sandbox
    gamma = skill(source, "gamma")
    (gamma / ".claude-plugin").mkdir()
    (gamma / ".claude-plugin/plugin.json").write_text("{}\n")
    skill(gamma / "tools", "inner", name="beta")  # a nested SKILL.md that would shadow beta
    run(source)
    codex, claude = codex_copy(home, "gamma"), home / ".claude/skills/gamma"
    assert not (codex / ".claude-plugin").exists() and not (claude / ".claude-plugin").exists()
    assert name_of(codex / "tools/inner") == "gamma--tools-inner" and hidden_from_codex(codex / "tools/inner")
    assert name_of(claude / "tools/inner") == "beta", "Claude reads only top-level skills"


def test_a_visible_codex_copy_gives_a_nested_skill_the_policy_in_its_own_file(sandbox):
    """A visible copy reads its top-level SKILL.md alone, but each nested one's agents/openai.yaml too."""
    home, source = sandbox
    nest = skill(source, "nest")
    skill(nest, "sub")
    (nest / "sub/agents").mkdir()
    (nest / "sub/agents/openai.yaml").write_text("interface:\n  display_name: Sub\n")
    assert run(source, "--codex-only", "--selection", "nest", "--manual", "") == 0
    copy = codex_copy(home, "nest")
    assert not hidden_from_codex(copy) and name_of(copy) == "nest"
    assert (copy / "sub/agents/openai.yaml").read_text() == (
        "interface:\n  display_name: Sub\npolicy:\n  allow_implicit_invocation: false\n"
    )


@pytest.mark.parametrize("where", [".agents/skills", ".codex/skills"])
def test_a_foreign_codex_skill_keeps_its_name(sandbox, capsys, where):
    home, source = sandbox
    run(source, "--codex-only")
    theirs = skill(home / where, "mine", name="alpha", body="the user's own")
    before = installer.fingerprint(home / where / "mine")
    capsys.readouterr()
    run(source, "--codex-only")
    codex = plan(capsys)["clients"][0]
    assert not codex_copy(home, "alpha").exists(), "two skills named alpha would make $alpha inject neither"
    assert any(item["entry"] == "alpha" and "is taken by" in item["reason"] for item in codex["preserved"])
    assert installer.fingerprint(theirs) == before
    with pytest.raises(installer.InstallError, match="Frontmatter name conflict"):
        run(source, "--codex-only", "--enable", "alpha")


@pytest.mark.parametrize("where", [".agents/skills", ".codex/skills"])
def test_a_foreign_codex_skill_without_a_name_keeps_its_folders(sandbox, where):
    """Codex names such a skill after its folder."""
    home, source = sandbox
    theirs = home / where / "alpha/SKILL.md"
    theirs.parent.mkdir(parents=True)
    theirs.write_text("---\ndescription: the user's own\n---\n")
    assert run(source) == 0
    assert "alpha" not in state(home, "codex")["managed"] and not codex_copy(home, "alpha").exists()
    assert codex_copy(home, "beta").is_dir() and "own" in theirs.read_text()


def test_skills_codex_reads_count_when_its_copies_go_elsewhere(sandbox, monkeypatch, capsys):
    """Codex reads ~/.agents/skills and $CODEX_HOME/skills wherever this install writes, also when
    this run installs Claude first."""
    home, source = sandbox
    monkeypatch.setenv("SKILLS_CODEX_DEST", str(home / "elsewhere"))
    monkeypatch.setenv("CODEX_HOME", str(home / "codex-home"))
    skill(home / ".agents/skills", "mine", name="alpha", body="the user's own")
    skill(home / "codex-home/skills", "mine-too", name="beta", body="the user's own")
    capsys.readouterr()
    assert run(source) == 0
    codex = next(client for client in plan(capsys)["clients"] if client["client"] == "codex")
    taken = {item["entry"] for item in codex["preserved"] if "is taken by" in item["reason"]}
    assert taken == {"alpha", "beta"} and set(state(home, "codex")["managed"]) == {ROUTER}
    assert hidden_from_claude(home / ".claude/skills/alpha")


def test_a_bundled_codex_skill_name_is_never_installed_for_codex(sandbox):
    home, source = sandbox
    skill(source, "skill-creator")  # a --source tree the weekly sync never produces
    run(source)
    assert hidden_from_claude(home / ".claude/skills/skill-creator"), "Claude has no such bundled skill"
    assert not codex_copy(home, "skill-creator").exists() and "skill-creator" not in state(home, "codex")["managed"]
    with pytest.raises(installer.InstallError, match="collides with reserved library entry: skill-creator"):
        run(source, "--codex-only", "--enable", "skill-creator")


def test_a_claude_copy_named_like_a_claude_code_command_is_named_after_its_id(sandbox, capsys):
    """Claude Code also resolves /NAME through a personal skill's frontmatter name, so a library skill
    `name: review` under any ID would take over /review, its allowed-tools and !`...` lines included.
    Its Claude copy, hidden or visible, is named after its ID; any other name stays an alias."""
    home, source = sandbox
    skill(source, "review--up--0123456789", name="review")
    skill(source, "planner", name="Plan")
    skill(source, "delta", name="shared-name")
    assert run(source) == 0
    claude = home / ".claude/skills"
    assert (claude / "review--up--0123456789/SKILL.md").read_text() == (
        f'---\n{installer.HIDDEN_KEY}: true\nname: "review--up--0123456789"\n'
        "description: Use review--up--0123456789\n---\nbody\n"
    )
    assert name_of(claude / "planner") == "planner" and hidden_from_claude(claude / "planner")
    assert state(home, "claude")["managed"]["planner"]["name"] == "planner"
    assert name_of(claude / "delta") == "shared-name" and hidden_from_claude(claude / "delta")
    assert run(source, "--claude-only", "--enable", "planner") == 0
    assert name_of(claude / "planner") == "planner" and not hidden_from_claude(claude / "planner")
    capsys.readouterr()
    assert run(source) == 0 and capsys.readouterr().out == "Already current; selection preserved.\n"


def test_a_codex_folder_that_would_overflow_is_refused_before_writing(sandbox, monkeypatch, capsys):
    home, source = sandbox
    monkeypatch.setattr(installer, "ROOT_CAP", 5)  # two folders on the way and three skills fit, one more does not
    skill(home / ".agents/skills", "foreign")
    before = installer.fingerprint(home)
    with pytest.raises(installer.PersonNeeded, match="Refusing to fill .* with 3 skill folders and 3 other"):
        run(source, "--codex-only")
    assert installer.fingerprint(home) == before
    assert run(source, "--codex-only", "--dry-run") == 0
    assert "Refusing to fill" in capsys.readouterr().err
    assert run(source, "--codex-only", "--manual", "") == 0, "fewer skills fit"


def test_an_overflowing_codex_folder_holds_back_codex_alone(sandbox, monkeypatch):
    home, source = sandbox
    monkeypatch.setattr(installer, "ROOT_CAP", 5)
    skill(home / ".agents/skills", "foreign")  # say, many skills another tool put there
    codex = installer.fingerprint(home / ".agents")
    with pytest.raises(installer.PersonNeeded, match=r"Refusing to fill .*\(--codex-only --manual\)"):
        run(source)
    assert installer.fingerprint(home / ".agents") == codex and not (state_dir(home) / "codex.json").exists()
    assert all(hidden_from_claude(home / ".claude/skills" / s) for s in ("alpha", "beta")), "Claude still updates"


def test_a_mass_removal_holds_back_only_its_client(sandbox):
    home, source = sandbox
    for i in range(23):
        skill(source, f"extra-{i:02d}")
    run(source)
    run(source, "--codex-only", "--manual", "alpha")
    for i in range(23):
        shutil.rmtree(source / f"extra-{i:02d}")  # a broken library, as far as Claude can tell
    skill(source, "alpha", body="changed upstream")
    claude = installer.fingerprint(home / ".claude/skills")
    with pytest.raises(installer.PersonNeeded, match="Refusing to remove 23 of 26 managed claude skills"):
        run(source)
    assert installer.fingerprint(home / ".claude/skills") == claude
    assert "changed upstream" in (codex_copy(home, "alpha") / "SKILL.md").read_text(), "Codex still updates"


def test_a_name_conflict_holds_back_codex_alone(sandbox):
    home, source = sandbox
    run(source)
    run(source, "--codex-only", "--enable", "alpha")
    skill(home / ".agents/skills", "mine", name="alpha", body="another tool's")
    skill(source, "beta", body="changed upstream")
    before = [installer.fingerprint(home / folder) for folder in (".codex", ".agents")]
    with pytest.raises(installer.PersonNeeded, match=r"name conflict with preserved .*mine: alpha \(codex:alpha\)"):
        run(source)
    assert [installer.fingerprint(home / folder) for folder in (".codex", ".agents")] == before
    assert "changed upstream" in (home / ".claude/skills/beta/SKILL.md").read_text(), "Claude still updates"


def test_folders_codex_walks_first_count_toward_the_cap(sandbox, monkeypatch):
    """Codex walks ~/.agents/skills breadth first: the folder itself, its folders (other tools' skills
    and this installer's), then theirs, where the copies are. Every folder it reaches first counts."""
    home, source = sandbox
    monkeypatch.setattr(installer, "ROOT_CAP", 7)  # one foreign skill fits, two do not
    for name in ("foreign-one", "foreign-two"):  # other tools' skills in ~/.agents/skills
        (skill(home / ".agents/skills", name) / "references").mkdir()
    before = installer.fingerprint(home)
    message = rf"Refusing to fill .*{installer.AGENTS_FOLDER} with 3 skill folders and 6 other folders"
    with pytest.raises(installer.PersonNeeded, match=message):
        run(source, "--codex-only")
    assert installer.fingerprint(home) == before
    shutil.rmtree(home / ".agents/skills/foreign-two")
    assert run(source, "--codex-only") == 0


def test_the_cap_counts_other_tools_folders_through_a_linked_agents_folder(sandbox, tmp_path, monkeypatch):
    """With ~/.agents/skills a link and SKILLS_CODEX_DEST set inside its target, as the message says,
    Codex still walks ~/.agents/skills first, so its folders count as they do in a real folder."""
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    monkeypatch.setattr(installer, "ROOT_CAP", 7)
    shared = home / "shared-skills"
    for name in ("foreign-one", "foreign-two"):
        (skill(shared, name) / "references").mkdir()
    (home / ".agents").mkdir()
    (home / ".agents/skills").symlink_to(shared, target_is_directory=True)
    monkeypatch.setenv("SKILLS_CODEX_DEST", str(shared / installer.AGENTS_FOLDER))
    before = installer.fingerprint(home)
    message = rf"Refusing to fill .*{installer.AGENTS_FOLDER} with 3 skill folders and 6 other folders"
    with pytest.raises(installer.PersonNeeded, match=message):
        run(source, "--codex-only")
    assert installer.fingerprint(home) == before
    shutil.rmtree(shared / "foreign-two")
    assert run(source, "--codex-only") == 0
    assert run(source, "--codex-only") == 0, "its own folder, reached through the link, is no other folder"


# --- Updates and recovery


def test_restoring_clients_separately_leaves_the_other_install_untouched(sandbox):
    home, source = sandbox
    assert run(source) == 0
    backup = str(installer.backup_dirs(installer.native(state_dir(home)))[-1])
    codex = state(home, "codex")
    assert run(source, "--claude-only", "--restore", backup) == 0
    assert not (state_dir(home) / "claude.json").exists()
    assert state(home, "codex") == codex
    with pytest.raises(installer.InstallError, match="Nothing claude left to restore"):
        run(source, "--claude-only", "--restore", backup)
    assert run(source, "--restore", backup) == 0
    assert not (state_dir(home) / "codex.json").exists()
    with pytest.raises(installer.InstallError, match="already restored"):
        run(source, "--restore", backup)


def test_the_restore_order_names_each_later_claude_transaction_newest_first(sandbox):
    """Only the later transactions that still hold a part of this client's, newest first: not one of
    the other client's alone, not one already restored, not the refused transaction itself."""
    home, source = sandbox
    assert run(source, "--claude-only") == 0
    backups = lambda: installer.backup_dirs(installer.native(state_dir(home)))  # noqa: E731
    [initial] = backups()
    skill(source, "alpha", body="changed upstream")
    assert run(source, "--claude-only") == 0
    assert run(source, "--codex-only") == 0, "Codex's first install: no part of Claude's"
    skill(source, "beta", body="changed upstream")
    assert run(source, "--claude-only") == 0
    first, codex, last = backups()[1:]
    with pytest.raises(installer.InstallError) as error:
        run(source, "--restore", str(initial), "--dry-run")
    assert str(error.value).endswith(f"newest first: {installer.display(last)}, {installer.display(first)}")
    assert run(source, "--claude-only", "--restore", str(last)) == 0
    with pytest.raises(installer.InstallError) as error:
        run(source, "--restore", str(initial), "--dry-run")
    assert str(error.value).endswith(f"newest first: {installer.display(first)}"), "a restored one is done"
    assert run(source, "--restore", str(first)) == 0 and run(source, "--claude-only", "--restore", str(initial)) == 0
    assert not (state_dir(home) / "claude.json").exists()


def test_saved_ids_that_left_the_library_are_dropped_with_a_warning(sandbox, monkeypatch, capsys):
    home, source = sandbox
    run(source, "--claude-only", "--selection", "alpha,beta")
    run(source, "--codex-only", "--selection", "@library,beta")
    shutil.rmtree(source / "beta")
    capsys.readouterr()
    assert run(source, "--dry-run") == 0
    selections = {c["client"]: c["selection"] for c in plan(capsys)["clients"]}
    assert selections == {"claude": ["alpha"], "codex": ["@library"]}
    monkeypatch.setattr(installer, "SUMMARY_ACTIONS", 0)
    assert run(source) == 0
    out, err = capsys.readouterr()
    assert "Updated claude: 0 copied, 1 removed; 1 visible, 0 hidden" in out
    assert "Updated codex: 0 copied, 1 removed; 1 visible, 1 hidden" in out
    for client in ("claude", "codex"):
        assert err.count(f"{client}: dropping saved IDs that left the library (see --list --search): beta") == 1
    assert state(home, "claude")["selection"] == ["alpha"] and state(home, "codex")["selection"] == ["@library"]
    run(source, "--claude-only", "--manual", "alpha")
    shutil.rmtree(source / "alpha")
    assert run(source, "--claude-only") == 0
    assert (state(home, "claude")["selection"], state(home, "claude")["manual"]) == ([], [])
    with pytest.raises(installer.InstallError, match="Unknown source IDs"):
        run(source, "--claude-only", "--enable", "alpha")


KILLED_INSIDE_APPLY = """
import os, sys
sys.path.insert(0, sys.argv[1])
from scripts import install_skills as installer
original, moves = installer.move, []
def move(source, target):
    original(source, target)
    moves.append(target)
    if len(moves) == 2:
        os._exit(137)
installer.move = move
installer.main(sys.argv[2:])
"""


def test_a_codex_update_killed_halfway_is_recovered_and_finished(sandbox, capsys):
    home, source = sandbox
    run(source, "--codex-only")
    for skill_id in ("alpha", "beta"):
        skill(source, skill_id, body="changed upstream")
    command = [sys.executable, "-B", "-c", KILLED_INSIDE_APPLY, str(ROOT), "--source", str(source), "--codex-only"]
    assert subprocess.run(command, capture_output=True).returncode == 137
    capsys.readouterr()
    assert run(source, "--codex-only") == 0
    assert "Recovered an interrupted update" in capsys.readouterr().out
    assert sorted(os.listdir(home / CODEX)) == ["alpha", ROUTER, "beta"]
    assert all("changed upstream" in (codex_copy(home, s) / "SKILL.md").read_text() for s in ("alpha", "beta"))


def test_a_saved_destination_of_the_other_client_still_counts_when_overridden(sandbox, monkeypatch):
    home, source = sandbox
    run(source, "--claude-only")
    monkeypatch.setenv("SKILLS_CLAUDE_DEST", str(home / "elsewhere/skills"))
    monkeypatch.setenv("SKILLS_CODEX_DEST", str(home / ".claude/skills"))
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="destinations overlap"):
        run(source, "--codex-only")
    assert installer.fingerprint(home) == before
