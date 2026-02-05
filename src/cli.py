from __future__ import annotations
import argparse
from pathlib import Path
from typing import List, Optional
from .pipeline import run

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
    rp.add_argument("--model", default="claude-3-5-sonnet-latest")
    rp.add_argument("--ocr", action="store_true")
    rp.add_argument("--trial-tag", default=None, help="Optional tag for tracking trial runs in audit.json")

    args = ap.parse_args()
    if args.cmd == "run":
        run(Path(args.pdf), Path(args.out), args.job_id, parse_pages(args.pages),
            dpi=args.dpi, model=args.model, ocr=args.ocr, trial_tag=args.trial_tag)

if __name__ == "__main__":
    main()
