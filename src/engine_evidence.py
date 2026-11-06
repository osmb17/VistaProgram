"""
Drawing evidence for engine-generated (parametric) barlist rows.

When the parametric dispatcher replaces or augments a structure's Vision
callouts with rows from a deterministic engine (vista_engine_adapter
templates), those rows are *computed*, not read. Their text ("@18oc EW ...")
is an engineering description, not drawing evidence. This module links each
engine row back to the drawing text that actually governs it, or says that
no defensible link exists.

Design rules
------------
* Evidence travels in its own key (``DRAWING_EVIDENCE_KEY``). It is never
  written into ``evidence_text`` / ``notes`` / ``location`` of a callout,
  because rebar_calculator reads those fields for quantity and shape
  decisions. Only ``convert_barlist_to_records`` maps it to the BarRecord's
  EvidenceText / BBox / source_evidence columns.
* Only drawing-read sources are used: the structure's own Vision callouts
  (text + bbox + source_evidence) and, when no Vision callout matches, the
  verbatim text the schema extraction recorded as OBSERVED for bar_size.
  Model notes, engine notes and company defaults are never evidence.
* A row matches a source only on bar size AND spacing (or, for counted rows
  without spacing, bar size AND an explicitly stated quantity). A stated
  top/bottom layer must not conflict. Anything weaker is not a match.
* One distinct source -> MATCHED. Several distinct sources -> AMBIGUOUS,
  unless the row explicitly covers both layers (T&B / double mat) and the
  candidates are its layers. No source -> UNAVAILABLE. AMBIGUOUS and
  UNAVAILABLE rows get no evidence text or bbox and are flagged for review.
* A bbox is kept only when it is a valid [x, y, w, h] on the record's page.
* Rectangular cage tie rows only: when Vision split the tie note over two
  lines ('#4 CLOSED STIRRUPS @ 12" O.C.' / '& (2) WITHIN TOP 5" OF PIER'),
  the one unambiguous continuation line is cited too, with the union bbox
  (`_with_band_continuation`). Circular cage rows never take this path.
"""
from __future__ import annotations

import copy
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

DRAWING_EVIDENCE_KEY = "drawing_evidence"

MATCHED = "MATCHED"
AMBIGUOUS = "AMBIGUOUS"
UNAVAILABLE = "UNAVAILABLE"

REASON_UNAVAILABLE = "engine_row_evidence_unavailable"
REASON_AMBIGUOUS = "engine_row_evidence_ambiguous"
REASON_NO_LOCATION = "engine_row_evidence_location_unavailable"
REASON_PAGE_MISMATCH = "engine_row_evidence_page_mismatch"

_SIZE_RE = re.compile(r"#\s*(\d{1,2})\b")
_ROW_SPACING_RE = re.compile(r"@\s*(\d+(?:\.\d+)?)\s*(?:\"|''|in\b|inch(?:es)?\b|oc\b|o\.c\.?)", re.I)
_TEXT_SPACING_RE = re.compile(r"#\s*\d{1,2}\s*@\s*(\d+(?:\.\d+)?)\s*(?:\"|''|in\b|o\.?c\.?)?", re.I)
_PLAIN_SPACING_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:\"|''|in\.?|inch(?:es)?|o\.?c\.?)?\s*$", re.I)
_BOTH_RE = re.compile(r"\bT\s*&\s*B\b|\btop\s*(?:&|and)\s*bot(?:tom|t)?\b|\bdouble[\s\-]*mat\b|\beach\s+mat\b|\bEM\b", re.I)
_TOP_RE = re.compile(r"\btop\b", re.I)
_BOT_RE = re.compile(r"\bbot(?:tom|t)?\b", re.I)
_PAGE_FRAME_RE = re.compile(r"^page_(\d+):")
_ENGINE_SOURCE_PREFIXES = ("vista_engine", "parametric", "cage_engine", "rect_cage_engine")


