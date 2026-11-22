"""Fabrication safety boundary for model-extracted cages.

Real recorded responses (tests/fixtures/g06_*): two wrong Sonnet 4.5 reads of G06 and the
correct Opus 5.5 read. A cage whose inputs are blocked or refused must produce no barlist
rows at all — the model's own arithmetic rows are withheld as evidence — and must surface
as one explicit review item. A correct read must still reproduce the G06 barlist.
"""
from __future__ import annotations

import copy
import csv
import json
import tempfile
from pathlib import Path

import pytest
from PIL import Image

from src.bar_takeoff import convert_barlist_to_records, extract_bar_takeoff
from src.export import export_all
from src.parametric_dispatcher import (ENGINE_REFUSED, INPUT_BLOCKED, _cage_input_problems,
                                       apply_parametric_solvers)
from src.rebar_calculator import generate_full_barlist

FIX = Path(__file__).parent / "fixtures"


class _Recorded:
    """Stands in for the model: answers each pipeline call with the recorded response."""
    _FILES = (("page_map", "page_map_response.json"), ("bar_takeoff", "bar_takeoff_response.json"),
              ("legend_rows", "legend_rows_response.json"))

    def __init__(self, name):
        self.d, self.calls, self._last_stop_reason = FIX / name, [], "end_turn"

    def _call(self, prompt, image, max_tokens, context=""):
        self.calls.append(context)
        for prefix, f in self._FILES:
            if context.startswith(prefix):
                return json.loads((self.d / f).read_text())
        raise AssertionError(f"unexpected model call {context!r}")

    def _write_debug_file(self, *_a, **_k):
        pass


def _run(name, tmp_path):
    """Real extract path (page map → takeoff → legend rows → dispatcher → calculator) + real exports."""
    img = tmp_path / "page.png"
    Image.new("RGB", (1240, 1754), "white").save(img)
    review = []
    bars, _ = extract_bar_takeoff([], 1, [], 1240, 1754, img, "T", extractor=_Recorded(name), engine_review=review)
    out = tmp_path / "out"
    export_all([], out, bar_records=bars, engine_review=review)
    return bars, review, out


def _csv(path):
    return list(csv.DictReader(open(path))) if path.exists() else []


# ── A. both wrong Sonnet reads: no fabrication rows, explicit review item ──────────────

@pytest.mark.parametrize("name, must_say", [
    ("g06_sonnet45", ["vertical_bars[0].bar_size '#8#4' is not a bar size",
                      "cage_depth '1'-12\"' is a malformed dimension"]),
    # (2026-11-08: "derived by arithmetic" is no longer a blocking reason — a derived
    # dimension runs UNRESOLVED and withholds the cuts built on it; this read stays
    # blocked by its two ambiguous dimensions. See tests/test_pole_base_partial_facts.py.)
    ("g06_sonnet45_crop", ["cage_depth '12-0' is ambiguous",
                           "hole_diameter '2-5' is ambiguous"]),
])
def test_wrong_sonnet_reads_produce_no_fabrication_rows(name, must_say, tmp_path):
    bars, review, out = _run(name, tmp_path)
    assert bars == []                                                   # no cage rows, no fallback rows
    assert len(review) == 1
    item = review[0]
    assert item["status"] == INPUT_BLOCKED and item["plan_code"] == "CAGE_DRILLED_PIER"
    assert item["approval_ready"] is False and item["fabrication_rows"] == 0
    for text in must_say:
        assert text in item["reason"] and any(text in p for p in item["problems"])
    if name == "g06_sonnet45_crop":
        assert any("derived by arithmetic" in p for p in item["problems"])    # still reported, as a review item
    assert item["withheld_callouts"], "the model's callouts are kept as evidence"
    assert item["cage_params"]["archetype"] == "drilled_shaft_cage"   # extracted observations kept
    # exports: nothing fabrication-ready; the review item is exported on its own
    assert not (out / "barlist.csv").exists() and not (out / "classic_barlist.json").exists()
    rows = _csv(out / "engine_review.csv")
    assert len(rows) == 1 and rows[0]["Status"] == INPUT_BLOCKED and rows[0]["FabricationRows"] == "0"
    assert json.loads((out / "audit.json").read_text())["engine_review"][0]["status"] == INPUT_BLOCKED
    assert json.loads((out / "engine_review.json").read_text())[0]["withheld_callouts"]


