from __future__ import annotations
from pathlib import Path
from typing import List, Optional
from PIL import Image
from tqdm import tqdm
import logging
import csv
import os

from .ingest import render_pdf_to_pages, ocr_words_for_page
from .region_propose import propose_regions
from .llm_claude import ClaudeExtractor
from .validate import attach
from .fallback import decide
from .merge import merge_region_and_page
from .export import export_all
from .detail_refs import extract_detail_links  # Milestone 2
from .bar_takeoff import extract_bar_takeoff  # Milestone 3
from .keywords import route_page_for_rebar  # Step 2 page routing
from .cross_page_resolver import resolve_cross_page_links   # Step 3: cross-sheet tracing
from .region_splitter import split_page_into_regions, crop_region_to_file, translate_bar_bboxes  # Step 4: multi-drawing page split

# Configure logger for pipeline debugging
logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)

# Auto-OCR fallback thresholds.
# Why these exist:
# - Some PDFs are mixed/scanned even when users do not pass --ocr.
# - Region proposal quality collapses when vector text extraction is sparse.
# - We only auto-OCR when signal is clearly weak to avoid unnecessary OCR cost.
AUTO_OCR_MIN_WORDS = 40
AUTO_OCR_GAIN_RATIO = 1.5


def _deduplicate_bars(bar_records: list) -> list:
    """
    Remove duplicate bar rows produced when adjacent page regions both capture
    the same structure detail (e.g., two region crops that both include the same
    "Valve Vault Plan View" and extract identical callouts from it).

    Deduplication key: (structure_label, structure_ref, bar_size, quantity, description).
    The first occurrence of each unique key is kept; subsequent duplicates are dropped.

    Why this matters:
    - Region splitter occasionally sends overlapping image crops to the LLM.
    - Both crops then extract the same structure → inflated pred_qty_size_items.
    - Inflated predictions hurt precision without adding any TP.
    """
    seen: set = set()
    kept = []
    for bar in bar_records:
        key = (
            str(getattr(bar, "structure_label", "") or "").strip().lower(),
            str(getattr(bar, "structure_ref",   "") or "").strip().lower(),
            str(getattr(bar, "bar_size",         "") or "").strip().lower(),
            str(getattr(bar, "quantity",         "") or "").strip(),
            str(getattr(bar, "description",      "") or "").strip().lower(),
        )
        if key in seen:
            logger.info(
                "Deduplicating bar row: label=%s ref=%s bs=%s qty=%s desc=%s",
                key[0], key[1], key[2], key[3], key[4],
            )
            continue
        seen.add(key)
        kept.append(bar)
    return kept


def _bar_records_quality_score(bar_records) -> tuple:
    """
    Compute deterministic quality score for a bar-record set.

    Higher tuple is better, prioritized by:
    1) count of explicit marks (non-auto)
    2) count of clean rows (needs_review == False)
    3) total row count
    """
    marked = 0
    clean = 0
    total = 0
    for r in bar_records or []:
        total += 1
        mark = str(getattr(r, "bar_mark", "") or "").strip().lower()
        if mark and mark not in {"auto", "nan"}:
            marked += 1
        if not bool(getattr(r, "needs_review", False)):
            clean += 1
    return (marked, clean, total)


def crop(img: Image.Image, bbox_xywh):
    #bbox_xywh is in page pixel coordinates: (x, y, width, height)
    x,y,w,h = bbox_xywh
    return img.crop((x, y, x+w, y+h))


def _norm_text(*parts: str) -> str:
    return " ".join(str(p or "") for p in parts).upper()


