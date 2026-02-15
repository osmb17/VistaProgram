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

    for entry in barlist:
        structure_ref = entry.get('structure_ref')
        structure_label = entry.get('structure_label')
        structure_dims = entry.get('structure_dimensions')

        bars = entry.get('bars', [])

        for bar in bars:
            # Flag for review if quantity is 0 or length is 0-0
            needs_review = False
            review_reasons = []
            qty = bar.get('quantity', 0)
            length = bar.get('length', '0-0')
            if qty == 0:
                needs_review = True
                review_reasons.append("zero_quantity")
            if length == '0-0':
                needs_review = True
                review_reasons.append("zero_length")

            record = BarRecord(
                job_id=job_id,
                page_number=page_number,
                structure_key=f"page_{page_number}",
                structure_ref=structure_ref,
                structure_label=structure_label,
                structure_dimensions=structure_dims,
                bar_mark=bar.get('bar_mark', ''),
                bar_size=bar.get('bar_size', '#4'),
                quantity=str(qty),
                length=length,
                hook_left=bar.get('hook_left', 'none'),
                hook_right=bar.get('hook_right', 'none'),
                spacing=bar.get('spacing', ''),
                location=bar.get('location', ''),
                description=bar.get('description', ''),
                evidence_text=f"{qty} {bar.get('bar_size', '')} {bar.get('location', '')}",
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
