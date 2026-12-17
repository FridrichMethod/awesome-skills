"""Readable directory IDs and stable ownership across upstream refreshes."""

from tests.test_sync_provenance import library, origin, reload, skill


def test_incremental_sync_keeps_the_short_name_stable_and_adds_only_readable_variants(tmp_path):
    index = library(tmp_path)
    for n, expected in enumerate(("chart-io", "chart-io-demo", "chart-io-demo-2")):
        candidate = skill(tmp_path / f"input-{n}", "Chart_IO", body=str(n))
        assert index.install(candidate, "demo", origin(path=f"{n}/Chart_IO")) == (expected, "new")
    index = reload(index)
    newest = skill(tmp_path / "new", "Chart_IO", body="updated second copy")
    assert index.install(newest, "demo", origin(path="1/Chart_IO", revision="b")) == ("chart-io-demo", "updated")
    assert index.install(newest, "demo", origin(path="1/Chart_IO", revision="c")) == ("chart-io-demo", "deduplicated")
    assert index.entries["chart-io"]["origins"] == [origin(path="0/Chart_IO")]


def test_reserve_library_router_and_normalized_client_commands(tmp_path):
    index = library(tmp_path)
    for base in ("awesome_skills_library", "Claude_API", "openai_docs"):
        candidate = skill(tmp_path / "input", base, name=base)
        skill_id, action = index.install(candidate, "demo", origin(path=f"skills/{base}"))
        assert action == "new"
        assert skill_id == base.lower().replace("_", "-") + "-demo"
