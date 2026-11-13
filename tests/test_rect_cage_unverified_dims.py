"""Rectangular cage: a cut length built on an unverified dimension is withheld (2026-11-06).

G07 (square pier): the only cage length is a red estimator markup ("5ft 3in"), and the
sheet defers bends, hooks, laps and cover to detail 1/S3.1, which is not in hand. The
contract already labelled all of that correctly (cage_length_ft MARKUP / UNRESOLVED,
cover / end clears / ears / hooks / tie chart UNRESOLVED with governing_ref 1/S3.1,
approval_ready False), and every row was flagged. But the verticals (4'-9") and the
closed ties (8'-8") still shipped as cut lengths in barlist.csv (CutLength,
CutLengthFinal, FabricatorCutLength), the PDF and the HTML barlist, and
classic_barlist.json counted their steel as fabrication_ready_weight_lb.

Rule (rectangular only; the circular engine is unchanged): a verticals or tie row is
withheld (token ``unverified_dimension``) when a dimension its cut length is built from
is either
  * not governed: dimension authority UNRESOLVED / CONFLICT (an unaccepted markup, an
    unverified revision), or
  * deferred to a referenced detail that is not in hand (governing_status MISSING).
The row, its count, size, spacing, shape, legs and every review reason stay visible;
the engine's own numbers stay in the lossless payload. Values the drawing simply does
not state (COMPANY_STANDARD with no deferral) and legacy inputs without authority
metadata keep today's behaviour: flagged, cut length kept.
"""
from __future__ import annotations

import copy
import json

from src.rect_cage_engine import UNVERIFIED_DIMENSION_TOKEN, solve_rectangular_cage
from tests.test_rect_cage_engine import G07_PARAMS, _routed

MARKUP = {"verbatim": "5ft 3in", "authority": "MARKUP", "source_ref": "ELEVATION, red estimator annotation"}
DESIGN = {"verbatim": "5'-3\"", "authority": "DESIGN", "source_ref": "ELEVATION"}
NO_DETAIL = dict(G07_PARAMS, notes=[])                         # drawing silent; nothing deferred


def _g07(**over):
    p = copy.deepcopy(G07_PARAMS)
    p.update(over)
    return _routed(p)


def _withheld(bar):
    return (bar.classic_engine_row.get("fabrication_withheld") or {})


# ── G07 as drawn: markup length + every clearance deferred to 1/S3.1 ────────────

def test_g07_verticals_and_ties_carry_no_cut_length():
    by = _g07(cage_length=MARKUP)
    for mark in ("S600", "400"):
        b = by[mark]
        assert _withheld(b).get("token") == UNVERIFIED_DIMENSION_TOKEN, mark
        for col in ("cut_length", "cut_length_final", "cut_length_raw", "fabricator_cut_length", "length"):
            assert getattr(b, col) in (None, ""), (mark, col)
        assert b.needs_review and f"{UNVERIFIED_DIMENSION_TOKEN}:" in b.needs_review_reason
        # PR #9 convention: the engine length may stay only as a labelled ESTIMATE,
        # explained as resting on unverified dimensions (never as a shop default).
        if b.estimated_cut_length:
            note = b.needs_review_reason
            assert "unverified" in note and "shop default " + "cage_length_ft" not in note, mark


def test_g07_supported_facts_stay_visible():
    by = _g07(cage_length=MARKUP)
    v, t = by["S600"], by["400"]
    assert (v.bar_size, v.quantity, v.bar_shape) == ("#6", "12", "straight")       # count from the drawing
    assert v.dim_b in (None, "")                                                   # DimB of a straight IS the length
    assert (t.bar_size, t.quantity, t.bar_shape) == ("#4", "7", "closed_tie")
    assert t.spacing and "12" in str(t.spacing) or t.classic_engine_row["inputs"]["tie_spacing_in"] == 12.0
    assert (t.dim_a, t.dim_b) == ("2-0", "2-0")                                    # legs stay as review evidence
    # the engine's own numbers stay in the lossless payload
    assert v.classic_engine_row["row"]["length_in"] == 57.0
    assert t.classic_engine_row["row"]["length_in"] == 104.0


