#!/usr/bin/env python3
"""
Vista Rebar Regression CI Guard
================================
Compares a freshly-run regression summary CSV against the locked baseline in
data/regression/regression_baseline.json and exits 1 if any key metric has dropped beyond
its allowed tolerance.

Usage
-----
  python scripts/check_regression.py \\
      --simple   out/regress_<tag>_simple/summary.csv \\
      --extended out/regress_<tag>_extended/summary.csv

Either flag is optional — pass only the suites you ran.

Exit codes
----------
  0  All metrics at or above (baseline - tolerance).  CI passes.
  1  One or more metrics regressed.  CI fails.
  2  Bad arguments / missing files.
"""

import argparse
import csv
import json
import sys
from pathlib import Path


# ── Metrics we care about ──────────────────────────────────────────────────
TRACKED_METRICS = [
    "macro_qty_size_f1",
    "micro_qty_size_f1",
    "macro_mark_f1",
    "macro_qty_size_precision",
    "macro_qty_size_recall",
]

BASELINE_PATH = Path(__file__).parent.parent / "data" / "regression" / "regression_baseline.json"


def load_summary(csv_path: Path) -> dict:
    """Read the first row of a regression summary CSV into a dict."""
    with open(csv_path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        print(f"ERROR: {csv_path} is empty.", file=sys.stderr)
        sys.exit(2)
    return rows[0]


def _fmt(val: float, baseline: float) -> str:
    delta = val - baseline
    sign = "+" if delta >= 0 else ""
    bar = "✅" if delta >= 0 else "❌"
    return f"{val:.4f}  ({sign}{delta:+.4f})  {bar}"


def check_suite(suite_name: str, csv_path: Path, baseline: dict, thresholds: dict) -> list[str]:
    """
    Compare one suite's summary CSV against its baseline dict.
    Returns a list of failure messages (empty = pass).
    """
    row = load_summary(csv_path)
    failures: list[str] = []

    print(f"\n{'─'*60}")
    print(f"  Suite: {suite_name.upper()}")
    print(f"  File:  {csv_path}")
    print(f"{'─'*60}")
    print(f"  {'Metric':<35} {'New':>8}  {'Baseline':>8}  {'Delta':>8}  Status")
    print(f"  {'─'*35} {'─'*8}  {'─'*8}  {'─'*8}  ──────")

    for metric in TRACKED_METRICS:
        if metric not in baseline:
            continue
        base_val = float(baseline[metric])

        raw = row.get(metric, "")
        if raw == "" or raw is None:
            print(f"  {metric:<35} {'N/A':>8}  {base_val:>8.4f}  {'?':>8}  ⚠️  (not in CSV)")
            continue

        new_val = float(raw)
        delta = new_val - base_val

        # Determine tolerance key
        tol_key_candidates = [
            f"{metric}_tolerance",
            f"{metric.split('_')[0]}_{metric.split('_')[1]}_f1_tolerance" if metric.endswith("f1") else None,
        ]
        tolerance = 0.02  # default
        for tk in tol_key_candidates:
            if tk and tk in thresholds:
                tolerance = float(thresholds[tk])
                break

        passed = delta >= -tolerance
        status = "✅  PASS" if passed else f"❌  FAIL  (threshold: -{tolerance:.3f})"
        print(f"  {metric:<35} {new_val:>8.4f}  {base_val:>8.4f}  {delta:>+8.4f}  {status}")

        if not passed:
            failures.append(
                f"[{suite_name}] {metric}: {new_val:.4f} < baseline {base_val:.4f} - {tolerance:.3f} = {base_val - tolerance:.4f}"
            )

    # Informational: pairs scored
    new_pairs = row.get("pairs_scored", "?")
    base_pairs = baseline.get("pairs_scored", "?")
    print(f"\n  Pairs scored: {new_pairs} (baseline: {base_pairs})")

    return failures


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Vista regression CI guard — compares summary CSVs to baseline."
    )
    parser.add_argument("--all",      type=Path, metavar="CSV", help="Combined (all) suite summary.csv path")
    parser.add_argument("--simple",   type=Path, metavar="CSV", help="Simple suite summary.csv path (legacy)")
    parser.add_argument("--extended", type=Path, metavar="CSV", help="Extended suite summary.csv path (legacy)")
    parser.add_argument(
        "--baseline", type=Path, default=BASELINE_PATH,
        metavar="JSON", help=f"Baseline JSON (default: {BASELINE_PATH})"
    )
    parser.add_argument(
        "--update-baseline", action="store_true",
        help="If all checks PASS, update the baseline JSON with the new numbers and exit 0."
    )
    args = parser.parse_args()

    if not args.all and not args.simple and not args.extended:
        parser.print_help()
        print("\nError: provide at least one of --all, --simple, or --extended.", file=sys.stderr)
        sys.exit(2)

    if not args.baseline.exists():
        print(f"ERROR: baseline file not found: {args.baseline}", file=sys.stderr)
        sys.exit(2)

    with open(args.baseline) as f:
        baseline_data = json.load(f)

    thresholds = baseline_data.get("thresholds", {})
    all_failures: list[str] = []

    suite_map = {
        "all":      (args.all,      baseline_data.get("all", {})),
        "simple":   (args.simple,   baseline_data.get("simple", {})),
        "extended": (args.extended, baseline_data.get("extended", {})),
    }

    new_values: dict[str, dict] = {}
    for suite_name, (csv_path, suite_baseline) in suite_map.items():
        if csv_path is None:
            continue
        if not csv_path.exists():
            print(f"ERROR: {csv_path} not found.", file=sys.stderr)
            sys.exit(2)
        failures = check_suite(suite_name, csv_path, suite_baseline, thresholds)
        all_failures.extend(failures)

        # Capture new values for optional baseline update
        row = load_summary(csv_path)
        new_values[suite_name] = {
            m: float(row[m]) for m in TRACKED_METRICS if m in row and row[m] != ""
        }
        if "pairs_scored" in row:
            new_values[suite_name]["pairs_scored"] = int(row["pairs_scored"])

    print(f"\n{'═'*60}")
    if all_failures:
        print(f"\n  ❌  REGRESSION DETECTED — {len(all_failures)} metric(s) dropped:\n")
        for msg in all_failures:
            print(f"     • {msg}")
        print(
            "\n  To fix: review recent changes, run ./run_regression.sh to confirm,"
            "\n  then either revert the regression or (if intentional) update the"
            "\n  baseline: python scripts/check_regression.py --update-baseline ...\n"
        )
        sys.exit(1)
    else:
        print("\n  ✅  All metrics at or above baseline. CI guard passed.\n")

        if args.update_baseline:
            # Write new values back to baseline JSON
            updated = dict(baseline_data)
            for suite_name, vals in new_values.items():
                if suite_name in updated:
                    updated[suite_name].update(vals)
            with open(args.baseline, "w") as f:
                json.dump(updated, f, indent=2)
            print(f"  📝  Baseline updated: {args.baseline}\n")

        sys.exit(0)


if __name__ == "__main__":
    main()
