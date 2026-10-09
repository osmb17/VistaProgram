"""
Tests for the archetype parameter schemas (src/archetype_schemas.py).

These are the extraction<->solver contracts; the tests lock their structural
invariants so a schema edit can't silently break structured-output calls:
  - every schema is a closed object (additionalProperties:false, recursively)
  - every required field exists in properties
  - callouts always demand verbatim + evidence (auditability)
  - conflict representability: rebar fields are ARRAYS (both #6 and #8 wall
    horizontals can be recorded — nothing gets silently picked)
"""

from __future__ import annotations

from src.archetype_schemas import (
    ARCHETYPE_PARAM_SCHEMAS,
    get_schema,
    list_archetypes,
    validate_schema_shape,
)


def test_all_schemas_structurally_clean():
    for name, schema in ARCHETYPE_PARAM_SCHEMAS.items():
        problems = validate_schema_shape(schema)
        assert problems == [], f"{name}: {problems}"


def test_registry_and_lookup():
    assert set(list_archetypes()) == {"rect_vault", "drilled_shaft_cage", "equipment_pad", "rectangular_cage"}
    assert get_schema("rect_vault")["name"] == "rect_vault"


def test_callouts_require_verbatim_and_evidence():
    vault = get_schema("rect_vault")
    callout = vault["properties"]["wall_vertical"]["items"]
    for must in ("bar_size", "verbatim", "evidence_view"):
        assert must in callout["required"] or must in ("bar_size",) and must in callout["required"]
    assert "verbatim" in callout["required"]
    assert "evidence_view" in callout["required"]


def test_conflicts_are_representable_as_arrays():
    # The Yara case: SECTION A-A said #6, SECTION B-B said #8 for wall
    # horizontals. The schema must allow BOTH to be recorded.
    vault = get_schema("rect_vault")
    for field in ("wall_vertical", "wall_horizontal", "floor_mat", "roof_mat"):
        assert vault["properties"][field]["type"] == "array", field


def test_rect_vault_required_covers_yara_minimum():
    req = set(get_schema("rect_vault")["required"])
    # The minimum set a solver needs to attempt a vault takeoff.
    assert {"outside_length", "outside_width", "wall_thickness",
            "floor_thickness", "wall_vertical", "wall_horizontal",
            "floor_mat", "penetrations", "sump"} <= req


def test_pad_edge_condition_enum():
    pad = get_schema("equipment_pad")
    enum = pad["properties"]["edge_condition"]["enum"]
    # 1.s3 lesson: pad-with-footing produces BENT mat bars; flat produces straight.
    assert "thickened_edge" in enum and "flat" in enum
