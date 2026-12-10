"""
Gold candidates from the correction bank.

Turns the rows a human corrected or confirmed into one candidate gold CSV per
job, in the column layout src/regression.py reads (Quantity, BarSize, BarMark,
plus Location and Description for the reviewer).

These are CANDIDATES, never gold:
- They are written under out/, not data/gold, and are named
  `<job>.candidate.gold.csv`. regression.py only picks up `<pdf>.gold.csv`, so
  nothing scores against one until a person has checked it and renamed it.
- Only rows a human touched are included. A job with unreviewed rows would
  score those as false positives, so complete the file before using it.
- A `Label` column (`corrected` / `confirmed`) and the bank `RowKey` are kept
  so the reviewer can see which rows changed. regression.py ignores them.

CLI
---
    python -m src.gold_candidates --out out/gold_candidates [--bank-dir DIR]
"""

from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path
from typing import Dict, List, Optional

from .correction_capture import TakeoffCaptureStore

COLUMNS = ["Quantity", "BarSize", "BarMark", "Location", "Description", "Label", "RowKey"]


def _safe_name(job_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(job_id)).strip("._") or "job"


def write_gold_candidates(out_dir: Path, bank_dir: Optional[Path] = None) -> List[Path]:
    """Write one candidate CSV per job that has human-labeled rows. Returns paths."""
    pairs = TakeoffCaptureStore(bank_dir).export_training_pairs()
    by_job: Dict[str, List[dict]] = {}
    for p in pairs:
        row = p["corrected"] if p["label"] == "corrected" and p.get("corrected") else p["predicted"]
        by_job.setdefault(str(p["job_id"]), []).append({
            "Quantity": row.get("Quantity"),
            "BarSize": row.get("BarSize"),
            "BarMark": row.get("BarMark"),
            "Location": row.get("Location"),
            "Description": row.get("Description"),
            "Label": p["label"],
            "RowKey": p["row_key"],
        })

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    for job_id, rows in sorted(by_job.items()):
        path = out_dir / f"{_safe_name(job_id)}.candidate.gold.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS)
            w.writeheader()
            for r in rows:
                w.writerow({k: ("" if v is None else v) for k, v in r.items()})
        written.append(path)
    return written


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Write candidate gold CSVs from the correction bank.")
    ap.add_argument("--out", default="out/gold_candidates")
    ap.add_argument("--bank-dir", default=None, help="override VISTA_CAPTURE_DIR")
    args = ap.parse_args(argv)
    paths = write_gold_candidates(Path(args.out), Path(args.bank_dir) if args.bank_dir else None)
    for p in paths:
        print(p)
    print(f"{len(paths)} candidate file(s). Review and complete each before using it as gold.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
