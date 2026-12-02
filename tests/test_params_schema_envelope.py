"""A parameter answer the model nested inside a copy of the schema is still the answer.

Seen on recorded Sonnet 4.6 and GPT 5.1 reads (9 of 21 recorded `params:*` answers, none from
Opus 5.5): the prompt prints the schema, and the model returns
`{"name": ..., "type": "object", "properties": {<the values>}, "required": [...]}`.
Before: the reader looked only at the top level, every required field read as missing and the
cage was refused with "required facts missing" although the facts had been read.
All inputs are synthetic.
"""
from __future__ import annotations

import copy

from src.archetype_schemas import ARCHETYPE_PARAM_SCHEMAS
from src.param_extract import ANSWER_SHAPE_KEY, SCHEMA_ENVELOPE, extract_parameters, validate_params_instance

ARCH = "drilled_shaft_cage"
SCHEMA = ARCHETYPE_PARAM_SCHEMAS[ARCH]

VALUES = {
    "structure_label": "PIER P1",
    "cage_depth": {"verbatim": "10'-0\"", "authority": "DESIGN", "source_ref": "SECTION"},
    "hole_diameter": "",
    "vertical_bars": [{"bar_size": "#6", "spacing": "", "distribution": "", "verbatim": "(6) #6 VERT",
                       "evidence_view": "SECTION"}],
    "rings": [{"bar_size": "#3", "spacing": "12\" O.C.", "distribution": "", "verbatim": "#3 RINGS @ 12\" O.C.",
               "evidence_view": "SECTION"}],
    "ring_od": "", "lap": "", "top_clear": "", "bottom_clear": "", "side_cover": "",
    "cover_notes": [], "notes": [],
}


def _envelope(values, **override):
    env = {k: copy.deepcopy(v) for k, v in SCHEMA.items() if not k.startswith("$")}
    env["properties"] = copy.deepcopy(values)
    env.update(override)
    return env


class _Model:
    def __init__(self, answer):
        self.answer = answer

    def _call(self, prompt, image, max_tokens, context=""):
        return copy.deepcopy(self.answer)


def _read(answer):
    return extract_parameters(_Model(answer), None, ARCH)


def _values(params):
    return {k: v for k, v in params.items() if not k.startswith("_")}


def test_the_flat_answer_is_the_reference():
    assert validate_params_instance(ARCH, VALUES) == []


def test_values_nested_in_an_echoed_schema_are_read():
    out = _read(_envelope(VALUES))
    assert _values(out["params"]) == VALUES        # before: params kept the envelope, 4 fields "missing"
    assert out["params"][ANSWER_SHAPE_KEY] == SCHEMA_ENVELOPE     # and the recovery is on record
    assert out["problems"] == []


def test_what_the_model_left_blank_stays_blank():
    out = _read(_envelope(VALUES))
    assert out["params"]["hole_diameter"] == ""    # nothing is filled in by unwrapping
    assert out["params"]["lap"] == ""


def test_a_field_missing_inside_the_envelope_is_still_reported_missing():
    values = {k: v for k, v in VALUES.items() if k != "rings"}
    out = _read(_envelope(values))
    assert f"{ARCH}: missing required field 'rings'" in out["problems"]


def test_an_invented_field_inside_the_envelope_is_still_reported():
    out = _read(_envelope({**VALUES, "spiral_pitch": "6\""}))
    assert f"{ARCH}: unknown field 'spiral_pitch'" in out["problems"]


def test_an_echoed_schema_with_no_answer_is_not_treated_as_an_answer():
    echoed = {k: copy.deepcopy(v) for k, v in SCHEMA.items() if not k.startswith("$")}
    out = _read(echoed)                            # definitions, not values
    assert "properties" in out["params"]
    assert f"{ARCH}: missing required field 'cage_depth'" in out["problems"]


def test_a_partly_echoed_schema_is_left_for_the_validator():
    values = {**VALUES, "cage_depth": copy.deepcopy(SCHEMA["properties"]["cage_depth"])}
    out = _read(_envelope(values))
    assert "properties" in out["params"] and out["problems"]


def test_values_at_both_levels_are_not_merged():
    answer = _envelope(VALUES, cage_depth="12'-0\"")   # two candidate answers: do not choose
    out = _read(answer)
    assert out["params"]["cage_depth"] == "12'-0\"" and "properties" in out["params"] and out["problems"]


def test_an_envelope_for_a_different_schema_is_left_alone():
    out = _read(_envelope(VALUES, name="rectangular_cage"))
    assert "properties" in out["params"] and out["problems"]


