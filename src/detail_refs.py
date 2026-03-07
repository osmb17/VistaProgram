"""
Milestone 2: Detail Reference Detection and Linking

This module identifies and links rebar detail callouts, section references,
notes, and bar marks to structures identified in Milestone 1.

Strategy:
1. Deterministic regex-based detection (primary)
2. LLM fallback only when deterministic finds nothing (optional)
"""

from __future__ import annotations
from typing import List, Dict, Any, Tuple, Optional
from pathlib import Path
import re
import logging
from PIL import Image

from .schema import StructureRecord, DetailLink
from .llm_claude import ClaudeExtractor

logger = logging.getLogger(__name__)


# =============================================================================
# REGEX PATTERNS FOR REFERENCE DETECTION
# =============================================================================

# Detail bubbles: "Detail 3", "Detail A", "DTL 3", etc.
DETAIL_PATTERN = re.compile(
    r'\b(?:DETAIL|DTL\.?|DET\.?)\s+([A-Z0-9]+)\b',
    re.IGNORECASE
)

# Section references: "Section B", "Sect. A", "Sec A", etc.
SECTION_PATTERN = re.compile(
    r'\b(?:SECTION|SECT\.?|SEC\.?)\s+([A-Z0-9]+)\b',
    re.IGNORECASE
)

# Sheet references: "3/S-501", "2/A-3", etc. (detail on another sheet)
SHEET_REF_PATTERN = re.compile(
    r'\b(\d+)\s*/\s*([A-Z]-?\d+)\b',
    re.IGNORECASE
)

# Note references: "Note 7", "See Note 3", "TYP.", etc.
NOTE_PATTERN = re.compile(
    r'\b(?:SEE\s+)?NOTE\s+(\d+)\b|\bTYP\.?\b',
    re.IGNORECASE
)

# Bar mark references: "A004", "A401" (only when near structure, not in BBS)
# We'll be conservative: only accept when it's isolated, not in a dense table
BAR_MARK_PATTERN = re.compile(
    r'\b([A-Z]\d{3,4})\b'
)


# =============================================================================
# BBOX UTILITIES
# =============================================================================

def pad_bbox(bbox_xywh: Tuple[int, int, int, int],
             padding: int,
             page_width: int,
             page_height: int) -> Tuple[int, int, int, int]:
    """
    Pad a bbox by N pixels on all sides, clamped to page bounds.

    Args:
        bbox_xywh: (x, y, width, height) in page pixels
        padding: pixels to add on each side
        page_width, page_height: page dimensions for clamping

    Returns:
        Padded bbox (x, y, width, height)

    Why: We search for references AROUND the structure, not just inside it.
    Detail bubbles and notes are often placed near (above/below/beside) the
    structure they reference.
    """
    x, y, w, h = bbox_xywh
    new_x = max(0, x - padding)
    new_y = max(0, y - padding)
    new_w = min(page_width - new_x, w + 2 * padding)
    new_h = min(page_height - new_y, h + 2 * padding)
    return (new_x, new_y, new_w, new_h)


def words_in_bbox(words: List[Dict[str, Any]],
                  bbox_xywh: Tuple[int, int, int, int]) -> List[Dict[str, Any]]:
    """
    Filter words to those whose bbox overlaps with the given bbox.

    Args:
        words: List of word dicts with 'text' and 'bbox' (x0,y0,x1,y1)
        bbox_xywh: (x, y, width, height) search window

    Returns:
        List of words inside or overlapping the bbox

    Why: We only scan words near the structure to avoid false positives
    from unrelated parts of the drawing (e.g., bar schedules elsewhere).
    """
    x, y, w, h = bbox_xywh
    x1, y1 = x + w, y + h

    result = []
    for word in words:
        if 'bbox' not in word or not word.get('text'):
            continue
        wx0, wy0, wx1, wy1 = word['bbox']

        # Check for overlap
        if wx1 >= x and wx0 <= x1 and wy1 >= y and wy0 <= y1:
            result.append(word)

    return result


