"""A cover note belongs to a component. A footing's cover never sizes a pedestal's ties.

Confirmed on the AGHS pedestal (Dane demo, 2026-11-08): the drawing prints
"3\" Cover" once, at the bottom of the FOOTING; the pedestal cage above it has
no cover dimension. The rectangular-cage bridge read the bare note as the
cage's side cover (INFERRED 3"), the engine built #3 ties with 10 - 2x3 = 4" x 4"
legs plus 4" default ears, and the 2'-0" tie went out cut-ready. Dane's
provisional sheet lists 0'-6" x 4 sides.

Rules checked here (general; no job-specific case):
  * a cover note that names another component (footing, pad, mat, slab) is
    not the cage's cover;
  * a bare cover note on a structure that has both a footing/pad and a
    pedestal/pier is ambiguous: cover UNRESOLVED, tie cut withheld, the note
    quoted as the reason;
  * a bare cover note on a single-component pier still applies (INFERRED);
  * a note that names the ties / pedestal applies;
  * an explicitly supplied side_cover is OBSERVED and always wins;
  * Revise / Accept / exports cannot release the withheld tie.
Nothing here makes the tie 0'-6": no pedestal cover is printed, so none is used.
"""
from __future__ import annotations

import copy

import pytest

from src.param_solver_bridge import params_to_solver_dims
from src.rect_cage_engine import solve_rectangular_cage

UNVERIFIED = "unverified_dimension"
NOTE = "3\" Cover"
AGHS = {
    "structure_label": "Isolated Pad Foundation (detail 1): pedestal cage",
    "section_width": "10\"", "section_depth": "10\"", "cage_length": "2'-8\"",
    "longitudinal_bars": [{"bar_size": "#4", "verbatim": "(4) #4 Vert. Bars w/ 8\" Hooks", "evidence_view": "Detail 1"}],
    "ties": [{"bar_size": "#3", "spacing": "12\"", "verbatim": "#3 Ties 12\" o.c.", "evidence_view": "Detail 1"}],
    "cover_notes": [NOTE], "notes": [],
}


def _dims(p):
    return params_to_solver_dims("CAGE_RECTANGULAR", copy.deepcopy(p))


def _tie(out):
    return next(c for c in out if c["classic_engine_row"]["row"]["source_rule"] == "rule_rect_cage_ties")


def _tok(c):
    return (c["classic_engine_row"].get("fabrication_withheld") or {}).get("token")


def test_bare_cover_note_on_a_pad_plus_pedestal_is_unresolved():
    d = _dims(AGHS)
    assert "cover_in" not in d, "the footing's 3\" is not taken as pedestal cover"
    assert d["_provenance"]["cover_in"] == "UNRESOLVED"
    assert NOTE in d["_evidence"]["cover_in"] and "footing" in d["_evidence"]["cover_in"].lower()


def test_aghs_tie_cut_is_withheld_not_sized_by_the_footing_cover():
    tie = _tie(solve_rectangular_cage(_dims(AGHS)))
    row = tie["classic_engine_row"]["row"]
    assert (tie["quantity"], tie["bar_size"], row["shape"]) == (3, "#3", "Rect")      # family, count, shape kept
    assert _tok(tie) == UNVERIFIED
    assert "cover_in" in tie["needs_review_reason"] and NOTE in tie["needs_review_reason"]
    assert tie["classic_engine_row"]["provenance"]["cover_in"]["class"] == "UNRESOLVED"
    # the engine default still ran (nothing invented): legs are the default's, shown as an estimate only
    assert row["leg_a_in"] == row["leg_b_in"] == 4.0 and row["length_in"] == 24.0
    assert not tie["classic_engine_row"]["dimension_authority"]["approval_ready"]


@pytest.mark.parametrize("note", ["3\" Cover at bottom of footing", "3\" clear, footing", "3\" cover to pad reinforcing",
                                  "3\" CLR MAT STEEL", "3\" cover, slab"])
