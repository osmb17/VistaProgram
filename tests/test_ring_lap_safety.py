"""
Ring-lap safety (Cage Task 1, 2026-11-06).

A lapped ring is cut at pi x OD + lap. Before this change the vendored Classic
engine always added its 3'-0" drilled-shaft lap and PRO shipped the result as
cut-ready. On a small pole-base cage that is most of the ring: UCSB 14ft pole
base, #3 tie on an 18" OD -> 7'-8 1/2" with a 36" lap; Dane quoted the job with
a 1'-0" lap (5'-8 1/2"), i.e. ~2' of #3 over-cut on every tie.

Rule now (src/ring_lap.py):
  * lap stated on the drawing                 -> OBSERVED, used, cut-ready
  * no lap, a VERIFIED shop rule covers it    -> COMPANY_STANDARD + rule_id, cut-ready
  * otherwise                                 -> UNRESOLVED: the engine's number is
    kept only as a provisional estimate and the cut length is withheld
There is no universal default: the verified-rule registry starts empty.

UCSB facts below are drawing facts already used in tests/test_ucsb_pole_base.py
(24" round base, 4'-0" deep + 12" above grade, 4-#6, (3) #3 within top 5", #3 @12").
No model calls; no private drawing is read.
"""
from __future__ import annotations

import copy
import csv
import io
import re
import json
import tempfile
from pathlib import Path

import pytest

from src import ring_lap as RL
from src.bar_takeoff import convert_barlist_to_records
from src.cage_engine import build_contract, classic_payload, run_classic_engine, solve_circular_cage
from src.parametric_dispatcher import apply_parametric_solvers, _cage_params_to_dims
from src.rebar_calculator import generate_full_barlist
from src.rect_cage_engine import solve_rectangular_cage

FIX = Path(__file__).parent / "fixtures"
TOKEN = RL.RING_LAP_TOKEN
CUTS = ("cut_length", "cut_length_final", "fabricator_cut_length", "estimated_cut_length", "cut_length_raw", "length")
# An estimate may be shown only when it is labelled not for fabrication: PR #9's
# policy stores the labelled estimate in the estimate field, main leaves it blank.
# Either is safe; a value in any fabrication field never is.
NOT_FOR_FAB = "NOT FOR FABRICATION"


def _estimate_is_labelled_or_blank(value, *label_texts):
    return value in (None, "") or any(NOT_FOR_FAB in str(t or "").upper() for t in label_texts)

UCSB = dict(cage_depth_ft=5.0, hole_diameter_ft=2.0, vert_bar_size="#6", vert_count=4, ring_bar_size="#3",
            cover_in=3.0, ring_schedule="3@1.66667, bal@12", top_clear_in=3.0, bot_clear_in=3.0)
CAGE_6FT = dict(cage_depth_ft=6.0, hole_diameter_ft=3.0, vert_bar_size="#5", vert_count=5, ring_bar_size="#5",
                cover_in=3.0, ring_schedule="3@3, bal@12", top_clear_in=3.0, bot_clear_in=3.0)


def _by_rule(dims):
    return {c["classic_engine_row"]["row"]["source_rule"]: c for c in solve_circular_cage(copy.deepcopy(dims))}


def _ring(dims):
    return _by_rule(dims)["rule_cage_hoops_standard"]


def _records_from_struct(dims, label="Light pole base (round pier)"):
    struct = {"structure_label": label, "structure_ref": "P", "page_number": 1,
              "caltrans_params": {"plan_code": "CAGE_DRILLED_PIER", **dims}, "dimensions": {}, "rebar_callouts": []}
    out = apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "t", 1)]


def _routed_xerox(**cage_params_over):
    e = json.loads((FIX / "cage_xerox_1027" / "routed_bar_takeoff_response.json").read_text())
    e["structures"][0]["cage_params"].update(cage_params_over)
    out = apply_parametric_solvers(e, None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "T", 1)]


# ── 1. UCSB small ring ─────────────────────────────────────────────────────────

