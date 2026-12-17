"""Selected skills still obey the upstream client's manual invocation policy."""

import json
import shutil

import pytest

from scripts import install_skills as installer
from tests.gitfixtures import Upstream, data_dir, isolate, put


@pytest.mark.skipif(shutil.which("git") is None, reason="git unavailable")
@pytest.mark.parametrize("remote", [False, True])
def test_automatic_selection_respects_each_clients_own_policy(tmp_path, monkeypatch, remote):
    home = isolate(monkeypatch, tmp_path)
    upstream = Upstream(tmp_path)
    skills = upstream.work / "skills"
    put(skills / "alpha/SKILL.md", "---\nname: alpha\ndescription: A\ndisable-model-invocation: true\n---\nA\n")
    put(skills / "beta/agents/openai.yaml", "policy:\n  allow_implicit_invocation: false  # explicit only\n")
    upstream.commit("Respect upstream restrictions")
    monkeypatch.setenv("SKILLS_REPOSITORY_URL", upstream.url)
    source = ["--remote"] if remote else ["--source", str(skills)]
    for client, restricted, automatic in [("claude", "alpha", "beta"), ("codex", "beta", "alpha")]:
        args = [*source, f"--{client}-only", "--selection", "@all", "--manual", ""]
        assert installer.main(args) == 0
        path = data_dir(home) / f"{client}.json"
        state = json.loads(path.read_bytes())
        assert state["managed"][restricted]["invocation"] == "manual"
        assert state["managed"][automatic]["invocation"] == "auto"
        assert installer.main(args) == 0
        assert json.loads(path.read_bytes()) == state


@pytest.mark.parametrize("bad", ["claude", ["unknown"], [None], False])
def test_index_rejects_malformed_client_restrictions(bad):
    assert not installer.valid_index_entry({"name": "alpha", "manual_only": bad})
