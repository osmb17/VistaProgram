"""
Gold-pair replay regression: real params instances → bridge → engine solver.

These pin the CURRENT deterministic output of the params→solver path for the
two gold pairs we own, so any change to the bridge, the adapters, or the
vendored engine templates shows up as a deliberate diff — not silent drift.

The pinned numbers are NOT all "correct" yet. Where the engine differs from
the fabricator gold, that gap is documented in docs/DANE_QUESTIONS.md and
asserted here AS THE GAP. When Dane's conventions land and a template starts
producing the gold numbers, these pins will fail — that's the tripwire to
update them (and celebrate).

No API calls — pure deterministic, fast.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from src.param_extract import detect_conflicts, validate_params_instance
from src.param_solver_bridge import params_to_solver_dims
from src.parametric_plans import solve_by_code

REPO_ROOT = Path(__file__).resolve().parent.parent
YARA_PARAMS = REPO_ROOT / "data/gold/yara/yara_params.json"
PAD_PARAMS = REPO_ROOT / "data/gold/params/1.s3.concrete.pad.equipment_pad.json"


def _load(path: Path) -> dict:
    raw = json.loads(path.read_text())
    return {k: v for k, v in raw.items() if not k.startswith("_")}


def _signatures(rows: list) -> Counter:
    sig: Counter = Counter()
    for r in rows:
        qty = r.get("quantity") or r.get("Quantity")
        size = r.get("bar_size") or r.get("BarSize")
        if qty and size:
            sig[(int(float(qty)), str(size))] += 1
    return sig


# ── Yara Port Hueneme vault (rect_vault → VISTA_RECT_VAULT) ──────────────────

def test_yara_params_validate_with_known_section_conflict():
    inst = _load(YARA_PARAMS)
    assert validate_params_instance("rect_vault", inst) == []
    conflicts = detect_conflicts("rect_vault", inst)
    # The drawings genuinely disagree: Section A-A says #6 horiz, B-B says #8.
    # Detecting this is a feature — pin that it stays detected.
    assert len(conflicts) == 1
    assert "wall_horizontal" in conflicts[0]
    assert "#6" in conflicts[0] and "#8" in conflicts[0]


def test_yara_bridge_derives_height_from_elevations():
    dims = params_to_solver_dims("VISTA_RECT_VAULT", _load(YARA_PARAMS))
    # overall_height is blank on the drawing; EL 0'-1" − EL −4'-8" = 4'-9".
    assert dims["overall_height_ft"] == pytest.approx(4.75)
    assert dims["L_ft"] == pytest.approx(13.1667, abs=1e-3)
    assert dims["W_ft"] == pytest.approx(7.0)
    assert dims["T_in"] == pytest.approx(18.0)
    assert dims["floor_thickness_in"] == pytest.approx(12.0)
    assert dims["wall_vert_size"] == "#8"
    assert dims["wall_vert_spacing_in"] == pytest.approx(10.0)
    assert dims["wall_horiz_size"] == "#6"   # first (A-A) callout wins; conflict flagged above
    assert dims["wall_horiz_spacing_in"] == pytest.approx(12.0)
    assert dims["floor_bar_size"] == "#8"
    assert dims["floor_spacing_in"] == pytest.approx(10.0)


def test_yara_solver_output_pinned_draft_behavior():
    dims = params_to_solver_dims("VISTA_RECT_VAULT", _load(YARA_PARAMS))
    result = solve_by_code("VISTA_RECT_VAULT", dims)
    assert result is not None
    rows = result.bar_rows
    # Current DRAFT template output. Dane's gold differs per DANE_QUESTIONS
    # A1-A11 (125 verts vs 100, 46/28 mats vs 32/18, 33+33 horiz vs 20+20,
    # plus 4 shop-extra groups the draft deliberately does not emit).
    assert _signatures(rows) == Counter({
        (32, "#8"): 1,   # floor mat transverse T&B
        (18, "#8"): 1,   # floor mat longitudinal T&B
        (100, "#8"): 1,  # wall verticals EF
        (20, "#6"): 2,   # wall horizontals EF, long + short walls
    }), "Yara draft pins moved — deliberate template/conventions change? Update pins + DANE_QUESTIONS."
    # Every draft row must stay visibly review-flagged until conventions land.
    assert all("DRAFT" in (r.get("notes") or "") for r in rows)


# ── AT&T pad, 1.s3 (equipment_pad → VISTA_EQUIPMENT_PAD) ─────────────────────

def test_pad_params_validate_clean():
    inst = _load(PAD_PARAMS)
    assert validate_params_instance("equipment_pad", inst) == []
    assert detect_conflicts("equipment_pad", inst) == []


def test_pad_bridge_dims_exact():
    dims = params_to_solver_dims("VISTA_EQUIPMENT_PAD", _load(PAD_PARAMS))
    assert dims["L_ft"] == pytest.approx(8.5)
    assert dims["W_ft"] == pytest.approx(4.0833, abs=1e-3)
    assert dims["T_in"] == pytest.approx(6.0)


def test_pad_solver_output_pinned_and_gap_documented():
    dims = params_to_solver_dims("VISTA_EQUIPMENT_PAD", _load(PAD_PARAMS))
    result = solve_by_code("VISTA_EQUIPMENT_PAD", dims)
    assert result is not None
    gen = _signatures(result.bar_rows)
    # Since 2026-10-23 the pad plan runs the Classic Slab on Grade engine. This pad's
    # thickened edge turns the mat bars down, but footing_depth 1'-0" does not say it
    # is the depth below the slab (total 16"), and its AT&T wording cannot select a
    # count rule. The bridge therefore marks it _withhold (the dispatcher keeps it out
    # of the barlist) and passes no edge depth. Forced through the engine here, the
    # rows keep the drawn #4 and Classic's unclassified count, with BLANK hook legs and
    # review flags. (Old template: 4 + 8 straight #4, unflagged.)
    assert dims["_withhold"] and "hooked_edge_depth_in" not in dims
    assert "structure_family" not in dims
    assert gen == Counter({(4, "#4"): 1, (8, "#4"): 1}), (
        "Pad pins moved — update pins + DANE_QUESTIONS B13-15."
    )
    assert all(row.get("dim_a") is None and row.get("dim_g") is None for row in result.bar_rows)
    assert all(row.get("needs_review") and "hook leg is unresolved" in row.get("needs_review_reason", "")
               for row in result.bar_rows)
    # The documented gap (DANE_QUESTIONS B13-15): Dane's gold barlist for this
    # pad is 6 & 10 HOOKED mat bars (0'-10\" returns into the thickened edge)
    # plus 2+2 footing bars — zero overlap with the straight-bar output today.
    gold = Counter({(6, "#4"): 1, (10, "#4"): 1, (2, "#4"): 2})
    assert sum((gen & gold).values()) == 0, (
        "Engine output now overlaps the pad gold — the B13-15 gap is closing. "
        "Rewrite this test to assert the overlap instead of the gap."
    )
