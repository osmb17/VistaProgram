"""
This module uses Claude Vision to extract rebar information from structural drawings,
then calculates bar quantities and lengths using engineering formulas.

Workflow:
1. Use Claude Vision to extract:
   - Structure dimensions (length x width)
   - Rebar callouts (size, spacing, location)
   - Bar marks
2. Calculate bar quantities and lengths using formulas
3. Generate formatted bar list output

This is the full ai rebar estimator, that generates barlists from scratch
"""

from __future__ import annotations
from typing import List, Dict, Any, Optional
from pathlib import Path
import json
import logging
from PIL import Image

from .schema import BarRecord
from .llm_claude import ClaudeExtractor
from .prompts_bar_takeoff import BAR_TAKEOFF_PROMPT
from .rebar_calculator import generate_full_barlist

logger = logging.getLogger(__name__)


def _norm_text(*parts: Any) -> str:
    """
    Normalize mixed fields into one uppercase text blob for rule checks.

    Why this helper exists:
    - Claude output can place important clues in different fields
      (structure_label, notes, evidence_text, etc.).
    - A single normalization path keeps filtering deterministic and easy to audit.
    """
    return " ".join(str(p or "") for p in parts).upper()


def _drop_reason_for_bar_takeoff_structure(struct: Dict[str, Any]) -> Optional[str]:
    """
    Decide whether a structure extracted by the bar-takeoff prompt should be skipped.

    Scope:
    - This only affects bar generation (Milestone 3).
    - It does NOT delete structure inventory rows produced by Milestone 1.

    Why this exists:
    - Some pages include bar schedules/tables and non-estimating details
      (pipe penetrations, wall-corner snippets) that should not generate bars.
    - If we send these into the calculator, we create noisy bar rows that are
      marked for review but still lower useful precision.
    """
    element_type = str(struct.get("element_type") or "").strip().lower()
    label = struct.get("structure_label")
    ref = struct.get("structure_ref")
    notes = struct.get("notes")
    evidence = struct.get("evidence_text")
    text = _norm_text(element_type, label, ref, notes, evidence)

    # 1) Table/schedule noise (not a physical concrete element to quantify).
    schedule_tokens = [
        "BAR LIST", "BAR SCHEDULE", "REBAR SCHEDULE", "BENDING SCHEDULE", "BBS", "BEND SCHEDULE", "SCHEDULE TABLE"
    ]
    if any(tok in text for tok in schedule_tokens):
        return "noise_schedule_table"

    # 2) Penetration details are important drawings, but not top-level slab/wall
    #    quantities for this stage of bar takeoff.
    penetration_tokens = ["PIPE PENETRATION", "CONDUIT PENETRATION", "SLEEVE", "PENETRATION DETAIL"]
    if any(tok in text for tok in penetration_tokens):
        return "noise_pipe_penetration_detail"

    # 3) Wall corner snippets frequently appear as local detailing callouts and
    #    currently produce poor bar rows under slab-focused formulas.
    wall_corner_tokens = ["WALL CORNER", "STRUCTURAL WALL CORNER", "AT SIDE WALL", "SIDE WALL DETAIL"]
    if any(tok in text for tok in wall_corner_tokens):
        return "noise_wall_corner_detail"

    # 4) General/unknown structures with no rebar callouts should never emit bars.
    #    This prevents empty placeholders from reaching the calculator.
    callouts = struct.get("rebar_callouts")
    if element_type in {"general_rebar", "unknown"} and not callouts:
        return "unknown_without_rebar_callouts"

    return None