# ── B. the correct Opus read still reproduces the G06 barlist ──────────────────────────

def test_correct_opus_read_still_builds_the_g06_barlist(tmp_path):
    bars, review, out = _run("g06_opus55_r2", tmp_path)
    assert review == [] and not (out / "engine_review.json").exists()
    by = {b.bar_mark: b for b in bars}
    assert set(by) == {"S400", "400", "401"}
    rows = {m: b.classic_engine_row["row"] for m, b in by.items()}
    assert (rows["S400"]["qty"], rows["S400"]["length_in"]) == (18, 115.0)
    assert (rows["400"]["leg_a_in"], rows["400"]["leg_b_in"], rows["400"]["leg_c_in"]) == (115.0, 24.0, 3.0)
    assert (rows["401"]["qty"], rows["401"]["leg_b_in"]) == (2, 23.0)
    # 296.7 before 2026-11-22: 2 finishing turns each end (one more turn) + two 4 1/2" #4 hook tails
    # + 2'-0" brace legs on a spiral cage.
    assert round(sum(b.classic_engine_row["weight_lb"] for b in bars), 1) == 304.1
    assert by["S400"].classic_engine_row["dimension_authority"]["approval_ready"] is False
    assert "mill stock length" in by["400"].needs_review_reason
    assert "company_standard: brace_count" in by["401"].needs_review_reason
    cb = json.loads((out / "classic_barlist.json").read_text())
    assert len(cb["structures"][0]["bars"]) == 3
    assert {r["BarMark"] for r in _csv(out / "barlist.csv")} == {"S400", "400", "401"}


# ── the engine's own refusal is exact and withholds the cage too ───────────────────────

def _crop_struct(**overrides):
    s = copy.deepcopy(json.loads((FIX / "g06_sonnet45_crop" / "bar_takeoff_response.json").read_text())["structures"][0])
    s["cage_params"].update(overrides)
    return s


def test_classic_refusal_is_exact_and_withholds_the_model_rows():
    # Synthetic: the crop read with only its marked dimensions (10'-0", 2'-6") kept, so the
    # input checks pass and Classic itself sees the 2'-0" "pitch" (the misread Ø2'-0" OD).
    s = _crop_struct(cage_depth={"verbatim": "10'-0\"", "authority": "DESIGN", "source_ref": "section"},
                     hole_diameter={"verbatim": "2'-6\"", "authority": "DESIGN", "source_ref": "section"})
    out = apply_parametric_solvers({"job_id": "t", "structures": [s]}, None)
    st = out["structures"][0]
    er = st["engine_refusal"]
    assert er["status"] == ENGINE_REFUSED
    assert "Ring Spacing / Spiral Pitch (in): 24.0 > max 18.0" in er["reason"]
    assert st["rebar_callouts"] == [] and len(er["withheld_callouts"]) == 2
    assert st["cage_params_extraction"]["solver_refused"] == er["reason"]
    assert convert_barlist_to_records(generate_full_barlist(copy.deepcopy(out)), "t", 1) == []


# ── C. unrelated structures keep working ───────────────────────────────────────────────

