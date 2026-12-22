"""Installer menu tests. Only temporary homes and local Git remotes."""

import io
import json
import shutil

import pytest

from scripts import install_skills as installer
from tests import test_optional as optionals
from tests import test_visibility as visibility
from tests.gitfixtures import Upstream, data_dir, isolate, snapshot
from tests.test_install import hidden_from_claude, skill
from tests.test_subsets import catalog
from tests.test_visibility import run, state

sandbox = visibility.sandbox
optional = optionals.optional
TOPICS = {
    "starter": ["alpha"],
    "bio/structure": ["alpha"],
    "ml/training": ["beta"],
    "research/editing": ["editing"],
    "general/python": ["beta", "python"],
}
CURATED = ["alpha", "beta", "editing", "python"]


def profile_catalog(source):
    for name in ("editing", "python", "outside"):
        skill(source, name)
    catalog(source, TOPICS)


def respond(monkeypatch, answers):
    monkeypatch.setattr(installer, "menu_terminal", lambda: io.StringIO(answers))


@pytest.mark.parametrize(
    "choice,profile,visible,manual",
    [
        ("", "starter", [], ["alpha"]),
        ("1", "starter", [], ["alpha"]),
        ("2", "curated", CURATED, []),
        ("3", "workstation", CURATED, ["@all"]),
        ("5", "full-manual", [], ["@all"]),
    ],
)
def test_both_clients_share_the_confirmed_profile(sandbox, monkeypatch, choice, profile, visible, manual):
    home, source = sandbox
    profile_catalog(source)
    respond(monkeypatch, f"\n{choice}\nyes\n")
    assert run(source, "--interactive") == 0
    saved = {c: state(home, c) for c in ("claude", "codex")}
    for client in saved.values():
        assert client["selection"] == ["@library", *visible]
        assert client["manual"] == manual
        assert ("outside" in client["managed"]) == (manual == ["@all"])
    before = snapshot(home)
    assert run(source, "--non-interactive", "--profile", profile) == 0
    assert snapshot(home) == before
    assert run(source, "--non-interactive") == 0
    assert saved == {c: state(home, c) for c in saved}


@pytest.mark.parametrize("client,other", [("claude", "codex"), ("codex", "claude")])
def test_profile_reselects_current_topic_members_for_the_requested_client(sandbox, capsys, client, other):
    home, source = sandbox
    profile_catalog(source)
    args = ("--non-interactive", "--profile", "workstation")
    assert run(source, *args) == 0
    saved = state(home, other)
    before = snapshot(home)
    catalog(source, TOPICS | {"research/editing": ["outside"]})
    args += (f"--{client}-only",)
    capsys.readouterr()
    assert run(source, *args, "--dry-run") == 0
    [preview] = json.loads(capsys.readouterr().out)["clients"]
    assert preview["client"] == client and preview["selection"] == ["@library", "alpha", "beta", "outside", "python"]
    assert snapshot(home) == before
    assert run(source, *args) == 0
    updated = state(home, client)
    assert updated["managed"]["outside"]["invocation"] == "auto"
    assert updated["managed"]["editing"]["invocation"] == "manual"
    assert state(home, other) == saved


def test_profile_rejects_conflicting_commands_before_installing(sandbox):
    home, source = sandbox
    profile_catalog(source)
    for flags in (
        ["--interactive"],
        ["--list"],
        ["--list-optional"],
        ["--list-subsets"],
        ["--search", "alpha"],
        ["--restore", "backup"],
        ["--selection", ""],
        ["--manual", ""],
        ["--enable", "alpha"],
        ["--disable", "alpha"],
        ["--subset", "bio"],
        ["--optional", "extra"],
        ["--remove-optional", "extra"],
    ):
        with pytest.raises(SystemExit) as exc:
            run(source, "--codex-only", "--profile", "workstation", *flags)
        assert exc.value.code == 2
    assert not snapshot(home)


def test_incomplete_catalog_cannot_silently_shrink_a_profile(sandbox, monkeypatch, capsys):
    home, source = sandbox
    profile_catalog(source)
    assert run(source, "--profile", "workstation") == 0
    before = snapshot(home)
    catalog(source, {k: v for k, v in TOPICS.items() if k not in {"starter", "ml/training"}})
    for profile in ("starter", "curated", "workstation"):
        with pytest.raises(installer.InstallError, match="Unknown subset"):
            run(source, "--profile", profile)
    respond(monkeypatch, "\nq\n")
    assert run(source, "-i") == 0
    menu = capsys.readouterr().err
    assert "Full manual" in menu and all(label not in menu for label in ("Starter", "Curated", "Workstation"))
    assert snapshot(home) == before


