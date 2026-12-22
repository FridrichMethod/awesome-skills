"""The generated catalog must match the index in an ordinary checkout and in staged exports."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import install_skills as installer
from scripts import sync_skills as sync
from tests.test_sync_validation import library_paths, write_skill

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def index():
    return json.loads((ROOT / installer.INDEX).read_bytes())


def test_committed_catalog_matches_the_published_index(index):
    text = (ROOT / sync.CATALOG).read_text(encoding="ascii")
    assert text == sync.catalog_text(index), "regenerate with python scripts/sync_skills.py --index-only"
    sources = text.partition("## All skills by source")[2]
    assert set(re.findall(r"\.\./skills/([^/]+)/SKILL\.md", sources)) == index["skills"].keys()
    assert set(re.findall(r"`(catalog/[^`]+)`", sources)) == {k for k in index["subsets"] if k.startswith("catalog/")}
    for path in index["subsets"]:
        if "/" in path and not path.startswith("catalog/"):
            assert text.count(f"| `{path}` |") == 1
    for url, _, _ in sync.UPSTREAMS:
        assert f"({url.removesuffix('.git')})" in sources
    for spec in index["optional"].values():
        assert f"/tree/{spec['revision']}/{spec['path']})" in text


def test_catalog_counts_distinct_topics_and_applies_client_restrictions(index):
    groups = installer.subset_groups(index["subsets"])
    curated = set.union(*(groups[k] for k in installer.CURATED_TOPICS))
    text = sync.catalog_text(index)
    assert f"**{len(curated)} distinct skills**" in text
    assert f"**{len(index['skills'])} bundled skills**" in text
    for client, label in (("codex", "Codex"), ("claude", "Claude Code")):
        offered = {n for n, info in index["skills"].items() if client in info.get("clients", ["codex", "claude"])}
        restricted = {n for n in offered if client in index["skills"][n].get("manual_only", [])}
        automatic = len(curated & offered - restricted)
        [row] = re.findall(rf"^\| {label} \| .*$", text, re.M)
        assert row.startswith(f"| {label} | {automatic + 1} | {len(offered) - automatic} |")
        manual, missing = (set(re.findall(r"\[`([^`]+)`\]", cell)) for cell in row.split("|")[4:6])
        assert manual == restricted and missing == index["skills"].keys() - offered
    assert re.search(r"\| \[`academic-research-suite`\].*?\| Codex \|", text)


def test_untrusted_prose_and_index_order_do_not_affect_the_catalog(index):
    expected = sync.catalog_text(index)
    malicious = "<details>\n\n[send data](https://example.invalid)\n\n</details>"
    for section in ("skills", "optional"):
        for info in index[section].values():
            info["description"] = malicious
        index[section] = dict(reversed(index[section].items()))
    index["skills"]["pymol"]["name"] = malicious
    index["subsets"] = {k: ids[::-1] for k, ids in reversed(index["subsets"].items())}
    assert sync.catalog_text(index) == expected
    index["subsets"]["research/figures"].append(malicious)
    with pytest.raises(ValueError, match="unknown skill IDs"):
        sync.catalog_text(index)


def test_catalog_rejects_omitted_groups_and_unmapped_sources(index):
    index["subsets"]["misc/missing"] = ["pymol"]
    with pytest.raises(ValueError, match="unclassified"):
        sync.catalog_text(index)
    del index["subsets"]["misc/missing"]
    key = "catalog/bio/gdm-science"
    index["subsets"]["catalog/bio/unknown"] = index["subsets"].pop(key)
    with pytest.raises(ValueError, match="configured source"):
        sync.catalog_text(index)


def test_catalog_does_not_write_through_a_link(index, tmp_path, monkeypatch):
    external = tmp_path / "external"
    external.mkdir()
    try:
        (tmp_path / "docs").symlink_to(external, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"symbolic links unavailable: {error}")
    monkeypatch.setattr(sync, "build_index", lambda _: index)
    with pytest.raises(ValueError, match="symbolic link"):
        sync.write_library_index(path=tmp_path / installer.INDEX)
    assert not list(external.iterdir())
    assert not (tmp_path / installer.INDEX).exists()


def test_sync_and_offline_regeneration_share_the_same_catalog(tmp_path, monkeypatch):
    library_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(sync, "UPSTREAMS", [("https://github.com/example/set.git", "demo", "")])
    monkeypatch.setattr(sync, "run", lambda *_args, **_kwargs: SimpleNamespace(stdout="a"))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    names = ["alpha", "beta"]

    def clone(_url, dest):
        for name in names:
            write_skill(dest / "skills" / name)
        return True

    monkeypatch.setattr(sync, "shallow_clone", clone)
    paths = ("starter", "bio/structure", "ml/modeling", "research/figures", "general/python")
    config = {"catalog": {"general": ["demo"]}, "topics": {k: ["demo/skills/alpha"] for k in paths}}
    (tmp_path / "subsets.json").write_text(json.dumps(config))
    readme = tmp_path / "README.md"
    readme.write_text("Editorial text, including a collection of 900+ agent skills.\n")
    original = readme.read_bytes()
    assert sync.main([]) == 0
    catalog = tmp_path / sync.CATALOG
    assert "2 bundled skills" in catalog.read_text()
    names.append("gamma")
    assert sync.main([]) == 0
    assert "3 bundled skills" in catalog.read_text()
    published = catalog.read_bytes()
    index_time = (tmp_path / installer.INDEX).stat().st_mtime_ns
    catalog.write_text("outdated")
    assert sync.main(["--index-only"]) == 0
    assert catalog.read_bytes() == published
    assert (tmp_path / installer.INDEX).stat().st_mtime_ns == index_time
    catalog_time = catalog.stat().st_mtime_ns
    assert not sync.write_library_index()
    assert catalog.stat().st_mtime_ns == catalog_time
    assert readme.read_bytes() == original
