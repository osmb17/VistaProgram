"""PRO v54 reprocess of the pole-base sheet (2026-12-08), replayed from production's recorded calls.

Private gate: skipped when the saved job is absent (nothing private is in Git). Runs with the
production ring rules (lap + bottom ring confirmed 2026-11-18), unlike the older replay module.

Live, legend-row recovery filed "(3) #3 REBAR TIES WITHIN TOP 5\"" under the N16 ground box: the
hint ref "B" matched the b of "box" as a substring. The cage could not absorb a row naming another
detail, so the job listed 8 rings plus 3 more #3 ties (11 for 8)."""
from pathlib import Path

from tests.test_page_cage_pipeline_replay import _ROOT, _replay

_V54 = _ROOT / "job_v54"


def test_v54_reprocess_top_ties_counted_once(tmp_path, monkeypatch):
    items, rows = _replay(_V54, tmp_path, monkeypatch)
    assert sorted((r["BarSize"], r["Quantity"]) for r in rows) == [("#3", "8"), ("#4", "2"), ("#6", "4")]
    assert {r["StructureRef"] for r in rows} == {"Detail B"}
    assert not any("Ground Box" in r["StructureRef"] for r in rows)
