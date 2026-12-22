"""Temporary HOME contract tests: no live client configuration is ever touched."""

from __future__ import annotations

import errno
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from scripts import install_skills as installer
from tests.gitfixtures import git, without_pyyaml

ROOT = Path(__file__).resolve().parents[1]
POSIX_MODES = pytest.mark.skipif(os.name == "nt", reason="native Windows has no POSIX permission bits")


def can_symlink(tmp_path):
    try:
        (tmp_path / "symlink-probe").symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        return False
    (tmp_path / "symlink-probe").unlink()
    return True


def snapshot(root):
    """Every entry's mtime, size and mode: an unchanged run must not rewrite anything."""
    return {str(p): (p.lstat().st_mtime_ns, p.lstat().st_size, p.lstat().st_mode) for p in sorted(root.rglob("*"))}


def skill(root, skill_id, name=None, body="body", description=None):
    p = root / skill_id
    p.mkdir(parents=True, exist_ok=True)
    (p / "SKILL.md").write_text(
        f"---\nname: {name or skill_id}\ndescription: {description or ('Use ' + skill_id)}\n---\n{body}\n"
    )
    (p / "helper.txt").write_text("support file\n")
    return p


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    source = tmp_path / "repo/skills"
    skill(source, "alpha")
    skill(source, "beta")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData/Local"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    for key in list(os.environ):
        if key.startswith("SKILLS_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("SKILLS_PYTHON", sys.executable)
    return home, source


def run(source, *args):
    return installer.main(["--source", str(source), *args])


def state_dir(home):
    return home / ("AppData/Local" if os.name == "nt" else ".local/share") / "awesome-skills"


def state(home, client="codex"):
    return json.loads((state_dir(home) / f"{client}.json").read_text())


def backups(home):
    return sorted((state_dir(home) / "backups").iterdir())


def listed(capsys, source, *args):
    capsys.readouterr()
    run(source, "--list", *args)
    return json.loads(capsys.readouterr().out)


def hidden_from_claude(path) -> bool:
    return (path / "SKILL.md").read_text().startswith(f"---\n{installer.HIDDEN_KEY}: true\n")


def hidden_from_codex(path) -> bool:
    policy = path / installer.POLICY_FILE
    return policy.is_file() and "allow_implicit_invocation: false" in policy.read_text()


def codex_copy(home, skill_id):
    """Where a new Codex copy lands: sha256(ID) mod 2 picks the first or the second root."""
    second = f".agents/skills/{installer.AGENTS_FOLDER}"  # one folder below where other tools look
    return home / (second if installer.placement(skill_id) else ".codex/skills") / skill_id


def test_first_install_and_no_argument_updater(sandbox, capsys):
    home, source = sandbox
    run(source)
    codex = home / ".codex/skills"
    claude = home / ".claude/skills"
    assert sorted(p.name for p in claude.iterdir()) == ["alpha", installer.ROUTER, "beta"]
    assert all(codex_copy(home, s).is_dir() for s in ("alpha", "beta")) and (codex / installer.ROUTER).is_dir()
    assert hidden_from_claude(claude / "alpha") and not hidden_from_claude(claude / installer.ROUTER)
    assert (
        hidden_from_codex(codex_copy(home, "beta")) and not (codex / installer.ROUTER / installer.POLICY_FILE).exists()
    )
    run(source, "--codex-only", "--enable", "alpha")
    assert not hidden_from_codex(codex_copy(home, "alpha")) and hidden_from_codex(codex_copy(home, "beta"))
    before, times = installer.fingerprint(home), snapshot(home)
    capsys.readouterr()
    run(source)  # consumer updater: no selection/client arguments
    assert capsys.readouterr().out == "Already current; selection preserved.\n"
    assert installer.fingerprint(home) == before
    assert snapshot(home) == times
    assert state(home)["selection"] == ["@library", "alpha"]
    assert state(home)["manual"] == ["@all"] and state(home)["selection_version"] == 2
    assert state(home, "claude")["selection"] == ["@library"]
    assert state(home, "claude")["managed"]["beta"]["invocation"] == "manual"
    assert state(home, "claude")["managed"]["beta"]["origins"]
    assert state(home, "claude")["managed"]["beta"]["tree"] == installer.tree_id(
        installer.local_listing(source / "beta")
    )
    assert not (home / ".cache").exists()


def test_pyyaml_is_imported_only_to_parse_whole_frontmatter(monkeypatch):
    monkeypatch.setitem(sys.modules, "yaml", None)  # import yaml now raises ImportError
    data = b"---\nname: alpha\ndescription: Use alpha\n---\nbody\n"
    assert installer.frontmatter_name(data, "alpha") == "alpha"
    with pytest.raises(installer.InstallError, match="reads every SKILL.md with PyYAML"):
        installer.metadata(data, "alpha")


def test_checkout_install_without_pyyaml_fails_once_with_a_clear_message(sandbox, tmp_path):
    home, source = sandbox
    env = without_pyyaml(tmp_path, dict(os.environ))
    command = [sys.executable, "-B", str(ROOT / "scripts/install_skills.py"), "--source", str(source)]
    for args in ([], ["--dry-run"], ["--list"]):
        result = subprocess.run([*command, *args], capture_output=True, text=True, env=env)
        assert result.returncode == 1, result.stderr
        assert result.stderr.count("awesome-skills:") == 1, result.stderr
        assert "Installing from a checkout or --source reads every SKILL.md with PyYAML" in result.stderr
        assert "needs only the standard library" in result.stderr
    assert not list(home.iterdir()), "nothing is written before the check"


def test_a_path_the_output_encoding_lacks_does_not_fail_an_install(sandbox):
    """Captured output uses the ANSI code page on Windows, which may lack the user's own name."""
    home, source = sandbox
    home /= "\u738b"
    home.mkdir()
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), LOCALAPPDATA=str(home / "AppData/Local"))
    command = [sys.executable, "-B", str(ROOT / "scripts/install_skills.py"), "--source", str(source)]
    result = subprocess.run(command, capture_output=True, env=dict(env, PYTHONIOENCODING="cp1252"))
    assert result.returncode == 0, result.stderr
    assert b"\\u738b" in result.stdout.split(b"Recovery backup: ")[1]


def test_unselected_copies_are_never_adopted_or_removed(sandbox, capsys):
    # An unmanaged directory identical to a library skill is not ours to remove.
    home, source = sandbox
    codex = home / ".codex/skills"
    shutil.copytree(source, codex)
    existing = {name: installer.fingerprint(codex / name) for name in ("alpha", "beta")}
    run(source, "--codex-only", "--manual", "")
    assert {name: installer.fingerprint(codex / name) for name in ("alpha", "beta")} == existing
    assert set(state(home)["managed"]) == {installer.ROUTER}
    plan = json.loads(capsys.readouterr().out.split("Recovery backup:")[0])
    assert {"entry": "alpha", "reason": "not installed by awesome-skills"} in plan["clients"][0]["preserved"]
    run(source, "--restore", str(backups(home)[-1]))
    assert sorted(os.listdir(codex)) == ["alpha", "beta"]
    assert not (state_dir(home) / "codex.json").exists()


def test_user_edit_extra_file_mode_and_unknown_are_preserved(sandbox):
    home, source = sandbox
    claude = home / ".claude/skills"
    shutil.copytree(source, claude)
    (claude / "alpha/helper.txt").write_text("user modified support file")
    (claude / "beta/extra.txt").write_text("user added file")
    skill(claude, "unowned")
    skill(claude, installer.ROUTER, body="the user's own")
    old = {p.name: installer.fingerprint(p) for p in claude.iterdir()}
    run(source, "--claude-only", "--manual", "alpha,beta")  # by name: @all would claim no raw copy, edited or not
    assert {p.name: installer.fingerprint(p) for p in claude.iterdir()} == old
    assert state(home, "claude")["managed"] == {}