def _filter_structures_for_bar_takeoff(extracted_data: Dict[str, Any], page_number: int) -> Dict[str, Any]:
    """
    Return a copy of extracted_data with non-estimating structures removed.

    Logging behavior:
    - We log each dropped structure with a deterministic reason.
    - This gives a clear breadcrumb trail when users inspect run logs.
    """
    raw_structures = extracted_data.get("structures", []) or []
    kept: List[Dict[str, Any]] = []
    dropped = 0

    for idx, struct in enumerate(raw_structures, start=1):
        reason = _drop_reason_for_bar_takeoff_structure(struct)
        if reason:
            dropped += 1
            logger.info(
                "Page %s: Dropping bar-takeoff structure %s/%s (%s): label=%s ref=%s type=%s",
                page_number,
                idx,
                len(raw_structures),
                reason,
                struct.get("structure_label"),
                struct.get("structure_ref"),
                struct.get("element_type"),
            )
            continue
        kept.append(struct)

    if dropped:
        logger.info(
            "Page %s: Bar-takeoff prefilter dropped %s of %s extracted structure(s)",
            page_number,
            dropped,
            len(raw_structures),
        )

    # Preserve original payload keys, only swap structures list.
    out = dict(extracted_data)
    out["structures"] = kept
    return out


def extract_rebar_data_with_vision(
    page_img: Image.Image,
    extractor: ClaudeExtractor,
    page_number: int
) -> Dict[str, Any]:
    """
    Use Claude Vision to extract all rebar information from a structural drawing.

    This extracts:
    - Structure dimensions
    - Rebar callouts (size, spacing, location)
    - Bar marks
    - Special requirements

    Args:
        page_img: PIL Image of the page
        extractor: Claude extractor instance
        page_number: Page number for context

    Returns:
        Dict with extracted structure and rebar data
    """
    logger.info(f"Page {page_number}: Extracting rebar data with Claude Vision...")

    try:
        result = extractor._call(
            BAR_TAKEOFF_PROMPT,
            page_img,
            max_tokens=4000,  # Increased for multi-structure pages
            context=f"bar_takeoff_page_{page_number}"
        )
        logger.info(f"Page {page_number}: Extracted {len(result.get('structures', []))} structures with rebar data")
        return result
    except json.JSONDecodeError as e:
        logger.error(f"Page {page_number}: JSON decode error in rebar extraction: {e}")
        return {"structures": []}
    except Exception as e:
        logger.error(f"Page {page_number}: Error in rebar extraction: {e}")
        return {"structures": []}


def _parse_row_bbox(raw) -> list | None:
    """Parse the LLM-returned row_bbox into [x, y, w, h] pixel list, or None."""
    if raw is None:
        return None
    try:
        if isinstance(raw, (list, tuple)) and len(raw) == 4:
            vals = [float(v) for v in raw]
            if all(v >= 0 for v in vals) and vals[2] > 0 and vals[3] > 0:
                return [int(v) for v in vals]
        return None
    except Exception:
        return None


