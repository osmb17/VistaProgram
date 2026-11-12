"""Page-level cage pass: one cage interpretation per drawing page, whatever the extraction split.

Why (production, PRO v21/v22, 2026-11-08): a dense page is cut into drawing regions and
``extract_bar_takeoff`` runs once per region, then a whole-page recovery pass may run and be
adopted by a quality score. Each invocation dispatched ONLY its own structures, so the reads of
one cage detail landed in different invocations: the plan view, the section and the labelled
detail were each solved alone and refused; the recovery pass shipped two callout-only reads as
two generic structures (4 #6 twice, 3 + 6 #3 ties, a cut-ready printed 5'-6"); and a refusal
named after the detail withheld the one pass that did solve. ``associate_cage_views`` (#23/#25)
can only combine reads that reach it together.

How:
  1. ``defer_cage_reads`` (inside ``extract_bar_takeoff``, only when the pipeline passes a
     collector): every structure that carries ``cage_params`` is taken out of the invocation
     BEFORE dispatch and kept, with the invocation it came from. Callout-only structures stay in
     the invocation exactly as before; a copy of each cage-like callout-only read is kept too,
     only so that it can be recognised as a view of a cage.
  2. ``run_page_cage_pass`` (pipeline, after every invocation of the page): all deferred reads,
     in the page frame, go through ONE ``apply_parametric_solvers`` call, so association sees
     every view of every cage on the page. Callout-only copies that did not become a view of a
     cage are dropped (their invocation already produced their rows); those that did become a
     view have their invocation rows removed from the page, so a family is never listed twice.
     Cage rows, refusals and review items come only from this pass.

No model call is made here (no schema-fallback extractor). A page with no cage_params read
collects nothing and is processed exactly as before.
"""
from __future__ import annotations

import copy
import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def defer_cage_reads(extracted_data: Optional[Dict[str, Any]], collector: List[Dict[str, Any]],
                     invocation: str) -> Dict[str, Any]:
    """Remove cage_params structures from this invocation (kept in ``collector``) and copy
    cage-like callout-only reads into it. Returns the invocation's remaining data."""
    from .parametric_dispatcher import _detail_keys, _is_callout_only_cage_view
    keep: List[Any] = []
    for s in (extracted_data or {}).get("structures") or []:
        if isinstance(s, dict) and isinstance(s.get("cage_params"), dict):
            collector.append({"struct": copy.deepcopy(s), "invocation": invocation, "kind": "cage_params"})
            continue
        if _is_callout_only_cage_view(s) and _detail_keys(s):
            collector.append({"struct": copy.deepcopy(s), "invocation": invocation, "kind": "callouts_only"})
        keep.append(s)
    out = dict(extracted_data or {})
    out["structures"] = keep
    return out