@POSIX_MODES
def test_permission_change_prevents_adoption(sandbox):
    home, source = sandbox
    target = home / ".claude/skills/alpha"
    target.parent.mkdir(parents=True)
    shutil.copytree(source / "alpha", target)
    mode = (target / "helper.txt").stat().st_mode & 0o777
    (target / "helper.txt").chmod(0o640 if mode == 0o600 else 0o600)  # differs from the source under any umask
    before = installer.fingerprint(target)
    run(source, "--claude-only", "--manual", "alpha")
    assert installer.fingerprint(target) == before and "alpha" not in state(home, "claude")["managed"]


def test_symlinks_hidden_renamed_copies_and_agents_protected(sandbox, tmp_path):
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    codex = home / ".codex/skills"
    codex.mkdir(parents=True)
    (codex / "alpha").symlink_to(source / "alpha", target_is_directory=True)
    (codex / "first-party").symlink_to(source / "beta", target_is_directory=True)
    skill(codex / ".system", "bundled")
    shutil.copytree(source / "beta", codex / "different-directory")
    skill(home / ".agents/skills", "agents-only")
    (home / ".agents/config.json").write_text("user config")
    assert all(installer.protected(codex / name) for name in ["alpha", "first-party", ".system"])
    assert not installer.protected(codex / "different-directory")  # kept as unowned, not by name
    agents = installer.fingerprint(home / ".agents")
    old = {p.name: installer.fingerprint(p) for p in codex.iterdir()}
    run(source, "--codex-only")
    assert all(installer.fingerprint(codex / k) == h for k, h in old.items())
    assert installer.fingerprint(home / ".agents") == agents


def test_modified_managed_copy_survives_updates_and_deselection(sandbox):
    home, source = sandbox
    run(source, "--codex-only", "--enable", "alpha")
    alpha = home / ".codex/skills/alpha"
    (alpha / "SKILL.md").write_text((alpha / "SKILL.md").read_text() + "user edit")
    before = installer.fingerprint(alpha)
    run(source)
    run(source)
    run(source, "--codex-only", "--disable", "alpha")
    run(source)
    assert installer.fingerprint(alpha) == before
    assert "alpha" not in state(home)["selection"]


def test_caches_in_a_copy_are_not_user_edits(sandbox):
    """Running a skill's own script leaves __pycache__ in the copy, and Finder a .DS_Store."""
    home, source = sandbox
    run(source)
    alpha, beta = home / ".claude/skills/alpha", home / ".claude/skills/beta"

    def use(copy):
        (copy / "scripts/__pycache__").mkdir(parents=True, exist_ok=True)
        (copy / "scripts/__pycache__/helper.cpython-314.pyc").write_bytes(b"bytecode")
        (copy / ".DS_Store").write_bytes(b"view")

    for skill_id in ("alpha", "beta"):
        (source / skill_id / "scripts").mkdir()
        (source / skill_id / "scripts/helper.py").write_text("X = 1\n")
    run(source)
    for copy in (alpha, beta, codex_copy(home, "alpha")):
        use(copy)
    (beta / "scripts/helper.py").write_text("X = 'user edit'\n")
    revise(source)
    assert run(source) == 0
    for copy in (alpha, codex_copy(home, "alpha")):
        assert (copy / "helper.txt").read_text() == "alpha revised\n"
    assert (beta / "scripts/helper.py").read_text() == "X = 'user edit'\n", "a real edit beside a cache still counts"
    use(alpha)
    run(source, "--claude-only", "--manual", "")
    assert not alpha.exists() and beta.exists()


@pytest.mark.parametrize("args", [(), ("--claude-only", "--manual", "")])
def test_a_copy_recorded_with_its_sources_caches_is_still_owned(sandbox, args):
    """Earlier installers also hashed the caches that a local source tree held."""
    home, source = sandbox
    (source / "alpha/__pycache__").mkdir()
    (source / "alpha/__pycache__/helper.cpython-314.pyc").write_bytes(b"bytecode")
    run(source)
    alpha, path = home / ".claude/skills/alpha", state_dir(home) / "claude.json"
    record = state(home, "claude")
    record["managed"]["alpha"]["sha256"] = installer.digest(installer.tree(alpha, skip=()))
    assert record != state(home, "claude")
    path.write_text(json.dumps(record))
    revise(source)
    assert run(source, *args) == 0
    assert not alpha.exists() if args else (alpha / "helper.txt").read_text() == "alpha revised\n"


def test_a_backup_recorded_with_its_sources_caches_is_restored(sandbox, monkeypatch):
    home, source = sandbox
    (source / "alpha/__pycache__").mkdir()
    (source / "alpha/__pycache__/helper.cpython-314.pyc").write_bytes(b"bytecode")
    copies = (home / ".claude/skills/alpha", codex_copy(home, "alpha"))
    with monkeypatch.context() as earlier:
        earlier.setattr(installer.tree, "__defaults__", ((),))
        run(source)
        before = [installer.fingerprint(copy) for copy in copies]
        revise(source)
        run(source)
    assert run(source, "--restore", str(backups(home)[-1])) == 0
    assert [installer.digest(installer.tree(copy, skip=())) for copy in copies] == before


def test_a_modified_copy_behind_the_library_is_named_on_every_update(sandbox, capsys):
    home, source = sandbox
    run(source)
    (home / ".claude/skills/alpha/helper.txt").write_text("user edit")
    capsys.readouterr()
    assert run(source) == 0
    assert capsys.readouterr().err == "", "an edit of the current version is no news"
    skill(source, "alpha", body="fixed upstream")
    for _ in range(2):  # the first run updates the Codex copy
        assert run(source) == 0
        out, err = capsys.readouterr()
        assert err == "awesome-skills: warning: kept modified copies that are behind the library: claude:alpha\n"
    assert out == "Already current; selection preserved.\n"


def test_claude_existing_user_edit_does_not_block_codex_fix(sandbox):
    home, source = sandbox
    target = home / ".claude/skills/alpha"
    skill(target.parent, "alpha", body="user modified")
    before = installer.fingerprint(target)
    run(source)
    run(source)
    assert installer.fingerprint(target) == before
    assert (home / ".codex/skills" / installer.ROUTER / "SKILL.md").exists()


def test_a_user_folder_in_another_case_blocks_no_update(sandbox, monkeypatch):
    """Where the file system ignores case, the user's `Alpha` is listed as such but is `alpha`, too."""
    home, source = sandbox
    theirs = skill(home / ".claude/skills", "alpha", body="the user's own")
    before, listing = installer.fingerprint(theirs), Path.iterdir

    def spelled(self):
        return (p.with_name("Alpha") if p.name == "alpha" and ".claude" in p.parts else p for p in listing(self))

    monkeypatch.setattr(Path, "iterdir", spelled)
    assert run(source) == 0
    assert installer.fingerprint(theirs) == before and "alpha" not in state(home, "claude")["managed"]
    assert hidden_from_claude(home / ".claude/skills/beta") and hidden_from_codex(codex_copy(home, "alpha"))


def test_client_selections_are_independent(sandbox):
    home, source = sandbox
    run(source)
    codex_before = installer.fingerprint(home / ".codex")
    run(source, "--claude-only", "--selection", "beta")
    assert installer.fingerprint(home / ".codex") == codex_before
    assert hidden_from_claude(home / ".claude/skills/alpha") and not hidden_from_claude(home / ".claude/skills/beta")
    assert not (home / ".claude/skills" / installer.ROUTER).exists()
    claude_before = installer.fingerprint(home / ".claude")
    run(source, "--codex-only", "--selection", "alpha")
    assert installer.fingerprint(home / ".claude") == claude_before
    run(source)
    assert state(home)["selection"] == ["alpha"]
    assert state(home, "claude")["selection"] == ["beta"]


