"""Check the actual variants that a topic installs, including shared skills."""

from pathlib import Path

from scripts import install_skills as installer
from scripts import sync_skills

ROOT = Path(__file__).resolve().parents[1]


def test_catalog_uses_only_sources_in_the_sync():
    sources = installer.read_json(ROOT / installer.PROVENANCE, {})
    upstreams = {url for url, _, _ in sync_skills.UPSTREAMS}
    for skill_id, entry in sources.items():
        assert entry["origins"], skill_id
        assert all(origin["repository"] in upstreams for origin in entry["origins"]), skill_id


def test_starter_and_specialized_topics():
    index = installer.read_json(ROOT / installer.INDEX, {})
    groups = installer.subset_groups(index["subsets"])
    assert groups["starter"] == {
        "biopython",
        "matplotlib",
        "pdb",
        "polars",
        "pymol",
        "scikit-learn",
        "uniprot",
        "uv",
    }
    additions = {
        "bio/structure": {"alphafold-database-fetch-and-analyze", "biopython", "foldseek", "pymol", "uv"},
        "bio/sequence": {
            "credentials",
            "interpro-database",
            "protein-sequence-msa",
            "protein-sequence-similarity-search",
            "scikit-bio",
            "uv",
        },
        "bio/dynamics": {"biopython", "molecular-dynamics"},
        "bio/models": {"alphafold", "boltz", "esm", "ipsae", "protein-qc"},
        "bio/chemistry": {"molfeat", "rdkit"},
        "bio/assays": {"experimental-design", "flowkit", "statistical-analysis"},
        "bio/omics": {"bulk-rnaseq", "ensembl-database", "uv"},
        "ml/training": {"get-available-resources"},
        "ml/modeling": {"pymoo"},
        "ml/evaluation": {"scikit-learn"},
        "research/literature": {
            "credentials",
            "literature-search-europepmc",
            "literature-review",
            "pubmed-database",
            "uv",
        },
        "research/writing": {"venue-templates"},
        "research/figures": {"matplotlib", "scientific-visualization", "seaborn"},
        "general/data": {"exploratory-data-analysis"},
        "general/python": {"python-resilience", "python-resource-management"},
    }
    for topic, ids in additions.items():
        assert ids <= groups[topic]


def test_research_topics_select_current_upstream_variants():
    index = installer.read_json(ROOT / installer.INDEX, {})
    sources = installer.read_json(ROOT / installer.PROVENANCE, {})
    groups = installer.subset_groups(index["subsets"])
    expected = {
        "scientific-problem-selection": ("anthropics/knowledge-work-plugins", ["research/ideation"]),
        "deeppapernote": ("917Dhj/DeepPaperNote", ["research/reading"]),
        "research-paper-writing": ("Master-cai/Research-Paper-Writing-Skills", ["research/writing"]),
        "academic-humanizer": ("AIScientists-Dev/academic-humanizer", ["research/editing", "research/writing"]),
        "peer-review": ("K-Dense-AI/scientific-agent-skills", ["research/review"]),
        "scipilot-figure-skill": ("Haojae/scipilot-figure-skill", ["research/figures"]),
        "drawio-skill": ("Agents365-ai/drawio-skill", ["research/schematics", "general/diagrams"]),
        "literature-review": ("K-Dense-AI/scientific-agent-skills", ["research/literature"]),
        "pubmed-database": ("google-deepmind/science-skills", ["research/literature"]),
        "scientific-schematics": ("K-Dense-AI/scientific-agent-skills", ["research/schematics"]),
        "scientific-slides": ("K-Dense-AI/scientific-agent-skills", ["research/presentations"]),
        "pptx": ("anthropics/skills", ["research/presentations", "general/presentations"]),
        "pptx-posters": ("K-Dense-AI/scientific-agent-skills", ["research/posters"]),
        "humanizer": ("blader/humanizer", ["general/editing"]),
        "humanizer-zh": ("op7418/Humanizer-zh", ["general/editing"]),
        "frontend-slides": ("zarazhangrui/frontend-slides", ["general/presentations"]),
    }
    for name, (repo, topics) in expected.items():
        ids = {i for i, skill in index["skills"].items() if skill["name"] == name}
        selected = ids.intersection(*(groups[topic] for topic in topics))
        assert selected == {name}, (name, topics, selected)
        assert name not in groups["starter"]
        assert any(
            o.get("current") and o.get("repository") == f"https://github.com/{repo}.git"
            for o in sources[name]["origins"]
        ), name