def convert_barlist_to_records(
    barlist: List[Dict[str, Any]],
    job_id: str,
    page_number: int
) -> List[BarRecord]:
    """
    Convert calculated barlist entries to BarRecord objects.

    Args:
        barlist: List of calculated bar entries from rebar_calculator
        job_id: Job ID
        page_number: Page number

    Returns:
        List of BarRecord objects
    """
    records = []

    # -------------------------------------------------------------------------
    # Review guardrails 
    # -------------------------------------------------------------------------
    # Why this block exists:
    # - We want "review_queue.csv" to catch uncertainty instead of silently
    #   accepting weak rows as high-confidence bars.
    # - Barlist rows can look structurally valid but still be low-trust when key
    #   signals are missing (dims/ref/spacing/mark normalization).
    #
    # These checks are intentionally conservative: they do NOT drop rows; they
    # only lower confidence and add explicit review reasons.
    # -------------------------------------------------------------------------
    def _is_blank(v: Any) -> bool:
        return v is None or str(v).strip() == "" or str(v).strip().lower() == "nan"

    def _is_zero_length(length_text: Any) -> bool:
        t = str(length_text or "").strip().lower().replace(" ", "")
        return t in {"", "0", "0-0", "0-00"}

    def _looks_like_bar_size(v: Any) -> bool:
        s = str(v or "").strip().upper().replace(" ", "")
        # Accept common imperial tokens (#4, #5...) and simple metric fallback.
        return bool(s) and (
            s.startswith("#") or s.endswith("MM")
        )

    def _looks_like_spacing(v: Any) -> bool:
        s = str(v or "").strip().lower()
        # Keep this permissive: most extracted spacing uses "in", "ft", or "oc".
        return bool(s) and any(tok in s for tok in ["in", "ft", "oc", "o.c", "@"])

    def _looks_like_cut_length(v: Any) -> bool:
        s = str(v or "").strip().lower()
        # Accept 8-0, 1-0.5 style, plus verbose ft/in text.
        if not s:
            return False
        if "-" in s:
            return True
        return ("ft" in s) or ("in" in s)

    def _looks_like_shape(v: Any) -> bool:
        s = str(v or "").strip().lower()
        return s in {"straight", "hooked", "dowel", "support", "u_bar", "right_angle"}

    def _dims_are_suspicious(dims_text: Any) -> bool:
        t = str(dims_text or "").strip().lower()
        # Flag known placeholders/degenerate dimensions that often indicate
        # extraction failure ("0ft 0in x 0ft 0in", etc.).
        if not t:
            return True
        if "0ft 0in x 0ft 0in" in t or "0-0" in t:
            return True
        return False

    for entry in barlist:
        structure_ref = entry.get('structure_ref')
        structure_label = entry.get('structure_label')
        structure_dims = entry.get('structure_dimensions')

        bars = entry.get('bars', [])

        for bar in bars:
            # Baseline integrity checks:
            # flag clearly invalid geometric output first.
            needs_review = False
            review_reasons = []
            qty = bar.get('quantity', 0)
            length = bar.get('length', '0-0')
            if qty == 0:
                needs_review = True
                review_reasons.append("zero_quantity")
            if _is_zero_length(length):
                needs_review = True
                review_reasons.append("zero_length")

            # Context-quality checks:
            # these catch uncertain rows that otherwise look numerically valid.
            bar_mark = bar.get('bar_mark', '')
            bar_size = bar.get('bar_size', '#4')
            spacing = bar.get('spacing', '')
            location = bar.get('location', '')
            description = bar.get('description', '')
            cut_length = bar.get('cut_length', length)
            bar_shape = bar.get('bar_shape', '')
            bend_type = bar.get('bend_type', '')

            if _is_blank(structure_ref):
                needs_review = True
                review_reasons.append("missing_structure_ref")
            if _dims_are_suspicious(structure_dims):
                needs_review = True
                review_reasons.append("missing_or_bad_structure_dims")
            if _is_blank(bar_mark) or str(bar_mark).strip().upper() == "AUTO":
                needs_review = True
                review_reasons.append("placeholder_bar_mark")
            if not _looks_like_bar_size(bar_size):
                needs_review = True
                review_reasons.append("invalid_bar_size_token")

            # Spacing is expected for most non-perimeter bars.
            # We infer perimeter-like rows from description/location text.
            text_ctx = f"{location} {description}".lower()
            is_perimeter_like = "perimeter" in text_ctx or "footing" in text_ctx
            if (not is_perimeter_like) and (not _looks_like_spacing(spacing)):
                needs_review = True
                review_reasons.append("missing_or_bad_spacing")
            if not _looks_like_cut_length(cut_length):
                needs_review = True
                review_reasons.append("missing_or_bad_cut_length")
            if not _looks_like_shape(bar_shape):
                needs_review = True
                review_reasons.append("missing_or_bad_bar_shape")
            if _is_blank(bend_type):
                needs_review = True
                review_reasons.append("missing_bend_type")

            # Evidence quality: if both location and description are empty,
            # the row is hard to audit manually.
            if _is_blank(location) and _is_blank(description):
                needs_review = True
                review_reasons.append("missing_location_and_description")

            # Keep reasons stable + deduplicated for cleaner downstream analysis.
            review_reasons = sorted(set(review_reasons))

            record = BarRecord(
                job_id=job_id,
                page_number=page_number,
                structure_key=f"page_{page_number}",
                # Structure context
                structure_ref=structure_ref,
                structure_label=structure_label,
                structure_dimensions=structure_dims,
                # Traceability (Step 3/9) — pulled from bar row if rebar_calculator injected them
                plan_view_ref=bar.get('plan_view_ref'),
                governing_detail_ref=bar.get('governing_detail_ref'),
                section_ref=bar.get('section_ref'),
                source_details=bar.get('source_details'),
                # Bar identity
                bar_mark=bar_mark,
                bar_size=bar_size,
                quantity=str(qty),
                spacing=spacing,
                location=location,
                description=description,
                # Bend chart (Step 6)
                bar_shape=bar_shape,
                bend_type=bend_type,
                bend_chart_type=bar.get('bend_chart_type'),
                dim_a=bar.get('dim_a'),
                dim_b=bar.get('dim_b'),
                dim_c=bar.get('dim_c'),
                dim_g=bar.get('dim_g'),
                hook_left=bar.get('hook_left', 'none'),
                hook_right=bar.get('hook_right', 'none'),
                # Cut lengths (Step 7)
                length=length,
                estimated_cut_length=bar.get('estimated_cut_length'),
                fabricator_cut_length=bar.get('fabricator_cut_length'),
                jip_deduction=bar.get('jip_deduction'),
                # Backward-compat aliases
                cut_length=cut_length,
                cut_length_raw=bar.get('cut_length_raw'),
                cut_length_final=bar.get('cut_length_final'),
                # QC
                evidence_text=f"{qty} {bar_size} {location}",
                bbox_xywh=_parse_row_bbox(bar.get('row_bbox') or bar.get('bbox_xywh')),
                confidence=0.85 if not needs_review else 0.5,
                needs_review=needs_review,
                needs_review_reason=" ".join(review_reasons) if review_reasons else None
            )
            records.append(record)

    return records