def test_g07_withholding_names_the_fields_and_the_missing_detail():
    by = _g07(cage_length=MARKUP)
    v = _withheld(by["S600"])
    assert v["field"] == "cage_length_ft" and "MARKUP" in v["why"]
    assert "top_clear_in" in v["why"] and "1/S3.1" in v["why"]
    t = _withheld(by["400"])
    assert "cover_in" in t["why"] and "1/S3.1" in t["why"]


def test_design_length_with_clearances_deferred_still_withholds_the_verticals():
    by = _g07(cage_length=DESIGN)
    w = _withheld(by["S600"])
    assert w["token"] == UNVERIFIED_DIMENSION_TOKEN and w["field"] == "top_clear_in"
    assert "cage_length_ft" not in w["why"]                                        # the length itself governs


def test_markup_length_alone_withholds_verticals_not_ties():
    by = _routed(dict(NO_DETAIL, cage_length=MARKUP))
    assert _withheld(by["S600"]).get("field") == "cage_length_ft"
    assert by["S600"].cut_length_final in (None, "")
    assert not _withheld(by["400"])                                                # tie legs do not use the length
    assert by["400"].cut_length_final == "8-8"
    assert by["400"].quantity == "7"                                               # count kept, flagged


# ── unchanged behaviour ──────────────────────────────────────────────────────────

STATED_CLEARS = {"top_clear": "3\"", "bottom_clear": "3\""}        # end clearances printed on the drawing


def test_design_dimensions_with_stated_clearances_keep_cut_lengths():
    """Was `..._and_a_silent_drawing_keep_cut_lengths`. Since 2026-11-12 (owner-approved policy) a
    drawing silent on the END CLEARANCES no longer releases the longitudinal cut (next test), so the
    'nothing is withheld' case now states them. Everything else about it is unchanged."""
    by = _routed(dict(NO_DETAIL, cage_length=DESIGN, **STATED_CLEARS))
    assert not _withheld(by["S600"]) and not _withheld(by["400"])
    assert by["S600"].cut_length_final == "4-9" and by["400"].cut_length_final == "8-8"


def test_a_drawing_silent_on_the_end_clearances_withholds_the_longs_only():
    """New expectation for the superseded half of the test above: the 3" default end clearances
    are a term of the longitudinal length, so that cut is withheld; the tie (section, cover, ear)
    does not use them and keeps its cut."""
    by = _routed(dict(NO_DETAIL, cage_length=DESIGN))
    assert _withheld(by["S600"])["token"] == "shop_default_not_on_drawing"
    assert not by["S600"].cut_length_final and by["S600"].estimated_cut_length == "4-9"
    assert not _withheld(by["400"]) and by["400"].cut_length_final == "8-8"


def test_legacy_inputs_without_authority_keep_cut_lengths():
    """Legacy plain-string inputs still run. Stated end clearances added 2026-11-12: without them
    the longitudinal cut is now withheld by the default-clearance policy, which is not what this
    test is about."""
    by = _routed(dict(NO_DETAIL, **STATED_CLEARS))                                 # plain "5'-3\"" string
    assert by["S600"].cut_length_final == "4-9" and by["400"].cut_length_final == "8-8"


def test_tie_chart_label_alone_does_not_withhold():
    # T1/T2 is never drawing-established and is flagged on every rectangular tie;
    # only a deferral to a missing detail withholds on it.
    t = _routed(dict(NO_DETAIL, cage_length=DESIGN))["400"]
    assert "unresolved: tie_bend_type" in t.needs_review_reason and t.cut_length_final == "8-8"


def test_a_detailer_accepted_markup_releases_the_verticals():
    dims = {"section_width_in": 30, "section_depth_in": 30, "cage_length_ft": 5.25, "long_bar_size": "#6",
            "long_count": 12, "tie_bar_size": "#4", "tie_spacing_in": 12, "has_confinement_zone": 1,
            # end clearances stated (2026-11-12): a silent drawing now withholds the vertical cut under the default-clearance policy, which is not what this test is about
            "top_clear_in": 3.0, "bot_clear_in": 3.0,
            "_authority": {"cage_length_ft": {"authority": "MARKUP", "source_ref": "red arrow"}},
            "_accepted": {"cage_length_ft": {"value": 5.25, "accepted_by": "detailer W.M."}}}
    rows = {r["bar_marks"][0]: r for r in solve_rectangular_cage(dims)}
    assert rows["S600"]["classic_engine_row"]["fabrication_withheld"] is None


