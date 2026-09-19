"""
Deterministic bar schedule extraction using pdfplumber vector layer.

For pages detected as barlist / bar-schedule pages, Vision has an F1 of ~0.19
because it cannot reliably read narrow mark columns from rendered table images.
This module extracts marks, quantities, sizes, and lengths directly from the
PDF vector text layer — no image OCR uncertainty.

Usage
-----
    from .schedule_table_extractor import enrich_extracted_data_with_pdfplumber

    # After Vision produces extracted_data, enrich it:
    n_enriched = enrich_extracted_data_with_pdfplumber(
        extracted_data, pdf_path, page_number
    )
    logger.info("pdfplumber enriched %d callout marks", n_enriched)

The enrichment preserves unassigned schedule evidence for review. Physical
association requires a defensible explicit instance reference plus bar mark;
size and quantity similarity are diagnostic only. Schedule completeness is
tracked independently from the count returned by the legacy enrichment API.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .ingest import extract_tables_from_page_pdfplumber

try:
    from PIL import Image as _PILImage
except ImportError:
    _PILImage = None  # type: ignore

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Column-header detection patterns
# ---------------------------------------------------------------------------
_MARK_H   = re.compile(r"\b(mark|mk|bar[\s_]?mark|bar[\s_]?no\.?|no\.?)\b", re.I)
_QTY_H    = re.compile(r"\b(qty|quantity|count|pcs|no[\s_]?of[\s_]?bars?)\b", re.I)
_SIZE_H   = re.compile(r"\b(size|bar[\s_]?size|dia\.?|diameter)\b", re.I)
_LENGTH_H = re.compile(r"\b(length|cut[\s_]?length|total[\s_]?length|len\.?|lg\.?)\b", re.I)
_BEND_H   = re.compile(r"\b(bend|shape|type|bend[\s_]?type)\b", re.I)
_DESC_H   = re.compile(r"\b(desc(?:ription)?|location|remarks?|notes?)\b", re.I)
_DIM_A_H  = re.compile(r"^A$", re.I)
_DIM_B_H  = re.compile(r"^B$", re.I)
_DIM_G_H  = re.compile(r"^G$", re.I)

# Valid bar mark: optional 0-2 letters, then 1-4 digits, optional trailing letter
_MARK_RE  = re.compile(r"^[A-Z]{0,2}\d{1,4}[A-Z]?$")

# Bar size in text: "#5", "5", "#  5"
_BAR_SIZE_RE = re.compile(r"#?\s*(\d{1,2})")

# Feet-inches length: "6-3", "6' 3\"", "6'3", "0-10.5"
_FT_IN_RE = re.compile(r"""
    (?:(\d+)\s*['`\-]\s*(\d+(?:\.\d+)?)[\"']?)   # 6-3  or  6'3"
    | (\d+(?:\.\d+)?)\s*'                          # 6.5'
