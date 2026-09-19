"""
Tests for src/param_extract.py — the perception layer's contract enforcement.

Locks:
  - normalize_dim handles the notations on real sheets (incl. signed EL)
  - validate_params_instance catches invented fields, dropped required
    fields, and malformed callouts
  - detect_conflicts fires on the REAL Yara #6-vs-#8 wall-horizontal case
    (loaded from data/gold/yara/yara_params.json) and stays quiet on
    agreeing callouts and on special_bars
  - extract_parameters wires prompt -> extractor._call -> validation,
    provider-agnostically (stub extractor, no network)

No API calls — pure deterministic, fast.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.param_extract import (
    build_extraction_prompt,
    detect_conflicts,
    extract_parameters,
    normalize_dim,
    validate_params_instance,
)

REPO = Path(__file__).resolve().parent.parent
YARA = json.loads((REPO / "data/gold/yara/yara_params.json").read_text())


# ── normalize_dim ──────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "verbatim,inches",
    [
        ("13'-2\"", 158.0),
        ("1'-6\"", 18.0),
        ("10\" O.C.", 10.0),
        ("8-6", 102.0),
        ("3ft", 36.0),
        ("EL. -4'-8\"", -56.0),
        ("EL. 0'-1\"", 1.0),
        ("2'-10\"", 34.0),
        ("24\" I.D.", 24.0),
        ("3.5\"", 3.5),
        ("", None),
        (None, None),
        ("SEE NOTE 3", None),  # no dimension -> None, never a guess
    ],
)
def test_normalize_dim(verbatim, inches):
    assert normalize_dim(verbatim) == inches


# ── instance validation ────────────────────────────────────────────────────

def test_yara_gold_instance_conforms():
    assert validate_params_instance("rect_vault", YARA) == []


def test_unknown_field_is_caught():
    inst = dict(YARA)
    inst["invented_field"] = "x"
    problems = validate_params_instance("rect_vault", inst)
    assert any("unknown field 'invented_field'" in p for p in problems)


def test_missing_required_is_caught():
    inst = {k: v for k, v in YARA.items() if k != "wall_vertical"}
    problems = validate_params_instance("rect_vault", inst)
    assert any("missing required field 'wall_vertical'" in p for p in problems)


def test_malformed_callout_is_caught():
    inst = json.loads(json.dumps(YARA))
    inst["floor_mat"][0].pop("verbatim")
    inst["floor_mat"][0]["made_up"] = 1
    problems = validate_params_instance("rect_vault", inst)
    assert any("floor_mat[0]" in p and "verbatim" in p for p in problems)
    assert any("floor_mat[0]" in p and "made_up" in p for p in problems)


def test_enum_violation_is_caught():
    inst = json.loads(json.dumps(YARA))
    inst["penetrations"][0]["member"] = "chimney"
    problems = validate_params_instance("rect_vault", inst)
    assert any("penetrations[0].member" in p for p in problems)


# ── conflict detection ─────────────────────────────────────────────────────

def test_yara_wall_horizontal_conflict_detected():
    # The real case: SECTION A-A read #6, SECTION B-B read #8.
    conflicts = detect_conflicts("rect_vault", YARA)
    assert any(c.startswith("wall_horizontal: bar size conflict") for c in conflicts)
    # agreeing members stay quiet
    assert not any(c.startswith("wall_vertical") for c in conflicts)
    assert not any(c.startswith("floor_mat") for c in conflicts)


def test_special_bars_never_conflict():
    inst = json.loads(json.dumps(YARA))
    inst["special_bars"].append(
        {"bar_size": "#4", "spacing": "", "distribution": "",
         "verbatim": "x", "evidence_view": "PLAN"}
    )
    conflicts = detect_conflicts("rect_vault", inst)
    assert not any(c.startswith("special_bars") for c in conflicts)


def test_spacing_conflict_detected():
    inst = json.loads(json.dumps(YARA))
    inst["floor_mat"][1]["spacing"] = "12\" O.C."
    conflicts = detect_conflicts("rect_vault", inst)
    assert any(c.startswith("floor_mat: spacing conflict") for c in conflicts)


# ── extraction wiring (stub extractor, provider-agnostic) ──────────────────

class _StubExtractor:
    """Anything with the ClaudeExtractor._call contract fits the seam."""

    def __init__(self, response):
        self.response = response
        self.calls = []

    def _call(self, prompt, image, max_tokens, context=""):
        self.calls.append({"prompt": prompt, "max_tokens": max_tokens,
                           "context": context})
        return self.response


def test_extract_parameters_flags_yara_conflict():
    stub = _StubExtractor(json.loads(json.dumps(YARA)))
    result = extract_parameters(stub, image=None, archetype="rect_vault", schema_version=1)
    assert result["problems"] == []
    assert result["conflicts"], "the #6-vs-#8 conflict must surface"
    assert result["needs_review"] is True
    # prompt carried the schema and the no-guessing rules
    prompt = stub.calls[0]["prompt"]
    assert "rect_vault" in prompt
    assert "VERBATIM" in prompt.upper()
    assert "Do not pick one" in prompt
    assert stub.calls[0]["context"] == "params:rect_vault"


def test_extract_parameters_clean_instance_no_review():
    inst = json.loads(json.dumps(YARA))
    inst["wall_horizontal"] = [inst["wall_horizontal"][0]]  # remove conflict
    stub = _StubExtractor(inst)
    result = extract_parameters(stub, image=None, archetype="rect_vault", schema_version=1)
    assert result["problems"] == []
    assert result["conflicts"] == []
    assert result["needs_review"] is False


def test_unknown_archetype_raises():
    with pytest.raises(KeyError):
        extract_parameters(_StubExtractor({}), None, "castle")


def test_prompt_embeds_schema_for_every_archetype():
    for name in ("rect_vault", "drilled_shaft_cage", "equipment_pad"):
        p = build_extraction_prompt(name)
        assert name in p and "additionalProperties" in p