def test_ucsb_ring_with_unconfirmed_lap_is_withheld_with_a_provisional_estimate():
    ring = _ring(UCSB)
    p = ring["classic_engine_row"]
    w = p["fabrication_withheld"]
    assert w and w["token"] == TOKEN and w["field"] == "ring_lap_in"
    # the estimate is shown, labelled, and is the engine's own number
    assert round(w["provisional_length_in"], 2) == 92.55 and w["placeholder_lap_in"] == 36.0
    assert "provisional 7'-8 1/2\"" in w["why"] and "not for fabrication" in w["why"]
    assert p["provenance"]["ring_lap_in"]["class"] == "UNRESOLVED"
    assert ring["quantity"] == 7 and ring["bar_size"] == "#3"          # quantity unchanged


def test_ucsb_records_carry_no_cut_length_for_the_ring_and_keep_the_verticals():
    recs = {r["bar_size"]: r for r in _records_from_struct(UCSB)}
    ring, vert = recs["#3"], recs["#6"]
    for k in CUTS:
        if k == "estimated_cut_length":
            assert _estimate_is_labelled_or_blank(ring[k], ring.get("estimate_note"), ring["needs_review_reason"]), k
        else:
            assert ring[k] in (None, ""), k
    assert ring["needs_review"] and TOKEN in ring["needs_review_reason"]
    assert (ring["quantity"], ring["bar_shape"]) in (("7", "ring"), (7, "ring"))
    assert vert["cut_length"] == "4-6" and TOKEN not in (vert["needs_review_reason"] or "")


def test_ucsb_with_a_stated_lap_cuts_at_that_lap():
    ring = _ring({**UCSB, "ring_lap_in": 12.0, "_provenance": {"ring_lap_in": "OBSERVED"}})
    p = ring["classic_engine_row"]
    assert p["fabrication_withheld"] is None
    assert p["row"]["leg_k_in"] == 12.0 and round(p["row"]["length_in"], 2) == 68.55     # 5'-8 1/2"
    assert ring["quantity"] == 7


def test_ucsb_read_with_a_printed_lap_note_goes_through_the_bridge():
    """The model read is the Xerox/Oct-27 routed read (a 24" light-pole pier, #3
    hooked ties); a printed "LAP 12\"" note (synthetic) is read as OBSERVED."""
    recs = {r["bar_mark"]: r for r in _routed_xerox(lap='12"')}
    ring = recs["300"]
    prov = ring["classic_engine_row"]["provenance"]["ring_lap_in"]
    assert prov["class"] == "OBSERVED" and prov["value"] == 12.0 and "12" in prov["evidence"]
    assert ring["cut_length"] and ring["classic_engine_row"]["fabrication_withheld"] is None


# ── 2. ordinary circular rings ─────────────────────────────────────────────────

def test_printed_three_foot_lap_is_preserved_exactly():
    """3 ft x 6 ft cage: the sheet prints "3ft minimum Lap". The cut and the
    count stay exactly as before this change (8 #5 rings, pi x 30 + 36)."""
    params = {"rings": [{"bar_size": "#5", "verbatim": "Hoops placed every 12inches"}],
              "notes": ["3ft minimum Lap"]}
    from src.param_solver_bridge import _cage_extras
    extras = _cage_extras(params)
    dims = {**CAGE_6FT, "_ring_lap_reading": extras["_ring_lap_reading"]}
    ring = _ring(dims)
    p = ring["classic_engine_row"]
    assert p["provenance"]["ring_lap_in"]["class"] == "OBSERVED"
    assert p["fabrication_withheld"] is None and ring["quantity"] == 8
    assert round(p["row"]["length_in"], 2) == 130.25 and p["row"]["leg_k_in"] == 36.0


def test_ordinary_ring_without_a_lap_keeps_its_count_but_not_its_cut():
    ring = _ring(CAGE_6FT)
    assert ring["quantity"] == 8
    assert ring["classic_engine_row"]["fabrication_withheld"]["token"] == TOKEN


def test_hooked_t13_ring_without_a_lap_is_withheld():
    ring = _ring({**UCSB, "transverse_type": "T13 Rings"})
    assert ring["classic_engine_row"]["row"]["bend_type"] == "T13"
    assert ring["classic_engine_row"]["fabrication_withheld"]["token"] == TOKEN