def test_update_adds_only_new_claude_skill_and_preserves_codex_choice(sandbox):
    home, source = sandbox
    run(source)
    skill(source, "gamma")
    (source / "alpha/helper.txt").write_text("upstream update")
    run(source)
    assert hidden_from_claude(home / ".claude/skills/gamma")
    assert hidden_from_codex(codex_copy(home, "gamma"))
    assert state(home)["selection"] == ["@library"]
    assert (home / ".claude/skills/alpha/helper.txt").read_text() == "upstream update"


def test_new_library_skill_manifest_is_accepted_by_later_runs(sandbox):
    # Ownership never depends on a name: what one run records, later runs and restore accept.
    home, source = sandbox
    run(source)
    skill(source, "late-upstream")
    run(source)
    assert "late-upstream" in state(home, "claude")["managed"]
    before = installer.fingerprint(home)
    run(source)
    assert installer.fingerprint(home) == before
    run(source, "--claude-only", "--enable", "late-upstream")
    assert not hidden_from_claude(home / ".claude/skills/late-upstream")
    run(source, "--claude-only", "--disable", "late-upstream")
    assert hidden_from_claude(home / ".claude/skills/late-upstream"), "deselected skills stay installed, hidden"
    run(source, "--claude-only", "--manual", "")
    assert not (home / ".claude/skills/late-upstream").exists()
    run(source, "--restore", str(backups(home)[-1]))
    assert hidden_from_claude(home / ".claude/skills/late-upstream")


def test_codex_installs_identical_aliases_each_under_its_own_name(sandbox, capsys):
    home, source = sandbox
    shutil.copytree(source / "alpha", source / "alias")
    run(source, "--codex-only", "--selection", "alpha,alias", "--manual", "")
    for skill_id in ("alias", "alpha"):
        copy = codex_copy(home, skill_id) / "SKILL.md"
        assert installer.frontmatter_name(copy.read_bytes(), skill_id) == skill_id
    assert sorted(state(home)["managed"]) == ["alias", "alpha"]
    info = state(home)["managed"]["alias"]
    assert info["source_ids"] == ["alias"] and info["name"] == "alias"
    assert "origins" in info
    index = listed(capsys, source)
    assert index["skills"]["alias"]["origins"]
    assert index["skills"]["alias"]["tree"] == index["skills"]["alpha"]["tree"]


def test_search_reads_the_listed_text_not_its_json(sandbox, capsys):
    home, source = sandbox
    text = "---\nname: gamma\ndescription: Use \u4e2d\u6587 tools\n---\nbody\n"
    (source / "gamma").mkdir()
    (source / "gamma/SKILL.md").write_bytes(text.encode())
    origin = {"repository": "https://example.test/one.git", "path": "packs/first", "current": True}
    (source.parent / installer.PROVENANCE).write_text(json.dumps({"beta": {"origins": [origin]}}))
    found = {"ALPHA": ["alpha"], "\u4e2d\u6587": ["gamma"], "example.test/ONE": ["beta"], "packs/": ["beta"]}
    for words, ids in {**found, "": ["alpha", "beta", "gamma"], "tree": [], "origins": [], "true": []}.items():
        assert list(listed(capsys, source, "--search", words)["skills"]) == ids, words


def test_codex_names_same_name_variants_after_their_ids(sandbox, capsys):
    home, source = sandbox
    skill(source, "variant", name="alpha", body="different content")
    run(source, "--codex-only", "--selection", "alpha,variant")
    variant = codex_copy(home, "variant")
    assert installer.frontmatter_name((variant / "SKILL.md").read_bytes(), "variant") == "variant"
    assert "different content" in (variant / "SKILL.md").read_text()
    assert not hidden_from_codex(variant) and not hidden_from_codex(codex_copy(home, "alpha"))
    assert listed(capsys, source)["conflicts"] == {"alpha": ["alpha", "variant"]}


def test_claude_resolves_conflicting_aliases_even_without_an_index(sandbox, capsys):
    home, source = sandbox
    skill(source, "variant", name="alpha", body="different content")
    run(source)
    report = json.JSONDecoder().raw_decode(capsys.readouterr().out)[0]
    assert report["clients"][0]["conflicts"] == {}
    for skill_id in ("alpha", "variant"):
        copy = home / ".claude/skills" / skill_id / "SKILL.md"
        assert installer.frontmatter_name(copy.read_bytes(), skill_id) == skill_id
    assert hidden_from_codex(codex_copy(home, "alpha")) and hidden_from_codex(codex_copy(home, "variant"))


def test_external_same_name_collision_fails_before_mutation(sandbox):
    home, source = sandbox
    skill(home / ".codex/skills", "user-alpha", name="alpha", body="custom")
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="name conflict"):
        run(source, "--codex-only", "--enable", "alpha")
    assert installer.fingerprint(home) == before


def test_deselect_and_restore(sandbox):
    home, source = sandbox
    run(source, "--codex-only", "--manual", "")
    run(source, "--codex-only", "--enable", "alpha")
    run(source, "--codex-only", "--disable", "alpha")
    assert not (home / ".codex/skills/alpha").exists()
    recovery = backups(home)[-1]
    run(source, "--restore", str(recovery))
    assert (home / ".codex/skills/alpha").exists()
    assert "alpha" in state(home)["selection"]


@pytest.mark.parametrize("args", [(), ("--codex-only", "--enable", "alpha"), ("--claude-only",)])
def test_dry_run_zero_writes_and_no_mkdir(sandbox, args):
    home, source = sandbox
    before = installer.fingerprint(home)
    run(source, *args, "--dry-run")
    assert installer.fingerprint(home) == before
    assert not (home / ".codex").exists()
    assert not (home / ".cache").exists()
    assert not (home / ".local").exists()


def test_dry_run_existing_install_and_restore_zero_writes(sandbox):
    home, source = sandbox
    shutil.copytree(source, home / ".codex/skills")
    before = installer.fingerprint(home)
    run(source, "--codex-only", "--dry-run")
    assert installer.fingerprint(home) == before
    run(source, "--codex-only")
    before = installer.fingerprint(home)
    run(source, "--restore", str(backups(home)[-1]), "--dry-run")
    assert installer.fingerprint(home) == before


def test_restore_refuses_later_user_modification(sandbox):
    home, source = sandbox
    run(source, "--codex-only", "--enable", "alpha")
    backup = backups(home)[-1]
    (home / ".codex/skills/alpha/helper.txt").write_text("edit after installation")
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="overwrite changes"):
        run(source, "--restore", str(backup))
    assert installer.fingerprint(home) == before


def test_restore_takes_the_lock(sandbox):
    home, source = sandbox
    run(source, "--claude-only")
    with installer.state_lock(state_dir(home)), pytest.raises(installer.LockBusy):
        run(source, "--restore", str(backups(home)[-1]))
    assert (home / ".claude/skills/alpha").exists()


@pytest.mark.parametrize("skill_id, damage", [("alpha", "missing"), ("alpha", "edited"), ("gamma", "missing")])
def test_restore_refuses_a_damaged_saved_copy(sandbox, skill_id, damage):
    """Of a replaced skill (alpha) or of one the update removed (gamma)."""
    home, source = sandbox
    skill(source, "gamma")
    run(source, "--claude-only")
    revise(source)
    shutil.rmtree(source / "gamma")
    run(source, "--claude-only")
    backup = backups(home)[-1]
    if damage == "missing":
        shutil.rmtree(backup / "claude" / skill_id)
    else:
        (backup / "claude" / skill_id / "helper.txt").write_text("edited\n")
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="Missing or changed recovery copy"):
        run(source, "--restore", str(backup))
    assert installer.fingerprint(home) == before


def test_local_router_points_at_running_helper_and_source(sandbox):
    home, source = sandbox
    run(source, "--codex-only")
    body = (home / ".codex/skills" / installer.ROUTER / "SKILL.md").read_text()
    launcher = state_dir(home) / "bin/awesome-skills"
    assert f"{installer.launcher_call(installer.native(state_dir(home)))} search --client codex WORDS" in body
    text = launcher.read_text()
    assert str(ROOT / "scripts/install_skills.py") in text and str(ROOT / "scripts/search_skills.py") in text
    assert f"--source {source}" in text.replace("'", "")
    assert not (home / ".cache").exists()


