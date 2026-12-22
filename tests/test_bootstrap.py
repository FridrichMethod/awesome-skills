"""Bootstrap contract: piped install.sh and downloaded install.ps1 are both install and update."""

from __future__ import annotations

import functools
import http.server
import os
import shlex
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from scripts import install_skills as installer
from tests.gitfixtures import ROOT, WINDOWS, Upstream, data_dir, isolate, put, snapshot, without_pyyaml

PWSH = shutil.which("pwsh")
ALREADY = "Already current; selection preserved."
# CI sets this so the PowerShell bootstrap tests fail instead of skipping when pwsh is missing.
NEEDS_PWSH = pytest.mark.skipif(
    PWSH is None and os.environ.get("AWESOME_SKILLS_REQUIRE_PWSH") != "1", reason="PowerShell 7 (pwsh) unavailable"
)
# Linux caps one argument at 128 KiB (MAX_ARG_STRLEN), so install.sh feeds the downloaded installer
# to Python on standard input instead of as a `python -c` argument.
MAX_ARG_STRLEN = 128 * 1024


def pwsh():
    if PWSH is None:
        pytest.fail("pwsh is required (AWESOME_SKILLS_REQUIRE_PWSH=1) but not on PATH")
    return PWSH


@pytest.fixture
def remote(tmp_path, monkeypatch):
    if shutil.which("git") is None:
        pytest.skip("git unavailable")
    home = isolate(monkeypatch, tmp_path)
    upstream = Upstream(tmp_path)
    env = {**os.environ, "SKILLS_REPOSITORY_URL": upstream.url, "SKILLS_PYTHON": sys.executable}
    return home, env, upstream


