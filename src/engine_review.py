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
    partial = [(it, _cage_families(it)) for it in items if it.get("withholds_bars", True) is False]
    kept: List[Any] = []
    for bar in bars:
        g = (lambda k: getattr(bar, k, None)) if not isinstance(bar, dict) else bar.get
        # Items that record an absence (e.g. REINFORCEMENT_NOT_SHOWN) never own
        # bars: a row another pass read for that structure is evidence, not a
        # conflict, and a loose name match must not strip a neighbour's rows.
        owner = next((it for it in items if it.get("withholds_bars", True)
                      and same_structure(it, g("page_number"), g("structure_ref"), g("structure_label"))), None)
        if owner is not None:
            owner.setdefault("cross_pass_rows", []).append(_bar_summary(bar))
            continue
        verdict = None if g("classic_engine_row") else next(
            (v for it, fams in partial
             if same_structure(it, g("page_number"), g("structure_ref"), g("structure_label"))
             for v in [_second_read(g, it, fams)] if v), None)
        if verdict is None:
            kept.append(bar)
            continue
        it, kind, family = verdict
        if kind == "duplicate":
            it.setdefault("cross_pass_rows", []).append({**_bar_summary(bar), "duplicate_of": family})
            continue
        it.setdefault("unresolved_rows", []).append({**_bar_summary(bar), "possible_duplicate_of": family})
        _hold_possible_duplicate(bar, it, family)
        kept.append(bar)
    for it in items:
        rows = it.get("cross_pass_rows") or []
        if rows and it.get("withholds_bars", True) is False:
            it["cross_pass_conflict"] = True
            it["conflict_note"] = (
                f"another extraction pass read {len(rows)} callout(s) this cage already lists; they are "
                "kept here as a second observation of the same bars and are not counted again")
        elif rows:
            it["cross_pass_conflict"] = True
            it["conflict_note"] = (
                f"another extraction pass produced {len(rows)} row(s) for this cage; they are withheld "
                "too and kept here as a conflicting observation — release requires an explicit resolution "
                "and inputs that pass validation and the engine")
        it["fabrication_rows"] = 0
        it["approval_ready"] = False
    return kept, items


# ── A second read of a PARTLY solved cage (``withholds_bars`` False) ────────────────────────
# Such a cage keeps its own rows, so nothing above touches a generic read of the same cage:
# its verticals were listed twice, both cut-ready (integration review 2026-11-19, #58 + #63).
# Association needs the structure's identity AND the bar family; page and bar size never suffice.
POSSIBLE_DUPLICATE_TOKEN = "possible_cage_duplicate"
_LONGITUDINAL_RE = re.compile(r"\bvert|\blongitudinal|\blong\.?\s+bars?\b|\bmain\s+bars?\b", re.I)
_TRANSVERSE_RE = re.compile(r"\b(?:cross\s*)?(?:ties?|hoops?|rings?|spirals?|stirrups?)\b", re.I)
_OTHER_MEMBER_RE = re.compile(r"\bmats?\b|\beach\s+way\b|\be\.?\s?w\.?(?=\W|$)|\bgrid\b|\bdowels?\b|\bslab\b|"
                              r"\bwalls?\b|\bt\s*&\s*b\b|\btop\s+and\s+bottom\b", re.I)
_TRANSVERSE_SHAPES = frozenset({"ring", "circular_hoop", "rectangular_hoop", "spiral", "tie", "stirrup"})
_MIN_CALLOUT_CHARS = 6


def _size_key(size: Any) -> str:
    return re.sub(r"\D", "", str(size or ""))


def _cage_families(item: Dict[str, Any]) -> List[Dict[str, str]]:
    """The bar families the cage's own read quoted: family, source field, bar size, callout text."""
    out = []
    for v in extracted_values(item):
        field = str(v.get("field") or "")
        family = ("longitudinal" if re.match(r"(vertical|longitudinal)", field) else
                  "transverse" if re.match(r"(ring|tie|spiral|hoop)", field) else "")
        if family:
            out.append({"family": family, "field": field, "size": _size_key(v.get("bar_size")),
                        "text": _norm(v.get("verbatim"))})
    return out


def _row_family(g: Any) -> str:
    """longitudinal / transverse / other (another member's steel) / '' (the row does not say)."""
    text = " ".join(str(g(k) or "") for k in ("location", "description", "evidence_text"))
    lon = bool(_LONGITUDINAL_RE.search(text))
    tra = bool(_TRANSVERSE_RE.search(text)) or str(g("shape_type") or g("bar_shape") or "") in _TRANSVERSE_SHAPES
    if lon != tra:
        return "longitudinal" if lon else "transverse"
    return "other" if not lon and _OTHER_MEMBER_RE.search(text) else ""


def _second_read(g: Any, item: Dict[str, Any], families: List[Dict[str, str]]) -> Optional[Tuple[Dict[str, Any], str, str]]:
    """Is this row (same structure as partly solved cage ``item``) another read of the cage's bars?

    Returns (item, "duplicate", field) when it quotes the very callout the cage consumed for
    that family, (item, "possible", family) when the family matches in other words -- or the
    row names no family and carries a cage bar size -- and None for independent steel."""
    family, size, text = _row_family(g), _size_key(g("bar_size")), _norm(g("evidence_text"))
    if family == "other" or not families:
        return None
    same = [f for f in families if not family or f["family"] == family]
    quoted = next((f for f in same if len(text) >= _MIN_CALLOUT_CHARS and f["text"] == text
                   and (not f["size"] or not size or f["size"] == size)), None)
    if quoted:
        return item, "duplicate", quoted["field"]
    if family:
        return (item, "possible", family) if same else None
    hit = next((f for f in families if size and f["size"] == size), None)
    return (item, "possible", hit["family"]) if hit else None


def _hold_possible_duplicate(bar: Any, item: Dict[str, Any], family: str) -> None:
    """Keep the row for review but never cut-ready (src/fabrication_gate.py blanks its cut)."""
    cage = item.get("structure_label") or item.get("structure_ref") or "a cage"
    note = (f"{POSSIBLE_DUPLICATE_TOKEN}: may be a second read of the {family} bars \"{cage}\" already "
            f"lists (that cage is only partly solved) — cut withheld until a reviewer confirms it is separate steel")
    get = bar.get if isinstance(bar, dict) else (lambda k: getattr(bar, k, None))
    reason = " | ".join(x for x in (str(get("needs_review_reason") or "").strip(), note) if x)
    for k, v in (("needs_review", True), ("needs_review_reason", reason)):
        if isinstance(bar, dict):
            bar[k] = v
        else:
            setattr(bar, k, v)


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