def extract_bar_takeoff(
    structures: List[Any],  # Not used in new approach
    page_number: int,
    words: List[Dict[str, Any]],  # Not used in new approach
    page_width: int,
    page_height: int,
    page_img_path: Path,
    job_id: str,
    extractor: Optional[ClaudeExtractor] = None,
    use_llm_fallback: bool = False
) -> List[BarRecord]:
    """
     AI Rebar Estimator - Generate bar list from structural drawings.

    New approach (replaces regex-based extraction):
    1. Use Claude Vision to extract dimensions, rebar callouts, bar marks
    2. Calculate bar quantities and lengths using engineering formulas
    3. Generate formatted bar list output

    Args:
        structures: Not used (kept for API compatibility)
        page_number: Current page number
        words: Not used (kept for API compatibility)
        page_width, page_height: Page dimensions
        page_img_path: Path to page image
        job_id: Job identifier
        extractor: ClaudeExtractor instance (required!)
        use_llm_fallback: Not used (always uses Claude Vision)

    Returns:
        List of BarRecord objects with calculated quantities and lengths
    """
    if not extractor:
        logger.warning(f"Page {page_number}: No extractor provided, cannot perform bar takeoff")
        return []

    logger.info(f"Page {page_number}: Starting AI Rebar Estimator...")

    # Step 1: Load page image
    try:
        page_img = Image.open(page_img_path)
    except Exception as e:
        logger.error(f"Page {page_number}: Could not load image: {e}")
        return []

    # Step 2: Extract rebar data with Claude Vision
    extracted_data = extract_rebar_data_with_vision(page_img, extractor, page_number)
    extracted_data = _filter_structures_for_bar_takeoff(extracted_data, page_number)

    if not extracted_data.get('structures'):
        logger.info(f"Page {page_number}: No structures with rebar data found")
        return []

    # Step 3: Calculate bar quantities and lengths
    logger.info(f"Page {page_number}: Calculating bar quantities and lengths...")
    barlist = generate_full_barlist(extracted_data)

    logger.info(f"Page {page_number}: Generated {len(barlist)} barlist entries")

    # Step 4: Convert to BarRecord objects
    records = convert_barlist_to_records(barlist, job_id, page_number)

    logger.info(f"Page {page_number}: Created {len(records)} bar records")

    return records
