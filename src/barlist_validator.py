"""
barlist_validator.py
====================
Post-extraction sanity checker for Vista bar lists.

Encodes the reasoning an experienced detailer applies when reviewing an
extracted barlist before it goes to the estimator.  All checks are
deterministic — no LLM calls, no API cost.

Each check annotates rows with specific ``needs_review_reason`` tokens
(appended to any existing reason text).  The caller can pass raw dicts from
``generate_full_barlist`` (lowercase keys) or rows from barlist.csv
(Title-case keys); this module normalises both.

Usage
-----
From pipeline / rebar_calculator (inline):

    from src.barlist_validator import validate_barlist
    bars = validate_barlist(bars)        # annotates in-place, returns same list

From CLI / scripts:

    python -m src.barlist_validator  path/to/barlist.csv

Prints a summary of findings and exits 0 if no issues, 1 if any flags raised.

Reasoning layers implemented
-----------------------------
1. **Implied-span consistency**
   For any bar described as "@ X spacing", qty × spacing = the dimension that
   bar runs along (the wall length, slab span, etc.).  All spacing-based rows
   in the same structure should agree on that dimension.  A row that disagrees
   by > 2 bars likely read a plan-view callout instead of the detail.

2. **Tonnage sanity**
   Sum qty × unit_weight × cut_length for every structure.  Flag structures
   with < 5 lbs (under-extracted or garbage) or > 15,000 lbs (hallucinated
   grid bars or unit confusion).

3. **Duplicate signature scan**
   Two rows in the same structure with the same (bar_size, location_norm,
   quantity) almost always represent the same physical bars extracted twice —
   once from the main call and once from legend recovery or an overlapping crop.

4. **Mark qty conflict**
   The same explicit bar mark appearing in two rows with *different* quantities
   in the same structure is almost certainly a schedule column-confusion error.

5. **Evidence-text size mismatch**
   If the evidence_text contains an explicit bar-size token (#3, #4, …) that
   differs from the extracted BarSize, the model misread or misassigned the row.

6. **Oversized quantity guard**
   Any single row with quantity > 500 is almost certainly a spacing-derived
   calculation error or a unit confusion (bars vs. total LF).

7. **Structure completeness check**
   A structure with only one bar row and no marks is likely a mis-classified
   noise element — flag for review rather than silently emitting it.
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ── Unit weights (lb/ft) by bar size — CRSI standard ────────────────────────
_UNIT_WEIGHT: Dict[str, float] = {
    "#2": 0.167,  "#3": 0.376,  "#4": 0.668,  "#5": 1.043,
    "#6": 1.502,  "#7": 2.044,  "#8": 2.670,  "#9": 3.400,
    "#10": 4.303, "#11": 5.313, "#14": 7.650, "#18": 13.600,
}

# ── Structure-level tonnage bounds (lbs) ────────────────────────────────────
_TONNAGE_MIN_LBS  =     5.0   # below this → probably not a real structure
_TONNAGE_MAX_LBS  = 15_000.0  # above this → probably a calculation error

# ── Spacing-span tolerance: allow ±N bars from the consensus span ────────────
_SPAN_TOL_BARS = 2

# ── Dimension string → total inches ─────────────────────────────────────────
_DIM_RE = re.compile(
    r"""
    (?:(\d+)\s*[-']?\s*ft\s*)?   # optional feet
    (?:(\d+(?:\.\d+)?)\s*in)?    # optional inches
    |
    (\d+)-(\d+(?:\.\d+)?)        # feet-inches: "7-6"
    |
    (\d+(?:\.\d+)?)              # plain number (treated as inches)
    """,
    re.VERBOSE | re.IGNORECASE,
)


def _parse_inches(dim: Optional[str]) -> Optional[float]:
    """Parse a dimension string to total inches.  Returns None if unparseable."""
    if not dim:
        return None
    dim = str(dim).strip()
    # "7-6" → 7*12+6=90
    m = re.fullmatch(r"(\d+)-(\d+(?:\.\d+)?)", dim)
    if m:
        return int(m.group(1)) * 12 + float(m.group(2))
    # "7ft 6in" / "7'6"" variants
    m = re.search(r"(\d+)\s*(?:ft|')\s*(\d+(?:\.\d+)?)\s*(?:in|\")?", dim)
    if m:
        return int(m.group(1)) * 12 + float(m.group(2))
    # plain feet "7ft"
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:ft|')", dim)
    if m:
        return float(m.group(1)) * 12
    # plain inches "90in" or "90"
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:in|\")?", dim)
    if m:
        return float(m.group(1))
    return None


def _parse_spacing_in(spacing: Optional[str]) -> Optional[float]:
    """
    Extract on-centre spacing in inches from strings like:
      "@12oc", "@ 8 o.c.", "12in", "12\"", "12", "8.5oc"
    """
    if not spacing:
        return None
    s = str(spacing).strip()
    # "@Xoc" / "@X\"" / "@X in" / "Xoc" / "X in o.c."
    m = re.search(r"@?\s*(\d+(?:\.\d+)?)\s*(?:in|\"|\s)?(?:o\.?c\.?)?", s, re.IGNORECASE)
    if m:
        v = float(m.group(1))
        if 1 < v <= 120:   # sanity: 1" to 10ft spacing
            return v
    return None


def _normalize_key(d: Dict[str, Any]) -> Dict[str, str]:
    """Return a normalised lowercase-key copy of a row dict."""
    mapping = {
        # CSV (Title-case) → internal (lower)
        "barsize": "bar_size",
        "barmarka": "bar_marks",
        "barmark": "bar_mark",
        "quantity": "quantity",
        "spacing": "spacing",
        "location": "location",
        "description": "description",
        "cutlengthfinal": "cut_length",
        "cutlength": "cut_length",
        "dima": "dim_a",
        "dimb": "dim_b",
        "evidencetext": "evidence_text",
        "confidence": "confidence",
        "needsreview": "needs_review",
        "needsreviewreason": "needs_review_reason",
        "structurekey": "structure_key",
        "structurelabel": "structure_label",
    }
    out: Dict[str, Any] = {}
    for k, v in d.items():
        lk = k.lower().replace("_", "")
        canonical = mapping.get(lk, k.lower())
        out[canonical] = v
    return out


def _get(row: Dict[str, Any], *keys: str) -> str:
    """Return the first non-empty value for any of the given keys."""
    for k in keys:
        v = row.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""


def _add_reason(row: Dict[str, Any], token: str) -> None:
    """Append a review-reason token to a row, avoiding duplicates."""
    existing = str(row.get("needs_review_reason") or "").strip()
    tokens = set(existing.split()) if existing else set()
    tokens.add(token)
    row["needs_review_reason"] = " ".join(sorted(tokens))
    row["needs_review"] = True


def _normalize_bar_size(s: str) -> str:
    s = s.strip().upper()
    if s and not s.startswith("#"):
        s = "#" + s
    return s


def _normalize_location(loc: str) -> str:
    """Collapse synonyms so duplicate detection works across naming variants."""
    t = loc.lower().strip()
    t = re.sub(r"\s+", " ", t)
    synonyms = [
        (r"\btop\s+mat\b",         "top mat"),
        (r"\bbottom\s+mat\b",      "bottom mat"),
        (r"\bwall\s+vert(?:ical)?\b", "wall vertical"),
        (r"\bwall\s+horz\b|wall\s+horizontal\b", "wall horizontal"),
        (r"\bfooting\s+(?:long|horz|horizontal)\b", "footing longitudinal"),
        (r"\bfooting\s+(?:trans|transv)\b",         "footing transverse"),
    ]
    for pattern, replacement in synonyms:
        t = re.sub(pattern, replacement, t)
    return t


def _qty(row: Dict[str, Any]) -> Optional[int]:
    raw = _get(row, "quantity")
    try:
        v = int(float(raw))
        return v if v > 0 else None
    except (ValueError, TypeError):
        return None


def _cut_length_in(row: Dict[str, Any]) -> Optional[float]:
    for field in ("cut_length", "cutlengthfinal", "dim_b", "length"):
        v = _parse_inches(_get(row, field))
        if v and v > 0:
            return v
    return None


def _unit_weight(bar_size: str) -> float:
    return _UNIT_WEIGHT.get(_normalize_bar_size(bar_size), 0.668)   # default #4


# ── Check 1: Implied-span consistency ───────────────────────────────────────

def _check_implied_span(struct_rows: List[Dict[str, Any]]) -> None:
    """
    For each row with a spacing, compute implied span = qty × spacing.
    All spacing-based rows in a structure should agree on this dimension
    within ±(SPAN_TOL_BARS × spacing).

    Why this catches errors: the most common failure mode is the model
    reading a plan-view "@12oc" zone callout and using the wall's full
    spacing zone as the count rather than reading the explicit bar count
    from the detail section.  That produces qty = 2-3× the correct value.
    """
    spacing_rows = []
    for row in struct_rows:
        sp = _parse_spacing_in(_get(row, "spacing"))
        qty = _qty(row)
        if sp and qty:
            spacing_rows.append((row, sp, qty, sp * qty))   # (row, sp, qty, implied_span)

    if len(spacing_rows) < 2:
        return   # need ≥2 spacing rows to cross-check

    # Compute consensus implied span as the median
    spans = sorted(s for _, _, _, s in spacing_rows)
    mid = len(spans) // 2
    consensus = spans[mid] if len(spans) % 2 else (spans[mid - 1] + spans[mid]) / 2

    for row, sp, qty, implied in spacing_rows:
        tol = _SPAN_TOL_BARS * sp
        if abs(implied - consensus) > tol:
            expected_qty = round(consensus / sp)
            _add_reason(
                row,
                f"spacing_span_mismatch:got_{qty}_@{int(sp)}oc"
                f"_implies_{int(implied)}in_vs_consensus_{int(consensus)}in"
                f"_expected_~{expected_qty}_bars",
            )


# ── Check 2: Tonnage sanity ──────────────────────────────────────────────────

def _check_tonnage(struct_rows: List[Dict[str, Any]], struct_label: str) -> None:
    """
    Sum qty × unit_weight × cut_length for all rows in a structure.
    Anything under 5 lbs is probably not a real structure.
    Anything over 15,000 lbs is almost certainly a calculation error.
    """
    total_lbs = 0.0
    for row in struct_rows:
        qty = _qty(row) or 0
        length_in = _cut_length_in(row) or 0.0
        uw = _unit_weight(_get(row, "bar_size"))
        total_lbs += qty * uw * (length_in / 12.0)

    if total_lbs <= 0:
        return

    if total_lbs < _TONNAGE_MIN_LBS:
        for row in struct_rows:
            _add_reason(row, f"tonnage_low:{int(total_lbs)}lbs_total_check_extraction")
    elif total_lbs > _TONNAGE_MAX_LBS:
        for row in struct_rows:
            _add_reason(row, f"tonnage_high:{int(total_lbs)}lbs_total_check_units")


# ── Check 3: Duplicate signature scan ───────────────────────────────────────

def _check_duplicates(struct_rows: List[Dict[str, Any]]) -> None:
    """
    Two rows with the same (bar_size, location_norm, quantity) within one
    structure are almost always the same physical bars extracted twice.
    """
    seen: Dict[Tuple[str, str, int], int] = {}   # signature → first row index
    for i, row in enumerate(struct_rows):
        size = _normalize_bar_size(_get(row, "bar_size"))
        loc  = _normalize_location(_get(row, "location"))
        qty  = _qty(row)
        if not (size and loc and qty):
            continue
        sig = (size, loc, qty)
        if sig in seen:
            first = seen[sig]
            _add_reason(row, "duplicate_signature:same_size_loc_qty_as_earlier_row")
            _add_reason(struct_rows[first], "duplicate_signature:see_later_duplicate_row")
        else:
            seen[sig] = i


# ── Check 4: Mark qty conflict ───────────────────────────────────────────────

def _check_mark_qty_conflict(struct_rows: List[Dict[str, Any]]) -> None:
    """
    The same explicit bar mark with two different quantities almost always
    means a schedule column was misread (far-right totals vs. quantity).
    """
    mark_qtys: Dict[str, List[Tuple[int, Dict[str, Any]]]] = defaultdict(list)
    for row in struct_rows:
        mark = _get(row, "bar_mark", "bar_marks")
        # Skip auto-marks and blank marks
        if not mark or mark.lower().startswith("auto") or mark == "—":
            continue
        # Normalise list notation ["500"] → "500"
        mark = mark.strip("[]'\" ")
        qty = _qty(row)
        if qty:
            mark_qtys[mark].append((qty, row))

    for mark, entries in mark_qtys.items():
        qtys = {q for q, _ in entries}
        if len(qtys) > 1:
            for qty, row in entries:
                _add_reason(row, f"mark_qty_conflict:mk{mark}_appears_with_{','.join(str(q) for q in sorted(qtys))}")


# ── Check 5: Evidence-text size mismatch ────────────────────────────────────

_BAR_SIZE_IN_TEXT_RE = re.compile(r"#\s*(\d+)", re.IGNORECASE)


def _check_evidence_size(struct_rows: List[Dict[str, Any]]) -> None:
    """
    If the evidence_text contains an explicit bar-size token (#X) that
    differs from the extracted BarSize, the model misread or misassigned
    the row.  Flag when every mention of a bar size in the evidence text
    consistently disagrees with the extracted value.
    """
    for row in struct_rows:
        evidence = _get(row, "evidence_text")
        if not evidence:
            continue
        extracted = _normalize_bar_size(_get(row, "bar_size"))
        if not extracted:
            continue
        found_sizes = {f"#{m}" for m in _BAR_SIZE_IN_TEXT_RE.findall(evidence)}
        if not found_sizes:
            continue
        # Only flag if ALL sizes in evidence text disagree with extracted
        if found_sizes and extracted not in found_sizes:
            listed = ",".join(sorted(found_sizes))
            _add_reason(
                row,
                f"evidence_size_mismatch:text_shows_{listed}_extracted_{extracted}",
            )


# ── Check 6: Oversized quantity guard ───────────────────────────────────────

_QTY_MAX = 500


def _check_oversized_qty(struct_rows: List[Dict[str, Any]]) -> None:
    """
    A single row with quantity > 500 is almost always a spacing-derived
    calculation error or a unit confusion (bars vs total linear feet).
    """
    for row in struct_rows:
        qty = _qty(row)
        if qty and qty > _QTY_MAX:
            _add_reason(row, f"oversized_qty:{qty}_verify_not_linear_feet")


# ── Check 7: Single-row structure completeness ───────────────────────────────

def _check_structure_completeness(struct_rows: List[Dict[str, Any]],
                                  struct_label: str) -> None:
    """
    A structure with only one bar row and no explicit marks is suspicious —
    it is likely a mis-classified noise element (pipe penetration note,
    general callout, etc.) rather than a complete structural element.
    """
    if len(struct_rows) != 1:
        return
    row = struct_rows[0]
    mark = _get(row, "bar_mark", "bar_marks")
    has_mark = bool(mark) and not mark.lower().startswith("auto")
    if not has_mark:
        _add_reason(row, "single_row_no_mark:verify_complete_structure")


# ── Main entry point ─────────────────────────────────────────────────────────

def validate_barlist(bars: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Run all sanity checks on a raw barlist.

    Accepts both raw dicts from ``generate_full_barlist`` (lowercase keys) and
    CSV-sourced dicts (Title-case keys).  Annotates rows with additional
    ``needs_review_reason`` tokens where issues are found.

    Returns the same list (mutated in-place for the caller's convenience).
    """
    if not bars:
        return bars

    # Normalise keys once (we work on a copy so we don't break callers)
    normalised = [_normalize_key(b) for b in bars]

    # ── Group by structure key ───────────────────────────────────────────────
    by_struct: Dict[str, List[Tuple[int, Dict[str, Any]]]] = defaultdict(list)
    for i, row in enumerate(normalised):
        key = _get(row, "structure_key", "structurekey") or "unknown"
        by_struct[key].append((i, row))

    # ── Run per-structure checks ─────────────────────────────────────────────
    for struct_key, indexed_rows in by_struct.items():
        indices  = [i for i, _ in indexed_rows]
        s_rows   = [r for _, r in indexed_rows]
        s_label  = _get(s_rows[0], "structure_label", "structurelabel") if s_rows else ""

        _check_implied_span(s_rows)
        _check_tonnage(s_rows, s_label)
        _check_duplicates(s_rows)
        _check_mark_qty_conflict(s_rows)
        _check_evidence_size(s_rows)
        _check_oversized_qty(s_rows)
        _check_structure_completeness(s_rows, s_label)

        # Write annotations back to original bars list
        for orig_i, norm_row in zip(indices, s_rows):
            reason = norm_row.get("needs_review_reason") or ""
            review = norm_row.get("needs_review", False)
            # Write back using whatever key format the original row uses
            orig = bars[orig_i]
            if _is_titlecase(orig):
                orig["NeedsReviewReason"] = reason
                if review:
                    orig["NeedsReview"] = True
            else:
                orig["needs_review_reason"] = reason
                if review:
                    orig["needs_review"] = True

    return bars


def _is_titlecase(row: Dict[str, Any]) -> bool:
    return any(k[0].isupper() for k in row if k)


# ── Summary helper (used by CLI and tests) ───────────────────────────────────

def summarise_findings(bars: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Return a summary dict: total rows, flagged rows, token frequency."""
    flagged = 0
    token_counts: Dict[str, int] = defaultdict(int)
    for row in bars:
        reason = str(row.get("NeedsReviewReason") or row.get("needs_review_reason") or "")
        tokens = [t for t in reason.split() if t]
        if tokens:
            flagged += 1
            for t in tokens:
                # Normalise: strip value suffix for frequency counting
                base = t.split(":")[0]
                token_counts[base] += 1
    return {
        "total_rows": len(bars),
        "flagged_rows": flagged,
        "flag_pct": round(100.0 * flagged / max(1, len(bars)), 1),
        "token_frequency": dict(sorted(token_counts.items(), key=lambda x: -x[1])),
    }


# ── CLI entrypoint ────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import csv, json

    if len(sys.argv) < 2:
        print(f"Usage: python -m src.barlist_validator  barlist.csv")
        sys.exit(1)

    path = Path(sys.argv[1])
    if not path.exists():
        print(f"ERROR: not found: {path}")
        sys.exit(1)

    with open(path, newline="", encoding="utf-8") as f:
        rows: List[Dict[str, Any]] = list(csv.DictReader(f))

    rows = validate_barlist(rows)
    summary = summarise_findings(rows)

    print(f"\n{'═'*60}")
    print(f"  {path.name}")
    print(f"{'═'*60}")
    print(f"  Total rows  : {summary['total_rows']}")
    print(f"  Flagged     : {summary['flagged_rows']}  ({summary['flag_pct']}%)")
    if summary["token_frequency"]:
        print(f"\n  Issue frequency:")
        for tok, cnt in summary["token_frequency"].items():
            print(f"    {cnt:>3}×  {tok}")
    print()

    # Print flagged rows
    flagged_rows = [
        r for r in rows
        if (r.get("NeedsReviewReason") or r.get("needs_review_reason") or "").strip()
    ]
    if flagged_rows:
        print(f"  Flagged rows:")
        for r in flagged_rows:
            size  = r.get("BarSize") or r.get("bar_size", "")
            qty   = r.get("Quantity") or r.get("quantity", "")
            loc   = r.get("Location") or r.get("location", "")
            reason = r.get("NeedsReviewReason") or r.get("needs_review_reason", "")
            print(f"    {qty:>4} {size:<4}  {loc:<28}  {reason}")

    sys.exit(1 if summary["flagged_rows"] else 0)
