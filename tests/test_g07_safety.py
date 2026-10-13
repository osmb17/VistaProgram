"""G07 rectangular cage against the fabrication safety checks (70f2eb7 / 23c8f4d).

The G07 sheet's cage length is a red typed annotation ("5ft 3in"); everything about
cover, hooks, laps and end clears is deferred to detail 1/S3.1, which is not supplied.
Valid rectangular inputs must not be blocked, and the markup must stay provisional.
"""
from __future__ import annotations

import copy

import pytest

from src.parametric_dispatcher import _cage_params_to_dims
from tests.test_main_vision_authority import RECT, _main_vision, _vision_struct, _with
from tests.test_rect_cage_engine import G07_INPUTS, G07_PARAMS, _locked

RED_TYPED = {"verbatim": "5ft 3in", "authority": "MARKUP", "source_ref": "red typed annotation beside elevation"}
RED_DIM = {"verbatim": "5'-3\"", "authority": "MARKUP", "source_ref": "ELEVATION, red dimension"}
DESIGN_SECTION = {"verbatim": "2'-6\"", "authority": "DESIGN", "source_ref": "SECTION A"}


@pytest.mark.parametrize("params", [
    G07_PARAMS,
    RECT,
    _with(RECT, "cage_length", RED_TYPED),
    _with(RECT, "cage_length", RED_DIM),
    _with(_with(_with(RECT, "cage_length", RED_TYPED), "section_width", DESIGN_SECTION), "section_depth", DESIGN_SECTION),
    _with(RECT, "cage_length", {"verbatim": "5'-0\"", "authority": "DESIGN", "source_ref": "ELEVATION",
                                "candidates": [dict(RED_TYPED)]}),
], ids=["g07_params", "rect", "red_typed", "red_dim", "design_sections", "design_plus_markup_candidate"])
def test_valid_rectangular_inputs_are_not_blocked(params):
    dims, plan, info = _cage_params_to_dims({"archetype": "rectangular_cage", **copy.deepcopy(params)})
    assert plan == "CAGE_RECTANGULAR" and info["blocking"] == []
    if "cage_length" in params and isinstance(params["cage_length"], dict) and params["cage_length"]["verbatim"] != "5'-0\"":
        assert dims["cage_length_ft"] == 5.25


@pytest.mark.parametrize("markup", [RED_TYPED, RED_DIM], ids=["typed", "dimension"])
def test_red_markup_stays_provisional_and_the_cage_still_computes(markup):
    by, struct, _ = _main_vision(_vision_struct(_with(RECT, "cage_length", markup)))
    assert "engine_refusal" not in struct and {"S600", "400"} <= set(by)
    pv = by["S600"].classic_engine_row["provenance"]["cage_length_ft"]
    assert (pv["authority"], pv["resolution"], pv["provisional"], pv["accepted_by"]) == ("MARKUP", "UNRESOLVED", True, None)
    da = by["S600"].classic_engine_row["dimension_authority"]
    assert da["approval_ready"] is False and "cage_length_ft" in da["blocking"]
    prov = {k: v["class"] for k, v in by["400"].classic_engine_row["provenance"].items()}
    for k in ("cover_in", "top_clear_in", "bot_clear_in", "tie_ear_in", "tie_bend_type"):
        assert prov[k] == "UNRESOLVED", k                       # detail 1/S3.1 is missing


@pytest.mark.skipif(not G07_INPUTS.exists(), reason="G07 blind package not present")
@pytest.mark.parametrize("scenario", ["S1", "S2"])
def test_locked_g07_inputs_are_not_blocked_or_refused(scenario):
    by = _locked(scenario)
    assert set(by) == {"S600", "400"}
