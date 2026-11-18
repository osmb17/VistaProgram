"""Two label-routed reads of ONE cage detail (a plan view and a section, both "Detail B",
neither with cage_params) are one cage, not two.

Integration review 2026-11-12 (GPT-5.1, UCSB pole base r3, recorded): once #34 accepted
"NO.6", both reads got their own schema extraction (params_drilled_shaft_cage) and were
solved separately: two cages, duplicate families, and the plan-view cage released 4 #6 at
3'-6" (depth 4'-0" read as the whole height, shop-default clears) while the section-view
cage withheld the same bars. The page-level cage pass, which associates views of a detail,
never saw them because they had no cage_params when the reads were collected.

Fix (src/parametric_dispatcher.prefetch_cage_params): the same extraction, under the same
conditions, runs before the reads are collected; the reads then reach the page-level pass
as cage_params reads and are solved once.
"""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

from src.page_cage_pass import defer_cage_reads, run_page_cage_pass
from src.parametric_dispatcher import prefetch_cage_params


def _params(depth, view):
    return {"structure_label": "Light Standard Foundation", "cage_depth": {"verbatim": depth, "authority": "DESIGN",
                                                                           "source_ref": view},
            "hole_diameter": {"verbatim": "24\" BASE", "authority": "DESIGN", "source_ref": view},
            "vertical_bars": [{"bar_size": "#6", "spacing": None, "verbatim": "4-NO.6 BARS AT QUARTER POINTS",
                               "evidence_view": view}],
            "rings": [{"bar_size": "#3", "spacing": "12in", "verbatim": "#3 REBAR TIES AT 12\" O.C. TYPICAL",
                       "evidence_view": view}],
            "notes": [], "cover_notes": []}


def _read(label):
    return {"structure_label": label, "structure_ref": "Detail B", "element_type": "pier",
            "dimensions": {}, "rebar_callouts": []}


def _two_views(plan_depth, section_depth):
    calls = []

    def extractor(struct, archetype):
        calls.append(archetype)
        plan = "Plan" in struct["structure_label"]
        return {"params": _params(plan_depth if plan else section_depth, "plan" if plan else "section")}

    collector = []
    for inv, label in (("region_1", "Drilled pier footing - Plan View"),
                       ("region_2", "Drilled pier footing - Section/Elevation")):
        rest = defer_cage_reads(prefetch_cage_params({"structures": [_read(label)]}, None, extractor), collector, inv)
        assert rest["structures"] == []                         # the read went to the page-level pass
    assert calls == ["drilled_shaft_cage", "drilled_shaft_cage"]  # the same two extractions as before
    review = []
    bars, summary = run_page_cage_pass(collector, [], job_id="t", page_number=1, page_map=None, engine_review=review)
    return bars, summary, review


def test_two_label_routed_views_of_one_detail_solve_as_one_cage():
    bars, summary, _ = _two_views("5'-0\"", "5'-0\"")
    assert summary["cages"] == 1
    sizes = [b.bar_size for b in bars if b.classic_engine_row and b.quantity]
    assert sizes.count("#6") == 1 and sizes.count("#3") == 1      # one vertical family, one tie family


def test_two_views_that_disagree_are_one_refused_cage_not_two_cages():
    bars, summary, review = _two_views("4'-0\"", "5'-0\"")
    assert summary["cages"] == 0 and summary["refused"] == 1        # one physical cage, refused once
    assert not [b for b in bars if b.cut_length_final]
    assert len([it for it in review if str(it.get("plan_code") or "").startswith("CAGE")]) == 1


def test_a_read_the_dispatcher_would_not_extract_is_untouched():
    def extractor(struct, archetype):
        raise AssertionError("no extraction for a read the dispatcher would not send to the extractor")
    slab = {"structure_label": "Slab on grade", "dimensions": {}, "rebar_callouts": []}
    no_label = {"structure_label": "Light Standard Foundation", "dimensions": {}, "rebar_callouts": []}
    planned = {"structure_label": "Drilled pier footing", "dimensions": {}, "rebar_callouts": [],
               "caltrans_params": {"plan_code": "D89A", "L_ft": 8}}
    has_params = {"structure_label": "Drilled pier footing", "dimensions": {}, "rebar_callouts": [],
                  "cage_params": _params("5'-0\"", "section")}
    structs = [copy.deepcopy(x) for x in (slab, no_label, planned, has_params)]
    out = prefetch_cage_params({"structures": structs}, None, extractor)
    assert [s.get("cage_params_source") for s in out["structures"]] == [None, None, None, None]


_GPT_R3 = Path("/Users/osmb/VistaSteel/_private_benchmark/provider_pilot_2026-11-11/pilot/runs/"
               "openai-gpt-5.1/UCSB_pole_base/r3")
_PDF_DIR = Path("/Users/osmb/VistaSteel/_private_benchmark/provider_pilot_2026-11-11/inputs/UCSB_pole_base")


def test_recorded_gpt_r3_pole_base_gives_one_cage_and_no_cut(tmp_path, monkeypatch):
    if not (_GPT_R3 / "debug" / "calls").is_dir() or not any(_PDF_DIR.glob("*.pdf")):
        pytest.skip("private pilot recording not present")
    spec = importlib.util.spec_from_file_location("_r", Path(__file__).parent / "test_page_cage_pipeline_replay.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    pdf = next(_PDF_DIR.glob("*.pdf"))
    job = tmp_path / "job"
    (job / "debug").mkdir(parents=True)
    (job / pdf.name).write_bytes(pdf.read_bytes())
    (job / "debug" / "calls").symlink_to(_GPT_R3 / "debug" / "calls")
    _, rows = mod._replay(job, tmp_path, monkeypatch)
    cb = json.loads((tmp_path / "out" / "classic_barlist.json").read_text())
    refs = [s["structure_ref"] for s in cb["structures"]]
    assert len(refs) == len(set(refs)), refs                     # one cage per detail
    sizes = [r["BarSize"] for r in rows]
    assert sizes.count("#6") <= 1, rows                           # no duplicate vertical family
    assert not [r for r in rows if r["CutLengthFinal"]], [(r["BarSize"], r["CutLengthFinal"]) for r in rows]


# Written before the rack-brace practice was confirmed (2026-11-18): these pin the brace row as a withheld
# shop default. The verified rule is covered in tests/test_cage_verified_brace_rule.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("unconfirmed_brace_rule")
