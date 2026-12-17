<div align="center">

# ![awesome-skills](docs/assets/awesome-skills.svg)

**Research skills for Codex and Claude Code.** Search offline and choose what the model sees.

</div>

```bash
curl -fsSL https://raw.githubusercontent.com/FridrichMethod/awesome-skills/main/install.sh | bash
```

<div align="center">

**macOS &amp; Linux** &middot; Git + Python 3.11+ &middot; [Windows](docs/install.md#windows)

[![Awesome][awesome]][list] [![Bundled skills][skills]](docs/catalog.md) [![CI][ci]][ci-runs] [![Weekly sync][sync]][sync-runs] [![Tooling license][mit]](LICENSE) [![PRs welcome][prs]](CONTRIBUTING.md)

**[Catalog](docs/catalog.md)** &nbsp;&middot;&nbsp; [Install](docs/install.md) &nbsp;&middot;&nbsp; [Discovery](docs/discovery.md) &nbsp;&middot;&nbsp; [Sources](docs/sources.md)

</div>

## What are you working on?

| Task | Try these skills |
| --- | --- |
| &#x1F9EC; [Inspect a protein structure](docs/catalog.md#biology) | [`pdb`](skills/pdb/SKILL.md), [`pymol`](skills/pymol/SKILL.md), [`foldseek`](skills/foldseek/SKILL.md) |
| &#x1F9E0; [Evaluate a model](docs/catalog.md#machine-learning) | [`scikit-learn`](skills/scikit-learn/SKILL.md), [`shap`](skills/shap/SKILL.md), [`tensorboard`](skills/tensorboard/SKILL.md) |
| &#x1F4DA; [Read papers and revise a draft](docs/catalog.md#research) | [`pubmed-database`](skills/pubmed-database/SKILL.md), [`deeppapernote`](skills/deeppapernote/SKILL.md), [`academic-humanizer`](skills/academic-humanizer/SKILL.md) |
| &#x1F4CA; [Prepare a lab meeting talk](docs/catalog.md#figures-and-slides) | [`scientific-visualization`](skills/scientific-visualization/SKILL.md), [`scientific-slides`](skills/scientific-slides/SKILL.md), [`pptx`](skills/pptx/SKILL.md) |
| &#x1F6E0; [Edit prose or review code](docs/catalog.md#general-tools) | [`humanizer`](skills/humanizer/SKILL.md), [`humanizer-zh`](skills/humanizer-zh/SKILL.md), [`code-review-excellence`](skills/code-review-excellence/SKILL.md) |

## Choose what the model sees

Run the command in a terminal, pick either client or both, and review the plan before you confirm.

- <kbd>1</kbd> **Starter** (default) gives you a search router and eight skills you can call by name.
- <kbd>2</kbd> **Curated** lets your assistant discover selected biology, ML, research, and general tools.
- <kbd>3</kbd> **Workstation** adds the rest of the library for manual use and keeps the curated tools visible.

## Try it

After installing Starter, open a new session and try one of these prompts.

- **Codex** `$pymol How do I color each chain in model.pdb?`
- **Claude Code** `/pymol How do I color each chain in model.pdb?`

> [!TIP]
> Describe a task to `$awesome-skills-library` or `/awesome-skills-library` to find a skill in the offline catalog.

---

<div align="center">

[Read the installer](install.sh) &nbsp;&middot;&nbsp; [CLI reference](docs/reference.md) &nbsp;&middot;&nbsp; [Suggest a source](CONTRIBUTING.md#add-a-source)

Review third-party instructions before running code or sharing data.

[Tooling license (MIT)](LICENSE) &nbsp;&middot;&nbsp; [Upstream licenses](docs/sources.md#licenses-and-notices)

[![GitHub stars][stars]][stargazers]

</div>

[awesome]: https://awesome.re/badge.svg
[list]: https://awesome.re
[skills]: https://img.shields.io/github/directory-file-count/FridrichMethod/awesome-skills/skills?type=dir&label=skills&color=0891b2
[ci]: https://github.com/FridrichMethod/awesome-skills/actions/workflows/ci.yml/badge.svg?branch=main
[ci-runs]: https://github.com/FridrichMethod/awesome-skills/actions/workflows/ci.yml
[sync]: https://github.com/FridrichMethod/awesome-skills/actions/workflows/sync-skills.yml/badge.svg
[sync-runs]: https://github.com/FridrichMethod/awesome-skills/actions/workflows/sync-skills.yml
[mit]: https://img.shields.io/badge/tooling-MIT-8957e5
[prs]: https://img.shields.io/badge/PRs-welcome-0e9a87
[stars]: https://img.shields.io/github/stars/FridrichMethod/awesome-skills?label=Stars&color=ca8a04&logo=github
[stargazers]: https://github.com/FridrichMethod/awesome-skills/stargazers
