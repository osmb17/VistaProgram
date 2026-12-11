from __future__ import annotations
from pathlib import Path
from typing import List, Optional
from PIL import Image
from tqdm import tqdm
import logging
import csv
import json
import os
import re

from .ingest import render_pdf_to_pages, ocr_words_for_page, words_to_pixel_space
from .coordinate_frames import (page_frame, bind_image, crop_image, save_frame,
                                words_in_frame, structure_context_in_frame, transform_payload)
from .region_propose import propose_regions
from .llm_claude import DEFAULT_PRO_MODEL, ClaudeExtractor, make_extractor
from .validate import attach
from .fallback import decide
from .merge import merge_region_and_page
from .export import export_all
from .detail_refs import extract_detail_links  # Milestone 2
from .bar_takeoff import extract_bar_takeoff  # Milestone 3
from .keywords import route_page_for_rebar  # Step 2 page routing
from .cross_page_resolver import resolve_cross_page_links, build_governing_detail_map  # Step 3: cross-sheet tracing
from .region_splitter import split_page_into_regions, crop_region_to_file, translate_bar_bboxes  # Step 4: multi-drawing page split

# Configure logger for pipeline debugging.
# NOTE: Do NOT call logging.basicConfig() here — this module is imported by FastAPI
# and a module-level basicConfig() call fires at import time, overwriting uvicorn's
# log format. Call configure_pipeline_logging() from CLI entrypoints only.
logger = logging.getLogger(__name__)


def configure_pipeline_logging() -> None:
    """Configure root logger for CLI use. Call from main entrypoint only."""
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


def _foundation_read_enabled() -> bool:
    return str(os.getenv("VISTA_FOUNDATION_READ", "")).strip().lower() in {"1", "true", "yes"}


def _job_read_inputs(page_artifacts, extractor, name: str):
    """(client, page_images, page_words, on_usage) for a once-per-job read, or None to skip.

    Page words: the page's own (scaled to image pixels) when it has at least
    AUTO_OCR_MIN_WORDS, else a separate OCR copy (``p.words`` is never touched). Skipped
    without a Claude client or when the job's token budget is spent. ``on_usage`` adds the
    call's tokens to that budget and its usage log."""
    client = getattr(extractor, "client", None)
    if client is None or not hasattr(client, "messages"):
        return None
    budget = getattr(extractor, "_token_budget", None)
    if budget and int(getattr(extractor, "_tokens_used", 0) or 0) >= budget:
        logger.info("%s skipped: token budget spent", name)
        return None
    page_words, page_images = {}, {}
    for p in page_artifacts:
        words = p.words if len(p.words or []) >= AUTO_OCR_MIN_WORDS else None
        if words is not None:   # PDF words are in points; crops measure the image in pixels
            words = words_to_pixel_space(words, float(getattr(p, "page_width_pt", 0) or 0),
                                         float(getattr(p, "page_height_pt", 0) or 0), p.width, p.height)
        if words is None:
            try:
                words = ocr_words_for_page(p.image_path)
            except Exception as exc:  # noqa: BLE001
                logger.info("%s: OCR failed on page %s (%s)", name, p.page_number, exc)
                words = list(p.words or [])
        page_words[p.page_number] = words
        page_images[p.page_number] = p.image_path

    def on_usage(u):
        extractor._tokens_used = int(getattr(extractor, "_tokens_used", 0) or 0) + \
            int(u.get("input_tokens") or 0) + int(u.get("output_tokens") or 0)
        log = getattr(extractor, "token_usage_log", None)
        if isinstance(log, list):
            log.append({**u, "total": int(u.get("input_tokens") or 0) + int(u.get("output_tokens") or 0),
                        "running_total": extractor._tokens_used})

    return client, page_images, page_words, on_usage


def _inlet_read_enabled() -> bool:
    return str(os.getenv("VISTA_INLET_READ", "")).strip().lower() in {"1", "true", "yes"}


def _inlet_budget_left(extractor):
    """Asked before each inlet page: False once the job's token budget is spent (no budget, no stop)."""
    def left() -> bool:
        budget = getattr(extractor, "_token_budget", None)
        return not (budget and int(getattr(extractor, "_tokens_used", 0) or 0) >= budget)
    return left


def _inlet_prepass(page_artifacts, extractor, debug_dir) -> dict:
    """One inlet read per job (src/inlet_read.py). Any failure reads nothing."""
    from . import inlet_read as ir
    empty = {"structures": [], "notes": [], "note_pages": [], "pages": [], "page": None}
    inputs = _job_read_inputs(page_artifacts, extractor, "inlet read")
    if inputs is None:
        return empty
    client, page_images, page_words, on_usage = inputs
    try:
        out = ir.read_inlets(client, getattr(extractor, "model", None), page_images, page_words, debug_dir,
                             on_usage=on_usage, can_read=_inlet_budget_left(extractor))
    except Exception as exc:  # noqa: BLE001 — never lose the job over the inlet read
        logger.warning("inlet read failed (non-fatal): %s", exc)
        return empty
    logger.info("inlet read: %d structure(s), %d note(s), page(s) read %s", len(out.get("structures") or []),
                len(out.get("notes") or []), out.get("pages"))
    return out