def find_anchor_bbox(text_to_find: str,
                     words: List[Dict[str, Any]],
                     page_width: int,
                     page_height: int) -> Optional[Tuple[int, int, int, int]]:
    """
    Search for a text string in word list and return a bbox around it.

    Args:
        text_to_find: Label like "WALL W2" or "FTG F-1"
        words: Page word list
        page_width, page_height: For padding

    Returns:
        bbox_xywh if found, else None

    Why: Some structures have no bbox but have labels like "WALL W2".
    We search for that label in the page words to anchor our search window.
    """
    if not text_to_find:
        return None

    text_upper = text_to_find.upper().strip()
    for word in words:
        if word.get('text', '').upper().strip() == text_upper:
            wx0, wy0, wx1, wy1 = word['bbox']
            w = wx1 - wx0
            h = wy1 - wy0
            # Return bbox with some padding
            return pad_bbox((wx0, wy0, w, h), padding=200, page_width=page_width, page_height=page_height)

    return None


# =============================================================================
# DETERMINISTIC REFERENCE DETECTION
# =============================================================================

def detect_detail_refs(window_words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Detect detail bubble references like "Detail 3", "Detail A".

    Returns:
        List of dicts with keys: kind, ref, sheet, evidence, bbox, confidence
    """
    refs = []
    for word in window_words:
        text = word.get('text', '')
        match = DETAIL_PATTERN.search(text)
        if match:
            detail_id = match.group(1)
            refs.append({
                'kind': 'detail_bubble',
                'ref': f"Detail {detail_id}",
                'sheet': None,
                'evidence': text[:80],
                'bbox': word.get('bbox'),
                'confidence': 0.9  # Strong pattern
            })
    return refs


def detect_section_refs(window_words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Detect section references like "Section B", "Sect. A".
    """
    refs = []
    for word in window_words:
        text = word.get('text', '')
        match = SECTION_PATTERN.search(text)
        if match:
            section_id = match.group(1)
            refs.append({
                'kind': 'section_ref',
                'ref': f"Section {section_id}",
                'sheet': None,
                'evidence': text[:80],
                'bbox': word.get('bbox'),
                'confidence': 0.85
            })
    return refs


def detect_sheet_refs(window_words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Detect sheet references like "3/S-501", "2/A-3".
    These indicate detail is on another sheet.
    """
    refs = []
    for word in window_words:
        text = word.get('text', '')
        match = SHEET_REF_PATTERN.search(text)
        if match:
            detail_num = match.group(1)
            sheet = match.group(2)
            refs.append({
                'kind': 'sheet_ref',
                'ref': f"{detail_num}/{sheet}",
                'sheet': sheet,
                'evidence': text[:80],
                'bbox': word.get('bbox'),
                'confidence': 0.9
            })
    return refs


def detect_note_refs(window_words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Detect note references like "Note 7", "See Note 3", "TYP.".
    """
    refs = []
    for word in window_words:
        text = word.get('text', '')
        match = NOTE_PATTERN.search(text)
        if match:
            if 'TYP' in text.upper():
                ref_text = "TYP."
            else:
                note_num = match.group(1)
                ref_text = f"Note {note_num}"

            refs.append({
                'kind': 'note_ref',
                'ref': ref_text,
                'sheet': None,
                'evidence': text[:80],
                'bbox': word.get('bbox'),
                'confidence': 0.8
            })
    return refs


def detect_bar_mark_refs(window_words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Detect bar mark references like "A004", "A401".

    Important: Only detect if:
    - The mark appears isolated (not in a dense table/schedule)
    - Limited to a few occurrences in the window (not 50+ marks = BBS)

    Why: Bar marks in a bar bending schedule are NOT callouts. We only want
    isolated marks that reference a specific bar near a structure.
    """
    refs = []
    candidates = []

    for word in window_words:
        text = word.get('text', '').strip()
        match = BAR_MARK_PATTERN.fullmatch(text)
        if match:
            candidates.append({
                'kind': 'bar_mark_ref',
                'ref': match.group(1),
                'sheet': None,
                'evidence': text,
                'bbox': word.get('bbox'),
                'confidence': 0.7  # Lower confidence (could be false positive)
            })

    # Heuristic: if we found >10 bar marks in window, it's likely a schedule
    # Don't return any bar marks in that case
    if len(candidates) > 10:
        logger.debug(f"Skipping {len(candidates)} bar marks (likely BBS table)")
        return []

    # Otherwise, return the few isolated marks found
    return candidates[:5]  # Cap at 5 to avoid spam


def detect_all_refs(window_words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Run all deterministic detectors and return combined refs.

    Returns:
        List of ref dicts with: kind, ref, sheet, evidence, bbox, confidence
    """
    refs = []
    refs.extend(detect_detail_refs(window_words))
    refs.extend(detect_section_refs(window_words))
    refs.extend(detect_sheet_refs(window_words))
    refs.extend(detect_note_refs(window_words))
    refs.extend(detect_bar_mark_refs(window_words))
    return refs


# =============================================================================
# LLM FALLBACK (Optional, only when deterministic finds nothing)
# =============================================================================

LLM_FALLBACK_PROMPT = """You are analyzing a SMALL CROP from a structural drawing near a specific structure element.

Your task: Identify ONLY detail callouts, section references, notes, and bar mark references in this crop.

Return ONLY references like:
- Detail bubbles: "Detail 3", "Detail A", "DTL 2"
- Section refs: "Section B", "Sect. A"
- Sheet refs: "3/S-501", "2/A-3"
- Note refs: "Note 7", "See Note 3", "TYP."
- Bar marks: "A004", "A401" (only if isolated, not part of a large table)

DO NOT extract full bar lists or bending schedules.

Respond with ONLY valid JSON:
{
  "references": [
    {
      "kind": "detail_bubble|section_ref|note_ref|sheet_ref|bar_mark_ref",
      "ref": "Detail 3",
      "sheet": null,
      "evidence": "short text snippet",
      "confidence": 0.0
    }
  ]
}

CRITICAL:
1) JSON only. No markdown.
2) Use null if field is unknown.
3) Keep evidence <= 80 chars.
4) If no references found: {"references": []}
"""


def detect_refs_llm_fallback(crop_img: Image.Image,
                              extractor: ClaudeExtractor,
                              structure_key: str) -> List[Dict[str, Any]]:
    """
    LLM fallback: when deterministic detection finds nothing, ask Claude.

    Args:
        crop_img: Small image crop around structure
        extractor: ClaudeExtractor instance
        structure_key: For logging/context

    Returns:
        List of ref dicts (same format as deterministic)

    Why: Some drawings have handwritten callouts, unusual formats, or
    references that regex can't catch. LLM can handle these edge cases.
    But we only use it as a fallback to save API costs.
    """
    logger.info(f"LLM fallback for structure {structure_key}")

    try:
        # Use ClaudeExtractor's _call method directly with custom prompt
        # Note: We'll need to access it or create a new method
        # For now, let's use a small max_tokens since we only expect a few refs
        from . import prompts
        import json

        response = extractor._call(
            prompt=LLM_FALLBACK_PROMPT,
            image=crop_img,
            max_tokens=800,
            context=f"detail_refs:{structure_key}"
        )

        refs = response.get('references', [])
        logger.info(f"LLM fallback returned {len(refs)} refs for {structure_key}")

        # Normalize format
        normalized = []
        for r in refs:
            normalized.append({
                'kind': r.get('kind', 'unknown'),
                'ref': r.get('ref', ''),
                'sheet': r.get('sheet'),
                'evidence': r.get('evidence', '')[:80],
                'bbox': None,  # LLM doesn't give us bbox
                'confidence': float(r.get('confidence', 0.6))
            })
        return normalized

    except Exception as e:
        logger.warning(f"LLM fallback failed for {structure_key}: {e}")
        return []


# =============================================================================
# MAIN EXTRACTION FUNCTION
# =============================================================================

def extract_detail_links(
    structures: List[StructureRecord],
    page_number: int,
    words: List[Dict[str, Any]],
    page_width: int,
    page_height: int,
    page_img_path: Path,
    extractor: Optional[ClaudeExtractor] = None,
    use_llm_fallback: bool = False
) -> List[DetailLink]:
    """
    Extract detail/callout links for all structures on a page.

    Args:
        structures: List of StructureRecord from Milestone 1
        page_number: Current page number
        words: Page word list with 'text' and 'bbox'
        page_width, page_height: Page dimensions
        page_img_path: Path to rendered page image (for LLM fallback)
        extractor: ClaudeExtractor instance (if LLM fallback enabled)
        use_llm_fallback: Whether to use LLM when deterministic finds nothing

    Returns:
        List of DetailLink records

    Strategy per structure:
    1. Determine search window bbox (padded or heuristic)
    2. Get words in window
    3. Run deterministic regex detectors
    4. If no refs found and LLM fallback enabled: try LLM
    5. Create DetailLink records
    """
    links = []

    for idx, struct in enumerate(structures):
        # Generate stable structure key
        structure_key = struct.region_id or f"page_{page_number}_struct_{idx}"

        # Step A: Determine search window
        window_bbox = None

        if struct.bbox_xywh:
            # Pad existing bbox by 300px (typical callout spacing)
            window_bbox = pad_bbox(struct.bbox_xywh, padding=300, page_width=page_width, page_height=page_height)
            logger.debug(f"Structure {structure_key}: using padded bbox {window_bbox}")

        else:
            # No bbox: try to find anchor using label or location_ref
            anchor_text = struct.element_label or struct.location_ref
            if anchor_text:
                window_bbox = find_anchor_bbox(anchor_text, words, page_width, page_height)
                if window_bbox:
                    logger.debug(f"Structure {structure_key}: found anchor for '{anchor_text}' at {window_bbox}")

            if not window_bbox:
                # Fallback: use bottom-right quadrant heuristic (common bar list area)
                # This is a last resort for structures with no bbox and no label match
                qx = page_width // 2
                qy = page_height // 2
                window_bbox = (qx, qy, page_width - qx, page_height - qy)
                logger.debug(f"Structure {structure_key}: using bottom-right quadrant heuristic")

        # Step B: Get words in window
        window_words = words_in_bbox(words, window_bbox)
        logger.info(f"Structure {structure_key}: window has {len(window_words)} words")

        # Step C: Deterministic detection
        refs = detect_all_refs(window_words)
        logger.info(f"Structure {structure_key}: found {len(refs)} refs (deterministic)")

        # Step D: LLM fallback (optional)
        if len(refs) == 0 and use_llm_fallback and extractor:
            # Crop the window from page image
            try:
                page_img = Image.open(page_img_path).convert("RGB")
                x, y, w, h = window_bbox
                crop_img = page_img.crop((x, y, x + w, y + h))
                llm_refs = detect_refs_llm_fallback(crop_img, extractor, structure_key)
                refs.extend(llm_refs)
                logger.info(f"Structure {structure_key}: LLM fallback added {len(llm_refs)} refs")
            except Exception as e:
                logger.warning(f"Structure {structure_key}: LLM fallback failed: {e}")

        # Step E: Create DetailLink records
        for ref in refs:
            # Determine needs_review
            needs_review = False
            review_reason = []

            if ref['confidence'] < 0.7:
                needs_review = True
                review_reason.append("low_confidence")

            if ref['kind'] == 'unknown':
                needs_review = True
                review_reason.append("unknown_kind")

            if struct.bbox_xywh is None:
                needs_review = True
                review_reason.append("heuristic_anchor")

            # Convert bbox from (x0,y0,x1,y1) to (x,y,w,h) if present
            ref_bbox = None
            if ref.get('bbox'):
                bx0, by0, bx1, by1 = ref['bbox']
                ref_bbox = (int(bx0), int(by0), int(bx1 - bx0), int(by1 - by0))

            link = DetailLink(
                job_id=struct.job_id,
                page_number=page_number,
                structure_key=structure_key,
                element_type=struct.element_type,
                element_label=struct.element_label,
                location_ref=struct.location_ref,
                detail_kind=ref['kind'],
                detail_ref=ref['ref'],
                detail_sheet=ref.get('sheet'),
                evidence_text=ref['evidence'],
                bbox_xywh=ref_bbox,
                confidence=ref['confidence'],
                needs_review=needs_review,
                needs_review_reason=" ".join(review_reason) if review_reason else None
            )
            links.append(link)

    return links
