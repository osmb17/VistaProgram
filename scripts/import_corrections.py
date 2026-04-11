#!/usr/bin/env python3
"""
Convert a corrected Vista correction workbook back to a gold CSV.

Reads the 'Barlist' sheet of the correction workbook produced by
export_correction_xlsx.py and outputs a clean gold CSV with columns:
    Quantity, BarSize, BarMark, Location, Description

Usage
-----
    python scripts/import_corrections.py  correction.xlsx  output_gold.csv

Rows with Action=DELETE are excluded.
Rows use Corr_* values where provided, else extracted values.
Manually-added rows (blank extracted values, filled Corr_*) are included.
"""

from __future__ import annotations
import argparse
import csv
import sys
from pathlib import Path
from typing import Dict, List, Optional

from openpyxl import load_workbook


def _str(val) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _coerce_qty(raw: str) -> Optional[int]:
    try:
        v = int(float(raw))
        return v if v > 0 else None
    except (ValueError, TypeError):
        return None


def _normalize_size(s: str) -> str:
    s = s.strip().upper()
    if s and not s.startswith("#"):
        s = "#" + s
    return s


def import_corrections(xlsx_path: Path, out_path: Path) -> None:
    wb = load_workbook(xlsx_path, data_only=True)

    if "Barlist" not in wb.sheetnames:
        print("ERROR: No 'Barlist' sheet found in workbook.", file=sys.stderr)
        sys.exit(1)

    ws = wb["Barlist"]

    # Read header row to build column index
    headers = [_str(ws.cell(row=1, column=c).value) for c in range(1, ws.max_column + 1)]
    col_idx: Dict[str, int] = {h: i for i, h in enumerate(headers) if h}

    def get(row_num: int, col_name: str) -> str:
        ci = col_idx.get(col_name)
        if ci is None:
            return ""
        return _str(ws.cell(row=row_num, column=ci + 1).value)

    gold_rows: List[Dict[str, str]] = []
    skipped = 0
    added = 0

    for ri in range(2, ws.max_row + 1):
        action = get(ri, "Action").upper().strip()
        if action == "DELETE":
            skipped += 1
            continue

        # Corrected values override extracted; blank = use extracted
        corr_qty  = get(ri, "Corr_Qty")
        corr_size = get(ri, "Corr_Size")
        corr_mark = get(ri, "Corr_Mark")
        ext_qty   = get(ri, "Quantity")
        ext_size  = get(ri, "BarSize")
        ext_mark  = get(ri, "BarMark")
        location  = get(ri, "Location")
        desc      = get(ri, "Description")

        qty_raw  = corr_qty  if corr_qty  else ext_qty
        size_raw = corr_size if corr_size else ext_size
        mark_raw = corr_mark if corr_mark else ext_mark

        # Skip entirely empty rows (can occur at end of sheet)
        if not qty_raw and not size_raw and not location and not desc:
            continue

        qty = _coerce_qty(qty_raw)
        if qty is None:
            # quantity unresolvable — flag and skip
            print(f"  ⚠  Row {ri}: skipping — quantity '{qty_raw}' not parseable")
            continue

        size = _normalize_size(size_raw) if size_raw else ""

        gold_rows.append({
            "Quantity":    str(qty),
            "BarSize":     size,
            "BarMark":     mark_raw,
            "Location":    location,
            "Description": desc,
        })
        added += 1

    # Write gold CSV
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["Quantity", "BarSize", "BarMark",
                                               "Location", "Description"])
        writer.writeheader()
        writer.writerows(gold_rows)

    print(f"✓  Gold CSV written → {out_path}")
    print(f"   {added} rows written  |  {skipped} rows deleted")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("xlsx",    help="Correction workbook (.xlsx)")
    ap.add_argument("out_csv", help="Output gold CSV path")
    args = ap.parse_args()

    xlsx_path = Path(args.xlsx)
    if not xlsx_path.exists():
        print(f"ERROR: not found: {xlsx_path}", file=sys.stderr)
        sys.exit(1)

    import_corrections(xlsx_path, Path(args.out_csv))


if __name__ == "__main__":
    main()