@pytest.mark.skipif(os.name == "nt", reason="install.sh is the POSIX bootstrap; install.ps1 is covered separately")
def test_local_shell_updater_preserves_selection_without_arguments(sandbox):
    home, source = sandbox
    clone = source.parent
    shutil.copytree(ROOT / "scripts", clone / "scripts")
    shutil.copy2(ROOT / "install.sh", clone / "install.sh")
    first = subprocess.run(
        ["bash", str(clone / "install.sh"), "--codex-only", "--enable", "alpha"], capture_output=True
    )
    assert first.returncode == 0, first.stderr
    rerun = subprocess.run(["bash", str(clone / "install.sh")], capture_output=True)
    assert rerun.returncode == 0, rerun.stderr
    assert state(home)["selection"] == ["@library", "alpha"]
    assert hidden_from_codex(codex_copy(home, "beta")) and not hidden_from_codex(codex_copy(home, "alpha"))


@pytest.mark.parametrize("flags, message", [(["--search", "alpha"], "add --list"), (["--remote"], "not a downloaded")])
def test_a_flag_that_would_be_ignored_is_refused(sandbox, monkeypatch, capsys, flags, message):
    """--search alone would update both clients, --source with --remote install another library."""
    home, source = sandbox
    monkeypatch.setenv("SKILLS_REPOSITORY_URL", (home / "no-remote").as_uri())
    with pytest.raises(SystemExit) as exc:
        run(source, *flags)
    assert exc.value.code == 2 and message in capsys.readouterr().err
    assert not list(home.iterdir())


def test_a_local_install_needs_the_installer_file_itself(sandbox):
    """Without a file of its own (a script on standard input, or `python -c`) the installer knows no
    absolute path for itself, its search helper or sync_skills.py: a local install then refuses
    before writing, never leaving a launcher or a router (whose allowed-tools would pre-approve it)
    that runs a script named relative to the caller's folder."""
    home, source = sandbox
    code = (ROOT / "scripts/install_skills.py").read_text()
    command = [sys.executable, "-B", "-", "--claude-only"]
    result = subprocess.run(command, cwd=source.parent, input=code, capture_output=True, text=True)
    assert result.returncode == 1 and "scripts/install_skills.py" in result.stderr, result.stderr
    assert not os.path.lexists(home / ".claude") and not os.path.lexists(home / ".local")
    with pytest.raises(installer.InstallError, match="absolute"):
        installer.launchers(home, home, type("Local", (), {"router_command": lambda self: ("install_skills.py", [])})())


STORAGE = pytest.mark.parametrize("variable", ["SKILLS_DATA_DIR", "SKILLS_STATE_DIR"])


@STORAGE
def test_reject_symlink_destination_and_discovered_storage(sandbox, monkeypatch, tmp_path, variable):
    home, source = sandbox
    (home / ".codex").mkdir()
    if can_symlink(tmp_path):
        (home / ".codex/skills").symlink_to(source, target_is_directory=True)
        with pytest.raises(installer.InstallError, match="symlink"):
            run(source, "--codex-only")
        (home / ".codex/skills").unlink()
    monkeypatch.setenv(variable, str(home / ".codex/skills/cache"))
    with pytest.raises(installer.InstallError, match="disjoint"):
        run(source, "--codex-only")


def test_install_ignores_the_users_cache_directory(sandbox, tmp_path):
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    shared = tmp_path / "shared-cache"
    shared.mkdir()
    (home / ".cache").symlink_to(shared, target_is_directory=True)
    assert run(source) == 0
    assert not list(shared.iterdir())


@pytest.mark.parametrize("flags", [(), ("--dry-run",), ("--list",), ("--list-subsets",), ("--list-optional",)])
def test_unsupported_index_is_refused_without_writes(sandbox, flags):
    home, source = sandbox
    (source.parent / installer.INDEX).write_text(json.dumps({"schema": 1, "skills": {}}))
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="Unsupported library index"):
        run(source, *flags)
    assert installer.fingerprint(home) == before


def test_selection_changes_require_explicit_client(sandbox):
    _, source = sandbox
    with pytest.raises(SystemExit):
        run(source, "--enable", "alpha")


def test_modified_managed_copy_not_pruned_using_historical_dedup_hash(sandbox):
    home, source = sandbox
    run(source, "--codex-only", "--enable", "alpha")
    codex = home / ".codex/skills"
    (codex / "alpha/helper.txt").write_text("user edit")
    shutil.copytree(source / "alpha", codex / "user-alpha")
    before = installer.fingerprint(codex / "alpha")
    run(source, "--codex-only")
    assert installer.fingerprint(codex / "alpha") == before
    assert (codex / "user-alpha").exists()


def test_unmanaged_copy_with_identical_external_is_left_in_place(sandbox):
    home, source = sandbox
    codex = home / ".codex/skills"
    shutil.copytree(source, codex)
    shutil.copytree(source / "alpha", codex / "user-alpha")
    run(source, "--codex-only", "--enable", "alpha")
    assert (codex / "alpha").exists() and (codex / "user-alpha").exists()
    assert "alpha" not in state(home)["managed"]


def test_managed_copy_with_identical_external_is_removed(sandbox):
    home, source = sandbox
    codex = home / ".codex/skills"
    run(source, "--codex-only", "--enable", "alpha")
    shutil.copytree(source / "alpha", codex / "user-alpha")
    run(source, "--codex-only")
    assert not (codex / "alpha").exists() and (codex / "user-alpha").exists()
    assert "alpha" not in state(home)["managed"]


def test_a_library_skill_named_like_the_router_never_replaces_it(sandbox, capsys):
    home, source = sandbox
    skill(source, "other-router", name=installer.ROUTER)
    run(source, "--codex-only", "--enable", "other-router")
    other = codex_copy(home, "other-router")
    assert installer.frontmatter_name((other / "SKILL.md").read_bytes(), "other") == "other-router"
    router = home / ".codex/skills" / installer.ROUTER / "SKILL.md"
    assert "search --client codex" in router.read_text()
    capsys.readouterr()
    run(source, "--claude-only")
    assert json.loads(capsys.readouterr().out.split("Recovery backup:")[0])["clients"][0]["conflicts"] == {
        installer.ROUTER: [installer.ROUTER, "other-router"]
    }


def test_agents_name_conflict_is_read_only(sandbox):
    home, source = sandbox
    skill(home / ".agents/skills", "user-alpha", name="alpha", body="different")
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="name conflict"):
        run(source, "--codex-only", "--enable", "alpha")
    assert installer.fingerprint(home) == before


def test_overlapping_client_destinations_are_rejected(sandbox, monkeypatch):
    home, source = sandbox
    monkeypatch.setenv("SKILLS_CLAUDE_DEST", str(home / ".codex/skills"))
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="destinations overlap"):
        run(source)
    assert installer.fingerprint(home) == before


def test_failed_preparation_skips_only_that_entry_and_exits_nonzero(sandbox, monkeypatch, capsys):
    home, source = sandbox
    codex = home / ".codex/skills"
    shutil.copytree(source, codex)
    before = installer.fingerprint(codex)
    original = installer.write_tree

    def fail(entries, target):
        if "prepared" in target.parts:
            target.mkdir(parents=True)
            (target / "SKILL.md").write_text("partial copy")
            raise OSError("simulated storage failure")
        return original(entries, target)

    monkeypatch.setattr(installer, "write_tree", fail)
    assert run(source, "--codex-only", "--manual", "") == 1
    assert "simulated storage failure" in capsys.readouterr().err
    assert installer.fingerprint(codex) == before
    assert not [
        f for f in backups(home)[-1].rglob("*") if f.is_file() and f.name != "restore.json"
    ], "partial copy left"
    monkeypatch.setattr(installer, "write_tree", original)
    assert run(source) == 0
    assert (codex / installer.ROUTER / "SKILL.md").is_file()


