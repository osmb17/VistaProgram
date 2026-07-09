"""
Tests for the archetype closed-loop eval harness (src/archetype_eval.py).

These lock the harness MECHANICS — not the current template accuracy. The
harness exists precisely to measure where the deterministic engine does and
does not reproduce gold; asserting a specific F1 for the real seed cases would
bake today's template gaps into the test. Instead we prove:

  1. Self-consistency: when gold is built FROM the engine's own output, the
     harness scores a perfect 1.0 — i.e. the scorer is correct.
  2. Structure: every result carries the documented keys.
  3. Graceful handling of unknown templates and missing gold.

No API calls, no PDF rendering — pure deterministic, fast.
"""

from __future__ import annotations

import csv

from src.archetype_eval import (
    ArchetypeCase,
    _gen_signatures,
    _NullLog,
    evaluate_archetype_case,
)


_CAGE_PARAMS = {
    "cage_depth_ft": 5.0,
    "hole_diameter_ft": 3.0,
    "vert_bar_size": "#5",
    "vert_count": 4.0,
    "ring_spacing_in": 16.0,
    "has_confinement_zone": 0.0,
}


def _generate(template_name: str, params: dict):
    from vistadetail.engine.calculator import generate_barlist
    from vistadetail.engine.templates import TEMPLATE_REGISTRY

    template = TEMPLATE_REGISTRY[template_name]
    return generate_barlist(template, dict(params), _NullLog(), call_ai=False)


def test_harness_scores_perfect_on_self_consistent_gold(tmp_path):
    # Build a gold CSV directly from the engine's own output → the harness must
    # report F1 == 1.0. This proves scoring is correct independent of whether
    # the real golds happen to match the templates.
    bars = _generate("Drilled Shaft Cage", _CAGE_PARAMS)
    assert bars, "engine should produce cage bars"

    gold = tmp_path / "self.gold.csv"
    with open(gold, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Quantity", "BarSize", "BarMark"])
        for b in bars:
            w.writerow([b.qty, b.size, b.mark])

    case = ArchetypeCase(
        label="self_consistency",
        template_name="Drilled Shaft Cage",
        params=_CAGE_PARAMS,
        gold_pdf=str(gold),
    )
    res = evaluate_archetype_case(case)
    assert res["status"] == "ok"
    assert res["qty_size_f1"] == 1.0
    assert res["qty_size_precision"] == 1.0
    assert res["qty_size_recall"] == 1.0


def test_result_has_documented_keys(tmp_path):
    bars = _generate("Drilled Shaft Cage", _CAGE_PARAMS)
    gold = tmp_path / "g.gold.csv"
    with open(gold, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Quantity", "BarSize", "BarMark"])
        for b in bars:
            w.writerow([b.qty, b.size, b.mark])

    res = evaluate_archetype_case(
        ArchetypeCase("k", "Drilled Shaft Cage", _CAGE_PARAMS, str(gold))
    )
    for key in (
        "label", "template", "gold_pdf", "status", "gen_rows",
        "gen_qty_size_items", "gold_qty_size_items",
        "qty_size_precision", "qty_size_recall", "qty_size_f1",
        "bend_dim_flagged", "gen_signatures", "gold_signatures", "error",
    ):
        assert key in res, f"missing result key: {key}"


def test_unknown_template_is_reported_not_raised():
    res = evaluate_archetype_case(
        ArchetypeCase("bad", "No Such Template", {}, "whatever.pdf")
    )
    assert res["status"] == "unknown_template"
    assert res["qty_size_f1"] == 0.0


def test_missing_gold_is_reported_not_raised():
    res = evaluate_archetype_case(
        ArchetypeCase(
            "nogold", "Drilled Shaft Cage", _CAGE_PARAMS,
            "data/gold/barlistexpected/__does_not_exist__.pdf",
        )
    )
    assert res["status"] == "gold_missing"
    # Engine still ran, so generated rows are reported even without gold.
    assert res["gen_rows"] > 0


def test_gen_signatures_counts_qty_size_multiset():
    bars = _generate("Drilled Shaft Cage", _CAGE_PARAMS)
    counter, _marks = _gen_signatures(bars)
    # Every signature key is a (qty:int, size:'#N') pair.
    for (qty, size), n in counter.items():
        assert isinstance(qty, int) and qty > 0
        assert size.startswith("#")
        assert n >= 1
