# awesome-skills

**Research skills for Codex and Claude Code.** Search the library offline and choose which skills your assistant sees.

```bash
curl -fsSL https://raw.githubusercontent.com/FridrichMethod/awesome-skills/main/install.sh | bash
```

On macOS or Linux, run this in a terminal with Git and Python 3.11+ to open the install menu.

[Windows setup](docs/install.md#windows) | [All install options](docs/install.md) | [Read the installer](install.sh)

[![CI](https://github.com/FridrichMethod/awesome-skills/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FridrichMethod/awesome-skills/actions/workflows/ci.yml)
[![Weekly sync](https://github.com/FridrichMethod/awesome-skills/actions/workflows/sync-skills.yml/badge.svg)](https://github.com/FridrichMethod/awesome-skills/actions/workflows/sync-skills.yml)

## What are you working on?

| Task | Try these skills |
| --- | --- |
| [Inspect a protein structure](docs/catalog.md#biology) | [`pdb`](skills/pdb/SKILL.md), [`pymol`](skills/pymol/SKILL.md), [`foldseek`](skills/foldseek/SKILL.md) |
| [Evaluate a model](docs/catalog.md#machine-learning) | [`scikit-learn`](skills/scikit-learn/SKILL.md), [`shap`](skills/shap/SKILL.md), [`tensorboard`](skills/tensorboard/SKILL.md) |
| [Read papers and revise a draft](docs/catalog.md#research) | [`pubmed-database`](skills/pubmed-database/SKILL.md), [`deeppapernote`](skills/deeppapernote/SKILL.md), [`academic-humanizer`](skills/academic-humanizer/SKILL.md) |
| [Prepare a lab meeting talk](docs/catalog.md#figures-and-slides) | [`scientific-visualization`](skills/scientific-visualization/SKILL.md), [`scientific-slides`](skills/scientific-slides/SKILL.md), [`pptx`](skills/pptx/SKILL.md) |
| [Edit prose or review code](docs/catalog.md#general-tools) | [`humanizer`](skills/humanizer/SKILL.md), [`humanizer-zh`](skills/humanizer-zh/SKILL.md), [`code-review-excellence`](skills/code-review-excellence/SKILL.md) |

[Browse the full catalog](docs/catalog.md) by topic or [explore the upstream collections](docs/sources.md).

## Choose what the model sees

The installer lets you choose either client or both. Review the plan before you confirm.

- **Starter** (default) gives you eight skills to call by name. Only the search router appears automatically.
- **Curated** lets your assistant discover a selection of biology, ML, research, and general tools.
- **Workstation** adds the rest of the bundled library for manual use, keeping the same automatic selection.

## Try it

After installing Starter, open a new session and try one of these prompts.

- **Codex** `$pymol How do I color each chain in model.pdb?`
- **Claude Code** `/pymol How do I color each chain in model.pdb?`

Looking for a different tool? Ask `$awesome-skills-library` or `/awesome-skills-library` to find one by task.

[How discovery works](docs/discovery.md) | [CLI reference](docs/reference.md) | [Suggest a source](CONTRIBUTING.md#add-a-source)

Review third-party instructions before running code or sharing data.
Project tooling uses the [MIT license](LICENSE). Skills retain their [upstream licenses](docs/sources.md#licenses-and-notices).