def test_one_failing_skill_does_not_block_the_others(sandbox, monkeypatch, capsys):
    home, source = sandbox
    original = installer.DirLibrary.materialize

    def fail_alpha(self, skill_id, target):
        if skill_id == "alpha":
            raise OSError("simulated unwritable path")
        original(self, skill_id, target)

    monkeypatch.setattr(installer.DirLibrary, "materialize", fail_alpha)
    assert run(source) == 1
    err = capsys.readouterr().err
    assert "claude:alpha" in err and "simulated unwritable path" in err
    claude = home / ".claude/skills"
    assert sorted(os.listdir(claude)) == [installer.ROUTER, "beta"]
    assert set(state(home, "claude")["managed"]) == {installer.ROUTER, "beta"}
    assert (home / ".codex/skills" / installer.ROUTER).is_dir()
    monkeypatch.setattr(installer.DirLibrary, "materialize", original)
    assert run(source) == 0
    assert sorted(os.listdir(claude)) == ["alpha", installer.ROUTER, "beta"]
    before, record = installer.fingerprint(claude / "alpha"), state(home, "claude")["managed"]["alpha"]
    revise(source)
    monkeypatch.setattr(installer.DirLibrary, "materialize", fail_alpha)
    assert run(source) == 1
    assert installer.fingerprint(claude / "alpha") == before, "a failed update keeps the copy and its record"
    assert state(home, "claude")["managed"]["alpha"] == record
    monkeypatch.setattr(installer.DirLibrary, "materialize", original)
    assert run(source) == 0
    assert (claude / "alpha/helper.txt").read_text() == "alpha revised\n"


@STORAGE
def test_storage_dotdot_cannot_bypass_discovery_separation(sandbox, monkeypatch, variable):
    home, source = sandbox
    (home / "unused").mkdir()
    monkeypatch.setenv(variable, str(home / "unused/../.codex/skills/full-cache"))
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="disjoint"):
        run(source, "--codex-only")
    assert installer.fingerprint(home) == before


def test_single_client_cannot_target_other_clients_saved_destination(sandbox, monkeypatch):
    home, source = sandbox
    run(source)
    before = installer.fingerprint(home / ".claude")
    monkeypatch.setenv("SKILLS_CODEX_DEST", str(home / ".claude/skills"))
    with pytest.raises(installer.InstallError, match="destinations overlap"):
        run(source, "--codex-only")
    assert installer.fingerprint(home / ".claude") == before


def test_custom_destination_persists_for_no_argument_updater(sandbox, monkeypatch):
    home, source = sandbox
    dest = home / "custom-codex/skills"
    monkeypatch.setenv("SKILLS_CODEX_DEST", str(dest))
    run(source, "--codex-only", "--enable", "alpha")
    monkeypatch.delenv("SKILLS_CODEX_DEST")
    run(source)
    assert state(home)["destination"] == str(installer.native(dest))
    assert (dest / "alpha").exists()
    assert not (home / ".codex/skills").exists()


def test_reserved_router_directory_id_requires_explicit_choice(sandbox):
    home, source = sandbox
    skill(source, installer.ROUTER, name="different-frontmatter-name")
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="reserved library entry"):
        run(source, "--codex-only", "--enable", installer.ROUTER)
    assert installer.fingerprint(home) == before


def test_a_claude_code_command_name_is_never_a_claude_copy(sandbox):
    """A personal skill folder takes over /NAME from Claude Code's own command or bundled skill of that
    name (/init, /security-review, /claude-api), and the model listing still shows the bundled text:
    such a library ID gets no Claude copy, hidden or not. Codex has no such command, so it keeps one."""
    home, source = sandbox
    for skill_id in ("init", "Security-Review"):
        skill(source, skill_id)
    run(source)
    claude = sorted(os.listdir(home / ".claude/skills"))
    assert claude == ["alpha", installer.ROUTER, "beta"], "no init, no Security-Review"
    assert codex_copy(home, "init").is_dir() and codex_copy(home, "Security-Review").is_dir()
    with pytest.raises(installer.InstallError, match="reserved library entry: init"):
        run(source, "--claude-only", "--enable", "init")
    assert installer.CODEX_SYSTEM_SKILLS.isdisjoint(installer.CLAUDE_COMMANDS)


def test_restore_rejects_path_traversal_entry(sandbox):
    home, source = sandbox
    run(source, "--codex-only", "--enable", "alpha")
    backup = backups(home)[-1]
    journal_path = backup / "restore.json"
    journal = json.loads(journal_path.read_text())
    journal["clients"][0]["actions"][0]["entry"] = "../user-config.txt"
    journal_path.write_text(json.dumps(journal))
    unrelated = home / ".codex/user-config.txt"
    unrelated.write_text("configuration")
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="Invalid managed entry"):
        run(source, "--restore", str(backup))
    assert installer.fingerprint(home) == before


def test_broken_symlink_state_is_never_replaced(sandbox, tmp_path):
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    root = state_dir(home)
    root.mkdir(parents=True)
    (root / "codex.json").symlink_to(home / "missing-state.json")
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="symlink state"):
        run(source, "--codex-only")
    assert installer.fingerprint(home) == before


def test_empty_selection_persists(sandbox):
    home, source = sandbox
    run(source, "--codex-only")
    run(source, "--codex-only", "--selection", "", "--manual", "")
    run(source)
    assert state(home)["selection"] == [] and state(home)["manual"] == []
    assert list((home / ".codex/skills").iterdir()) == []


def test_source_using_router_directory_can_be_selected_without_generated_router(sandbox):
    home, source = sandbox
    skill(source, installer.ROUTER, name="explicit-source-variant")
    run(source, "--claude-only", "--selection", installer.ROUTER)
    assert installer.fingerprint(home / ".claude/skills" / installer.ROUTER) == installer.fingerprint(
        source / installer.ROUTER
    )
    run(source, "--codex-only", "--selection", installer.ROUTER)
    copy = (home / ".codex/skills" / installer.ROUTER / "SKILL.md").read_bytes()
    assert installer.frontmatter_name(copy, "copy") == installer.ROUTER, "renamed to its ID, not generated"


def test_cross_filesystem_preflight_preserves_all_live_entries(sandbox, monkeypatch):
    home, source = sandbox
    codex = home / ".codex/skills"
    shutil.copytree(source, codex)
    before = installer.fingerprint(codex)
    state_root = installer.native(state_dir(home))
    original = Path.stat

    def other_device(path, *args, **kwargs):
        result = original(path, *args, **kwargs)
        if path == state_root:
            fields = list(result)
            fields[2] = result.st_dev + 1
            return os.stat_result(fields)
        return result

    monkeypatch.setattr(Path, "stat", other_device)
    with pytest.raises(installer.InstallError, match="same filesystem"):
        run(source, "--codex-only")
    assert installer.fingerprint(codex) == before
    assert not (home / ".cache").exists()


def test_state_lock_prevents_concurrent_apply(sandbox):
    home, source = sandbox
    state_root = state_dir(home)
    with installer.state_lock(state_root), pytest.raises(installer.InstallError, match="Another"):
        run(source, "--codex-only")
    assert not (home / ".codex").exists()


def test_installation_does_not_require_git(sandbox, monkeypatch):
    home, source = sandbox
    monkeypatch.setattr(installer, "find_git", lambda: None)
    run(source, "--codex-only")
    assert (home / ".codex/skills" / installer.ROUTER).exists()


@STORAGE
@pytest.mark.parametrize("relative", ["workspace/.agents/skills/full", "workspace/.codex/skills/full"])
def test_storage_cannot_move_overload_into_project_discovery(sandbox, monkeypatch, relative, variable):
    home, source = sandbox
    monkeypatch.setenv(variable, str(home / relative))
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="disjoint"):
        run(source, "--codex-only")
    assert installer.fingerprint(home) == before