def test_a_note_naming_another_component_is_never_cage_cover(note):
    p = copy.deepcopy(AGHS)
    p["structure_label"] = "Square pier"                 # even on a single-component label
    p["cover_notes"] = [note]
    d = _dims(p)
    assert "cover_in" not in d
    assert d["_provenance"]["cover_in"] == "UNRESOLVED" and note in d["_evidence"]["cover_in"]


@pytest.mark.parametrize("note", ["3\" clear to ties", "3\" cover, pedestal", "3\" CLR @ PIER CAGE", "3\" clear to stirrups"])
def test_a_note_naming_the_cage_applies(note):
    p = copy.deepcopy(AGHS)
    p["cover_notes"] = [note]
    d = _dims(p)
    assert d["cover_in"] == 3.0 and d["_provenance"]["cover_in"] == "INFERRED"
    assert _tok(_tie(solve_rectangular_cage(d))) is None


def test_bare_note_on_a_single_component_pier_applies_as_before():
    p = copy.deepcopy(AGHS)
    p["structure_label"] = "SQUARE PIER P1"
    d = _dims(p)
    assert d["cover_in"] == 3.0 and d["_provenance"]["cover_in"] == "INFERRED"
    assert _tok(_tie(solve_rectangular_cage(d))) is None


def test_explicit_side_cover_wins_on_a_pad_plus_pedestal():
    p = copy.deepcopy(AGHS)
    p["side_cover"] = {"verbatim": "2\" CLR", "authority": "DESIGN", "source_ref": "pedestal section"}
    d = _dims(p)
    assert d["cover_in"] == 2.0 and d["_provenance"]["cover_in"] == "OBSERVED"
    tie = _tie(solve_rectangular_cage(d))
    assert tie["classic_engine_row"]["row"]["leg_a_in"] == 6.0           # 10 - 2 x 2
    assert _tok(tie) is None


def test_no_cover_note_at_all_is_unchanged():
    p = copy.deepcopy(AGHS)
    p["cover_notes"] = []
    d = _dims(p)
    assert "cover_in" not in d and "cover_in" not in d["_provenance"]
    tie = _tie(solve_rectangular_cage(d))
    assert tie["classic_engine_row"]["provenance"]["cover_in"]["class"] == "COMPANY_STANDARD"
    assert _tok(tie) is None                                              # flagged default, as on main


def test_revise_accept_and_exports_cannot_release_the_tie(tmp_path):
    """Full chain: dispatcher -> calculator -> records -> export; then the revision guard."""
    import csv
    from src.bar_takeoff import convert_barlist_to_records
    from src.derived_recalc import derived_after_revision, fabrication_restricted
    from src.export import export_all
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    struct = {"structure_label": AGHS["structure_label"], "structure_ref": "1", "element_type": "pier", "page_number": 1,
              "dimensions": {}, "rebar_callouts": [], "cage_params": {"archetype": "rectangular_cage", **copy.deepcopy(AGHS)}}
    ex = apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None)
    recs = convert_barlist_to_records(generate_full_barlist(ex), "T", 1)
    export_all([], tmp_path, bar_records=recs)
    rows = list(csv.DictReader((tmp_path / "barlist.csv").open()))
    tie = next(r for r in rows if r["BarSize"] == "#3")
    for k in ("CutLength", "CutLengthRaw", "CutLengthFinal", "FabricatorCutLength"):
        assert not tie.get(k), k
    assert UNVERIFIED in tie["NeedsReviewReason"] and fabrication_restricted(tie)
    # a customer revision of the length leaves every fabrication field blank
    revised = dict(tie, Length="2-6")
    out = derived_after_revision(revised, {"Length": {"old_value": "", "new_value": "2-6"}})
    assert all(not out.get(k) for k in ("CutLength", "CutLengthRaw", "CutLengthFinal", "FabricatorCutLength"))
    assert out.get("NeedsReview") == "True"