def test_custom_topics_numbers_ids_and_invalid_answers(sandbox, monkeypatch, capsys):
    home, source = sandbox
    skill(source, "other")
    catalog(source)
    # Number 2 is bio/seq, so the repeated path should not add a duplicate.
    respond(monkeypatch, "oops\n3\n8\n4\nbio/bogus\n\n2, bio/seq, bio/structure, other\n1\ny\n")
    assert run(source, "-i") == 0
    assert "Unknown or empty" in capsys.readouterr().err
    assert state(home, "claude")["manual"] == ["alpha", "beta", "other"]
    assert hidden_from_claude(home / ".claude/skills/other")
    assert not (data_dir(home) / "codex.json").exists()
    respond(monkeypatch, "4\nbio/structure\n2\ny\n")
    assert run(source, "--interactive", "--codex-only") == 0
    assert state(home, "codex")["selection"] == ["@library", "alpha"]
    assert state(home, "codex")["subset_ids"] == ["alpha"]


def test_existing_default_preserves_distinct_choices(sandbox, monkeypatch):
    home, source = sandbox
    catalog(source)
    run(source, "--codex-only", "--selection", "beta", "--manual", "")
    run(source, "--claude-only", "--manual", "@all")
    before = snapshot(home)
    respond(monkeypatch, "\n\ny\n")
    assert run(source, "--interactive") == 0
    assert snapshot(home) == before


def test_custom_automatic_subset_with_the_rest_hidden(sandbox, monkeypatch):
    home, source = sandbox
    catalog(source)
    respond(monkeypatch, "4\nbio/structure\n3\ny\n")
    assert run(source, "-i", "--claude-only") == 0
    assert state(home, "claude")["selection"] == ["@library", "alpha"]
    assert state(home, "claude")["manual"] == ["@all"]
    assert hidden_from_claude(home / ".claude/skills/beta")


def test_add_ons_require_an_explicit_choice_and_confirmation(optional, monkeypatch):
    home, source, calls = optional
    run(source, "--claude-only", "--selection", "alpha", "--manual", "")
    respond(monkeypatch, "6\n1\nn\n")
    assert run(source, "-i", "--claude-only") == 0
    assert calls == []
    respond(monkeypatch, "6\n9\n1,1\ny\n")
    assert run(source, "-i", "--claude-only") == 0
    assert calls == ["sample"]
    assert state(home, "claude")["selection"] == ["alpha"]
    assert hidden_from_claude(home / ".claude/skills/sample")


@pytest.mark.parametrize("answer", ["q", "", "no", "\n"])
def test_confirmation_defaults_to_cancel_and_lists_removals(sandbox, monkeypatch, capsys, answer):
    home, source = sandbox
    catalog(source)
    run(source, "--claude-only", "--manual", "@all")
    before = snapshot(home)
    respond(monkeypatch, "1\n" + answer)
    assert run(source, "--interactive", "--claude-only") == 0
    err = capsys.readouterr().err
    assert "remove 1" in err and "beta" in err and "Cancelled" in err
    assert snapshot(home) == before


def test_no_terminal_or_conflicting_flags_never_silently_apply(sandbox, monkeypatch):
    home, source = sandbox
    monkeypatch.setattr(installer, "menu_terminal", lambda: None)
    for flags in [[], ["--list"], ["--non-interactive"], ["--manual", "@all"], ["--restore", "backup"]]:
        with pytest.raises(SystemExit) as exc:
            run(source, "--claude-only", "-i", *flags)
        assert exc.value.code == 2
    assert not snapshot(home)
    assert run(source, "--auto-interactive") == 0
    assert state(home, "codex")["manual"] == ["@all"]


