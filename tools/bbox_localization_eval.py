#!/usr/bin/env python3
"""
Localization quality for row_bbox (Track B6-prep experiment, measurement A).

Scores boxes, not just their presence. Coverage alone is not success: a model
that returns the whole detail for every row scores 100% coverage and is
useless, so oversized and out-of-bounds boxes are counted separately and a
run is only "good" if coverage rises while those stay flat.

Entirely offline — reads finished job directories. Run it on a before/after
pair:

    python3 tools/bbox_localization_eval.py out/exp_bbox_before/* --label before
    python3 tools/bbox_localization_eval.py out/exp_bbox_after/*  --label after

Thresholds are stated, not tuned: they exist to name failure modes, and the
per-case table is there so a human can check the calls.
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

try:
    from PIL import Image
except ImportError:  # pragma: no cover - reporting tool
    Image = None  # type: ignore

# A box covering more of the page than this is treated as a whole-detail
# fallback rather than row evidence. Measured basis: across 647 boxes from the
# high-coverage March runs the largest was 4.6% of page area, so 25% is far
# outside anything the good runs produced.
OVERSIZE_PAGE_FRACTION = 0.25
# Below this a box cannot contain a readable callout at typical render DPI.
TINY_PIXEL_AREA = 400


def page_size(job_dir: str, page: str) -> Optional[Tuple[int, int]]:
    if Image is None:
        return None
    for pattern in (f"{job_dir}/pages/page_{page}*.png", f"{job_dir}/pages/*{page}*.png"):
        for path in sorted(glob.glob(pattern)):
            try:
                with Image.open(path) as im:
                    return im.size
            except Exception:
                continue
    return None


def parse_box(raw: str) -> Optional[Tuple[int, int, int, int]]:
    parts = [p for p in str(raw).replace(";", ",").split(",") if p.strip()]
    if len(parts) < 4:
        return None
    try:
        x, y, w, h = (int(float(p)) for p in parts[:4])
    except ValueError:
        return None
    return x, y, w, h


def score_job(job_dir: str) -> Dict[str, Any]:
    path = os.path.join(job_dir, "barlist.csv")
    if not os.path.exists(path):
        return {}
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh))

    out: Dict[str, Any] = {
        "case": os.path.basename(job_dir.rstrip("/")),
        "rows": len(rows), "with_box": 0, "null_box": 0, "malformed": 0,
        "out_of_bounds": 0, "oversized": 0, "tiny": 0, "unmeasurable": 0,
        "areas": [],
    }
    for row in rows:
        raw = (row.get("BBox") or "").strip()
        if raw.lower() in ("", "nan", "none"):
            out["null_box"] += 1
            continue
        box = parse_box(raw)
        if box is None or box[2] <= 0 or box[3] <= 0:
            out["malformed"] += 1
            continue
        out["with_box"] += 1
        x, y, w, h = box
        if w * h < TINY_PIXEL_AREA:
            out["tiny"] += 1
        size = page_size(job_dir, str(row.get("PageNumber") or "1"))
        if not size:
            out["unmeasurable"] += 1
            continue
        W, H = size
        if x < 0 or y < 0 or x + w > W or y + h > H:
            out["out_of_bounds"] += 1
        frac = (w * h) / float(W * H)
        out["areas"].append(frac)
        if frac > OVERSIZE_PAGE_FRACTION:
            out["oversized"] += 1
    return out


def percentile(values: List[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[int(q * (len(ordered) - 1))]


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("job_dirs", nargs="+", help="finished job output directories")
    ap.add_argument("--label", default="run")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)

    per_case = [s for s in (score_job(d) for d in args.job_dirs) if s]
    if not per_case:
        print("no job directories with a barlist.csv", file=sys.stderr)
        return 2

    total: Dict[str, Any] = {k: 0 for k in
                             ("rows", "with_box", "null_box", "malformed",
                              "out_of_bounds", "oversized", "tiny", "unmeasurable")}
    areas: List[float] = []
    for case in per_case:
        for key in total:
            total[key] += case[key]
        areas.extend(case["areas"])

    rows = max(total["rows"], 1)
    print(f"\n=== bbox localization · {args.label} · {len(per_case)} cases ===")
    print(f"rows                {total['rows']}")
    print(f"coverage            {total['with_box']}/{total['rows']} "
          f"({100 * total['with_box'] / rows:.1f}%)")
    print(f"null bbox           {total['null_box']} ({100 * total['null_box'] / rows:.1f}%)")
    print(f"malformed           {total['malformed']}")
    print(f"out of bounds       {total['out_of_bounds']}")
    print(f"oversized (>{int(OVERSIZE_PAGE_FRACTION * 100)}% page) {total['oversized']}")
    print(f"tiny (<{TINY_PIXEL_AREA}px area)  {total['tiny']}")
    print(f"unmeasurable        {total['unmeasurable']} (no page image)")
    if areas:
        print(f"box area as fraction of page: p10={percentile(areas, .1):.4f} "
              f"median={percentile(areas, .5):.4f} p90={percentile(areas, .9):.4f} "
              f"max={max(areas):.4f}")

    print("\nper case:")
    for case in sorted(per_case, key=lambda c: c["case"]):
        flags = []
        for key, mark in (("malformed", "MALFORMED"), ("out_of_bounds", "OOB"),
                          ("oversized", "OVERSIZED"), ("tiny", "TINY")):
            if case[key]:
                flags.append(f"{mark}={case[key]}")
        print(f"  {case['with_box']:3d}/{case['rows']:3d}  {case['case']:52s} "
              f"{' '.join(flags)}")

    if args.json_out:
        with open(args.json_out, "w") as fh:
            json.dump({"label": args.label, "total": total, "cases": per_case}, fh, indent=1)
        print(f"\nwrote {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