def _inlet_bars(read: dict, job_id: str):
    """(bar records, review items) for the inlet read's structures: solved by the Classic
    G Inlet engine through the normal dispatcher; an inlet that could not be solved becomes
    one review item with its reason, never a silent gap. Rows and items carry the page their
    inlet was read from (multi-page reads); the read's first page is the fallback."""
    from .bar_takeoff import convert_barlist_to_records
    from .parametric_dispatcher import apply_parametric_solvers
    from .rebar_calculator import generate_full_barlist
    page = int(read.get("page") or 1)
    bars, items = [], []
    structs = [s for s in (read.get("structures") or []) if isinstance(s, dict)]
    if structs:
        ex = apply_parametric_solvers({"job_id": job_id, "structures": structs}, None, param_extractor=None)
        for s in ex.get("structures") or []:
            if isinstance(s.get("engine_refusal"), dict):
                items.append({"job_id": job_id, "page_number": int(s.get("page_number") or page),
                              **s["engine_refusal"]})
        for s in ex.get("structures") or []:
            if not isinstance(s.get("engine_refusal"), dict) and not s.get("rebar_callouts"):
                # The calculator refused the inputs (e.g. a height past its range): say so.
                items.append({"job_id": job_id, "page_number": int(s.get("page_number") or page),
                              "status": "INLET_NOT_SOLVED",
                              "plan_code": "VISTA_G_INLET", "structure_ref": s.get("structure_ref"),
                              "structure_label": s.get("structure_label"), "problems": [],
                              "reason": "the G Inlet calculator did not accept the read inputs "
                                        f"({ {k: v for k, v in (s.get('caltrans_params') or {}).items() if k in ('inlet_type', 'H_ft', 'T_in', 'L1_ft', 'grate_type')} })",
                              "cage_params": None, "param_extraction": None, "withheld_callouts": [],
                              "fabrication_rows": 0, "approval_ready": False})
        solved = [s for s in ex.get("structures") or [] if not isinstance(s.get("engine_refusal"), dict)]
        by_page: dict = {}
        for s in solved:
            by_page.setdefault(int(s.get("page_number") or page), []).append(s)
        for p_no, group in sorted(by_page.items()):
            bars.extend(convert_barlist_to_records(generate_full_barlist({**ex, "structures": group}), job_id, p_no))
    notes = list(read.get("notes") or [])
    note_pages = list(read.get("note_pages") or [])
    for i, note in enumerate(notes):
        n_page = int(note_pages[i]) if i < len(note_pages) and note_pages[i] is not None else page
        items.append({"job_id": job_id, "page_number": n_page, "status": "INLET_NOT_SOLVED", "plan_code": "VISTA_G_INLET",
                      "structure_ref": str(note).split(":", 1)[0], "structure_label": "Drainage inlet",
                      "reason": str(note), "problems": [], "cage_params": None, "param_extraction": None,
                      "withheld_callouts": [], "fabrication_rows": 0, "approval_ready": False})
    return bars, items


_INLET_WORD_RE = re.compile(r"\b(?:INLETS?|CATCH\s+BASINS?|G[1-6]|GT[1-4]|GDO|GOL|GO|OS|OL)\b", re.I)
_NOT_AN_INLET_RE = re.compile(r"\bPROTECTION\b", re.I)


def _hold_inlet_repeats(bars: list, read: dict) -> list:
    """Hold the page read's rows that may describe an inlet the G Inlet engine already lists.

    A row is a possible repeat when its ref, label or evidence names one of the read inlet
    marks (any page), or names an inlet on a page the inlet read read. Repeats are kept and flagged
    ``possible_inlet_duplicate`` (never cut-ready), never deleted: a wrongly dropped bar is
    worse than a flagged one. Nothing changes when the engine solved no inlet."""
    structs = [s for s in (read.get("structures") or []) if isinstance(s, dict)]
    if not structs:
        return bars
    marks = sorted({str(m).strip() for s in structs for m in ((s.get("inlet_read") or {}).get("marks") or [])
                    if str(m).strip()}, key=len, reverse=True)
    mark_re = re.compile(r"(?<![A-Za-z0-9-])(" + "|".join(re.escape(m) for m in marks) + r")(?![A-Za-z0-9-])",
                         re.I) if marks else None
    read_pages = {int(p) for p in (read.get("pages") or ([read["page"]] if read.get("page") is not None else []))}
    for b in bars:
        text = " ".join(str(getattr(b, f, "") or "") for f in ("structure_ref", "structure_label", "evidence_text"))
        hit = mark_re.search(text) if mark_re else None
        why = f"names inlet {hit.group(1)}" if hit else None
        if why is None and getattr(b, "page_number", None) in read_pages \
                and _INLET_WORD_RE.search(text) and not _NOT_AN_INLET_RE.search(text):
            why = "names an inlet on the inlet page"
        if why and "possible_inlet_duplicate" not in (b.needs_review_reason or ""):
            note = f"possible_inlet_duplicate: {why}; the G Inlet engine already lists it"
            b.needs_review_reason = f"{b.needs_review_reason} | {note}" if b.needs_review_reason else note
            b.needs_review = True
    return bars


