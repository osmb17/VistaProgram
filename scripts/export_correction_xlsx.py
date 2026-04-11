#!/usr/bin/env python3
"""
Export a Vista barlist.csv to an editable Excel correction workbook.

The workbook lets a detailer:
  • review each extracted bar row, grouped by structure
  • compare against a gold CSV (if supplied)
  • fill in corrections via dropdown-validated cells
  • mark rows to KEEP, FIX, or DELETE

Sheets produced:
  Barlist          — bar rows grouped by structure, with correction columns
                     (mismatched rows auto-filled with gold values for quick confirmation)
  Material Summary — totals by bar size: qty, linear feet, lbs, tons, % of project
  Missing Bars     — gold rows not matched by any extracted bar (false negatives)
  Summary          — one row per structure: matched / mismatched / needs-review counts
  Instructions     — how to use the workbook

The corrected workbook can be converted back to a gold CSV with:
    python scripts/import_corrections.py correction.xlsx gold.csv

Usage
-----
    python scripts/export_correction_xlsx.py \\
        --barlist  out/regress_mar22_all/barlist.csv \\
        --gold     data/gold/barlistexpected/my.gold.csv \\   # optional
        --out      out/correction_mar22.xlsx

    # Minimal (no gold reference):
    python scripts/export_correction_xlsx.py \\
        --barlist  out/regress_mar22_all/barlist.csv
"""

from __future__ import annotations
import argparse
import csv
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

# ── Palette ──────────────────────────────────────────────────────────────────
_HEADER_FILL   = PatternFill("solid", start_color="1F4E79")  # dark blue
_HEADER_FONT   = Font(color="FFFFFF", bold=True, name="Arial", size=10)
_STRUCT_FILL   = PatternFill("solid", start_color="D9E1F2")  # light periwinkle
_STRUCT_FONT   = Font(bold=True, name="Arial", size=10, color="1F4E79")
_GOLD_FILL     = PatternFill("solid", start_color="E2EFDA")  # light green
_NEEDS_FILL    = PatternFill("solid", start_color="FFF2CC")  # yellow
_MISMATCH_FILL = PatternFill("solid", start_color="FCE4D6")  # light orange
_MISSING_FILL  = PatternFill("solid", start_color="FFE0E0")  # light red
_CORR_FILL     = PatternFill("solid", start_color="DDEBF7")  # light blue (user input)
_BODY_FONT     = Font(name="Arial", size=10)
_CORR_FONT     = Font(name="Arial", size=10, color="0070C0")
_THIN          = Side(style="thin", color="D9D9D9")
_THIN_BORDER   = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_STRUCT_BORDER = Border(
    left=Side(style="medium", color="1F4E79"),
    right=Side(style="medium", color="1F4E79"),
    top=Side(style="medium", color="1F4E79"),
    bottom=Side(style="thin", color="1F4E79"),
)

# ── Column layout ─────────────────────────────────────────────────────────────
_EXTRACTED_COLS: List[Tuple[str, int]] = [
    ("BarMark",      12),
    ("BarSize",       8),
    ("Quantity",      9),
    ("Location",     22),
    ("Description",  30),
    ("CutLength",    12),
    ("BarShape",     14),
    ("Spacing",      10),
    ("Confidence",   12),
    ("NeedsReview",  13),
    ("PageNumber",   12),
    ("StructureRef", 16),
]

_GOLD_COLS: List[Tuple[str, int]] = [
    ("Gold_Qty",  10),
    ("Gold_Size",  9),
    ("Gold_Mark", 12),
    ("Match",     10),
]

_CORRECTION_COLS: List[Tuple[str, int]] = [
    ("Corr_Qty",   10),
    ("Corr_Size",  10),
    ("Corr_Mark",  12),
    ("Action",     10),   # dropdown: KEEP | FIX | DELETE
    ("Notes",      30),
]

_BAR_SIZES = "#3,#4,#5,#6,#7,#8,#9,#10,#11,#14,#18"

# Standard rebar weight in lbs per linear foot (CRSI)
_REBAR_LBS_PER_LF: Dict[str, float] = {
    "#3": 0.376, "#4": 0.668, "#5": 1.043, "#6": 1.502,
    "#7": 2.044, "#8": 2.670, "#9": 3.400, "#10": 4.303,
    "#11": 5.313, "#14": 7.650, "#18": 13.600,
}


# ── Data helpers ─────────────────────────────────────────────────────────────