def test_concurrent_change_while_confirming_never_overwrites_new_choices(sandbox, monkeypatch):
    home, source = sandbox
    catalog(source)
    run(source)
    respond(monkeypatch, "2\n5\n")

    def other_update(self, plans):
        assert run(source, "--codex-only", "--enable", "alpha") == 0

    monkeypatch.setattr(installer.InstallMenu, "confirm", other_update)
    with pytest.raises(installer.InstallError, match="changed during review"):
        run(source, "--interactive")
    assert state(home, "codex")["selection"] == ["@library", "alpha"]
    assert state(home, "codex")["manual"] == ["alpha"]


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_fresh_remote_dry_run_and_cancel_leave_no_clone(tmp_path, monkeypatch, capsys):
    home = isolate(monkeypatch, tmp_path)
    upstream = Upstream(tmp_path)
    profile_catalog(upstream.work / "skills")
    upstream.commit("subsets", index=False)
    monkeypatch.setenv("SKILLS_REPOSITORY_URL", upstream.url)
    before = snapshot(home)
    respond(monkeypatch, "2\n3\n")
    assert installer.main(["--remote", "-i", "--dry-run"]) == 0
    result = capsys.readouterr()
    client = json.loads(result.out)["clients"][0]
    assert client["client"] == "codex" and client["manual"] == ["@all"]
    assert "Apply" not in result.err
    assert installer.main(["--remote", "--profile", "workstation", "--dry-run"]) == 0
    previews = json.loads(capsys.readouterr().out)["clients"]
    assert {p["client"] for p in previews} == {"claude", "codex"}
    assert all(p["selection"] == client["selection"] and p["counts"] == client["counts"] for p in previews)
    respond(monkeypatch, "1\n3\nn\n")
    assert installer.main(["--remote", "-i"]) == 0
    assert snapshot(home) == before


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
@pytest.mark.parametrize("existing", [False, True])
def test_remote_moves_during_review(tmp_path, monkeypatch, existing):
    home = isolate(monkeypatch, tmp_path)
    upstream = Upstream(tmp_path)
    monkeypatch.setenv("SKILLS_REPOSITORY_URL", upstream.url)
    repo = data_dir(home) / installer.CLONE
    if existing:
        assert installer.main(["--remote", "--codex-only"]) == 0
        before = snapshot(home / ".codex")
        original = (repo / installer.INDEX).read_bytes()
        head = (repo / ".git/HEAD").read_bytes()
    respond(monkeypatch, "2\n5\n")

    def move_tip(self, plans):
        upstream.skill("surprise")
        upstream.commit()

    monkeypatch.setattr(installer.InstallMenu, "confirm", move_tip)
    with pytest.raises(installer.InstallError, match="changed during review"):
        installer.main(["--remote", "-i"])
    if existing:
        assert (repo / ".git/HEAD").read_bytes() == head and (repo / installer.INDEX).read_bytes() == original
        assert snapshot(home / ".codex") == before
    else:
        assert not repo.exists()
        assert not (data_dir(home) / "codex.json").exists()
        assert not (home / ".codex/skills").exists()


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
@pytest.mark.parametrize("moves", [False, True])
def test_a_confirmed_review_rebuilds_a_damaged_clone_at_the_reviewed_tip(tmp_path, monkeypatch, moves):
    home = isolate(monkeypatch, tmp_path)
    upstream = Upstream(tmp_path)
    monkeypatch.setenv("SKILLS_REPOSITORY_URL", upstream.url)
    assert installer.main(["--remote", "--codex-only"]) == 0
    upstream.skill("gamma")
    upstream.commit("reviewed")
    head = data_dir(home) / installer.CLONE / ".git/HEAD"
    head.write_text("garbage\n")
    with pytest.raises(installer.GitError):  # a plain preview never rebuilds it
        installer.main(["--remote", "--codex-only", "--dry-run"])
    assert head.read_text() == "garbage\n"
    if moves:

        def move_tip(self, plans):
            upstream.skill("surprise")
            upstream.commit()

        with monkeypatch.context() as review:
            respond(review, "2\n5\n")
            review.setattr(installer.InstallMenu, "confirm", move_tip)
            with pytest.raises(installer.InstallError, match="changed during review"):
                installer.main(["--remote", "-i"])
        assert head.read_text() == "garbage\n", "an unreviewed tip never becomes the launcher's checkout"
    respond(monkeypatch, "2\n5\ny\n")
    assert installer.main(["--remote", "-i"]) == 0
    assert head.read_text().strip() == upstream.rev("main")
    assert ("surprise" in state(home, "codex")["managed"]) == moves


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_a_confirmed_review_repairs_the_launchers_checkout(tmp_path, monkeypatch):
    home = isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("SKILLS_REPOSITORY_URL", Upstream(tmp_path).url)
    assert installer.main(["--remote", "--codex-only"]) == 0
    helper = data_dir(home) / installer.CLONE / "scripts/install_skills.py"
    whole = helper.read_bytes()
    helper.write_bytes(whole[:1000])
    respond(monkeypatch, "2\n5\ny\n")
    assert installer.main(["--remote", "-i"]) == 0
    assert helper.read_bytes() == whole
