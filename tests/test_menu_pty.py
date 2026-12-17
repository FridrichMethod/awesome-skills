"""A controlling terminal is separate from both the Bash and Python source pipes."""

import errno
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import time

import pytest

from scripts import install_skills as installer
from tests.gitfixtures import ROOT, WINDOWS, Upstream, data_dir, isolate, snapshot

pytestmark = pytest.mark.skipif(
    WINDOWS or not all(shutil.which(tool) for tool in ("bash", "curl", "git")), reason="needs a POSIX PTY and Bash"
)
PIPE = 'cat "$1" | bash'


@pytest.fixture
def terminal(tmp_path, monkeypatch):
    home = isolate(monkeypatch, tmp_path)
    upstream = Upstream(tmp_path)
    index = upstream.work / installer.INDEX
    catalog = json.loads(index.read_text())
    catalog["subsets"] = {
        "starter": ["alpha"],
        "bio/structure": ["alpha"],
        "ml/training": ["beta"],
        "research/figures": ["alpha"],
        "general/python": ["beta"],
    }
    index.write_text(json.dumps(catalog))
    upstream.commit("add menu choices", index=False)
    shutil.copyfile(ROOT / "install.sh", tmp_path / "install.sh")
    env = {k: os.environ[k] for k in ("PATH", "HOME", "GIT_CONFIG_GLOBAL", "XDG_CONFIG_HOME")}
    env.update(
        SKILLS_INSTALLER_URL=(ROOT / "scripts/install_skills.py").as_uri(),
        SKILLS_REPOSITORY_URL=upstream.url,
        SKILLS_PYTHON=sys.executable,
        TERM="xterm",
        TMPDIR=str(tmp_path),
    )
    return home, env


def run_terminal(terminal, command, *responses):
    import pty

    home, env = terminal
    # Acquire a controlling terminal in a fresh interpreter. forkpty from
    # pytest can deadlock when a previous test still has worker threads.
    master, slave = pty.openpty()
    script = (
        "import fcntl, os, sys, termios; fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
        "os.execvp('bash', ['bash', '-c', sys.argv[1], 'test', 'install.sh'])"
    )
    try:
        proc = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", script, command],
            cwd=home.parent,
            env=env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            start_new_session=True,
        )
    finally:
        os.close(slave)
    deadline = time.monotonic() + 30
    output = bytearray()
    status = None
    try:
        while time.monotonic() < deadline:
            if select.select([master], [], [], 0.2)[0]:
                try:
                    data = os.read(master, 8192)
                except OSError as error:
                    if error.errno != errno.EIO:  # Linux signals PTY EOF with EIO.
                        raise
                    data = b""
                output.extend(data)
                if responses and responses[0][0] in output:
                    (_, answer), *responses = responses
                    os.write(master, answer + b"\n")
                if data:
                    continue
            status = proc.poll()
            if status is not None:
                break
    finally:
        if status is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        os.close(master)
    assert status == 0 and not responses, (status, responses, output[-1500:])
    return output


def test_piped_menu_cancel_does_not_install(terminal):
    home, _ = terminal
    before = snapshot(home)
    run_terminal(terminal, PIPE, (b"Clients", b"q"))
    assert snapshot(home) == before


def test_piped_menu_accepts_full_profile_for_codex(terminal):
    home, _ = terminal
    run_terminal(terminal, PIPE, (b"Clients", b"2"), (b"Profile", b"3"), (b"Apply", b"y"))
    state = json.loads((data_dir(home) / "codex.json").read_text())
    assert state["manual"] == ["@all"] and state["selection"] == ["@library", "alpha", "beta"]
    assert not (data_dir(home) / "claude.json").exists()
    assert b"Clients" not in run_terminal(terminal, 'bash "$1" </dev/null')
    assert json.loads((data_dir(home) / "codex.json").read_text()) == state


def test_workstation_profile_under_dotfiles(terminal):
    home, _ = terminal
    command = 'bash "$1" --non-interactive --profile workstation </dev/null'
    assert b"Clients" not in run_terminal(terminal, command)
    for client in ("codex", "claude"):
        saved = json.loads((data_dir(home) / f"{client}.json").read_text())
        assert saved["manual"] == ["@all"] and saved["selection"] == ["@library", "alpha", "beta"]
    assert b"Already current" in run_terminal(terminal, command)


@pytest.mark.parametrize(
    "command",
    ['bash "$1" </dev/null', PIPE + " -s -- --non-interactive", 'cat "$1" | CI=true bash'],
    ids=["dotfiles", "explicit", "ci"],
)
def test_automation_never_prompts_even_with_a_terminal(terminal, command):
    home, _ = terminal
    assert b"Clients" not in run_terminal(terminal, command)
    for client in ("codex", "claude"):
        assert json.loads((data_dir(home) / f"{client}.json").read_text())["manual"] == ["alpha"]
    assert b'"dry_run": true' in run_terminal(terminal, PIPE + " -s -- --dry-run")