def test_spiral_is_untouched():
    g06 = dict(cage_depth_ft=10, hole_diameter_ft=2.5, vert_bar_size="#4", vert_count=18, top_clear_in=2,
               bot_clear_in=3, cover_in=3, transverse_type="Spiral", ring_bar_size="#4", ring_spacing_in=3,
               spiral_end_turns=1.5, top_zone_len_in=0)
    spiral = _ring(g06)
    p = spiral["classic_engine_row"]
    assert p["row"]["shape"] == "SPI" and p["fabrication_withheld"] is None
    assert "ring_lap_in" not in p["provenance"] and "ring_lap_in" not in p["inputs"]


# ── 3. rectangular ties ────────────────────────────────────────────────────────

def test_rectangular_closed_ties_have_no_lap_and_are_not_withheld_for_one():
    """G07 square cage: closed ties close with hook ears (2(A+B) + 2 ears), not a
    lap. The ring-lap rule must not touch them."""
    params = {"archetype": "rectangular_cage", **json.loads((FIX / "g07_opus55" / "params_rectangular_cage.json").read_text())}
    dims, plan, _ = _cage_params_to_dims(copy.deepcopy(params))
    ties = next(c for c in solve_rectangular_cage(dims) if c["classic_engine_row"]["row"]["shape"] == "Rect")
    p = ties["classic_engine_row"]
    assert (p["fabrication_withheld"] or {}).get("token") != TOKEN
    assert "ring_lap_in" not in p["provenance"] and p["row"]["length_in"] == 104.0
    assert TOKEN not in " ".join(p["review_reasons"])


def test_generic_rectangular_cage_hoop_is_unchanged():
    """A generic-lane rectangular hoop in a column adds no default lap, so the
    ring-lap rule does not apply to it."""
    from src import rebar_calculator as RC
    c = {"bar_size": "#4", "location": "column ties", "spacing_direction": "vertical", "bar_type": "fixed_qty",
         "quantity": 6, "shape_type": "rectangular_hoop", "evidence_text": "#4 TIES @ 12\" O.C.", "notes": ""}
    entry = RC.generate_bar_list_entry("C1", "Column C1", {"length": "1-6", "width": "1-6", "thickness": "8-0"}, c)
    for bar in entry["bars"]:
        assert TOKEN not in (bar.get("evidence_review_tokens") or [])


# ── 4. unknown / unsafe laps ───────────────────────────────────────────────────

def test_no_universal_default_exists():
    assert RL.VERIFIED_SHOP_LAP_RULES == ()
    r = RL.resolve_ring_lap([], "#3", 18.0)
    assert r["class"] == "UNRESOLVED" and r["lap_in"] is None


@pytest.mark.parametrize("reading, why", [
    ({"stated": [], "unvalued": ["LAP SPLICE PER DETAIL 5"]}, "gives no usable length"),
    ({"stated": [[12.0, 'LAP 12"'], [18.0, 'LAP 18"']], "unvalued": []}, "different ring laps"),
])
def test_unusable_or_conflicting_lap_is_unresolved(reading, why):
    ring = _ring({**UCSB, "_ring_lap_reading": reading})
    p = ring["classic_engine_row"]
    assert p["fabrication_withheld"]["token"] == TOKEN
    assert why in " ".join(a["why"] for a in p["assumptions"] if a["field"] == "ring_lap_in")


def test_lap_supplied_without_evidence_is_never_fact():
    for cls in ("COMPANY_STANDARD", "INFERRED", "UNRESOLVED"):
        ring = _ring({**UCSB, "ring_lap_in": 12.0, "_provenance": {"ring_lap_in": cls}})
        p = ring["classic_engine_row"]
        assert p["fabrication_withheld"]["token"] == TOKEN, cls
        assert p["row"]["leg_k_in"] == 12.0          # the supplied value is the provisional estimate


def _rule(**kw):
    base = dict(rule_id="TEST-SMALL-TIE", verified_by="test", verified_on="2026-11-06", source="unit test",
                bar_sizes=("#3",), max_od_in=24.0, lap_in=12.0)
    return RL.ShopLapRule(**{**base, **kw})