def _read_csv(path: Path) -> List[Dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _normalize_size(s: str) -> str:
    s = (s or "").strip().upper()
    if s and not s.startswith("#"):
        s = "#" + s
    return s


def _normalize_mark(m: str) -> str:
    return (m or "").strip().lstrip("0") or ""


def _parse_cut_length_ft(cut_length: str) -> Optional[float]:
    """
    Parse a cut length string to decimal feet.
    Accepts 'F-I' format (e.g. '5-4' = 5 ft 4 in = 5.333 ft) or plain numeric feet.
    Returns None if the string is empty or unparseable.
    """
    s = (cut_length or "").strip()
    if not s:
        return None
    m = re.match(r'^(\d+)-(\d+)$', s)
    if m:
        return int(m.group(1)) + int(m.group(2)) / 12.0
    try:
        return float(s)
    except ValueError:
        return None


def _group_by_structure(
    barlist: List[Dict[str, str]],
) -> List[Tuple[str, List[Dict[str, str]]]]:
    """
    Return ordered list of (group_key, rows) where group_key is a human label.
    Groups are ordered by first appearance in the barlist.
    """
    order: List[str] = []
    groups: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for row in barlist:
        page   = row.get("PageNumber", "")
        sk     = row.get("StructureKey", "").strip()
        label  = row.get("StructureLabel", "").strip()
        ref    = row.get("StructureRef", "").strip()
        # Stable group key — prefer StructureKey; fall back to label or page
        gkey = sk or label or f"page_{page}"
        if gkey not in groups:
            order.append(gkey)
        groups[gkey].append(row)
    return [(k, groups[k]) for k in order]


# ── Gold index with match tracking ───────────────────────────────────────────

def _build_gold_index(
    gold_rows: List[Dict[str, str]],
) -> Dict[str, List[Tuple[int, Dict[str, str]]]]:
    """Index gold rows by (normalized_size|location) → [(original_index, row), ...]."""
    idx: Dict[str, List[Tuple[int, Dict[str, str]]]] = {}
    for i, r in enumerate(gold_rows):
        size = _normalize_size(r.get("BarSize", r.get("bar_size", "")))
        loc  = (r.get("Location", r.get("location", "")) or "").lower().strip()
        key  = f"{size}|{loc}"
        idx.setdefault(key, []).append((i, r))
    return idx


def _match_gold(
    row: Dict[str, str],
    gold_idx: Dict[str, List[Tuple[int, Dict[str, str]]]],
    matched: Set[int],
) -> Optional[Dict[str, str]]:
    """Best-effort match; records the matched gold index in `matched`."""
    size = _normalize_size(row.get("BarSize", ""))
    loc  = (row.get("Location", "") or "").lower().strip()
    key  = f"{size}|{loc}"
    candidates = gold_idx.get(key, [])
    if not candidates:
        return None
    qty = str(row.get("Quantity", "")).strip()
    # Prefer exact quantity match
    for gi, c in candidates:
        if str(c.get("Quantity", c.get("quantity", ""))).strip() == qty:
            matched.add(gi)
            return c
    gi, c = candidates[0]
    matched.add(gi)
    return c


def _qty_size_match(
    row: Dict[str, str],
    gold: Optional[Dict[str, str]],
) -> str:
    if gold is None:
        return "NO_GOLD"
    g_qty  = str(gold.get("Quantity", gold.get("quantity", ""))).strip()
    g_size = _normalize_size(gold.get("BarSize", gold.get("bar_size", "")))
    e_qty  = str(row.get("Quantity", "")).strip()
    e_size = _normalize_size(row.get("BarSize", ""))
    return "MATCH" if (g_qty == e_qty and g_size == e_size) else "MISMATCH"


# ── Sheet builders ────────────────────────────────────────────────────────────

def _write_barlist_sheet(
    ws: Any,
    barlist: List[Dict[str, str]],
    gold_rows: List[Dict[str, str]],
    gold_idx: Dict[str, List[Tuple[int, Dict[str, str]]]],
    matched_gold: Set[int],
) -> List[Dict[str, Any]]:
    """
    Write the main Barlist sheet.  Returns summary_rows (one dict per structure).
    """
    has_gold   = bool(gold_rows)
    all_cols   = _EXTRACTED_COLS + (_GOLD_COLS if has_gold else []) + _CORRECTION_COLS
    col_names  = [c[0] for c in all_cols]
    col_widths = [c[1] for c in all_cols]

    action_col    = col_names.index("Action") + 1
    corr_size_col = col_names.index("Corr_Size") + 1

    # ── Column header row ──
    for ci, (name, _) in enumerate(all_cols, start=1):
        cell = ws.cell(row=1, column=ci, value=name)
        cell.font      = _HEADER_FONT
        cell.fill      = _HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border    = _THIN_BORDER
    for ci, width in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(ci)].width = width
    ws.row_dimensions[1].height = 20
    ws.freeze_panes = "A2"

    # ── Data rows, grouped by structure ──
    groups       = _group_by_structure(barlist)
    summary_rows: List[Dict[str, Any]] = []
    ri           = 2

    for gkey, rows_in_group in groups:
        first  = rows_in_group[0]
        page   = first.get("PageNumber", "")
        ref    = first.get("StructureRef", "")
        label  = first.get("StructureLabel", gkey)
        dims   = first.get("StructureDimensions", "")
        hdr_parts = [f"Pg {page}"] + [x for x in [ref, label, dims] if x]
        hdr_text  = "  |  ".join(hdr_parts)

        # Structure header row (merged)
        ws.merge_cells(
            start_row=ri, start_column=1,
            end_row=ri,   end_column=len(all_cols),
        )
        hdr_cell = ws.cell(row=ri, column=1, value=hdr_text)
        hdr_cell.font      = _STRUCT_FONT
        hdr_cell.fill      = _STRUCT_FILL
        hdr_cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        hdr_cell.border    = _STRUCT_BORDER
        ws.row_dimensions[ri].height = 16
        ri += 1

        # Per-structure stats
        stats = {"matched": 0, "mismatched": 0, "no_gold": 0,
                 "needs_review": 0, "confidences": []}

        for row in rows_in_group:
            needs_review = (row.get("NeedsReview", "") or "").lower() in ("true", "1", "yes")
            try:
                confidence = float(row.get("Confidence", "1") or "1")
            except ValueError:
                confidence = 1.0
            low_conf = confidence < 0.8

            if has_gold:
                gold_match = _match_gold(row, gold_idx, matched_gold)
                match_str  = _qty_size_match(row, gold_match)
            else:
                gold_match = None
                match_str  = "NO_GOLD"

            # Stats
            if match_str == "MATCH":
                stats["matched"] += 1
            elif match_str == "MISMATCH":
                stats["mismatched"] += 1
            else:
                stats["no_gold"] += 1
            if needs_review:
                stats["needs_review"] += 1
            stats["confidences"].append(confidence)

            # Row fill
            if match_str == "MISMATCH":
                row_fill = _MISMATCH_FILL
            elif needs_review or low_conf:
                row_fill = _NEEDS_FILL
            else:
                row_fill = None

            ext_vals: Dict[str, Any] = {
                "BarMark":      row.get("BarMark", ""),
                "BarSize":      row.get("BarSize", ""),
                "Quantity":     row.get("Quantity", ""),
                "Location":     row.get("Location", ""),
                "Description":  row.get("Description", ""),
                "CutLength":    row.get("CutLengthFinal") or row.get("CutLength", ""),
                "BarShape":     row.get("BarShape", ""),
                "Spacing":      row.get("Spacing", ""),
                "Confidence":   confidence,
                "NeedsReview":  row.get("NeedsReview", ""),
                "PageNumber":   page,
                "StructureRef": ref,
            }

            gold_vals: Dict[str, Any] = {}
            if has_gold:
                if gold_match:
                    gold_vals = {
                        "Gold_Qty":  gold_match.get("Quantity", gold_match.get("quantity", "")),
                        "Gold_Size": gold_match.get("BarSize",  gold_match.get("bar_size", "")),
                        "Gold_Mark": gold_match.get("BarMark",  gold_match.get("bar_mark", "")),
                        "Match":     match_str,
                    }
                else:
                    gold_vals = {"Gold_Qty": "", "Gold_Size": "", "Gold_Mark": "", "Match": "NO_GOLD"}

            # Auto-fill correction columns from gold on mismatches so the
            # detailer can confirm or adjust rather than re-type from scratch.
            if match_str == "MISMATCH" and gold_match is not None:
                corr_vals: Dict[str, Any] = {
                    "Corr_Qty":  gold_match.get("Quantity",  gold_match.get("quantity",  "")),
                    "Corr_Size": gold_match.get("BarSize",   gold_match.get("bar_size",  "")),
                    "Corr_Mark": gold_match.get("BarMark",   gold_match.get("bar_mark",  "")),
                    "Action":    "FIX",
                    "Notes":     "",
                }
            else:
                corr_vals = {
                    "Corr_Qty":  "",
                    "Corr_Size": "",
                    "Corr_Mark": "",
                    "Action":    "KEEP" if match_str == "MATCH" else "",
                    "Notes":     "",
                }

            all_vals = {**ext_vals, **gold_vals, **corr_vals}

            for ci, name in enumerate(col_names, start=1):
                val  = all_vals.get(name, "")
                cell = ws.cell(row=ri, column=ci, value=val)
                cell.border    = _THIN_BORDER
                cell.alignment = Alignment(vertical="center")

                is_corr = name in {c[0] for c in _CORRECTION_COLS}
                is_gold = name in {c[0] for c in _GOLD_COLS}

                if is_corr:
                    cell.font = _CORR_FONT
                    cell.fill = _CORR_FILL
                elif is_gold:
                    cell.font = _BODY_FONT
                    cell.fill = _GOLD_FILL
                    if name == "Match":
                        if val == "MISMATCH":
                            cell.font = Font(name="Arial", size=10, bold=True, color="C00000")
                        elif val == "MATCH":
                            cell.font = Font(name="Arial", size=10, bold=True, color="375623")
                else:
                    cell.font = _BODY_FONT
                    if row_fill:
                        cell.fill = row_fill

            ws.row_dimensions[ri].height = 15
            ri += 1

        # Record structure summary
        confs = stats["confidences"]
        summary_rows.append({
            "Page":        page,
            "Ref":         ref,
            "Label":       label,
            "Dims":        dims,
            "Extracted":   len(rows_in_group),
            "Matched":     stats["matched"],
            "Mismatched":  stats["mismatched"],
            "NoGold":      stats["no_gold"],
            "NeedsReview": stats["needs_review"],
            "AvgConf":     round(sum(confs) / len(confs), 3) if confs else 0.0,
        })

    # ── Data validation ──
    last_data_row = ri - 1
    if last_data_row >= 2:
        action_range    = f"{get_column_letter(action_col)}2:{get_column_letter(action_col)}{last_data_row}"
        corr_size_range = f"{get_column_letter(corr_size_col)}2:{get_column_letter(corr_size_col)}{last_data_row}"

        dv_action = DataValidation(
            type="list", formula1='"KEEP,FIX,DELETE"',
            allow_blank=True, showDropDown=False,
        )
        dv_size = DataValidation(
            type="list", formula1=f'"{_BAR_SIZES}"',
            allow_blank=True, showDropDown=False,
        )
        ws.add_data_validation(dv_action)
        ws.add_data_validation(dv_size)
        dv_action.sqref = action_range
        dv_size.sqref   = corr_size_range

    return summary_rows


