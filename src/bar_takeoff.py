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
from typing import List, Dict, Any, Optional, Tuple
from pathlib import Path
import json
import logging
import os
import re
from PIL import Image

from .schema import BarRecord
from .coordinate_frames import (image_frame, bind_image, crop_image, load_frame,
                                page_frame, transform_payload, words_in_frame)
from .llm_claude import ClaudeExtractor
from .ingest import ocr_words_for_page
from .prompts_bar_takeoff import LEGEND_ROW_PROMPT, PAGE_MAP_PROMPT
from .bar_takeoff_strategy import PromptPlan, build_prompt_plan
from .rebar_calculator import generate_full_barlist
from .schedule_table_extractor import (
    enrich_extracted_data_with_pdfplumber,
    find_schedule_table_bbox,
    crop_and_upscale,
)
from .parametric_dispatcher import apply_parametric_solvers, SWITCHBOARD_PAD_REVIEW
from .engine_evidence import DRAWING_EVIDENCE_KEY, record_fields as engine_evidence_record_fields

logger = logging.getLogger(__name__)

# Two-pass extraction is enabled by default.
# Set VISTA_TWO_PASS=0 to disable (falls back to single-pass for speed/cost).
_TWO_PASS_ENABLED = str(os.environ.get("VISTA_TWO_PASS", "1")).strip() not in {"0", "false", "no"}

# ---------------------------------------------------------------------------
# Recall-gate and per-structure crop tuning constants
# ---------------------------------------------------------------------------
# max_tokens for the primary extraction call.  7000 gives headroom for dense
# detail sheets with 8+ structures; previously 4000 caused forced compression.
_EXTRACTION_MAX_TOKENS = 7000

# max_tokens for the targeted remediation pass (slightly lower — we only
# re-extract the missing structures, so less output is expected).
_REMEDIATION_MAX_TOKENS = 5000

# max_tokens for a single per-structure crop extraction call.
_PER_STRUCT_MAX_TOKENS = 3500

# Minimum number of structures with valid bboxes needed to trigger per-crop mode.
_PER_STRUCT_MIN_COUNT = 3

# Minimum bbox dimension (px) for a structure crop to be considered usable.
_PER_STRUCT_BBOX_MIN_PX = 150

# Padding (px) added around each structure crop so edge callouts are not clipped.
_PER_STRUCT_CROP_PAD = 40


def _build_page_context_block(page_map: Dict[str, Any]) -> str:
    """
    Format the Pass-1 page map JSON into a compact context block that gets
    prepended to the routed extraction prompt (built by
    bar_takeoff_strategy.build_prompt_plan from prompts_bar_takeoff_archetypes)
    for Pass 2.

    Goals:
    - Give the extraction pass concrete guidance about where dims and rebar live.
    - Surface cross-references (plan → detail) so the LLM doesn't miss them.
    - Flag special notations (TYP UNO, MIN dims, unusual formats).
    - Keep the block short enough not to dilute the main prompt.
    """
    if not page_map:
        return ""

    lines = ["=== PAGE ANALYSIS (pre-pass context — guide only; always scan full image for explicit counted rows / barlist tables not mentioned here) ==="]

    page_type = page_map.get("page_type", "unknown")
    lines.append(f"Page type: {page_type}")

    structures = page_map.get("structures") or []
    if structures:
        lines.append("Structures identified:")
        for s in structures:
            name = s.get("name", "unknown")
            dims_loc = s.get("dims_location") or "unknown"
            rebar_loc = s.get("rebar_location") or "unknown"
            detail = s.get("governing_detail")
            on_page = s.get("detail_on_page")
            line = f"  • {name}: dims at [{dims_loc}], rebar at [{rebar_loc}]"
            if detail:
                on_str = "FOUND ON THIS PAGE" if on_page else "on another sheet"
                line += f" — governed by Detail {detail} ({on_str})"
            lines.append(line)

    cross_refs = page_map.get("cross_refs") or []
    if cross_refs:
        lines.append("Cross-references to resolve:")
        for cr in cross_refs:
            lines.append(f"  ⚠ {cr}")

    detail_refs = page_map.get("detail_refs") or []
    if detail_refs:
        found = [d for d in detail_refs if d.get("found_on_page")]
        if found:
            lines.append("Detail references found on this page:")
            for d in found:
                marker = d.get("marker", "?")
                sheet = d.get("sheet")
                loc = d.get("location") or "unknown location"
                ref_str = f"{marker}/{sheet}" if sheet else marker
                lines.append(f"  • Detail {ref_str} — at {loc}")

    special = page_map.get("special_notations") or []
    if special:
        lines.append("Special notations:")
        for note in special:
            lines.append(f"  • {note}")

    summary = page_map.get("notes")
    if summary:
        lines.append(f"Summary: {summary}")

    lines.append("=== END PAGE ANALYSIS — extract rebar using the above context ===\n")
    return "\n".join(lines)


def extract_page_map(
    page_img: Image.Image,
    extractor: ClaudeExtractor,
    page_number: int,
) -> Dict[str, Any]:
    """
    Pass 1: Ask Claude to describe the drawing structure before extraction.

    Returns a lightweight JSON dict describing:
    - page_type, structures present, where dims/rebar live, detail refs, cross-refs.

    On any failure returns {} so Pass 2 proceeds without context (graceful degradation).
    """
    logger.info("Page %s: Pass 1 — building page map...", page_number)
    try:
        result = extractor._call(
            PAGE_MAP_PROMPT,
            page_img,
            max_tokens=900,
            context=f"page_map_page_{page_number}",
        )
        # _call returns a dict. The page map doesn't use a 'structures' key,
        # so it arrives as a generic dict via _try_extract_first_json_object Pass 3.
        if isinstance(result, dict) and (result.get("page_type") or result.get("structures")):
            logger.info(
                "Page %s: page map OK — type=%s, %d structures, %d cross-refs",
                page_number,
                result.get("page_type", "?"),
                len(result.get("structures") or []),
                len(result.get("cross_refs") or []),
            )
            return result
        logger.warning("Page %s: page map returned unexpected shape, skipping.", page_number)
        return {}
    except Exception as e:
        logger.warning("Page %s: page map failed (%s), continuing without context.", page_number, e)
        return {}