def test_verified_shop_rule_is_used_and_labelled(monkeypatch):
    monkeypatch.setattr(RL, "VERIFIED_SHOP_LAP_RULES", (_rule(),))
    ring = _ring(UCSB)
    p = ring["classic_engine_row"]
    pv = p["provenance"]["ring_lap_in"]
    assert (pv["class"], pv["value_origin"], pv["rule_id"]) == ("COMPANY_STANDARD", "verified_shop_rule", "TEST-SMALL-TIE")
    assert p["fabrication_withheld"] is None and p["row"]["leg_k_in"] == 12.0


def test_shop_rule_that_does_not_cover_the_ring_is_not_used(monkeypatch):
    monkeypatch.setattr(RL, "VERIFIED_SHOP_LAP_RULES", (_rule(bar_sizes=("#5",)),))
    assert _ring(UCSB)["classic_engine_row"]["fabrication_withheld"]["token"] == TOKEN


def test_drawing_lap_beats_a_shop_rule(monkeypatch):
    monkeypatch.setattr(RL, "VERIFIED_SHOP_LAP_RULES", (_rule(),))
    ring = _ring({**UCSB, "_ring_lap_reading": {"stated": [[18.0, 'LAP 18"']], "unvalued": []}})
    assert ring["classic_engine_row"]["provenance"]["ring_lap_in"]["class"] == "OBSERVED"
    assert ring["classic_engine_row"]["row"]["leg_k_in"] == 18.0


def test_laps_deferred_to_a_missing_detail_override_a_shop_rule(monkeypatch):
    monkeypatch.setattr(RL, "VERIFIED_SHOP_LAP_RULES", (_rule(),))
    dims = {**UCSB, "_governing": {"lap_splice": {"ref": "1/S3.1", "note": "FOR LAPS SEE (1/S3.1)"}}}
    p = _ring(dims)["classic_engine_row"]
    assert p["fabrication_withheld"]["token"] == TOKEN
    assert "1/S3.1" in " ".join(a["why"] for a in p["assumptions"] if a["field"] == "ring_lap_in")


@pytest.mark.parametrize("kw", [dict(verified_by=""), dict(source=""), dict(lap_in=None), dict(lap_db=24.0)])
def test_a_shop_rule_must_carry_its_verification_and_one_lap(kw):
    with pytest.raises(ValueError):
        _rule(**kw)


def test_generic_lane_cage_ring_on_the_default_48db_lap_is_withheld():
    """Unrouted read of the Oct-27 light-pole pier (recorded fixture): a plain #3
    tie with no hook text and no stated lap is cut by the calculator on its
    silent 48 db lap. It is now withheld; with a stated lap it stands."""
    from src import rebar_calculator as RC
    fallback = json.loads((FIX / "cage_xerox_1027" / "fallback_bar_takeoff_response.json").read_text())
    s = fallback["structures"][0]
    tie = dict(s["rebar_callouts"][2], notes="Ties at 12in o.c.", evidence_text='#3 REBAR TIES AT 12" ON CENTER VERTICALLY-TYP')
    tie.pop("lap_length_in", None)
    bar = RC.generate_bar_list_entry(s["structure_ref"], s["structure_label"], s["dimensions"], tie)["bars"][0]
    assert bar["bar_shape"] == "ring" and bar["length"] == "" and bar["cut_length"] is None
    assert TOKEN in bar["evidence_review_tokens"]
    prov = bar["field_provenance"]["length"]
    assert prov["source"] == "withheld" and prov["unused_calculation"]             # provisional estimate kept
    stated = RC.generate_bar_list_entry(s["structure_ref"], s["structure_label"], s["dimensions"],
                                        {**tie, "lap_length_in": 12})["bars"][0]
    assert stated["length"] and TOKEN not in (stated.get("evidence_review_tokens") or [])


def test_generic_lane_pipe_hoop_is_another_family_and_unchanged():
    from src import rebar_calculator as RC
    c = {"bar_size": "#4", "location": "pipe hoops", "bar_type": "grid", "spacing": "12in",
         "shape_type": "circular_hoop", "hoop_od_in": 42, "evidence_text": "#4 HOOPS @ 12\"", "notes": ""}
    bar = RC.generate_bar_list_entry("E", "Pipe encasement", {"length": "20-0", "width": "4-0"}, c)["bars"][0]
    assert TOKEN not in (bar.get("evidence_review_tokens") or [])


