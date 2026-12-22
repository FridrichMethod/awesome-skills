# Find and use skills

You can search the entire catalog with only Starter installed. Choose
**Workstation** if you want every bundled skill available by name, or
**Full manual** to keep the same files and expose only the search router
to the model. See [installation profiles](install.md#choose-a-profile).

## Call a skill

Type these in the client, outside the shell. Both examples use a Starter skill.

| Client | Example prompt |
| --- | --- |
| Codex | `$matplotlib Plot the measurements in results.csv with labeled axes.` |
| Claude Code | `/matplotlib Plot the measurements in results.csv with labeled axes.` |

Use the [catalog ID](catalog.md) in both clients. Codex also has a `$` picker.
The curated version usually has the short ID, such as `scientific-writing`.
A second version can include a source suffix, such as
`scientific-writing-kdense-writer`. Codex names each copy after its ID.
Claude Code can also use an upstream name when it is unambiguous.

## Search the catalog

Ask the **router** when you know the task but not the command. For example,
try `$awesome-skills-library find a guide for journal figures` in Codex or
`/awesome-skills-library find a guide for journal figures` in Claude Code.

| Search result | Codex router | Claude Code router |
| --- | --- | --- |
| Installed and visible | Reads the instructions. | Can invoke the skill directly. |
| Manual | Can read the installed file returned by search. | Suggests `/ID` for your next message. |
| Missing | Suggests an install command. | Suggests an install command. |

The router searches an offline index. It does not install anything on its own.
For a direct search in a shell, use the launcher written by the installer.

```bash
skills="${XDG_DATA_HOME:-$HOME/.local/share}/awesome-skills/bin/awesome-skills"
"$skills" search --client codex --subset research/figures visualization
"$skills" search --client codex drawio-skill
```

```powershell
$skills = Join-Path $env:LOCALAPPDATA 'awesome-skills\bin\awesome-skills.ps1'
& $skills search --client codex --subset research/figures visualization
```

Every word must occur in the ID, name or description. Try an exact ID or fewer
words. With `--client`, `[visible]` marks an installed automatic candidate.
Search also flags missing copies and prints installed paths for Codex.
`[optional]` marks a [separate download](install.md#optional-downloads).

## Control automatic discovery

A client can select an automatic skill based on your request. Manual skills
stay out of its initial model catalog. The instructions still use context
when loaded. Long lists can crowd out other skills, so limit automatic
discovery to the tools you use most.

The model may see a skill's name without its description. Codex lists only
names by default. To add descriptions, set `omit_skill_descriptions = false`
under `[features]` in its `config.toml`. Claude Code drops descriptions when
the list exceeds its budget, which `skillListingBudgetFraction` raises. If
the model misses a skill, call it or the router by name.

- `--selection` sets the automatic candidates. Include `@library` to keep the router.
- `--manual` sets the additional skills to keep installed. A skill in both
  sets is an automatic candidate unless the upstream policy restricts it.
- `--enable ID` adds one automatic candidate, installing it if needed.
  `--disable ID` removes it from automatic discovery. The installer also
  removes its unmodified copy unless the manual set covers it.

On Starter, let Codex choose Matplotlib on its own. The second command returns
it to manual use because Starter already includes it.

```bash
"$skills" --codex-only --enable matplotlib
"$skills" --codex-only --disable matplotlib
```

The installer sets [Codex's invocation policy](https://learn.chatgpt.com/docs/build-skills)
to `allow_implicit_invocation: false` under `policy` in `agents/openai.yaml`
for manual skills. [Claude Code](https://code.claude.com/docs/en/skills)
uses `disable-model-invocation: true` in `SKILL.md`. The installer respects
restrictions already present upstream, even for a skill you enable.

A few skills are available in one client only. For example, the license of
`drawio-skill` limits it to [Codex](sources.md#licenses-and-notices). Profiles
and topics leave such a skill out of the other client, and the
[catalog](catalog.md#client-restrictions) lists them.

## Codex directories

Codex reads personal skills from
[`~/.agents/skills`](https://learn.chatgpt.com/docs/build-skills). The
installer keeps its Codex copies in one folder there.

| Default location | Contents |
| --- | --- |
| `~/.agents/skills/awesome-skills` | Codex copies and the router |
| `~/.claude/skills` | Claude Code copies and the router |

The extra `awesome-skills` folder keeps the library out of tools that list
every skill directly under `~/.agents/skills`. Codex also reads
`$CODEX_HOME/skills` (usually `~/.codex/skills`). The installer never writes
there. It leaves a name to another tool's skill in either place.

Codex needs to find manual skills on disk even when they stay out of the
model's catalog. It scans at most 2,000 directories per root, level by
level, so it reaches every skill's own folder before any supporting folder.
The full library exceeds that number only with supporting folders. Codex
then logs `skills scan reached its traversal limit` and still finds every
skill. The installer refuses a set whose skill folders alone would not fit.

Keep the Codex and Claude Code folders separate. A symlink into Claude
Code's copies can expose hidden instructions or duplicate IDs in Codex. The
installer never writes through a symlinked `~/.agents/skills`. See the
[troubleshooting guide](reference.md#troubleshooting).