@pytest.fixture
def served_installer():
    """The installer over HTTP on 127.0.0.1, as raw.githubusercontent.com would serve it."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT / "scripts"))
    handler.log_message = lambda *args: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/install_skills.py"
    server.shutdown()
    server.server_close()


def plant_modules(directory: Path) -> Path:
    """A json.py where a bootstrap's Python might look first (its working or temporary directory, the
    script's own folder): imported, it writes a marker. Returns the marker's path."""
    marker = directory.parent / f"{directory.name}-planted-module-ran"
    put(directory / "json.py", f"open({str(marker)!r}, 'w').close()\nraise SystemExit(97)\n")
    return marker


def check_contract(home, env, command, cwd=None):
    """First install, a no-op update in one line, exit 75 under the lock, exit 2 for usage errors."""
    first = subprocess.run(command, env=env, capture_output=True, text=True, cwd=cwd)
    assert first.returncode == 0, first.stderr
    assert (home / ".claude/skills/alpha/SKILL.md").is_file()
    assert (home / ".agents/skills" / installer.AGENTS_FOLDER / installer.ROUTER / "SKILL.md").is_file()
    again = subprocess.run(command, env=env, capture_output=True, text=True, cwd=cwd)
    assert again.returncode == 0, again.stderr
    assert again.stdout.strip() == ALREADY
    with installer.state_lock(installer.native(data_dir(home))):
        busy = subprocess.run(command, env=env, capture_output=True, text=True, cwd=cwd)
    assert busy.returncode == installer.LOCK_BUSY, busy.stderr
    usage = subprocess.run([*command, "--enable", "alpha"], env=env, capture_output=True, text=True, cwd=cwd)
    assert usage.returncode == 2, usage.stderr


@pytest.mark.skipif(WINDOWS or not shutil.which("bash") or not shutil.which("curl"), reason="needs bash and curl")
def test_piped_install_sh(remote, tmp_path):
    home, env, _ = remote
    env = without_pyyaml(tmp_path, env)  # as on a fresh host: the bootstraps need no PyYAML
    env["SKILLS_INSTALLER_URL"] = (ROOT / "scripts/install_skills.py").as_uri()
    piped = tmp_path / "pipe.sh"  # stands in for `curl -fsSL .../install.sh | bash -s -- ARGS`
    piped.write_text(f'exec bash -s -- "$@" < {shlex.quote(str(ROOT / "install.sh"))}\n')
    planted = plant_modules(tmp_path / "caller")  # the directory the hook or the user runs it from
    check_contract(home, env, ["bash", str(piped)], cwd=tmp_path / "caller")
    assert not planted.exists(), "the installer runs isolated (-I): the caller's directory is not on sys.path"
    local = subprocess.run(["bash", str(piped), "--source", str(ROOT / "skills")], env=env, capture_output=True)
    assert local.returncode == 2 and b"--source needs a local installer" in local.stderr, local.stderr
    missing = subprocess.run(["bash", str(piped)], env={**env, "SKILLS_PYTHON": "no-such-python"}, capture_output=True)
    assert missing.returncode == 1 and b"Python 3.11+ is required" in missing.stderr
    old = tmp_path / "old-python"  # stands in for a python3 older than 3.11
    put(old, "#!/bin/sh\nexit 1\n")
    old.chmod(0o755)
    older = subprocess.run(["bash", str(piped)], env={**env, "SKILLS_PYTHON": str(old)}, capture_output=True)
    assert older.returncode == 1 and b"Python 3.11+ is required" in older.stderr


@pytest.mark.skipif(WINDOWS or not shutil.which("bash") or not shutil.which("curl"), reason="needs bash and curl")
def test_piped_install_sh_runs_an_installer_of_any_size_and_passes_its_exit_status(remote, tmp_path):
    """curl | bash keeps the download in memory and gives it to Python on standard input, which has
    no size limit; the installer reads nothing from it, and its exit status is the bootstrap's."""
    home, env, _ = remote
    served = tmp_path / "served/install_skills.py"  # three times what one argument may hold
    put(served, (ROOT / "scripts/install_skills.py").read_text() + "# padding\n" * (3 * MAX_ARG_STRLEN // 10))
    assert served.stat().st_size > 3 * MAX_ARG_STRLEN
    env["SKILLS_INSTALLER_URL"] = served.as_uri()
    piped = tmp_path / "pipe.sh"
    piped.write_text(f'exec bash -s -- "$@" < {shlex.quote(str(ROOT / "install.sh"))}\n')
    # From standard input __file__ is "<stdin>", a name relative to the caller's folder: a library
    # clone planted around the caller must not be taken for the installer's own.
    planted = tmp_path / "planted/library"
    put(planted / ".git" / installer.MARKER, "not a clone\n")
    (planted / "scripts").mkdir()
    before = snapshot(planted.parent)
    check_contract(home, env, ["bash", str(piped)], cwd=planted / "scripts")
    assert snapshot(planted.parent) == before and (data_dir(home) / installer.CLONE).is_dir()
    bad = subprocess.run(["bash", str(piped)], env={**env, "SKILLS_BRANCH": "a..b"}, capture_output=True, text=True)
    assert bad.returncode == 1 and "Invalid SKILLS_BRANCH" in bad.stderr
    _, _, upstream = remote
    for i in range(installer.MASS_REMOVAL_MINIMUM):
        upstream.skill(f"extra-{i:02d}")
    upstream.commit("more skills")
    assert subprocess.run(["bash", str(piped)], env=env, capture_output=True).returncode == 0
    shutil.rmtree(upstream.work / "skills")
    upstream.skill("alpha")
    upstream.commit("most skills removed")
    held = subprocess.run(["bash", str(piped)], env=env, capture_output=True, text=True)
    assert held.returncode == installer.NEEDS_PERSON and "Refusing to remove" in held.stderr, held.stderr


@NEEDS_PWSH
def test_downloaded_install_ps1(remote, tmp_path, served_installer):
    home, env, _ = remote
    env = without_pyyaml(tmp_path, env)
    env["SKILLS_INSTALLER_URL"] = served_installer
    alone = tmp_path / "download/install.ps1"  # no checkout next to it: download mode
    alone.parent.mkdir()
    shutil.copyfile(ROOT / "install.ps1", alone)
    temporary = tmp_path / "temporary"  # where install.ps1 saves the downloaded installer
    planted = plant_modules(temporary)
    env.update(TMPDIR=str(temporary), TEMP=str(temporary), TMP=str(temporary))
    check_contract(home, env, [pwsh(), "-NoProfile", "-NonInteractive", "-File", str(alone)], cwd=temporary)
    assert not planted.exists(), "the installer runs isolated (-I): its download folder is not on sys.path"
    if not WINDOWS:
        old = tmp_path / "old-python"  # stands in for a python older than 3.11
        put(old, "#!/bin/sh\nexit 1\n")
        old.chmod(0o755)
        older = subprocess.run(
            [pwsh(), "-NoProfile", "-File", str(alone)], env={**env, "SKILLS_PYTHON": str(old)}, capture_output=True
        )
        assert older.returncode == 1 and b"Python 3.11+ is required" in older.stderr
    unreachable = {**env, "SKILLS_INSTALLER_URL": served_installer.replace("install_skills.py", "missing.py")}
    failed = subprocess.run(
        [pwsh(), "-NoProfile", "-File", str(alone)], env=unreachable, capture_output=True, text=True
    )
    assert failed.returncode == 1 and "could not download the installer" in failed.stderr


@NEEDS_PWSH
def test_install_ps1_from_a_checkout_uses_the_adjacent_installer(remote, tmp_path):
    home, env, _ = remote
    checkout = tmp_path / "checkout"
    shutil.copytree(ROOT / "scripts", checkout / "scripts")
    shutil.copyfile(ROOT / "install.ps1", checkout / "install.ps1")
    shutil.copytree(tmp_path / "upstream/skills", checkout / "skills")
    planted = plant_modules(checkout / "scripts")
    command = [pwsh(), "-NoProfile", "-NonInteractive", "-File", str(checkout / "install.ps1")]
    args = ["--claude-only", "--selection", "beta", "--manual="]  # nothing hidden besides
    result = subprocess.run([*command, *args], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert not planted.exists(), "-P: the installer's own folder is not on sys.path"
    assert sorted(os.listdir(home / ".claude/skills")) == ["beta"]
    assert not (data_dir(home) / installer.CLONE).exists(), "a checkout install needs no library clone"


@pytest.mark.skipif(not shutil.which("powershell"), reason="Windows PowerShell 5.1 unavailable")
@pytest.mark.parametrize("adjacent", [True, False], ids=["checkout", "download"])
def test_install_ps1_survives_a_redirected_error_stream(remote, tmp_path, served_installer, adjacent):
    """Before PowerShell 7.2, under 'Stop', the first error line of a native command ends the script when
    its caller redirects errors in the same session: the installer's exit status is lost."""
    _, env, _ = remote
    script = ROOT / "install.ps1"
    if not adjacent:
        script = tmp_path / "download/install.ps1"
        script.parent.mkdir()
        shutil.copyfile(ROOT / "install.ps1", script)
    env = {k: v for k, v in env.items() if k.upper() != "PSMODULEPATH"}  # a calling pwsh sets its own modules
    env["SKILLS_INSTALLER_URL"] = served_installer
    call = f"& '{script}' --no-such-flag 2> '{tmp_path / 'errors'}'; $LASTEXITCODE"
    command = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", call]
    result = subprocess.run(command, env=env, capture_output=True, text=True)
    assert result.stdout.strip() == "2", result.stderr


@pytest.mark.skipif(WINDOWS or not shutil.which("bash"), reason="install.sh is the POSIX bootstrap")
def test_install_sh_from_a_checkout_keeps_the_script_folder_off_sys_path(remote, tmp_path):
    home, env, _ = remote
    checkout = tmp_path / "checkout"
    shutil.copytree(ROOT / "scripts", checkout / "scripts")
    shutil.copyfile(ROOT / "install.sh", checkout / "install.sh")
    shutil.copytree(tmp_path / "upstream/skills", checkout / "skills")
    planted = plant_modules(checkout / "scripts")
    args = ["--claude-only", "--selection", "beta", "--manual="]
    result = subprocess.run(["bash", str(checkout / "install.sh"), *args], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert sorted(os.listdir(home / ".claude/skills")) == ["beta"]
    assert not planted.exists(), "-P: the installer's own folder is not on sys.path"
    assert not (data_dir(home) / installer.CLONE).exists(), "a checkout install needs no library clone"


@pytest.mark.skipif(WINDOWS or not shutil.which("bash"), reason="install.sh is the POSIX bootstrap")
def test_install_sh_finds_its_checkout_by_a_relative_path_under_cdpath(tmp_path):
    """cd prints the folder it finds through CDPATH: that line must not end up in the script's folder,
    or the bootstrap silently downloads an installer instead of running the checkout's."""
    checkout = tmp_path / "checkout"
    put(checkout / "scripts/install_skills.py", "import sys\nprint('adjacent', *sys.argv[1:])\n")
    (checkout / "skills").mkdir()
    shutil.copyfile(ROOT / "install.sh", checkout / "install.sh")
    env = {**os.environ, "CDPATH": str(tmp_path), "SKILLS_PYTHON": sys.executable}
    env["SKILLS_INSTALLER_URL"] = (tmp_path / "missing.py").as_uri()
    command = ["bash", "checkout/install.sh", "--list"]
    result = subprocess.run(command, env=env, cwd=tmp_path, capture_output=True, text=True)
    assert result.stdout == "adjacent --list\n", result.stderr


def plant_installer(folder: Path) -> Path:
    """A scripts/install_skills.py beside a staged bootstrap, with the skills/ folder a checkout has:
    run, it writes a marker. Returns the marker's path."""
    marker = folder.parent / f"{folder.name}-planted-installer-ran"
    put(folder / "scripts/install_skills.py", f"open({str(marker)!r}, 'w').close()\n")
    (folder / "skills").mkdir(exist_ok=True)
    return marker


@pytest.mark.skipif(WINDOWS or not shutil.which("bash") or not shutil.which("curl"), reason="needs bash and curl")
@pytest.mark.parametrize("writable", ["shared temporary folder", "world-writable scripts", "no checkout"])
def test_install_sh_staged_where_others_can_write_downloads_the_installer(remote, tmp_path, writable):
    """The dotfiles hook stages install.sh in $TMPDIR, often the shared /tmp: a scripts/install_skills.py
    another user put beside it must never run as the owner. Only a folder this user owns that no one
    else may write to is taken for a checkout."""
    home, env, _ = remote
    staging = tmp_path / "staging"
    marker = plant_installer(staging)
    if writable == "shared temporary folder":
        staging.chmod(0o1777)  # as /tmp
    elif writable == "world-writable scripts":
        (staging / "scripts").chmod(0o777)
    else:
        (staging / "skills").rmdir()  # a private folder holding no checkout
    download = staging / "dotfiles-payload.Ab12Cd"  # the hook's mktemp "$TMPDIR/dotfiles-payload.XXXXXX"
    shutil.copyfile(ROOT / "install.sh", download)
    env = {**env, "TMPDIR": str(staging), "SKILLS_INSTALLER_URL": (ROOT / "scripts/install_skills.py").as_uri()}
    result = subprocess.run(["bash", str(download)], env=env, cwd="/", stdin=subprocess.DEVNULL, capture_output=True)
    staging.chmod(0o755)
    assert result.returncode == 0, result.stderr
    assert not marker.exists(), "the planted installer ran"
    assert b"not using" in result.stderr and (home / ".claude/skills/alpha/SKILL.md").is_file()


@NEEDS_PWSH
@pytest.mark.skipif(WINDOWS, reason="Windows' temporary folder is per user; the ownership check is POSIX")
@pytest.mark.parametrize("writable", ["shared temporary folder", "no checkout"])
def test_install_ps1_staged_where_others_can_write_downloads_the_installer(
    remote, tmp_path, served_installer, writable
):
    home, env, _ = remote
    staging = tmp_path / "staging"
    marker = plant_installer(staging)
    if writable == "shared temporary folder":
        staging.chmod(0o1777)
    else:
        (staging / "skills").rmdir()  # a private folder holding no checkout
    alone = staging / "awesome-skills-4242.ps1"  # install.ps1's own advice: save it in the temporary folder
    shutil.copyfile(ROOT / "install.ps1", alone)
    env = {**env, "TMPDIR": str(staging), "SKILLS_INSTALLER_URL": served_installer}
    command = [pwsh(), "-NoProfile", "-NonInteractive", "-File", str(alone)]
    result = subprocess.run(command, env=env, cwd="/", stdin=subprocess.DEVNULL, capture_output=True, text=True)
    staging.chmod(0o755)
    assert result.returncode == 0, result.stderr
    assert not marker.exists(), "the planted installer ran"
    assert "not using" in result.stderr and (home / ".claude/skills/alpha/SKILL.md").is_file()


def ownership_snippet(script: str) -> str:
    """The Python ownership check a bootstrap runs on the folder beside it."""
    text = (ROOT / script).read_text()
    start, end = ("trusted='", "'\n") if script == "install.sh" else ("$owned = @'\n", "\n'@")
    return text.split(start, 1)[1].split(end, 1)[0]


@pytest.mark.skipif(WINDOWS, reason="the ownership check is POSIX")
@pytest.mark.parametrize("script", ["install.sh", "install.ps1"])
@pytest.mark.parametrize(
    "path, owner, mode, group, accepted",
    [
        ("scripts", "me", 0o755, "shared", True),
        ("scripts", "other", 0o755, "private", False),  # say, a deleted checkout recreated by another user
        ("scripts", "me", 0o775, "shared", False),  # every member of labshare could plant code
        ("scripts", "me", 0o775, "private", True),  # the user's own group, as with umask 002
        ("scripts", "me", 0o777, "private", False),
        (".", "other", 0o755, "private", False),
        ("scripts/install_skills.py", "me", 0o664, "shared", False),
        ("scripts/sync_skills.py", "me", 0o666, "private", False),  # run by a local install of edited copies
        ("scripts/search_skills.py", "other", 0o644, "private", False),  # run by the launcher's search
    ],
)
def test_a_checkout_is_trusted_only_if_no_one_else_may_write_to_it(
    tmp_path, monkeypatch, script, path, owner, mode, group, accepted
):
    """Run as the bootstrap runs it, with the owner, group and mode of one path made up: a file of
    another user needs root to make."""
    import builtins
    import grp
    import pwd
    import stat
    import types

    checkout = tmp_path / "checkout"
    for rel in ("install_skills.py", "sync_skills.py", "search_skills.py"):
        put(checkout / "scripts" / rel, "")
    (checkout / "skills").mkdir()
    me = os.geteuid()
    name = pwd.getpwuid(me).pw_name
    groups = {
        1001: types.SimpleNamespace(gr_name=name, gr_mem=[]),
        2002: types.SimpleNamespace(gr_name="labshare", gr_mem=["x"]),
    }
    target = os.path.normpath(checkout / path)

    def fake_stat(p):
        kind = stat.S_IFMT(os.stat(p).st_mode)
        if os.path.normpath(p) != target:
            return types.SimpleNamespace(st_uid=me, st_gid=2002, st_mode=kind | 0o755)
        uid, gid = me if owner == "me" else me + 1, 1001 if group == "private" else 2002
        return types.SimpleNamespace(st_uid=uid, st_gid=gid, st_mode=kind | mode)

    fake_os, fake_grp = types.ModuleType("os"), types.ModuleType("grp")
    fake_os.__dict__.update(os.__dict__, stat=fake_stat)
    fake_grp.__dict__.update(grp.__dict__, getgrgid=groups.__getitem__)

    def importer(module, *args, **kwargs):
        return {"os": fake_os, "grp": fake_grp}.get(module) or builtins.__import__(module, *args, **kwargs)

    monkeypatch.setattr(sys, "argv", ["-c", str(checkout)])
    with pytest.raises(SystemExit) as exited:
        exec(ownership_snippet(script), {"__builtins__": {**builtins.__dict__, "__import__": importer}})
    assert (not exited.value.code) is accepted
