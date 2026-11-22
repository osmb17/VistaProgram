"""Page-level cage pass: one cage per drawing detail across every extraction invocation.

Production, PRO v21/v22 (2026-11-08): the pole-foundation sheet has 308 words, so the
region splitter ran ``extract_bar_takeoff`` once per drawing region (6) and then a
whole-page recovery pass. Each invocation dispatched only its own structures:
  upload 211409 -> "PLAN VIEW", the unnamed section crop and "B" each refused alone;
                   the recovery pass shipped two callout-only "Detail B" reads as two
                   generic structures: 4 #6 twice, 3 + 6 #3 ties, a cut-ready 5'-6".
  upload 200834 -> the recovery pass solved the cage, but a region refusal named
                   "Detail B" withheld its rows in reconcile_withheld_cages: 0 records.
#23/#25's association never saw the reads together. These tests drive the same
functions the pipeline calls, in the same order (``_run_page`` mirrors
src/pipeline.py: per-invocation extraction, region dedup, whole-page adoption by
quality score, page-level cage pass, cross-pass reconcile).
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.engine_review import reconcile_withheld_cages, unique_items
from src.parametric_dispatcher import apply_parametric_solvers
from src.pipeline import _bar_records_quality_score, _deduplicate_bars
from src.rebar_calculator import generate_full_barlist


def _invoke(structs, collector, tag, engine_review):
    """extract_bar_takeoff's tail: (defer) -> dispatch -> refusals -> calculator -> records."""
    data = {"job_id": "t", "structures": copy.deepcopy(structs)}
    if collector is not None:
        from src.page_cage_pass import defer_cage_reads
        data = defer_cage_reads(data, collector, tag)
    ex = apply_parametric_solvers(data, None)
    for s in ex.get("structures") or []:
        if isinstance(s.get("engine_refusal"), dict):
            engine_review.append({"job_id": "t", "page_number": 1, **s["engine_refusal"]})
    if not ex.get("structures"):
        return []
    return convert_barlist_to_records(generate_full_barlist(ex), "t", 1)


def _run_page(regions, whole, page_pass=True):
    """src/pipeline.py, one page with region split + whole-page recovery."""
    engine_review, collector = [], ([] if page_pass else None)
    page_bars = []
    for i, structs in enumerate(regions):
        page_bars += _invoke(structs, collector, f"region_{i}", engine_review)
    page_bars = _deduplicate_bars(page_bars)
    rs = _bar_records_quality_score(page_bars)
    clean, total, _ = rs
    if whole is not None and (total == 0 or 2 * clean < total):
        wb = _invoke(whole, collector, "whole_page", engine_review)
        if _bar_records_quality_score(wb) > rs:
            page_bars = wb
    if page_pass and collector:
        from src.page_cage_pass import run_page_cage_pass
        page_bars, _ = run_page_cage_pass(collector, page_bars, job_id="t", page_number=1, page_map=None,
                                          engine_review=engine_review)
    bars, review = reconcile_withheld_cages(page_bars, engine_review)
    return [b.model_dump() for b in bars], unique_items(review)


def _sig(bars):
    return sorted((b["bar_size"], str(b["quantity"])) for b in bars)


# ── the v21 upload's shape (fixture text from tests/test_cage_view_identity.py) ──
def _upload_211409():
    from tests.test_cage_view_identity import _page
    s = _page()["structures"]                 # 0011, box, 0017, box, 0022, 0027, 0028
    regions = [[s[0]], [s[1]], [s[2], s[3]], [s[4]]]
    whole = [s[5], s[6]]
    return regions, whole


def test_without_the_page_pass_this_is_the_production_failure():
    bars, review = _run_page(*_upload_211409(), page_pass=False)
    assert len([it for it in review if str(it.get("plan_code") or "").startswith("CAGE")]) == 3
    sixes = [b for b in bars if b["bar_size"] == "#6"]
    assert len(sixes) == 2 and {b["structure_ref"] for b in sixes} == {"Detail B", "Detail B - Plan View"}
    assert any(b["cut_length_final"] == "5-6" for b in sixes)            # the printed 66" shipped as a cut
    # (the exact four production rows are asserted on the saved job below; this fixture's
    #  tie callouts lack the model's shape fields, so the generic rows differ in detail)


