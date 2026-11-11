"""
Planner for routed bar-takeoff extraction.

Flow:
1. classify page
2. identify structure archetypes
3. retrieve similar reviewed cases
4. build a compact prompt from shared rules + only the needed archetype modules
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import os

from .prompts_bar_takeoff_archetypes import (
    ARCHETYPE_PROMPTS,
    BASE_BAR_TAKEOFF_PROMPT,
    PROMPT_VERSION,
)
from .retrieval_memory import (
    build_query_fingerprint,
    guess_archetype,
    load_structure_archetype_corpus,
    query_structure_memory,
    render_retrieval_prior_block,
)


@dataclass(frozen=True)
class PromptPlan:
    page_class: str
    archetypes: Tuple[str, ...]
    dominant_archetype: str
    prompt_version: str
    retrieval_hits: int
    retrieval_prior_block: str
    prompt: str


def _norm_text(*parts: Any) -> str:
    return " ".join(str(part or "") for part in parts).strip()


def classify_page(page_map: Optional[Dict[str, Any]], extra_text: str = "") -> str:
    """
    Classify the page for prompt routing.

    `extra_text` carries raw page-text candidate lines (PyMuPDF words / OCR).
    Why: the Claude page-map pre-pass can describe a D89A headwall sheet as a
    generic "wall-to-footing section" without ever saying "headwall", while the
    word HEADWALL is printed verbatim on the page. Raw text is used only as a
    NARROW fallback (headwall tokens, when the page-map classification is
    non-specific) so existing routing behavior is preserved everywhere else.
    """
    raw_text = str(extra_text or "").lower()
    if not page_map and not raw_text.strip():
        return "unknown"

    pm: Dict[str, Any] = page_map or {}
    page_type = str(pm.get("page_type") or "").strip().lower()
    text = _norm_text(
        page_type,
        pm.get("notes"),
        " ".join(str(item or "") for item in (pm.get("cross_refs") or [])),
        " ".join(str(item or "") for item in (pm.get("special_notations") or [])),
        " ".join(str(struct.get("name") or "") for struct in (pm.get("structures") or [])),
    ).lower()

    primary = "unknown"
    if page_type == "barlist" or any(tok in text for tok in ("barlist", "bar list", "bar schedule", "rebar schedule", "bending schedule", "rfq")):
        primary = "schedule_page"
    elif any(tok in text for tok in ("headwall", "wingwall", "endwall")):
        primary = "headwall_page"
    elif "collar" in text:
        primary = "collar_page"
    elif any(tok in text for tok in ("cage", "drilled pier", "spiral", "hoop", "stirrup")):
        primary = "cage_page"
    elif any(tok in text for tok in ("pad", "slab", "equipment base", "equipment pad", "concrete base")):
        primary = "pad_page"
    elif page_type in {"detail_drawing", "section_view", "plan_view", "mixed"}:
        primary = "detail_page"

    # Raw-text fallback: only upgrades a non-specific classification, and only
    # for headwall family tokens (the known page-map blind spot for D89A sheets).
    if primary in {"detail_page", "unknown"} and any(
        tok in raw_text for tok in ("headwall", "wingwall", "endwall", "d89a", "d89b", "d89c")
    ):
        return "headwall_page"
    return primary


def identify_structure_archetypes(
    page_map: Optional[Dict[str, Any]],
    *,
    structure_focus: Optional[Dict[str, Any]] = None,
) -> List[str]:
    if not page_map and not structure_focus:
        return ["general"]

    structures = [structure_focus] if structure_focus else list(page_map.get("structures") or [])
    archetypes: List[str] = []
    for struct in structures:
        if not isinstance(struct, dict):
            continue
        archetype = guess_archetype(
            struct.get("name"),
            struct.get("governing_detail"),
            page_map.get("notes") if page_map else None,
        )
        if archetype not in archetypes:
            archetypes.append(archetype)

    page_class = classify_page(page_map)
    if page_class == "schedule_page" and "schedule_page" not in archetypes:
        archetypes.insert(0, "schedule_page")

    filtered = [arch for arch in archetypes if arch in ARCHETYPE_PROMPTS and arch != "general"]
    if "general" not in filtered:
        filtered.append("general")
    return filtered or ["general"]


def _selected_prompt_sections(archetypes: List[str]) -> List[str]:
    sections: List[str] = []
    seen: set[str] = set()
    for archetype in archetypes:
        if archetype in seen:
            continue
        section = ARCHETYPE_PROMPTS.get(archetype)
        if section:
            if archetype == "cage":
                from .prompts_bar_takeoff_archetypes import CAGE_AXIS_DIMS_PROMPT, cage_axis_dims_enabled
                if cage_axis_dims_enabled():
                    section = section + CAGE_AXIS_DIMS_PROMPT
            sections.append(section)
            seen.add(archetype)
    if "general" not in seen and ARCHETYPE_PROMPTS.get("general"):
        sections.append(ARCHETYPE_PROMPTS["general"])
    return sections


def build_prompt_plan(
    *,
    page_map: Optional[Dict[str, Any]],
    ocr_lines: Optional[List[str]] = None,
    structure_focus: Optional[Dict[str, Any]] = None,
    missing_names: Optional[List[str]] = None,
    corpus_path: Optional[Path] = None,
) -> PromptPlan:
    extra_text = " ".join(str(line or "") for line in (ocr_lines or []))
    page_class = classify_page(page_map, extra_text=extra_text)
    archetypes = identify_structure_archetypes(page_map, structure_focus=structure_focus)
    dominant_archetype = next((arch for arch in archetypes if arch != "general"), "general")

    if page_class == "schedule_page" and "schedule_page" not in archetypes:
        archetypes = ["schedule_page"] + [arch for arch in archetypes if arch != "schedule_page"]
        dominant_archetype = "schedule_page"

    # When routing says headwall_page, guarantee the headwall prompt module is
    # included even if per-structure archetype guessing missed it (e.g. page map
    # named the structure "wall-to-footing connection" on a D89A sheet).
    if page_class == "headwall_page" and "headwall" not in archetypes:
        archetypes = ["headwall"] + [arch for arch in archetypes if arch != "headwall"]
        dominant_archetype = "headwall"

    # Same guarantee for cage pages: the page map read cage reinforcement
    # (hoops / spirals / stirrups / drilled pier) but named the structure with
    # a non-cage word (e.g. "light pole concrete base"). Without the cage module
    # the model never emits cage_params and the structure never reaches the
    # validated cage engine.
    if page_class == "cage_page" and "cage" not in archetypes:
        archetypes = ["cage"] + list(archetypes)
        dominant_archetype = "cage"

    query = build_query_fingerprint(
        page_map=page_map,
        ocr_lines=ocr_lines,
        structure_focus=structure_focus,
        archetypes=archetypes,
    )
    query["required_dimensions"] = [
        dim_name
        for dim_name, dim_value in (
            ("length", query.get("length_in")),
            ("width", query.get("width_in")),
            ("thickness", query.get("thickness_in")),
        )
        if dim_value
    ]

    env_corpus_path = str(os.getenv("VISTA_MEMORY_CORPUS_PATH", "")).strip()
    corpus_file = Path(corpus_path) if corpus_path else (Path(env_corpus_path) if env_corpus_path else Path("out/retrieval/structure_archetype_corpus.jsonl"))
    corpus = load_structure_archetype_corpus(corpus_file)
    matches = query_structure_memory(corpus=corpus, query=query, limit=3) if corpus else []
    prior_block = render_retrieval_prior_block(matches)

    prompt_parts: List[str] = [BASE_BAR_TAKEOFF_PROMPT]
    prompt_parts.extend(_selected_prompt_sections(archetypes))

    if structure_focus:
        prompt_parts.append(
            "Focused structure target:\n"
            f"- name: {structure_focus.get('name') or 'unknown'}\n"
            f"- governing_detail: {structure_focus.get('governing_detail') or 'unknown'}"
        )

    if missing_names:
        prompt_parts.append(
            "Recall-recovery target structures:\n" +
            "\n".join(f"- {name}" for name in missing_names if str(name or "").strip())
        )

    if prior_block:
        prompt_parts.append(prior_block)

    prompt = "\n\n".join(part.strip() for part in prompt_parts if str(part).strip())
    return PromptPlan(
        page_class=page_class,
        archetypes=tuple(archetypes),
        dominant_archetype=dominant_archetype,
        prompt_version=PROMPT_VERSION,
        retrieval_hits=len(matches),
        retrieval_prior_block=prior_block,
        prompt=prompt,
    )
