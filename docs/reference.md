# Installer reference

Use the [installation guide](install.md) to choose a profile and the
[discovery guide](discovery.md) to check what each client can invoke.

## Options

The Bash and PowerShell installers accept the same options. Examples use
`./install.sh` in a full checkout. After a remote install, use the launcher
in the [data directory](#environment-variables) to update from the remote.

```bash
./install.sh --list --subset bio/structure --search pymol
./install.sh --codex-only --selection @library,pymol --manual @research/figures --dry-run
```

### Clients and profiles

| Option | Effect |
| --- | --- |
| `-h`, `--help` | Print the command syntax and exit. |
| `--codex-only`, `--claude-only` | Choose one client. Without either flag, a profile or normal update applies to both. |
| `-i`, `--interactive` | Open the menu in a foreground terminal. A client flag skips the client prompt. |
| `--non-interactive` | Skip the menu. With no selection flags, reuse saved choices or the first-install defaults. |
| `--profile NAME` | Apply `starter`, `curated`, `workstation`, or `full-manual` using the current catalog. |

Choose either the menu or a profile. Both accept `--dry-run`. Use separate
commands for explicit selection changes, listing, and recovery.

### Selection

Choose one client for these changes. Use directory IDs from the
[catalog](catalog.md). Write comma-separated values without spaces.
The installer saves the IDs in a topic at the time you select it. Reapply
the profile or topic to pick up new members. The special value `@all`
tracks the whole bundled library. Select `@library` separately to keep
the router when replacing the automatic set.

| Option | Effect |
| --- | --- |
| `--selection SPEC` | Replace the automatic candidates. Accepts IDs, `@topic/path`, `@library` for the router, `@all`, or an empty value. |
| `--manual SPEC` | Replace the manual set with IDs, `@topic/path`, `@all`, or an empty value. |
| `--subset PATH` | Replace the manual set using paths such as `bio/structure` without `@`. Repeat or separate with commas. Mutually exclusive with `--manual`. With `--list`, filter results only. |
| `--enable ID` | Add an automatic candidate. Repeat for multiple IDs. An upstream manual-only restriction still applies. |
| `--disable ID` | Remove an automatic candidate. Its copy stays installed if the manual set covers it. Repeatable. |
| `--optional ID` | Add or refresh an external package at the catalog's pin. Repeatable. Downloads require Git and network access. |
| `--remove-optional ID` | Remove a selected external package. Repeatable. |

The installed set combines both selections and any separately chosen
add-ons. Clearing one set leaves the others intact. Bash accepts
`--selection ''` and `--manual ''`. In Windows PowerShell 5.1, use
`--selection=` and `--manual=` to preserve empty values.

### Inspection and updates

| Option | Effect |
| --- | --- |
| `--list` | Print bundled IDs, names, descriptions, tree IDs, origins, and conflicts as JSON. |
| `--search TEXT` | Filter `--list` by a case-insensitive substring of an ID, name, description, or origin. Requires `--list`. |
| `--list-subsets` | Print topic and source paths with distinct skill counts. |
| `--list-optional` | Print external package pins and requirements as JSON without downloading packages. |
| `--source DIR` | From a local installer, read a complete skills directory. A sparse checkout or installer-managed clone cannot serve as a local source. |
| `--dry-run` | Preview a plan without applying it. A remote preview can fetch Git data without changing the checked-out revision. |
| `--no-fetch` | Use the installed clone's current revision. Applying a change can still require missing Git objects. |
| `--allow-mass-removal` | Allow a large implicit removal after reviewing the plan. See [ownership](#ownership). |
| `--restore BACKUP` | Undo a recoverable transaction from the current state directory. See [recovery](#recovery). |

Choose one listing mode at a time. Remote listings read the last installed
index and need an existing clone. On a fresh machine, use
`--profile starter --dry-run` or `--interactive --dry-run` for a temporary
remote preview. A bare remote `--dry-run` requires an existing installation.

## Launcher search

Run `awesome-skills search` using the [installed launcher](discovery.md#search-the-catalog)
to search the local index without updating. Supply keywords, a
`--subset PATH` filter, or both. Use `--client codex` or `--client claude`
to check installation and visibility. The launcher supplies `--state DIR`
to the search script. Set `--limit N` to change the result limit from 12
to at most 50. Search exits with `0` for matches, `1` for no matches, or
`2` for a usage or index error.

## Environment variables

Set overrides on the process that runs the installer. For a pipe to Bash,
export variables first or put assignments on the Bash side of the pipe.
Use trusted URLs. The bootstrap executes the downloaded Python helper.

| Variable | Default or effect |
| --- | --- |
| `SKILLS_BRANCH` | Remote branch, default `main`. |
| `SKILLS_REPOSITORY_URL` | Git remote, default `https://github.com/FridrichMethod/awesome-skills.git`. |
| `SKILLS_INSTALLER_URL` | Python helper downloaded by the bootstraps. Defaults to `https://raw.githubusercontent.com/FridrichMethod/awesome-skills/$SKILLS_BRANCH/scripts/install_skills.py`. |
| `SKILLS_PYTHON` | Python 3.11+ executable. Defaults to `python3` on Unix and `py -3`, then `python`, on Windows. Local skill reads require PyYAML. |
| `SKILLS_DATA_DIR` | Library and launcher directory. Defaults to `~/.local/share/awesome-skills` on Unix or `%LOCALAPPDATA%\awesome-skills` on Windows. An absolute `XDG_DATA_HOME` changes the default to `$XDG_DATA_HOME/awesome-skills`. |
| `SKILLS_STATE_DIR` | Manifests, lock, and backups. Defaults to `~/.local/share/awesome-skills` on Unix, even with XDG data elsewhere. Windows uses the default data path. |
| `SKILLS_CLAUDE_DEST` | Claude Code destination, default `~/.claude/skills`. |
| `SKILLS_CODEX_DEST` | Codex destination, default `~/.agents/skills/awesome-skills`. |
| `SKILLS_KEEP_BACKUPS` | Keep the newest five transaction journals by default. Set a nonnegative integer or `0` to keep all journals. |
| `CI` | A nonempty value suppresses the automatic Bash menu. |
| `GIT_HTTP_LOW_SPEED_LIMIT`, `GIT_HTTP_LOW_SPEED_TIME` | Git HTTP transfers abort below 1,000 bytes per second for 60 seconds by default. |

The data directory holds `library/` for remote installs and
`bin/awesome-skills` for the launcher. Windows also gets
`bin/awesome-skills.ps1`. The state directory holds `codex.json`,
`claude.json` and `backups/`. The launcher remembers the installation's
paths and Python executable, plus `SKILLS_BRANCH` and
`SKILLS_REPOSITORY_URL` if set. Rerun the bootstrap without them to return
to the defaults. Keep the checkout available if you installed from local files.

Keep state and data outside client discovery paths. They can share a
directory. All client destinations must be separate, including when you
update one client. Use paths without symlinks or junctions in their
ancestors. Put state on the same filesystem as the destinations so the
installer can rename directories during recovery.

Each client's manifest saves its destinations as absolute paths, defaults
included, so a later change to `CODEX_HOME` alone does not move them. To
change a destination, set its variable for one run. The copies in the old
folder stay there, and the installer no longer updates or removes them.

## Updates and locking

The remote installer fetches the branch into a partial Git clone and
compares tree IDs and client settings with the manifests. Matching
directories skip a full rehash. The sparse checkout expands for skills
that need copies, then shrinks to root files and `scripts/`. Planning
may fetch files to compare a conflicting directory. If the library
skips an invalid entry, an existing copy stays in place.

A remote update locks state and, if separate, data during fetch, planning,
and application. The installer uses `flock` on Unix and `msvcrt` on Windows.
On filesystems without the required locking support it uses an exclusive
file lock. Only this fallback can expire, after six hours. Let the active
run finish before retrying.

## Ownership

The installer checks an owned directory's fingerprint before replacing or
removing it. It preserves modified copies, protected entries, and unrelated
directories. `__pycache__` folders and `.DS_Store` files inside a copy do not
count as modifications. Each update warns about modified copies that are
behind the library. An unrecorded copy can be adopted if it exactly matches
the installer's client-specific output. A raw library tree must match exactly
and be named individually. A matching frontmatter name alone never
establishes ownership.

An update without explicit selection changes stops for a client if it
would remove **at least 20** managed skills **and more than half** of
that client's previous managed set. Review the source and `--dry-run`
before using `--allow-mass-removal`. An explicit profile or set replacement
can already remove many copies without that flag.

## Exit codes

| Code | Installer result |
| --- | --- |
| `0` | Success, including no changes, a preview, or cancellation at the menu. |
| `1` | Installation error. A failed skill can leave its previous copy in place while others update. |
| `2` | Invalid arguments or no foreground terminal for an explicit menu. |
| `3` | A decision is needed, for example about a name conflict. Check the named client and diagnostic. An unattended run can update the other client. |
| `75` | Another installer holds the lock. Retry later. |
| `130` | The installer received a keyboard interrupt. |

For automation, read the exit code and standard error. A preview can
return `0` with warnings about a blocked client. Inspect the JSON plan's
`actions`, `preserved`, `conflicts`, `external_conflicts` and `counts` per
client. Applied runs can print a summary instead of JSON.

## Recovery

If an install stops mid-update, rerun the installer with
`--non-interactive`. It tries to roll back the interrupted changes before
planning the update. If it reports a conflict, save your edits separately,
resolve the named paths, and set `BACKUP` to the directory printed by the
installer. This directory contains `restore.json` under `backups/` in the
current state directory. Preview the restore before applying it.

```bash
./install.sh --restore "$BACKUP" --dry-run
./install.sh --restore "$BACKUP"
```

Add a client flag to restore only its part. Restore checks for later file
and selection changes.

A journal can outlive its copies. Completed Git updates can discard
reproducible copies even when `SKILLS_KEEP_BACKUPS=0`. If the installer
reports that a backup keeps no copies, reapply your previous profile or
selection to install those choices from the current library.

## Troubleshooting

| Symptom | Next step |
| --- | --- |
| A skill is missing | Check `--list --search TEXT`, the [catalog](catalog.md), and the client's saved selection. Inspect warnings and preserved entries for a conflicting folder. |
| A saved ID changed sources | Review the origins with `--list`. Choose both `--selection` and `--manual` explicitly for the affected client. |
| The installer refuses to fill the Codex folder | Reduce the manual set. The installer stops when skill folders, including those of other tools that Codex reads first, exceed 1,990. |
| Codex logs `skills scan reached its traversal limit` | Nothing to fix. Codex skipped supporting folders after [reading every skill](discovery.md#codex-directories). |
| A client path is linked | Review the [Codex directories](discovery.md#codex-directories). Keep Codex and Claude Code destinations separate. While `~/.agents/skills` is a link, Codex copies stay unchanged. Replace the link with a folder, or set `SKILLS_CODEX_DEST` once to the path the message names. |
| `Unsupported ... installation state` | Move that client's state file and its installed copies aside, then run the installer again. |
| A download failed | Check disk space and network access. The installer retries transient Git transfers and can rebuild a damaged managed clone. |
| An add-on needs a download | Repeat `--optional ID` with one client selected and omit `--no-fetch`. |

## Offline Codex validation

From a checkout with PyYAML and a local Codex CLI, run the verifier with
the Python interpreter that has PyYAML installed.

```bash
python3 -B scripts/verify_codex_catalog.py
```

It builds a temporary home from the library's metadata, checks discovered
names and paths, checks the router and hidden entries in a prompt preview,
and repeats the update. It uses no credentials or model turns. Check the
JSON `status` field. A missing or unsupported Codex CLI yields `skipped`
with exit code `0`. A failed check yields `failed` and exit code `1`.

Use `--codex FILE`, `--source DIR`, and `--installer FILE` to specify the
CLI, skills tree, and Python installer. `--compare-budget N` adds a
pre-install preview with a different skill token budget.