def _write_missing_bars_sheet(
    ws: Any,
    gold_rows: List[Dict[str, str]],
    matched_gold: Set[int],
) -> None:
    """Sheet showing gold rows that weren't matched by any extracted bar (false negatives)."""
    unmatched = [(i, r) for i, r in enumerate(gold_rows) if i not in matched_gold]

    miss_cols = [
        ("Gold_Qty",   10),
        ("Gold_Size",   9),
        ("Gold_Mark",  12),
        ("Location",   22),
        ("Description", 30),
    ]

    for ci, (name, width) in enumerate(miss_cols, start=1):
        cell = ws.cell(row=1, column=ci, value=name)
        cell.font      = _HEADER_FONT
        cell.fill      = _HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border    = _THIN_BORDER
        ws.column_dimensions[get_column_letter(ci)].width = width
    ws.row_dimensions[1].height = 20
    ws.freeze_panes = "A2"

    # Explanation cell
    ws.merge_cells("A1:E1")  # re-merge after header to add note below
    note_cell = ws.cell(row=2, column=1,
        value="These gold rows were NOT matched by any extracted bar (potential false negatives / missed bars).")
    note_cell.font      = Font(name="Arial", size=10, italic=True, color="C00000")
    note_cell.alignment = Alignment(horizontal="left", vertical="center")
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(miss_cols))
    ws.row_dimensions[2].height = 16

    col_keys = ["Quantity", "BarSize", "BarMark", "Location", "Description"]
    alt_keys = ["quantity", "bar_size", "bar_mark", "location", "description"]

    for ri, (_, r) in enumerate(unmatched, start=3):
        for ci, (ckey, akey) in enumerate(zip(col_keys, alt_keys), start=1):
            val  = r.get(ckey, r.get(akey, ""))
            cell = ws.cell(row=ri, column=ci, value=val)
            cell.font   = _BODY_FONT
            cell.fill   = _MISSING_FILL
            cell.border = _THIN_BORDER
            cell.alignment = Alignment(vertical="center")
        ws.row_dimensions[ri].height = 15

    if not unmatched:
        ok_cell = ws.cell(row=3, column=1, value="✓  All gold rows were matched — no missing bars detected.")
        ok_cell.font      = Font(name="Arial", size=10, bold=True, color="375623")
        ok_cell.alignment = Alignment(horizontal="left", vertical="center")


