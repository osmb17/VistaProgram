#!/usr/bin/env python3
"""
Did the bbox prompt edit change WHAT was extracted? (measurement B)

The bbox instruction is supposed to affect localization only. This compares
the semantic fields of two runs of the same cases and reports any drift, so
"coverage went up" can never be reported without knowing what it cost.

    python3 tools/bbox_semantic_diff.py out/exp_bbox_before out/exp_bbox_after
    python3 tools/bbox_semantic_diff.py out/exp_bbox_after --dump s.json

Rows are compared as multisets of (BarMark, BarSize, Quantity, Spacing,
StructureRef) per case — the extraction is not order-stable, and row order is
not a semantic property.

This is a DRIFT check against a prior run, not an accuracy check against
verified gold. It cannot tell you the extraction is correct, only whether it
changed.
"""

from __future__ import annotations

import argparse
import collections
import csv
import glob
import json
import os
import sys
from typing import Any, Dict, List, Tuple

FIELDS = ("BarMark", "BarSize", "Quantity", "Spacing", "StructureRef")


def signature(row: Dict[str, str]) -> Tuple[str, ...]:
    out = []
    for field in FIELDS:
        value = str(row.get(field) or "").strip()
        out.append("" if value.lower() == "nan" else value)
    return tuple(out)


def load_run(run_dir: str) -> Dict[str, collections.Counter]:
    cases: Dict[str, collections.Counter] = {}
    for path in sorted(glob.glob(os.path.join(run_dir, "*", "barlist.csv"))):
        case = os.path.basename(os.path.dirname(path))
        with open(path, newline="") as fh:
            cases[case] = collections.Counter(signature(r) for r in csv.DictReader(fh))
    return cases


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("runs", nargs="+", help="one run dir to dump, or two to diff")
    ap.add_argument("--dump", default=None)
    args = ap.parse_args(argv)

    if len(args.runs) == 1:
        run = load_run(args.runs[0])
        rows = sum(sum(c.values()) for c in run.values())
        print(f"\n{args.runs[0]}: {len(run)} cases, {rows} rows")
        for case, counter in sorted(run.items()):
            print(f"  {sum(counter.values()):3d}  {case}")
        if args.dump:
            with open(args.dump, "w") as fh:
                json.dump({c: sorted(map(list, k)) for c, k in run.items()}, fh, indent=1)
            print(f"wrote {args.dump}")
        return 0

    before, after = load_run(args.runs[0]), load_run(args.runs[1])
    shared = sorted(set(before) & set(after))
    if not shared:
        print("no cases in common", file=sys.stderr)
        return 2

    changed: List[str] = []
    b_rows = a_rows = 0
    print(f"\n=== semantic drift: {args.runs[0]} -> {args.runs[1]} ===")
    for case in shared:
        b, a = before[case], after[case]
        b_rows += sum(b.values())
        a_rows += sum(a.values())
        gone, added = b - a, a - b
        if not gone and not added:
            print(f"  same    {sum(a.values()):3d} rows  {case}")
            continue
        changed.append(case)
        print(f"  CHANGED {sum(b.values())} -> {sum(a.values())} rows  {case}")
        for sig in sorted(gone):
            print(f"      - {dict(zip(FIELDS, sig))}")
        for sig in sorted(added):
            print(f"      + {dict(zip(FIELDS, sig))}")

    only = (set(before) ^ set(after))
    print(f"\ncases compared     {len(shared)}"
          f"\ncases unchanged    {len(shared) - len(changed)}"
          f"\ncases changed      {len(changed)}"
          f"\nrow count          {b_rows} -> {a_rows}")
    if only:
        print(f"cases in one run only: {sorted(only)}")
    print("\nVERDICT: " + ("semantics unchanged" if not changed
                           else f"semantic drift in {len(changed)} case(s) — investigate before accepting"))
    print("(drift vs the prior run, not accuracy vs verified gold)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