# ── 5. the estimate can never become fabrication-ready downstream ─────────────

def test_classic_barlist_puts_the_ring_in_the_withheld_weight(tmp_path):
    from src.bar_takeoff import convert_barlist_to_records as conv
    from src.export import export_classic_barlist
    struct = {"structure_label": "Light pole base", "structure_ref": "P", "page_number": 1,
              "caltrans_params": {"plan_code": "CAGE_DRILLED_PIER", **UCSB}, "dimensions": {}, "rebar_callouts": []}
    out = apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None)
    assert export_classic_barlist(conv(generate_full_barlist(out), "t", 1), tmp_path)
    s = json.loads((tmp_path / "classic_barlist.json").read_text())["structures"][0]
    ring = next(b for b in s["bars"] if b["row"]["shape"] == "Rng")
    assert ring["fabrication_withheld"]["token"] == TOKEN
    vert = next(b for b in s["bars"] if b["row"]["shape"] == "Str")
    assert s["fabrication_ready_weight_lb"] == vert["weight_lb"]                 # only the verticals are settled
    assert s["withheld_weight_lb"] >= ring["weight_lb"] > 0


@pytest.fixture()
def job(tmp_path, monkeypatch):
    """A real PRO barlist.csv (UCSB cage, lap unconfirmed) behind the real API."""
    from fastapi.testclient import TestClient
    from src.cnstruct_api import create_app
    from src.cnstruct_store import JobStore
    from src.export import export_bar_takeoff

    monkeypatch.setenv("VISTA_CAPTURE_DIR", str(tmp_path / "bank"))
    struct = {"structure_label": "Light pole base", "structure_ref": "P", "page_number": 1,
              "caltrans_params": {"plan_code": "CAGE_DRILLED_PIER", **UCSB}, "dimensions": {}, "rebar_callouts": []}
    out = apply_parametric_solvers({"job_id": "J_LAP", "structures": [struct]}, None)
    recs = convert_barlist_to_records(generate_full_barlist(out), "J_LAP", 1)
    with tempfile.TemporaryDirectory() as d:
        job_dir = Path(d) / "J_LAP"
        job_dir.mkdir()
        export_bar_takeoff(recs, job_dir)
        with open(job_dir / "barlist.csv", newline="") as fh:
            rows = list(csv.DictReader(fh))
        ring_idx = next(i for i, r in enumerate(rows) if r["BarSize"] == "#3")
        db = Path(d) / "t.db"
        JobStore(db).create_job("J_LAP", "ucsb.pdf", str(Path(d) / "p.pdf"), str(job_dir), "m", False)
        app = create_app(out_root=Path(d) / "jobs", db_path=db, redis_url="local://inproc", queue_name="t")
        with TestClient(app, raise_server_exceptions=False) as c:
            yield c, ring_idx


CSV_CUTS = ("Length", "CutLength", "CutLengthRaw", "CutLengthFinal", "EstimatedCutLength", "FabricatorCutLength")


def _row(c, i):
    body = c.get("/api/v1/jobs/J_LAP/rows").json()
    return (body["rows"] if isinstance(body, dict) else body)[i]


def _assert_not_cut_ready(row):
    for k in CSV_CUTS:
        if k == "EstimatedCutLength":
            assert _estimate_is_labelled_or_blank(row.get(k), row.get("NeedsReviewReason"),
                                                  (row.get("_fabrication") or {}).get("label")), (k, row.get(k))
        else:
            assert not row.get(k), (k, row.get(k))


def test_barlist_csv_row_is_visible_flagged_and_uncut(job):
    c, i = job
    row = _row(c, i)
    assert str(row["Quantity"]) == "7" and row["BarShape"] == "ring"
    assert row["NeedsReview"] in ("True", True) and TOKEN in row["NeedsReviewReason"]
    _assert_not_cut_ready(row)


