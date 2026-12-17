"""Offline catalog parsing, isolation, interface gates, and opt-in local integration."""

from __future__ import annotations

import io
import json
import os
import shutil
from pathlib import Path

import pytest

from scripts import verify_codex_catalog as verifier


def test_catalog_parser_reads_model_input_and_preserves_missing_descriptions():
    prompt = [
        {
            "role": "developer",
            "content": [
                {
                    "type": "input_text",
                    "text": """<skills_instructions>
### Skill roots
- `r0` = `/temporary/skills`
### Available skills
- external-linked: Description with: a colon. (file: r0/external-linked/SKILL.md)
- external-copied: (file: r0/external-copied/SKILL.md)
</skills_instructions>""",
                }
            ],
        }
    ]
    entries = verifier.catalog_entries(prompt)
    assert entries == [
        {"name": "external-linked", "description": "Description with: a colon.", "path": "r0/external-linked/SKILL.md"},
        {"name": "external-copied", "description": "", "path": "r0/external-copied/SKILL.md"},
    ]


@pytest.mark.parametrize(
    "prompt", [{"unexpected": "shape"}, [{"content": [{"type": "input_text", "text": "No catalog"}]}]]
)
def test_unrecognized_preview_is_not_reported_as_success(prompt):
    with pytest.raises(verifier.VerificationError):
        verifier.catalog_entries(prompt)


@pytest.mark.parametrize("names_only", [True, False])
def test_preview_checks_names_and_descriptions_without_assuming_cli_defaults(monkeypatch, tmp_path, names_only):
    descriptions = {**verifier.FIXTURES, verifier.ROUTER: "Library router"}
    calls = []

    def preview(command, env, cwd):
        calls.append(command)
        omit = names_only and "features.omit_skill_descriptions=false" not in command
        lines = [f"- {name}: {'' if omit else desc} (file: {name}/SKILL.md)" for name, desc in descriptions.items()]
        text = "\n".join(["<skills_instructions>", *lines, "</skills_instructions>"])
        return json.dumps([{"content": [{"type": "input_text", "text": text}]}])

    monkeypatch.setattr(verifier, "discover", lambda *args: ([], [], ""))
    monkeypatch.setattr(verifier, "run", preview)
    state = {"destination": str(tmp_path), "managed": {}, "selection": []}
    metrics = verifier.measure("codex", {}, tmp_path, state=state)
    assert len(calls) == (2 if names_only else 1)
    assert metrics["with_description"] == (0 if names_only else len(descriptions))
    verifier.check_measurement("after", metrics)

    with pytest.raises(verifier.VerificationError, match="missing from the catalog"):
        verifier.check_measurement("after", dict(metrics, library_visible=False))
    described = metrics.get("with_descriptions_enabled", metrics)
    described["catalog_problems"] = ["hidden skill leaked"]
    with pytest.raises(verifier.VerificationError, match="hidden skill leaked"):
        verifier.check_measurement("after", metrics)
    described["catalog_problems"] = []
    described["fixtures_visible_with_description"]["external-linked"] = False
    with pytest.raises(verifier.VerificationError, match="descriptions are missing"):
        verifier.check_measurement("after", metrics)


def test_updater_output_is_one_line_when_current_and_a_plan_otherwise():
    assert verifier.updater_actions("Already current; selection preserved.\n", "codex") == []
    plan = {"clients": [{"client": "claude", "actions": []}, {"client": "codex", "actions": [{"entry": "x"}]}]}
    output = json.dumps(plan, indent=2) + "\nRecovery backup: /tmp/backup\n"
    assert verifier.updater_actions(output, "codex") == [{"entry": "x"}]
    summary = "Updated claude: 9 copied, 0 removed; 1 visible, 8 hidden\nUpdated codex: 0 copied, 0 removed; 1 visible"
    assert verifier.updater_actions(summary + "\nRecovery backup: /tmp/b\n", "codex") == []
    assert verifier.updater_actions(summary, "claude") == [summary.splitlines()[0]]


