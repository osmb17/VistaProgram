from __future__ import annotations
import argparse
from pathlib import Path
from typing import List, Optional
from .pipeline import run
from .regression import run_regression

def parse_pages(s: str) -> Optional[List[int]]:
    if not s:
        return None
    out=[]
    for part in s.split(","):
        part=part.strip()
        if "-" in part:
            a,b = part.split("-",1)
            out.extend(range(int(a), int(b)+1))
        else:
            out.append(int(part))
    return sorted(set(out))

def main():
    ap = argparse.ArgumentParser(description="Vista Steel Milestone 1 – Dual-mode structure extraction")
    sub = ap.add_subparsers(dest="cmd", required=True)

    rp = sub.add_parser("run", help="Run pipeline on a PDF")
    rp.add_argument("--pdf", required=True)
    rp.add_argument("--out", required=True)
    rp.add_argument("--job-id", required=True)
    rp.add_argument("--pages", default="")
    rp.add_argument("--dpi", type=int, default=300)
    rp.add_argument("--model", default="claude-sonnet-4-5-20250929")
    rp.add_argument("--ocr", action="store_true")
    rp.add_argument("--trial-tag", default=None, help="Optional tag for tracking trial runs in audit.json")

    rg = sub.add_parser("regress", help="Run regression benchmark against gold PDFs")
    rg.add_argument("--gold-dir", required=True, help="Folder containing gold PDFs + pair_manifest.csv")
    rg.add_argument("--out", required=True, help="Output folder for regression reports")
    rg.add_argument("--manifest", default="", help="Optional manifest CSV path; defaults to <gold-dir>/pair_manifest.csv")
    rg.add_argument("--model", default="claude-sonnet-4-5-20250929")
    rg.add_argument("--ocr", action="store_true")
    rg.add_argument("--max-cases", type=int, default=0, help="Optional cap for quick smoke runs")
    rg.add_argument("--case-retries", type=int, default=2, help="Retries per case for transient failures")
    rg.add_argument("--retry-backoff-seconds", type=float, default=3.0, help="Backoff between case retries")

    args = ap.parse_args()
    if args.cmd == "run":
        run(Path(args.pdf), Path(args.out), args.job_id, parse_pages(args.pages),
            dpi=args.dpi, model=args.model, ocr=args.ocr, trial_tag=args.trial_tag)
    elif args.cmd == "regress":
        manifest = Path(args.manifest) if args.manifest else None
        run_regression(
            gold_dir=Path(args.gold_dir),
            out_dir=Path(args.out),
            model=args.model,
            manifest_csv=manifest,
            ocr=args.ocr,
            max_cases=(args.max_cases if args.max_cases > 0 else None),
            case_retries=args.case_retries,
            retry_backoff_seconds=args.retry_backoff_seconds,
        )

if __name__ == "__main__":
    main()