def test_page_pass_gives_one_cage_with_three_withheld_rows():
    bars, review = _run_page(*_upload_211409())
    assert [it for it in review if str(it.get("plan_code") or "").startswith("CAGE")] == []
    assert _sig(bars) == [("#3", "7"), ("#4", "2"), ("#6", "4")]
    assert {b["structure_ref"] for b in bars} == {"Detail B"}
    assert all(b.get("classic_engine_row") for b in bars), "no generic-calculator rows for the cage"
    assert all(b["cut_length_final"] in (None, "") for b in bars)
    v = next(b for b in bars if b["bar_size"] == "#6")
    assert "unverified_dimension" in v["needs_review_reason"] and '66"' in v["needs_review_reason"]


def test_a_solved_cage_is_not_withheld_by_another_pass_refusal():
    """upload 200834: a region read of Detail B refuses; the whole-page read solves it."""
    from tests.test_pole_base_partial_facts import SECTION, NOTE1
    region_b = {"structure_ref": "Detail B", "structure_label": "Light Standard Foundation (round pier)",
                "element_type": "pier", "governing_detail_ref": "Detail B", "page_number": 1, "dimensions": {},
                "rebar_callouts": [],
                "cage_params": {"archetype": "drilled_shaft_cage", "structure_label": "Detail B (cropped)",
                                "hole_diameter": {"verbatim": "24\" BASE", "authority": "UNKNOWN",
                                                  "source_ref": "different font, possible override"},
                                "side_cover": {"verbatim": "2\"", "authority": "DESIGN"},
                                "vertical_bars": [], "rings": [], "notes": [NOTE1], "cover_notes": []}}
    whole_b = {"structure_ref": "Detail B", "structure_label": "Light Standard Foundation (round pier)",
               "element_type": "pier", "governing_detail_ref": "Detail B", "page_number": 1, "dimensions": {},
               "rebar_callouts": [{"quantity": 4, "bar_size": "#6", "bar_type": "fixed_qty", "location": "verts"}],
               "cage_params": copy.deepcopy(SECTION)}
    bars, review = _run_page([[region_b]], [whole_b])
    assert [it for it in review if str(it.get("plan_code") or "").startswith("CAGE")] == []
    assert ("#6", "4") in _sig(bars) and any(b["bar_size"] == "#3" for b in bars)
    assert all(b["cut_length_final"] in (None, "") for b in bars)


def test_the_same_cage_read_by_two_passes_is_listed_once():
    from tests.test_pole_base_partial_facts import SECTION
    full = {"structure_ref": "DRILLED PIER FOOTING", "structure_label": "Drilled pier", "element_type": "pier",
            "page_number": 1, "dimensions": {}, "rebar_callouts": [],
            "cage_params": {**copy.deepcopy(SECTION), "cage_depth": {"verbatim": "5'-0\"", "authority": "DESIGN"},
                            "hole_diameter": {"verbatim": "2'-0\"", "authority": "DESIGN"}}}
    again = copy.deepcopy(full)
    again.update(structure_ref="Drilled Pier Footing (whole page)")
    # region pass yields nothing usable elsewhere, so the whole-page pass runs too
    bars, review = _run_page([[full], []], [again])
    assert _sig(bars).count(("#6", "4")) == 1, _sig(bars)


