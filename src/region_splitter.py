"""
region_splitter.py
==================
Splits a plan sheet page into independent drawing sub-regions so that each
detail, section, plan view, or schedule is extracted in isolation.

Two-stage approach
------------------
Stage 1 — OpenCV projection profile (fast, zero API cost)
    Converts the rendered page PNG to grayscale, finds whitespace "gutters"
    between drawings using horizontal/vertical projection profiles, and
    recursively splits the page into rectangular sub-regions.

Stage 2 — Claude visual map pass (fallback)
    When Stage 1 produces only one region (can't split cleanly), a low-res
    thumbnail of the page is sent to Claude with a lightweight prompt that
    returns labelled bounding boxes for every distinct drawing region.

Output
------
List[DrawingRegion] — each with a [x, y, w, h] bbox in full-page pixel coords
plus a label, region_type, and source ("opencv" | "llm" | "full_page").

Crop helper
-----------
crop_region_to_file() saves a padded crop to
    <out_dir>/pages/crops/page_XXX_region_YYY.png
and returns the Path so the bar-takeoff caller can hand it to Claude Vision.

Bbox translator
---------------
translate_bar_bboxes() shifts bar.bbox_xywh from crop-relative to full-page
pixel coordinates so highlights in the interactive barlist land correctly.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Tuning constants
# ---------------------------------------------------------------------------
# Minimum whitespace gap (pixels at 300 DPI) to count as a split boundary
MIN_GAP_PX = 30
# Minimum dimension (pixels) for a region to be worth extracting separately
MIN_REGION_PX = 250
# Padding added around each crop so callouts on the boundary aren't clipped
CROP_PADDING_PX = 40
# Max number of regions we'll extract per page (guards against over-splitting)
MAX_REGIONS = 12
# Thumbnail long-edge for the Claude map pass (keeps cost down)
MAP_PASS_MAX_PX = 1200


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------
@dataclass
class DrawingRegion:
    bbox: Tuple[int, int, int, int]   # (x, y, w, h) in full-page pixel coords
    label: str = ""
    region_type: str = "detail"       # detail | plan | section | schedule | notes
    confidence: float = 1.0
    source: str = "opencv"            # opencv | llm | full_page
    frame: object = None  # actual padded crop frame, populated when cropped


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def split_page_into_regions(
    page_img_path: Path,
    extractor=None,
    page_number: int = 1,
    out_dir: Optional[Path] = None,
) -> List[DrawingRegion]:
    """
    Return a list of DrawingRegion objects for the given page image.

    If only one region is found (or the page is simple), returns a single
    full-page region so the caller can proceed unchanged.
    """
    try:
        img = Image.open(page_img_path).convert("RGB")
    except Exception as e:
        logger.warning("region_splitter: could not open %s: %s", page_img_path, e)
        return [_full_page_region(page_img_path)]

    W, H = img.size
    from .coordinate_frames import bind_image, load_frame, page_frame
    bind_image(img, load_frame(page_img_path) or page_frame(page_number, W, H, source=str(page_img_path)))

    # Stage 1: OpenCV projection split
    regions = _opencv_split(img, W, H)
    logger.info(
        "Page %d: OpenCV split found %d region(s)", page_number, len(regions)
    )

    # Stage 2: Claude map pass if OpenCV couldn't split
    if len(regions) <= 1 and extractor is not None:
        logger.info(
            "Page %d: single region from OpenCV — trying Claude map pass", page_number
        )
        regions = _claude_map_pass(img, extractor, page_number, W, H)
        logger.info(
            "Page %d: Claude map pass returned %d region(s)", page_number, len(regions)
        )

    # Final fallback: treat the whole page as one region
    if not regions:
        regions = [DrawingRegion(bbox=(0, 0, W, H), source="full_page", label="full page")]

    return regions[:MAX_REGIONS]


def crop_region_to_file(
    page_img_path: Path,
    region: DrawingRegion,
    out_dir: Path,
    page_number: int,
    region_idx: int,
) -> Path:
    """
    Crop a padded sub-image for the given region and save it to
    <out_dir>/pages/crops/page_XXX_region_YYY.png.
    Returns the crop path.
    """
    crops_dir = out_dir / "pages" / "crops"
    crops_dir.mkdir(parents=True, exist_ok=True)

    img = Image.open(page_img_path).convert("RGB")
    W, H = img.size

    x, y, w, h = region.bbox
    # Apply padding, clamped to image bounds
    x1 = max(0, x - CROP_PADDING_PX)
    y1 = max(0, y - CROP_PADDING_PX)
    x2 = min(W, x + w + CROP_PADDING_PX)
    y2 = min(H, y + h + CROP_PADDING_PX)

    from .coordinate_frames import bind_image, crop_image, load_frame, page_frame, image_frame, save_frame
    parent = load_frame(page_img_path) or page_frame(page_number, W, H, source=str(page_img_path))
    bind_image(img, parent)
    crop = crop_image(img, (x1, y1, x2, y2),
                      f"{parent.frame_id}:outer:{region_idx}", "OUTER_CROP_PIXELS")
    region.frame = image_frame(crop)
    out_path = crops_dir / f"page_{page_number:03d}_region_{region_idx:02d}.png"
    crop.save(str(out_path))
    save_frame(out_path, region.frame)

    logger.debug(
        "Saved crop page %d region %d → %s (%dx%d)",
        page_number, region_idx, out_path, crop.width, crop.height
    )
    return out_path


def translate_bar_bboxes(bars: list, region: DrawingRegion) -> None:
    """
    Shift bbox_xywh on each BarRecord from crop-relative to full-page coords.
    Modifies in place.

    Uses the recorded padded, clamped crop frame and its parent chain.
    Requested region geometry is not sufficient to recover that frame.
    """
    from .coordinate_frames import Box, transform_payload
    frame = region.frame
    for bar in bars:
        if frame is None:
            if bar.bbox_xywh:
                bar.bbox_xywh = None
                bar.needs_review = True
                bar.needs_review_reason = "coordinate frame unresolved: crop was not recorded"
            continue
        page = frame.ancestor("PAGE_RASTER_PIXELS")
        if bar.bbox_xywh:
            try:
                box = Box.from_xywh(bar.bbox_xywh, frame).require_in_bounds().to_page()
                bar.bbox_xywh = tuple(round(v) for v in box.xywh())
            except ValueError:
                bar.bbox_xywh = None
                bar.needs_review = True
                bar.needs_review_reason = "coordinate frame unresolved: invalid crop box"
        if getattr(bar, "source_evidence_json", None):
            evidence = json.loads(bar.source_evidence_json)
            evidence = transform_payload(evidence, frame, page, strict=True)
            bar.source_evidence_json = json.dumps(evidence, sort_keys=True)


# ---------------------------------------------------------------------------
# Stage 1: OpenCV projection profile split
# ---------------------------------------------------------------------------

def _opencv_split(img: Image.Image, W: int, H: int) -> List[DrawingRegion]:
    """
    Use row/column projection profiles to find whitespace gutters between
    drawings and split the page into rectangular regions.

    Steps:
    1. Convert to grayscale and binarise (ink=1, paper=0)
    2. Compute row projections (sum of ink per row) → find white rows
    3. Find horizontal gaps (runs of white rows ≥ MIN_GAP_PX)
    4. Split into horizontal bands at the midpoint of each gap
    5. For each band, repeat with column projections to find vertical splits
    6. Filter out sub-regions smaller than MIN_REGION_PX in either dimension
    """
    try:
        import numpy as np
    except ImportError:
        logger.warning("numpy not available — skipping OpenCV split")
        return []

    # Convert to grayscale numpy array (0-255, 0=black)
    gray = np.array(img.convert("L"))
    # Binarise: ink pixels are < 200 (dark), paper is >= 200 (white)
    ink = (gray < 200).astype(np.uint8)

    # Find horizontal bands
    h_splits = _find_splits(ink.sum(axis=1), length=H, min_gap=MIN_GAP_PX)
    bands = _gaps_to_slices(h_splits, H)

    regions: List[DrawingRegion] = []
    for (y0, y1) in bands:
        band_ink = ink[y0:y1, :]
        # Find vertical splits within this band
        v_splits = _find_splits(band_ink.sum(axis=0), length=W, min_gap=MIN_GAP_PX)
        cols = _gaps_to_slices(v_splits, W)
        for (x0, x1) in cols:
            rw, rh = x1 - x0, y1 - y0
            if rw >= MIN_REGION_PX and rh >= MIN_REGION_PX:
                # Only add if this region has actual ink content
                region_ink = ink[y0:y1, x0:x1].sum()
                if region_ink > 100:   # at least some content
                    regions.append(DrawingRegion(
                        bbox=(x0, y0, rw, rh),
                        source="opencv",
                        confidence=0.9,
                    ))

    return regions


def _find_splits(projection, length: int, min_gap: int) -> List[Tuple[int, int]]:
    """
    Given a 1-D projection (sum of ink per row or column), find runs of
    near-zero values (whitespace) that are at least min_gap long.
    Returns list of (start, end) index pairs of the white gaps.
    """
    # Threshold: a row/col is "white" if ink count < 1% of max
    threshold = max(1, projection.max() * 0.01)
    white = projection < threshold

    gaps: List[Tuple[int, int]] = []
    in_gap = False
    gap_start = 0
    for i, w in enumerate(white):
        if w and not in_gap:
            in_gap = True
            gap_start = i
        elif not w and in_gap:
            in_gap = False
            gap_len = i - gap_start
            if gap_len >= min_gap:
                gaps.append((gap_start, i))
    if in_gap:
        gap_len = length - gap_start
        if gap_len >= min_gap:
            gaps.append((gap_start, length))

    return gaps


def _gaps_to_slices(gaps: List[Tuple[int, int]], length: int) -> List[Tuple[int, int]]:
    """
    Convert a list of whitespace gaps to content slices between them.
    """
    if not gaps:
        return [(0, length)]

    slices = []
    prev_end = 0
    for (gap_start, gap_end) in gaps:
        mid = (gap_start + gap_end) // 2
        if mid > prev_end:
            slices.append((prev_end, mid))
        prev_end = mid
    if prev_end < length:
        slices.append((prev_end, length))
    return slices


# ---------------------------------------------------------------------------
# Stage 2: Claude map pass
# ---------------------------------------------------------------------------

_REGION_MAP_PROMPT = """You are analyzing a structural/civil construction drawing sheet.