def _structure_drop_reason(record) -> Optional[str]:
    """
    Conservative structure-level noise filter.

    Purpose:
    - Remove non-estimating structures that are repeatedly flagged in production:
      1) bar schedule/table detections treated as structures
      2) pipe/conduit penetration details (not slab/wall estimate objects)
      3) wall-corner detail callouts that are not top-level structural elements

    Guardrail:
    - We do NOT drop bars here.
    - This only filters structure outputs (structures.csv / review_queue.csv).
    """
    text = _norm_text(record.element_label, record.location_ref, record.evidence_text)
    et = str(record.element_type or "").lower()

    schedule_tokens = [
        "BAR LIST", "BAR SCHEDULE", "BENDING SCHEDULE", "BBS", "BEND SCHEDULE", "REBAR SCHEDULE"
    ]
    if any(tok in text for tok in schedule_tokens):
        return "noise_schedule_table"

    penetration_tokens = ["PIPE PENETRATION", "CONDUIT PENETRATION", "SLEEVE", "PENETRATION DETAIL"]
    if any(tok in text for tok in penetration_tokens):
        return "noise_pipe_penetration_detail"

    wall_corner_tokens = ["WALL CORNER", "STRUCTURAL WALL CORNER", "AT SIDE WALL", "SIDE WALL DETAIL"]
    if any(tok in text for tok in wall_corner_tokens):
        return "noise_wall_corner_detail"

    # If model already thinks this is unknown/general_rebar AND text strongly
    # indicates schedule or penetration noise, drop it.
    if et in {"unknown", "general_rebar"}:
        weak_noise_tokens = ["SCHEDULE", "BAR LIST", "PENETRATION", "CONDUIT", "SIDE WALL", "CORNER DETAIL"]
        if any(tok in text for tok in weak_noise_tokens):
            return "noise_unknown_non_estimating"

    return None


def _append_dropped_structure(debug_dir: Path, record, reason: str) -> None:
    """
    Persist dropped structures for auditability.
    """
    p = debug_dir / "dropped_structures.csv"
    header = [
        "PageNumber", "ElementType", "ElementLabel", "LocationRef", "EvidenceText",
        "ExtractionSource", "RegionID", "DropReason"
    ]
    row = [
        record.page_number,
        record.element_type,
        record.element_label,
        record.location_ref,
        record.evidence_text,
        record.extraction_source,
        record.region_id,
        reason,
    ]
    p.parent.mkdir(parents=True, exist_ok=True)
    write_header = not p.exists()
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if write_header:
            w.writerow(header)
        w.writerow(row)


def _filter_structures_for_export(records, debug_dir: Path):
    kept = []
    dropped = 0
    for r in records:
        reason = _structure_drop_reason(r)
        if reason:
            dropped += 1
            _append_dropped_structure(debug_dir, r, reason)
            continue
        kept.append(r)
    return kept, dropped


def _append_page_routing_debug(debug_dir: Path, page_number: int, route: dict) -> None:
    """
    Persist per-page routing decisions for full-plan debugging.

    This file is intentionally simple CSV so estimators can review why each page
    was processed or skipped without opening Python logs.
    """
    p = debug_dir / "page_routing.csv"
    header = [
        "PageNumber",
        "Action",
        "Reason",
        "WordCount",
        "RebarHitsCount",
        "IgnoreHitsCount",
        "RebarHitsSample",
        "IgnoreHitsSample",
    ]
    row = [
        page_number,
        route.get("action", ""),
        route.get("reason", ""),
        route.get("word_count", 0),
        route.get("rebar_hits_count", 0),
        route.get("ignore_hits_count", 0),
        "|".join(route.get("rebar_hits_sample", []) or []),
        "|".join(route.get("ignore_hits_sample", []) or []),
    ]
    p.parent.mkdir(parents=True, exist_ok=True)
    write_header = not p.exists()
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if write_header:
            w.writerow(header)
        w.writerow(row)

