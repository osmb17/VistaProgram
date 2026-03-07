"""
Milestone 3: AI Rebar Estimator - Generate bar lists from structural drawings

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
    # Review guardrails (Milestone hardening)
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
                structure_ref=structure_ref,
                structure_label=structure_label,
                structure_dimensions=structure_dims,
                bar_mark=bar_mark,
                bar_size=bar_size,
                quantity=str(qty),
                length=length,
                hook_left=bar.get('hook_left', 'none'),
                hook_right=bar.get('hook_right', 'none'),
                spacing=spacing,
                location=location,
                description=description,
                evidence_text=f"{qty} {bar_size} {location}",
                bbox_xywh=None,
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
    Milestone 3: AI Rebar Estimator - Generate bar list from structural drawings.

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