Your task: identify ALL distinct drawing regions on this page.

A drawing region is any self-contained view, such as:
- A detail view (e.g. "Detail 1/S3", "Detail A")
- A plan view or layout drawing
- A section or elevation view (e.g. "Section A-A")
- A bar schedule or bar list table
- A general notes block (only if it occupies a large area)

For EACH region you find, return:
  "label"       — the title or reference shown near it (e.g. "1/S3", "SECTION A-A")
  "region_type" — one of: "detail", "plan", "section", "elevation", "schedule", "notes"
  "bbox"        — [x, y, w, h] in pixels from top-left of THIS image
  "confidence"  — 0.0 to 1.0

Also return "page_type":
  "single"    — one drawing fills most of the page
  "multi"     — two or more distinct drawings
  "schedule"  — primarily a bar schedule / table
  "mixed"     — drawings plus a schedule or notes

RULES:
- Minimum region size: 200×200 pixels
- Include the region title text inside the bbox (extend the top edge up to include it)
- If the whole page is one drawing, return just that one region covering the full image
- Do NOT include the sheet border/title block as a region
- Return ONLY valid JSON, no explanation

{
  "page_type": "multi",
  "regions": [
    {"label": "Detail 1/S3", "region_type": "detail", "bbox": [50, 80, 900, 620], "confidence": 0.95},
    {"label": "Section A-A", "region_type": "section", "bbox": [980, 80, 850, 400], "confidence": 0.90}
  ]
}"""


def _claude_map_pass(
    img: Image.Image,
    extractor,
    page_number: int,
    W: int,
    H: int,
) -> List[DrawingRegion]:
    """
    Send a low-res thumbnail to Claude and ask it to map all drawing regions.
    Returns list of DrawingRegion or empty list on failure.
    """
    # Downsample to MAP_PASS_MAX_PX on the long edge
    scale = MAP_PASS_MAX_PX / max(W, H)
    thumb_w = int(W * scale)
    thumb_h = int(H * scale)
    from .coordinate_frames import image_frame, resize_image, Box
    thumb = resize_image(img, (thumb_w, thumb_h),
                         f"{image_frame(img).frame_id}:region_map", "REGION_MAP_PIXELS")

    try:
        raw = extractor._call(
            _REGION_MAP_PROMPT,
            thumb,
            max_tokens=1500,
            context=f"region_map_page_{page_number}",
        )
    except Exception as e:
        logger.warning("Page %d: Claude map pass failed: %s", page_number, e)
        return []

    # raw may be a dict (if extractor parses JSON) or a string
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            logger.warning("Page %d: could not parse region map JSON", page_number)
            return []

    raw_regions = raw.get("regions", []) if isinstance(raw, dict) else []
    regions: List[DrawingRegion] = []

    for r in raw_regions:
        bbox_raw = r.get("bbox")
        if not bbox_raw or len(bbox_raw) != 4:
            continue
        # Scale from thumbnail coords back to full-page coords
        try:
            mapped = Box.from_xywh(bbox_raw, image_frame(thumb)).to_parent()
            rx, ry, rw, rh = (int(v) for v in mapped.xywh())
        except (ValueError, TypeError):
            continue
        # Clamp to page bounds
        rx = max(0, min(rx, W - 1))
        ry = max(0, min(ry, H - 1))
        rw = min(rw, W - rx)
        rh = min(rh, H - ry)
        if rw < MIN_REGION_PX or rh < MIN_REGION_PX:
            continue
        regions.append(DrawingRegion(
            bbox=(rx, ry, rw, rh),
            label=r.get("label", ""),
            region_type=r.get("region_type", "detail"),
            confidence=float(r.get("confidence", 0.8)),
            source="llm",
        ))

    return regions


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _full_page_region(page_img_path: Path) -> DrawingRegion:
    """Return a single region covering the entire page."""
    try:
        with Image.open(page_img_path) as img:
            W, H = img.size
    except Exception:
        W, H = 2550, 3300  # fallback: letter at 300 DPI
    return DrawingRegion(bbox=(0, 0, W, H), source="full_page", label="full page")
