# Install and update skills

Choose **Starter** to try a few tools, or **Workstation** to keep the bundled
library on disk and let your assistant discover the curated topics. Both
include the [search router](discovery.md#search-the-catalog).

## Linux and macOS

Use Bash, curl, Python 3.11 or newer and Git 2.29 or newer. Run this in a
foreground terminal with `CI` unset to open the [menu](#choose-a-profile).
Without a terminal, the installer uses saved choices or first-install defaults.

```bash
curl -fsSL https://raw.githubusercontent.com/FridrichMethod/awesome-skills/main/install.sh | bash
```

After installation, reopen the menu with the local launcher.

```bash
skills="${XDG_DATA_HOME:-$HOME/.local/share}/awesome-skills/bin/awesome-skills"
"$skills" --interactive
```

## Windows

Use PowerShell 7, Python 3.11 or newer and Git for Windows 2.37 or newer.
The [PowerShell installer](../install.ps1) checks `SKILLS_PYTHON`, then
`py -3`, then `python`. For Windows PowerShell 5.1, replace `pwsh` with
`powershell`. Its default policy blocks local scripts, including the launcher.
Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` there once to allow them.

```powershell
$url = 'https://raw.githubusercontent.com/FridrichMethod/awesome-skills/main/install.ps1'
$file = Join-Path ([IO.Path]::GetTempPath()) ("awesome-skills-" + [guid]::NewGuid() + ".ps1")
try {
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $file -ErrorAction Stop
    pwsh -NoProfile -ExecutionPolicy Bypass -File $file --interactive
} finally {
    Remove-Item -LiteralPath $file -ErrorAction SilentlyContinue
}
```

PowerShell needs `--interactive` to open the menu. For automation, replace
that flag with `--non-interactive --profile workstation`.
After installation, use `& $skills` in place of `"$skills"` in the Bash
examples below. Quote arguments containing commas or `@`.

```powershell
$skills = Join-Path $env:LOCALAPPDATA 'awesome-skills\bin\awesome-skills.ps1'
& $skills --codex-only --subset 'bio/structure,research/figures' --dry-run
```

## Choose a profile

Choose both clients or just one. Each client saves its own selection. The
default is **Starter** for a fresh install and **Update** if a selected
client already has saved choices.

| Menu | `--profile` | What you get |
| --- | --- | --- |
| 0 Update | Omit | Refresh each client's saved choices. New clients get Starter. |
| 1 Starter | `starter` | An automatic router and [manual starter skills](catalog.md#starter). |
| 2 Curated | `curated` | The router and the four curated topics for automatic discovery. |
| 3 Workstation | `workstation` | Curated plus the rest of the bundled skills for manual use. |
| 4 Custom | Omit | Pick topics or IDs and decide which ones the model can discover. |
| 5 Full manual | `full-manual` | The bundled library with only the router visible to the model. |
| 6 Add-ons | Omit | Add or refresh compatible optional packages for manual use. |

Skills with [client restrictions](catalog.md#client-restrictions) stay manual
on the affected client even when they belong to a curated topic.

Review the proposed additions, replacements and removals. Type `y` to apply,
press Enter at confirmation to cancel, or type `q` at any prompt. The installer
rechecks the plan before writing. If it changed, reopen the menu.

With Starter, try `$pymol` in Codex or `/pymol` in Claude Code.
The installer copies instructions and supporting files. Install scientific
software such as PyMOL separately before running it.

## Unattended installs and updates

To set up both clients without prompts, pass a profile to the installer.
Append `--dry-run` to preview the plan as JSON first.

```bash
curl -fsSL https://raw.githubusercontent.com/FridrichMethod/awesome-skills/main/install.sh | bash -s -- --non-interactive --profile workstation
```

For later updates, use the launcher defined above.

- **Keep saved choices** with `"$skills" --non-interactive`. Topic selections
  keep their saved IDs. A saved `@all` tracks the entire bundled library.
  Running the bootstrap this way on a fresh client installs Starter.
- **Follow current curation** with `"$skills" --non-interactive --profile workstation`.
  Each run replaces custom selections with the current profile.

Add `--codex-only` or `--claude-only` to target one client. Use separate
commands for different profiles. A profile leaves existing add-ons in place.

## Choose topics

In **Custom**, combine menu numbers, topic paths or exact IDs with commas.
For example, enter `bio/structure,research/figures,pptx` for a lab meeting.
Choose manual use, automatic discovery, or a full install with just your
selection and the router available for automatic discovery.

To configure one client from the command line, inspect the [catalog](catalog.md)
and preview the change. The final line applies it.

```bash
"$skills" --list-subsets
"$skills" --list --subset research/figures
"$skills" --codex-only --selection @library --subset bio/structure,research/figures --dry-run
"$skills" --codex-only --selection @library --subset bio/structure,research/figures
```

Here `--selection @library` makes only the router automatic. `--subset`
**replaces** the manual set. Include `starter` in that list to keep it.
Parent topics include all children. To mix topics and individual IDs, use
`--manual '@bio/structure,@research/figures,pptx'` in place of `--subset`
and its argument.

## Optional downloads

All profiles leave [optional packages](catalog.md#optional-downloads) out
until you request them. The menu shows packages compatible with every selected
client. For example, choose Codex alone for `academic-research-suite`.

```bash
"$skills" --list-optional
"$skills" --claude-only --optional ppt-master --dry-run
"$skills" --claude-only --optional ppt-master
```

Downloads require Git and network access. The installer verifies the pinned
package and leaves its dependencies to you. Check its license and requirements
before use. Ordinary updates retain the installed pin. Repeat `--optional ID`
to refresh it, or use `--remove-optional ID` with the same client flag to remove it.

## Local checkout

To inspect the [installer](../install.sh) and bundled skills before installing,
use a checkout you own. Once you have the files and PyYAML, bundled installs
work offline.

```bash
git clone https://github.com/FridrichMethod/awesome-skills.git
cd awesome-skills
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'PyYAML>=6.0'
./install.sh --interactive
```

On Windows, run `.\install.ps1 --interactive` with PyYAML available to the
selected Python. Keep the checkout and Python environment in place for the
launcher. Update the checkout before running the installer again.

## Uninstall

Clear both sets for each client. In the same command, add
`--remove-optional ID` for each add-on.

```bash
"$skills" --claude-only --selection= --manual=
"$skills" --codex-only --selection= --manual=
```

Modified copies and your own skills stay in place. Then delete the
[data and state directories](reference.md#environment-variables), which hold
the library, launcher, saved choices and recovery backups.

See the [reference](reference.md) for flags, custom locations and recovery.
