"""Review notes say each fact once, in plain words, and lose nothing (withholding audit 2026-11-14).

On the 43 recorded replays a withheld production row carried a median 1,749-character note
(up to 3,779): two validator words that only describe the intended blank cut, the same
sentence two or three times, and one line per field for a single missing detail. The
cleanup changes only the text:

* every token stays in the note (the fabrication gate, the evidence panel and clearance
  approval read tokens and " | " clauses), so nothing is released or held differently;
* Confidence is computed from the same reasons as before;
* engine rows open with one plain sentence; the detailed reason follows in the same clause.

Fixtures: recorded reads (Oct-27 pier, G06 Opus r2, G07 Opus) and synthetic cages.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

import src.bar_takeoff as bar_takeoff
from src.bar_takeoff import convert_barlist_to_records
from src.clearance_approval import approved_reason
from src.engine_review import reconcile_withheld_cages
from src.fabrication_gate import restriction, tokens_of
from src.parametric_dispatcher import _cage_params_to_dims, apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist
from src.rect_cage_engine import solve_rectangular_cage
from src.review_note import compose_review_note

FIX = Path(__file__).parent / "fixtures"
XEROX = json.loads((FIX / "cage_xerox_1027" / "routed_bar_takeoff_response.json").read_text())
G06 = json.loads((FIX / "g06_opus55_r2" / "bar_takeoff_response.json").read_text())
G07 = {"archetype": "rectangular_cage", **json.loads((FIX / "g07_opus55" / "params_rectangular_cage.json").read_text())}
BLANK_CUT_WORDS = ("missing_or_bad_cut_length", "zero_length")
S31 = "governed by detail 1/S3.1, which is not in hand"


def _records(extracted):
    out = apply_parametric_solvers(copy.deepcopy(extracted), None)
    return [r.model_dump() for r in convert_barlist_to_records(generate_full_barlist(out), "T", 1)]


def _g07():
    dims, plan, info = _cage_params_to_dims(copy.deepcopy(G07))
    assert plan == "CAGE_RECTANGULAR" and info["blocking"] == []
    return {c["bar_marks"][0]: c for c in solve_rectangular_cage(copy.deepcopy(dims))}


_D = lambda v: {"verbatim": v, "authority": "DESIGN", "source_ref": "SECTION"}   # noqa: E731


def _pier(**over):
    p = {"archetype": "drilled_shaft_cage", "notes": [], "cover_notes": [],
         "cage_depth": _D("10'-0\""), "hole_diameter": _D("2'-0\""),
         "top_clear": _D("3\" CLR"), "bottom_clear": _D("3\" CLR"), "side_cover": _D("3\" CLR"),
         "lap": "LAP 1'-6\"",
         "vertical_bars": [{"bar_size": "#6", "verbatim": "(6) #6 VERT", "evidence_view": "SECTION"}],
         "rings": [{"bar_size": "#3", "spacing": "12\"", "verbatim": "#3 RINGS @ 12\" O.C.", "evidence_view": "SECTION"}]}
    p.update(over)
    struct = {"structure_label": "Drilled pier cage P1", "structure_ref": "P1", "element_type": "pier",
              "page_number": 1, "dimensions": {}, "rebar_callouts": [], "cage_params": p}
    ex = apply_parametric_solvers({"structures": [struct]}, None)
    bars, _ = reconcile_withheld_cages(convert_barlist_to_records(generate_full_barlist(ex), "t", 1), [])
    return bars


# ── compose_review_note: the text rules ─────────────────────────────────────

RING_WHY = ("ring_lap_unconfirmed: ring lap not confirmed (not on the drawing, no verified shop rule); cut length "
            "withheld until the lap is stated or a verified shop rule applies")
DERIVED = ("cage_depth '5'-0\"' was derived by arithmetic (sum of printed dimension segments 12\" + 4'-0\"), "
           "not printed as one dimension")
EDITED = "hole_diameter '24\" BASE' comes from edited drawing text (typed text \"24\" BASE\" (Calibri-Light))"
UCSB_LIKE = [
    "missing_or_bad_cut_length", "zero_length",
    f"{RING_WHY} | unresolved: cage_depth_ft — {DERIVED}; the derived value runs as UNRESOLVED and withholds "
    f"the cuts built on it | unresolved: hole_diameter_ft — {EDITED}; not a verified dimension | cage params from "
    f"main Vision with 4 problem(s)/0 conflict(s) — verify: cage_depth = 5'-0\" is the sum of printed segments; "
    f"{DERIVED}; the derived value runs as UNRESOLVED and withholds the cuts built on it; {EDITED}; not a verified "
    f"dimension",
    "engine_row_evidence_unavailable",
]


def test_blank_cut_words_are_dropped_when_a_restriction_withheld_the_cut():
    note = compose_review_note(["missing_or_bad_cut_length", "zero_length", RING_WHY])
    assert not any(w in note.split() for w in BLANK_CUT_WORDS)
    assert note.startswith("ring_lap_unconfirmed:")


def test_blank_cut_words_stay_when_no_restriction_explains_the_blank():
    reasons = ["geometry_basis_missing", "missing_or_bad_cut_length", "placeholder_bar_mark", "zero_length"]
    assert compose_review_note(reasons) == " ".join(reasons)


def test_a_repeated_sentence_is_said_once():
    note = compose_review_note(UCSB_LIKE)
    assert note.count(DERIVED) == 1 and note.count(EDITED) == 1
    assert note.count("the derived value runs as UNRESOLVED and withholds the cuts built on it") == 1
    # what was new in the repeating clause stays, under its own heading
    assert "cage params from main Vision with 4 problem(s)/0 conflict(s) — verify: cage_depth = 5'-0\" is the sum" in note


def test_short_repeats_are_not_touched():
    assert compose_review_note(UCSB_LIKE).count("not a verified dimension") == 2


def test_a_note_without_repeats_or_blank_cut_words_is_unchanged():
    reasons = ["placeholder_bar_mark", "engine: rack brace top=OD-1\" | company_standard: brace_count — shop default"]
    assert compose_review_note(reasons) == " ".join(reasons)
    assert compose_review_note([]) is None


def test_the_cleanup_never_drops_a_token():
    raw = " ".join(UCSB_LIKE)
    assert set(tokens_of(compose_review_note(UCSB_LIKE))) == set(tokens_of(raw)) - set(BLANK_CUT_WORDS)
    assert restriction(compose_review_note(UCSB_LIKE)) == restriction(raw)


# ── records: what an estimator sees ─────────────────────────────────────────

def test_withheld_records_lose_the_blank_cut_words_and_keep_their_restriction():
    rows = [r for r in _records(XEROX) + _records(G06) if not r["cut_length_final"]]
    assert len(rows) >= 5
    for r in rows:
        assert restriction(r["needs_review_reason"]), r["needs_review_reason"][:120]
        assert not any(w in r["needs_review_reason"].split() for w in BLANK_CUT_WORDS), r["needs_review_reason"][:120]


def test_confidence_does_not_depend_on_how_the_note_is_written(monkeypatch):
    before = [(r["bar_size"], r["bar_shape"], r["confidence"]) for r in _records(XEROX)]
    monkeypatch.setattr(bar_takeoff, "compose_review_note", lambda reasons: " ".join(reasons) or None)
    assert [(r["bar_size"], r["bar_shape"], r["confidence"]) for r in _records(XEROX)] == before


def test_engine_rows_open_with_one_plain_sentence():
    xerox = {(r["bar_size"], r["bar_shape"]): r["needs_review_reason"] for r in _records(XEROX)}
    g06 = {(r["bar_size"], r["bar_shape"]): r["needs_review_reason"] for r in _records(G06)}
    assert xerox[("#5", "straight")].startswith(
        "printed_bend_not_modelled: Vertical length on hold: the drawing prints an end hook that PRO does not "
        "build yet — vertical_end_hook: the drawing prints a bend on this bar")
    assert g06[("#4", "spiral")].startswith(
        "printed_bend_not_modelled: Spiral length on hold: the drawing prints an end hook that PRO does not build yet")
    assert xerox[("#3", "ring")].startswith(
        "ring_lap_unconfirmed: Ring length on hold: the lap is not on the drawing and no verified shop rule gives it")
    for brace in (xerox[("#4", "u_bar")], g06[("#4", "u_bar")]):
        assert brace.startswith("shop_default_not_on_drawing: Rack braces are a shop add-on, not on the drawing: "
                                "confirm them for this job — brace_count is a shop default")
    # the estimate note still follows the governing clause directly
    for reason in list(xerox.values()) + [g06[("#4", "spiral")], g06[("#4", "u_bar")]]:
        assert reason.split(" | ")[1].startswith("ESTIMATE / NOT FOR FABRICATION"), reason[:200]


def test_rectangular_rows_open_with_one_plain_sentence_and_keep_the_detail():
    by = _g07()
    tie, vert = by["400"]["needs_review_reason"], by["S600"]["needs_review_reason"]
    assert tie.startswith("unverified_dimension: Tie length on hold until the cover, tie ear length and tie bend "
                          "chart are verified — cover_in deferred to detail 1/S3.1, not in hand")
    assert vert.startswith("unverified_dimension: Vertical length on hold until the cage length, top clearance, "
                           "bottom clearance and hook length are verified — ")
    assert "cage_length_ft is a MARKUP value nobody has accepted" in vert.split(" | ")[0]
    payload = by["400"]["classic_engine_row"]
    assert payload["review_reasons"][0] == tie.split(" | ")[0]        # classic_barlist.json says the same


def test_a_missing_detail_is_one_line_naming_every_field_it_holds():
    by = _g07()
    tie, vert = by["400"]["needs_review_reason"], by["S600"]["needs_review_reason"]
    assert tie.count(S31) == 1 and vert.count(S31) == 1
    line = next(c for c in tie.split(" | ") if S31 in c)
    for item in ("cover_in 3.0", "tie_ear_in 4.0", "tie_bend_type 'T1'", "lap_splice"):
        assert item in line, item
    assert "not a verified design value" in line
    # the tie's own chart reason is kept as its own line, not folded into the detail
    assert "unresolved: tie_bend_type — closed-tie chart (T1/T2) not established by the drawing" in tie
    vline = next(c for c in vert.split(" | ") if S31 in c)
    for item in ("top_clear_in 3.0", "bot_clear_in 3.0", "long_hook_in 0.0", "lap_splice"):
        assert item in vline, item


def test_a_single_deferred_field_keeps_its_one_line():
    # one field waiting on a detail: the familiar "unresolved: <field> — governed by ..." line, unchanged
    bars = _pier(side_cover="", cover_notes=["FOR COVER SEE 2/S4"])
    rings = [b for b in bars if b.bar_size == "#3"]
    assert rings and "unresolved: cover_in — governed by detail 2/S4, which is not in hand" in rings[0].needs_review_reason


@pytest.mark.parametrize("missing", ["top_clear", "bottom_clear"])
def test_default_end_clearance_opens_plainly_and_approval_still_releases_it(missing):
    vert = next(b for b in _pier(**{missing: ""}) if b.bar_size == "#6")
    first = vert.needs_review_reason.split(" | ")[0]
    side = "top" if missing == "top_clear" else "bottom"
    assert first.startswith(f"shop_default_not_on_drawing: Vertical length on hold: the {side} clearance is not "
                            "stated on the drawing and its 3\" default is not approved — ")
    field = "top_clear_in" if missing == "top_clear" else "bot_clear_in"
    released = approved_reason(vert.needs_review_reason,
                               {field: {"value_in": 3.0, "reviewer_id": "u1", "decided_at": "2026-11-14", "id": 1}})
    assert restriction(released) is None and "on hold" not in released