# ── small parsers ─────────────────────────────────────────────────────────

def _norm_size(raw: Any) -> Optional[str]:
    s = str(raw or "").strip()
    m = _SIZE_RE.search(s) or re.fullmatch(r"(\d{1,2})", s)
    return f"#{int(m.group(1))}" if m else None


def _spacing_in(raw: Any) -> Optional[float]:
    """Spacing in inches from a structured spacing field ("18in", '18"', "1'-6\"")."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw) if raw > 0 else None
    s = str(raw).strip()
    m = _PLAIN_SPACING_RE.match(s)
    if m:
        v = float(m.group(1))
        return v if v > 0 else None
    try:
        from .param_extract import normalize_dim
        v = normalize_dim(s)
    except Exception:
        v = None
    return float(v) if v and v > 0 else None


def _layer(text: str) -> Optional[str]:
    t = text or ""
    if _BOTH_RE.search(t):
        return "both"
    top, bot = bool(_TOP_RE.search(t)), bool(_BOT_RE.search(t))
    if top and bot:
        return "both"
    if top:
        return "top"
    if bot:
        return "bottom"
    return None


def valid_bbox(raw: Any) -> Optional[List[float]]:
    """[x, y, w, h] with finite, non-negative origin and positive size, else None."""
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        vals = [float(v) for v in raw]
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in vals):
        return None
    x, y, w, h = vals
    if x < 0 or y < 0 or w <= 0 or h <= 0:
        return None
    return vals


def _bbox_page(callout: Dict[str, Any]) -> Optional[int]:
    """Page number of the callout's row_bbox frame, from its coordinate provenance."""
    for prov in callout.get("_coordinate_provenance") or []:
        if not isinstance(prov, dict):
            continue
        if not str(prov.get("pointer") or "").endswith("/row_bbox"):
            continue
        m = _PAGE_FRAME_RE.match(str(prov.get("target_frame") or ""))
        if m:
            return int(m.group(1))
    return None


def _is_engine_callout(callout: Dict[str, Any]) -> bool:
    src = str(callout.get("source") or "").lower()
    return (src.startswith(_ENGINE_SOURCE_PREFIXES) or bool(callout.get("parametric_plan"))
            or isinstance(callout.get("classic_engine_row"), dict))


# ── sources ───────────────────────────────────────────────────────────────