def _foundation_prepass(page_artifacts, extractor, debug_dir) -> list:
    """One pile data read per job (src/foundation_read.py), before the page loop.
    Any failure reads nothing (cages run as today). See _job_read_inputs."""
    from . import foundation_read as fr
    inputs = _job_read_inputs(page_artifacts, extractor, "foundation read")
    if inputs is None:
        return []
    client, page_images, page_words, on_usage = inputs
    try:
        supports = fr.read_foundation(client, getattr(extractor, "model", None), page_images, page_words,
                                      debug_dir, on_usage=on_usage)
    except Exception as exc:  # noqa: BLE001 — never lose the job over the pile read
        logger.warning("foundation read failed (non-fatal): %s", exc)
        return []
    logger.info("foundation read: %d support(s)", len(supports))
    return supports


def _deduplicate_bars(bar_records: list) -> list:
    """
    Remove duplicate bar rows produced when adjacent page regions both capture
    the same structure detail (e.g., two region crops that both include the same
    "Valve Vault Plan View" and extract identical callouts from it).

    Deduplication key includes bar identity and traceability fields so we do NOT
    collapse distinct bars that happen to share qty/size/length.

    Why this matters:
    - Region splitter occasionally sends overlapping image crops to the LLM.
    - Both crops then extract the same structure → inflated pred_qty_size_items.
    - Inflated predictions hurt precision without adding any TP.
    """
    best_by_key = {}
    key_order = []
    for bar in bar_records:
        key = (
            str(getattr(bar, "structure_label",   "") or "").strip().lower(),
            str(getattr(bar, "structure_ref",     "") or "").strip().lower(),
            str(getattr(bar, "plan_view_ref",     "") or "").strip().lower(),
            str(getattr(bar, "governing_detail_ref", "") or "").strip().lower(),
            str(getattr(bar, "section_ref",       "") or "").strip().lower(),
            str(getattr(bar, "bar_mark",          "") or "").strip().lower(),
            str(getattr(bar, "bar_size",          "") or "").strip().lower(),
            str(getattr(bar, "quantity",          "") or "").strip(),
            str(getattr(bar, "cut_length",        "") or "").strip(),
            str(getattr(bar, "spacing",           "") or "").strip().lower(),
            str(getattr(bar, "location",          "") or "").strip().lower(),
            str(getattr(bar, "description",       "") or "").strip().lower(),
        )
        preference = (
            bool(str(getattr(bar, "bar_mark", "") or "").strip().lower() not in {"", "auto", "nan"}),
            not bool(getattr(bar, "needs_review", False)),
            float(getattr(bar, "confidence", 0.0) or 0.0),
            bool(getattr(bar, "bbox_xywh", None)),
        )
        if key in best_by_key:
            existing = best_by_key[key]
            existing_pref = (
                bool(str(getattr(existing, "bar_mark", "") or "").strip().lower() not in {"", "auto", "nan"}),
                not bool(getattr(existing, "needs_review", False)),
                float(getattr(existing, "confidence", 0.0) or 0.0),
                bool(getattr(existing, "bbox_xywh", None)),
            )
            if preference > existing_pref:
                best_by_key[key] = bar
            logger.info(
                "Deduplicating bar row: label=%s ref=%s mark=%s bs=%s qty=%s loc=%s",
                key[0], key[1], key[5], key[6], key[7], key[10],
            )
            continue
        best_by_key[key] = bar
        key_order.append(key)
    return [best_by_key[key] for key in key_order]