@pytest.mark.parametrize("reviewed_only", [True, False])           # "Accept flagged" / "Accept all"
def test_accept_clears_the_flag_but_never_creates_a_cut_length(job, reviewed_only):
    c, i = job
    assert c.post(f"/api/v1/jobs/J_LAP/accept?reviewed_only={str(reviewed_only).lower()}").status_code == 200
    _assert_not_cut_ready(_row(c, i))


def test_revise_length_on_the_ring_keeps_every_cut_length_blank(job):
    c, i = job
    r = c.post(f"/api/v1/jobs/J_LAP/rows/{i}/review",
               json={"action": "revise", "fields": {"Length": "5-8.5"}, "note": "customer", "corrector": "dane"})
    assert r.status_code == 200, r.text
    row = _row(c, i)
    for k in CSV_CUTS[1:]:
        if k == "EstimatedCutLength":
            assert _estimate_is_labelled_or_blank(row.get(k), row.get("NeedsReviewReason"),
                                                  (row.get("_fabrication") or {}).get("label")), k
        else:
            assert not row.get(k), k
    assert row["NeedsReview"] in ("True", True)


def test_correcting_a_source_field_does_not_recalculate_a_cut_length(job):
    c, i = job
    r = c.post(f"/api/v1/jobs/J_LAP/rows/{i}/review",
               json={"action": "correct", "fields": {"BarSize": "#4"}, "note": "size", "corrector": "dane"})
    assert r.status_code == 200, r.text
    _assert_not_cut_ready(_row(c, i))


def test_cut_length_cannot_be_typed_in(job):
    c, i = job
    r = c.post(f"/api/v1/jobs/J_LAP/rows/{i}/review",
               json={"action": "correct", "fields": {"CutLengthFinal": "7-8.5"}, "note": "x", "corrector": "dane"})
    assert r.status_code == 400
    _assert_not_cut_ready(_row(c, i))


def test_xlsx_and_pdf_exports_show_no_cut_length_for_the_ring(job):
    import fitz
    import openpyxl

    c, i = job
    c.post("/api/v1/jobs/J_LAP/accept?reviewed_only=true")               # worst case: accepted first
    wb = openpyxl.load_workbook(io.BytesIO(c.get("/api/v1/jobs/J_LAP/export/xlsx").content))
    bl = list(wb["Barlist"].iter_rows(values_only=True))
    h = bl[0]
    ring = bl[1 + i]
    assert ring[h.index("BarSize")] == "#3"
    labels = [ring[h.index(col)] for col in ("Fabrication", "NeedsReviewReason") if col in h]
    for k in CSV_CUTS:
        if k in h:
            if k == "EstimatedCutLength":
                assert _estimate_is_labelled_or_blank(ring[h.index(k)], *labels), k
            else:
                assert ring[h.index(k)] in (None, ""), k
    r = c.get("/api/v1/jobs/J_LAP/export/pdf")
    assert r.status_code == 200, r.text[:300]
    text = " ".join(p.get_text() for p in fitz.open(stream=r.content, filetype="pdf"))
    # the provisional number is never printed as a cut; PR #9 may print it as a labelled "EST" estimate
    # The provisional length may appear only inside its own labelled review text
    # ("provisional 7'-8 1/2" ... (estimate only, not for fabrication)"), never as a cut.
    for m in re.finditer(r"7'-8 1/2", text):
        assert "not for fabrication" in text[m.start():m.start() + 160].lower(), text[m.start():m.start() + 160]
    def labelled(m):
        before = text[max(0, m.start() - 40):m.start()]
        return before.strip().endswith("EST") or before.rstrip().endswith("NOT FOR FABRICATION:")
    assert all(labelled(m) for m in re.finditer(r"7-8\.5", text)), \
        "provisional ring length printed outside its labelled estimate"
    assert "4-6" in text                                                 # the verticals still print


# Written before the finishing-turns convention (2026-11-19) and before the #3 pole-base ring lap and
# bottom ring were confirmed (2026-11-18): these pin a spiral with printed turns and no hook as cut-ready
# and the ring as "7 rings, lap unconfirmed". The rules themselves are covered in
# tests/test_spiral_finish_geometry.py and tests/test_cage_pole_base_ring_rules.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("no_spiral_turns_convention", "unconfirmed_pole_base_ring_rules")
