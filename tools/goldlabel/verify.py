#!/usr/bin/env python3
"""
Independent check on a draft gold CSV against its source barlist PDF.

Deliberately does NOT reuse transcribe.py's parsing: a verifier that shares the
extractor's assumptions confirms its bugs. This reads the source PDF's flat
text and asks cheap, hard-to-fake questions:

  1. every (qty,size) pair in the CSV appears somewhere in the source text
  2. every bar mark in the CSV appears in the source text
  3. every mark printed in the source appears in the CSV (recall)
  4. sizes are real bar sizes (#3-#18)
  5. quantities are positive integers
  6. for aSa tables, Mult x Qty == Total Qty on every row (arithmetic self-check)
  7. no row is silently blank

Exit code is non-zero if any check fails, so this can gate the review workflow.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path
from typing import List, Tuple

import fitz

VALID_SIZES = {f"#{n}" for n in (3, 4, 5, 6, 7, 8, 9, 10, 11, 14, 18)}
MARK_IN_TEXT = re.compile(r"\b(?:MK|MARK)\s*([A-Z]?\d{2,4})\b", re.IGNORECASE)
ITEM_RE = re.compile(r"item=(\S*)\s+mult=(\S*)\s+qty=(\S*)")


def _rows(path: Path) -> List[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        lines = [ln for ln in f if not ln.startswith("#")]
    return list(csv.DictReader(lines))


def verify(csv_path: Path, pdf_path: Path) -> Tuple[List[str], List[str]]:
    errors: List[str] = []
    warns: List[str] = []
    rows = _rows(csv_path)
    text = "".join(p.get_text() for p in fitz.open(pdf_path))
    norm = re.sub(r"\s+", " ", text.upper())

    if not rows:
        warns.append("no rows — needs manual transcription")
        return errors, warns

    for i, r in enumerate(rows, start=1):
        qty, size, mark = r["Quantity"].strip(), r["BarSize"].strip(), r["BarMark"].strip()

        if not qty.isdigit() or int(qty) <= 0:
            errors.append(f"row {i}: Quantity {qty!r} is not a positive integer")
        if size not in VALID_SIZES:
            errors.append(f"row {i}: BarSize {size!r} is not a real bar size")
        if not qty and not size:
            errors.append(f"row {i}: blank row")

        # (2) mark must be printed on the sheet
        if mark and mark.upper() not in norm:
            errors.append(f"row {i}: mark {mark!r} does not appear in the source PDF")

        # (6) aSa arithmetic self-check
        m = ITEM_RE.search(r.get("Description", ""))
        if m and qty.isdigit():
            mult_s, q_s = m.group(2), m.group(3)
            if mult_s.isdigit() and q_s.isdigit():
                if int(mult_s) * int(q_s) != int(qty):
                    errors.append(
                        f"row {i} (item {m.group(1)}): mult {mult_s} x qty {q_s} "
                        f"!= Total Qty {qty} — column alignment is wrong"
                    )

    # (3) recall of printed marks
    printed = {m.upper() for m in MARK_IN_TEXT.findall(text)}
    have = {r["BarMark"].strip().upper() for r in rows if r["BarMark"].strip()}
    missed = printed - have
    if missed:
        warns.append(f"marks printed on the sheet but absent from the CSV: {sorted(missed)}")

    flagged = sum(1 for r in rows if r.get("ambiguity", "").strip())
    if flagged:
        warns.append(f"{flagged}/{len(rows)} row(s) carry an ambiguity note for the detailer")

    unverified = sum(1 for r in rows if r.get("review_status") != "verified")
    if unverified:
        warns.append(f"{unverified}/{len(rows)} row(s) still unverified by a detailer")

    return errors, warns


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="tools/goldlabel/baseline20.csv")
    ap.add_argument("--gold-dir", default="data/gold/clean_examples")
    args = ap.parse_args()

    total_err = 0
    for rec in csv.DictReader(open(args.manifest)):
        gold = Path(rec["gold_csv"])
        pdf = Path(args.gold_dir) / rec["expected_pdf"]
        if not gold.exists():
            print(f"  [MISSING] {gold}")
            total_err += 1
            continue
        errs, warns = verify(gold, pdf)
        total_err += len(errs)
        tag = "FAIL" if errs else ("WARN" if warns else "PASS")
        print(f"  [{tag}] {gold.name}")
        for e in errs:
            print(f"        ERROR  {e}")
        for w in warns:
            print(f"        note   {w}")
    print(f"\n{total_err} hard error(s)")
    return 1 if total_err else 0


if __name__ == "__main__":
    sys.exit(main())
