"""A spiral cut built on the engine's default finishing turns is not fabrication-ready.

Real case (a sibling of the G06 drilled pier, 2026-11-15): one read missed the
printed "1 1/2 TURNS" and end-hook notes. The engine fell back to its company
default of 2 turns each end and RELEASED 270'-2" as cut-ready. The number
matched the estimator's sheet only by coincidence: the drawing prints a
different turn count.

The finishing turns are a direct term of the spiral's cut length. A default
nobody confirmed may show as an estimate; it may not release the cut.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from src.cage_engine import CLASSIC_ROW_KEY, SHOP_DEFAULT_TOKEN, solve_circular_cage
from src.param_solver_bridge import params_to_solver_dims

FIX = Path(__file__).parent / "fixtures" / "g06_arrellanes" / "vision_structure.json"


def _strip(obj, words):
    """The same read with every note naming one of ``words`` removed (what the model missed)."""
    if isinstance(obj, dict):
        return {k: _strip(v, words) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_strip(v, words) for v in obj
                if not (isinstance(v, str) and any(w in v.upper() for w in words))]
    if isinstance(obj, str) and any(w in obj.upper() for w in words):
        return "SPIRAL #4 @ 3\" SPACING" if "SPIRAL" in obj.upper() else ""
    return obj


def _spiral(params):
    rows = solve_circular_cage(params_to_solver_dims("CAGE_DRILLED_PIER", params))
    return next(r[CLASSIC_ROW_KEY] for r in rows if r[CLASSIC_ROW_KEY]["row"]["shape"] == "SPI")


def _params():
    return copy.deepcopy(json.loads(FIX.read_text())["cage_params"])


def test_default_turns_withhold_the_spiral_cut():
    payload = _spiral(_strip(_params(), ("TURN", "HOOK")))
    assert payload["provenance"]["spiral_end_turns"]["class"] == "COMPANY_STANDARD"   # the read really lost the turns
    w = payload["fabrication_withheld"]
    assert w and w["token"] == SHOP_DEFAULT_TOKEN and w["field"] == "spiral_end_turns"
    assert "finishing turns" in w["why"]


def test_printed_turns_do_not_trip_the_default_rule():
    payload = _spiral(_strip(_params(), ("HOOK",)))           # turns printed, no unmodelled hook
    assert payload["provenance"]["spiral_end_turns"]["class"] == "OBSERVED"
    w = payload.get("fabrication_withheld") or {}
    assert w.get("field") != "spiral_end_turns"


# Written before the spiral hook tails and the 2-turn convention were applied (2026-11-22): these pin the
# mechanisms that still apply when no confirmed rule covers a spiral (an unmodelled printed hook, a default
# turn count). The rules are covered in tests/test_spiral_finish_geometry.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("no_spiral_shop_rules")
