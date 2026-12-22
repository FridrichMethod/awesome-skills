# Security policy

## Report a vulnerability

Use [GitHub's private reporting form](https://github.com/FridrichMethod/awesome-skills/security/advisories/new)
for issues in the installer, sync script, packaging or workflows. Include
the affected path, version or commit, expected behavior, impact and a
minimal reproducer. Remove credentials, private data and sensitive logs.
Keep exploit details out of public issues and pull requests.

The maintainer aims to respond within seven days. We credit material
reports in the [changelog](CHANGELOG.md).

For a vulnerability in a third-party skill, find the upstream project in
[the source list](docs/sources.md) and follow its disclosure policy. If
the affected package is distributed here, report it privately here too.
Include the skill ID and the upstream path from
[library_sources.json](library_sources.json) or
[optional_skills.json](optional_skills.json).

## Review before use

- **Installers.** The [Bash](install.sh) and [PowerShell](install.ps1)
  bootstraps fetch and execute a [Python helper](scripts/install_skills.py)
  over HTTPS. A remote preview can fetch Git data. For local review, read
  the scripts in a checkout before running them.
- **Skills.** The installer copies instructions and supporting files.
  It does not run the bundled scripts or install their dependencies.
  Review commands, credentials, external requests and publication steps
  before invoking a skill. Manual skills can still run by explicit request.
- **Permissions.** In Claude Code, `allowed-tools` in a skill's frontmatter
  [approves those tools](https://code.claude.com/docs/en/skills) until your
  next message. Many bundled skills list all of `Bash`, and the skill prompt
  does not name the tools. Check this field and any `hooks` in `SKILL.md`
  before you type `/ID` or allow a skill permanently.
- **Dependencies.** A manifest or lockfile under `skills/` belongs to
  the upstream project. Check the affected component and report dependency
  fixes upstream so the next sync can bring them into this library.
- **Updates.** The [weekly sync](docs/sources.md#weekly-sync) checks
  package structure, provenance and selected license terms. It publishes
  upstream content changes, including scripts, without a manual review.
  Optional downloads have Git pins.
  These checks do not establish that instructions or code are safe.
  The installer uses ownership records and file fingerprints to protect
  local work. See [recovery](docs/reference.md#recovery) for interrupted
  updates.