def _dedup_table_family_rows(bar_records: list) -> list:
    """Prefer section observations over table rows only within one structure.

    Require an explicit instance-style structure_ref (e.g. HEADWALL A,
    VAULT 2, AHU-3, SWBD2A), matching label, job/page, size and family.
    Generic types, view/detail references and standard-plan titles do not
    establish physical identity. Unrecognized or missing identity is preserved;
    labels alone and the current page-wide structure_key are not fallbacks.

    Normalization remains case/outer-whitespace only: no aliases, spatial
    inference or broader bar-size equivalence. Different labels (including one
    missing label) remain separate. Region/crop/source identity is irrelevant.
    As before, reconciliation keeps the section object without merging evidence.
    """
    import re

    if not bar_records:
        return bar_records

    def norm(value):
        return str(value or "").strip().lower()

    def scoped_key(bar):
        ref = norm(getattr(bar, "structure_ref", None))
        # Only explicit instance forms qualify. This deliberately leaves
        # descriptive prose and unfamiliar IDs alone rather than guessing.
        if not re.fullmatch(
            r"(?:[a-z][a-z _-]*[ _-](?:[a-z]|\d+[a-z]?)|[a-z]{2,}-?\d+[a-z]?)",
            ref,
        ):
            return None
        if re.search(r"\b(?:detail|section|view|plan|standard|typical|typ|type|case)\b", ref):
            return None
        if re.fullmatch(r"[bd]-?\d+[a-z]?", ref):
            return None  # Caltrans plan code, not an instance identifier
        job = norm(getattr(bar, "job_id", None))
        page = getattr(bar, "page_number", None)
        size = norm(getattr(bar, "bar_size", None))
        family = norm(getattr(bar, "table_family", None))
        if not job or page is None or not size or not family:
            return None
        label = norm(getattr(bar, "structure_label", None))
        return job, page, ref, label, size, family

    # Scan first so precedence is independent of observation order.
    covered_keys = {
        key for bar in bar_records
        if norm(getattr(bar, "family_source", None)) == "section_callout"
        and (key := scoped_key(bar)) is not None
    }
    if not covered_keys:
        return bar_records

    result = []
    dropped = 0
    for bar in bar_records:
        if norm(getattr(bar, "family_source", None)) == "table_family":
            key = scoped_key(bar)
            if key is not None and key in covered_keys:
                dropped += 1
                logger.info(
                    "family_source dedup: dropped table_family row "
                    "(structure=%s label=%s size=%s family=%s mark=%s loc=%s) "
                    "— covered by section_callout in the same structure",
                    key[2], key[3], key[4], key[5],
                    str(getattr(bar, "bar_mark", "") or ""),
                    str(getattr(bar, "location", "") or ""),
                )
                continue
        result.append(bar)

    if dropped:
        logger.info(
            "family_source dedup: removed %d table-derived row(s) "
            "superseded by section_callout rows", dropped,
        )
    return result


def _bar_records_quality_score(bar_records) -> tuple:
    """
    Compute deterministic quality score for a bar-record set.

    Higher tuple is better, prioritized by:
    1) count of clean rows (needs_review == False)
    2) total row count
    3) count of explicit marks (non-auto)

    Why:
    - For region-vs-whole-page selection, recall matters more than mark density.
    - A smaller marked result should not beat a larger clean result purely
      because it happens to carry more marks.
    """
    clean = 0
    total = 0
    marked = 0
    for r in bar_records or []:
        total += 1
        mark = str(getattr(r, "bar_mark", "") or "").strip().lower()
        if not bool(getattr(r, "needs_review", False)):
            clean += 1
        if mark and mark not in {"auto", "nan"}:
            marked += 1
    return (clean, total, marked)


