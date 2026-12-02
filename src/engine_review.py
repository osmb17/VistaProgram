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



# ── held rows for refused structures (2026-12-02) ─────────────────────────────
# A structure the engine refused used to give the estimator NOTHING. Now every bar family
# whose size was read becomes a held row: size, a printed count or none, shape and spacing as
# read, never a cut length, restricted by ``engine_refused`` with the refusal as the question.

REFUSAL_HELD_TOKEN = "engine_refused"
_NO_ROWS_STATUSES = {"REINFORCEMENT_NOT_SHOWN", "TRANSVERSE_WITHHELD"}   # an absence / already partly listed
_CUT_FIELDS = ("length", "cut_length", "cut_length_raw", "cut_length_final", "estimated_cut_length",
               "fabricator_cut_length")


def _held_bar(size: str, qty: Any, shape: str, spacing: Any, location: str, evidence: str, reason: str) -> Dict[str, Any]:
    bar = {"quantity": qty, "bar_size": size, "bar_type": "fixed_qty", "bar_mark": "auto",
           "bar_shape": shape, "bend_type": shape, "spacing": spacing or None,
           "location": location, "description": f"{location} (held: the engine refused this structure)".strip(),
           "evidence_text": evidence, "hook_left": "none", "hook_right": "none",
           "needs_review": True, "needs_review_reason": f"{REFUSAL_HELD_TOKEN}: {reason}"}
    for f in _CUT_FIELDS:
        bar[f] = None
    return bar


def _bars_from_callouts(item: Dict[str, Any], reason: str) -> List[Dict[str, Any]]:
    from .rebar_calculator import _SIZED_RE, _is_non_rebar_hardware_callout
    out = []
    for c in item.get("withheld_callouts") or []:
        size = str(c.get("bar_size") or "").replace(" ", "")
        if not isinstance(c, dict) or not _SIZED_RE.fullmatch(size) or _is_non_rebar_hardware_callout(c):
            continue
        try:
            qty = int(c["quantity"]) if str(c.get("quantity") or "").strip() else None
        except (TypeError, ValueError):
            qty = None
        out.append(_held_bar(size, qty, str(c.get("shape_type") or c.get("bar_shape") or "straight"),
                             c.get("spacing"), str(c.get("location") or ""),
                             str(c.get("evidence_text") or c.get("verbatim") or ""), reason))
    return out


def _bars_from_cage_params(item: Dict[str, Any], reason: str) -> List[Dict[str, Any]]:
    from .param_solver_bridge import _first_mat, _size_field, _stated_count
    from .rebar_calculator import _SIZED_RE
    cp = item.get("cage_params") if isinstance(item.get("cage_params"), dict) else {}
    out = []
    for key, shape, label in (("vertical_bars", "straight", "verticals"), ("longitudinal_bars", "straight", "longitudinals"),
                              ("rings", "ring", "hoops / spiral"), ("ties", "closed_tie", "ties")):
        fam = _first_mat(cp.get(key))
        if not fam:
            continue
        size = str(_size_field(fam) or "").replace(" ", "")
        if not _SIZED_RE.fullmatch(size):
            continue
        qty = _stated_count(fam) if key in ("vertical_bars", "longitudinal_bars") else None
        verb = str(fam.get("verbatim") or "")
        if key == "rings" and "SPIRAL" in verb.upper():
            shape = "spiral"
        out.append(_held_bar(size, qty, shape, fam.get("spacing"), label, verb, reason))
    return out


_TRANSVERSE_SHAPES = {"ring", "spiral", "closed_tie", "circular_hoop", "rectangular_hoop", "tie", "stirrup", "hoop"}


def _family_key(page: Any, size: Any, shape: Any) -> tuple:
    s = str(shape or "").strip().lower()
    kind = "transverse" if s in _TRANSVERSE_SHAPES else "u_bar" if s == "u_bar" else "long"
    try:
        page = int(float(page))
    except (TypeError, ValueError):
        page = str(page or "")
    return (page, str(size or "").replace(" ", "").upper(), kind)


def add_refusal_held_rows(bars: List[Any], items: List[Dict[str, Any]], job_id: str) -> List[Any]:
    """bars + one held row per bar family read on each refused structure that has no rows.

    Sources: the reader's own callouts kept on the refusal, else the refused cage read.
    Skipped: absence records, partly listed cages, structures that already have rows (any
    pass), and families with no bar size read. Sets ``held_rows`` on each item it fills."""
    from .bar_takeoff import convert_barlist_to_records
    out = list(bars)

    def g(b, k):
        return b.get(k) if isinstance(b, dict) else getattr(b, k, None)

    seen = {_family_key(g(b, "page_number"), g(b, "bar_size"), g(b, "bar_shape")) for b in out}
    for it in items or []:
        if it.get("status") in _NO_ROWS_STATUSES or it.get("withholds_bars", True) is False:
            continue
        page = it.get("page_number")
        if any(same_structure(it, (getattr(b, "page_number", None) if not isinstance(b, dict) else b.get("page_number")),
                              (getattr(b, "structure_ref", None) if not isinstance(b, dict) else b.get("structure_ref")),
                              (getattr(b, "structure_label", None) if not isinstance(b, dict) else b.get("structure_label")))
               for b in out):
            continue
        reason = str(it.get("reason") or it.get("status") or "refused").strip()
        held = _bars_from_callouts(it, reason) or _bars_from_cage_params(it, reason)
        # One held row per bar family per page: another pass (or another refused read of the
        # same bars, e.g. a pile table and a plan read as "cages") may already list it.
        # Families within ONE read are all kept (a slab's two #4 directions); only a family
        # already listed by another pass or another refused read is dropped.
        held = [b for b in held if _family_key(page, b["bar_size"], b["bar_shape"]) not in seen]
        seen.update(_family_key(page, b["bar_size"], b["bar_shape"]) for b in held)
        if not held:
            continue
        entry = {"structure_ref": it.get("structure_ref"), "structure_label": it.get("structure_label"), "bars": held}
        recs = convert_barlist_to_records([entry], job_id, int(page or 1))
        for r in recs:            # never a cut, whatever the converter derived
            for f in ("length", "cut_length", "cut_length_raw", "cut_length_final", "estimated_cut_length",
                      "fabricator_cut_length"):
                if hasattr(r, f):
                    setattr(r, f, None)
            if REFUSAL_HELD_TOKEN not in (r.needs_review_reason or ""):
                r.needs_review_reason = f"{REFUSAL_HELD_TOKEN}: {reason}" + (f" | {r.needs_review_reason}" if r.needs_review_reason else "")
            r.needs_review = True
        out.extend(recs)
        it["held_rows"] = len(recs)
    return out
