"""A schema read answered inside the echoed JSON-schema envelope keeps its facts.

The extraction prompt prints the archetype's JSON schema. In recorded runs (provider pilot
2026-11-11: Sonnet 4.6 and GPT-5.1, drilled_shaft_cage and equipment_pad) 9 of 19 schema
reads came back as ``{"name", "description", "type": "object", "additionalProperties",
"properties": {<the drawing values>}, "required"}``. Only ``name``/``description`` were
stripped, so every fact sat under an unknown ``properties`` key: the read reached the cage
pass empty and the cage was refused "required facts missing" although the model had read
the depth, verticals and ties.

These inputs are synthetic (no drawing's values). The unwrap is structural only: the values
are the model's, verbatim, and still go through the same validation and fabrication gates.
"""
import copy

from src.archetype_schemas import ARCHETYPE_PARAM_SCHEMAS
from src.param_extract import extract_parameters

CAGE = ARCHETYPE_PARAM_SCHEMAS["drilled_shaft_cage"]

VALUES = {
    "structure_label": "PIER P1",
    "cage_depth": {"verbatim": "10'-0\"", "authority": "DESIGN", "source_ref": "SECTION A"},
    "hole_diameter": {"verbatim": "2'-6\"", "authority": "DESIGN", "source_ref": "SECTION A"},
    "vertical_bars": [{"bar_size": "#5", "spacing": "", "distribution": "EQ SPACED",
                       "verbatim": "8-#5 VERT", "evidence_view": "SECTION A"}],
    "rings": [{"bar_size": "#3", "spacing": "12\" O.C.", "distribution": "TYPICAL",
               "verbatim": "#3 TIES @ 12\" O.C.", "evidence_view": "SECTION A"}],
}


def _envelope(values):
    return {"name": CAGE["name"], "description": CAGE["description"], "type": "object",
            "additionalProperties": False, "properties": copy.deepcopy(values),
            "required": list(CAGE.get("required") or [])}


class _Stub:
    def __init__(self, response):
        self.response = response

    def _call(self, prompt, image, max_tokens, context=""):
        return copy.deepcopy(self.response)


def test_values_inside_echoed_envelope_are_the_read():
    r = extract_parameters(_Stub(_envelope(VALUES)), None, "drilled_shaft_cage")
    assert r["params"] == VALUES
    assert r["problems"] == []
    assert r["envelope_unwrapped"] is True


def test_plain_read_is_unchanged_and_not_marked():
    r = extract_parameters(_Stub(VALUES), None, "drilled_shaft_cage")
    assert r["params"] == VALUES
    assert r.get("envelope_unwrapped") is False


def test_pure_schema_echo_yields_no_facts():
    """The model copied the schema and filled nothing: missing is missing, never the
    schema's own descriptors read as drawing values."""
    r = extract_parameters(_Stub(_envelope(CAGE["properties"])), None, "drilled_shaft_cage")
    assert r["envelope_unwrapped"] is True
    assert r["params"] == {}
    assert any("missing required" in p for p in r["problems"])


def test_descriptor_left_beside_values_is_dropped_not_read():
    vals = dict(VALUES, ring_od=copy.deepcopy(CAGE["properties"]["ring_od"]))
    r = extract_parameters(_Stub(_envelope(vals)), None, "drilled_shaft_cage")
    assert "ring_od" not in r["params"]
    assert r["params"]["cage_depth"] == VALUES["cage_depth"]


def test_envelope_of_another_archetype_is_not_unwrapped():
    env = dict(_envelope(VALUES), name="rectangular_cage")
    r = extract_parameters(_Stub(env), None, "drilled_shaft_cage")
    assert r["envelope_unwrapped"] is False
    assert any("properties" in p for p in r["problems"])


def test_unknown_key_inside_properties_blocks_the_unwrap():
    env = _envelope(dict(VALUES, pile_cap_depth="3'-0\""))
    r = extract_parameters(_Stub(env), None, "drilled_shaft_cage")
    assert r["envelope_unwrapped"] is False
    assert r["problems"]


def test_data_beside_the_envelope_blocks_the_unwrap():
    """Facts both inside and outside ``properties``: two answers, not one envelope."""
    env = dict(_envelope(VALUES), cage_depth={"verbatim": "9'-0\"", "authority": "DESIGN"})
    r = extract_parameters(_Stub(env), None, "drilled_shaft_cage")
    assert r["envelope_unwrapped"] is False