def test_an_envelope_that_is_not_the_schema_s_own_is_left_alone():
    out = _read(_envelope(VALUES, required=["cage_depth"]))
    assert "properties" in out["params"] and out["problems"]


def test_a_rectangular_cage_answer_unwraps_the_same_way():
    schema = ARCHETYPE_PARAM_SCHEMAS["rectangular_cage"]
    values = {"section_width": "2'-6\"", "section_depth": "2'-6\"", "cage_length": "5'-3\"",
              "longitudinal_bars": [], "ties": []}
    env = {k: copy.deepcopy(v) for k, v in schema.items() if not k.startswith("$")}
    env["properties"] = values
    out = extract_parameters(_Model(env), None, "rectangular_cage")
    assert _values(out["params"]) == values
    assert out["problems"] == validate_params_instance("rectangular_cage", values)


def test_a_flat_answer_carries_no_recovery_mark():
    assert ANSWER_SHAPE_KEY not in _read(VALUES)["params"]


def test_other_archetypes_are_not_unwrapped():
    schema = ARCHETYPE_PARAM_SCHEMAS["equipment_pad"]      # no withholding path for a recovered pad read
    env = {k: copy.deepcopy(v) for k, v in schema.items() if not k.startswith("$")}
    env["properties"] = {"pad_length": "10'-0\""}
    out = extract_parameters(_Model(env), None, "equipment_pad")
    assert "properties" in out["params"] and out["problems"]


# ── through the cage dispatcher to barlist rows ─────────────────────────────

from src.bar_takeoff import convert_barlist_to_records                      # noqa: E402
from src.engine_review import extracted_values, reconcile_withheld_cages                      # noqa: E402
from src.parametric_dispatcher import apply_parametric_solvers, prefetch_cage_params  # noqa: E402
from src.rebar_calculator import generate_full_barlist                      # noqa: E402

COMPLETE = {
    **VALUES,
    "hole_diameter": {"verbatim": "2'-0\"", "authority": "DESIGN", "source_ref": "SECTION"},
    "top_clear": {"verbatim": "3\" CLR", "authority": "DESIGN", "source_ref": "SECTION"},
    "bottom_clear": {"verbatim": "3\" CLR", "authority": "DESIGN", "source_ref": "SECTION"},
    "side_cover": {"verbatim": "3\" CLR", "authority": "DESIGN", "source_ref": "SECTION"},
    "lap": "LAP 1'-6\"",
}


def _barlist(answer):
    struct = {"structure_label": "Drilled pier cage P1", "structure_ref": "P1", "element_type": "drilled_pier_cage",
              "page_number": 1, "dimensions": {}, "rebar_callouts": []}
    fetched = prefetch_cage_params({"structures": [struct]}, None,
                                   lambda s, archetype: extract_parameters(_Model(answer), None, archetype))
    ex = apply_parametric_solvers(copy.deepcopy(fetched), None)
    review = [{"job_id": "t", "page_number": 1, **s["engine_refusal"]} for s in ex["structures"]
              if isinstance(s.get("engine_refusal"), dict)]
    recs = convert_barlist_to_records(generate_full_barlist(ex), "t", 1)
    bars, review = reconcile_withheld_cages(recs, review)
    return ([{"qty": str(b.quantity), "size": b.bar_size, "cut": b.cut_length_final or "",
              "reason": b.needs_review_reason or ""} for b in bars], review)


def test_a_flat_complete_read_releases_its_vertical_cut():
    rows, review = _barlist(COMPLETE)
    assert review == []
    assert [(r["qty"], r["cut"]) for r in rows if r["size"] == "#6"] == [("6", "9-6")]


def test_the_same_read_recovered_from_an_envelope_is_listed_for_review_and_not_solved():
    rows, review = _barlist(_envelope(COMPLETE))
    assert rows == [] and len(review) == 1                 # no row, estimate or cut from a recovered read
    item = review[0]
    assert item["status"] == "INPUT_BLOCKED"
    assert "did not follow the answer format" in item["reason"]
    assert "required facts missing" not in item["reason"]  # before: every fact reported missing
    listed = " | ".join(str(v.get("verbatim")) for v in extracted_values(item))
    for fact in ("10'-0\"", "2'-0\"", "(6) #6 VERT", "#3 RINGS @ 12\" O.C."):
        assert fact in listed, (fact, listed)              # before: nothing was listed


def test_a_recovered_read_never_reaches_the_engine_even_when_incomplete():
    rows, review = _barlist(_envelope(VALUES))             # hole_diameter blank on the drawing read
    assert rows == [] and len(review) == 1
    assert "did not follow the answer format" in review[0]["reason"]
