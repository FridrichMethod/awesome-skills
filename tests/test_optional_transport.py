"""Exercise real Git fetches of pinned optional skills, entirely over file://."""

import json
import shutil

import pytest

from scripts import install_skills as installer
from tests.gitfixtures import Upstream, git, isolate, put
from tests.test_install import codex_copy, hidden_from_codex, state

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git unavailable")
URL = "https://github.com/foo/repo.git"
PATH = "packages/sample"


@pytest.fixture
def pinned(tmp_path, monkeypatch):
    home = isolate(monkeypatch, tmp_path)
    upstream = Upstream(tmp_path)
    git("config", "--file", str(tmp_path / "gitconfig"), f"url.{upstream.url}.insteadOf", URL)
    git_env = installer.git_env
    monkeypatch.setattr(installer, "git_env", lambda: dict(git_env(), GIT_ALLOW_PROTOCOL="file"))
    put(upstream.work / "LICENSE", "Pinned notice\n")
    put(upstream.work / PATH / "SKILL.md", "---\nname: sample\ndescription: Use sample\n---\nPinned\n")
    put(upstream.work / PATH / "references/data.txt", "original\n")
    put(upstream.work / PATH / "references/.gitattributes", "*.txt -text\n")
    upstream.commit("pin sample")
    spec = {
        "name": "sample",
        "description": "Use sample",
        "repository": URL,
        "path": PATH,
        "revision": upstream.rev("main"),
        "tree": upstream.rev(f"main:{PATH}"),
        "notices": {"LICENSE": upstream.rev("main:LICENSE")},
        "license": "MIT",
        "requires": "Python",
    }
    return home, upstream, spec


def test_fetch_pinned_tree_and_notice_after_upstream_moves(pinned, tmp_path):
    _, upstream, spec = pinned
    put(upstream.work / "LICENSE", "Changed notice\n")
    put(upstream.work / PATH / "references/data.txt", "new contents\n")
    upstream.commit("advance upstream")
    target = tmp_path / "selected"
    installer.fetch_optional(spec, target)
    assert (target / "UPSTREAM-LICENSE").read_bytes() == b"Pinned notice\n"
    assert (target / "references/data.txt").read_bytes() == b"original\n"
    assert set(installer.local_listing(target)) == {"SKILL.md", "references/data.txt", "UPSTREAM-LICENSE"}


@pytest.mark.parametrize("fault", ["wrong-tree", "wrong-notice", "symlink", "metadata"])
def test_fetch_refuses_mismatched_pins_and_unsafe_trees(pinned, tmp_path, fault):
    _, upstream, spec = pinned
    if fault == "wrong-tree":
        spec["tree"] = upstream.rev("main:skills/alpha")
    elif fault == "wrong-notice":
        spec["notices"]["LICENSE"] = upstream.rev("main:skills/alpha/SKILL.md")
    else:
        if fault == "symlink":
            upstream.commit_with_links("linked file", {f"{PATH}/other": "../../LICENSE"})
        else:
            put(upstream.work / PATH / "references/.gitmodules", "unwanted\n")
            upstream.commit("forbidden Git metadata")
        spec.update(revision=upstream.rev("main"), tree=upstream.rev(f"main:{PATH}"))
    with pytest.raises(installer.InstallError):
        installer.fetch_optional(spec, tmp_path / "selected")


def test_remote_library_fetches_optionals_only_when_explicitly_allowed(pinned, monkeypatch):
    home, upstream, spec = pinned
    index = upstream.work / installer.INDEX
    catalog = json.loads(index.read_text(encoding="utf-8"))
    put(index, json.dumps(dict(catalog, optional={"sample": spec})))
    upstream.commit("publish optional pin", index=False)
    monkeypatch.setenv("SKILLS_REPOSITORY_URL", upstream.url)
    args = ["--remote", "--codex-only"]
    assert installer.main(args) == 0
    saved = state(home)
    target = codex_copy(home, "sample")
    assert not target.exists()
    with pytest.raises(installer.InstallError):
        installer.main([*args, "--no-fetch", "--optional", "sample"])
    assert state(home) == saved and not target.exists()
    assert installer.main([*args, "--optional", "sample"]) == 0
    assert hidden_from_codex(target)
    assert (target / "UPSTREAM-LICENSE").read_bytes() == b"Pinned notice\n"
    assert installer.main([*args, "--no-fetch"]) == 0