def test_catalog_problems_name_missing_renamed_duplicate_and_leaked_skills(tmp_path):
    first, second = tmp_path / "codex", tmp_path / "agents"
    state = {"selection": ["@library", "shown"], "destination": str(first), "destination2": str(second)}
    state["managed"] = {name: {} for name in ("awesome-skills-library", "shown", "hidden", "renamed", "missing")}
    state["managed"]["hidden"] = {"root": 1}

    def skill(path, name, scope="user"):
        return {"path": str(path / "SKILL.md"), "name": name, "scope": scope, "enabled": True}

    skills = [
        skill(first / "awesome-skills-library", "awesome-skills-library"),
        skill(first / "shown", "shown"),
        skill(second / "hidden", "hidden"),
        skill(first / "renamed", "original-name"),
        skill(second / "hidden/nested", "hidden--nested"),
        skill(tmp_path / "system/imagegen", "imagegen", "system"),
        skill(tmp_path / "mine", "original-name"),
    ]
    catalog = [{"name": n} for n in ("awesome-skills-library", "shown", "imagegen", "hidden", "hidden--nested")]
    problems = verifier.catalog_problems(state, skills, catalog)
    assert problems == [
        f"{(first / 'renamed/SKILL.md').resolve()}: discovered as original-name",
        f"{(first / 'missing/SKILL.md').resolve()}: not discovered",
        "'original-name' is discovered 2 times",
        "hidden is in the model's catalog",
        "hidden--nested is in the model's catalog",
    ]
    assert verifier.catalog_problems(state, skills[:3] + skills[5:6], catalog[:3]) == [
        f"{(first / 'renamed/SKILL.md').resolve()}: not discovered",
        f"{(first / 'missing/SKILL.md').resolve()}: not discovered",
    ]


def test_visible_all_still_excludes_optional_skills(tmp_path):
    state = {"selection": ["@all"], "managed": {"sample": {}}, "destination": str(tmp_path), "optional": {"sample": {}}}
    skills = [{"path": str(tmp_path / "sample/SKILL.md"), "name": "sample"}]
    assert verifier.catalog_problems(state, skills, [{"name": "sample"}]) == ["sample is in the model's catalog"]


