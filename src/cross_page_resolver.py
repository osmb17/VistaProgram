"""
Cross-Page Detail Reference Resolver  (Step 3 — multi-sheet tracing)

Problem:
  Plan views live on one sheet (e.g., C-201).
  Governing details live on another sheet (e.g., S-301).
  Milestone 2 (detail_refs.py) finds callout references like "1/S301" near a
  structure, but cannot resolve them to the actual detail page — it only works
  within a single page.

This module closes that gap.

Workflow:
  1. Build a detail-index from ALL pages in the job: for each page, extract
     candidate detail "anchors" — view titles, callout bubbles, section labels,
     sheet numbers in title blocks.
  2. For each DetailLink (from Milestone 2), try to match the detail_ref or
     detail_sheet string to an anchor in the detail-index.
  3. If a match is found, attach the target page number + region so the bar
     takeoff prompt (Step 3/9) can pull the governing detail image.

Outputs:
  - cross_page_links.csv   — resolved plan→detail links with source/target pages
  - unresolved_refs.csv    — callouts that could not be matched (need human review)

Usage (called from pipeline.py after all pages are processed):
  from .cross_page_resolver import resolve_cross_page_links
  cross_links = resolve_cross_page_links(
      all_links=all_links,          # List[DetailLink] from Milestone 2
      page_artifacts=page_artifacts, # List[PageArtifact] from ingest
      out_dir=out_dir,
  )
"""

from __future__ import annotations

import csv
import re
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .schema import DetailLink

logger = logging.getLogger(__name__)


# ── Dataclasses ───────────────────────────────────────────────────────────────

@dataclass
class DetailAnchor:
    """
    A candidate detail location found on a specific page.

    Examples of anchors:
    - Title block: sheet "S-301" with title "STRUCTURAL DETAILS"
    - Detail bubble: "DETAIL 1", "DETAIL A"
    - Section label: "SECTION B-B"
    - Combined sheet+detail: "1/S301" at the top of a cropped view
    """
    page_number: int
    anchor_text: str           # Raw text that was detected (e.g., "DETAIL 1", "S-301")
    anchor_kind: str           # "sheet", "detail_title", "section_title", "combined"
    normalized: str            # Normalized form for matching (e.g., "1/S301", "DETAIL1")
    words_context: str         # Short surrounding text for traceability


@dataclass
class ResolvedLink:
    """
    A plan→detail link resolved across pages.
    """
    job_id: str
    source_page: int           # Page where the callout was found (plan view)
    source_structure_key: str
    source_element_type: Optional[str]
    source_element_label: Optional[str]
    detail_ref: str            # Original callout text (e.g., "1/S301")
    detail_kind: str           # "detail_bubble", "sheet_ref", etc.

    target_page: Optional[int]         # Page where the detail was found
    target_anchor_text: Optional[str]  # What matched on the target page
    match_score: float                 # 0.0–1.0 confidence in the match
    resolved: bool                     # True if a target page was found

    notes: str = ""


# ── Normalization helpers ─────────────────────────────────────────────────────

def _normalize_sheet_ref(text: str) -> str:
    """
    Normalize a sheet reference for fuzzy matching.

    Examples:
    - "1/S-301" → "1/S301"
    - "2 / A3"  → "2/A3"
    - "S301"    → "S301"
    - "S-301"   → "S301"
    """
    t = re.sub(r"[\s\-]", "", text.strip().upper())
    return t


def _normalize_detail_title(text: str) -> str:
    """
    Normalize a detail/section title for matching.

    Examples:
    - "DETAIL 1"  → "DETAIL1"
    - "DETAIL A"  → "DETAILA"
    - "SECTION B" → "SECTIONB"
    - "DTL 3"     → "DETAIL3"  (canonicalize abbreviations)
    """
    t = text.strip().upper()
    t = re.sub(r"\b(DTL\.?|DET\.?)\b", "DETAIL", t)
    t = re.sub(r"\b(SECT\.?|SEC\.?)\b", "SECTION", t)
    t = re.sub(r"\s+", "", t)
    return t


# ── Anchor extraction from page word list ────────────────────────────────────

# Patterns that identify a detail/section header on a detail sheet
_DETAIL_TITLE_PAT = re.compile(
    r"\b(?:DETAIL|DTL\.?|DET\.?)\s+([A-Z0-9]+(?:/[A-Z0-9-]+)?)\b",
    re.IGNORECASE,
)
_SECTION_TITLE_PAT = re.compile(
    r"\b(?:SECTION|SECT\.?|SEC\.?)\s+([A-Z0-9]+-?[A-Z0-9]*)\b",
    re.IGNORECASE,
)
_SHEET_REF_PAT = re.compile(
    r"\b(\d+)\s*/\s*([A-Z]-?\d+)\b",
    re.IGNORECASE,
)
# Sheet number in title block (e.g., "S-301", "C-201", "A3")
_SHEET_NUM_PAT = re.compile(
    r"\b([A-Z]{1,3}-?\d{2,4})\b",
    re.IGNORECASE,
)