def crop(img: Image.Image, bbox_xywh):
    #bbox_xywh is in page pixel coordinates: (x, y, width, height)
    x,y,w,h = bbox_xywh
    return crop_image(img, (x, y, x+w, y+h), f"region:{x},{y},{w},{h}", "REGION_CROP_PIXELS")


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
        model: str = DEFAULT_PRO_MODEL,
        ocr: bool = False,
        trial_tag: Optional[str] = None,
        progress_cb=None,
        render_only: bool = False) -> None:
    """
    progress_cb(stage, message, pct, page_current=None, page_total=None)
    Called at key pipeline milestones so callers can stream progress to the UI.
    Pass None to disable (CLI/regression mode).

    render_only stops after the pages are rasterised, before the extractor is
    built. Rendering is pure PyMuPDF and costs nothing; everything after it
    calls the model and bills Anthropic credits. Splitting there lets a user
    upload a set, page through it and pick which sheets are worth extracting
    before spending anything.
    """

    def _progress(stage: str, message: str, pct: int, page_current=None, page_total=None):
        if progress_cb:
            try:
                progress_cb(stage, message, pct, page_current=page_current, page_total=page_total)
            except Exception:
                pass  # never let progress reporting break the pipeline

    out_dir.mkdir(parents=True, exist_ok=True)
    # Reset per-run routing debug so reusing the same out_dir does not append
    # stale rows from previous attempts.
    page_routing_csv = out_dir / "debug" / "page_routing.csv"
    if page_routing_csv.exists():
        try:
            page_routing_csv.unlink()
        except Exception as e:
            logger.warning("Could not reset page routing debug file %s: %s", page_routing_csv, e)

    # Snapshot the exact configuration this run executed under, before any work
    # happens. Purely observational — it reads env/git and changes no default.
    try:
        from .run_config import collect_run_config, write_run_config
        _cfg_path = write_run_config(
            out_dir,
            collect_run_config(
                model=model, pdf=pdf, out_dir=out_dir, job_id=job_id,
                dpi=dpi, ocr=ocr,
                extra={"pages_filter": list(pages) if pages else None,
                       "render_only": render_only},
            ),
        )
        if _cfg_path:
            logger.info("Run configuration recorded: %s", _cfg_path)
    except Exception as _cfg_err:
        logger.warning("Run config capture failed (non-fatal): %s", _cfg_err)

    _progress("rendering_pdf", "Rendering PDF pages…", 5)
    #Render PDF pages to images and (for vector PDFs) extract word-level bboxes from selectable text.
    page_artifacts = render_pdf_to_pages(pdf, out_dir, dpi=dpi)
    page_frames = {}
    for artifact in page_artifacts:
        frame = page_frame(artifact.page_number, artifact.width, artifact.height,
                           artifact.page_width_pt, artifact.page_height_pt,
                           source=str(artifact.image_path),
                           aligned=getattr(artifact, "pdf_frame_aligned", True))
        page_frames[artifact.page_number] = frame
        save_frame(artifact.image_path, frame)


    # Sheet identity from the text layer already extracted above. Written here,
    # before the render_only stop, so a set is identifiable the moment it
    # renders — navigation must never wait on extraction. Costs no API call.
    try:
        from .sheet_identity import identify_sheets
        _sheets = identify_sheets(page_artifacts)
        (out_dir / "sheets.json").write_text(
            json.dumps({"version": "sheet_identity_v1", "sheets": _sheets}, indent=1))
        _named = sum(1 for s in _sheets if s.get("sheet_number"))
        logger.info("sheet identity: %d/%d pages named from the PDF text layer",
                    _named, len(_sheets))
    except Exception as exc:  # noqa: BLE001 - identity is optional, never fatal
        logger.warning("sheet identity skipped: %s", exc)

    # A job must not advertise sheets it cannot open. Checked against what the
    # render actually wrote, so "78 sheets ready" is a claim about files rather
    # than about a page count.
    from .render_integrity import verify_rendered_pages
    integrity = verify_rendered_pages(
        out_dir, len(page_artifacts),
        [a.page_number for a in page_artifacts],
    )
    try:
        (out_dir / "render_integrity.json").write_text(
            json.dumps(integrity.to_dict(), indent=1))
    except OSError as exc:
        logger.warning("could not record render integrity: %s", exc)
    if not integrity.complete:
        # The other sheets are still usable, so this is reported, not raised.
        logger.error("render integrity: %s", integrity.summary())

    if render_only:
        # Stop before make_extractor(): from here on every page costs credits.
        _progress("rendered", integrity.summary(), 100,
                  page_current=len(integrity.ok_pages),
                  page_total=integrity.expected_pages)
        return

    # Route all LLM diagnostics into out/<job>/debug for reproducible triage.
    # This keeps failure artifacts next to outputs, which makes regression
    # debugging much faster (no hunting across temp folders).
    # Token budget from env (item 4)
    _budget_str = str(os.getenv("CNSTRUCT_TOKEN_BUDGET_PER_JOB", "")).strip()
    _token_budget = int(_budget_str) if _budget_str.isdigit() else None
    # Provider-selectable extractor (VISTA_LLM_PROVIDER=claude default | glm).
    # Claude remains the default so existing runs are unaffected; setting the
    # env var to "glm" routes the SAME pipeline through Z.ai GLM-4.6V for a
    # head-to-head bake-off on identical drawings + scoring.
    extractor = make_extractor(model=model, debug_dir=out_dir / "debug", token_budget=_token_budget)
    all_records = []
    all_links = []   # Milestone 2: detail/callout links
    all_bars = []    # Milestone 3: bar takeoff
    schedule_review = []  # evidence-only audit channel, never ranked or deduplicated as bars
    engine_review = []    # cages withheld from fabrication: one review item each, never bars
    all_page_words: dict = {}  # Step 3: {page_number: words} for cross-page resolver
    all_page_maps: dict = {}   # Step 3: {page_number: page_map} from two-pass Pass 1
    processed_pages: set = set()  # Step 3b: tracks pages that completed first-pass bar takeoff

    # Trial stats
    fallback_count = 0
    json_error_count = 0

    # Determine active pages for ETA / progress pct calculation
    _active_pages = [p for p in page_artifacts if not pages or p.page_number in pages]
    _total_pages = max(len(_active_pages), 1)
    _page_idx = 0

    _progress("routing_pages", f"Routing {_total_pages} page(s)…", 10)

    # Reviewer comments on the PDF (sticky notes): MARKUP evidence for the page's cages.
    from .pdf_comments import read_pdf_comments as _read_pdf_comments
    _pdf_comments = _read_pdf_comments(pdf)
    cage_investigations: list = []   # src/cage_investigator.py reports, one per page with cages
    # Pile count / pile length (src/foundation_read.py): off unless VISTA_FOUNDATION_READ=1.
    foundation_supports = (_foundation_prepass(page_artifacts, extractor, out_dir / "debug")
                           if _foundation_read_enabled() else [])
    foundation_used: set = set()
    for p in tqdm(page_artifacts, desc="Pages"):
        if pages and p.page_number not in pages:
            continue

        _page_idx += 1
        _pct = 10 + int(70 * _page_idx / _total_pages)   # pages span 10→80%
        _progress(
            "extracting",
            f"Extracting page {_page_idx} of {_total_pages}…",
            _pct,
            page_current=_page_idx,
            page_total=_total_pages,
        )
        logger.info(f"=== Processing Page {p.page_number} ===")
        page_img = Image.open(p.image_path).convert("RGB")
        frame = page_frames[p.page_number]
        bind_image(page_img, frame)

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
        #
        # propose_regions() measures against the rendered page in PIXELS (p.width /
        # p.height) and its output is fed straight to crop() on the page IMAGE, so
        # the word bboxes must be in pixel space too. PyMuPDF/pdfplumber words are
        # in PDF POINTS; OCR words are already pixels. words_to_pixel_space()
        # scales the former and passes the latter through.
        #
        # Preserve original words for text-only consumers; geometric consumers
        # receive explicitly framed pixels. Unknown PDF placement is not guessed.
        region_words = words_in_frame(p.words, frame)
        regions = propose_regions(region_words, p.width, p.height, page_number=p.page_number)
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
                words=region_words,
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

            # Cage reads from every extraction invocation of this page are solved together
            # after the region / whole-page choice (src/page_cage_pass.py).
            page_cage_reads: list = []
            if len(drawing_regions) <= 1:
                # Single drawing (or whole page) — run bar takeoff on full page image as before.
                page_bars, _pm = extract_bar_takeoff(
                    structures=merged,
                    page_number=p.page_number,
                    words=p.words,
                    page_width=p.width,
                    page_height=p.height,
                    page_img_path=p.image_path,
                    job_id=job_id,
                    extractor=extractor,
                    use_llm_fallback=False,
                    schedule_review=schedule_review,
                    engine_review=engine_review,
                    pdf_path=pdf,
                    cage_collector=page_cage_reads,
                    cage_invocation="page",
                )
                if _pm:
                    all_page_maps[p.page_number] = _pm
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
                    _n_cage_before = len(page_cage_reads)
                    region_bars, _pm_r = extract_bar_takeoff(
                        structures=structure_context_in_frame(merged, frame, drawing_region.frame),
                        page_number=p.page_number,
                        words=words_in_frame(region_words, drawing_region.frame),
                        page_width=int(drawing_region.frame.width),
                        page_height=int(drawing_region.frame.height),
                        page_img_path=crop_path,
                        job_id=job_id,
                        extractor=extractor,
                        use_llm_fallback=False,
                        schedule_review=schedule_review,
                        engine_review=engine_review,
                        cage_collector=page_cage_reads,
                        cage_invocation=f"region_{r_idx}",
                    )
                    # Deferred cage reads are in this region's crop frame: bring them to the page.
                    for _e in page_cage_reads[_n_cage_before:]:
                        _e["struct"] = transform_payload(_e["struct"], drawing_region.frame, frame)
                    if _pm_r and p.page_number not in all_page_maps:
                        all_page_maps[p.page_number] = transform_payload(
                            _pm_r, drawing_region.frame, frame, strict=True)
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
                clean, total, _marked = region_score
                needs_whole_page_check = total == 0 or 2 * clean < total
                if needs_whole_page_check:
                    logger.info(
                        "Page %d: per-region bars look weak (score=%s). Running whole-page recovery pass.",
                        p.page_number,
                        region_score,
                    )
                    whole_page_bars, _pm_w = extract_bar_takeoff(
                        structures=merged,
                        page_number=p.page_number,
                        words=p.words,
                        page_width=p.width,
                        page_height=p.height,
                        page_img_path=p.image_path,
                        job_id=job_id,
                        extractor=extractor,
                        use_llm_fallback=False,
                        schedule_review=schedule_review,
                        engine_review=engine_review,
                        pdf_path=pdf,
                        cage_collector=page_cage_reads,
                        cage_invocation="whole_page",
                    )
                    if _pm_w and p.page_number not in all_page_maps:
                        all_page_maps[p.page_number] = _pm_w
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

            # Drop table-family rows that are already covered by a section-callout
            # row for the same (bar_size, table_family) pair.  This is the
            # deterministic guard against the LLM emitting both a table-derived
            # row and a section-callout row for the same physical bars.
            before_family_dedup = len(page_bars)
            page_bars = _dedup_table_family_rows(page_bars)
            if len(page_bars) < before_family_dedup:
                logger.info(
                    "Page %d: family_source dedup removed %d table-family row(s) (%d → %d)",
                    p.page_number,
                    before_family_dedup - len(page_bars),
                    before_family_dedup,
                    len(page_bars),
                )

            if page_cage_reads:
                from .page_cage_pass import run_page_cage_pass
                page_bars, _cage_summary = run_page_cage_pass(
                    page_cage_reads, page_bars, job_id=job_id, page_number=p.page_number,
                    page_map=all_page_maps.get(p.page_number), engine_review=engine_review,
                    comments=[c for c in _pdf_comments if c["page_number"] == p.page_number], pdf_path=pdf,
                    foundation=foundation_supports or None, foundation_used=foundation_used)
                if _cage_summary.get("investigation"):
                    cage_investigations.append(_cage_summary["investigation"])

            all_bars.extend(page_bars)
            processed_pages.add(p.page_number)
            logger.info(f"Page {p.page_number}: Found {len(page_bars)} bars")

    # Standard-plan inlets (src/inlet_read.py): off unless VISTA_INLET_READ=1.
    if _inlet_read_enabled():
        try:
            _inlet_read = _inlet_prepass(page_artifacts, extractor, out_dir / "debug")
            _inlet_rows, _inlet_items = _inlet_bars(_inlet_read, job_id)
        except Exception as exc:  # noqa: BLE001 — never lose the job over the inlet read
            logger.warning("inlet rows not added (non-fatal): %s", exc)
            _inlet_read, _inlet_rows, _inlet_items = {}, [], []
        if _inlet_rows:
            all_bars = _hold_inlet_repeats(all_bars, _inlet_read)
        all_bars.extend(_inlet_rows)
        engine_review.extend(_inlet_items)

    # Count JSON errors from log file.
    # NOTE: bad_json.txt is written to out_dir/debug/ by the LLM extractor.
    # Do NOT read from CWD "out_bad_json.txt" — that file never exists.
    bad_json_path = os.path.join(out_dir, "debug", "bad_json.txt")
    try:
        with open(bad_json_path, "r") as f:
            json_error_count = f.read().count("=== JSON PARSE ERROR")
    except FileNotFoundError:
        json_error_count = 0

    _progress("cross_page", "Resolving cross-page references…", 82)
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
                page_maps=all_page_maps if all_page_maps else None,
            )
        except Exception as e:
            logger.warning("Cross-page resolver failed (non-fatal): %s", e)
    else:
        logger.info("Skipping cross-page resolver: no links or no page words available.")

    # ── Step 3b: Second-pass bar takeoff on resolved detail pages ──────────────
    # cross_page_resolver may have matched callouts (e.g., "SEE DETAIL 3/S-4")
    # to pages that were SKIPPED in the first pass because they lacked enough
    # rebar keywords — detail sheets often contain only a few words like
    # "DETAIL 1" and the actual rebar callouts.  We run extract_bar_takeoff
    # on those pages now so governing-detail rebar is never left on the table.
    if cross_links:
        gov_map = build_governing_detail_map(cross_links)
        # Derive unique target pages not already covered by first-pass processing
        detail_target_pages = {
            pg for pg in gov_map.values()
            if pg not in processed_pages
        }
        if detail_target_pages:
            artifact_by_page = {pa.page_number: pa for pa in page_artifacts}
            logger.info(
                "Step 3b: Running second-pass bar takeoff on %d resolved detail page(s): %s",
                len(detail_target_pages),
                sorted(detail_target_pages),
            )
            detail_bars_count = 0
            for target_pg in sorted(detail_target_pages):
                pa = artifact_by_page.get(target_pg)
                if pa is None:
                    logger.warning(
                        "Step 3b: No artifact found for detail target page %d — skipping.",
                        target_pg,
                    )
                    continue
                logger.info("Step 3b: Bar takeoff on detail page %d...", target_pg)
                detail_bars, _pm_d = extract_bar_takeoff(
                    structures=[],
                    page_number=pa.page_number,
                    words=pa.words,
                    page_width=pa.width,
                    page_height=pa.height,
                    page_img_path=pa.image_path,
                    job_id=job_id,
                    extractor=extractor,
                    use_llm_fallback=False,
                    schedule_review=schedule_review,
                    engine_review=engine_review,
                    pdf_path=pdf,
                )
                if _pm_d and pa.page_number not in all_page_maps:
                    all_page_maps[pa.page_number] = _pm_d
                if detail_bars:
                    detail_bars = _dedup_table_family_rows(detail_bars)
                    all_bars.extend(detail_bars)
                    detail_bars_count += len(detail_bars)
                    logger.info(
                        "Step 3b: Detail page %d yielded %d bar record(s).",
                        target_pg, len(detail_bars),
                    )
                else:
                    # A targeted detail page returning zero bars is suspicious —
                    # it may be blank, image-only, or the takeoff prompt failed to
                    # recognise the structure.  Warn so estimators can investigate.
                    logger.warning(
                        "Step 3b: Detail page %d was specifically resolved from a "
                        "cross-page callout but returned NO bars — page may be blank, "
                        "image-only, or incorrectly targeted.  Manual review recommended.",
                        target_pg,
                    )
            logger.info(
                "Step 3b: Second-pass complete — %d extra bar record(s) from %d detail page(s).",
                detail_bars_count, len(detail_target_pages),
            )
        else:
            logger.info("Step 3b: All resolved detail pages were already processed in first pass.")

    # Export final results once at the end (not per-page).
    _progress("calculating", "Running rebar calculations and exporting…", 90)
    logger.info(f"=== Pipeline Complete: {len(all_records)} structures, {len(all_links)} links, {len(all_bars)} bars, {len(cross_links)} cross-page links ===")
    # A cage withheld in one extraction pass must not get bars from another pass
    # (region crop vs whole-page recovery vs detail second pass).
    from .engine_review import reconcile_withheld_cages
    all_bars, engine_review = reconcile_withheld_cages(all_bars, engine_review)
    # Reviewer comments on the PDF (sticky notes) flag the rows they name; never applied.
    from .pdf_comments import flag_rows_named_by_comments
    flag_rows_named_by_comments(all_bars, _pdf_comments)
    # One final fabrication check for every row, cage or generic (src/fabrication_gate.py):
    # a row whose own reason tokens say its length is unsupported never leaves cut-ready,
    # whichever calculation path produced it.
    from .fabrication_gate import gate_records
    _gated = gate_records(all_bars)
    if _gated:
        logger.warning("fabrication gate withheld the cut length of %d row(s)", len(_gated))
        (out_dir / "fabrication_gate.json").write_text(json.dumps(_gated, indent=2, default=str), encoding="utf-8")
    export_all(all_records, out_dir, trial_tag=trial_tag, detail_links=all_links,
               bar_records=all_bars, schedule_review=schedule_review, engine_review=engine_review)
    if cage_investigations:
        # Additive artifact (docs/OUTPUT_CONTRACT.md): evidence, checks and questions per page.
        (out_dir / "cage_investigation.json").write_text(
            json.dumps(cage_investigations, indent=2, default=str), encoding="utf-8")

    # ── Correction-capture flywheel (additive, never fatal) ─────────────────
    # Log every predicted bar row to the central bank so estimator review
    # edits can be attached later. This is the intake valve for the
    # retrieval-few-shot / fine-tuning data asset (docs/ARCHITECTURE_TAKEOFF.md §3.2).
    try:
        from .correction_capture import TakeoffCaptureStore, bar_record_to_capture_row
        _cap = TakeoffCaptureStore()
        _cap_n = _cap.record_predictions(
            job_id,
            (bar_record_to_capture_row(b) for b in all_bars),
            source="extraction",
            context={"out_dir": str(out_dir), "pdf": str(pdf)},
        )
        logger.info("Correction capture: banked %d predicted row(s) -> %s", _cap_n, _cap.bank_path)
    except Exception as _cap_err:
        logger.warning("Correction capture failed (non-fatal): %s", _cap_err)

    _progress("done", "Outputs ready", 100)
    logger.info(f"Results exported to {out_dir}")

    # Write token usage summary for cost tracking (item 4)
    try:
        import json as _json
        _token_summary = {
            "total_tokens": extractor._tokens_used,
            "llm_calls": extractor._call_counter,
            "budget": extractor._token_budget,
            "per_call": extractor.token_usage_log,
        }
        _token_path = out_dir / "debug" / "token_usage.json"
        _token_path.parent.mkdir(parents=True, exist_ok=True)
        with open(_token_path, "w") as _f:
            _json.dump(_token_summary, _f, indent=2)
        logger.info("Token usage: %d tokens across %d calls", extractor._tokens_used, extractor._call_counter)
    except Exception as _te:
        logger.warning("Could not write token usage summary: %s", _te)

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
    detail_second_pass = len({
        pg for pg in (build_governing_detail_map(cross_links).values() if cross_links else [])
        if pg not in processed_pages
    }) if cross_links else 0
    print(f"Cross-page links:       {len(cross_links)} found, {cross_resolved} resolved")
    print(f"Detail second-pass:     {detail_second_pass} page(s) re-extracted for governing details")
    print(f"Fallback triggered:     {fallback_count} page(s)")
    print(f"JSON parse errors:      {json_error_count}")
    if trial_tag:
        print(f"Trial tag:              {trial_tag}")
    print("="*60 + "\n")