def test_unrelated_structure_on_the_same_page_still_produces_bars():
    wall = {"structure_ref": "W1", "structure_label": "Retaining wall stem", "element_type": "wall",
            "dimensions": {"length": "10-0", "height": "4-0", "thickness": "8"},
            "rebar_callouts": [{"bar_size": "#5", "quantity": 6, "bar_type": "fixed_qty", "bar_marks": ["W1"],
                                "location": "horizontal each face", "shape_type": "straight", "dim_b": "9-8",
                                "evidence_text": "(6) #5 HORIZ EF"}]}
    cage = copy.deepcopy(json.loads((FIX / "g06_sonnet45" / "bar_takeoff_response.json").read_text())["structures"][0])
    out = apply_parametric_solvers({"job_id": "t", "structures": [cage, copy.deepcopy(wall)]}, None)
    assert out["structures"][0]["engine_refusal"]["status"] == INPUT_BLOCKED
    recs = convert_barlist_to_records(generate_full_barlist(copy.deepcopy(out)), "t", 1)
    assert recs and all(r.structure_ref == "W1" for r in recs)
    alone = apply_parametric_solvers({"job_id": "t", "structures": [copy.deepcopy(wall)]}, None)
    base = convert_barlist_to_records(generate_full_barlist(copy.deepcopy(alone)), "t", 1)
    key = lambda r: (r.bar_mark, r.bar_size, r.quantity, r.cut_length_final)
    assert [key(r) for r in recs] == [key(r) for r in base]


# ── individual input checks: flag/block, never rewrite; valid values pass ──────────────

def _dims(**kw):
    return {"ring_spacing_in": kw.get("pitch"), "hole_diameter_ft": kw.get("hole_ft")}


@pytest.mark.parametrize("params, dims, expect", [
    ({"vertical_bars": [{"bar_size": "#8#4"}]}, {}, "is not a bar size"),
    ({"rings": [{"bar_size": "#2"}]}, {}, "is not a bar size"),
    ({"cage_depth": {"verbatim": "1'-12\"", "authority": "DESIGN"}}, {}, "malformed"),
    ({"cage_depth": {"verbatim": "12-0", "authority": "DESIGN"}}, {}, "ambiguous"),
    ({"cage_depth": {"verbatim": "10'-0\"", "authority": "MARKUP",
                     "candidates": [{"verbatim": "9-6", "authority": "UNKNOWN"}]}}, {}, "candidates[0] '9-6' is ambiguous"),
    ({"ring_od": "2'-0\""}, _dims(pitch=24.0), "equals the spiral OD"),
    ({}, _dims(pitch=30.0, hole_ft=2.5), "equals the hole diameter"),
])
def test_unsafe_inputs_are_blocked(params, dims, expect):
    problems = _cage_input_problems(params, dims)
    assert any(expect in p for p in problems), problems


def test_derived_dimension_is_unverified_not_blocked():
    """2026-11-08: a DESIGN value the reader derived by arithmetic is an unverified
    DIMENSION, not an untrustworthy read. It no longer withholds the whole cage;
    it runs UNRESOLVED and the contract withholds the cuts built on it."""
    from src.parametric_dispatcher import _cage_unverified_dimensions
    params = {"cage_depth": {"verbatim": "12'-0\"", "authority": "DESIGN", "source_ref": "1'-0\" + 10'-0\" + 1'-0\""}}
    assert _cage_input_problems(params, {}) == []
    found = _cage_unverified_dimensions(params, "CAGE_DRILLED_PIER")
    assert [k for k, _ in found] == ["cage_depth_ft"] and "derived by arithmetic" in found[0][1]


def test_valid_and_non_design_inputs_pass_unchanged():
    opus = json.loads((FIX / "g06_opus55_r2" / "bar_takeoff_response.json").read_text())["structures"][0]["cage_params"]
    before = copy.deepcopy(opus)
    assert _cage_input_problems(opus, {"ring_spacing_in": 3.0, "hole_diameter_ft": 2.5}) == []
    assert opus == before                                                   # nothing rewritten
    derived = {"cage_depth": {"verbatim": "10'-0\"", "authority": "INFERRED", "source_ref": "11'-0\" - 1'-0\" = 10'-0\""},
               "side_cover": "3\" CLR", "top_clear": {"verbatim": "2\" CLEAR", "authority": "DESIGN", "source_ref": "section"}}
    assert _cage_input_problems(derived, {"ring_spacing_in": 3.0, "hole_diameter_ft": 2.5}) == []