def test_isolation_omits_authentication_and_live_home(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-secret-never-forwarded")
    monkeypatch.setenv("CODEX_HOME", "/live/codex")
    monkeypatch.setenv("SKILLS_CODEX_DEST", "/live/skills")
    env = verifier.isolated_env(tmp_path / "home", tmp_path / "tmp")
    assert "OPENAI_API_KEY" not in env
    assert "SKILLS_CODEX_DEST" not in env
    assert env["CODEX_HOME"] == str(tmp_path / "home/.codex")
    assert env["HTTPS_PROXY"] == "http://127.0.0.1:9"
    assert env["NO_PROXY"] == ""


def test_capability_detection_accepts_new_versions_without_pinning_counts(monkeypatch, tmp_path):
    def fake_run(command, env, cwd, timeout=45):
        arguments = command[1:]
        if arguments == ["--version"]:
            return "codex-cli 9.999.1\n"
        if arguments == ["debug", "--help"]:
            return "prompt-input"
        if arguments == ["app-server", "--help"]:
            return "--stdio generate-json-schema"
        if arguments == ["features", "list"]:
            return "\n".join(f"{feature} stable true" for feature in verifier.REMOTE_FEATURES)
        if arguments[:2] == ["app-server", "generate-json-schema"]:
            schema = Path(arguments[-1])
            (schema / "v2").mkdir(parents=True)
            (schema / "v2/SkillsListParams.json").write_text(
                json.dumps({"properties": {"cwds": {}, "forceReload": {}}})
            )
            (schema / "ClientRequest.json").write_text('{"method": "skills/list"}')
            return ""
        pytest.fail(f"Unexpected interface: {command}")

    monkeypatch.setattr(verifier, "run", fake_run)
    result = verifier.detect_capabilities("fixture-codex", {}, tmp_path, tmp_path)
    assert result["version"] == "codex-cli 9.999.1"


def test_missing_prompt_interface_explicitly_skips(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(verifier.shutil, "which", lambda _: "/fixture/codex")
    monkeypatch.setattr(
        verifier,
        "run",
        lambda command, *args, **kwargs: "codex-cli 0.100.0" if command[-1] == "--version" else "models app-server",
    )
    assert verifier.main(["--source", str(tmp_path)]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "skipped"
    assert "prompt-input" in output["reason"]


def test_fixture_copies_documents_and_layout_without_support_files(tmp_path):
    source = tmp_path / "source/skills"
    skill = source / "real-skill"
    (skill / "references").mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: real-skill\ndescription: Real document.\n---\n")
    (skill / "references/private-data.txt").write_text("never copied")
    for rel in ("agents/openai.yaml", ".claude-plugin/plugin.json"):
        (skill / rel).parent.mkdir(parents=True)
        (skill / rel).write_text("{}\n")
    installer = tmp_path / "installer/scripts/install_skills.py"
    installer.parent.mkdir(parents=True)
    installer.write_text("# installer fixture\n")
    (installer.parent.parent / "install.sh").write_text("# bootstrap fixture\n")
    root = tmp_path / "temporary"
    root.mkdir()
    bundle, summary = verifier.prepare_fixture(source, installer, root)
    assert summary["top_level_skill_documents"] == 1
    assert (bundle / "skills/real-skill/SKILL.md").read_bytes() == (skill / "SKILL.md").read_bytes()
    assert (bundle / "skills/real-skill/references").is_dir()
    assert not (bundle / "skills/real-skill/references/private-data.txt").exists()
    assert (bundle / "skills/real-skill/agents/openai.yaml").is_file(), "what the installer edits is copied"
    assert (bundle / "skills/real-skill/.claude-plugin/plugin.json").is_file()
    assert not (root / "home/.codex/skills").exists(), "no copies outside the installer"
    link = root / "home/.agents/skills/external-linked"
    assert link.is_symlink()
    assert link.resolve().is_relative_to(root / "home")
    assert verifier.FIXTURES["external-linked"] in (link / "SKILL.md").read_text()


def test_discovery_rejects_operating_system_home_fallback(monkeypatch, tmp_path):
    env = verifier.isolated_env(tmp_path / "home", tmp_path / "tmp")

    class FakeProcess:
        def __init__(self):
            self.stdin = io.StringIO()
            self.stdout = io.StringIO(
                "\n".join(
                    json.dumps(message)
                    for message in [
                        {"id": 1, "result": {"codexHome": env["CODEX_HOME"]}},
                        {
                            "id": 2,
                            "result": {
                                "data": [
                                    {"skills": [{"path": "/live/home/.agents/skills/private/SKILL.md"}], "errors": []}
                                ]
                            },
                        },
                    ]
                )
                + "\n"
            )
            self.stderr = io.StringIO()

        def terminate(self):
            pass

        def wait(self, timeout):
            return 0

    monkeypatch.setattr(verifier.subprocess, "Popen", lambda *args, **kwargs: FakeProcess())
    with pytest.raises(verifier.VerificationError, match="escaped the isolated HOME"):
        verifier.discover("fixture-codex", env, tmp_path)


def test_temporary_home_is_removed_when_interface_is_unsupported(monkeypatch, tmp_path):
    paths = []

    def unsupported(codex, env, work, temporary):
        paths.append(temporary)
        raise verifier.UnsupportedCodex("fixture unsupported interface")

    monkeypatch.setattr(verifier, "detect_capabilities", unsupported)
    with pytest.raises(verifier.UnsupportedCodex):
        verifier.verify("fixture-codex", tmp_path, tmp_path / "installer.py")
    assert len(paths) == 1
    assert not paths[0].exists()


def test_codex_and_git_read_no_repository_above_the_temporary_root(monkeypatch, tmp_path):
    """Codex takes the nearest .git above its working folder as the project root and reads that
    project's .agents/skills; git, which Codex and the installer run, honors that repository's config.
    A shared temporary directory may hold another user's .git, so both stop at the verifier's root."""
    seen = {}

    def unsupported(codex, env, work, temporary):
        seen.update(env=env, root=temporary, project=(work / ".git").is_dir())
        raise verifier.UnsupportedCodex("fixture unsupported interface")

    monkeypatch.setattr(verifier, "detect_capabilities", unsupported)
    with pytest.raises(verifier.UnsupportedCodex):
        verifier.verify("fixture-codex", tmp_path, tmp_path / "installer.py")
    assert seen["project"], "the working folder is a project of its own"
    assert seen["env"]["GIT_CEILING_DIRECTORIES"] == str(Path(seen["root"]).resolve())


@pytest.mark.skipif(
    os.environ.get("AWESOME_SKILLS_CODEX_INTEGRATION") != "1",
    reason="Set AWESOME_SKILLS_CODEX_INTEGRATION=1 for local offline Codex integration",
)
def test_local_codex_discovery_and_model_visible_catalog(tmp_path, monkeypatch):
    codex = shutil.which("codex")
    if not codex:
        pytest.skip("Local Codex unavailable")
    source = tmp_path / "skills"
    skill = source / "fixture-repository-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: fixture-repository-skill\ndescription: Fixture repository skill.\n---\n"
    )
    installer = Path(os.environ.get("AWESOME_SKILLS_INSTALLER", str(verifier.ROOT / "scripts/install_skills.py")))
    shared = tmp_path / "shared-tmp"  # another user's project above the verifier's temporary root
    (shared / ".git").mkdir(parents=True)
    planted = shared / ".agents/skills/planted-project-skill"
    planted.mkdir(parents=True)
    (planted / "SKILL.md").write_text("---\nname: planted-project-skill\ndescription: Planted.\n---\n")
    monkeypatch.setattr(verifier.tempfile, "tempdir", str(shared))
    try:
        result = verifier.verify(codex, source, installer)
    except verifier.UnsupportedCodex as exc:
        pytest.skip(str(exc))
    assert result["status"] == "passed"
    assert result["after"]["catalog_problems"] == []
    assert result["after"]["library_visible"]
    assert all(result["after"]["fixtures_visible"].values())
    described = result["after"].get("with_descriptions_enabled", result["after"])
    assert described["library_visible_with_description"]
    assert all(described["fixtures_visible_with_description"].values())
    assert result["no_argument_update_preserved_selection"]
    assert result["no_argument_update_codex_actions"] == 0
    assert result["temporary_artifacts_removed"]


@pytest.mark.skipif(
    os.environ.get("AWESOME_SKILLS_CODEX_INTEGRATION") != "1",
    reason="Set AWESOME_SKILLS_CODEX_INTEGRATION=1 for local offline Codex integration",
)
def test_local_codex_ignores_exactly_the_policy_files_the_sync_rejects(tmp_path):
    """The sync's model of Codex's agents/openai.yaml schema, checked against the local Codex:
    hidden copies of the shapes it accepts stay out of the catalog, the others are listed."""
    codex = shutil.which("codex")
    if not codex:
        pytest.skip("Local Codex unavailable")
    yaml = pytest.importorskip("yaml")
    from scripts import install_skills as installer
    from scripts import sync_skills
    from tests.test_hidden_copies import CODEX_IGNORES, CODEX_READS

    home, work, temporary = tmp_path / "home", tmp_path / "work", tmp_path / "tmp"
    for directory in (home / ".codex", work, temporary):
        directory.mkdir(parents=True)
    shapes = {f"reads-{i}": t for i, t in enumerate(CODEX_READS)}
    shapes |= {f"ignored-{i}": t for i, t in enumerate(CODEX_IGNORES)}
    for name, text in shapes.items():
        root = home / ".agents/skills" / name
        (root / "agents").mkdir(parents=True)
        (root / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Probe {name}.\n---\n")
        merged = installer.hidden_policy(text.encode(), name)
        (root / installer.POLICY_FILE).write_bytes(merged)
        assert bool(sync_skills.codex_metadata_problems(yaml.safe_load(merged))) == name.startswith("ignored")
    env = verifier.isolated_env(home, temporary)
    disabled = [arg for feature in verifier.REMOTE_FEATURES for arg in ("--disable", feature)]
    prompt = json.loads(verifier.run([codex, "debug", "prompt-input", *disabled, "Offline probe"], env, work))
    listed = {entry["name"] for entry in verifier.catalog_entries(prompt)} & set(shapes)
    assert listed == {name for name in shapes if name.startswith("ignored")}