def run(pdf: Path, out_dir: Path, job_id: str,
        pages: Optional[List[int]] = None,
        dpi: int = 300,
        model: str = "claude-sonnet-4-5-20250929",
        ocr: bool = False,
        trial_tag: Optional[str] = None) -> None:

    out_dir.mkdir(parents=True, exist_ok=True)
    # Reset per-run routing debug so reusing the same out_dir does not append
    # stale rows from previous attempts.
    page_routing_csv = out_dir / "debug" / "page_routing.csv"
    if page_routing_csv.exists():
        try:
            page_routing_csv.unlink()
        except Exception as e:
            logger.warning("Could not reset page routing debug file %s: %s", page_routing_csv, e)

    #Render PDF pages to images and (for vector PDFs) extract word-level bboxes from selectable text.
    page_artifacts = render_pdf_to_pages(pdf, out_dir, dpi=dpi)

    # Route all LLM diagnostics into out/<job>/debug for reproducible triage.
    # This keeps failure artifacts next to outputs, which makes regression
    # debugging much faster (no hunting across temp folders).
    extractor = ClaudeExtractor(model=model, debug_dir=out_dir / "debug")
    all_records = []
    all_links = []   # Milestone 2: detail/callout links
    all_bars = []    # Milestone 3: bar takeoff
    all_page_words: dict = {}  # Step 3: {page_number: words} for cross-page resolver

    # Trial stats
    fallback_count = 0
    json_error_count = 0

    for p in tqdm(page_artifacts, desc="Pages"):
        if pages and p.page_number not in pages:
            continue

        logger.info(f"=== Processing Page {p.page_number} ===")
        page_img = Image.open(p.image_path).convert("RGB")

        # If OCR is enabled, override word boxes using Tesseract on the rendered page image.
        # This is necessary for scanned PDFs where selectable PDF text does not exist.
        if ocr:
            try:
                p.words = ocr_words_for_page(p.image_path)
                p.is_scanned = True
            except Exception as e:
                # If OCR fails, still mark as scanned and continue with empty/partial words.
                logger.warning(f"Page {p.page_number}: OCR failed: {e}")
                p.is_scanned = True  # proceed with empty words
        else:
            # Auto-OCR fallback (when --ocr is not requested):
            # If extracted vector text is very sparse, try OCR once and switch
            # only when OCR materially improves word coverage.
            # This keeps deterministic behavior for clean vector PDFs while
            # rescuing scanned/mixed pages without user intervention.
            if len(p.words) < AUTO_OCR_MIN_WORDS:
                try:
                    ocr_words = ocr_words_for_page(p.image_path)
                    if len(ocr_words) >= max(AUTO_OCR_MIN_WORDS, int(len(p.words) * AUTO_OCR_GAIN_RATIO)):
                        logger.info(
                            "Page %s: auto-OCR enabled (vector_words=%s, ocr_words=%s)",
                            p.page_number,
                            len(p.words),
                            len(ocr_words),
                        )
                        p.words = ocr_words
                        p.is_scanned = True
                except Exception as e:
                    # Non-fatal by design: fall back to original vector words.
                    logger.warning(f"Page {p.page_number}: auto-OCR fallback failed: {e}")

        logger.info(f"Page {p.page_number}: is_scanned={p.is_scanned}, ocr_flag={ocr}, words_count={len(p.words)}")

        # Store words for cross-page resolver (Step 3) — collect even for
        # skipped pages so the anchor index is as complete as possible.
        all_page_words[p.page_number] = p.words

        # ── Step 2: Page routing for full-plan files ────────────────────────
        # Route each page as process/skip with explicit reasons.
        # This behaves like a detailer's first pass: lock onto likely rebar
        # sheets and avoid spending LLM budget on obvious non-rebar pages.
        route = route_page_for_rebar(
            p.words,
            sparse_word_threshold=AUTO_OCR_MIN_WORDS,
            min_ignore_hits=2,
        )
        _append_page_routing_debug(out_dir / "debug", p.page_number, route)
        if route.get("action") != "process":
            logger.info(
                "Page %s: SKIPPED by Step 2 routing (%s; reason=%s; words=%s; rebar_hits=%s; ignore_hits=%s)",
                p.page_number,
                route.get("action"),
                route.get("reason"),
                route.get("word_count"),
                route.get("rebar_hits_count"),
                route.get("ignore_hits_count"),
            )
            continue
        logger.info(
            "Page %s: Step 2 routing => process (%s; words=%s; rebar_hits=%s; ignore_hits=%s)",
            p.page_number,
            route.get("reason"),
            route.get("word_count"),
            route.get("rebar_hits_count"),
            route.get("ignore_hits_count"),
        )

        # Propose candidate regions (bboxes) likely to contain rebar/structure info
        # using keyword hits on word boxes like rebar terms, structure terms, bar sizes, etc.
        regions = propose_regions(p.words, p.width, p.height, page_number=p.page_number)
        logger.info(f"Page {p.page_number}: Proposed {len(regions)} regions")

        # Region extraction: crop each proposed region and ask Claude to return structured JSON.
        region_records = []
        for reg in regions:
            crop_img = crop(page_img, reg.bbox_xywh)
            logger.info(f"Page {p.page_number}: Extracting region {reg.region_id}, bbox={reg.bbox_xywh}")
            data = extractor.extract_region(crop_img, region_id=reg.region_id)

            structures_count = len(data.get("structures", []))
            logger.info(f"Page {p.page_number}: Region {reg.region_id} returned {structures_count} structures")

            # Convert raw JSON dicts -> validated StructureRecord objects
            for raw in data.get("structures", []):
                region_records.append(
                    attach(
                        job_id,
                        None,
                        p.page_number,
                        reg.region_id,
                        reg.bbox_xywh,
                        raw,
                        extraction_source="region",
                    )
                )

        logger.info(f"Page {p.page_number}: Total region_records after extraction: {len(region_records)}")

        # Fallback: run whole-page extraction if region extraction looks incomplete.
        fb = decide(p.is_scanned, p.words, len(regions), region_records)
        logger.info(f"Page {p.page_number}: Fallback decision: run_whole_page={fb.run_whole_page}, reason={fb.reason}")

        page_records = []
        if fb.run_whole_page:
            fallback_count += 1
            logger.info(f"Page {p.page_number}: Running whole-page extraction...")
            data = extractor.extract_page(page_img, page_number=p.page_number)
            structures_count = len(data.get("structures", []))
            logger.info(f"Page {p.page_number}: Whole-page returned {structures_count} structures")

            for raw in data.get("structures", []):
                page_records.append(
                    attach(
                        job_id,
                        None,
                        p.page_number,
                        None,
                        None,
                        raw,
                        extraction_source="whole_page",
                    )
                )

        # Merge + dedupe: keep region-based records when duplicates exist, add only new whole-page records.
        merged = merge_region_and_page(region_records, page_records)
        logger.info(f"Page {p.page_number}: After merge: {len(merged)} records (from {len(region_records)} region + {len(page_records)} page)")

        # Final structure noise filter (safe/incremental):
        # - affects only exported structure rows and review queue
        # - bar extraction still runs from original merged page context
        filtered_merged, dropped_count = _filter_structures_for_export(merged, out_dir / "debug")
        if dropped_count:
            logger.info(f"Page {p.page_number}: Dropped {dropped_count} non-estimating structure record(s)")

        all_records.extend(filtered_merged)
        logger.info(f"Page {p.page_number}: Cumulative all_records: {len(all_records)}")

        # Milestone 2: Extract detail/callout links for structures on this page
        # Only run if we have structures to link
        if filtered_merged:
            logger.info(f"Page {p.page_number}: Extracting detail links for {len(filtered_merged)} structures...")
            page_links = extract_detail_links(
                structures=filtered_merged,
                page_number=p.page_number,
                words=p.words,
                page_width=p.width,
                page_height=p.height,
                page_img_path=p.image_path,
                extractor=extractor,
                use_llm_fallback=False  # Set to True to enable LLM fallback
            )
            all_links.extend(page_links)
            logger.info(f"Page {p.page_number}: Found {len(page_links)} detail links")

        # Milestone 3: Extract bar takeoff (bar marks, quantities, lengths)
        # Only run if we have structures to associate bars with
        if merged:
            logger.info(f"Page {p.page_number}: Extracting bar takeoff for {len(merged)} structures...")

            # ── Step 4: Multi-drawing page split ────────────────────────────
            # Try to detect distinct drawing sub-regions on this page so that
            # each detail/section/plan is extracted independently.  This avoids
            # bars from one drawing being attributed to a neighbouring detail.
            # Stage 1: OpenCV projection profile (fast, zero API cost).
            # Stage 2: Claude visual map pass (fallback when Stage 1 can't split).
            # Region-splitter can improve dense multi-detail pages, but it can
            # hurt simple sheets when context is split across crops.
            #
            # Mode control:
            # - VISTA_ENABLE_REGION_SPLIT=1/true/on  -> always on
            # - VISTA_ENABLE_REGION_SPLIT=0/false/off -> always off
            # - VISTA_ENABLE_REGION_SPLIT=auto        -> adaptive per page
            #
            # Adaptive rule (accuracy-first):
            # - Enable only on visually dense pages where split is likely useful.
            split_mode = str(os.getenv("VISTA_ENABLE_REGION_SPLIT", "auto")).strip().lower()
            if split_mode in {"1", "true", "yes", "on"}:
                enable_region_split = True
            elif split_mode in {"0", "false", "no", "off"}:
                enable_region_split = False
            else:
                # "auto" mode:
                # - High extracted word count usually means many details/callouts.
                # - Higher rebar keyword hits also indicates dense rebar content.
                page_word_count = len(p.words or [])
                rebar_hits = int(route.get("rebar_hits_count", 0)) if isinstance(route, dict) else 0
                enable_region_split = (page_word_count >= 250) or (rebar_hits >= 8)

            if enable_region_split:
                drawing_regions = split_page_into_regions(
                    p.image_path, extractor, p.page_number, out_dir
                )
                logger.info(
                    "Page %d: region splitter enabled (%s), found %d drawing region(s)",
                    p.page_number, split_mode, len(drawing_regions)
                )
            else:
                drawing_regions = []
                logger.info(
                    "Page %d: region splitter disabled (%s). Using full-page bar takeoff.",
                    p.page_number,
                    split_mode,
                )

            if len(drawing_regions) <= 1:
                # Single drawing (or whole page) — run bar takeoff on full page image as before.
                page_bars = extract_bar_takeoff(
                    structures=merged,
                    page_number=p.page_number,
                    words=p.words,
                    page_width=p.width,
                    page_height=p.height,
                    page_img_path=p.image_path,
                    job_id=job_id,
                    extractor=extractor,
                    use_llm_fallback=False,
                )
            else:
                # Multiple distinct drawings — crop and extract each independently,
                # then translate crop-relative bboxes back to full-page coords.
                logger.info(
                    "Page %d: running per-region bar takeoff across %d regions",
                    p.page_number, len(drawing_regions)
                )
                page_bars = []
                for r_idx, drawing_region in enumerate(drawing_regions):
                    crop_path = crop_region_to_file(
                        p.image_path, drawing_region, out_dir, p.page_number, r_idx
                    )
                    region_bars = extract_bar_takeoff(
                        structures=merged,
                        page_number=p.page_number,
                        words=p.words,
                        # Use the crop dimensions so bar coords make sense
                        page_width=drawing_region.bbox[2],
                        page_height=drawing_region.bbox[3],
                        page_img_path=crop_path,
                        job_id=job_id,
                        extractor=extractor,
                        use_llm_fallback=False,
                    )
                    # Shift bar bboxes from crop coords → full-page coords
                    translate_bar_bboxes(region_bars, drawing_region)
                    page_bars.extend(region_bars)
                    logger.info(
                        "Page %d region %d (%s): %d bars extracted",
                        p.page_number, r_idx, drawing_region.label or "unlabelled", len(region_bars)
                    )

                # Deduplicate bars produced by overlapping region crops.
                # When two adjacent regions both capture the same structure detail,
                # the LLM produces identical callouts twice. Remove second copies
                # before the quality gate so they don't inflate pred_qty_size_items.
                before_dedup = len(page_bars)
                page_bars = _deduplicate_bars(page_bars)
                if len(page_bars) < before_dedup:
                    logger.info(
                        "Page %d: deduplication removed %d duplicate bar row(s) (%d → %d)",
                        p.page_number, before_dedup - len(page_bars), before_dedup, len(page_bars),
                    )

                # Quality-gated whole-page recovery:
                # Multi-region splitting sometimes separates key context across crops
                # (e.g., marks in one crop, dimensions in another), producing partial
                # low-trust bars. Run one full-page pass and keep whichever result
                # has better deterministic quality score.
                region_score = _bar_records_quality_score(page_bars)
                needs_whole_page_check = (
                    region_score[0] == 0 or
                    (region_score[2] > 0 and region_score[1] < max(1, region_score[2] // 2))
                )
                if needs_whole_page_check:
                    logger.info(
                        "Page %d: per-region bars look weak (score=%s). Running whole-page recovery pass.",
                        p.page_number,
                        region_score,
                    )
                    whole_page_bars = extract_bar_takeoff(
                        structures=merged,
                        page_number=p.page_number,
                        words=p.words,
                        page_width=p.width,
                        page_height=p.height,
                        page_img_path=p.image_path,
                        job_id=job_id,
                        extractor=extractor,
                        use_llm_fallback=False,
                    )
                    whole_score = _bar_records_quality_score(whole_page_bars)
                    if whole_score > region_score:
                        logger.info(
                            "Page %d: adopting whole-page bars (score=%s) over per-region (score=%s).",
                            p.page_number,
                            whole_score,
                            region_score,
                        )
                        page_bars = whole_page_bars
                    else:
                        logger.info(
                            "Page %d: keeping per-region bars (score=%s); whole-page score=%s.",
                            p.page_number,
                            region_score,
                            whole_score,
                        )

            all_bars.extend(page_bars)
            logger.info(f"Page {p.page_number}: Found {len(page_bars)} bars")

    # Count JSON errors from log file
    try:
        with open("out_bad_json.txt", "r") as f:
            json_error_count = f.read().count("=== JSON PARSE ERROR")
    except FileNotFoundError:
        json_error_count = 0

    # ── Step 3: Cross-page detail reference resolution ─────────────────────
    # Match plan-view detail callouts (e.g., "1/S301") found by Milestone 2
    # to the actual detail pages across the full plan set.
    # Outputs: cross_page_links.csv + unresolved_refs.csv
    cross_links = []
    if all_links and all_page_words:
        logger.info("Running cross-page detail resolver on %d links across %d pages...",
                    len(all_links), len(all_page_words))
        try:
            cross_links = resolve_cross_page_links(
                all_links=all_links,
                page_words=all_page_words,
                job_id=job_id,
                out_dir=out_dir,
            )
        except Exception as e:
            logger.warning("Cross-page resolver failed (non-fatal): %s", e)
    else:
        logger.info("Skipping cross-page resolver: no links or no page words available.")

    # Export final results once at the end (not per-page).
    logger.info(f"=== Pipeline Complete: {len(all_records)} structures, {len(all_links)} links, {len(all_bars)} bars, {len(cross_links)} cross-page links ===")
    export_all(all_records, out_dir, trial_tag=trial_tag, detail_links=all_links, bar_records=all_bars)
    logger.info(f"Results exported to {out_dir}")

    # Trial summary
    needs_review_count = sum(1 for r in all_records if r.needs_review)
    links_review_count = sum(1 for link in all_links if link.needs_review)
    bars_review_count = sum(1 for bar in all_bars if bar.needs_review)
    print("\n" + "="*60)
    print("TRIAL SUMMARY")
    print("="*60)
    print(f"Total structures:       {len(all_records)}")
    print(f"Needs review:           {needs_review_count} ({100*needs_review_count/max(1,len(all_records)):.1f}%)")
    print(f"Total detail links:     {len(all_links)}")
    print(f"Links need review:      {links_review_count} ({100*links_review_count/max(1,len(all_links)):.1f}%)")
    print(f"Total bars:             {len(all_bars)}")
    print(f"Bars need review:       {bars_review_count} ({100*bars_review_count/max(1,len(all_bars)):.1f}%)")
    cross_resolved = sum(1 for cl in cross_links if cl.resolved)
    print(f"Cross-page links:       {len(cross_links)} found, {cross_resolved} resolved")
    print(f"Fallback triggered:     {fallback_count} page(s)")
    print(f"JSON parse errors:      {json_error_count}")
    if trial_tag:
        print(f"Trial tag:              {trial_tag}")
    print("="*60 + "\n")