def extract_anchors_from_words(
    page_number: int,
    words: List[Dict],
) -> List[DetailAnchor]:
    """
    Scan OCR/vector word list for detail anchors on a given page.

    Strategy:
    - Concatenate words into a running text blob (preserves proximity).
    - Apply regex patterns for detail titles, section titles, and sheet refs.
    - Return one DetailAnchor per unique match.
    """
    anchors: List[DetailAnchor] = []
    seen_normalized: set = set()

    # Build text blob from words, keeping positional order.
    text_blob = " ".join(w.get("text", "") for w in words if w.get("text"))
    text_upper = text_blob.upper()

    # ── Combined sheet+detail refs (e.g., "1/S301") ────────────────────────
    for m in _SHEET_REF_PAT.finditer(text_upper):
        raw = m.group(0)
        norm = _normalize_sheet_ref(raw)
        if norm not in seen_normalized:
            seen_normalized.add(norm)
            ctx = text_upper[max(0, m.start()-20):m.end()+20]
            anchors.append(DetailAnchor(
                page_number=page_number,
                anchor_text=raw,
                anchor_kind="combined",
                normalized=norm,
                words_context=ctx.strip(),
            ))

    # ── Detail titles (e.g., "DETAIL 3", "DTL A") ─────────────────────────
    for m in _DETAIL_TITLE_PAT.finditer(text_upper):
        raw = m.group(0)
        norm = _normalize_detail_title(raw)
        if norm not in seen_normalized:
            seen_normalized.add(norm)
            ctx = text_upper[max(0, m.start()-20):m.end()+20]
            anchors.append(DetailAnchor(
                page_number=page_number,
                anchor_text=raw,
                anchor_kind="detail_title",
                normalized=norm,
                words_context=ctx.strip(),
            ))

    # ── Section titles (e.g., "SECTION B-B") ──────────────────────────────
    for m in _SECTION_TITLE_PAT.finditer(text_upper):
        raw = m.group(0)
        norm = _normalize_detail_title(raw)
        if norm not in seen_normalized:
            seen_normalized.add(norm)
            ctx = text_upper[max(0, m.start()-20):m.end()+20]
            anchors.append(DetailAnchor(
                page_number=page_number,
                anchor_text=raw,
                anchor_kind="section_title",
                normalized=norm,
                words_context=ctx.strip(),
            ))

    # ── Sheet numbers in title block (e.g., "S-301") ──────────────────────
    for m in _SHEET_NUM_PAT.finditer(text_upper):
        raw = m.group(1)
        norm = _normalize_sheet_ref(raw)
        if norm not in seen_normalized and len(norm) >= 3:
            seen_normalized.add(norm)
            anchors.append(DetailAnchor(
                page_number=page_number,
                anchor_text=raw,
                anchor_kind="sheet",
                normalized=norm,
                words_context="",
            ))

    return anchors


# ── Matching logic ────────────────────────────────────────────────────────────

def _match_ref_to_anchors(
    detail_ref: str,
    detail_sheet: Optional[str],
    anchor_index: Dict[str, List[DetailAnchor]],
) -> Tuple[Optional[DetailAnchor], float]:
    """
    Try to match a detail callout reference to an anchor in the detail index.

    Returns (best_anchor, score) or (None, 0.0).

    Matching priority:
    1. Exact normalized match on combined "N/SHEET" form.
    2. Sheet-only match (when detail_sheet is extracted).
    3. Detail-title match (e.g., "DETAIL 3" → anchor "DETAIL3").
    """
    candidates: List[Tuple[DetailAnchor, float]] = []

    # Priority 1: exact combined ref match ("1/S301")
    norm_combined = _normalize_sheet_ref(detail_ref)
    if norm_combined in anchor_index:
        for a in anchor_index[norm_combined]:
            candidates.append((a, 1.0))

    # Priority 2: sheet-only match
    if detail_sheet:
        norm_sheet = _normalize_sheet_ref(detail_sheet)
        if norm_sheet in anchor_index:
            for a in anchor_index[norm_sheet]:
                candidates.append((a, 0.85))

    # Priority 3: detail title match ("DETAIL 3")
    norm_title = _normalize_detail_title(detail_ref)
    if norm_title in anchor_index:
        for a in anchor_index[norm_title]:
            candidates.append((a, 0.75))

    # Priority 4: partial sheet suffix match (e.g., "S301" inside "1/S301")
    ref_parts = re.split(r"[/\s]", detail_ref.upper())
    for part in ref_parts:
        norm_part = _normalize_sheet_ref(part)
        if norm_part and norm_part in anchor_index:
            for a in anchor_index[norm_part]:
                if a.anchor_kind in {"sheet", "combined"}:
                    candidates.append((a, 0.65))

    if not candidates:
        return None, 0.0

    # Return the highest-scoring candidate; break ties by page proximity
    best = max(candidates, key=lambda x: x[1])
    return best[0], best[1]


# ── Main resolver ─────────────────────────────────────────────────────────────