def _build_takeoff_prompt(
    *,
    page_map: Optional[Dict[str, Any]],
    ocr_lines: Optional[List[str]] = None,
    structure_focus: Optional[Dict[str, Any]] = None,
    missing_names: Optional[List[str]] = None,
) -> Tuple[PromptPlan, str]:
    """
    Build the routed extraction prompt for this page/crop.

    The prompt itself comes from the archetype planner; page-map context is
    prepended here so extraction still sees concrete page-local routing cues.
    """
    plan = build_prompt_plan(
        page_map=page_map,
        ocr_lines=ocr_lines,
        structure_focus=structure_focus,
        missing_names=missing_names,
    )
    context_block = _build_page_context_block(page_map) if page_map else ""
    prompt = f"{context_block}\n\n{plan.prompt}" if context_block else plan.prompt
    return plan, prompt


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
    #
    # Guard: if the element_type is a known structural type, the schedule token
    # is a descriptor in the label ("…with rebar schedule"), NOT the structure itself.
    # Only drop when element_type is non-structural or blank.
    _STRUCTURAL_ELEMENT_TYPES = {
        "slab", "slab_on_grade", "foundation", "footing", "wall", "retaining_wall",
        "headwall", "wingwall", "endwall", "beam", "grade_beam", "column",
        "concrete_pad", "box_culvert", "drainage_inlet", "manhole", "vault",
        "collar", "cage", "pile_cap", "pedestal", "pilaster", "apron",
        "pipe_encasement", "equipment_pad", "landing",
    }
    schedule_tokens = [
        "BAR LIST", "BAR SCHEDULE", "REBAR SCHEDULE", "BENDING SCHEDULE",
        "BBS", "BEND SCHEDULE", "SCHEDULE TABLE",
    ]
    if element_type not in _STRUCTURAL_ELEMENT_TYPES:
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
    page_number: int,
    page_map: Optional[Dict[str, Any]] = None,
    ocr_lines: Optional[List[str]] = None,
    structure_focus: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Pass 2: Use Claude Vision to extract all rebar information from a structural drawing.

    When `page_map` is provided (from Pass 1), the page analysis context is prepended
    to the prompt so the LLM knows where dims/rebar live and which cross-references
    to resolve before it starts extracting.

    Args:
        page_img: PIL Image of the page
        extractor: Claude extractor instance
        page_number: Page number for context
        page_map: Optional Pass-1 page map dict for context injection

    Returns:
        Dict with extracted structure and rebar data
    """
    logger.info(f"Page {page_number}: Pass 2 — extracting rebar data with Claude Vision...")

    plan, prompt = _build_takeoff_prompt(
        page_map=page_map,
        ocr_lines=ocr_lines,
        structure_focus=structure_focus,
    )
    logger.info(
        "Page %s: routed extraction plan page_class=%s archetypes=%s memory_hits=%d prompt_version=%s",
        page_number,
        plan.page_class,
        ",".join(plan.archetypes),
        plan.retrieval_hits,
        plan.prompt_version,
    )

    try:
        result = extractor._call(
            prompt,
            page_img,
            max_tokens=_EXTRACTION_MAX_TOKENS,
            context=f"bar_takeoff_page_{page_number}"
        )
        n_structs = len(result.get('structures', []))
        had_context = bool(page_map)
        # Surface truncation so the recall gate can act on it downstream.
        was_truncated = getattr(extractor, "_last_stop_reason", None) == "max_tokens"
        if was_truncated:
            result["_truncated"] = True
        logger.info(
            "Page %s: Extracted %d structure(s) with rebar data (page_map_context=%s, truncated=%s)",
            page_number, n_structs, had_context, was_truncated,
        )
        return result
    except json.JSONDecodeError as e:
        logger.error(f"Page {page_number}: JSON decode error in rebar extraction: {e}")
        return {"structures": []}
    except Exception as e:
        logger.error(f"Page {page_number}: Error in rebar extraction: {e}")
        return {"structures": []}


def _parse_row_bbox(raw) -> Optional[Tuple[int, int, int, int]]:
    """Parse the LLM-returned row_bbox into an (x, y, w, h) pixel tuple, or None."""
    if raw is None:
        return None
    try:
        if isinstance(raw, (list, tuple)) and len(raw) == 4:
            vals = [float(v) for v in raw]
            if all(v >= 0 for v in vals) and vals[2] > 0 and vals[3] > 0:
                return (int(vals[0]), int(vals[1]), int(vals[2]), int(vals[3]))
        return None
    except Exception:
        return None


def _obj_get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _slug_text(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _normalize_mark_list(raw_marks: Any) -> List[str]:
    if raw_marks is None:
        return []
    if isinstance(raw_marks, (str, int, float)):
        values = [raw_marks]
    else:
        values = list(raw_marks)

    out: List[str] = []
    seen: set[str] = set()
    for raw in values:
        mark = str(raw or "").strip().upper()
        if not mark:
            continue
        if re.fullmatch(r"[A-Z]?\d{1,4}", mark) and mark not in seen:
            seen.add(mark)
            out.append(mark)
    return out


def _marks_from_text(text: str) -> List[str]:
    """Extract bar mark tokens from free text.

    Patterns matched (in priority order):
    1. Explicit prefix forms: "MK 400", "MARK: 400", "MK-401", "MK#400"
    2. Concatenated prefix: "MK400", "MARK401" (no separator)

    Conservative by design — bare numbers are NOT matched here to avoid
    confusing quantities, dimensions, or row IDs with mark numbers.
    For broader extraction (schedule rows) the caller should use
    rebar_calculator._extract_marks_from_text which has more context.
    """
    found: List[str] = []
    # Pattern 1: MK or MARK followed by optional separator then alphanumeric mark
    for raw in re.findall(
        r"\b(?:MK|MARK)\s*(?:NO\.?\s*)?[:#\-]?\s*([A-Z]{0,2}\d{1,4}[A-Z]?)\b",
        str(text or ""),
        re.IGNORECASE,
    ):
        mark = str(raw).strip().upper()
        if re.fullmatch(r"[A-Z]{0,2}\d{1,4}[A-Z]?", mark):
            found.append(mark)
    return _normalize_mark_list(found)


def _normalize_spacing_text(raw: Any) -> Optional[str]:
    text = str(raw or "").strip()
    if not text:
        return None
    compact = text.lower().replace(" ", "")
    match = re.search(r"(\d+(?:\.\d+)?)", compact)
    if not match:
        return text
    num = match.group(1).rstrip("0").rstrip(".")
    if not num:
        num = match.group(1)
    if "ft" in compact:
        return f"{num}ft"
    return f"{num}in"


def _score_candidate_line(line: str) -> int:
    low = line.lower()
    score = 0
    keywords = (
        "mk", "mark", "bars", "vert", "horz", "wall", "footing", "foundation",
        "top of wall", "bottom mat", "standee", "spreader", "opening", "hoop",
        "top and bottom", "transv", "long", "collar",
        # Structure-identity tokens: title lines naming the structure or the
        # governing standard plan are critical for prompt routing (classify_page
        # raw-text fallback) even when they contain no bar callout.
        "headwall", "wingwall", "endwall", "d89",
    )
    if re.search(r"\b\d+\s*#\d{1,2}\b", line):
        score += 4
    if re.search(r"\b(?:mk|mark)\s*[a-z]?\d{1,4}\b", low):
        score += 3
    if re.search(r"['\"]?[a-z]['\"]?\s*bars?", low):
        score += 3
    if any(token in low for token in keywords):
        score += 2
    if "#" in line:
        score += 1
    return score


def _dedupe_candidate_lines(lines: List[str], limit: int = 18) -> List[str]:
    out: List[str] = []
    seen: set[str] = set()
    for line in lines:
        norm = _slug_text(line)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append(line)
        if len(out) >= limit:
            break
    return out


def _group_candidate_rows(rows: List[Dict[str, Any]], y_tol: float = 14.0) -> List[List[Dict[str, Any]]]:
    grouped: List[List[Dict[str, Any]]] = []
    for row in sorted(rows, key=lambda w: (w["y0"], w["x0"])):
        if not grouped:
            grouped.append([row])
            continue
        last_group = grouped[-1]
        avg_y = float(sum(float(item["y0"]) for item in last_group)) / max(1, len(last_group))
        if abs(float(row["y0"]) - avg_y) <= y_tol:
            last_group.append(row)
        else:
            grouped.append([row])
    return grouped


def _collect_candidate_word_lines(words: List[Dict[str, Any]], limit: int = 18) -> List[str]:
    rows = []
    for w in words or []:
        text = str(w.get("text") or "").strip()
        bbox = w.get("bbox") or [0, 0, 0, 0]
        if not text or len(bbox) != 4:
            continue
        rows.append(
            {
                "text": text,
                "x0": float(bbox[0]),
                "y0": float(bbox[1]),
            }
        )
    if not rows:
        return []

    scored: List[Tuple[int, str]] = []
    for group in _group_candidate_rows(rows, y_tol=18.0):
        line = " ".join(item["text"] for item in sorted(group, key=lambda w: w["x0"])).strip()
        if not line:
            continue
        score = _score_candidate_line(line)
        if score > 0:
            scored.append((score, line))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return _dedupe_candidate_lines([line for _, line in scored], limit=limit)


def _normalize_dimension_text(raw: Any) -> Optional[str]:
    text = str(raw or "").strip()
    if not text:
        return None
    return (
        text.replace("’", "'")
        .replace("“", '"')
        .replace("”", '"')
        .replace("–", "-")
        .replace("—", "-")
    )


def _normalize_location_text(raw: Any) -> Optional[str]:
    text = _slug_text(raw)
    if not text:
        return None
    if re.fullmatch(r"[a-z]\s+bars?", text):
        return None
    if "top of wall" in text:
        return "top of wall"
    if "bottom mat" in text:
        return "bottom mat"
    if "wall spreader" in text:
        return "wall spreaders"
    if "standee" in text:
        return "standees"
    if "pipe opening" in text:
        return "pipe opening bars"
    if "d bars" in text and "invert" in text:
        return "d-bars top invert"
    if "foundation hor" in text:
        return "foundation horizontal"
    if "wall hor" in text or "wall horizontal" in text:
        return "wall horizontal"
    if "footing trans" in text:
        return "footing transverse"
    if "footing long" in text:
        return "footing longitudinal"
    if "hoop" in text or "ring" in text:
        return "hoops"
    # C-bars are bent verticals — distinct from plain wall verts. Must be checked
    # BEFORE the generic vert branch so they never collapse into "wall vertical".
    if "c bars" in text or "c-bars" in text:
        return "wall vertical c-bars"
    if (
        "wall vertical" in text
        or "vertical wall" in text
        or re.search(r"\bverts?\b", text)
    ):
        return "wall vertical"
    return text


def _infer_spacing_direction(location: Any, existing: Optional[Dict[str, Any]] = None) -> Optional[str]:
    if existing and existing.get("spacing_direction"):
        return str(existing.get("spacing_direction") or "").strip().lower()
    loc = _normalize_location_text(location) or ""
    if not loc:
        return None
    if "transverse" in loc:
        return "transverse"
    if "longitudinal" in loc:
        return "longitudinal"
    if any(
        token in loc
        for token in (
            "wall vertical",
            "wall horizontal",
            "top of wall",
            "bottom mat",
            "foundation horizontal",
            "pipe opening bars",
            "wall spreaders",
            "standees",
            "d-bars top invert",
            "hoops",
        )
    ):
        return "vertical"
    return None


def _build_legend_merge_key(callout: Dict[str, Any]) -> Tuple[Any, ...]:
    # spacing_direction is intentionally excluded: bar_takeoff often returns null while
    # legend recovery returns "vertical"/"horizontal". A null vs. non-null direction
    # mismatch should not create duplicate rows for the same physical bar family.
    return (
        str(callout.get("bar_type") or "").strip().lower(),
        str(callout.get("bar_size") or "").strip().upper(),
        int(callout.get("quantity") or 0),
        _normalize_location_text(callout.get("location")) or "",
        tuple(_normalize_mark_list(callout.get("bar_marks"))),
    )


def _build_legend_family_key(callout: Dict[str, Any]) -> Tuple[Any, ...]:
    marks = tuple(_normalize_mark_list(callout.get("bar_marks")))
    # spacing_direction excluded here for the same reason as _build_legend_merge_key.
    return (
        str(callout.get("bar_type") or "").strip().lower(),
        str(callout.get("bar_size") or "").strip().upper(),
        _normalize_location_text(callout.get("location")) or "",
        marks if marks else ("__unmarked__",),
    )


def _source_priority(source_kind: Any) -> int:
    source = str(source_kind or "").strip().lower()
    priorities = {
        "legend_crop_vision": 50,
        "legend_row_recovery": 40,
        "upstream_structure": 30,
        "full_page_vision": 20,
        "primary_extraction": 10,
        "unknown": 0,
    }
    return priorities.get(source, priorities["unknown"])


def _stringify_conflict_value(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        items = [str(v).strip() for v in value if str(v).strip()]
        return ",".join(items) or None
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True)
    text = str(value).strip()
    return text or None


def _build_source_evidence_entry(
    callout: Dict[str, Any],
    *,
    source_kind: str,
    chosen: bool = False,
) -> Optional[Dict[str, Any]]:
    text = str(callout.get("evidence_text") or callout.get("notes") or "").strip()
    row_bbox = _parse_row_bbox(callout.get("row_bbox"))
    if not text and not row_bbox:
        return None
    return {
        "source_kind": source_kind or "unknown",
        "source_name": None,
        "text": text or None,
        "bbox_xywh": row_bbox,
        "chosen": chosen,
    }


def _dedupe_source_evidence(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    deduped: List[Dict[str, Any]] = []
    seen: set[Tuple[Any, ...]] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        key = (
            str(entry.get("source_kind") or "").strip().lower(),
            str(entry.get("text") or "").strip(),
            tuple(entry.get("bbox_xywh") or []) if isinstance(entry.get("bbox_xywh"), (list, tuple)) else (),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(dict(entry))
    return deduped


def _ensure_callout_audit_fields(
    callout: Dict[str, Any],
    default_source: str = "primary_extraction",
) -> Dict[str, Any]:
    out = dict(callout)
    resolved_from_source = str(out.get("resolved_from_source") or default_source or "unknown").strip().lower()
    out["resolved_from_source"] = resolved_from_source or "unknown"

    source_evidence: List[Dict[str, Any]] = []
    for entry in out.get("source_evidence") or []:
        if isinstance(entry, dict):
            source_evidence.append(dict(entry))
    if not source_evidence:
        seeded = _build_source_evidence_entry(out, source_kind=out["resolved_from_source"], chosen=True)
        if seeded:
            source_evidence.append(seeded)
    out["source_evidence"] = _dedupe_source_evidence(source_evidence)

    conflicts: List[Dict[str, Any]] = []
    for conflict in out.get("conflicts") or []:
        if isinstance(conflict, dict):
            conflicts.append(dict(conflict))
    out["conflicts"] = conflicts
    return out


SOURCE_DETAILS_UNSUPPORTED = "unsupported_source_details_type"


def _normalize_source_details(value: Any) -> Tuple[Optional[str], Optional[str]]:
    """
    Model-supplied ``source_details`` -> (text for BarRecord, review token or None).

    ``BarRecord.source_details`` is a string, but the prompt shows the field as
    ``null`` with no type, so a model may return a list of view references
    (Opus 5.5 did on G06). Strings and None pass through unchanged; a list of
    strings becomes one readable "a; b" string with every reference kept in
    order. Anything else (dicts, numbers, mixed lists) is kept verbatim as JSON
    and flagged for review, so evidence is never silently dropped.
    """
    if value is None or isinstance(value, str):
        return value, None
    if isinstance(value, (list, tuple)):
        parts: List[str] = []
        unsupported = False
        for item in value:
            if item is None:
                continue
            if isinstance(item, str):
                if item.strip():
                    parts.append(item.strip())
            else:
                unsupported = True
                parts.append(json.dumps(item, sort_keys=True, default=str))
        return ("; ".join(parts) or None), (SOURCE_DETAILS_UNSUPPORTED if unsupported else None)
    return json.dumps(value, sort_keys=True, default=str), SOURCE_DETAILS_UNSUPPORTED


def _append_reason_token(reason_text: Optional[str], token: str) -> str:
    tokens = [tok.strip() for tok in str(reason_text or "").split() if tok.strip()]
    if token not in tokens:
        tokens.append(token)
    return " ".join(tokens)


def _append_conflict(
    callout: Dict[str, Any],
    *,
    field: str,
    existing_value: Any,
    candidate_value: Any,
    chosen_value: Any,
    chosen_source: str,
    reason: str,
) -> None:
    existing_str = _stringify_conflict_value(existing_value)
    candidate_str = _stringify_conflict_value(candidate_value)
    chosen_str = _stringify_conflict_value(chosen_value)
    if existing_str is None or candidate_str is None or existing_str == candidate_str:
        return
    conflicts = [dict(conflict) for conflict in (callout.get("conflicts") or []) if isinstance(conflict, dict)]
    signature = (field, existing_str, candidate_str, chosen_str, chosen_source)
    existing_signatures = {
        (
            str(conflict.get("field") or ""),
            str(conflict.get("existing_value") or ""),
            str(conflict.get("candidate_value") or ""),
            str(conflict.get("chosen_value") or ""),
            str(conflict.get("chosen_source") or ""),
        )
        for conflict in conflicts
    }
    if signature not in existing_signatures:
        conflicts.append(
            {
                "field": field,
                "existing_value": existing_str,
                "candidate_value": candidate_str,
                "chosen_value": chosen_str,
                "chosen_source": chosen_source,
                "reason": reason,
            }
        )
    callout["conflicts"] = conflicts


def _merge_callout_with_candidate(
    existing: Dict[str, Any],
    candidate: Dict[str, Any],
) -> Tuple[Dict[str, Any], bool, bool]:
    merged = _ensure_callout_audit_fields(existing)
    candidate = _ensure_callout_audit_fields(candidate, default_source=str(candidate.get("resolved_from_source") or "legend_row_recovery"))

    changed = False
    had_conflict = False

    merged["source_evidence"] = _dedupe_source_evidence(
        list(merged.get("source_evidence") or []) + list(candidate.get("source_evidence") or [])
    )

    existing_source = str(merged.get("resolved_from_source") or "primary_extraction")
    candidate_source = str(candidate.get("resolved_from_source") or "legend_row_recovery")

    if not merged.get("evidence_text") and candidate.get("evidence_text"):
        merged["evidence_text"] = candidate.get("evidence_text")
        changed = True
    if not merged.get("notes") and candidate.get("notes"):
        merged["notes"] = candidate.get("notes")
        changed = True
    if not merged.get("row_bbox") and candidate.get("row_bbox"):
        merged["row_bbox"] = candidate.get("row_bbox")
        changed = True

    field_names = ("quantity", "spacing", "dim_b", "cut_length_raw", "cut_length_final", "bar_marks")
    for field in field_names:
        existing_value = merged.get(field)
        candidate_value = candidate.get(field)
        existing_norm = _stringify_conflict_value(
            _normalize_mark_list(existing_value) if field == "bar_marks" else existing_value
        )
        candidate_norm = _stringify_conflict_value(
            _normalize_mark_list(candidate_value) if field == "bar_marks" else candidate_value
        )

        if existing_norm is None and candidate_norm is not None:
            merged[field] = _normalize_mark_list(candidate_value) if field == "bar_marks" else candidate_value
            if _source_priority(candidate_source) >= _source_priority(existing_source):
                merged["resolved_from_source"] = candidate_source
                existing_source = candidate_source
                if candidate.get("evidence_text"):
                    merged["evidence_text"] = candidate.get("evidence_text")
                if candidate.get("notes"):
                    merged["notes"] = candidate.get("notes")
            changed = True
            continue

        if existing_norm is None or candidate_norm is None or existing_norm == candidate_norm:
            continue

        had_conflict = True
        use_candidate = _source_priority(candidate_source) > _source_priority(existing_source)
        chosen_source = candidate_source if use_candidate else existing_source
        chosen_value = candidate_value if use_candidate else existing_value
        if use_candidate:
            merged[field] = _normalize_mark_list(candidate_value) if field == "bar_marks" else candidate_value
            merged["resolved_from_source"] = candidate_source
            existing_source = candidate_source
            if candidate.get("evidence_text"):
                merged["evidence_text"] = candidate.get("evidence_text")
            if candidate.get("notes"):
                merged["notes"] = candidate.get("notes")
            changed = True

        _append_conflict(
            merged,
            field=field,
            existing_value=existing_value,
            candidate_value=candidate_value,
            chosen_value=chosen_value,
            chosen_source=chosen_source,
            reason="same-family callouts disagreed; preserved both sources and kept the higher-priority evidence",
        )

    if had_conflict:
        merged["needs_review"] = True
        merged["needs_review_reason"] = _append_reason_token(
            merged.get("needs_review_reason"),
            "source_conflict",
        )

    # A printed callout that absorbed anything from a handwritten one is no
    # longer purely printed: it must not leave here labelled PRINTED.
    cand_src = str(candidate.get("evidence_source") or "").strip().upper()
    if changed and cand_src in ("MARKUP", "MIXED"):
        if str(merged.get("evidence_source") or "").strip().upper() != "MARKUP":
            merged["evidence_source"] = "MIXED"

    return merged, changed, had_conflict


def _extract_keyed_bar_specs(page_map: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    if not page_map:
        return {}

    texts = []
    texts.extend(page_map.get("cross_refs") or [])
    texts.extend(page_map.get("special_notations") or [])
    if page_map.get("notes"):
        texts.append(page_map["notes"])

    specs: Dict[str, Dict[str, Any]] = {}
    for raw in texts:
        text = str(raw or "")
        for fam, size, spacing in re.findall(
            r"['\"]?([A-Z])['\"]?\s*BARS?\s*#?(\d{1,2})\s*@\s*(\d+(?:\.\d+)?)",
            text,
            re.IGNORECASE,
        ):
            spec = specs.setdefault(fam.upper(), {})
            spec["bar_size"] = f"#{size}"
            spec["spacing"] = _normalize_spacing_text(spacing)
        for mark, fam in re.findall(
            r"\bMK\s*([A-Z]?\d{1,4})\b[^A-Z0-9\"']*['\"]?([A-Z])['\"]?\s*BARS?",
            text,
            re.IGNORECASE,
        ):
            spec = specs.setdefault(fam.upper(), {})
            spec["bar_marks"] = _normalize_mark_list((spec.get("bar_marks") or []) + [mark])
        for fam, mark in re.findall(
            r"['\"]?([A-Z])['\"]?\s*BARS?[^A-Z0-9]*\bMK\s*([A-Z]?\d{1,4})\b",
            text,
            re.IGNORECASE,
        ):
            spec = specs.setdefault(fam.upper(), {})
            spec["bar_marks"] = _normalize_mark_list((spec.get("bar_marks") or []) + [mark])
    return specs


def _collect_candidate_ocr_lines(page_img_path: Path, limit: int = 18) -> List[str]:
    try:
        words = ocr_words_for_page(page_img_path)
    except Exception as exc:
        logger.debug("Legend OCR hints unavailable for %s: %s", page_img_path, exc)
        return []

    if not words:
        return []

    rows = sorted(
        (
            {
                "text": str(w.get("text") or "").strip(),
                "x0": float((w.get("bbox") or [0, 0, 0, 0])[0]),
                "y0": float((w.get("bbox") or [0, 0, 0, 0])[1]),
            }
            for w in words
            if str(w.get("text") or "").strip()
        ),
        key=lambda w: (w["y0"], w["x0"]),
    )

    scored: List[Tuple[int, str]] = []
    for group in _group_candidate_rows(rows, y_tol=14.0):
        line = " ".join(item["text"] for item in sorted(group, key=lambda w: w["x0"])).strip()
        if not line:
            continue
        score = _score_candidate_line(line)
        if score > 0:
            scored.append((score, line))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return _dedupe_candidate_lines([line for _, line in scored], limit=limit)


def _build_legend_focus_boxes(
    page_map: Optional[Dict[str, Any]],
    image_size: Tuple[int, int],
) -> List[Tuple[str, Tuple[int, int, int, int]]]:
    W, H = image_size
    texts: List[str] = []
    if page_map:
        texts.append(str(page_map.get("page_type") or ""))
        texts.extend(str(item or "") for item in (page_map.get("cross_refs") or []))
        texts.extend(str(item or "") for item in (page_map.get("special_notations") or []))
        texts.append(str(page_map.get("notes") or ""))
        for struct in page_map.get("structures") or []:
            texts.extend(str(struct.get(key) or "") for key in ("name", "dims_location", "rebar_location"))
    joined = " ".join(texts).upper()
    is_headwall = any(token in joined for token in ("HEADWALL", "WINGWALL", "ENDWALL"))
    is_collar = "COLLAR" in joined

    raw_boxes: List[Tuple[str, Tuple[int, int, int, int]]] = []
    if is_headwall:
        raw_boxes.extend(
            [
                ("left_legend", (0, int(H * 0.08), int(W * 0.42), int(H * 0.97))),
                ("left_rows", (0, int(H * 0.28), int(W * 0.55), int(H * 0.90))),
                ("upper_right_table", (int(W * 0.55), 0, W, int(H * 0.45))),
            ]
        )
    if is_collar:
        page_structs = sorted(
            (page_map or {}).get("structures") or [],
            key=lambda s: float((s.get("bbox") or [0, 0, 0, 0])[0]),
        )
        for idx, struct in enumerate(page_structs[:2]):
            bbox = struct.get("bbox") or []
            if len(bbox) != 4:
                continue
            try:
                bx, by, bw, bh = [int(float(v)) for v in bbox]
            except Exception:
                continue
            pad_x = max(30, int(bw * 0.15))
            pad_y = max(30, int(bh * 0.18))
            raw_boxes.append(
                (
                    f"structure_{idx}",
                    (bx - pad_x, by - pad_y, bx + bw + pad_x, by + bh + pad_y),
                )
            )
        raw_boxes.extend(
            [
                ("left_section", (0, int(H * 0.15), int(W * 0.60), int(H * 0.88))),
                ("right_detail", (int(W * 0.45), 0, W, int(H * 0.78))),
            ]
        )

    seen: set[Tuple[int, int, int, int]] = set()
    out: List[Tuple[str, Tuple[int, int, int, int]]] = []
    for label, (x1, y1, x2, y2) in raw_boxes:
        cx1 = max(0, min(W, int(x1)))
        cy1 = max(0, min(H, int(y1)))
        cx2 = max(0, min(W, int(x2)))
        cy2 = max(0, min(H, int(y2)))
        if cx2 - cx1 < 120 or cy2 - cy1 < 120:
            continue
        key = (cx1, cy1, cx2, cy2)
        if key in seen:
            continue
        seen.add(key)
        out.append((label, key))
    return out


def _ocr_words_for_crop(crop: Image.Image) -> List[Dict[str, Any]]:
    try:
        import pytesseract
        import cv2
        import numpy as np
    except Exception:
        return []

    try:
        arr = np.array(crop.convert("RGB"))
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        gray = cv2.bilateralFilter(gray, 5, 50, 50)
        _, th = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        data = pytesseract.image_to_data(th, output_type=pytesseract.Output.DICT, config="--psm 6")
    except Exception:
        return []

    words: List[Dict[str, Any]] = []
    n = len(data.get("text", []))
    for i in range(n):
        txt = str(data["text"][i] or "").strip()
        if not txt:
            continue
        conf = float(data["conf"][i]) if str(data["conf"][i]).strip() != "-1" else 0.0
        if conf < 10:
            continue
        x = float(data["left"][i])
        y = float(data["top"][i])
        w = float(data["width"][i])
        h = float(data["height"][i])
        words.append(
            {
                "text": txt,
                "bbox": [x, y, x + w, y + h],
                "source": "ocr_crop",
                "conf": max(0.0, min(1.0, conf / 100.0)),
            }
        )
    return words


def _collect_candidate_crop_ocr_lines(
    page_img: Image.Image,
    page_map: Optional[Dict[str, Any]],
    limit: int = 18,
) -> List[str]:
    lines: List[str] = []
    for _, box in _build_legend_focus_boxes(page_map, page_img.size):
        crop = page_img.crop(box)
        crop_words = _ocr_words_for_crop(crop)
        lines.extend(_collect_candidate_word_lines(crop_words, limit=8))
    return _dedupe_candidate_lines(lines, limit=limit)


def _is_legend_row_candidate(
    extracted_data: Dict[str, Any],
    page_map: Optional[Dict[str, Any]],
    upstream_structures: List[Any],
) -> bool:
    texts: List[str] = []
    if page_map:
        texts.append(str(page_map.get("page_type") or ""))
        texts.extend(str(item or "") for item in (page_map.get("cross_refs") or []))
        texts.extend(str(item or "") for item in (page_map.get("special_notations") or []))
        texts.append(str(page_map.get("notes") or ""))

    for struct in extracted_data.get("structures") or []:
        texts.extend(
            str(struct.get(key) or "")
            for key in ("structure_label", "structure_ref", "element_type")
        )
        for callout in struct.get("rebar_callouts") or []:
            texts.extend(
                str(callout.get(key) or "")
                for key in ("location", "evidence_text", "notes")
            )

    for struct in upstream_structures or []:
        texts.extend(
            str(_obj_get(struct, key) or "")
            for key in ("element_label", "location_ref", "evidence_text", "element_type")
        )

    joined = " ".join(texts).upper()
    detail_hit = any(token in joined for token in ("HEADWALL", "WINGWALL", "ENDWALL", "COLLAR"))
    legend_hit = any(
        token in joined
        for token in (" MK ", " MARK ", " BARS ", " VERT", " HORZ", " STANDEE", " SPREADER", " HOOP")
    )
    keyed_hit = bool(re.search(r"['\"]?[A-Z]['\"]?\s*BARS?\s*#?\d", joined))
    return keyed_hit or (detail_hit and legend_hit)


def _match_structure_index(
    extracted_data: Dict[str, Any],
    label_hint: Any = None,
    ref_hint: Any = None,
    fallback_text: Any = None,
) -> Optional[int]:
    structures = extracted_data.get("structures") or []
    if not structures:
        return None
    if len(structures) == 1:
        return 0

    label_slug = _slug_text(label_hint)
    ref_slug = _slug_text(ref_hint)
    fallback_slug = _slug_text(fallback_text)

    # Hints match whole words only. As substrings, ref "B" matched the "b" of "ground box" and
    # the "1" of "NOTE 1" matched "Item 1", filing a pier's ties under a ground box.
    def has_phrase(words: str, phrase: str) -> bool:
        return f" {phrase} " in f" {words} "

    fallback_tokens = [tok for tok in fallback_slug.split() if len(tok) >= 3]

    best_idx: Optional[int] = None
    best_score = 0
    for idx, struct in enumerate(structures):
        struct_text = _slug_text(
            " ".join(
                str(struct.get(key) or "")
                for key in ("structure_label", "structure_ref", "element_type")
            )
        )
        struct_words = set(struct_text.split())
        score = 0
        if label_slug and has_phrase(struct_text, label_slug):
            score += 8
        if ref_slug and has_phrase(struct_text, ref_slug):
            score += 6
        if any(tok in struct_words for tok in fallback_tokens):
            score += 1
        if score > best_score:
            best_idx = idx
            best_score = score
    if best_idx is not None and best_score > 0:
        return best_idx
    return 0


def _parse_counted_legend_segments(text: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if not text:
        return rows

    segments = [seg.strip() for seg in re.split(r"[,\n;]+", text) if seg.strip()]
    for seg in segments:
        match = re.search(
            r"\b(?P<qty>\d{1,4})\s*#(?P<size>\d{1,2})"
            r"(?:\s*@\s*(?P<spacing>\d+(?:\.\d+)?)\s*(?:OC|O/C|IN|\"|'))?"
            r"(?:\s*\((?P<dim>[^)]+)\))?"
            r"(?P<tail>.*)$",
            seg,
            re.IGNORECASE,
        )
        if not match:
            continue
        family_match = re.search(r"['\"]?([A-Z])['\"]?\s*BARS?", seg, re.IGNORECASE)
        tail = re.sub(r"\([^)]*\)", "", match.group("tail") or "").strip()
        dim_text = match.group("dim")
        if not dim_text:
            paren_match = re.search(r"\(([^)]+)\)", seg)
            if paren_match:
                dim_text = paren_match.group(1)
        rows.append(
            {
                "bar_size": f"#{match.group('size')}",
                "quantity": int(match.group("qty")),
                "spacing": _normalize_spacing_text(match.group("spacing")),
                "location": _normalize_location_text(tail),
                "bar_marks": _marks_from_text(seg),
                "family_letter": family_match.group(1).upper() if family_match else None,
                "dim_b": _normalize_dimension_text(dim_text),
                "evidence_text": seg,
            }
        )
    return rows


def _best_matching_existing_callout(
    structure: Dict[str, Any],
    raw_row: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    best: Optional[Dict[str, Any]] = None
    best_score = 0
    want_loc = _normalize_location_text(raw_row.get("location"))
    want_size = str(raw_row.get("bar_size") or "").strip().upper()
    want_spacing = _normalize_spacing_text(raw_row.get("spacing"))
    want_qty = int(raw_row.get("quantity") or 0)
    want_marks = _normalize_mark_list(raw_row.get("bar_marks"))
    want_family = str(raw_row.get("family_letter") or "").strip().upper()

    for callout in structure.get("rebar_callouts") or []:
        score = 0
        evidence = str(callout.get("evidence_text") or "")
        existing_marks = _normalize_mark_list(callout.get("bar_marks"))
        if want_family and re.search(rf"['\"]?{re.escape(want_family)}['\"]?\s*BARS?", evidence, re.IGNORECASE):
            score += 8
        if want_loc and _normalize_location_text(callout.get("location")) == want_loc:
            score += 7
        if want_size and str(callout.get("bar_size") or "").strip().upper() == want_size:
            score += 4
        if want_qty and int(callout.get("quantity") or 0) == want_qty:
            score += 4
        if want_spacing and _normalize_spacing_text(callout.get("spacing")) == want_spacing:
            score += 2
        if want_marks and any(mark in existing_marks or mark in evidence.upper() for mark in want_marks):
            score += 3
        if score > best_score:
            best = callout
            best_score = score
    return best


def _synthesize_family_rows(
    evidence_text: str,
    label_hint: Any,
    ref_hint: Any,
    direct_rows: List[Dict[str, Any]],
    family_specs: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if not evidence_text:
        return rows

    family_refs = re.findall(
        r"\bMK\s*([A-Z]?\d{1,4})\b[^A-Z0-9\"']*['\"]?([A-Z])['\"]?\s*BARS?",
        evidence_text,
        re.IGNORECASE,
    )
    vertical_seed = next(
        (
            row
            for row in direct_rows
            if _normalize_location_text(row.get("location")) == "wall vertical"
        ),
        None,
    )

    for mark, family_letter in family_refs:
        family_key = family_letter.upper()
        spec = family_specs.get(family_key) or {}
        quantity = int((vertical_seed or {}).get("quantity") or 0)
        if quantity <= 0:
            continue
        dim_b = (vertical_seed or {}).get("dim_b")
        rows.append(
            {
                "structure_label_hint": label_hint,
                "structure_ref_hint": ref_hint,
                "bar_size": spec.get("bar_size"),
                "quantity": quantity,
                "spacing": spec.get("spacing"),
                "spacing_direction": "vertical",
                "location": "wall vertical",
                "bar_type": "fixed_qty",
                "bar_marks": _normalize_mark_list((spec.get("bar_marks") or []) + [mark]),
                "dim_b": dim_b,
                "notes": "keyed family synthesized from mark + counted vertical row",
                "evidence_text": f'MK {mark} "{family_key}" BARS',
                "row_bbox": None,
                "family_letter": family_key,
            }
        )
    return rows


def _recover_legend_rows_from_upstream(
    extracted_data: Dict[str, Any],
    upstream_structures: List[Any],
    family_specs: Dict[str, Dict[str, Any]],
) -> List[Tuple[int, Dict[str, Any]]]:
    recovered: List[Tuple[int, Dict[str, Any]]] = []
    for source in upstream_structures or []:
        evidence_text = str(_obj_get(source, "evidence_text") or "")
        if not evidence_text:
            continue
        label_hint = _obj_get(source, "element_label") or _obj_get(source, "structure_label")
        ref_hint = _obj_get(source, "location_ref") or _obj_get(source, "structure_ref")
        target_idx = _match_structure_index(extracted_data, label_hint, ref_hint, evidence_text)
        if target_idx is None:
            continue

        direct_rows = _parse_counted_legend_segments(evidence_text)
        for row in direct_rows:
            row["structure_label_hint"] = label_hint
            row["structure_ref_hint"] = ref_hint
            row["source_kind"] = "upstream_structure"
            recovered.append((target_idx, row))
        for row in _synthesize_family_rows(evidence_text, label_hint, ref_hint, direct_rows, family_specs):
            row["source_kind"] = "upstream_structure"
            recovered.append((target_idx, row))
    return recovered


def _build_legend_prompt_context(
    page_map: Optional[Dict[str, Any]],
    extracted_data: Dict[str, Any],
    upstream_structures: List[Any],
    family_specs: Dict[str, Dict[str, Any]],
    ocr_lines: List[str],
) -> str:
    lines = ["Use the image as ground truth. The context below is only to help you find tiny counted rows."]
    if page_map:
        lines.append(f"Page type: {page_map.get('page_type') or 'unknown'}")
        for ref in (page_map.get("cross_refs") or [])[:4]:
            lines.append(f"Cross-ref: {ref}")
        for note in (page_map.get("special_notations") or [])[:4]:
            lines.append(f"Notation: {note}")
    if family_specs:
        formatted = ", ".join(
            f'{fam}: {spec.get("bar_size") or "?"} @{spec.get("spacing") or "?"}'
            + (f' mk {"/".join(spec.get("bar_marks") or [])}' if spec.get("bar_marks") else "")
            for fam, spec in sorted(family_specs.items())
        )
        lines.append(f"Keyed family hints: {formatted}")
    current_rows: List[str] = []
    for struct in (extracted_data.get("structures") or [])[:3]:
        label = struct.get("structure_label") or struct.get("structure_ref") or "structure"
        for callout in (struct.get("rebar_callouts") or [])[:6]:
            current_rows.append(
                f'{label}: {callout.get("bar_type") or "grid"} '
                f'{callout.get("quantity") or "?"} {callout.get("bar_size") or "?"} '
                f'{callout.get("location") or "?"} {callout.get("spacing") or ""}'.strip()
            )
    if current_rows:
        lines.append("Current extracted rows (may be incomplete):")
        lines.extend(f"- {row}" for row in current_rows[:8])
    upstream_hints = [
        str(_obj_get(struct, "evidence_text") or "").strip()
        for struct in upstream_structures or []
        if str(_obj_get(struct, "evidence_text") or "").strip()
    ]
    if upstream_hints:
        lines.append("Upstream structure evidence:")
        lines.extend(f"- {hint}" for hint in upstream_hints[:6])
    if ocr_lines:
        lines.append("OCR candidate row text:")
        lines.extend(f"- {line}" for line in ocr_lines[:10])
    return "\n".join(lines)


def _extract_legend_rows_with_vision(
    page_img: Image.Image,
    extractor: ClaudeExtractor,
    page_number: int,
    page_map: Optional[Dict[str, Any]],
    extracted_data: Dict[str, Any],
    upstream_structures: List[Any],
    family_specs: Dict[str, Dict[str, Any]],
    ocr_lines: List[str],
) -> List[Dict[str, Any]]:
    prompt = LEGEND_ROW_PROMPT + "\n\n=== KNOWN CONTEXT ===\n" + _build_legend_prompt_context(
        page_map=page_map,
        extracted_data=extracted_data,
        upstream_structures=upstream_structures,
        family_specs=family_specs,
        ocr_lines=ocr_lines,
    )
    try:
        result = extractor._call(
            prompt,
            page_img,
            max_tokens=1800,
            context=f"legend_rows_page_{page_number}",
        )
    except Exception as exc:
        logger.warning("Page %s: legend-row extraction failed (%s)", page_number, exc)
        return []

    if not isinstance(result, dict):
        return []
    rows = result.get("legend_rows")
    if not isinstance(rows, list):
        return []
    normalized_rows: List[Dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        nr = dict(row)
        nr.setdefault("source_kind", "legend_row_recovery")
        normalized_rows.append(nr)
    return normalized_rows


def _extract_legend_rows_from_focus_crops(
    page_img: Image.Image,
    extractor: ClaudeExtractor,
    page_number: int,
    page_map: Optional[Dict[str, Any]],
    extracted_data: Dict[str, Any],
    upstream_structures: List[Any],
    family_specs: Dict[str, Dict[str, Any]],
    candidate_lines: List[str],
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    focus_boxes = _build_legend_focus_boxes(page_map, page_img.size)
    if not focus_boxes:
        return rows

    for idx, (label, box) in enumerate(focus_boxes[:3]):
        x1, y1, x2, y2 = box
        crop = crop_image(page_img, box, f"{image_frame(page_img).frame_id}:legend:{idx}",
                          "LEGEND_FOCUS_CROP_PIXELS")
        crop_words = _ocr_words_for_crop(crop)
        crop_lines = _collect_candidate_word_lines(crop_words, limit=8)
        prompt = LEGEND_ROW_PROMPT + "\n\n=== KNOWN CONTEXT ===\n" + _build_legend_prompt_context(
            page_map=page_map,
            extracted_data=extracted_data,
            upstream_structures=upstream_structures,
            family_specs=family_specs,
            ocr_lines=_dedupe_candidate_lines(crop_lines + candidate_lines, limit=12),
        )
        prompt += (
            f"\nFocused legend crop: {label}.\n"
            "Read only this crop and merge tiny stacked row text when one counted row is split "
            "across multiple short lines."
        )
        try:
            result = extractor._call(
                prompt,
                crop,
                max_tokens=1100,
                context=f"legend_rows_crop_{label}_page_{page_number}_{idx}",
            )
        except Exception as exc:
            logger.warning("Page %s: legend crop '%s' extraction failed (%s)", page_number, label, exc)
            continue

        if not isinstance(result, dict):
            continue
        result = transform_payload(result, image_frame(crop), image_frame(page_img), strict=True)
        crop_rows = result.get("legend_rows")
        if not isinstance(crop_rows, list):
            continue
        for row in crop_rows:
            if not isinstance(row, dict):
                continue
            row = dict(row)
            row.setdefault("source_kind", "legend_crop_vision")
            rows.append(row)
    return rows


def _should_run_legend_crop_retry(
    page_map: Optional[Dict[str, Any]],
    extracted_data: Dict[str, Any],
    upstream_rows: List[Tuple[int, Dict[str, Any]]],
    llm_rows: List[Dict[str, Any]],
) -> bool:
    texts: List[str] = []
    if page_map:
        texts.append(str(page_map.get("page_type") or ""))
        texts.extend(str(item or "") for item in (page_map.get("cross_refs") or []))
        texts.extend(str(item or "") for item in (page_map.get("special_notations") or []))
        texts.append(str(page_map.get("notes") or ""))
    joined = " ".join(texts).upper()
    is_headwall = any(token in joined for token in ("HEADWALL", "WINGWALL", "ENDWALL"))
    is_collar = "COLLAR" in joined
    if not (is_headwall or is_collar):
        return False

    callout_count = sum(len(struct.get("rebar_callouts") or []) for struct in (extracted_data.get("structures") or []))
    recovered_count = len(upstream_rows) + len(llm_rows)
    if is_headwall:
        return callout_count <= 8 or recovered_count < 5
    if is_collar:
        return callout_count <= 4 or recovered_count < 3
    return False


def _normalize_recovered_legend_row(
    extracted_data: Dict[str, Any],
    target_idx: int,
    raw_row: Dict[str, Any],
    source: str,
) -> Optional[Tuple[int, Dict[str, Any]]]:
    structures = extracted_data.get("structures") or []
    if target_idx < 0 or target_idx >= len(structures):
        return None
    structure = structures[target_idx]
    matched = _best_matching_existing_callout(structure, raw_row)

    bar_size = str(
        raw_row.get("bar_size")
        or (matched or {}).get("bar_size")
        or ""
    ).strip().upper()
    quantity = int(raw_row.get("quantity") or 0)
    if not bar_size or quantity <= 0:
        return None

    marks = _normalize_mark_list(raw_row.get("bar_marks"))
    if not marks and raw_row.get("evidence_text"):
        marks = _marks_from_text(str(raw_row.get("evidence_text") or ""))

    location = (
        _normalize_location_text(raw_row.get("location"))
        or _normalize_location_text((matched or {}).get("location"))
        or "wall vertical"
    )
    spacing_direction = (
        str(raw_row.get("spacing_direction") or "").strip().lower()
        or _infer_spacing_direction(location, existing=matched)
    )
    spacing = (
        _normalize_spacing_text(raw_row.get("spacing"))
        or _normalize_spacing_text((matched or {}).get("spacing"))
    )
    def _pick_dim(field: str) -> Optional[str]:
        v = _normalize_dimension_text(raw_row.get(field))
        if v:
            return v
        if matched:
            return _normalize_dimension_text(matched.get(field))
        return None

    dim_b = _pick_dim("dim_b") or _pick_dim("cut_length_final") or _pick_dim("cut_length_raw")
    dim_a = _pick_dim("dim_a")
    dim_g = _pick_dim("dim_g")

    # Carry all bend/hoop geometry — previously only dim_b was preserved, which
    # caused legend-recovered circular hoops and U-bars to lose shape_type,
    # hoop_od_in, lap_length_in, and bend_chart_type before reaching the calc.
    shape_type = (
        str(raw_row.get("shape_type") or "").strip().lower() or None
        or str((matched or {}).get("shape_type") or "").strip().lower() or None
    )
    bend_chart_type = (
        str(raw_row.get("bend_chart_type") or "").strip() or None
        or str((matched or {}).get("bend_chart_type") or "").strip() or None
    )
    hoop_od_in = raw_row.get("hoop_od_in") or (matched or {}).get("hoop_od_in")
    lap_length_in = raw_row.get("lap_length_in") or (matched or {}).get("lap_length_in")

    evidence_text = str(
        raw_row.get("evidence_text")
        or raw_row.get("notes")
        or (matched or {}).get("evidence_text")
        or ""
    ).strip()
    if not evidence_text:
        evidence_text = f"{quantity} {bar_size} {location}"

    resolved_from_source = str(raw_row.get("source_kind") or source or "legend_row_recovery").strip().lower()
    normalized: Dict[str, Any] = {
        "bar_size": bar_size,
        "quantity": quantity,
        "spacing": spacing,
        "spacing_direction": spacing_direction or "vertical",
        "location": location,
        "bar_type": "fixed_qty",
        "bar_marks": marks,
        "notes": f"{str(raw_row.get('notes') or '').strip()} [{source}]".strip(),
        "evidence_text": evidence_text,
        "row_bbox": _parse_row_bbox(raw_row.get("row_bbox")),
        "resolved_from_source": resolved_from_source,
        "source_evidence": [],
        "conflicts": [],
    }
    if dim_b:
        normalized["dim_b"] = dim_b
        normalized["cut_length_raw"] = dim_b
        normalized["cut_length_final"] = dim_b
    if dim_a:
        normalized["dim_a"] = dim_a
    if dim_g:
        normalized["dim_g"] = dim_g
    if shape_type:
        normalized["shape_type"] = shape_type
    if bend_chart_type:
        normalized["bend_chart_type"] = bend_chart_type
    if hoop_od_in is not None:
        normalized["hoop_od_in"] = hoop_od_in
    if lap_length_in is not None:
        normalized["lap_length_in"] = lap_length_in
    normalized = _ensure_callout_audit_fields(normalized, default_source=resolved_from_source)
    return target_idx, normalized


def _evidence_key(text: Any) -> str:
    return re.sub(r"[^a-z0-9#]+", " ", str(text or "").lower()).strip()


def _same_evidence_callout_idx(callouts: List[Dict[str, Any]], recovered: Dict[str, Any]) -> Optional[int]:
    """Index of the one existing callout that carries the same drawn text as
    `recovered` (same bar size, same marks, identical normalized evidence_text
    of at least 12 characters). None when there is no such callout or more than
    one (e.g. a top and a bottom row split from one "EW T&B" note)."""
    ev = _evidence_key(recovered.get("evidence_text"))
    if len(ev) < 12:
        return None
    size = str(recovered.get("bar_size") or "").strip().upper()
    marks = tuple(_normalize_mark_list(recovered.get("bar_marks")))
    hits = [i for i, c in enumerate(callouts)
            if _evidence_key(c.get("evidence_text")) == ev
            and str(c.get("bar_size") or "").strip().upper() == size
            and tuple(_normalize_mark_list(c.get("bar_marks"))) == marks]
    return hits[0] if len(hits) == 1 else None


def _merge_recovered_legend_rows(
    extracted_data: Dict[str, Any],
    normalized_rows: List[Tuple[int, Dict[str, Any]]],
    page_number: int,
) -> Dict[str, Any]:
    if not normalized_rows:
        return extracted_data

    out = dict(extracted_data)
    out_structures = [dict(struct) for struct in (extracted_data.get("structures") or [])]
    out["structures"] = out_structures

    added = 0
    enriched = 0
    conflicts = 0
    for target_idx, recovered in normalized_rows:
        if target_idx < 0 or target_idx >= len(out_structures):
            continue
        struct = dict(out_structures[target_idx])
        callouts = [
            _ensure_callout_audit_fields(dict(callout), default_source="primary_extraction")
            for callout in (struct.get("rebar_callouts") or [])
        ]
        existing_idx_by_key = {
            _build_legend_merge_key(callout): idx
            for idx, callout in enumerate(callouts)
        }
        existing_idx_by_family = {}
        for idx, callout in enumerate(callouts):
            existing_idx_by_family.setdefault(_build_legend_family_key(callout), idx)

        recovered = _ensure_callout_audit_fields(recovered, default_source=str(recovered.get("resolved_from_source") or "legend_row_recovery"))
        key = _build_legend_merge_key(recovered)
        existing_idx = existing_idx_by_key.get(key)
        matched_by_family = False
        if existing_idx is None:
            existing_idx = existing_idx_by_family.get(_build_legend_family_key(recovered))
            matched_by_family = existing_idx is not None
        if existing_idx is None:
            # Same drawn callout read twice (the location wording differs, e.g.
            # "double mat" vs "add'l rebar at tank anchor bolts T&B"): one row,
            # with any count disagreement kept as a source conflict instead of
            # two rows that double count.
            existing_idx = _same_evidence_callout_idx(callouts, recovered)
            matched_by_family = existing_idx is not None
        if existing_idx is None:
            callouts.append(recovered)
            added += 1
        else:
            merged, changed, had_conflict = _merge_callout_with_candidate(callouts[existing_idx], recovered)
            if changed:
                callouts[existing_idx] = _ensure_callout_audit_fields(merged, default_source=str(merged.get("resolved_from_source") or "primary_extraction"))
                enriched += 1
            if had_conflict:
                conflicts += 1
                logger.info(
                    "Page %s: preserved same-family conflict for '%s' (matched_by_family=%s): %s",
                    page_number,
                    struct.get("structure_label") or struct.get("structure_ref") or "unknown",
                    matched_by_family,
                    ", ".join(str(c.get("field") or "?") for c in (callouts[existing_idx].get("conflicts") or [])[-3:]),
                )
        struct["rebar_callouts"] = callouts
        out_structures[target_idx] = struct

    if added or enriched or conflicts:
        logger.info(
            "Page %s: legend-row recovery added %d callout(s), enriched %d existing callout(s), recorded %d conflict(s)",
            page_number,
            added,
            enriched,
            conflicts,
        )
    return out


def _seed_extracted_callout_audit(extracted_data: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(extracted_data)
    out_structures: List[Dict[str, Any]] = []
    for struct in (extracted_data.get("structures") or []):
        s = dict(struct)
        s["rebar_callouts"] = [
            _ensure_callout_audit_fields(dict(callout), default_source="primary_extraction")
            for callout in (struct.get("rebar_callouts") or [])
        ]
        out_structures.append(s)
    out["structures"] = out_structures
    return out


def _augment_with_legend_rows(
    extracted_data: Dict[str, Any],
    upstream_structures: List[Any],
    page_map: Optional[Dict[str, Any]],
    page_img: Image.Image,
    page_img_path: Path,
    page_words: List[Dict[str, Any]],
    extractor: ClaudeExtractor,
    page_number: int,
) -> Dict[str, Any]:
    if not extracted_data.get("structures"):
        return extracted_data
    if not _is_legend_row_candidate(extracted_data, page_map, upstream_structures):
        return extracted_data

    family_specs = _extract_keyed_bar_specs(page_map)
    candidate_lines = _dedupe_candidate_lines(
        _collect_candidate_word_lines(page_words, limit=10)
        + _collect_candidate_ocr_lines(page_img_path, limit=10)
        + _collect_candidate_crop_ocr_lines(page_img, page_map, limit=10),
        limit=18,
    )
    recovered_rows: List[Tuple[int, Dict[str, Any]]] = []

    recovered_rows.extend(
        _recover_legend_rows_from_upstream(
            extracted_data=extracted_data,
            upstream_structures=upstream_structures,
            family_specs=family_specs,
        )
    )

    llm_rows = _extract_legend_rows_with_vision(
        page_img=page_img,
        extractor=extractor,
        page_number=page_number,
        page_map=page_map,
        extracted_data=extracted_data,
        upstream_structures=upstream_structures,
        family_specs=family_specs,
        ocr_lines=candidate_lines,
    )
    if _should_run_legend_crop_retry(page_map, extracted_data, recovered_rows, llm_rows):
        llm_rows.extend(
            _extract_legend_rows_from_focus_crops(
                page_img=page_img,
                extractor=extractor,
                page_number=page_number,
                page_map=page_map,
                extracted_data=extracted_data,
                upstream_structures=upstream_structures,
                family_specs=family_specs,
                candidate_lines=candidate_lines,
            )
        )
    for raw in llm_rows:
        target_idx = _match_structure_index(
            extracted_data,
            raw.get("structure_label_hint"),
            raw.get("structure_ref_hint"),
            raw.get("evidence_text") or raw.get("notes"),
        )
        if target_idx is not None:
            recovered_rows.append((target_idx, raw))

    normalized_rows: List[Tuple[int, Dict[str, Any]]] = []
    for target_idx, raw_row in recovered_rows:
        normalized = _normalize_recovered_legend_row(
            extracted_data=extracted_data,
            target_idx=target_idx,
            raw_row=raw_row,
            source="legend_row_recovery",
        )
        if normalized:
            normalized_rows.append(normalized)

    return _merge_recovered_legend_rows(extracted_data, normalized_rows, page_number)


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
        import re as _re
        s = str(v or "").strip().upper().replace(" ", "")
        if not s:
            return False
        # Imperial: #3 through #18 only — reject #0, #99, etc.
        if s.startswith("#"):
            rest = s[1:]
            if _re.fullmatch(r"\d{1,2}", rest):
                num = int(rest)
                return 2 <= num <= 18
            return False
        # Metric: NNmm or NNmm (e.g. "16MM", "20MM")
        if s.endswith("MM") and _re.fullmatch(r"\d{1,3}MM", s):
            return True
        return False

    def _looks_like_spacing(v: Any) -> bool:
        import re as _re
        s = str(v or "").strip().lower()
        if not s:
            return False
        # Require a digit before or immediately after the unit token to avoid
        # bare "@" or "in" with no number being accepted as valid spacing.
        # Valid: "12in", "@12", "18oc", "1.5ft", "@ 6 oc"
        return bool(_re.search(r"\d", s)) and any(
            tok in s for tok in ["in", "ft", "oc", "o.c", "@"]
        )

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
        return s in {"straight", "hooked", "dowel", "support", "u_bar", "right_angle",
                     "ring", "c_bar", "standee", "closed_tie", "spiral"}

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
            qty_open = qty is None          # count not printed: kept open, never defaulted
            if qty_open:
                qty = 0
            if qty == 0 and not qty_open:
                needs_review = True
                review_reasons.append("zero_quantity")
            # Suspiciously large quantity usually means a dimension parse error
            # (e.g. "25-10" parsed as 25 in instead of 310 in).  Flag, but keep
            # the row so estimators can audit and correct.
            if qty > 500:
                needs_review = True
                review_reasons.append("suspicious_high_quantity")
            if _is_zero_length(length):
                needs_review = True
                review_reasons.append("zero_length")

            # Context-quality checks:
            # these catch uncertain rows that otherwise look numerically valid.
            bar_mark = bar.get('bar_mark', '')
            bar_size = bar.get('bar_size', '')
            spacing = bar.get('spacing', '')
            location = bar.get('location', '')
            description = bar.get('description', '')
            bar_type = bar.get('bar_type', '')
            cut_length = bar.get('cut_length', length)
            bar_shape = bar.get('bar_shape', '')
            bend_type = bar.get('bend_type', '')
            source_evidence = [dict(item) for item in (bar.get('source_evidence') or []) if isinstance(item, dict)]
            field_conflicts = [dict(item) for item in (bar.get('conflicts') or []) if isinstance(item, dict)]
            preserved_evidence_text = str(bar.get('evidence_text') or '').strip()

            # ── Mark recovery (pre-validation) ───────────────────────────────
            # Vision sometimes returns marks in the list field bar_marks instead
            # of the singular bar_mark, or embeds "mk NNN" text in evidence_text.
            # Recover here before the validation checks so recovered marks are not
            # incorrectly flagged as placeholder_bar_mark.
            if _is_blank(bar_mark) or str(bar_mark).strip().upper() == 'AUTO':
                # Priority 1: bar_marks list field (Vision's preferred list form)
                _bar_marks_list = _normalize_mark_list(bar.get('bar_marks') or [])
                if _bar_marks_list:
                    bar_mark = _bar_marks_list[0]
                else:
                    # Priority 2: scan evidence_text for "mk NNN" / "mark NNN" patterns
                    _et = preserved_evidence_text
                    if not _et:
                        _et = f"{location} {description}".strip()
                    if _et:
                        _recovered = _marks_from_text(_et)
                        if _recovered:
                            bar_mark = _recovered[0]
                            logger.debug(
                                "mark_recovery: recovered bar_mark=%r from evidence_text %r",
                                bar_mark, _et[:80],
                            )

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

            # Spacing is expected for most bars, but not for explicitly-counted
            # types where quantity is fixed (not derived from spacing).
            # Exempt: fixed_qty (explicit count from schedule), perimeter (2 bars
            # per direction by definition), rack_brace (structural standees).
            # Also exempt rows whose description/location text hints at perimeter.
            text_ctx = f"{location} {description}".lower()
            is_perimeter_like = (
                "perimeter" in text_ctx
                or "footing" in text_ctx
                or bar_type in ('fixed_qty', 'perimeter', 'rack_brace')
            )
            if (not is_perimeter_like) and (not _looks_like_spacing(spacing)):
                needs_review = True
                review_reasons.append("missing_or_bad_spacing")
            if not _looks_like_cut_length(cut_length):
                needs_review = True
                review_reasons.append("missing_or_bad_cut_length")
            # Classic cage engine rows carry their own validated shape identity
            # (SPI, U/2, Str, Rng) — the legacy vocabulary does not apply.
            classic_row = bar.get('classic_engine_row') if isinstance(bar.get('classic_engine_row'), dict) else None
            if classic_row is None and not _looks_like_shape(bar_shape):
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
            if bool(bar.get("needs_review")):
                needs_review = True
            if bar.get("shape_and_length_not_drawn"):
                needs_review = True
                review_reasons.append("shape_and_length_not_drawn")
            if bar.get("hooks_not_drawn"):
                needs_review = True
                review_reasons.append("hooks_not_drawn")
            for _tok in bar.get("evidence_review_tokens") or []:
                needs_review = True
                review_reasons.append(str(_tok))
            if field_conflicts:
                needs_review = True
                review_reasons.append("source_conflict")
            source_details, _source_details_problem = _normalize_source_details(bar.get('source_details'))
            if _source_details_problem:
                needs_review = True
                review_reasons.append(_source_details_problem)

            # Keep reasons stable + deduplicated for cleaner downstream analysis.
            review_reasons = sorted(set(review_reasons))
            # Classic engine and parametric-solver rows: keep the bar's own
            # review reasons (engine flags, assumed inputs, dispatcher
            # extraction problems) verbatim after the local tokens.
            # Switchboard pads kept as extracted (no solve) carry the
            # dispatcher's review text too, so the record says why.
            _own_reason = str(bar.get('needs_review_reason') or '').strip()
            if _own_reason and (classic_row is not None or bar.get('parametric_plan')
                                or SWITCHBOARD_PAD_REVIEW in _own_reason):
                review_reasons.append(_own_reason)
            # An ESTIMATE / NOT FOR FABRICATION note (rebar_calculator._keep_estimate):
            # its assumptions and questions must reach the record for every row.
            _est_note = str(bar.get('estimate_note') or '').strip()
            if _est_note and not any(_est_note in r for r in review_reasons):
                needs_review = True
                review_reasons.append(_est_note)
            # Engine (parametric) rows: the dispatcher linked each row to the
            # drawing text that governs it, or recorded that none does. The
            # generated engineering description is never used as evidence.
            # Classic cage-engine rows use the same link (they used to be
            # excluded and quoted the engine's own row description).
            _drawing_ev = bar.get(DRAWING_EVIDENCE_KEY)
            _engine_bbox = None
            if isinstance(_drawing_ev, dict):
                (preserved_evidence_text, _engine_bbox, source_evidence,
                 _ev_reasons) = engine_evidence_record_fields(_drawing_ev, page_number)
                if _ev_reasons:
                    needs_review = True
                    review_reasons.extend(r for r in _ev_reasons if r not in review_reasons)

            # ── Confidence scoring ────────────────────────────────────────────
            # Compute a numeric confidence score (0.0–1.0) rather than a crude
            # binary 0.85/0.5. This makes low-trust rows visible in exports and
            # enables threshold-based review queuing.
            #
            # Deductions are cumulative; floor is 0.10 so no row scores exactly 0.
            _conf = 1.0
            # Quantity source
            if bar_type == 'grid':
                _conf -= 0.10   # computed from dims, not stated — inherently less certain
            # Bar mark quality
            if not bar_mark or str(bar_mark).strip().upper() in ('AUTO', ''):
                _conf -= 0.08
            # Structure reference quality
            if _is_blank(structure_ref):
                _conf -= 0.12
            # Dimension quality
            if _dims_are_suspicious(structure_dims):
                _conf -= 0.18
            # Per review reason: each signal of extraction uncertainty costs points
            _reason_deductions = {
                'zero_quantity': 0.30,
                'zero_length': 0.25,
                'suspicious_high_quantity': 0.20,
                'missing_or_bad_structure_dims': 0.18,
                'missing_or_bad_cut_length': 0.10,
                'missing_or_bad_spacing': 0.08,
                'missing_or_bad_bar_shape': 0.06,
                'missing_bend_type': 0.06,
                'placeholder_bar_mark': 0.06,
                'invalid_bar_size_token': 0.15,
                'missing_structure_ref': 0.10,
                'missing_location_and_description': 0.08,
            }
            for _reason in review_reasons:
                _conf -= _reason_deductions.get(_reason, 0.05)
            confidence_score = max(0.10, round(_conf, 3))

            conflict_summary = "; ".join(
                f"{conflict.get('field')}: {conflict.get('existing_value')} vs {conflict.get('candidate_value')} -> {conflict.get('chosen_value')}"
                for conflict in field_conflicts[:4]
            ) or None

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
                source_details=source_details,
                # Bar identity
                bar_mark=bar_mark,
                bar_size=bar_size,
                quantity=None if qty_open else str(qty),
                spacing=spacing,
                location=location,
                description=description,
                # Shape classification (first-class calculator routing key)
                shape_type=bar.get('shape_type'),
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
                # Hoop-specific geometry
                hoop_od_in=bar.get('hoop_od_in'),
                lap_length_in=bar.get('lap_length_in'),
                # Source traceability / dedup
                family_source=bar.get('family_source'),
                table_family=bar.get('table_family'),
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
                evidence_text=(preserved_evidence_text if isinstance(_drawing_ev, dict)
                               else preserved_evidence_text or f"{qty} {bar_size} {location}"),
                bbox_xywh=(_parse_row_bbox(_engine_bbox) if isinstance(_drawing_ev, dict)
                           else _parse_row_bbox(bar.get('row_bbox') or bar.get('bbox_xywh'))),
                confidence=confidence_score,
                needs_review=needs_review,
                needs_review_reason=" ".join(review_reasons) if review_reasons else None,
                resolved_from_source=bar.get('resolved_from_source'),
                source_evidence_count=len(source_evidence),
                conflict_count=len(field_conflicts),
                conflict_summary=conflict_summary,
                source_evidence_json=json.dumps(source_evidence, sort_keys=True) if source_evidence else None,
                field_provenance_json=(json.dumps(bar["field_provenance"], sort_keys=True)
                                       if bar.get("field_provenance") else None),
                field_conflicts_json=json.dumps(field_conflicts, sort_keys=True) if field_conflicts else None,
                classic_engine_row=classic_row,
                engine_geometry=(bar.get('engine_geometry') if isinstance(bar.get('engine_geometry'), dict)
                                 else None),
            )
            records.append(record)

    return _flag_same_callout_in_other_views(records)


# ---------------------------------------------------------------------------
# Recall gate helpers
# ---------------------------------------------------------------------------

def _flag_same_callout_in_other_views(records: List[BarRecord]) -> List[BarRecord]:
    """Rows from different views (structures) of one page that carry the same
    drawn callout text and bar size may be one bar family seen in two cuts
    (Section B-B and C-C of one headwall). They are not merged (two cuts can
    also carry two families); each row is flagged with the other view so the
    estimator decides, instead of the barlist silently counting both."""
    groups: Dict[Tuple[Any, str, str], List[BarRecord]] = {}
    for r in records:
        ev = re.sub(r"[^a-z0-9#]+", " ", str(r.evidence_text or "").lower()).strip()
        if len(ev) < 8 or not r.bar_size:
            continue
        groups.setdefault((r.page_number, str(r.bar_size), ev), []).append(r)
    for rows in groups.values():
        views = {str(r.structure_ref or r.structure_label or "") for r in rows}
        if len(views) < 2:
            continue
        # The same callout read differently in the two views is an AI
        # disagreement: name the fields so the estimator sees it.
        differ = [f for f in ("quantity", "bar_shape", "dim_a", "dim_b", "dim_g")
                  if len({str(getattr(r, f, None) or "") for r in rows}) > 1]
        for r in rows:
            others = sorted(v for v in views if v != str(r.structure_ref or r.structure_label or ""))
            token = "same_callout_in_other_view: " + "; ".join(others)
            if differ:
                token += " (read differently: " + ", ".join(differ) + ")"
            r.needs_review = True
            r.needs_review_reason = (f"{r.needs_review_reason} {token}".strip()
                                     if token not in (r.needs_review_reason or "") else r.needs_review_reason)
    # Rows without drawn callout text (engine-solved rows) that are identical in
    # every fabrication field but come from two views of one page: one structure
    # extracted twice (1/S3 plan "1/S3" and "Detail 1/S3" both solved). Flagged,
    # not merged; the estimator removes the copy.
    twins: Dict[Tuple[Any, ...], List[BarRecord]] = {}
    for r in records:
        mark = str(r.bar_mark or "").strip()
        if str(r.evidence_text or "").strip() or not mark or mark.upper() == "AUTO" or not r.bar_size:
            continue
        key = (r.page_number, mark, str(r.bar_size), str(r.quantity), str(r.dim_a), str(r.dim_b),
               str(r.dim_g), str(r.cut_length))
        twins.setdefault(key, []).append(r)
    for rows in twins.values():
        views = {str(r.structure_ref or r.structure_label or "") for r in rows}
        if len(views) < 2:
            continue
        for r in rows:
            others = sorted(v for v in views if v != str(r.structure_ref or r.structure_label or ""))
            token = "identical_row_in_other_view: " + "; ".join(others)
            r.needs_review = True
            if token not in (r.needs_review_reason or ""):
                r.needs_review_reason = f"{r.needs_review_reason or ''} {token}".strip()
    return records


def _identify_missing_structures(
    page_map: Dict[str, Any],
    extracted_data: Dict[str, Any],
) -> List[str]:
    """
    Compare Pass-1 structure names to Pass-2 extracted structure labels/refs.
    Returns list of names from page_map that appear to be absent from extraction.

    Matching is substring-based (normalised to uppercase) so minor label
    variations between the two passes don't cause false positives.  A structure
    is considered "found" if at least half of its significant words (≥4 chars)
    appear somewhere in the extracted corpus.
    """
    pm_names: List[str] = [
        str(s.get("name") or "").strip().upper()
        for s in (page_map.get("structures") or [])
        if s.get("name")
    ]
    if not pm_names:
        return []

    # Build per-structure text blobs for individual matching.
    # We check against each extracted structure separately (not a combined corpus)
    # so that words shared between different structures do not create false positives.
    # E.g. "VALVE VAULT" appears in both "Valve Vault Section" and "Valve Vault Plan
    # View" — a corpus match would incorrectly mark Plan View as found when only
    # Section was actually extracted.
    extracted_structs_text: List[str] = []
    for s in (extracted_data.get("structures") or []):
        parts = []
        for field in ("structure_label", "structure_ref", "element_label", "notes", "evidence_text"):
            val = str(s.get(field) or "").strip().upper()
            if val:
                parts.append(val)
        if parts:
            extracted_structs_text.append(" ".join(parts))

    # Fallback corpus for the short-name exact-match path.
    corpus = " | ".join(extracted_structs_text)

    missing: List[str] = []
    for name in pm_names:
        if not name:
            continue
        # Significant words = ≥4 characters (avoids matching short noise tokens).
        sig_words = [w for w in name.split() if len(w) >= 4]
        if not sig_words:
            # Very short name — require exact substring match in the whole corpus.
            if name not in corpus:
                missing.append(name)
            continue

        # Threshold: strict majority (more than half) of significant words must
        # match in a SINGLE extracted structure's text block.  This prevents
        # two different structures from each contributing half of the keywords
        # and collectively hiding a missing structure.
        threshold = len(sig_words) // 2 + 1

        found_in_any = any(
            sum(1 for w in sig_words if w in struct_text) >= threshold
            for struct_text in extracted_structs_text
        )
        if not found_in_any:
            missing.append(name)

    return missing


def _remediate_missing_structures(
    page_img: "Image.Image",
    extractor: ClaudeExtractor,
    page_number: int,
    page_map: Dict[str, Any],
    extracted_data: Dict[str, Any],
    missing_names: List[str],
    ocr_lines: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Run one targeted extraction call for structures that were missed in the main pass.

    The prompt preamble names every missing structure and mandates that the model
    produce a separate entry for each one.  New structures are appended to the
    existing extracted_data so already-found structures are not duplicated.

    Returns merged extracted_data.  On any failure, returns the original unchanged.
    """
    if not missing_names:
        return extracted_data

    missing_list_str = "\n".join(f"  • {name}" for name in missing_names)
    n_expected = len(page_map.get("structures") or [])
    n_found = len(extracted_data.get("structures") or [])

    mandate = (
        "⚠️  EXTRACTION RECALL RECOVERY — READ THIS FIRST  ⚠️\n"
        f"A page-analysis pass identified {n_expected} distinct structure(s) on this page.\n"
        f"The previous extraction captured only {n_found} of them.\n"
        "The following structures are MISSING and MUST be extracted now:\n"
        f"{missing_list_str}\n\n"
        "RULES FOR THIS RECOVERY PASS:\n"
        "1. Produce a separate \"structures\" array entry for EACH missing structure above.\n"
        "2. Even if a structure has sparse rebar data, produce a best-effort entry.\n"
        "3. Do NOT re-extract structures already found — only recover the missing ones.\n"
        "4. Use the page context below to locate each missing structure on the drawing.\n\n"
    )
    plan, routed_prompt = _build_takeoff_prompt(
        page_map=page_map,
        ocr_lines=ocr_lines,
        missing_names=missing_names,
    )
    prompt = mandate + "\n" + routed_prompt

    logger.info(
        "Page %s: remediation pass — recovering %d missing structure(s): %s (page_class=%s archetypes=%s memory_hits=%d)",
        page_number,
        len(missing_names),
        ", ".join(missing_names[:6]),
        plan.page_class,
        ",".join(plan.archetypes),
        plan.retrieval_hits,
    )
    try:
        remediation_result = extractor._call(
            prompt,
            page_img,
            max_tokens=_REMEDIATION_MAX_TOKENS,
            context=f"bar_takeoff_remediation_p{page_number}",
        )
        new_structures = remediation_result.get("structures") or []
        logger.info(
            "Page %s: remediation pass recovered %d new structure(s)",
            page_number, len(new_structures),
        )
        if new_structures:
            merged = dict(extracted_data)
            merged["structures"] = list(extracted_data.get("structures") or []) + new_structures
            return merged
    except Exception as e:
        logger.warning(
            "Page %s: remediation pass failed (%s) — keeping original extraction.",
            page_number, e,
        )

    return extracted_data


