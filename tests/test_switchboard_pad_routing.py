"""Switchboard pads (G03 School Canyon SWBD and its SWBD2A-6A siblings).

Every switchboard pad on file is a hooked #5 @ 12 EW double mat (gold evidence
benchmark/gold/swbd_pg1.evidence.json, swbd2a.evidence.json). No registered
PRO solver represents that: the equipment-pad template is one straight bottom
mat at a hardcoded #4 @ 12. Before this change a structure labelled
"switchboard pad" (or carrying an EQUIPMENT_PAD plan code) was solved by it at
HIGH confidence and its drawn callouts were REPLACED with #4 straight bars.

Now a switchboard pad keeps the callouts read off the drawing, unchanged, and
is flagged for estimator review. Nothing is computed for it here.
"""
from __future__ import annotations

import copy

import pytest

from src.parametric_dispatcher import (
    SWITCHBOARD_PAD_REVIEW,
    apply_parametric_solvers,
    is_switchboard_pad,
)

# The callout as G03's Section A states it, with its evidence (verbatim note).
MAT = {"bar_size": "#5", "spacing": "12", "location": "each way, top and bottom",
       "evidence_text": "#5 @ 12 EW", "source_page": 1}
PAD_DIMS = {"plan_code": "EQUIPMENT_PAD", "L_ft": 10.0, "W_ft": 6.0, "T_in": 22.0}
# Geometry alone no longer solves an equipment pad on this branch: 3a882e9
# made bar_size required and 47893d4 moved VISTA_EQUIPMENT_PAD onto the pinned
# Classic Slab on Grade engine, so the template can no longer substitute its
# own #4 @ 12". A pad therefore routes only when the DRAWING supplied
# reinforcement. The control cases below use these dims; the switchboard cases
# keep PAD_DIMS, where withholding is the point.
PAD_DIMS_WITH_DRAWN_REINF = dict(PAD_DIMS, bar_size="#5", spacing_in=12.0)


def _dispatch(struct):
    return apply_parametric_solvers({"structures": [struct]}, None)["structures"][0]


def _struct(label, ref="SWBD", params=None, element_type=None):
    s = {"structure_ref": ref, "structure_label": label,
         "rebar_callouts": [dict(MAT)], "dimensions": {}}
    if params is not None:
        s["caltrans_params"] = dict(params)
    if element_type:
        s["element_type"] = element_type
    return s


@pytest.mark.parametrize("label,ref", [
    ("SWBD FOUNDATION PLAN", "A"),
    ("Switchboard Pad", "P1"),
    ("SWITCH BOARD PAD", "P1"),
    ("Equipment foundation", "SWBD2A"),
])
def test_recognised(label, ref):
    assert is_switchboard_pad({"structure_label": label, "structure_ref": ref})


@pytest.mark.parametrize("label", ["EQUIPMENT PAD", "Concrete pad", "Slab on grade", "SWITCH GEAR ROOM WALL"])
def test_not_recognised(label):
    assert not is_switchboard_pad({"structure_label": label, "structure_ref": "P1"})


@pytest.mark.parametrize("params", [PAD_DIMS, None])
def test_switchboard_keeps_drawn_callouts_and_is_flagged(params):
    """Explicit EQUIPMENT_PAD plan code or label routing: never solved."""
    before = _struct("Switchboard Pad", params=params)
    out = _dispatch(copy.deepcopy(before))
    assert "parametric_plan" not in out and "parametric_plan_augment" not in out
    assert out["needs_review"] is True
    assert out["switchboard_pad_review"]["status"] == "NO_SOLVER"
    [row] = out["rebar_callouts"]
    # The drawing's bar, not the template's #4; evidence untouched.
    assert (row["bar_size"], row["spacing"], row["evidence_text"]) == ("#5", "12", "#5 @ 12 EW")
    assert row["needs_review"] is True and SWITCHBOARD_PAD_REVIEW in row["needs_review_reason"]
    assert {k: v for k, v in row.items() if not k.startswith("needs_review")} == MAT


def test_equipment_pad_template_no_longer_matches_switchboard_label():
    from src.vista_engine_adapter import VistaTemplateSolver  # noqa: F401  (registers solvers)
    from src.parametric_plans import _REGISTRY, _ensure_solvers_loaded
    _ensure_solvers_loaded()
    pad = next(s for s in _REGISTRY if s.plan_code == "VISTA_EQUIPMENT_PAD")
    dims = dict(PAD_DIMS_WITH_DRAWN_REINF)
    assert pad.matches("Switchboard Pad", dims) == 0.0
    assert pad.matches("Equipment Pad", dims) == 0.8         # unchanged
    # Without drawn reinforcement a real equipment pad scores lower and does
    # not solve: the template may not supply bar size/spacing itself.
    assert pad.matches("Equipment Pad", {"L_ft": 10.0, "W_ft": 6.0, "T_in": 22.0}) == 0.4


def test_equipment_pad_still_solved():
    """Control: a real equipment pad keeps its existing deterministic route."""
    out = _dispatch(_struct("EQUIPMENT PAD", ref="EP-1", params=PAD_DIMS_WITH_DRAWN_REINF))
    assert out.get("parametric_plan") == "VISTA_EQUIPMENT_PAD"
    assert "switchboard_pad_review" not in out


def test_page_cross_ref_does_not_capture_other_structures():
    """Only the structure's own name counts, not the sheet's cross-refs."""
    struct = _struct("EQUIPMENT PAD", ref="EP-1", params=PAD_DIMS_WITH_DRAWN_REINF)
    out = apply_parametric_solvers({"structures": [struct]},
                                   {"page_type": "plan", "cross_refs": ["SEE SWBD DETAIL 2/S3"]})
    assert out["structures"][0].get("parametric_plan") == "VISTA_EQUIPMENT_PAD"


def test_other_plan_codes_on_a_switchboard_sheet_are_not_blocked():
    """The guard only stops the pad templates; a cage on a SWBD sheet still routes."""
    out = _dispatch(_struct("SWBD DRILLED PIER", params={"plan_code": "CAGE_DRILLED_PIER"}))
    assert "switchboard_pad_review" not in out
