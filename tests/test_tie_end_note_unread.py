"""A tie callout that sends the reader to a note for its ends ("SEE NOTE 1") does
state the tie end type, by reference. When no read of the detail captured that
note, the end type is UNRESOLVED, not the shop default.

Production, PRO v24 (job CN_20261108_222435_…, the 14 Foot Pole Base sheet):
every read printed "(3) #3 REBAR TIES WITHIN TOP 5" OF CONCRETE, SEE NOTE 1." and
"#3 REBAR TIES AT 12" O.C. TYPICAL, SEE NOTE 1.", but the section read's crop
cut Note 1 off ("Note 1 is referenced but cropped off the image"). The engine
labelled the end type COMPANY_STANDARD "ring end type not stated" and built
plain T3 lapped rings with no hooks. Two other uploads of the same sheet read
Note 1 (135 degree hooks each end) and built T13 hooked rings. One drawing,
two tie shapes, and the plain one was presented as the shop's answer to a
question the drawing had already answered.

Rules checked (general, no job-specific case):
  * a tie callout citing note n, with note n never read → transverse_type
    UNRESOLVED, the callout quoted; the default shape still runs for review;
  * note n read and hooked → T13, OBSERVED (unchanged);
  * note n read and silent on the ends, or no note cited → shop default
    (unchanged);
  * an UNRESOLVED tie end type is part of the ring's cut geometry: the ring cut
    is withheld even when the lap is stated; a spiral is unaffected.
The model's narrative about the note (a callout's ``notes``) never sets a shape.
"""
from __future__ import annotations

from src.param_solver_bridge import params_to_solver_dims

TOP = "(3) #3 REBAR TIES WITHIN TOP 5\" OF CONCRETE, SEE NOTE 1."
TYP = "#3 REBAR TIES AT 12\" O.C. TYPICAL, SEE NOTE 1."
NOTE1 = ("Note 1: TIES SHALL HAVE AT EACH END A 135 DEGREE HOOK BEND WITH A SIX-BAR DIAMETER BUT NOT "
         "LESS THAN 3 INCH EXTENSION")


def _dim(v, auth="DESIGN"):
    return {"verbatim": v, "authority": auth, "source_ref": "elevation", "approval_ref": "", "candidates": []}


def _params(notes, rings=(TOP, TYP)):
    return {"structure_label": "Pole foundation",
            "cage_depth": _dim("5'-0\""), "hole_diameter": _dim("2'-0\""),
            "top_clear": _dim("2\""), "bottom_clear": _dim("4\""), "side_cover": _dim("3\""),
            "vertical_bars": [{"bar_size": "#6", "spacing": None, "verbatim": "4-NO.6 BARS AT QUARTER POINTS"}],
            "rings": [{"bar_size": "#3", "spacing": "12in" if "12" in r else None, "verbatim": r} for r in rings],
            "notes": list(notes), "cover_notes": []}


def _tt(params):
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", params)
    return dims.get("transverse_type"), (dims.get("_provenance") or {}).get("transverse_type"), \
        (dims.get("_evidence") or {}).get("transverse_type") or ""


def test_a_cited_note_nobody_read_leaves_the_tie_ends_unresolved():
    tt, prov, ev = _tt(_params(["Note 1 is referenced but cropped off the image."]))
    assert tt is None and prov == "UNRESOLVED"
    assert "SEE NOTE 1" in ev and "Note 1" in ev and "not read" in ev


def test_a_read_hook_note_still_gives_hooked_rings():
    assert _tt(_params([NOTE1]))[:2] == ("T13 Rings", "OBSERVED")


def test_a_read_note_that_says_nothing_about_ends_keeps_the_shop_default():
    tt, prov, _ = _tt(_params(["Note 1: CONCRETE SHALL BE 4000 PSI AT 28 DAYS."]))
    assert tt is None and prov is None


def test_a_tie_callout_citing_no_note_keeps_the_shop_default():
    tt, prov, _ = _tt(_params([], rings=("#3 TIES AT 12\" O.C.",)))
    assert tt is None and prov is None


def test_the_models_narrative_about_the_note_never_sets_a_shape():
    p = _params(["Note 1 is referenced but cropped off the image."])
    p["rings"][0]["notes"] = "Per Note 1, each end has a 135 degree hook with a 6db extension."
    assert _tt(p)[:2] == (None, "UNRESOLVED")


# ── the contract: an unresolved tie end withholds the ring cut ──────────────

def _ring(dims):
    from src.cage_engine import solve_circular_cage
    return next(r for r in solve_circular_cage(dims)
                if r["classic_engine_row"]["row"]["source_rule"] == "rule_cage_hoops_standard")


_BASE = dict(cage_depth_ft=5.0, hole_diameter_ft=2.0, vert_bar_size="#6", vert_count=4, top_clear_in=2.0,
             bot_clear_in=4.0, cover_in=3.0, ring_bar_size="#3", ring_spacing_in=12.0, ring_lap_in=12.0)
_PROV = {k: "OBSERVED" for k in _BASE}


def test_an_unresolved_tie_end_withholds_the_ring_even_with_a_stated_lap():
    dims = dict(_BASE, _provenance=dict(_PROV, transverse_type="UNRESOLVED"),
                _evidence={"transverse_type": f'tie callout "{TOP}" cites Note 1 for the tie ends; Note 1 not read'})
    held = _ring(dims)["classic_engine_row"]["fabrication_withheld"] or {}
    assert held.get("token") == "unverified_dimension" and "transverse_type" in held.get("fields", [])


def test_a_shop_default_tie_end_with_a_stated_lap_is_not_withheld_for_it():
    held = _ring(dict(_BASE, _provenance=dict(_PROV)))["classic_engine_row"]["fabrication_withheld"] or {}
    assert "transverse_type" not in (held.get("fields") or [])