def markup_notes(comments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """PDF comments in the cage_params evidence form (``verbatim`` / ``authority``)."""
    from .pdf_comments import describe
    return [{"verbatim": describe(c), "text": c.get("text"), "author": c.get("author"), "date": c.get("date"),
             "authority": "MARKUP", "evidence_view": "PDF comment"} for c in comments if c.get("text")]


def run_page_cage_pass(collector: List[Dict[str, Any]], page_bars: List[Any], *, job_id: str,
                       page_number: int, page_map: Optional[Dict[str, Any]],
                       engine_review: Optional[List[Dict[str, Any]]],
                       comments: Optional[List[Dict[str, Any]]] = None,
                       pdf_path: Any = None) -> Tuple[List[Any], Dict[str, Any]]:
    """Solve every deferred cage read of the page together. Returns (page bars, summary).

    ``comments``: the page's PDF comments (src/pdf_comments.read_pdf_comments). Each cage read carries
    them as ``cage_params["_markup_notes"]`` (MARKUP evidence, never DESIGN)."""
    from .bar_takeoff import convert_barlist_to_records
    from .parametric_dispatcher import apply_parametric_solvers, associate_cage_views
    from .rebar_calculator import generate_full_barlist

    summary: Dict[str, Any] = {"deferred": len(collector), "cages": 0, "refused": 0,
                               "views_removed_rows": 0, "invocations": sorted({e["invocation"] for e in collector})}
    if not any(e["kind"] == "cage_params" for e in collector):
        return page_bars, summary
    structs = []
    for e in collector:
        s = copy.deepcopy(e["struct"])
        s["page_number"] = page_number
        s["_page_cage_invocation"] = e["invocation"]
        s["_page_cage_kind"] = e["kind"]
        if comments and isinstance(s.get("cage_params"), dict):
            s["cage_params"]["_markup_notes"] = markup_notes(comments)
        structs.append(s)
    associated = associate_cage_views(structs)
    # A callout-only copy that did not become a view of a cage is not this pass's to solve:
    # its own invocation already produced its rows.
    solve = [s for s in associated if s.get("_page_cage_kind") == "cage_params" or s.get("view_of")]
    view_names = {(str(s.get("structure_ref") or ""), str(s.get("structure_label") or ""))
                  for s in solve if s.get("_page_cage_kind") == "callouts_only" and s.get("view_of")}
    if view_names:
        before = len(page_bars)
        page_bars = [b for b in page_bars
                     if (str(getattr(b, "structure_ref", "") or ""), str(getattr(b, "structure_label", "") or ""))
                     not in view_names]
        summary["views_removed_rows"] = before - len(page_bars)
    # Engineering Investigator V1 (src/cage_investigator.py): page evidence, and typed
    # diameter candidates for reads with none, BEFORE the one solve.
    from . import cage_investigator as inv
    inv_mode = inv.mode()
    findings: List[Dict[str, Any]] = []
    steps: List[Dict[str, Any]] = []
    evidence: List[Dict[str, Any]] = []
    if inv_mode != "off":
        evidence = inv.collect_page_evidence(pdf_path, page_number, comments or [], solve)
        steps.append({"step": "collect_evidence", "status": "done"})
        steps.append({"step": "diameter_candidates",
                      "status": "done" if inv.enrich_cage_reads(solve, evidence, findings) else "skipped"})
        steps.append({"step": "typed_overlay_dimensions",
                      "status": "done" if inv.contest_typed_overlays(solve, evidence, findings) else "skipped"})
    try:
        ex = apply_parametric_solvers({"job_id": job_id, "structures": solve}, page_map, param_extractor=None)
    except Exception as exc:  # never lose the page's other rows
        logger.warning("Page %d: page-level cage pass failed (non-fatal): %s", page_number, exc)
        return page_bars, summary
    if inv_mode == "full":
        inv.investigate_solved(ex.get("structures") or [], findings, page_bars, evidence, steps)
        inv.apply_findings_to_rows(ex.get("structures") or [], findings)
    if inv_mode != "off":
        refs = [str(s.get("structure_ref") or s.get("structure_label") or "") for s in ex.get("structures") or []
                if isinstance(s, dict) and not s.get("view_of")
                and (s.get("parametric_plan") or isinstance(s.get("engine_refusal"), dict))]
        summary["investigation"] = inv.report(refs, page_number, evidence, findings, steps)
    for s in ex.get("structures") or []:
        if isinstance(s, dict) and isinstance(s.get("engine_refusal"), dict):
            summary["refused"] += 1
            if engine_review is not None:
                ref = s.get("structure_ref") or s.get("structure_label")
                qs = [f["question"] for f in findings if f.get("question") and f["structure_ref"] == ref]
                engine_review.append({"job_id": job_id, "page_number": page_number, **s["engine_refusal"],
                                      **({"investigation_questions": qs} if qs else {})})
        if isinstance(s, dict) and s.get("parametric_plan"):
            summary["cages"] += 1
    rows = [s for s in ex.get("structures") or [] if isinstance(s, dict) and not s.get("view_of")]
    if rows:
        cage_records = convert_barlist_to_records(generate_full_barlist({**ex, "structures": rows}), job_id, page_number)
        page_bars = list(page_bars) + list(cage_records)
        summary["records"] = len(cage_records)
    logger.info("Page %d: page-level cage pass — %d deferred read(s) from %s → %d cage(s), %d refused, "
                "%d duplicate view row(s) removed", page_number, summary["deferred"], summary["invocations"],
                summary["cages"], summary["refused"], summary["views_removed_rows"])
    return page_bars, summary