def collect_sources(struct: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Drawing-read evidence sources of one structure, captured BEFORE the
    dispatcher replaces its callouts. Vision callouts first, then the schema
    extraction's OBSERVED bar_size text (no bbox)."""
    sources: List[Dict[str, Any]] = []
    for idx, c in enumerate(struct.get("rebar_callouts") or []):
        if not isinstance(c, dict) or _is_engine_callout(c):
            continue
        text = str(c.get("evidence_text") or "").strip()
        if not text:
            continue
        size = _norm_size(c.get("bar_size")) or _norm_size(text)
        spacing = _spacing_in(c.get("spacing"))
        if spacing is None:
            m = _TEXT_SPACING_RE.search(text)
            spacing = float(m.group(1)) if m else None
        qty = c.get("quantity")
        try:
            qty = int(qty) if qty not in (None, "") else None
        except (TypeError, ValueError):
            qty = None
        sources.append({
            "kind": "vision_callout",
            "callout_index": idx,
            "text": text,
            "bbox": valid_bbox(c.get("row_bbox")),
            "page": _bbox_page(c),
            "size": size,
            "spacing_in": spacing,
            "quantity": qty,
            "layer": _layer(str(c.get("location") or "")),
            "source_evidence": copy.deepcopy([e for e in (c.get("source_evidence") or []) if isinstance(e, dict)]),
        })
    px = struct.get("param_extraction") if isinstance(struct.get("param_extraction"), dict) else {}
    prov = px.get("provenance") if isinstance(px.get("provenance"), dict) else {}
    ev = px.get("evidence") if isinstance(px.get("evidence"), dict) else {}
    if prov.get("bar_size") == "OBSERVED" and str(ev.get("bar_size") or "").strip():
        text = str(ev["bar_size"]).strip()
        m = _TEXT_SPACING_RE.search(text)
        sources.append({
            "kind": "param_extraction",
            "callout_index": None,
            "text": text,
            "bbox": None,
            "page": None,
            "size": _norm_size(text),
            "spacing_in": float(m.group(1)) if m else None,
            "quantity": None,
            "layer": _layer(text),
            "source_evidence": [],
        })
    return sources


# ── matching ──────────────────────────────────────────────────────────────

def _row_text(row: Dict[str, Any]) -> str:
    return " ".join(str(row.get(k) or "") for k in ("description", "notes", "location"))


def _candidates(row: Dict[str, Any], sources: Sequence[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], str]:
    size = _norm_size(row.get("bar_size"))
    if not size:
        return [], ""
    text = _row_text(row)
    m = _ROW_SPACING_RE.search(text)
    row_spacing = float(m.group(1)) if m else None
    try:
        row_qty = int(row.get("quantity") or 0)
    except (TypeError, ValueError):
        row_qty = 0
    if row_spacing is not None:
        basis = "bar_size+spacing"
        cands = [s for s in sources if s["size"] == size and s["spacing_in"] is not None
                 and abs(s["spacing_in"] - row_spacing) < 1e-6]
    else:
        basis = "bar_size+stated_quantity"
        cands = [s for s in sources if s["size"] == size and s["spacing_in"] is None
                 and s["quantity"] and s["quantity"] == row_qty]
    row_layer = _layer(text)
    if row_layer in ("top", "bottom"):
        cands = [s for s in cands if s["layer"] in (row_layer, "both", None)]
    return cands, basis


def _distinct(cands: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen, out = set(), []
    for s in cands:
        key = (s["text"], tuple(s["bbox"]) if s["bbox"] else None)
        if key not in seen:
            seen.add(key)
            out.append(s)
    return out


def match_row(row: Dict[str, Any], sources: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """The drawing-evidence record for one engine row (never raises)."""
    vision = [s for s in sources if s["kind"] == "vision_callout"]
    cands, basis = _candidates(row, vision)
    if not cands:
        cands, basis = _candidates(row, [s for s in sources if s["kind"] != "vision_callout"])
    cands = _distinct(cands)
    row_layer = _layer(_row_text(row))
    status = UNAVAILABLE
    chosen: List[Dict[str, Any]] = []
    if len(cands) == 1:
        status, chosen = MATCHED, cands
    elif len(cands) > 1:
        layers = {s["layer"] for s in cands}
        if row_layer == "both" and layers and layers <= {"top", "bottom", "both"}:
            status, chosen = MATCHED, cands
        else:
            status = AMBIGUOUS
    entries: List[Dict[str, Any]] = []
    for s in cands:
        base = {"engine_match": status, "match_basis": basis, "chosen": s in chosen,
                "evidence_source": s["kind"], "callout_index": s["callout_index"], "page": s["page"]}
        if s["source_evidence"]:
            for e in s["source_evidence"]:
                entries.append({**e, **base, "chosen": bool(e.get("chosen", True)) and s in chosen})
        else:
            entries.append({"source_kind": s["kind"], "text": s["text"],
                            "bbox_xywh": s["bbox"], **base})
    bboxes = {tuple(s["bbox"]) for s in chosen if s["bbox"]}
    pages = {s["page"] for s in chosen if s["page"] is not None}
    return {
        "status": status,
        "match_basis": basis if cands else "",
        "text": " | ".join(dict.fromkeys(s["text"] for s in chosen)) if chosen else "",
        "bbox": list(next(iter(bboxes))) if len(bboxes) == 1 and all(s["bbox"] for s in chosen) else None,
        "page": next(iter(pages)) if len(pages) == 1 else None,
        "source_evidence": entries,
    }


def attach(rows: List[Dict[str, Any]], sources: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Copies of `rows` with DRAWING_EVIDENCE_KEY set.

    Classic cage-engine rows are included (they were excluded when this module
    was introduced, which left every cage row with the engine's own wording as
    "evidence" and no link to the drawing). The same rules apply to them: a
    vertical row links to "VERTICAL REBAR 18#4" only on bar size AND the stated
    count; anything weaker is UNAVAILABLE/AMBIGUOUS and flagged. Their geometry
    is never touched -- only the evidence key is added."""
    out = []
    for row in rows:
        if not isinstance(row, dict):
            out.append(row)
            continue
        r = dict(row)
        if _is_shop_standard_item(r):
            r[DRAWING_EVIDENCE_KEY] = _shop_item_evidence()
        else:
            ev = match_row(r, sources)
            if _is_rect_tie_row(r):
                ev = _with_band_continuation(ev, sources)
            r[DRAWING_EVIDENCE_KEY] = ev
        out.append(r)
    return out


# ── rectangular cage ties: the band clause on the next drawn line ─────────

RECT_TIE_RULE = "rule_rect_cage_ties"
BAND_CONTINUATION = "band_continuation"
_CONJUNCTION_RE = re.compile(r"^\s*(?:&|\+|and\b|plus\b)", re.I)
_BAND_RE = re.compile(r"\bwithin\s+(?:the\s+)?(?:top|bot(?:tom|t)?)\b", re.I)


def _is_rect_tie_row(row: Dict[str, Any]) -> bool:
    """True only for the Classic Rectangular Cage closed-tie row. Circular cage
    rows (rings, spirals, verticals) and every other engine row are excluded."""
    payload = row.get("classic_engine_row")
    return isinstance(payload, dict) and str((payload.get("row") or {}).get("source_rule") or "") == RECT_TIE_RULE


def _is_continuation_line(base: Dict[str, Any], cand: Dict[str, Any]) -> bool:
    """`cand` reads as the drawn line right under `base`'s tie note.

    Text: it opens with a conjunction ('&', '+', AND, PLUS) and states a
    top/bottom band ("WITHIN TOP 5\""), carries no spacing of its own and no
    different bar size. Geometry: same page, left edges aligned within one line
    height, and its top within half a line above / one line below `base`'s
    bottom edge. A box is required on both: without one, adjacency is unknown."""
    if cand is base or cand["kind"] != "vision_callout" or not cand["bbox"]:
        return False
    if cand["spacing_in"] is not None or cand["size"] not in (None, base["size"]):
        return False
    if cand["page"] != base["page"]:
        return False
    text = cand["text"]
    if not (_CONJUNCTION_RE.match(text) and _BAND_RE.search(text)):
        return False
    bx, by, _bw, bh = base["bbox"]
    cx, cy, _cw, ch = cand["bbox"]
    line = max(bh, ch)
    gap = cy - (by + bh)
    return abs(cx - bx) <= line and -0.5 * line <= gap <= line


def _with_band_continuation(ev: Dict[str, Any], sources: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Extend a MATCHED rectangular tie row's evidence with its band clause.

    Vision often splits one drawn tie note over two callouts (G07: '#4 CLOSED
    STIRRUPS @ 12" O.C.' / '& (2) WITHIN TOP 5" OF PIER'). The row matched the
    first on size + spacing; the second is what the engine's extra top ties come
    from, so the row should quote both. The join happens only when the row
    matched exactly one Vision callout with a box, that callout does not already
    state a band, and exactly ONE other callout is its continuation line
    (`_is_continuation_line`). Otherwise `ev` is returned unchanged. Only
    evidence fields change: text, union bbox, match_basis, source_evidence."""
    if ev.get("status") != MATCHED:
        return ev
    chosen = [e for e in ev.get("source_evidence") or [] if e.get("chosen")]
    idxs = {e.get("callout_index") for e in chosen}
    if len(idxs) != 1 or any(e.get("evidence_source") != "vision_callout" for e in chosen):
        return ev
    (idx,) = idxs
    bases = [s for s in sources if s["kind"] == "vision_callout" and s["callout_index"] == idx]
    if len(bases) != 1:
        return ev
    base = bases[0]
    if not base["bbox"] or ev.get("bbox") != base["bbox"] or _BAND_RE.search(base["text"]):
        return ev
    conts = _distinct([s for s in sources if _is_continuation_line(base, s)])
    if len(conts) != 1:
        return ev
    cont = conts[0]
    bx, by, bw, bh = base["bbox"]
    cx, cy, cw, ch = cont["bbox"]
    x0, y0 = min(bx, cx), min(by, cy)
    union = [x0, y0, max(bx + bw, cx + cw) - x0, max(by + bh, cy + ch) - y0]
    basis = f"{ev.get('match_basis') or ''}+{BAND_CONTINUATION}"
    extra = {"engine_match": MATCHED, "match_basis": basis, "chosen": True, "evidence_source": cont["kind"],
             "callout_index": cont["callout_index"], "page": cont["page"], "evidence_role": BAND_CONTINUATION}
    if cont["source_evidence"]:
        added = [{**e, **extra} for e in cont["source_evidence"]]
    else:
        added = [{"source_kind": cont["kind"], "text": cont["text"], "bbox_xywh": cont["bbox"], **extra}]
    out = dict(ev)
    out.update(text=f"{ev.get('text') or base['text']} {cont['text']}", bbox=union, match_basis=basis,
               source_evidence=list(ev.get("source_evidence") or []) + added)
    return out


def _is_shop_standard_item(row: Dict[str, Any]) -> bool:
    """True when the row EXISTS only because of a company standard -- its count
    is a COMPANY_STANDARD assumption on its own engine rule (e.g. cage rack
    braces, brace_count). Such a row is not a drawing item, so it must never
    cite drawing text: on G07 a 2 #4 rack-brace row otherwise matched the tie
    note "& (2) WITHIN TOP 5\" OF PIER" on size + stated count alone."""
    payload = row.get("classic_engine_row")
    if not isinstance(payload, dict):
        return False
    rule = str((payload.get("row") or {}).get("source_rule") or "")
    for a in payload.get("assumptions") or []:
        if not isinstance(a, dict):
            continue
        field = str(a.get("field") or "")
        if (str(a.get("class") or "").upper() == "COMPANY_STANDARD"
                and (field == "count" or field.endswith("_count"))
                and (not a.get("affects") or rule in (a.get("affects") or []))):
            return True
    return False


def _shop_item_evidence() -> Dict[str, Any]:
    return {"status": UNAVAILABLE, "match_basis": "company_standard_item", "text": "", "bbox": None,
            "page": None, "source_evidence": []}


# ── BarRecord mapping ─────────────────────────────────────────────────────

def record_fields(ev: Dict[str, Any], page_number: Optional[int]) -> Tuple[str, Optional[List[float]], List[Dict[str, Any]], List[str]]:
    """(evidence_text, bbox, source_evidence, review_reasons) for a BarRecord.
    Generated engine text is never returned as evidence."""
    status = ev.get("status")
    entries = [dict(e) for e in (ev.get("source_evidence") or []) if isinstance(e, dict)]
    if status == MATCHED:
        reasons: List[str] = []
        bbox = valid_bbox(ev.get("bbox"))
        page = ev.get("page")
        if bbox is not None and page is not None and page_number is not None and int(page) != int(page_number):
            bbox = None
            reasons.append(REASON_PAGE_MISMATCH)
        if bbox is None:
            reasons.append(REASON_NO_LOCATION)
        return str(ev.get("text") or ""), bbox, entries, reasons
    if status == AMBIGUOUS:
        return "", None, entries, [REASON_AMBIGUOUS]
    return "", None, entries, [REASON_UNAVAILABLE]
