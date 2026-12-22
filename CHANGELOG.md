# Changelog

## Unreleased

- Browse the generated [catalog](docs/catalog.md) by task, topic, or upstream source. The [installation guide](docs/install.md) covers interactive and unattended use.
- Choose Starter, Curated, Workstation, or Full manual in the menu or with `--profile`. Select different topics for each client and search the whole library offline.
- Keep automatic discovery separate from installation. Respect client-specific restrictions in the original skill and report the effective selection.
- Give curated variants short IDs. Use readable source suffixes for other variants and keep specialized downloads opt-in.
- Limit the catalog to verified sources. Keep the recorded revision for unchanged packages, reject incomplete refreshes, and check the staged catalog before publishing.
- Update standalone skills in the weekly sync without content pins. Changed license terms still need a review.
- Keep every Codex copy in `~/.agents/skills/awesome-skills`. A Codex install that also used `~/.codex/skills` needs a clean installation. `SKILLS_CODEX_DEST2` is gone.
- Use a partial Git clone for updates. Preserve local edits, protect unrelated skills, and recover interrupted installs.

## Earlier milestones

| Version | Date | Highlights |
| --- | --- | --- |
| 0.3.1 | 2026-05-20 | Frontmatter normalization and regression tests for client compatibility. |
| 0.3.0 | 2026-05-17 | General development and productivity skills alongside scientific tools. |
| 0.2.0 | 2026-05-17 | Shell installer and scheduled upstream refreshes. |
| 0.1.0 | 2026-05-17 | First collection of scientific and research skills. |
