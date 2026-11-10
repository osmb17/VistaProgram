"""
Engine review items: cages withheld from fabrication, and keeping them withheld.

A cage whose model-extracted inputs were blocked (INPUT_BLOCKED) or that the Classic
engine refused (ENGINE_REFUSED) produces no barlist rows; the dispatcher records an
``engine_refusal`` review item instead (src/parametric_dispatcher.py).

The pipeline can read the same page more than once (per-region crops, a quality-gated
whole-page recovery pass, a second pass on governing detail pages) and keeps whichever
pass scores better. Without reconciliation, a cage withheld in one pass could still get
bars from another pass — the more favourable read silently wins. ``reconcile_withheld_cages``
closes that: any bar that belongs to a withheld cage is withheld too, recorded on the
review item as a conflicting observation, and nothing is released automatically. Release
needs an explicit resolution (a re-run whose inputs pass validation and the engine).

Identity is not page alone: a bar belongs to a withheld cage when it is on the same page
and its structure reference/label names the same structure (normalised containment), or,
on any page, when both the structure reference and label match exactly after
normalisation (a governing detail re-read on another sheet).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

_NON_ALNUM = re.compile(r"[^A-Z0-9]+")


def _norm(text: Any) -> str:
    return _NON_ALNUM.sub("", str(text or "").upper())


def _names(ref: Any, label: Any) -> List[str]:
    return [n for n in (_norm(ref), _norm(label)) if n]


def same_structure(item: Dict[str, Any], page_number: Any, ref: Any, label: Any) -> bool:
    """Does (page, ref, label) name the cage of review ``item``?"""
    a = _names(item.get("structure_ref"), item.get("structure_label"))
    b = _names(ref, label)
    if not a or not b:
        return False
    ia, ib = _norm(item.get("structure_ref")), _norm(ref)
    la, lb = _norm(item.get("structure_label")), _norm(label)
    if ia and ib and ia == ib and la and lb and la == lb:
        return True                                   # exact identity, any page
    if page_number != item.get("page_number"):
        return False
    if ia and ib and ia == ib:
        return True
    # Same page: a name on one side is contained in a name on the other side (labels
    # vary between passes, e.g. "DRILLED PIER FOOTING-RBP" vs "Drilled Pier Footing - RBP (…)").
    # Short names (< 4 chars, e.g. "P1") never match by containment, and neither do
    # bare view words: a read labelled only "PLAN VIEW" is not the owner of
    # "Detail B (Plan View)"'s rows (2026-11-08, pole-base job).
    return any(x in y or y in x for x in a for y in b
               if len(x) >= 4 and len(y) >= 4 and x not in _GENERIC_NAMES and y not in _GENERIC_NAMES)


_GENERIC_NAMES = frozenset({"PLANVIEW", "PLAN", "SECTION", "SECTIONVIEW", "ELEVATION", "TOPVIEW", "SIDEVIEW",
                            "DETAIL", "TYPICAL", "TYPICALDETAIL", "VIEW"})


def _bar_summary(bar: Any) -> Dict[str, Any]:
    g = (lambda k: getattr(bar, k, None)) if not isinstance(bar, dict) else bar.get
    cer = g("classic_engine_row") or {}
    return {
        "bar_mark": g("bar_mark"), "bar_size": g("bar_size"), "quantity": g("quantity"),
        "cut_length": g("cut_length_final") or g("cut_length"), "bar_shape": g("bar_shape"),
        "structure_ref": g("structure_ref"), "structure_label": g("structure_label"),
        "page_number": g("page_number"), "needs_review": g("needs_review"),
        "needs_review_reason": g("needs_review_reason"), "evidence_text": g("evidence_text"),
        "engine": "classic" if cer else "model_callout",
        "engine_inputs": cer.get("inputs"), "provenance": cer.get("provenance"),
        "dimension_authority": cer.get("dimension_authority"),
    }


def reconcile_withheld_cages(bars: List[Any], items: List[Dict[str, Any]]) -> Tuple[List[Any], List[Dict[str, Any]]]:
    """
    Withhold every bar that belongs to a withheld cage, whichever pass produced it.

    Returns (kept_bars, items). Withheld bars are summarised on their review item under
    ``cross_pass_rows`` (with the other pass's engine inputs, provenance and authority),
    so the conflicting observation is preserved; ``cross_pass_conflict`` is set and the
    item stays not approval-ready with zero fabrication rows. Unrelated bars are untouched.
    """
    if not items:
        return list(bars), items
    items = unique_items(items)
    kept: List[Any] = []
    for bar in bars:
        g = (lambda k: getattr(bar, k, None)) if not isinstance(bar, dict) else bar.get
        # Items that record an absence (e.g. REINFORCEMENT_NOT_SHOWN) never own
        # bars: a row another pass read for that structure is evidence, not a
        # conflict, and a loose name match must not strip a neighbour's rows.
        owner = next((it for it in items if it.get("withholds_bars", True)
                      and same_structure(it, g("page_number"), g("structure_ref"), g("structure_label"))), None)
        if owner is None:
            kept.append(bar)
            continue
        owner.setdefault("cross_pass_rows", []).append(_bar_summary(bar))
    for it in items:
        rows = it.get("cross_pass_rows") or []
        if rows:
            it["cross_pass_conflict"] = True
            it["conflict_note"] = (
                f"another extraction pass produced {len(rows)} row(s) for this cage; they are withheld "
                "too and kept here as a conflicting observation — release requires an explicit resolution "
                "and inputs that pass validation and the engine")
        it["fabrication_rows"] = 0
        it["approval_ready"] = False
    return kept, items


def unique_items(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Collapse duplicates produced when the same page is re-extracted with the same result."""
    seen, out = set(), []
    for it in items:
        key = (it.get("page_number"), _norm(it.get("structure_ref")), it.get("status"), it.get("reason"))
        if key not in seen:
            seen.add(key)
            out.append(it)
    return out


def extracted_values(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The model's original cage observations, verbatim with authority and source reference."""
    params = item.get("cage_params") or (item.get("param_extraction") or {}).get("params") or {}
    out: List[Dict[str, Any]] = []
    for key, val in params.items():
        if key == "_markup_notes":                   # PDF comments (MARKUP), src/pdf_comments.py
            out += [{"field": f"pdf_comment[{i}]", "verbatim": v.get("verbatim"), "authority": "MARKUP",
                     "source_ref": "PDF comment"} for i, v in enumerate(val or []) if isinstance(v, dict)]
            continue
        if key in ("archetype", "structure_label", "notes", "cover_notes") or str(key).startswith("_"):
            continue
        if isinstance(val, dict) and "verbatim" in val:
            out.append({"field": key, "verbatim": val.get("verbatim"), "authority": val.get("authority"),
                        "source_ref": val.get("source_ref")})
        elif isinstance(val, list):
            for i, v in enumerate(val):
                if isinstance(v, dict):
                    out.append({"field": f"{key}[{i}]", "verbatim": v.get("verbatim"),
                                "bar_size": v.get("bar_size"), "spacing": v.get("spacing"),
                                "source_ref": v.get("evidence_view")})
        elif isinstance(val, str) and val.strip():
            out.append({"field": key, "verbatim": val, "authority": None, "source_ref": None})
    return out


def describe(items: List[Dict[str, Any]], has_bars: bool = False) -> str:
    """One readable message for the review UI: what was withheld, why, and from what."""
    items = unique_items(items)
    # Cage-only jobs keep their exact wording; slab/pad items (2026-10-23) use "structure(s)".
    noun = "cage(s)" if all(str(it.get("plan_code") or "").startswith("CAGE") for it in items) else "structure(s)"
    head = (f"{len(items)} {noun} withheld from fabrication for detailer review"
            if has_bars else
            f"No fabrication rows were produced: {len(items)} {noun} withheld for detailer review")
    parts = [head + "."]
    for it in items:
        vals = "; ".join(
            f"{v['field']} \"{v.get('verbatim') or v.get('bar_size') or ''}\""
            + (f" ({v['authority']}" if v.get("authority") else " (")
            + (f", {v['source_ref']})" if v.get("source_ref") else ")")
            for v in extracted_values(it)) or "none recorded"
        withheld = len(it.get("withheld_callouts") or []) + len(it.get("cross_pass_rows") or [])
        parts.append(
            f"Page {it.get('page_number')}: {it.get('structure_label') or it.get('structure_ref')} "
            f"[{it.get('plan_code')}] — {it.get('status')}: {it.get('reason')}. "
            f"Extracted values: {vals}. Withheld rows: {withheld}"
            + (" (includes rows from another extraction pass)" if it.get("cross_pass_conflict") else "")
            + ". Approval: not approval-ready.")
    parts.append("Details: engine_review.csv / engine_review.json.")
    return " ".join(parts)