@STORAGE
def test_storage_cannot_move_overload_into_custom_codex_home(sandbox, monkeypatch, variable):
    home, source = sandbox
    monkeypatch.setenv("CODEX_HOME", str(home / "custom-codex"))
    monkeypatch.setenv(variable, str(home / "custom-codex/skills/full"))
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="disjoint"):
        run(source, "--codex-only")
    assert installer.fingerprint(home) == before


def test_single_client_cannot_target_symlinked_claude_collection(sandbox, monkeypatch, tmp_path):
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    actual = home / "shared-claude"
    shutil.copytree(source, actual / "skills")
    (home / ".claude").symlink_to(actual, target_is_directory=True)
    monkeypatch.setenv("SKILLS_CODEX_DEST", str(actual / "skills"))
    before = installer.fingerprint(actual)
    with pytest.raises(installer.InstallError, match="destinations overlap"):
        run(source, "--codex-only")
    assert installer.fingerprint(actual) == before


@STORAGE
def test_storage_cannot_target_symlinked_global_discovery(sandbox, monkeypatch, tmp_path, variable):
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    actual = home / "shared-claude"
    actual.mkdir()
    (home / ".claude").symlink_to(actual, target_is_directory=True)
    monkeypatch.setenv(variable, str(actual / "skills/full-cache"))
    before = installer.fingerprint(home)
    with pytest.raises(installer.InstallError, match="disjoint"):
        run(source, "--codex-only")
    assert installer.fingerprint(home) == before


def test_claude_modified_alias_conflict_does_not_abort_no_argument_updater(sandbox):
    home, source = sandbox
    shutil.copytree(source / "alpha", source / "alias")
    shutil.copytree(source, home / ".claude/skills")
    alpha = home / ".claude/skills/alpha"
    (alpha / "helper.txt").write_text("user modified Claude skill")
    before = installer.fingerprint(alpha)
    run(source, "--codex-only")
    codex_before = installer.fingerprint(home / ".codex")
    run(source)
    run(source)
    assert installer.fingerprint(alpha) == before
    assert (home / ".claude/skills/alias").exists()
    assert installer.fingerprint(home / ".codex") == codex_before


# Stands in for SIGKILL on every platform: the process ends inside apply, no finally runs.
KILLED_INSIDE_APPLY = """
import os, sys
sys.path.insert(0, sys.argv[1])
from scripts import install_skills as installer
original, moves = installer.move, []
def move(source, target):
    original(source, target)
    moves.append(target)
    if len(moves) == int(sys.argv[2]):
        os._exit(137)
installer.move = move
installer.main(sys.argv[3:])
"""


def killed_inside_apply(source, after_moves, *args):
    command = [sys.executable, "-B", "-c", KILLED_INSIDE_APPLY, str(ROOT), str(after_moves), "--source", str(source)]
    result = subprocess.run([*command, *args], capture_output=True, text=True)
    assert result.returncode == 137, result.stderr


def revise(source):
    for skill_id in ("alpha", "beta"):
        (source / skill_id / "helper.txt").write_text(f"{skill_id} revised\n")


def test_update_killed_mid_apply_is_undone_then_completed(sandbox, capsys):
    home, source = sandbox
    run(source)
    revise(source)
    killed_inside_apply(source, 3)  # alpha replaced, beta moved out, manifest not written
    claude = home / ".claude/skills"
    assert not (claude / "beta").exists()
    assert installer.interrupted_transaction(installer.native(state_dir(home))) is not None
    capsys.readouterr()
    assert run(source) == 0
    assert "Recovered an interrupted update" in capsys.readouterr().out
    assert all((claude / s / "helper.txt").read_text() == f"{s} revised\n" for s in ("alpha", "beta"))
    assert installer.interrupted_transaction(installer.native(state_dir(home))) is None
    assert run(source) == 0
    assert capsys.readouterr().out == "Already current; selection preserved.\n"


def test_interrupted_update_with_a_later_user_edit_needs_a_person(sandbox):
    home, source = sandbox
    run(source)
    revise(source)
    killed_inside_apply(source, 3)
    alpha = home / ".claude/skills/alpha"
    (alpha / "helper.txt").write_text("edited after the crash\n")
    before = installer.fingerprint(home / ".claude")
    with pytest.raises(installer.PersonNeeded, match="could not be undone automatically.*--restore"):
        run(source)
    assert installer.fingerprint(home / ".claude") == before
    result = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts/install_skills.py"), "--source", str(source)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == installer.NEEDS_PERSON, result.stderr


@pytest.mark.parametrize("change", ["edited", "deleted"])
def test_entries_an_interrupted_update_never_moved_do_not_block_its_rollback(sandbox, change):
    home, source = sandbox
    skill(source, "gamma")
    run(source)
    revise(source)
    shutil.rmtree(source / "gamma")
    killed_inside_apply(source, 1)  # alpha moved out; beta not replaced and gamma not removed yet
    claude = home / ".claude/skills"
    for copy in (claude / "beta", claude / "gamma"):
        if change == "edited":
            (copy / "helper.txt").write_text("edited after the crash\n")
        else:
            shutil.rmtree(copy)
    assert run(source) == 0
    assert (claude / "alpha/helper.txt").read_text() == "alpha revised\n"
    if change == "edited":
        assert all((claude / s / "helper.txt").read_text() == "edited after the crash\n" for s in ("beta", "gamma"))
    else:
        assert (claude / "beta/helper.txt").read_text() == "beta revised\n" and not (claude / "gamma").exists()


def test_exception_mid_apply_rolls_back_at_once(sandbox, monkeypatch):
    home, source = sandbox
    run(source)
    claude = home / ".claude/skills"
    before, record = installer.fingerprint(claude), state(home, "claude")
    revise(source)
    original, calls = installer.move, []

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) == 3:
            raise OSError("simulated rename failure")
        original(src, dst)

    monkeypatch.setattr(installer, "move", flaky)
    with pytest.raises(OSError, match="simulated rename failure"):
        run(source)
    assert installer.fingerprint(claude) == before and state(home, "claude") == record
    monkeypatch.setattr(installer, "move", original)
    assert run(source) == 0
    assert (claude / "beta/helper.txt").read_text() == "beta revised\n"


@pytest.mark.parametrize("step", ["planned", "prepare_copies"])
def test_an_edit_made_while_an_update_runs_is_never_replaced(sandbox, monkeypatch, step):
    home, source = sandbox
    run(source, "--claude-only")
    revise(source)
    alpha, beta = (home / ".claude/skills" / s / "helper.txt" for s in ("alpha", "beta"))
    original = getattr(installer, step)

    def edited_after(*args):
        result = original(*args)
        beta.write_text("edited meanwhile\n")
        return result

    monkeypatch.setattr(installer, step, edited_after)
    with pytest.raises(installer.InstallError, match="Destination changed since planning"):
        run(source, "--claude-only")
    assert (alpha.read_text(), beta.read_text()) == ("support file\n", "edited meanwhile\n")
    assert len(backups(home)) == (1 if step == "planned" else 2), "an edit seen in time starts no transaction"
    monkeypatch.setattr(installer, step, original)
    assert run(source, "--claude-only") == 0
    assert (alpha.read_text(), beta.read_text()) == ("alpha revised\n", "edited meanwhile\n")


def test_a_selection_another_run_saved_meanwhile_is_not_overwritten(sandbox, monkeypatch):
    home, source = sandbox  # a local run plans before it takes the lock
    run(source, "--claude-only")
    original = installer.planned

    def other_run_after(*args):
        result = original(*args)
        monkeypatch.setattr(installer, "planned", original)
        run(source, "--claude-only", "--manual", "alpha")
        return result

    monkeypatch.setattr(installer, "planned", other_run_after)
    with pytest.raises(installer.InstallError, match="Selection changed since planning"):
        run(source, "--claude-only", "--enable", "beta")
    assert state(home, "claude")["manual"] == ["alpha"] and state(home, "claude")["selection"] == ["@library"]


