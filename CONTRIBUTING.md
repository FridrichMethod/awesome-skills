# Contributing

Start with the [catalog](docs/catalog.md) and [source list](docs/sources.md).
We welcome reports, source suggestions and pull requests that make skills
easier to find, install and verify.

| I want to... | Where to start |
| --- | --- |
| Suggest a collection | [New source](.github/ISSUE_TEMPLATE/new-source.yml). Include a repository link, license and example paths. |
| Report a missing or broken skill | [Broken skill](.github/ISSUE_TEMPLATE/broken-skill.yml). Give the ID, upstream path, client and a minimal reproducer. |
| Report an installation or sync error | [Installer bug](.github/ISSUE_TEMPLATE/installer-bug.yml). Include the command, platform and redacted output. |
| Report a vulnerability privately | Follow the [security policy](SECURITY.md). |
| Discuss curation or removals | Open a [discussion](https://github.com/FridrichMethod/awesome-skills/discussions) with the affected IDs and rationale. |

## Development setup

Use Git and Python 3.11 or newer. From the repository root on macOS or Linux,
create a virtual environment and install the development tools.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install PyYAML pytest ruff pre-commit
pre-commit install
```

[Hook configuration](.pre-commit-config.yaml) covers repository tooling
and skips mirrored content. For changes to a skill's instructions or
support files, send the fix upstream. The weekly sync checks local copies
against their recorded digests. Preserve any mismatch for investigation.

## Repository map

| Area | Files |
| --- | --- |
| Installation and updates | [Bash](install.sh) and [PowerShell](install.ps1) launch [the installer](scripts/install_skills.py). |
| Offline discovery | [Search](scripts/search_skills.py) reads the generated [index](library_index.json). |
| Curation | [Sync](scripts/sync_skills.py), [topics](subsets.json) and [add-on pins](optional_skills.json) define what enters the library. |
| Generated output | [Skills](skills/), [provenance](library_sources.json), [index](library_index.json) and [catalog](docs/catalog.md). |
| Verification | [Tests](tests/), [CI](.github/workflows/ci.yml) and [weekly sync](.github/workflows/sync-skills.yml). |

## Edit a topic

1. Look up a skill with `./install.sh --list --search pymol`. Check its
   repository and path in [library_sources.json](library_sources.json).
2. Edit `topics` in [subsets.json](subsets.json). Each member uses a source
   key and an exact upstream directory, such as `gdm-science/skills/pymol`
   in `bio/structure`. Parent topics combine their children automatically.
3. Rebuild both generated files and inspect the relevant selection.

```bash
python scripts/sync_skills.py --index-only
./install.sh --list-subsets
python scripts/search_skills.py --subset bio/structure
git diff -- subsets.json library_index.json docs/catalog.md
```

Each path must resolve to one current ID. Topics can share a skill, but
the combined selection must avoid competing variants of the same name.
Commit the selection and both generated files together.

## Add a source

Explain what the source contributes, how it overlaps existing skills,
what it requires at runtime and where its redistribution terms appear.

1. Add the HTTPS Git URL, unique source key and description to `UPSTREAMS`
   in [scripts/sync_skills.py](scripts/sync_skills.py). Assign that key to
   exactly one `catalog` group in [subsets.json](subsets.json). Update
   [the source list](docs/sources.md). If the packages omit the upstream
   license, add its notice to [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
2. Choose the import scope. Default discovery uses skill directories and
   skips nested roots. `EXCLUDE` omits exact paths. For a few Markdown-only
   directories under a repository MIT notice, use `INCLUDE`. `CLIENTS` limits
   a source to one client, for example because of its license.
3. For a standalone package, set its exact path and ID in
   `STANDALONE_SKILLS`. For a repository-root skill, list allowed files and
   directories in `ROOT_MEMBERS`. Review the output of `prepare_standalone`,
   including attribution, executable files and notices, before adding it.
   Later content changes arrive with the weekly sync. `LICENSE_TERMS` holds
   the approved terms for these sources and the `INCLUDE` ones. Review new
   terms before changing it.
4. Run a full sync in a clean, isolated checkout. It downloads every source
   and can change the files shown below.

```bash
python scripts/sync_skills.py
git status --short -- skills/ library_sources.json library_index.json docs/catalog.md
git diff --stat
```

Check new files as well as the diff. Stage `skills/` with `git add --force`,
as the weekly workflow does, since `.gitignore` hides some packaged files.

The sync never drops a recorded skill on its own. If one disappears
upstream, or you exclude it or drop its source, the sync stops until you
update [library_sources.json](library_sources.json) by hand. For a
rename, correct `path` in the ID's entry. For a removal, delete the
entry and `skills/ID` together. Update any topic or `INCLUDE` path that
names the skill, then run a full sync.

For offline frontmatter work, `python scripts/sync_skills.py --sanitize-only`
rewrites the local library and refreshes the recorded digests, index and catalog.
Use an isolated checkout for this command as well.

Keep IDs lowercase and hyphenated. Sync keeps distinct variants, qualifying
new names with a readable source suffix when needed. Check both clients
when renaming a command or changing the source behind a short name.

## Review an optional download

For a specialized package that users can fetch separately, edit
[optional_skills.json](optional_skills.json). Match the ID to the
frontmatter name. Record the HTTPS repository, Git commit, path, tree ID,
license, requirements and any client restrictions. Pin any required
repository-level notices by blob ID.

Inspect the complete change, including scripts and third-party notices.
Materialize the pinned directory in temporary storage with
`fetch_optional` from [the installer](scripts/install_skills.py) and check
that `candidate_problems` from [the sync script](scripts/sync_skills.py)
returns no findings. Test manual invocation on each supported client.
Update [the optional source list](docs/sources.md#optional-downloads) and
run `python scripts/sync_skills.py --index-only`.

## Run the checks

Add focused tests for behavior changes. The installer tests use temporary
homes and local Git remotes. Install PowerShell 7 for the `pwsh` cases.
CI requires those tests on Linux, macOS and Windows.

```bash
python -B -m pytest tests/test_catalog.py tests/test_library_index.py tests/test_research_topics.py
python -B -m pytest tests
pre-commit run --all-files
```

For installer changes, also check the menu and unattended path. Use a
temporary home for the preview.

```bash
python -B -m pytest tests/test_menu.py tests/test_menu_pty.py tests/test_bootstrap.py
preview_home=$(mktemp -d)
env -i PATH="$PATH" HOME="$preview_home" ./install.sh --non-interactive --profile workstation --dry-run
rmdir "$preview_home"
```

Optional local checks use installed clients. The Codex verifier checks
discovery and the model's visible skill list in an isolated home without
starting a model turn.

```bash
AWESOME_SKILLS_CODEX_INTEGRATION=1 python -B -m pytest tests/test_codex_catalog.py
AWESOME_SKILLS_CLAUDE_VALIDATE=1 python -B -m pytest tests/test_claude_validate.py
python -B scripts/verify_codex_catalog.py
```

Keep remote installation and search compatible with the Python standard
library. The Bash bootstrap uses standard input for the downloaded Python
helper, so menu prompts must use the controlling terminal. Keep the
PowerShell bootstrap compatible with Windows PowerShell 5.1 and PowerShell 7.

## Submit a pull request

Describe the change and show the checks you ran in the
[pull request template](.github/PULL_REQUEST_TEMPLATE.md). For generated
changes, include the inputs and regenerated output in the same review.
By contributing, you agree to license your contributions under the
[MIT license](LICENSE). [Upstream terms](docs/sources.md#licenses-and-notices)
apply to skill content.