def _write_summary_sheet(
    ws: Any,
    summary_rows: List[Dict[str, Any]],
    total_gold: int,
    matched_count: int,
) -> None:
    """One row per structure showing match/review stats at a glance."""
    sum_cols = [
        ("Page",        8),
        ("Ref",        16),
        ("Label",      28),
        ("Dims",       22),
        ("Extracted",  10),
        ("Matched",    10),
        ("Mismatched", 12),
        ("NoGold",     10),
        ("NeedsReview",13),
        ("AvgConf",    10),
    ]

    for ci, (name, width) in enumerate(sum_cols, start=1):
        cell = ws.cell(row=1, column=ci, value=name)
        cell.font      = _HEADER_FONT
        cell.fill      = _HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border    = _THIN_BORDER
        ws.column_dimensions[get_column_letter(ci)].width = width
    ws.row_dimensions[1].height = 20
    ws.freeze_panes = "A2"

    col_keys = [c[0] for c in sum_cols]
    for ri, srow in enumerate(summary_rows, start=2):
        mismatches  = srow.get("Mismatched", 0)
        needs_rev   = srow.get("NeedsReview", 0)
        if mismatches > 0:
            row_fill: Optional[PatternFill] = _MISMATCH_FILL
        elif needs_rev > 0:
            row_fill = _NEEDS_FILL
        else:
            row_fill = None

        for ci, key in enumerate(col_keys, start=1):
            val  = srow.get(key, "")
            cell = ws.cell(row=ri, column=ci, value=val)
            cell.font      = _BODY_FONT
            cell.border    = _THIN_BORDER
            cell.alignment = Alignment(vertical="center",
                                       horizontal="right" if key in ("Extracted","Matched","Mismatched","NoGold","NeedsReview","AvgConf") else "left")
            if row_fill:
                cell.fill = row_fill
        ws.row_dimensions[ri].height = 15

    # Totals row
    tr = len(summary_rows) + 2
    total_extracted = sum(r.get("Extracted", 0) for r in summary_rows)
    total_matched   = sum(r.get("Matched",   0) for r in summary_rows)
    total_mismatch  = sum(r.get("Mismatched",0) for r in summary_rows)
    total_no_gold   = sum(r.get("NoGold",    0) for r in summary_rows)
    total_nr        = sum(r.get("NeedsReview",0) for r in summary_rows)

    totals: Dict[str, Any] = {
        "Page": "TOTAL", "Ref": "", "Label": "", "Dims": "",
        "Extracted": total_extracted, "Matched": total_matched,
        "Mismatched": total_mismatch, "NoGold": total_no_gold,
        "NeedsReview": total_nr, "AvgConf": "",
    }
    for ci, key in enumerate(col_keys, start=1):
        cell = ws.cell(row=tr, column=ci, value=totals.get(key, ""))
        cell.font   = Font(name="Arial", size=10, bold=True)
        cell.fill   = _STRUCT_FILL
        cell.border = _THIN_BORDER
        cell.alignment = Alignment(vertical="center",
                                   horizontal="right" if key in ("Extracted","Matched","Mismatched","NoGold","NeedsReview") else "left")

    # Gold coverage line below totals (only if gold supplied)
    if total_gold > 0:
        cov_row = tr + 2
        pct     = round(100 * matched_count / total_gold, 1)
        cov_cell = ws.cell(row=cov_row, column=1,
            value=f"Gold coverage: {matched_count} / {total_gold} gold rows matched  ({pct}%)")
        cov_cell.font = Font(name="Arial", size=10, italic=True)
        ws.merge_cells(start_row=cov_row, start_column=1, end_row=cov_row, end_column=len(sum_cols))