def test_two_different_cages_in_different_passes_stay_two():
    from tests.test_pole_base_partial_facts import SECTION
    a = {"structure_ref": "Detail A", "structure_label": "Pier A", "element_type": "pier", "governing_detail_ref": "Detail A",
         "page_number": 1, "dimensions": {}, "rebar_callouts": [],
         "cage_params": {**copy.deepcopy(SECTION), "cage_depth": {"verbatim": "5'-0\"", "authority": "DESIGN"},
                         "hole_diameter": {"verbatim": "2'-0\"", "authority": "DESIGN"}}}
    c = copy.deepcopy(a)
    c.update(structure_ref="Detail C", structure_label="Pier C", governing_detail_ref="Detail C")
    c["cage_params"]["vertical_bars"] = [{"bar_size": "#8", "verbatim": "(8) #8 VERT"}]
    bars, _ = _run_page([[a], []], [c])
    assert ("#6", "4") in _sig(bars) and ("#8", "8") in _sig(bars)


def test_a_page_without_cage_reads_is_unchanged():
    slab = {"structure_ref": "S1", "structure_label": "Slab", "element_type": "slab", "page_number": 1,
            "dimensions": {"length": "10-0", "width": "8-0", "thickness": "0-6"},
            "rebar_callouts": [{"bar_size": "#4", "spacing": "12in", "bar_type": "grid", "quantity": None,
                                "location": "each way", "evidence_text": "#4 @ 12\" EW"}]}
    with_pass, _ = _run_page([[slab]], None)
    without, _ = _run_page([[slab]], None, page_pass=False)
    assert _sig(with_pass) == _sig(without)


# ── the exact production reads (private; skipped when absent) ─────────────────
_ROOT = Path("/Users/osmb/VistaSteel/_private_benchmark/p0_ucsb_2026-11-08")
_JOBS = {"v21_upload_211409": _ROOT / "job_v21/CN_20261108_211409_14_Foot_Pole_Base_Detail_-_Ground_Box_Detail_1",
         "first_upload_200834": _ROOT / "job/CN_20261108_200834_14_Foot_Pole_Base_Detail_-_Ground_Box_Detail_1"}


def _saved_invocations(job: Path):
    """Group saved bar-takeoff responses by extract_bar_takeoff invocation (each starts with a page map)."""
    invs, cur = [], None
    for c in sorted(p for p in (job / "debug/calls").iterdir() if p.is_dir()):
        if "_page_map_" in c.name:
            cur = []
            invs.append(cur)
        elif cur is not None and "bar_takeoff" in c.name:
            for s in json.loads((c / "response_parsed.json").read_text()).get("structures", []):
                cur.append({**s, "page_number": 1})
    return invs[:-1], invs[-1]


@pytest.mark.parametrize("name", sorted(_JOBS))
def test_saved_production_jobs_without_the_pass_reproduce_production(name):
    if not _JOBS[name].exists():
        pytest.skip("private production job not present")
    bars, review = _run_page(*_saved_invocations(_JOBS[name]), page_pass=False)
    cage_items = [it for it in review if str(it.get("plan_code") or "").startswith("CAGE")]
    assert cage_items, "production showed refused cage candidates"
    if name.startswith("v21"):
        assert len(bars) == 4 and any(b["cut_length_final"] for b in bars)
    else:
        assert bars == []


@pytest.mark.parametrize("name", sorted(_JOBS))
def test_saved_production_jobs_give_one_cage_with_three_withheld_rows(name):
    if not _JOBS[name].exists():
        pytest.skip("private production job not present")
    bars, review = _run_page(*_saved_invocations(_JOBS[name]))
    assert [it for it in review if str(it.get("plan_code") or "").startswith("CAGE")] == []
    assert _sig(bars) == [("#3", "7"), ("#4", "2"), ("#6", "4")]
    assert len({b["structure_ref"] for b in bars}) == 1
    assert all(b["cut_length_final"] in (None, "") for b in bars)


# Written before the #3 pole-base ring lap and bottom ring were confirmed (2026-11-18): these pin the ring as
# "7 rings, lap unconfirmed". The verified rules are covered in tests/test_cage_pole_base_ring_rules.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("unconfirmed_pole_base_ring_rules")