""", re.VERBOSE)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _cell(row: List[Optional[str]], idx: Optional[int]) -> str:
    """Safe cell read — returns '' if index is None or out of bounds."""
    if idx is None or not (0 <= idx < len(row)):
        return ""
    return str(row[idx] or "").strip()


def _normalize_bar_size(raw: str) -> Optional[str]:
    if not raw:
        return None
    m = _BAR_SIZE_RE.search(raw)
    if m:
        n = int(m.group(1))
        if 2 <= n <= 18:
            return f"#{n}"
    return None


def _normalize_length(raw: str) -> Optional[str]:
    """
    Convert various length notations to feet-inches string "F-I".

    Accepted inputs: "6-3", "6'3\"", "6' 3\"", "6.5'", "0-10"
    Returns: "6-3", "6-6", "0-10" etc.  Returns None if unparseable.
    """
    s = str(raw or "").strip()
    if not s:
        return None

    # Already canonical feet-inches: "6-3", "0-10.5"
    m = re.match(r"^(\d+)-(\d+(?:\.\d+)?)$", s)
    if m:
        return s

    m = _FT_IN_RE.search(s)
    if m:
        if m.group(1) is not None:          # feet-inches form
            return f"{m.group(1)}-{m.group(2)}"
        if m.group(3) is not None:          # decimal-feet form
            ft = float(m.group(3))
            ft_int = int(ft)
            inch = round((ft - ft_int) * 12)
            return f"{ft_int}-{inch}"

    return None


def _is_header_row(row: List[Optional[str]]) -> bool:
    """True if the row contains enough column-header keywords to be a header."""
    text = " ".join(str(c or "") for c in row).lower()
    words = set(re.findall(r"\b\w+\b", text))
    header_words = {"mark", "mk", "qty", "quantity", "size", "length", "bend",
                    "description", "shape", "bar", "no"}
    return len(words & header_words) >= 2


def _detect_columns(header_row: List[Optional[str]]) -> Dict[str, int]:
    """Map logical column names to their 0-based index in the header row."""
    cols: Dict[str, int] = {}
    for i, cell in enumerate(header_row or []):
        s = str(cell or "").strip()
        if not s:
            continue
        if _MARK_H.search(s) and "mark" not in cols:
            cols["mark"] = i
        if _QTY_H.search(s) and "qty" not in cols:
            cols["qty"] = i
        if _SIZE_H.search(s) and "size" not in cols:
            cols["size"] = i
        if _LENGTH_H.search(s) and "length" not in cols:
            cols["length"] = i
        if _BEND_H.search(s) and "bend" not in cols:
            cols["bend"] = i
        if _DESC_H.search(s) and "desc" not in cols:
            cols["desc"] = i
        if _DIM_A_H.fullmatch(s) and "dim_a" not in cols:
            cols["dim_a"] = i
        if _DIM_B_H.fullmatch(s) and "dim_b" not in cols:
            cols["dim_b"] = i
        if _DIM_G_H.fullmatch(s) and "dim_g" not in cols:
            cols["dim_g"] = i
    return cols


def _parse_table(table: List[List[Optional[str]]]) -> List[Dict[str, Any]]:
    """
    Parse one pdfplumber table into a list of callout-ready dicts.

    Each returned dict has at minimum:
        bar_size (str), bar_marks (list), quantity (int|None),
        bar_type ("fixed_qty"), evidence_text (str)
    Plus optional: dim_a, dim_b, dim_g, description, bend_type.
    """
    if not table:
        return []

    # Locate header row (first row that looks like headers, within first 6)
    cols: Dict[str, int] = {}
    header_idx: int = -1
    for i, row in enumerate(table[:6]):
        candidate = _detect_columns(row)
        if len(candidate) >= 2:
            cols = candidate
            header_idx = i
            break

    if not cols or header_idx < 0:
        logger.debug("schedule_table_extractor: table has no recognisable header row")
        return []

    logger.debug("schedule_table_extractor: columns detected: %s", cols)

    callouts: List[Dict[str, Any]] = []
    for row in table[header_idx + 1:]:
        if not row:
            continue
        # Skip completely blank rows
        if all(c is None or str(c).strip() == "" for c in row):
            continue

        mark_raw  = _cell(row, cols.get("mark"))
        qty_raw   = _cell(row, cols.get("qty"))
        size_raw  = _cell(row, cols.get("size"))
        length_raw = _cell(row, cols.get("length"))
        desc_raw  = _cell(row, cols.get("desc"))
        bend_raw  = _cell(row, cols.get("bend"))
        dim_a_raw = _cell(row, cols.get("dim_a"))
        dim_b_raw = _cell(row, cols.get("dim_b"))
        dim_g_raw = _cell(row, cols.get("dim_g"))

        # Bar size is mandatory — skip unusable rows
        bar_size = _normalize_bar_size(size_raw)
        if not bar_size:
            continue

        # Mark — validate strictly; blank is allowed (mark may be empty on some rows)
        mark = re.sub(r"\s+", "", mark_raw).upper()
        if not _MARK_RE.fullmatch(mark):
            mark = ""

        # Quantity
        qty: Optional[int] = None
        if qty_raw:
            m = re.search(r"\d+", qty_raw)
            if m:
                qty = int(m.group())

        # Length — prefer explicit length column, fall back to dim_b
        length = _normalize_length(length_raw) or _normalize_length(dim_b_raw)

        # Assemble evidence text for traceability
        parts = [p for p in [mark, bar_size, qty_raw, length_raw or dim_b_raw, desc_raw] if p]
        evidence_text = " ".join(parts)

        callout: Dict[str, Any] = {
            "bar_marks":    [mark] if mark else [],
            "bar_mark":     mark,
            "bar_size":     bar_size,
            "quantity":     qty,
            "bar_type":     "fixed_qty",
            "location":     desc_raw,
            "description":  desc_raw,
            "evidence_text": evidence_text,
            "source_kind":  "pdfplumber_schedule",
        }

        if length:
            callout["dim_b"] = length
            callout["cut_length_final"] = length

        _dim_a = _normalize_length(dim_a_raw)
        if _dim_a:
            callout["dim_a"] = _dim_a

        _dim_g = _normalize_length(dim_g_raw)
        if _dim_g:
            callout["dim_g"] = _dim_g

        if bend_raw:
            callout["bend_type"] = bend_raw

        callouts.append(callout)
        logger.debug(
            "schedule_table_extractor: row → mark=%r size=%s qty=%s length=%s",
            mark, bar_size, qty, length,
        )

    return callouts


def extract_schedule_callouts(
    pdf_path: Path,
    page_number: int,
) -> Optional[List[Dict[str, Any]]]:
    """
    Try to extract schedule-table callouts from a PDF page via pdfplumber.

    Returns a non-empty list of callout dicts if a parseable schedule table
    is found in the vector layer, otherwise None.  None is returned (not [])
    so callers can distinguish "no tables found" from "tables found but empty".
    """
    tables = extract_tables_from_page_pdfplumber(pdf_path, page_number)
    if not tables:
        logger.info(
            "schedule_table_extractor: page %d — no vector tables found",
            page_number,
        )
        return None

    all_callouts: List[Dict[str, Any]] = []
    for t_idx, table in enumerate(tables):
        rows = _parse_table(table)
        logger.info(
            "schedule_table_extractor: page %d table[%d] — %d / %d rows parsed",
            page_number, t_idx, len(rows), max(0, len(table) - 1),
        )
        all_callouts.extend(rows)

    if not all_callouts:
        logger.info(
            "schedule_table_extractor: page %d — tables found but no parseable rows",
            page_number,
        )
        return None

    return all_callouts


# ---------------------------------------------------------------------------
# Mark-enrichment pass
# ---------------------------------------------------------------------------

def _make_mark_key(bar_size: Optional[str], qty: Optional[int]) -> Optional[Tuple]:
    """Similarity key for ambiguity diagnostics; never establishes row identity."""
    if not bar_size:
        return None
    # Normalise size: "#5" → "5"
    size_num = re.search(r"\d+", str(bar_size or ""))
    if not size_num:
        return None
    return (size_num.group(), qty)


def enrich_extracted_data_with_pdfplumber(
    extracted_data: Dict[str, Any],
    pdf_path: Path,
    page_number: int,
) -> int:
    """Vector-first schedule reconciliation with completeness diagnostics.

    Return the number of matched/preserved observations for legacy callers;
    orchestration uses _schedule_status rather than this count as completeness.
    Marks plus defensible instance/table scope are required for reconciliation.
    Size/quantity similarity never establishes identity.
    """
    from .schedule_recovery import enrich_with_status
    _status, enriched = enrich_with_status(
        extracted_data, extract_tables_from_page_pdfplumber(pdf_path, page_number), page_number)
    return enriched


# ---------------------------------------------------------------------------
# Schedule table region detection — for Vision crop fallback
# ---------------------------------------------------------------------------

# Words that strongly suggest we're inside a schedule table header or data row.
_SCHED_HEADER_WORDS = re.compile(
    r"\b(mark|mk|bar[\s_]?mark|qty|quantity|size|bar[\s_]?size|length|len|"
    r"bend|shape|description|desc|location|no\.?)\b",
    re.I,
)

# Data-row patterns: rebar marks (100-999), bar sizes (#3-#11), small counts (1-999)
_SCHED_DATA_RE = re.compile(
    r"(?:#\s*\d{1,2}|\b\d{3,4}\b|\b[A-Z]\d{1,3}\b)"
)


def find_schedule_table_bbox(
    words: List[Dict[str, Any]],
    page_width: int,
    page_height: int,
    min_header_hits: int = 2,
    row_gap_threshold_frac: float = 0.04,
) -> Optional[Tuple[int, int, int, int]]:
    """
    Find the bounding box of a rebar schedule table on the page using word positions.

    Strategy:
      1. Find the y-band that contains schedule header keywords (mark, size, qty…).
      2. Starting from the header y-band, walk downward collecting words until a
         large vertical gap (> row_gap_threshold_frac × page_height) is seen —
         that marks the end of the table.
      3. Return (x0, y0, x1, y1) in image pixels, with 2% page padding.

    Args:
        words:     List of word dicts with "text" and "bbox": [x0, y0, x1, y1].
        page_width, page_height: Image dimensions in pixels.
        min_header_hits:    Number of header-keyword words required to declare a header row.
        row_gap_threshold_frac: Fraction of page height that constitutes a table break.

    Returns:
        (x0, y0, x1, y1) bounding box in pixels, or None if no table region found.
    """
    if not words:
        return None

    # ── 1. Find header row band ───────────────────────────────────────────
    header_words = [w for w in words if _SCHED_HEADER_WORDS.search(str(w.get("text") or ""))]
    if len(header_words) < min_header_hits:
        logger.debug(
            "find_schedule_table_bbox: only %d header keyword(s) found — no schedule region",
            len(header_words),
        )
        return None

    # Header y band: median y of header words ± half an estimated row height
    header_ys = [(w["bbox"][1] + w["bbox"][3]) / 2 for w in header_words]
    header_y_median = sorted(header_ys)[len(header_ys) // 2]
    row_height_est = max(
        max(w["bbox"][3] - w["bbox"][1] for w in header_words if len(w.get("bbox", [])) == 4),
        8,
    )
    header_band_top = header_y_median - row_height_est * 1.5
    header_band_bot = header_y_median + row_height_est * 1.5

    # ── 2. Collect table words below the header ───────────────────────────
    gap_threshold_px = page_height * row_gap_threshold_frac

    # All words at or below the header band top, sorted by y
    below_words = [
        w for w in words
        if len(w.get("bbox", [])) == 4 and w["bbox"][1] >= header_band_top
    ]
    below_words.sort(key=lambda w: w["bbox"][1])

    table_words: List[Dict[str, Any]] = []
    last_bottom = header_band_bot

    for w in below_words:
        top = w["bbox"][1]
        # Gap since last row — stop here
        if top - last_bottom > gap_threshold_px and table_words:
            break
        table_words.append(w)
        last_bottom = max(last_bottom, w["bbox"][3])

    if not table_words:
        return None

    # ── 3. Compute bounding box with 2% padding ───────────────────────────
    pad_x = max(int(page_width * 0.02), 10)
    pad_y = max(int(page_height * 0.02), 10)

    x0 = max(0, int(min(w["bbox"][0] for w in table_words)) - pad_x)
    y0 = max(0, int(min(w["bbox"][1] for w in table_words)) - pad_y)
    x1 = min(page_width,  int(max(w["bbox"][2] for w in table_words)) + pad_x)
    y1 = min(page_height, int(max(w["bbox"][3] for w in table_words)) + pad_y)

    if (x1 - x0) < 50 or (y1 - y0) < 30:
        logger.debug("find_schedule_table_bbox: computed bbox too small — skipping")
        return None

    logger.info(
        "find_schedule_table_bbox: table region = (%d, %d, %d, %d)  "
        "%d table words, header at y≈%.0f",
        x0, y0, x1, y1, len(table_words), header_y_median,
    )
    return (x0, y0, x1, y1)


def crop_and_upscale(
    page_img: "Image.Image",
    bbox: Tuple[int, int, int, int],
    scale: float = 2.0,
) -> "Image.Image":
    """
    Crop page_img to bbox and upscale by `scale` using LANCZOS resampling.

    Upscaling a 300 DPI crop by 2× gives Vision a 600 DPI effective image —
    characters that were 8px tall become 16px, clearing the readability threshold.

    Args:
        page_img: Full-page PIL Image (RGB or RGBA).
        bbox:     (x0, y0, x1, y1) crop rectangle in page pixels.
        scale:    Upscale factor (default 2.0 → ~600 DPI from a 300 DPI base).

    Returns:
        A new PIL Image of the cropped and upscaled region.
    """
    if _PILImage is None:
        raise ImportError("Pillow is required for crop_and_upscale()")

    from .coordinate_frames import crop_image, image_frame, resize_image
    parent = image_frame(page_img)
    crop = crop_image(page_img, bbox, f"{parent.frame_id}:schedule", "SCHEDULE_CROP_PIXELS")
    new_w = int(crop.width * scale)
    new_h = int(crop.height * scale)
    return resize_image(crop, (new_w, new_h), f"{parent.frame_id}:schedule:upscaled", "SCHEDULE_CROP_PIXELS")