def _write_instructions_sheet(ws: Any, has_gold: bool) -> None:
    ws.column_dimensions["A"].width = 90

    lines = [
        ("VISTA REBAR ESTIMATOR — CORRECTION WORKBOOK", "title"),
        ("", ""),
        ("SHEETS IN THIS WORKBOOK", "heading"),
        ("──────────────────────────────────────────────────────", "rule"),
        ("  Barlist          — All extracted bar rows grouped by structure, with your correction columns", "body"),
        ("  Material Summary — Totals by bar size: qty, linear feet, lbs, tons, % of project", "body"),
        ("  Missing Bars     — Gold rows not matched by any extracted bar (false negatives)", "body"),
        ("  Summary          — One row per structure: matched / mismatched / needs-review counts", "body"),
        ("  Instructions     — This page", "body"),
        ("", ""),
        ("HOW TO USE THE BARLIST SHEET", "heading"),
        ("──────────────────────────────────────────────────────", "rule"),
        ("Row colors:", "body"),
        ("   • Blue header rows  = structure group divider (Pg / Ref / Label / Dims)", "body"),
        ("   • Yellow data rows  = NeedsReview flagged or Confidence < 0.80", "body"),
        ("   • Orange data rows  = Mismatch vs. gold reference" if has_gold else "   (No gold supplied — no orange rows)", "body"),
        ("   • Green columns     = Gold reference values (read-only context)" if has_gold else "", "body"),
        ("   • Blue columns      = Your correction cells", "body"),
        ("", ""),
        ("Correction columns (blue):", "body"),
        ("   On MISMATCH rows, Corr_Qty / Corr_Size / Corr_Mark are pre-filled with the gold value.", "body"),
        ("   Confirm them as-is, adjust, or clear if the extracted value is actually correct.", "body"),
        ("   Corr_Qty   — corrected quantity (pre-filled on mismatch; blank = accept extracted)", "body"),
        ("   Corr_Size  — dropdown: #3 … #18  (pre-filled on mismatch; blank = accept extracted)", "body"),
        ("   Corr_Mark  — corrected bar mark  (pre-filled on mismatch; blank = accept extracted)", "body"),
        ("   Action     — dropdown: KEEP / FIX / DELETE", "body"),
        ("               KEEP   = accept row (use corrected values if filled, else extracted)", "body"),
        ("               FIX    = same as KEEP but flags that you changed something", "body"),
        ("               DELETE = remove this row from the gold CSV entirely", "body"),
        ("               blank  = treated as KEEP", "body"),
        ("   Notes      — free text comments", "body"),
        ("", ""),
        ("ADDING MISSING ROWS", "heading"),
        ("──────────────────────────────────────────────────────", "rule"),
        ("Add a NEW ROW at the bottom of the Barlist sheet.  Leave extracted columns blank.", "body"),
        ("Fill in: Corr_Qty, Corr_Size, Corr_Mark, Action=KEEP, Notes='manually added'", "body"),
        ("The import script will include manually-added rows in the gold CSV.", "body"),
        ("", ""),
        ("IMPORTING CORRECTIONS", "heading"),
        ("──────────────────────────────────────────────────────", "rule"),
        ("After saving, run:", "body"),
        ("    python scripts/import_corrections.py  correction.xlsx  my_gold.csv", "body"),
        ("This writes a new gold CSV you can commit to data/gold/barlistexpected/.", "body"),
        ("", ""),
        ("GOLD CSV FORMAT (output of import_corrections.py)", "heading"),
        ("──────────────────────────────────────────────────────", "rule"),
        ("Columns: Quantity, BarSize, BarMark, Location, Description", "body"),
        ("This matches the format expected by the Vista regression scorer.", "body"),
    ]

    for row_i, (text, style) in enumerate(lines, start=1):
        if not text:
            continue
        cell = ws.cell(row=row_i, column=1, value=text)
        if style == "title":
            cell.font = Font(name="Arial", size=13, bold=True, color="1F4E79")
        elif style == "heading":
            cell.font = Font(name="Arial", size=11, bold=True)
        elif style == "rule":
            cell.font = Font(name="Arial", size=9, color="808080")
        else:
            cell.font = Font(name="Arial", size=10)
        ws.row_dimensions[row_i].height = 15


