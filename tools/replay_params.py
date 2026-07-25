"""
Replay a hand- or Claude-authored archetype params JSON through the
schema-validation → bridge → solver path, with an optional gold comparison.

This is the "vision through Claude-in-session" testing loop: a human or an
interactive Claude reads the drawing and writes the params instance (the same
JSON the production extractor would emit under build_extraction_prompt), and
this script runs everything downstream deterministically — zero API.

Usage:
    python -m tools.replay_params --plan VISTA_RECT_VAULT --params params.json
    python -m tools.replay_params --plan VISTA_EQUIPMENT_PAD --params p.json \
        --gold data/gold/barlistexpected/somejob.gold.csv

Exit code 0 always (it's a report, not a gate); read the output.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src.archetype_schemas import ARCHETYPE_PARAM_SCHEMAS  # noqa: E402
from src.param_extract import detect_conflicts, validate_params_instance  # noqa: E402
from src.param_solver_bridge import archetype_for_plan, params_to_solver_dims  # noqa: E402
from src.parametric_plans import solve_by_code  # noqa: E402


def _signatures(rows: list) -> Counter:
    """(qty, size) signature counter — same key shape as the regression scorer,
    so the intersection with _extract_expected_signatures is apples-to-apples."""
    sig: Counter = Counter()
    for r in rows:
        qty = r.get("quantity") or r.get("Quantity")
        size = r.get("bar_size") or r.get("BarSize") or r.get("size")
        if qty and size:
            sig[(int(float(qty)), str(size))] += 1
    return sig


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--plan", required=True, help="Solver plan code, e.g. VISTA_RECT_VAULT")
    ap.add_argument("--params", required=True, help="Path to params instance JSON")
    ap.add_argument("--gold", help="Optional gold CSV/PDF for signature comparison")
    args = ap.parse_args()

    params = json.loads(Path(args.params).read_text())
    # Strip commentary keys ("_comment", "_schema", ...) before validation.
    instance = {k: v for k, v in params.items() if not k.startswith("_")}

    archetype = archetype_for_plan(args.plan)
    print(f"plan={args.plan}  archetype={archetype}")
    if archetype is None:
        print("!! plan has no mapped archetype — bridge cannot run")
        return
    if archetype not in ARCHETYPE_PARAM_SCHEMAS:
        print(f"!! archetype {archetype!r} missing from schemas")
        return

    problems = validate_params_instance(archetype, instance)
    conflicts = detect_conflicts(archetype, instance)
    print(f"schema problems ({len(problems)}):")
    for p in problems:
        print(f"   - {p}")
    print(f"cross-view conflicts ({len(conflicts)}):")
    for c in conflicts:
        print(f"   - {c}")

    dims = params_to_solver_dims(args.plan, instance)
    print(f"solver dims: {json.dumps(dims, indent=2)}")

    result = solve_by_code(args.plan, dims)
    if result is None:
        print("!! solver refused (missing required inputs) — see log above")
        return

    rows = result.bar_rows
    print(f"\nsolver produced {len(rows)} row(s)  [conf={result.confidence}]")
    for r in rows:
        qty = r.get("quantity") or r.get("Quantity")
        size = r.get("bar_size") or r.get("BarSize")
        mark = r.get("bar_mark") or r.get("BarMark") or ""
        length = r.get("length") or r.get("Length") or r.get("cut_length") or ""
        loc = r.get("location") or r.get("Location") or r.get("notes") or ""
        flag = " [REVIEW]" if r.get("needs_review") else ""
        print(f"   {str(mark):>6}  {qty:>4} x {size:<4} len={length}  {loc}{flag}")

    if args.gold:
        from src.regression import _extract_expected_signatures
        gold_sigs, _ = _extract_expected_signatures(Path(args.gold))
        gen_sigs = _signatures(rows)
        inter = sum((gold_sigs & gen_sigs).values())
        gen_n, gold_n = sum(gen_sigs.values()), sum(gold_sigs.values())
        prec = inter / gen_n if gen_n else 0.0
        rec = inter / gold_n if gold_n else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        print(f"\ngold comparison vs {args.gold}")
        print(f"   generated: {sorted(gen_sigs.elements())}")
        print(f"   gold:      {sorted(gold_sigs.elements())}")
        print(f"   qty-size precision={prec:.2f} recall={rec:.2f} f1={f1:.2f}")


if __name__ == "__main__":
    main()