def test_a_stated_cover_the_engine_cannot_use_withholds_the_ties():
    # 6" side cover is outside the engine's range: the bridge drops it and marks it
    # UNRESOLVED; the 3" default that runs instead must not reach the shop.
    # end clearances stated (2026-11-12): a silent drawing now withholds the vertical cut under the default-clearance policy, which is not what this test is about
    by = _routed(dict(NO_DETAIL, cage_length=DESIGN, side_cover="6\"", **STATED_CLEARS))
    w = _withheld(by["400"])
    assert w.get("token") == UNVERIFIED_DIMENSION_TOKEN and w["field"] == "cover_in"
    assert by["400"].cut_length_final is None and by["400"].quantity == "7"
    assert not _withheld(by["S600"])                                               # cover does not set the vert length


def test_braces_keep_their_shop_default_reason():
    b = _g07(cage_length=MARKUP)["401"]
    assert _withheld(b)["token"] == "shop_default_not_on_drawing"


# ── exports ──────────────────────────────────────────────────────────────────────

def test_g07_exports_offer_no_cut_length_and_no_fabrication_ready_weight(tmp_path):
    import csv
    from src import export as E
    bars = list(_g07(cage_length=MARKUP).values())
    E.export_bar_takeoff(bars, tmp_path)
    E.export_classic_barlist(bars, tmp_path)
    for row in csv.DictReader(open(tmp_path / "barlist.csv")):
        for col in ("CutLength", "CutLengthFinal", "CutLengthRaw", "FabricatorCutLength", "Length"):
            assert row[col] == "", (row["BarMark"], col)            # EstimatedCutLength: labelled estimate (PR #9)
    s = json.loads((tmp_path / "classic_barlist.json").read_text())["structures"][0]
    assert s["fabrication_ready_weight_lb"] == 0.0
    assert s["withheld_weight_lb"] == s["total_weight_lb"] > 0
    assert s["dimension_authority"]["approval_ready"] is False


# ── PR #9 (customer revisions, labelled estimates) on main since 2026-11-06 ─────

def _g07_csv_rows(tmp_path):
    import csv
    from src import export as E
    E.export_bar_takeoff(list(_g07(cage_length=MARKUP).values()), tmp_path)
    return {r["BarMark"]: r for r in csv.DictReader(open(tmp_path / "barlist.csv"))}


def test_unverified_dimension_is_a_fabrication_restriction(tmp_path):
    from src.derived_recalc import fabrication_restricted, withheld_override_fields
    rows = _g07_csv_rows(tmp_path)
    for mark in ("S600", "400"):
        assert fabrication_restricted(rows[mark]), mark
    assert "DimB" in withheld_override_fields(rows["S600"])             # straight: DimB restates the length


def test_a_customer_length_revision_never_releases_an_unverified_row(tmp_path):
    from src.derived_recalc import FABRICATION_FIELDS, derived_after_revision
    v = dict(_g07_csv_rows(tmp_path)["S600"], Length="4-6")
    out = derived_after_revision(v, {"Length": {"old_value": "", "new_value": "4-6"}})
    assert all(out.get(f, v.get(f, "")) == "" for f in FABRICATION_FIELDS), out
    assert out.get("EstimatedCutLength") == "4-6"                       # the customer's length, as an estimate


def test_estimate_is_explained_as_unverified_dimensions_not_a_shop_default():
    from src.rebar_calculator import _withheld_estimate_basis
    basis = _withheld_estimate_basis({"token": UNVERIFIED_DIMENSION_TOKEN, "field": "cage_length_ft",
                                      "fields": ["cage_length_ft", "top_clear_in"]}, "Str")
    assert "shop default" not in basis and "unverified" in basis
    assert "cage_length_ft" in basis and "top_clear_in" in basis


def test_the_revision_guard_names_the_engine_token():
    from src.derived_recalc import UNVERIFIED_DIMENSION_TOKEN as GUARD, WITHHELD_CUT_LENGTH_TOKENS
    assert GUARD == UNVERIFIED_DIMENSION_TOKEN and GUARD in WITHHELD_CUT_LENGTH_TOKENS
