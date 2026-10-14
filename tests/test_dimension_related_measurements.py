"""A larger candidate whose OWN evidence says it includes a stated offset, and whose
value is exactly primary + offset, is a different measurement (overall), not a
competing value. Everything else stays a CONFLICT. (G06 production-client read.)"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from src.dimension_authority import CONFLICT, RESOLVED, apply_authority

FIX = Path(__file__).parent / "fixtures" / "g06_opus55_prodclient" / "bar_takeoff_response.json"
PRIMARY = {"authority": "DESIGN", "source_ref": "Section view, left dimension from base plate to bottom of pier",
           "verbatim": "10'-0\""}


def _resolve(cand_value, cand_ref, cand_auth="DESIGN", primary=PRIMARY, primary_value=10.0, field="cage_depth_ft"):
    dims = {field: primary_value, "_authority": {field: dict(primary)},
            "_candidates": {field: [{"value": cand_value, "verbatim": f"{int(cand_value)}'-0\"",
                                     "authority": cand_auth, "source_ref": cand_ref}]}}
    _, rep = apply_authority(dims, (field,), (field,))
    return rep[field]


def test_overall_dimension_that_includes_a_stated_offset_is_kept_separately():
    r = _resolve(11.0, "Section view, overall dimension from finished surface (includes 1'-0\" to base plate)")
    assert (r["resolution"], r["value"], r["authority"]) == (RESOLVED, 10.0, "DESIGN")
    (rel,) = r["related"]
    assert rel["value"] == 11.0 and rel["relation"] == "OVERALL_INCLUDES_STATED_OFFSET"
    assert any(c["value"] == 11.0 and c.get("relation") for c in r["candidates"])     # observation preserved
    assert "kept as a separate measurement" in r["why"]


@pytest.mark.parametrize("value, ref", [
    (11.0, "Section view, overall dimension from finished surface"),              # no stated relationship
    (11.0, "overall dimension (includes 6\" to base plate)"),                     # offset does not add up
    (12.0, "overall dimension (includes 1'-0\" to base plate)"),                  # offset does not add up
    (11.0, "Elevation, second cage depth callout"),                               # a genuine second reading
])
def test_genuine_or_unexplained_differences_still_conflict(value, ref):
    with pytest.raises(ValueError, match="CONFLICT"):
        _resolve(value, ref)


def test_includes_note_on_the_primary_does_not_excuse_a_smaller_candidate():
    primary = dict(PRIMARY, source_ref="overall (includes 1'-0\" to base plate)", verbatim="11'-0\"")
    with pytest.raises(ValueError, match="CONFLICT"):
        _resolve(10.0, "left dimension from base plate", primary=primary, primary_value=11.0)


def test_live_production_client_read_now_computes_with_the_overall_kept():
    from src.cage_engine import solve_circular_cage
    from src.parametric_dispatcher import _cage_params_to_dims
    d = json.loads(FIX.read_text())
    cp = copy.deepcopy(next(s["cage_params"] for s in d["structures"] if s.get("cage_params")))
    dims, plan, info = _cage_params_to_dims(cp)
    assert plan == "CAGE_DRILLED_PIER" and info["blocking"] == []
    out = solve_circular_cage(copy.deepcopy(dims))
    cer = out[0]["classic_engine_row"]
    assert sorted(c["bar_marks"][0] for c in out) == ["400", "401", "S400"]
    da = cer["dimension_authority"]
    assert da["fields"]["cage_depth_ft"]["value"] == 10.0
    assert da["fields"]["cage_depth_ft"]["related"][0]["value"] == 11.0
    assert da["approval_ready"] is False
    # the 2" top clear the model saw but could not place: default runs, labelled UNRESOLVED
    pv = cer["provenance"]["top_clear_in"]
    assert (pv["class"], pv["value"], pv["value_origin"]) == ("UNRESOLVED", 3.0, "COMPANY_STANDARD")
    assert all(c["needs_review"] for c in out)


def test_same_read_with_the_overall_as_an_unexplained_candidate_is_still_refused():
    from src.parametric_dispatcher import _cage_params_to_dims
    from src.cage_engine import solve_circular_cage
    d = json.loads(FIX.read_text())
    cp = copy.deepcopy(next(s["cage_params"] for s in d["structures"] if s.get("cage_params")))
    cp["cage_depth"]["candidates"][0]["source_ref"] = "Section view, overall dimension"
    dims, _, _ = _cage_params_to_dims(cp)
    with pytest.raises(ValueError, match="cage_depth_ft is in CONFLICT"):
        solve_circular_cage(copy.deepcopy(dims))