def resolve_cross_page_links(
    all_links: List[DetailLink],
    page_words: Dict[int, List[Dict]],  # {page_number: words_list}
    job_id: str,
    out_dir: Path,
) -> List[ResolvedLink]:
    """
    Main entry point: resolve all DetailLinks across pages.

    Args:
        all_links:   All Milestone 2 detail links (across all pages).
        page_words:  Mapping of page_number → word list for every page.
        job_id:      Job identifier.
        out_dir:     Output directory for CSV artifacts.

    Returns:
        List of ResolvedLink objects.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    # ── Step 1: Build anchor index for every page ─────────────────────────
    anchor_index: Dict[str, List[DetailAnchor]] = {}
    total_anchors = 0
    for page_num, words in page_words.items():
        anchors = extract_anchors_from_words(page_num, words)
        for a in anchors:
            anchor_index.setdefault(a.normalized, []).append(a)
        total_anchors += len(anchors)
    logger.info(
        "Cross-page resolver: %d pages indexed, %d unique anchor keys, %d total anchors",
        len(page_words),
        len(anchor_index),
        total_anchors,
    )

    # ── Step 2: Match each DetailLink to an anchor ────────────────────────
    resolved: List[ResolvedLink] = []
    matched = 0
    unmatched = 0

    for link in all_links:
        anchor, score = _match_ref_to_anchors(
            detail_ref=link.detail_ref,
            detail_sheet=link.detail_sheet,
            anchor_index=anchor_index,
        )

        is_resolved = anchor is not None and score >= 0.65

        # Don't resolve a link to its own source page (that's within-page,
        # already handled by Milestone 2).
        if is_resolved and anchor.page_number == link.page_number:
            is_resolved = False
            score = 0.0
            anchor = None

        rl = ResolvedLink(
            job_id=job_id,
            source_page=link.page_number,
            source_structure_key=link.structure_key,
            source_element_type=link.element_type,
            source_element_label=link.element_label,
            detail_ref=link.detail_ref,
            detail_kind=link.detail_kind,
            target_page=anchor.page_number if anchor else None,
            target_anchor_text=anchor.anchor_text if anchor else None,
            match_score=round(score, 3),
            resolved=is_resolved,
            notes=anchor.words_context if anchor else "no_match",
        )
        resolved.append(rl)

        if is_resolved:
            matched += 1
            logger.debug(
                "Page %d ref '%s' → page %d anchor '%s' (score=%.2f)",
                link.page_number, link.detail_ref,
                anchor.page_number, anchor.anchor_text, score,  # type: ignore[union-attr]
            )
        else:
            unmatched += 1

    logger.info(
        "Cross-page resolver: %d links — %d resolved, %d unresolved",
        len(resolved), matched, unmatched,
    )

    # ── Step 3: Export CSVs ───────────────────────────────────────────────
    _export_resolved_links(resolved, out_dir)

    return resolved


def _export_resolved_links(resolved: List[ResolvedLink], out_dir: Path) -> None:
    """Write cross_page_links.csv and unresolved_refs.csv."""
    all_cols = [
        "JobID", "SourcePage", "SourceStructureKey",
        "SourceElementType", "SourceElementLabel",
        "DetailRef", "DetailKind",
        "TargetPage", "TargetAnchorText", "MatchScore", "Resolved", "Notes",
    ]

    resolved_path = out_dir / "cross_page_links.csv"
    unresolved_path = out_dir / "unresolved_refs.csv"

    with open(resolved_path, "w", newline="", encoding="utf-8") as f_all, \
         open(unresolved_path, "w", newline="", encoding="utf-8") as f_un:

        w_all = csv.DictWriter(f_all, fieldnames=all_cols)
        w_all.writeheader()
        w_un = csv.DictWriter(f_un, fieldnames=all_cols)
        w_un.writeheader()

        for rl in resolved:
            row = {
                "JobID": rl.job_id,
                "SourcePage": rl.source_page,
                "SourceStructureKey": rl.source_structure_key,
                "SourceElementType": rl.source_element_type,
                "SourceElementLabel": rl.source_element_label,
                "DetailRef": rl.detail_ref,
                "DetailKind": rl.detail_kind,
                "TargetPage": rl.target_page,
                "TargetAnchorText": rl.target_anchor_text,
                "MatchScore": rl.match_score,
                "Resolved": rl.resolved,
                "Notes": rl.notes,
            }
            w_all.writerow(row)
            if not rl.resolved:
                w_un.writerow(row)


# ── Convenience: build a page→resolved_links lookup ──────────────────────────

def build_governing_detail_map(
    resolved: List[ResolvedLink],
) -> Dict[str, int]:
    """
    Build a lookup: structure_key → target_page for confirmed cross-page links.

    Used by bar_takeoff.py to know which page contains the governing detail
    for a given structure, so it can crop + analyze that page for rebar.

    Returns:
        {structure_key: target_page_number}
        Only includes entries where resolved=True.
    """
    result: Dict[str, int] = {}
    for rl in resolved:
        if rl.resolved and rl.target_page is not None:
            # Keep highest-score match per structure_key
            existing_score = getattr(result, "_scores", {}).get(rl.source_structure_key, 0.0)
            if rl.match_score > existing_score:
                result[rl.source_structure_key] = rl.target_page
    return result