def _extract_per_structure_crops(
    page_img: "Image.Image",
    extractor: ClaudeExtractor,
    page_number: int,
    page_map: Dict[str, Any],
    ocr_lines: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """
    For dense detail sheets, crop each structure from its page_map bbox and run
    a separate Claude call per structure instead of one large full-page call.

    This eliminates bar-group collapsing by construction: each call sees exactly
    one structure, so there is nothing to accidentally merge.

    Triggered when page_map contains ≥ _PER_STRUCT_MIN_COUNT structures with
    valid "bbox" coordinates.  Falls back gracefully (returns None) when fewer
    than the minimum have usable bboxes or when all crops fail to produce bars.

    Coordinate system note:
    - PAGE_MAP_PROMPT asks Claude to return bboxes in pixels from the top-left
      of the image it received. _encode_image_for_api() keeps every image inside
      the model image budget (llm_claude.MODEL_IMAGE_MAX_EDGE / _PIXELS) so the
      API does not rescale it, and ClaudeExtractor._call maps the boxes from
      that encoded frame into this page image's frame before they reach here.
    """
    W, H = page_img.size

    # Keywords that indicate a page_map "structure" is not a physical concrete element
    # (barlist tables, calculation sections, schedules, notes) and should not be cropped.
    _NON_STRUCTURAL_NAME_TOKENS = {
        "BARLIST", "BAR LIST", "BAR SCHEDULE", "REBAR SCHEDULE", "BENDING SCHEDULE",
        "SCHEDULE TABLE", "REBAR TABLE", "BBS", "LEGEND", "NOTES", "GENERAL NOTES",
        "EXPLANATION", "EQUATION", "CALCULATION", "METHODOLOGY", "REFERENCE TABLE",
        "DIMENSION TABLE", "TABLE ONLY", "KEYNOTE", "TYPICAL DETAIL",
    }

    # Collect structures that carry valid, usable bboxes.
    usable: List[Dict[str, Any]] = []
    for s in (page_map.get("structures") or []):
        # Skip non-physical-structure entries (tables, notes, calc sections).
        sname_upper = str(s.get("name") or "").upper()
        if any(tok in sname_upper for tok in _NON_STRUCTURAL_NAME_TOKENS):
            logger.debug(
                "Page %s: struct '%s' looks like a non-structural annotation — skipping for crop",
                page_number, s.get("name", "?"),
            )
            continue
        bbox = s.get("bbox")
        if not bbox or len(bbox) != 4:
            continue
        try:
            bx, by, bw, bh = [int(float(v)) for v in bbox]
        except (TypeError, ValueError):
            continue
        # Skip bboxes that are too small to contain meaningful drawing content.
        if bw < _PER_STRUCT_BBOX_MIN_PX or bh < _PER_STRUCT_BBOX_MIN_PX:
            logger.debug(
                "Page %s: struct '%s' bbox %dx%d below min size — skipping",
                page_number, s.get("name", "?"), bw, bh,
            )
            continue
        # Clamp coordinates to page bounds (allow 5 % tolerance for slight over-runs).
        if bx < 0 or by < 0 or (bx + bw) > W * 1.05 or (by + bh) > H * 1.05:
            logger.debug(
                "Page %s: struct '%s' bbox (%d,%d,%d,%d) out of page bounds (%dx%d) — skipping",
                page_number, s.get("name", "?"), bx, by, bw, bh, W, H,
            )
            continue
        usable.append(s)

    if len(usable) < _PER_STRUCT_MIN_COUNT:
        logger.info(
            "Page %s: only %d structure(s) have valid bboxes (need %d) — skipping per-crop mode",
            page_number, len(usable), _PER_STRUCT_MIN_COUNT,
        )
        return None

    logger.info(
        "Page %s: per-structure crop mode activated — %d / %d structures have valid bboxes",
        page_number, len(usable), len(page_map.get("structures") or []),
    )

    all_structures: List[Dict[str, Any]] = []

    for idx, s in enumerate(usable):
        bx, by, bw, bh = [int(float(v)) for v in s["bbox"]]

        # Padded crop, clamped to image bounds.
        x1 = max(0, bx - _PER_STRUCT_CROP_PAD)
        y1 = max(0, by - _PER_STRUCT_CROP_PAD)
        x2 = min(W, bx + bw + _PER_STRUCT_CROP_PAD)
        y2 = min(H, by + bh + _PER_STRUCT_CROP_PAD)
        crop = crop_image(page_img, (x1, y1, x2, y2),
                          f"{image_frame(page_img).frame_id}:structure:{idx}", "INNER_STRUCTURE_CROP_PIXELS")

        # Build a focused single-structure page map for this crop.
        single_map: Dict[str, Any] = {
            "page_type": "detail",
            "structures": [transform_payload(s, image_frame(page_img), image_frame(crop))],
            # Pass through detail_refs and special_notations (global to the page).
            "detail_refs": page_map.get("detail_refs") or [],
            "cross_refs": [
                cr for cr in (page_map.get("cross_refs") or [])
                if str(s.get("name") or "").upper() in str(cr).upper()
            ],
            "special_notations": page_map.get("special_notations") or [],
            "notes": f"Focused crop for structure: '{s.get('name', 'unknown')}'",
        }
        plan, prompt = _build_takeoff_prompt(
            page_map=single_map,
            ocr_lines=ocr_lines,
            structure_focus=single_map["structures"][0],
        )

        logger.info(
            "Page %s, structure %d/%d ('%s'): per-crop extraction on %dx%d px crop (page_class=%s archetypes=%s memory_hits=%d)",
            page_number, idx + 1, len(usable), s.get("name", "?"),
            crop.width, crop.height,
            plan.page_class,
            ",".join(plan.archetypes),
            plan.retrieval_hits,
        )
        try:
            crop_result = extractor._call(
                prompt,
                crop,
                max_tokens=_PER_STRUCT_MAX_TOKENS,
                context=f"bar_takeoff_crop_p{page_number}_s{idx}",
            )
            crop_result = transform_payload(crop_result, image_frame(crop), image_frame(page_img), strict=True)
            new_structs = crop_result.get("structures") or []
            logger.info(
                "Page %s, structure '%s': crop returned %d structure(s)",
                page_number, s.get("name", "?"), len(new_structs),
            )
            all_structures.extend(new_structs)
        except Exception as e:
            logger.warning(
                "Page %s, structure '%s': per-crop extraction failed (%s) — "
                "will be recovered by full-page fallback.",
                page_number, s.get("name", "?"), e,
            )

    if not all_structures:
        logger.warning(
            "Page %s: per-crop extraction produced no structures — "
            "will fall back to full-page extraction.",
            page_number,
        )
        return None

    return {"structures": all_structures}


# ---------------------------------------------------------------------------
# Schedule table Vision-crop fallback
# ---------------------------------------------------------------------------

_SCHEDULE_CROP_PROMPT = """\
This image is a rebar bending schedule (bar list) table cropped from a structural drawing.
The image has been enlarged for readability — read it carefully.

Extract EVERY row from the table. Return JSON with exactly this structure:

{
  "schedule_rows": [
    {
      "bar_mark":    "400",
      "bar_size":    "#5",
      "quantity":    12,
      "cut_length":  "6-3",
      "description": "Wall horizontal EF"
    }
  ]
}

Rules:
- bar_mark:   read from the MARK / MK / NO column. Record exactly as printed (e.g. "400", "C1", "H-2").
- bar_size:   normalise to "#N" format (e.g. "#4", "#5"). If the column shows just "5", return "#5".
- quantity:   integer count from the QTY / COUNT column.
- cut_length: feet-inches string "F-I" (e.g. "6-3", "0-10"). Use the CUT LENGTH / LENGTH column.
- description: location or description if present; empty string if not.

Do NOT skip any data row. Do NOT invent rows not visible in the image.
Return only the JSON — no commentary.
"""


def _extract_schedule_via_vision_crop(
    extracted_data: Dict[str, Any],
    page_img: Image.Image,
    page_words: List[Dict[str, Any]],
    extractor: "ClaudeExtractor",
    page_number: int,
) -> Dict[str, Any]:
    """
    Fallback extraction for scanned / image-only schedule pages.

    When pdfplumber finds no vector text, Vision on the full page can't reliably
    read narrow mark columns at 300 DPI.  This function:
      1. Locates the schedule table region using OCR word positions.
      2. Crops that region from the page image.
      3. Upscales 2× (effective ~600 DPI) so characters are clearly legible.
      4. Sends the crop to Vision with a focused table-extraction prompt.
      5. Converts Vision's response to the extracted_data callout format.

    Returns extracted_data (possibly augmented with new schedule callouts).
    Failures are non-fatal — original extracted_data is returned unchanged.
    """
    def recovery_state(state, error=None):
        diag = extracted_data.get('_schedule_status')
        if diag is not None:
            diag['recovery_state'] = state
            if error is not None:
                diag['failed'].append(str(error))

    page_w, page_h = page_img.size

    # ── 1. Find table bounding box ────────────────────────────────────────
    crop_words = words_in_frame(page_words, image_frame(page_img))
    bbox = find_schedule_table_bbox(crop_words, page_w, page_h)
    if bbox is None:
        if '_schedule_status' in extracted_data:
            extracted_data['_schedule_status']['recovery_state']='no_local_crop'
        logger.info(
            "Page %d: vision_crop fallback — no schedule table region detected in words",
            page_number,
        )
        return extracted_data

    # ── 2. Crop + upscale ─────────────────────────────────────────────────
    try:
        crop_img = crop_and_upscale(page_img, bbox, scale=2.0)
    except Exception as exc:
        recovery_state("crop_failed", exc)
        logger.warning("Page %d: vision_crop — crop/scale failed: %s", page_number, exc)
        return extracted_data

    logger.info(
        "Page %d: vision_crop fallback — sending %.0fx%.0f crop to Vision",
        page_number, crop_img.width, crop_img.height,
    )

    if '_schedule_status' in extracted_data:
        extracted_data['_schedule_status']['recovery_attempts'] += 1
        extracted_data['_schedule_status']['recovery_state'] = 'attempted'

    # ── 3. Call Vision ────────────────────────────────────────────────────
    try:
        result = extractor._call(
            _SCHEDULE_CROP_PROMPT,
            crop_img,
            max_tokens=2000,
            context=f"schedule_crop_page_{page_number}",
        )
    except Exception as exc:
        recovery_state("call_failed", exc)
        logger.warning("Page %d: vision_crop — Vision call failed: %s", page_number, exc)
        return extracted_data

    if not isinstance(result, dict) or not isinstance(result.get('schedule_rows'), list):
        recovery_state('malformed_response', 'schedule_rows must be a list')
        return extracted_data
    schedule_rows = result['schedule_rows']
    if not schedule_rows:
        recovery_state('returned_zero_rows')
        logger.info("Page %d: vision_crop — Vision returned no schedule rows", page_number)
        return extracted_data

    # ── 4. Convert to callout dicts ───────────────────────────────────────
    new_callouts: List[Dict[str, Any]] = []
    for row in schedule_rows:
        if not isinstance(row, dict):
            recovery_state('malformed_response', 'schedule row must be an object')
            continue
        bar_size = str(row.get("bar_size") or "").strip()
        if not bar_size:
            continue
        mark = str(row.get("bar_mark") or "").strip()
        qty_raw = row.get("quantity")
        try:
            qty = int(qty_raw) if qty_raw is not None else None
        except (ValueError, TypeError):
            qty = None

        callout: Dict[str, Any] = {
            "bar_marks":    [mark] if mark else [],
            "bar_mark":     mark,
            "bar_size":     bar_size,
            "quantity":     qty,
            "bar_type":     "fixed_qty",
            "location":     str(row.get("description") or ""),
            "description":  str(row.get("description") or ""),
            "evidence_text": f"vision_crop mark={mark} size={bar_size} qty={qty_raw}",
            "source_kind":  "vision_crop_schedule",
        }
        cut_len = str(row.get("cut_length") or "").strip()
        if cut_len:
            callout["dim_b"] = cut_len
            callout["cut_length_final"] = cut_len

        new_callouts.append(callout)

    if not new_callouts:
        recovery_state('returned_unusable_rows')
        return extracted_data

    # Reconcile the bounded table crop against stronger vector evidence.
    from .schedule_recovery import reconcile_rows, ScheduleStatus, protect_partial_fields
    protect_partial_fields(extracted_data, new_callouts)
    status = ScheduleStatus()
    reconcile_rows(extracted_data, new_callouts, page_number, status)
    diag = extracted_data.get('_schedule_status')
    if diag is not None:
        diag['recovery_state'] = 'returned_rows'
        diag['recovered_rows'] = len(new_callouts)
        diag['conflicts'] += status.conflicts
        diag['ambiguous'] += status.ambiguous
        diag['unresolved_associations'] += status.unresolved_associations
        diag['matched'] += status.matched
        diag['preserved'] += status.preserved
        diag['recovery_reconciled'] = status.matched
        diag['recovery_added'] = status.preserved
    return extracted_data


def extract_bar_takeoff(
    structures: List[Any],
    page_number: int,
    words: List[Dict[str, Any]],  # Kept for API compatibility
    page_width: int,
    page_height: int,
    page_img_path: Path,
    job_id: str,
    extractor: Optional[ClaudeExtractor] = None,
    use_llm_fallback: bool = False,
    pdf_path: Optional[Path] = None,
    schedule_review: Optional[List[Dict[str, Any]]] = None,
    engine_review: Optional[List[Dict[str, Any]]] = None,
    cage_collector: Optional[List[Dict[str, Any]]] = None,
    cage_invocation: str = "",
) -> tuple[List[BarRecord], Optional[Dict[str, Any]]]:
    """
     AI Rebar Estimator - Generate bar list from structural drawings.

    New approach (replaces regex-based extraction):
    1. Use Claude Vision to extract dimensions, rebar callouts, bar marks
    2. Calculate bar quantities and lengths using engineering formulas
    3. Generate formatted bar list output

    Args:
        structures: Upstream structure inventory from the pipeline. Used to
            recover explicit legend rows that the page-level extraction misses.
        page_number: Current page number
        words: Kept for API compatibility
        page_width, page_height: Page dimensions
        page_img_path: Path to page image
        job_id: Job identifier
        extractor: ClaudeExtractor instance (required!)
        use_llm_fallback: Not used (always uses Claude Vision)

    Returns:
        Tuple of (List[BarRecord], page_map_dict).
        page_map_dict is the Pass-1 page map (or None if two-pass is disabled or failed).
        The pipeline collects page_maps to augment cross-page detail resolution.
    """
    if not extractor:
        logger.warning(f"Page {page_number}: No extractor provided, cannot perform bar takeoff")
        return [], None

    logger.info(f"Page {page_number}: Starting AI Rebar Estimator...")

    # Step 1: Load page image
    try:
        page_img = Image.open(page_img_path)
        frame = load_frame(page_img_path) or page_frame(page_number, *page_img.size, source=str(page_img_path))
        bind_image(page_img, frame)
    except Exception as e:
        logger.error(f"Page {page_number}: Could not load image: {e}")
        return [], None

    # ── Step 2: Two-pass extraction ────────────────────────────────────────
    # Pass 1 (page map): Lightweight call that maps the drawing structure —
    #   where dims live, where rebar callouts are, which cross-refs to resolve,
    #   and — critically — the pixel bbox for each identified structure.
    # Pass 2 (extraction): Full extraction with the page map injected as context.
    # Falls back gracefully to single-pass when two-pass is disabled or fails.
    page_map: Optional[Dict[str, Any]] = None
    if _TWO_PASS_ENABLED:
        page_map = extract_page_map(page_img, extractor, page_number)

    planner_lines = _dedupe_candidate_lines(
        _collect_candidate_word_lines(words, limit=12),
        limit=12,
    )

    # ── Step 2a: Per-structure crop mode (dense detail sheets) ────────────
    # When Pass 1 found ≥ _PER_STRUCT_MIN_COUNT structures with valid pixel
    # bboxes, extract each structure from its own image crop instead of one
    # large full-page call.  This eliminates bar-group collapsing by design
    # because each Claude call only sees a single structure's content.
    extracted_data: Optional[Dict[str, Any]] = None
    used_per_crop = False

    if page_map and _TWO_PASS_ENABLED:
        structures_with_bbox = [
            s for s in (page_map.get("structures") or [])
            if s.get("bbox") and len(s.get("bbox", [])) == 4
        ]
        if len(structures_with_bbox) >= _PER_STRUCT_MIN_COUNT:
            logger.info(
                "Page %s: %d / %d page_map structures have bboxes — trying per-crop mode",
                page_number,
                len(structures_with_bbox),
                len(page_map.get("structures") or []),
            )
            extracted_data = _extract_per_structure_crops(
                page_img, extractor, page_number, page_map, ocr_lines=planner_lines
            )
            if extracted_data:
                used_per_crop = True
                logger.info(
                    "Page %s: per-crop mode produced %d structure(s)",
                    page_number, len(extracted_data.get("structures") or []),
                )
            else:
                logger.info(
                    "Page %s: per-crop mode did not produce usable results — "
                    "falling back to full-page extraction.",
                    page_number,
                )

    # ── Step 2b: Full-page extraction (primary path or per-crop fallback) ─
    if extracted_data is None:
        extracted_data = extract_rebar_data_with_vision(
            page_img, extractor, page_number, page_map=page_map, ocr_lines=planner_lines
        )

    # ── Step 2c: Structure recall gate ────────────────────────────────────
    # Compare Pass-1 structure count to how many were actually extracted.
    # A gap of more than 1 triggers a targeted remediation pass that explicitly
    # names the missing structures and demands the model produce entries for them.
    #
    # This gate fires regardless of whether per-crop or full-page was used —
    # per-crop can also miss structures if individual crops fail.
    if page_map and _TWO_PASS_ENABLED:
        pm_count = len(page_map.get("structures") or [])
        ex_count = len(extracted_data.get("structures") or [])
        # Allow 1 miss (borderline cases where structures partially overlap).
        if pm_count >= 2 and ex_count < pm_count - 1:
            missing_names = _identify_missing_structures(page_map, extracted_data)
            if missing_names:
                logger.info(
                    "Page %s: recall shortfall — page_map=%d, extracted=%d, "
                    "missing structures identified: %s",
                    page_number, pm_count, ex_count,
                    ", ".join(missing_names[:8]),
                )
                extracted_data = _remediate_missing_structures(
                    page_img, extractor, page_number,
                    page_map, extracted_data, missing_names,
                    ocr_lines=planner_lines,
                )
            else:
                logger.info(
                    "Page %s: count shortfall (map=%d, extracted=%d) but name "
                    "matching found no clear gaps — skipping remediation.",
                    page_number, pm_count, ex_count,
                )

        # Also trigger remediation on truncation even if counts happen to match —
        # a truncated response may have silently dropped trailing structures.
        elif extracted_data.get("_truncated") and pm_count >= 2:
            missing_names = _identify_missing_structures(page_map, extracted_data)
            if missing_names:
                logger.info(
                    "Page %s: truncated extraction + missing names detected — "
                    "running remediation for: %s",
                    page_number, ", ".join(missing_names[:8]),
                )
                extracted_data = _remediate_missing_structures(
                    page_img, extractor, page_number,
                    page_map, extracted_data, missing_names,
                    ocr_lines=planner_lines,
                )

    extracted_data = _filter_structures_for_bar_takeoff(extracted_data, page_number)
    extracted_data = _seed_extracted_callout_audit(extracted_data)

    extracted_data = _augment_with_legend_rows(
        extracted_data=extracted_data,
        upstream_structures=structures,
        page_map=page_map,
        page_img=page_img,
        page_img_path=page_img_path,
        page_words=words,
        extractor=extractor,
        page_number=page_number,
    )

    # Vector-first schedule completeness, independent of general page routing.
    from .schedule_recovery import recover_schedule
    extracted_data = recover_schedule(
        extracted_data, page_map, page_img, words, pdf_path, page_number,
        extractor, _extract_schedule_via_vision_crop,
    )

    # Independent audit channel: preserve observations even if no bars can be calculated.
    from .schedule_review import capture_schedule_review
    capture_schedule_review(
        extracted_data, schedule_review, job_id=job_id, page_number=page_number,
        page_image=page_img, image_path=page_img_path,
    )

    # ── Text-layer oracle ─────────────────────────────────────────────────────
    # Vision callouts claiming a bar size / spacing that exists nowhere in the
    # page's own text layer get review-flagged (vector pages only). Runs
    # BEFORE the parametric dispatch so engine-computed rows are never judged
    # by a check that only applies to claimed reads of the page.
    try:
        from .text_oracle import apply_text_oracle
        _n_oracle = apply_text_oracle(extracted_data, words)
        if _n_oracle:
            logger.info("Page %d: text-layer oracle flagged %d callout(s)",
                        page_number, _n_oracle)
    except Exception as _to:
        logger.warning("Page %d: text oracle failed (non-fatal): %s", page_number, _to)

    # ── Parametric solver dispatch ────────────────────────────────────────────
    # For structures that match a known Caltrans / agency standard plan, replace
    # or augment Vision callouts with deterministically computed bar rows.
    # Only fires when: label hints match a registered solver AND parseable dims
    # exist AND Vision coverage is below the confidence threshold (see dispatcher).
    # Safe to run on every page — unmatched structures pass through untouched.
    #
    # When the label matches a plan but the general pass captured no usable
    # dims, the dispatcher may call back into `_schema_param_extractor` to run
    # the dedicated archetype schema extraction (param_extract) on this page's
    # image — one focused, validated model call instead of giving up.
    def _schema_param_extractor(_struct: Dict[str, Any], archetype: str):
        if extractor is None:
            return None
        try:
            from .param_extract import extract_parameters
            page_image = Image.open(page_img_path).convert("RGB")
            bind_image(page_image, image_frame(page_img))
            return extract_parameters(extractor, page_image, archetype)
        except Exception as _px:
            logger.warning(
                "Page %d: schema param extraction (%s) failed (non-fatal): %s",
                page_number, archetype, _px,
            )
            return None

    # Page-level cage pass (src/page_cage_pass.py): when the pipeline collects cage reads
    # across every extraction invocation of the page, this invocation's cage_params reads
    # are solved there, together with the page's other reads of the same cage, not here.
    if cage_collector is not None:
        from .page_cage_pass import defer_cage_reads
        from .parametric_dispatcher import prefetch_cage_params
        # a label-routed cage read gets its schema params first, so it is associated with the
        # page's other reads of the same detail instead of being solved as a second cage
        extracted_data = prefetch_cage_params(extracted_data, page_map, _schema_param_extractor)
        extracted_data = defer_cage_reads(extracted_data, cage_collector,
                                          cage_invocation or f"page_{page_number}")

    try:
        extracted_data = apply_parametric_solvers(
            extracted_data, page_map, param_extractor=_schema_param_extractor,
        )
    except Exception as _pe:
        logger.warning(
            "Page %d: parametric_dispatcher failed (non-fatal): %s",
            page_number, _pe,
        )
    # Cages withheld from fabrication (engine refusal / blocked inputs) become
    # explicit review items; they produce no barlist rows.
    if engine_review is not None:
        for _s in (extracted_data or {}).get("structures") or []:
            if isinstance(_s, dict) and isinstance(_s.get("engine_refusal"), dict):
                engine_review.append({"job_id": job_id, "page_number": page_number, **_s["engine_refusal"]})

    if not extracted_data.get('structures'):
        logger.info(f"Page {page_number}: No structures with rebar data found")
        return [], page_map

    # Step 3: Calculate bar quantities and lengths
    logger.info(f"Page {page_number}: Calculating bar quantities and lengths...")
    barlist = generate_full_barlist(extracted_data)

    logger.info(f"Page {page_number}: Generated {len(barlist)} barlist entries")

    # Step 4: Convert to BarRecord objects
    records = convert_barlist_to_records(barlist, job_id, page_number)

    logger.info(
        "Page %s: Created %d bar records (per_crop=%s)",
        page_number, len(records), used_per_crop,
    )

    return records, page_map