def test_old_backups_are_pruned_to_the_newest_few(sandbox, monkeypatch):
    home, source = sandbox
    monkeypatch.setenv("SKILLS_KEEP_BACKUPS", "2")
    run(source)
    for _ in range(2):
        run(source, "--codex-only", "--enable", "alpha")
        run(source, "--codex-only", "--disable", "alpha")
    kept = backups(home)
    assert len(kept) == 2
    run(source, "--restore", str(kept[-1]))
    assert (home / ".codex/skills/alpha").exists()


def test_an_old_backup_that_cannot_be_deleted_fails_nothing(sandbox, monkeypatch, capsys):
    """The update is done when the pruning starts: a file held open leaves the backup for a later one."""
    home, source = sandbox
    monkeypatch.setenv("SKILLS_KEEP_BACKUPS", "1")
    run(source)
    revise(source)
    capsys.readouterr()
    held, rmdir = backups(home)[0].name, os.rmdir

    def refuse(path, **kwargs):
        if Path(path).name == held:
            raise PermissionError(13, "in use", path)
        rmdir(path, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(os, "rmdir", refuse)
        assert run(source) == 0
    assert "for a later run" in capsys.readouterr().err and len(backups(home)) == 2
    assert installer.WINDOWS or backups(home)[0].stat().st_mode & 0o700 == 0o700, "a later run can read the folder"
    (source / "alpha/helper.txt").write_text("alpha revised again\n")
    assert run(source) == 0 and len(backups(home)) == 1


@pytest.mark.parametrize("damaged", ["restore.json", "claude.json"])
def test_an_unreadable_state_file_is_named(sandbox, damaged):
    home, source = sandbox
    run(source, "--claude-only")
    (path,) = state_dir(home).rglob(damaged)
    path.write_bytes(b"")
    with pytest.raises(installer.InstallError, match="Cannot read .*: Expecting value") as error:
        run(source)
    assert str(path) in str(error.value)


def test_atomic_json_leaves_no_temporary_file_on_failure(tmp_path, monkeypatch):
    def refuse(*_):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(installer.os, "replace", refuse)
    with pytest.raises(OSError, match="simulated"):
        installer.atomic_json(tmp_path / "state.json", {"a": 1})
    assert list(tmp_path.iterdir()) == []


def test_a_state_file_held_open_is_replaced_once_released(tmp_path, monkeypatch):
    original, tries = os.replace, []

    def held_once(source, target):
        tries.append(target)
        if len(tries) == 1:
            raise PermissionError(errno.EACCES, "Access is denied")
        original(source, target)

    monkeypatch.setattr(installer.os, "replace", held_once)
    monkeypatch.setattr(installer.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(installer, "WINDOWS", True)
    installer.atomic_json(tmp_path / "state.json", {"a": 1})
    assert len(tries) == 2 and [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_update_that_would_remove_most_managed_skills_is_refused(sandbox):
    home, source = sandbox
    for i in range(23):
        skill(source, f"extra-{i:02d}")
    run(source)
    for i in range(23):
        shutil.rmtree(source / f"extra-{i:02d}")
    claude = home / ".claude/skills"
    before = installer.fingerprint(claude)
    with pytest.raises(installer.PersonNeeded, match="Refusing to remove 23 of 26 managed claude skills.*--allow"):
        run(source)
    result = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts/install_skills.py"), "--source", str(source)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == installer.NEEDS_PERSON, result.stderr
    assert installer.fingerprint(claude) == before
    assert run(source, "--allow-mass-removal") == 0
    assert sorted(os.listdir(claude)) == ["alpha", installer.ROUTER, "beta"]


def test_explicit_selection_change_is_not_a_mass_removal(sandbox):
    home, source = sandbox
    for i in range(23):
        skill(source, f"extra-{i:02d}")
    run(source)
    assert run(source, "--codex-only", "--manual", "") == 0, "an explicit empty manual set removes hidden copies"
    assert sorted(os.listdir(home / ".codex/skills")) == [installer.ROUTER]
    assert not os.listdir(home / ".agents/skills" / installer.AGENTS_FOLDER)
    assert run(source, "--claude-only", "--selection", "alpha", "--manual", "") == 0
    assert sorted(os.listdir(home / ".claude/skills")) == ["alpha"]


@pytest.mark.skipif(os.name == "nt", reason="these names cannot be created on Windows at all")
def test_unportable_local_entries_are_skipped_with_a_warning(sandbox, capsys):
    home, source = sandbox
    skill(source, "colon")
    (source / "colon/a:b.txt").write_text("not a Windows name\n")
    skill(source, "aux")
    assert run(source) == 0
    err = capsys.readouterr().err
    assert "skipping library entry colon" in err and "skipping library entry aux" in err
    assert sorted(os.listdir(home / ".claude/skills")) == ["alpha", installer.ROUTER, "beta"]


def without_flock(monkeypatch):
    def unsupported(fd):
        raise OSError(errno.ENOLCK, "No locks available")  # as on an NFS home without lockd

    monkeypatch.setattr(installer, "kernel_lock", unsupported)


def lock_file(home):
    return installer.native(state_dir(home)) / ".lock.excl"


def hold_lock_file(home, started):
    lock = lock_file(home)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_bytes(json.dumps({"token": "other-run", "started": started}).encode())
    return lock


def test_without_flock_an_exclusive_lock_file_takes_its_place(sandbox, monkeypatch):
    home, source = sandbox
    without_flock(monkeypatch)
    assert run(source) == 0
    assert not lock_file(home).exists()
    hold_lock_file(home, time.time())
    with pytest.raises(installer.LockBusy, match="Another awesome-skills installer is running"):
        run(source)
    hold_lock_file(home, time.time() - installer.STALE_LOCK_SECONDS - 60)
    assert run(source) == 0, "a lock older than any run is stale"
    assert not lock_file(home).exists() and not list(lock_file(home).parent.glob(".lock.excl.stale-*"))


def test_an_unreadable_old_lock_file_is_stale_by_its_age(sandbox, monkeypatch):
    home, source = sandbox
    without_flock(monkeypatch)
    lock = hold_lock_file(home, 0)
    lock.write_bytes(b"{partial")  # its run died while writing it
    old = time.time() - installer.STALE_LOCK_SECONDS - 60
    os.utime(lock, (old, old))
    assert run(source) == 0
    lock.write_bytes(b"{partial")
    with pytest.raises(installer.LockBusy):
        run(source)  # the same content written just now is a live lock


def test_takeover_never_keeps_a_lock_another_run_just_took(sandbox, monkeypatch):
    home, source = sandbox
    without_flock(monkeypatch)
    lock = hold_lock_file(home, time.time() - installer.STALE_LOCK_SECONDS - 60)
    fresh = json.dumps({"token": "contender", "started": time.time()}).encode()
    original = os.rename

    def contender_first(src, dst):
        if Path(src) == lock:  # between our read and our rename, a contender took the lock over
            lock.unlink()
            lock.write_bytes(fresh)
        return original(src, dst)

    monkeypatch.setattr(installer.os, "rename", contender_first)
    with pytest.raises(installer.LockBusy):
        run(source)
    assert lock.read_bytes() == fresh, "the contender's lock is put back"
    assert not list(lock.parent.glob(".lock.excl.stale-*"))
    assert not (home / ".claude").exists()


def test_a_lock_that_vanishes_during_takeover_is_retried(sandbox, monkeypatch):
    home, source = sandbox
    without_flock(monkeypatch)
    lock = hold_lock_file(home, time.time() - installer.STALE_LOCK_SECONDS - 60)
    original = os.rename

    def released(src, dst):
        if Path(src) == lock:
            lock.unlink()  # its owner (or another contender) removed it first
        return original(src, dst)

    monkeypatch.setattr(installer.os, "rename", released)
    assert run(source) == 0
    assert not lock.exists()


def test_a_state_directory_that_cannot_be_locked_fails_with_advice(sandbox, monkeypatch):
    _, source = sandbox
    without_flock(monkeypatch)
    original = os.open

    def refuse(path, flags, *args, **kwargs):
        if str(path).endswith(".lock.excl"):
            raise PermissionError(errno.EACCES, "Permission denied")
        return original(path, flags, *args, **kwargs)

    monkeypatch.setattr(installer.os, "open", refuse)
    with pytest.raises(installer.InstallError, match="set SKILLS_STATE_DIR and SKILLS_DATA_DIR"):
        run(source)


def test_backups_are_ordered_by_their_clock_independent_stamp(sandbox):
    home, source = sandbox
    run(source)
    root = installer.native(state_dir(home)) / "backups"
    journal = (installer.backup_dirs(installer.native(state_dir(home)))[-1] / "restore.json").read_text()
    # Local wall-clock names that run backwards across a daylight-saving change:
    later = root / "20261101T013000-02000000000000000002-bbbbbbbb"
    earlier = root / "20261101T015959-02000000000000000001-aaaaaaaa"
    for path, status in ((earlier, "complete"), (later, "applying")):
        path.mkdir()
        (path / "restore.json").write_text(journal.replace('"status": "complete"', f'"status": "{status}"'))
    ordered = installer.backup_dirs(installer.native(state_dir(home)))
    assert ordered[-2:] == [installer.native(earlier), installer.native(later)]
    assert installer.interrupted_transaction(installer.native(state_dir(home))) == installer.native(later)
    (later / "restore.json").write_text(journal)
    (earlier / "restore.json").write_text(journal.replace('"status": "complete"', '"status": "applying"'))
    found = installer.interrupted_transaction(installer.native(state_dir(home)))
    assert found == installer.native(earlier), "every kept journal is checked, not only the newest"


@pytest.mark.skipif(shutil.which("git") is None, reason="git unavailable")
def test_a_local_tree_reads_its_revision_from_its_own_checkout_alone(tmp_path):
    """DIR/skills takes DIR's revision from DIR/.git only: a repository above DIR, such as another
    user's in a shared temporary directory, is never read."""
    commit = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "x"]
    above, checkout = tmp_path / "shared", tmp_path / "shared/work"
    git("init", "-q", str(above))
    git("-C", str(above), *commit)
    skill(checkout / "skills", "alpha")
    assert installer.DirLibrary(installer.native(checkout / "skills")).revision == "unversioned"
    git("init", "-q", str(checkout))
    git("-C", str(checkout), *commit)
    head = git("-C", str(checkout), "rev-parse", "HEAD").strip()
    assert installer.DirLibrary(installer.native(checkout / "skills")).revision == head


def test_a_local_tree_may_still_contain_links(sandbox, tmp_path):
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    linked = skill(source, "linked")
    (linked / "helper-link").symlink_to("helper.txt")
    assert run(source, "--claude-only") == 0
    installed = home / ".claude/skills/linked/helper-link"
    assert installer.is_link(installed) and os.readlink(installed) == "helper.txt"
    assert "linked" in state(home, "claude")["managed"]


def test_no_link_of_a_local_tree_reaches_codex(sandbox, tmp_path, capsys):
    """Codex follows directory links in its skill roots, and a link's target may turn into a folder
    later: a SKILL.md through one would be listed with its own name and no policy, in the model's
    catalog. A skill with a link anywhere gets no Codex copy (exit 1 naming it); Claude, which reads
    only the top-level SKILL.md and never writes through a link, still gets its copy."""
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    outside = skill(tmp_path / "elsewhere", "elsewhere-skill")  # a folder outside the tree, with a SKILL.md
    (skill(source, "peer-link") / "peer").symlink_to(source / "beta", target_is_directory=True)
    (skill(source, "outside-link") / "deep/away").parent.mkdir(parents=True)
    (source / "outside-link/deep/away").symlink_to(outside, target_is_directory=True)
    (skill(source, "file-link") / "notes.md").symlink_to("helper.txt")
    linked = ["file-link", "outside-link", "peer-link"]
    before = installer.fingerprint(tmp_path / "elsewhere"), installer.fingerprint(source)
    capsys.readouterr()
    assert run(source) == 1
    err = capsys.readouterr().err
    assert all(f"codex:{s} (Cannot install {s} for Codex:" in err for s in linked), err
    assert "claude:" not in err
    for root in (home / ".codex/skills", home / ".agents/skills"):
        assert not set(linked) & set(os.listdir(root)) and not [p for p in root.rglob("*") if p.is_symlink()]
    assert not set(linked) & set(state(home, "codex")["managed"])
    assert all(hidden_from_claude(home / ".claude/skills" / s) for s in linked), "Claude's copies are hidden"
    assert installer.is_link(home / ".claude/skills/peer-link/peer")
    assert (installer.fingerprint(tmp_path / "elsewhere"), installer.fingerprint(source)) == before
    assert hidden_from_codex(codex_copy(home, "beta")), "the skill a link led to is installed once, hidden"


def test_hiding_and_renaming_never_write_through_a_link(sandbox, tmp_path, capsys):
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    shared = tmp_path / "shared"
    skill(shared, "master", name="shared-original-name")
    (shared / "agents").mkdir()
    (shared / "agents/openai.yaml").write_text("interface:\n  display_name: Shared\n")
    (skill(source, "linked-md") / "SKILL.md").unlink()
    (source / "linked-md/SKILL.md").symlink_to(shared / "master/SKILL.md")
    (skill(source, "linked-agents") / "agents").symlink_to(shared / "agents", target_is_directory=True)
    outside = installer.fingerprint(shared)
    capsys.readouterr()
    assert run(source) == 1
    assert installer.fingerprint(shared) == outside, "nothing outside the destinations is written"
    err = capsys.readouterr().err
    assert "claude:linked-md (Cannot edit linked-md/SKILL.md: it is or lies below a symbolic link)" in err
    assert "codex:linked-md (Cannot install linked-md for Codex: SKILL.md is a symbolic link" in err
    assert "codex:linked-agents (Cannot install linked-agents for Codex: agents is a symbolic link" in err
    assert all(hidden_from_claude(home / ".claude/skills" / s) for s in ("linked-agents", "alpha"))
    assert run(source, "--claude-only", "--enable", "linked-md") == 0, "a visible Claude copy needs no edit"
    assert installer.is_link(home / ".claude/skills/linked-md/SKILL.md")
    copy = tmp_path / "copy"
    shutil.copytree(source / "linked-agents", copy, symlinks=True)
    with pytest.raises(installer.InstallError, match="write through a link"):
        installer.apply_edits(copy, {"agents/openai.yaml": b"policy:\n  allow_implicit_invocation: false\n"})
    assert installer.fingerprint(shared) == outside


def test_a_linked_plugin_folder_is_dropped_without_touching_its_target(sandbox, tmp_path):
    """A local tree's plugin folder may be a link to the user's own directory: the copies lose the
    link itself; deleting it as a folder would chmod and empty what it points to."""
    home, source = sandbox
    if not can_symlink(tmp_path):
        pytest.skip("symlinks unavailable")
    outside = tmp_path / "user-plugin"
    outside.mkdir()
    (outside / "plugin.json").write_text("{}\n")
    (skill(source, "plugged") / ".claude-plugin").symlink_to(outside, target_is_directory=True)
    before = (os.stat(outside).st_mode, installer.fingerprint(outside))
    try:
        assert run(source) == 0
        assert (os.stat(outside).st_mode, installer.fingerprint(outside)) == before
    finally:
        outside.chmod(0o755)  # a regression must not leave pytest an unreadable folder to clean
    for copy in (home / ".claude/skills/plugged", codex_copy(home, "plugged")):
        assert not os.path.lexists(copy / ".claude-plugin") and hidden_from_claude(copy)
    assert installer.is_link(source / "plugged/.claude-plugin")
