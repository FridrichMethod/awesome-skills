# Sources and licenses

To trace a bundled skill, find its ID in [the catalog](catalog.md#all-skills-by-source)
and look it up in [library_sources.json](../library_sources.json). Each entry
records the packaged content digest and the upstream repository, directory
and revision. From a checkout, you can also inspect the origin with
`./install.sh --list --search pymol`.

## Bundled sources

Each source key below maps to a repository in
[the sync script](../scripts/sync_skills.py). Browse a collection by its
`catalog/GROUP/KEY` path, for example
`./install.sh --list --subset catalog/bio/gdm-science`.
A source can contribute to several [curated topics](../subsets.json).
We favor guides with a clear task, practical requirements and little
overlap. If sources offer different implementations under the same name,
the catalog can list both. The curated topics select one.

### Biology (`bio`)

| Key | Upstream | Coverage |
| --- | --- | --- |
| `kdense-sci` | [K-Dense-AI/scientific-agent-skills](https://github.com/K-Dense-AI/scientific-agent-skills) | Scientific Python, biology, chemistry and statistics |
| `adaptyv-protein` | [adaptyvbio/protein-design-skills](https://github.com/adaptyvbio/protein-design-skills) | Protein data, structures and modeling |
| `gdm-science` | [google-deepmind/science-skills](https://github.com/google-deepmind/science-skills) | Scientific databases, genomics, literature search and PyMOL |

### Machine learning (`ml`)

| Key | Upstream | Coverage |
| --- | --- | --- |
| `orchestra` | [Orchestra-Research/AI-Research-SKILLs](https://github.com/Orchestra-Research/AI-Research-SKILLs) | Selected PyTorch FSDP2, PEFT and TensorBoard guides |

### Research (`research`)

| Key | Upstream | Coverage |
| --- | --- | --- |
| `kdense-writer` | [K-Dense-AI/claude-scientific-writer](https://github.com/K-Dense-AI/claude-scientific-writer) | Writing, citations and posters |
| `lishix-paper` | [lishix520/academic-paper-skills](https://github.com/lishix520/academic-paper-skills) | Paper planning and drafting |
| `imbad-academic` | [Imbad0202/academic-research-skills](https://github.com/Imbad0202/academic-research-skills) | Manuscript workflows and review |
| `academic-humanizer` | [AIScientists-Dev/academic-humanizer](https://github.com/AIScientists-Dev/academic-humanizer) | Editing academic prose and proposals |
| `nature-skills` | [Yuan1z0825/nature-skills](https://github.com/Yuan1z0825/nature-skills) | Manuscripts, figures, citations and reviewer responses |
| `journalism` | [jamditis/claude-skills-journalism](https://github.com/jamditis/claude-skills-journalism) | Joe Amditis's reporting, verification and writing tools |
| `anthropic-research` | [anthropics/knowledge-work-plugins](https://github.com/anthropics/knowledge-work-plugins) | Scientific problem selection |
| `paper-writing` | [Master-cai/Research-Paper-Writing-Skills](https://github.com/Master-cai/Research-Paper-Writing-Skills) | ML manuscript structure and evidence checks |
| `scipilot` | [Haojae/scipilot-figure-skill](https://github.com/Haojae/scipilot-figure-skill) | Scientific figures and layout checks |
| `deeppapernote` | [917Dhj/DeepPaperNote](https://github.com/917Dhj/DeepPaperNote) | Full-text reading notes |

### General tools (`general`)

| Key | Upstream | Coverage |
| --- | --- | --- |
| `wshobson-agents` | [wshobson/agents](https://github.com/wshobson/agents) | Software engineering and automation |
| `anthropics-plugins` | [anthropics/claude-plugins-official](https://github.com/anthropics/claude-plugins-official) | Claude Code plugin skills |
| `anthropics-skills` | [anthropics/skills](https://github.com/anthropics/skills) | Documents, design and development |
| `karpathy-skills` | [multica-ai/andrej-karpathy-skills](https://github.com/multica-ai/andrej-karpathy-skills) | Coding guidelines inspired by [Andrej Karpathy](https://karpathy.ai/) |
| `obra-superpowers` | [obra/superpowers](https://github.com/obra/superpowers) | Jesse Vincent's testing, planning and review workflows |
| `ecc` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | Affaan Mustafa's data throughput guide |
| `humanizer` | [blader/humanizer](https://github.com/blader/humanizer) | English prose editing |
| `humanizer-zh` | [op7418/Humanizer-zh](https://github.com/op7418/Humanizer-zh) | Chinese prose editing |
| `drawio` | [Agents365-ai/drawio-skill](https://github.com/Agents365-ai/drawio-skill) | Editable draw.io diagrams, Codex only |
| `frontend-slides` | [zarazhangrui/frontend-slides](https://github.com/zarazhangrui/frontend-slides) | HTML presentations and PDF export |

Thanks to the contributors to each project and to Anthropic's Claude Code
team for the `SKILL.md` format. Credit the original authors when sharing
their work.

## Optional downloads

These packages stay upstream until you [choose an add-on](install.md#optional-downloads).
[optional_skills.json](../optional_skills.json) pins the Git commit and
subtree, lists requirements and records any extra notice files. The
installer verifies the selected files against those pins.

| ID | Upstream | Recorded license and notices |
| --- | --- | --- |
| `academic-research-suite` | [Imbad0202/academic-research-skills-codex](https://github.com/Imbad0202/academic-research-skills-codex) | CC-BY-NC-4.0. Codex only, noncommercial use. See the repository's `LICENSE`. |
| `archify` | [tt-a1i/archify](https://github.com/tt-a1i/archify) | Apache-2.0. Check `LICENSE-MIT`, `NOTICE` and `THIRD_PARTY_NOTICES.md` for component terms. |
| `officecli-pptx` | [iOfficeAI/OfficeCLI](https://github.com/iOfficeAI/OfficeCLI) | Apache-2.0. The installer includes the pinned root notices as `UPSTREAM-LICENSE` and `UPSTREAM-NOTICE`. |
| `ppt-master` | [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master) | MIT. See `LICENSE` in the package. |

## Licenses and notices

The [MIT license](../LICENSE) covers this project's curation, scripts and
workflows. Each skill retains its upstream terms. Before reusing a skill,
check its `LICENSE`, `NOTICE`, README and inline notices, including those in
supporting directories. If the package omits a license file, check
[the third-party notices](../THIRD_PARTY_NOTICES.md) and the upstream
repository at the revision recorded for that skill.

- The Orchestra and ECC selections include copies of the projects' MIT
  notices. See [PEFT](../skills/peft/LICENSE) and
  [Data Throughput Accelerator](../skills/data-throughput-accelerator/LICENSE).
- The `imbad-academic` skills are Copyright (c) 2026 Cheng-I Wu under
  [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/), for
  noncommercial use only. Their packages omit the
  [upstream license](https://github.com/Imbad0202/academic-research-skills/blob/main/LICENSE).
- The draw.io skill uses the source-available
  [MITNC-1.0 license](../skills/drawio-skill/LICENSE), which grants no rights
  to Anthropic or its products. The installer offers it in Codex only. Its
  shape index has its own [attribution](../skills/drawio-skill/data/SHAPE-INDEX-NOTICE.md)
  and [Apache license](../skills/drawio-skill/data/LICENSE-APACHE-2.0.txt).
- The paper writing package [links to the source](../skills/research-paper-writing/references/does-my-writing-flow-source.md)
  in place of a third-party PDF excerpt.
- The [Nature figure skill](../skills/nature-figure/SKILL.md) omits its
  [figures4papers](https://github.com/ChenLiu-1996/figures4papers) examples,
  whose bundled notice grants no right to redistribute them. Some links in the
  skill still name these local files.
- Anthropic provides separate license files for
  [DOCX](../skills/docx/LICENSE.txt), [PDF](../skills/pdf/LICENSE.txt),
  [PPTX](../skills/pptx/LICENSE.txt), [XLSX](../skills/xlsx/LICENSE.txt) and
  [Scientific Problem Selection](../skills/scientific-problem-selection/LICENSE.txt).

## Weekly sync

The [workflow](../.github/workflows/sync-skills.yml) runs Sundays at 03:00 UTC.
Each run checks all configured repositories before applying updates. It
filters out files over 40 MiB, Git LFS content and selected datasets, normalizes
frontmatter, and checks that both clients can install and hide the skills.

Skill content, including scripts, follows upstream without a manual review.
The Orchestra and ECC imports accept only approved Markdown paths. Humanizer,
Humanizer-zh, Research Paper Writing, SciPilot, draw.io, DeepPaperNote,
Frontend Slides and Scientific Problem Selection each come from one exact
path. For all of these, the sync checks that the license terms match the
approved text. A new copyright year or holder passes. New terms, or a moved
draw.io attribution or paper excerpt, need a maintainer's review.

A failed clone, missing required path, empty selection, rejected package or
digest mismatch blocks publication. Unchanged packages keep their recorded
source revision. The workflow tests the staged library, provenance, index
and generated catalog before pushing a change. A clean run adds no commit.

These checks cover packaging. Review unfamiliar instructions and scripts
before running them or sharing data. See [Security](../SECURITY.md) and
[how to propose a source](../CONTRIBUTING.md#add-a-source).
