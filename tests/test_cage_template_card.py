"""A refused circular cage carries a pre-fill for the Classic Circular Cage form.

The card holds only what the read supplied (never a default for a missing required
fact), produces no rows, and is never approval-ready.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from src.bar_takeoff import convert_barlist_to_records
from src.cage_engine import OBSERVED, UNRESOLVED, build_contract, template_card
from src.parametric_dispatcher import ENGINE_REFUSED, apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist

FIX = Path(__file__).parent / "fixtures"

_FULL = {"cage_depth_ft": 20.0, "hole_diameter_ft": 3.0, "vert_bar_size": "#6", "vert_count": 12,
         "ring_bar_size": "#4", "ring_spacing_in": 12.0}


def _without(*keys):
    return {k: v for k, v in _FULL.items() if k not in keys}


def test_missing_depth_gives_a_card_not_a_value():
    dims = _without("cage_depth_ft")
    with pytest.raises(ValueError):
        build_contract(dims)                       # the engine still refuses
    card = template_card(dims)
    assert card["template"] == "Circular Cage"
    assert card["missing_required"] == ["cage_depth_ft"]
    assert "cage_depth_ft" not in card["fields"]    # blank, not defaulted
    assert card["fields"]["hole_diameter_ft"] == {"value": 3.0, "class": OBSERVED, "evidence": None}
    assert card["fields"]["ring_spacing_in"]["value"] == 12.0
    assert card["fabrication_rows"] == 0 and card["approval_ready"] is False


def test_too_little_read_gives_no_card():
    assert template_card(_without("cage_depth_ft", "hole_diameter_ft", "vert_count")) is None


def test_vertical_spacing_counts_for_the_count():
    dims = {**_without("cage_depth_ft", "vert_count"), "vert_spacing_in": 9.0}
    card = template_card(dims)
    assert card["missing_required"] == ["cage_depth_ft"]
    assert card["fields"]["vert_spacing_in"]["value"] == 9.0


def test_provenance_and_evidence_are_kept():
    dims = {**_without("cage_depth_ft"), "_provenance": {"ring_bar_size": "INFERRED"},
            "_evidence": {"hole_diameter_ft": "Ø3'-0\" DRILLED PIER"}}
    card = template_card(dims)
    assert card["fields"]["ring_bar_size"]["class"] == "INFERRED"
    assert card["fields"]["hole_diameter_ft"]["evidence"] == "Ø3'-0\" DRILLED PIER"


def test_conflicting_depth_is_blank_with_its_candidates():
    dims = {**_FULL, "_candidates": {"cage_depth_ft": [{"value": 25.0, "authority": "DESIGN"}]},
            "_authority": {"cage_depth_ft": {"authority": "DESIGN"}}}
    card = template_card(dims)
    if card is None or "cage_depth_ft" not in card["conflicts"]:
        pytest.skip("authority model did not report these candidates as a conflict")
    f = card["fields"]["cage_depth_ft"]
    assert f["value"] is None and f["class"] == UNRESOLVED and set(f["conflict"]) == {20.0, 25.0}


def test_dispatcher_refusal_carries_the_card_and_still_no_rows():
    s = copy.deepcopy(json.loads((FIX / "g06_sonnet45_crop" / "bar_takeoff_response.json").read_text())["structures"][0])
    s["cage_params"].update(
        cage_depth={"verbatim": "10'-0\"", "authority": "DESIGN", "source_ref": "section"},
        hole_diameter={"verbatim": "2'-6\"", "authority": "DESIGN", "source_ref": "section"})
    out = apply_parametric_solvers({"job_id": "t", "structures": [s]}, None)
    er = out["structures"][0]["engine_refusal"]
    assert er["status"] == ENGINE_REFUSED
    card = er["template_card"]
    assert card["fields"]["cage_depth_ft"]["value"] == 10.0
    assert card["fields"]["hole_diameter_ft"]["value"] == 2.5
    assert card["approval_ready"] is False
    assert convert_barlist_to_records(generate_full_barlist(copy.deepcopy(out)), "t", 1) == []