def _write_material_summary_sheet(
    ws: Any,
    barlist: List[Dict[str, str]],
) -> None:
    """
    Material takeoff summary — totals by bar size.

    For each bar size shows: count of line items, total quantity (bars),
    total linear feet, total weight (lbs), total weight (tons), and % of
    total project steel.  Rows are sorted by bar size number.

    Cut lengths are parsed from the CutLengthFinal / CutLength column
    ('F-I' format, e.g. '5-4' = 5 ft 4 in).  Rows with unparseable
    lengths are counted but excluded from weight calculations.
    """
    # ── Accumulate totals by bar size ──────────────────────────────────────
    # size → {lines, qty, total_lf, total_lbs, no_length_rows}
    totals: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {"lines": 0, "qty": 0, "total_lf": 0.0, "total_lbs": 0.0, "no_length": 0}
    )

    for row in barlist:
        size = _normalize_size(row.get("BarSize", ""))
        if not size:
            size = "unknown"
        try:
            qty = int(row.get("Quantity", 0) or 0)
        except (ValueError, TypeError):
            qty = 0

        cut_str = row.get("CutLengthFinal") or row.get("CutLength", "")
        cut_ft  = _parse_cut_length_ft(cut_str)

        t = totals[size]
        t["lines"] += 1
        t["qty"]   += qty

        if cut_ft is not None and qty > 0:
            lf        = qty * cut_ft
            lbs_per_lf = _REBAR_LBS_PER_LF.get(size, 0.0)
            t["total_lf"]  += lf
            t["total_lbs"] += lf * lbs_per_lf
        else:
            t["no_length"] += 1

    grand_lbs = sum(v["total_lbs"] for v in totals.values())

    # ── Sort by bar size number (#3, #4, … unknown last) ──────────────────
    def _size_sort_key(s: str) -> int:
        m = re.search(r'(\d+)', s)
        return int(m.group(1)) if m else 9999

    sorted_sizes = sorted(totals.keys(), key=_size_sort_key)

    # ── Header ─────────────────────────────────────────────────────────────
    mat_cols = [
        ("Bar Size",      10),
        ("Line Items",    11),
        ("Total Qty",     11),
        ("Total LF",      11),
        ("Total Lbs",     11),
        ("Total Tons",    11),
        ("% of Project",  13),
        ("Lbs / LF",      10),
        ("Note",          22),
    ]

    _TOTAL_FILL = PatternFill("solid", start_color="1F4E79")
    _SUBTOT_FILL = PatternFill("solid", start_color="D9E1F2")

    for ci, (name, width) in enumerate(mat_cols, start=1):
        cell = ws.cell(row=1, column=ci, value=name)
        cell.font      = _HEADER_FONT
        cell.fill      = _HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border    = _THIN_BORDER
        ws.column_dimensions[get_column_letter(ci)].width = width
    ws.row_dimensions[1].height = 20
    ws.freeze_panes = "A2"

    # ── Data rows ──────────────────────────────────────────────────────────
    _NUM_FMT    = '#,##0'
    _DEC_FMT    = '#,##0.0'
    _PCT_FMT    = '0.0%'
    _TONS_FMT   = '0.000'

    num_right = Alignment(horizontal="right", vertical="center")
    left_mid  = Alignment(horizontal="left",  vertical="center")

    for ri, size in enumerate(sorted_sizes, start=2):
        t   = totals[size]
        lbs = t["total_lbs"]
        lf  = t["total_lf"]
        pct = lbs / grand_lbs if grand_lbs > 0 else 0.0
        lbs_per_lf_known = _REBAR_LBS_PER_LF.get(size)
        note = ""
        if t["no_length"] > 0:
            note = f"{t['no_length']} row(s) missing cut length — excluded from weight"

        row_fill = None if lbs_per_lf_known else _NEEDS_FILL

        def _c(col: int, val: Any, fmt: str = "", align: Any = num_right) -> None:
            cell = ws.cell(row=ri, column=col, value=val)
            cell.font      = _BODY_FONT
            cell.border    = _THIN_BORDER
            cell.alignment = align
            if fmt:
                cell.number_format = fmt
            if row_fill:
                cell.fill = row_fill

        _c(1, size,                              align=left_mid)
        _c(2, t["lines"],                        fmt=_NUM_FMT)
        _c(3, t["qty"],                          fmt=_NUM_FMT)
        _c(4, round(lf, 1),                      fmt=_DEC_FMT)
        _c(5, round(lbs, 1),                     fmt=_NUM_FMT)
        _c(6, round(lbs / 2000, 3),              fmt=_TONS_FMT)
        _c(7, pct,                               fmt=_PCT_FMT)
        _c(8, lbs_per_lf_known or "",            fmt=_DEC_FMT if lbs_per_lf_known else "")
        _c(9, note,                              align=left_mid)

        ws.row_dimensions[ri].height = 15

    # ── Grand total row ────────────────────────────────────────────────────
    tr = len(sorted_sizes) + 2
    grand_qty = sum(v["qty"]      for v in totals.values())
    grand_lf  = sum(v["total_lf"] for v in totals.values())

    totals_data = [
        ("TOTAL", grand_qty, round(grand_lf, 1),
         round(grand_lbs, 1), round(grand_lbs / 2000, 3), 1.0, "", ""),
    ]
    for ci, val in enumerate(totals_data[0], start=1):
        cell = ws.cell(row=tr, column=ci, value=val)
        cell.font   = Font(name="Arial", size=10, bold=True, color="FFFFFF")
        cell.fill   = _TOTAL_FILL
        cell.border = _THIN_BORDER
        cell.alignment = num_right if ci > 1 else left_mid
        if ci == 5:
            cell.number_format = _NUM_FMT
        elif ci == 4:
            cell.number_format = _DEC_FMT
        elif ci == 6:
            cell.number_format = _TONS_FMT
        elif ci == 7:
            cell.number_format = _PCT_FMT
    ws.row_dimensions[tr].height = 16

    # ── Legend ─────────────────────────────────────────────────────────────
    lr = tr + 2
    legends = [
        "Weights are based on CRSI standard rebar unit weights (lbs/LF).",
        "Rows with missing or unparseable cut lengths are excluded from LF and weight totals.",
        "Yellow rows = bar size not in standard weight table; weight shown as 0.",
        "CutLength column must be in 'F-I' format (e.g. 5-4 = 5 ft 4 in) for weight to compute.",
    ]
    for i, txt in enumerate(legends):
        cell = ws.cell(row=lr + i, column=1, value=txt)
        cell.font      = Font(name="Arial", size=9, italic=True, color="595959")
        cell.alignment = left_mid
    ws.merge_cells(
        start_row=lr, start_column=1,
        end_row=lr + len(legends) - 1, end_column=len(mat_cols),
    )


# ── Main export function ──────────────────────────────────────────────────────

def export_correction_xlsx(
    barlist_path: Path,
    gold_path: Optional[Path],
    out_path: Path,
) -> None:
    barlist   = _read_csv(barlist_path)
    gold_rows = _read_csv(gold_path) if gold_path else []
    gold_idx  = _build_gold_index(gold_rows)
    matched_gold: Set[int] = set()

    wb = Workbook()

    # ── Sheet 1: Barlist + Corrections ────────────────────────────────────────
    ws_barlist = wb.active
    ws_barlist.title = "Barlist"
    summary_rows = _write_barlist_sheet(ws_barlist, barlist, gold_rows, gold_idx, matched_gold)

    # ── Sheet 2: Material Summary ─────────────────────────────────────────────
    ws_material = wb.create_sheet("Material Summary")
    _write_material_summary_sheet(ws_material, barlist)

    # ── Sheet 3: Missing Bars (unmatched gold) ────────────────────────────────
    ws_missing = wb.create_sheet("Missing Bars")
    if gold_rows:
        _write_missing_bars_sheet(ws_missing, gold_rows, matched_gold)
    else:
        ws_missing.cell(row=1, column=1,
            value="No gold CSV supplied — nothing to compare against.").font = Font(
            name="Arial", size=10, italic=True)

    # ── Sheet 3: Summary ──────────────────────────────────────────────────────
    ws_summary = wb.create_sheet("Summary")
    _write_summary_sheet(ws_summary, summary_rows, len(gold_rows), len(matched_gold))

    # ── Sheet 4: Instructions ─────────────────────────────────────────────────
    ws_instr = wb.create_sheet("Instructions")
    _write_instructions_sheet(ws_instr, has_gold=bool(gold_rows))

    wb.save(out_path)

    n_rows     = len(barlist)
    n_missing  = len(gold_rows) - len(matched_gold)
    n_mismatch = sum(r.get("Mismatched", 0) for r in summary_rows)
    print(f"✓  Correction workbook saved → {out_path}")
    print(f"   {n_rows} bar rows  |  {n_mismatch} mismatches"
          + (f"  |  {n_missing} missing gold rows  |  {len(gold_rows)} gold rows" if gold_rows
             else "  |  no gold supplied"))


# ── CLI ───────────────────────────────────────────────────────────────────────

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--barlist", required=True, help="Path to barlist.csv")
    ap.add_argument("--gold",    default=None,  help="Path to gold CSV (optional)")
    ap.add_argument("--out",     default=None,  help="Output .xlsx path")
    args = ap.parse_args()

    barlist_path = Path(args.barlist)
    if not barlist_path.exists():
        print(f"ERROR: barlist not found: {barlist_path}", file=sys.stderr)
        sys.exit(1)

    gold_path = Path(args.gold) if args.gold else None
    if gold_path and not gold_path.exists():
        print(f"ERROR: gold CSV not found: {gold_path}", file=sys.stderr)
        sys.exit(1)

    out_path = Path(args.out) if args.out else barlist_path.with_name(
        barlist_path.stem + "_correction.xlsx"
    )

    export_correction_xlsx(barlist_path, gold_path, out_path)


if __name__ == "__main__":
    main()
