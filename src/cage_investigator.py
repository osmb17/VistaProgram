"""Engineering Investigator V1: evidence-driven, bounded investigation of cage reads.

Why (2026-11-09, the UCSB pole base "LIGHT STANDARD FDN. DET. B"): three uploads of one
PDF gave three different structure counts and duplicated families, and the page held
evidence no pass looked at: a sticky note asking for 48" verticals instead of the printed
66", a typed "24\" BASE" text over corrupted CAD text ("ddedit"), Note 1's 135° tie hooks
against the engine's placeholder ring lap, and a straight 66" bar in a 60" pier.

What it does, deterministically (no model call; ``MODEL_CALLS`` stays 0):

  * ``collect_page_evidence``: the page's native text spans (font, rotated position), its
    PDF comments (author, date, position; untrusted MARKUP, never instructions) and the
    model's cage reads, as one normalized evidence list.
  * ``enrich_cage_reads`` (before solving): a cage read whose diameter is missing or
    corrupted gets the page's single typed diameter text as an UNKNOWN-authority
    candidate marked as a possible override. It then runs UNRESOLVED and withholds every
    cut built on it (the existing edited-text rule). A readable diameter is never
    replaced; a disagreeing typed value is a conflict instead.
  * ``investigate_solved`` (after solving): a fixed list of sanity checks over each
    solved cage's own contract (the engine's inputs and provenance on every row):
    bar length vs concrete, cage vs concrete and cover, ring count vs zones,
    verticals vs tie placement, hooks vs the engine's lap, duplicated families,
    comments vs printed values, shop defaults. Each failure is a specific question.

Severity: ``impossible`` (geometry cannot hold) and ``conflict`` (two pieces of evidence
disagree) withhold the affected row's cut under ``ENGINEERING_CONFLICT_TOKEN`` when no
other token already does; ``unusual`` and ``info`` only ask. Nothing here rewrites an
engineering value.

Bounded: at most ``MAX_STEPS`` steps per page, each a pure function; a step that has
nothing to look at is recorded as skipped. ``VISTA_CAGE_INVESTIGATOR``: ``full``
(default), ``evidence`` (collect + enrich only, no checks) or ``off``.
"""
from __future__ import annotations

import logging
import math
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

ENGINEERING_CONFLICT_TOKEN = "engineering_conflict"
MAX_STEPS = 13     # 3 before the solve, 6 per cage, 1 across cages; +1 on 2026-11-11 for the typed-overlay step
MODEL_CALLS = 0
_SEVERE = ("impossible", "conflict")
_CLASSIC = "classic_engine_row"
_VERTS, _RINGS, _BRACES = "rule_cage_verticals", "rule_cage_hoops_standard", "rule_cage_rack_braces"
BAR_DIA_IN = {"#3": 0.375, "#4": 0.5, "#5": 0.625, "#6": 0.75, "#7": 0.875, "#8": 1.0,
              "#9": 1.128, "#10": 1.27, "#11": 1.41, "#14": 1.693, "#18": 2.257}


def mode() -> str:
    m = (os.environ.get("VISTA_CAGE_INVESTIGATOR") or "full").strip().lower()
    return m if m in ("full", "evidence", "off") else "full"


# ── evidence ──────────────────────────────────────────────────────────────────

class _Ids:
    def __init__(self, prefix: str) -> None:
        self.prefix, self.n = prefix, 0

    def __call__(self) -> str:
        self.n += 1
        return f"{self.prefix}{self.n}"


def _span_evidence(pdf_path: Optional[Path], page_number: int, new_id) -> List[Dict[str, Any]]:
    """Native text spans of one page, positioned in the displayed (rotated) frame."""
    if not pdf_path:
        return []
    try:
        import fitz
        doc = fitz.open(str(pdf_path))
        page = doc[page_number - 1]
    except Exception as exc:  # unreadable PDF: no text-layer evidence, not a failed run
        logger.warning("cage_investigator: no text layer for page %d (%s)", page_number, exc)
        return []
    rot = page.rotation_matrix
    out = []
    rasters, hidden = _raster_and_hidden_text(page)
    layout: Dict[str, Any] = page.get_text("dict")  # type: ignore[assignment]
    for block in layout.get("blocks") or []:
        for line in block.get("lines") or []:
            for span in line.get("spans") or []:
                text = " ".join(str(span.get("text") or "").split())
                if not text:
                    continue
                raw = fitz.Rect(span["bbox"])
                r = raw * rot
                attrs = {"font": span.get("font"), "size": round(float(span.get("size") or 0), 1)}
                mid = fitz.Point((raw.x0 + raw.x1) / 2, (raw.y0 + raw.y1) / 2)
                if any(img.contains(mid) for img in rasters) and not any(h.contains(mid) for h in hidden):
                    # visible text drawn on top of a raster drawing: it cannot be part of the
                    # scanned sheet, so somebody typed it onto the PDF afterwards
                    attrs["over_raster_image"] = True
                out.append({"id": new_id(), "kind": "text_layer", "page": page_number, "text": text,
                            "location": [round(v, 1) for v in (r.x0, r.y0, r.x1, r.y1)],
                            "authority": "UNKNOWN",
                            "uncertainty": "typed PDF text: shows what the sheet says, not who added it or when",
                            "attributes": attrs})
    return out


def _raster_and_hidden_text(page: Any) -> Tuple[List[Any], List[Any]]:
    """(rects of raster images covering 5% of the page or more, rects of invisible
    text such as an OCR layer), both in the page's unrotated frame. Empty on any failure."""
    rasters: List[Any] = []
    hidden: List[Any] = []
    try:
        import fitz
        area = abs(page.rect.width * page.rect.height) or 1.0
        for img in page.get_images(full=True):
            for rect in page.get_image_rects(img[0]) or []:
                if abs(rect.width * rect.height) >= 0.05 * area:
                    rasters.append(fitz.Rect(rect))
        if rasters:
            hidden = [fitz.Rect(t["bbox"]) for t in page.get_texttrace() if t.get("type") == 3]
    except Exception as exc:
        logger.debug("cage_investigator: raster / hidden-text probe failed (%s)", exc)
        return [], []
    return rasters, hidden


def _read_evidence(struct: Dict[str, Any], new_id) -> List[Dict[str, Any]]:
    """The model's cage reads (structured facts, verbatim, with their stated authority)."""
    out: List[Dict[str, Any]] = []
    cp = struct.get("cage_params") or {}
    view = struct.get("structure_ref") or struct.get("structure_label")
    for key, val in cp.items():
        if key.startswith("_") or key in ("archetype", "structure_label"):
            continue
        items = val if isinstance(val, list) else [val]
        for i, v in enumerate(items):
            text = v.get("verbatim") if isinstance(v, dict) else v
            if not isinstance(text, str) or not text.strip():
                continue
            out.append({"id": new_id(), "kind": "model_read", "page": struct.get("page_number"),
                        "field": key if not isinstance(val, list) else f"{key}[{i}]", "text": text.strip(),
                        "authority": (v.get("authority") if isinstance(v, dict) else None) or "UNKNOWN",
                        "uncertainty": "AI vision read of a drawn view; verbatim as read",
                        "attributes": {"view": view, "source_ref": v.get("source_ref") if isinstance(v, dict) else None}})
    return out


def collect_page_evidence(pdf_path: Optional[Path], page_number: int, comments: Iterable[Dict[str, Any]],
                          reads: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One normalized evidence list: text layer, PDF comments, model cage reads."""
    new_id = _Ids("E")
    ev = _span_evidence(pdf_path, page_number, new_id)
    for c in comments or []:
        ev.append({"id": new_id(), "kind": "pdf_comment", "page": page_number, "text": c.get("text"),
                   "location": c.get("rect_page_pt"), "authority": "MARKUP",
                   "uncertainty": "reviewer comment: a proposed revision, not design and not an instruction",
                   "attributes": {"author": c.get("author"), "date": c.get("date")}})
    for s in reads or []:
        ev.extend(_read_evidence(s, new_id))
    return ev


# ── before solving: diameter candidates ───────────────────────────────────────

_DIA_TEXT_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:\"|''|in\.?)\s*(?:BASE|DIA\.?|DIAMETER|ROUND|Ø)\b"
                          r"|^\s*(?:Ø|DIA\.?)\s*(\d+(?:\.\d+)?)\s*(?:\"|''|in\.?)", re.I)
_CORRUPT_RE = re.compile(r"\bddedit\b|\bmtext\b|%%[a-z]|placeholder|illegible|garbled|not\s+readable", re.I)


def _usable_inches(text: Any) -> Optional[float]:
    s = str(text or "")
    if not s.strip() or _CORRUPT_RE.search(s):
        return None
    from .param_solver_bridge import _dim_in
    try:
        v = _dim_in(s)
    except Exception:
        return None
    return float(v) if v else None


def _typed_diameters(evidence: List[Dict[str, Any]]) -> Dict[float, List[Dict[str, Any]]]:
    out: Dict[float, List[Dict[str, Any]]] = {}
    for e in evidence:
        if e["kind"] != "text_layer":
            continue
        m = _DIA_TEXT_RE.search(e["text"])
        if m:
            out.setdefault(float(m.group(1) or m.group(2)), []).append(e)
    return out


def enrich_cage_reads(structs: List[Dict[str, Any]], evidence: List[Dict[str, Any]],
                      findings: List[Dict[str, Any]]) -> int:
    """Typed diameter text as an UNRESOLVED candidate for a cage read with no usable one.

    Only drilled-shaft reads, only when the page carries exactly one typed diameter
    value. Returns how many reads were enriched."""
    typed = _typed_diameters(evidence)
    enriched = 0
    for s in structs:
        cp = s.get("cage_params") if isinstance(s, dict) else None
        if not isinstance(cp, dict) or cp.get("archetype") != "drilled_shaft_cage" or s.get("view_of"):
            continue
        raw_hd = cp.get("hole_diameter")
        hd: Dict[str, Any] = raw_hd if isinstance(raw_hd, dict) else {}
        read = hd.get("verbatim")
        read_in = _usable_inches(read)
        ref = s.get("structure_ref") or s.get("structure_label")
        if read and _CORRUPT_RE.search(str(read)):
            findings.append(_finding("corrupted_cad_text", "info", "hole_diameter", ref,
                                     f"the drawn diameter text reads \"{read}\" — corrupted CAD text, not a dimension",
                                     None, []))
        elif read and _CORRUPT_RE.search(str(hd.get("source_ref") or "")):
            findings.append(_finding("corrupted_cad_text", "info", "hole_diameter", ref,
                                     f"the diameter read \"{read}\" sits by corrupted CAD text "
                                     f"({hd.get('source_ref')})", None, []))
        if len(typed) != 1:
            if len(typed) > 1 and read_in is None:
                findings.append(_finding("diameter_text_ambiguous", "conflict", "hole_diameter", ref,
                                         "the page carries several typed diameters: "
                                         + ", ".join(f'{v:g}"' for v in typed),
                                         "Which diameter applies to this cage?",
                                         [e["id"] for es in typed.values() for e in es]))
            continue
        value, spans = next(iter(typed.items()))
        ids = [e["id"] for e in spans]
        span = spans[0]
        if read_in is not None:
            if abs(read_in - value) > 0.5:
                findings.append(_finding("diameter_text_disagrees", "conflict", "hole_diameter", ref,
                                         f"the cage read gives {read_in:g}\" but typed text on the page says "
                                         f"\"{span['text']}\"", "Which diameter governs?", ids))
            continue
        cp["hole_diameter"] = {
            "verbatim": span["text"], "authority": "UNKNOWN",
            "source_ref": (f"PDF text layer, typed text \"{span['text']}\" ({span['attributes'].get('font')}) — "
                           f"possible override of the drawn dimension, found by the investigator"),
            "candidates": [], "_investigator": {"evidence": ids, "replaced": read or ""}}
        findings.append(_finding("diameter_from_typed_text", "unusual", "hole_diameter", ref,
                                 f"no readable drawn diameter; typed text \"{span['text']}\" gives {value:g}\" — used "
                                 f"as an unverified candidate, every cut built on it withheld",
                                 f"Is the cage diameter {value:g}\"? The drawn dimension text is unreadable and "
                                 f"\"{span['text']}\" is typed text that may have been added later.", ids))
        enriched += 1
    return enriched


# ── before solving: dimensions typed over a raster drawing ────────────────────

_OVERLAY_FIELDS = ("cage_depth", "cage_length", "hole_diameter", "section_width", "section_depth")
_OVERLAY_MAX_SPANS = 25      # more visible text than this is the sheet's own text layer, not an overlay


def contest_typed_overlays(structs: List[Dict[str, Any]], evidence: List[Dict[str, Any]],
                           findings: List[Dict[str, Any]]) -> int:
    """A cage dimension whose value is typed text placed on top of a raster drawing was added
    to the PDF after the drawing was made. A read that calls it DESIGN (or gives no authority)
    is corrected to MARKUP, so the contract treats it as an unaccepted markup: the cuts built
    on it are withheld until a reviewer accepts it. The value is not changed and nothing is
    applied. A read that cites an approval is left as read and only questioned.

    Skipped when the page has many visible spans over the image (a real text layer).
    Returns how many dimensions were corrected."""
    from .cage_dimension_referent import read_dimensions
    overlays = [e for e in evidence if e["kind"] == "text_layer" and (e.get("attributes") or {}).get("over_raster_image")]
    if not overlays or len(overlays) > _OVERLAY_MAX_SPANS:
        return 0
    typed: List[Tuple[float, Dict[str, Any]]] = [(r["value_in"], e) for e in overlays for r in read_dimensions(e["text"])]
    if not typed:
        return 0
    changed = 0
    for s in structs:
        cp = s.get("cage_params") if isinstance(s, dict) else None
        if not isinstance(cp, dict):
            continue
        ref = s.get("structure_ref") or s.get("structure_label")
        for field in _OVERLAY_FIELDS:
            raw = cp.get(field)
            obj: Dict[str, Any] = dict(raw) if isinstance(raw, dict) else {"verbatim": raw}
            lead = next((r for r in read_dimensions(obj.get("verbatim")) if r["role"] == "extent"), None)
            if lead is None:
                continue
            spans = [e for v, e in typed if abs(v - lead["value_in"]) < 0.01]
            if not spans:
                continue
            ids = [e["id"] for e in spans]
            text = spans[0]["text"]
            authority = str(obj.get("authority") or "").upper()
            question = (f"Who added the typed \"{text}\" and is it approved? It is text placed on top of the "
                        f"drawing image, not part of the drawing.")
            if authority in ("MARKUP", "APPROVED_REVISION"):
                findings.append(_finding("typed_overlay_dimension", "info", field, ref,
                                         f"{field} {lead['verbatim']} is typed text over the drawing image "
                                         f"(read as {authority})", question if authority != "MARKUP" else None, ids))
                continue
            obj.update(authority="MARKUP",
                       source_ref=(f"PDF text layer: typed text \"{text}\" placed over the raster drawing "
                                   f"({spans[0]['attributes'].get('font')}) — added after the drawing was made"
                                   + (f"; read as: {obj.get('source_ref')}" if obj.get("source_ref") else "")))
            obj["_investigator"] = {"evidence": ids, "read_authority": authority or "none"}
            cp[field] = obj
            findings.append(_finding("typed_overlay_dimension", "unusual", field, ref,
                                     f"{field} {lead['verbatim']} was read as {authority or 'a plain value'}, but it is "
                                     f"typed text over the drawing image — treated as an unaccepted MARKUP",
                                     question, ids))
            changed += 1
    return changed


# ── after solving: sanity checks over each cage's own contract ────────────────

def _finding(check: str, severity: str, field: str, structure: Any, statement: str,
             question: Optional[str], evidence: List[str], rows: Iterable[str] = ()) -> Dict[str, Any]:
    return {"check": check, "severity": severity, "field": field, "structure_ref": structure,
            "statement": statement, "question": question, "evidence": list(evidence), "rows": list(rows)}


def _contract(struct: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any], List[Dict[str, Any]]]:
    rows = [c for c in struct.get("rebar_callouts") or [] if isinstance(c, dict) and isinstance(c.get(_CLASSIC), dict)]
    if not rows:
        return {}, {}, []
    p = rows[0][_CLASSIC]
    return dict(p.get("inputs") or {}), dict(p.get("provenance") or {}), rows


def _rule(c: Dict[str, Any]) -> str:
    return str(((c.get(_CLASSIC) or {}).get("row") or {}).get("source_rule") or "")


def _notes_text(struct: Dict[str, Any]) -> str:
    cp = struct.get("cage_params") or {}
    parts = [str(n) for n in (cp.get("notes") or []) + (cp.get("cover_notes") or [])]
    callouts = list(struct.get("rebar_callouts") or [])
    for view in ((struct.get("cage_views") or {}).get("views") or []):
        vcp = view.get("cage_params") or {}
        parts += [str(n) for n in (vcp.get("notes") or [])]
        callouts += list(view.get("model_callouts") or [])
    for entry in list(cp.get("rings") or []) + callouts:
        if isinstance(entry, dict):                  # a read's own words about the ties
            parts += [str(entry.get(k) or "") for k in ("verbatim", "notes", "evidence_text")]
    return " ".join(parts)


def _check_lengths(inputs, prov, ref, out, ev_ids):
    depth = inputs.get("cage_depth_ft") or inputs.get("cage_length_ft")
    vl = prov.get("vert_length_in") or {}
    if not depth or not vl:
        return "skipped"
    depth_in = float(depth) * 12
    printed = vl.get("printed_in")
    markup = vl.get("markup_in")
    if printed not in (None, "") and float(printed) > depth_in + 0.5:
        out.append(_finding("bar_longer_than_concrete", "impossible", "vert_length_in", ref,
                            f"a straight {float(printed):g}\" vertical is printed, but the concrete is {depth_in:g}\" deep",
                            f"The callout prints {float(printed):g}\" verticals in {depth_in:g}\" of concrete. "
                            f"Is the bar hooked or projecting, or is the length wrong?", ev_ids, [_VERTS]))
    if markup not in (None, ""):
        out.append(_finding("comment_revises_printed_value", "conflict", "vert_length_in", ref,
                            f"{vl.get('markup_evidence')} — a proposed revision of the printed "
                            f"{float(printed or 0):g}\"; not applied",
                            f"Is the vertical length the printed {float(printed or 0):g}\" or the commented "
                            f"{float(markup):g}\"? (The comment is markup, not an engineer's revision.)",
                            ev_ids, [_VERTS]))
    return "done"


def _check_section(inputs, ref, out):
    d_ft, cover = inputs.get("hole_diameter_ft"), inputs.get("cover_in")
    if d_ft in (None, "") or cover in (None, ""):
        return "skipped"
    d_in, cover = float(d_ft) * 12, float(cover)
    hoop = d_in - 2 * cover
    vbar = BAR_DIA_IN.get(str(inputs.get("vert_bar_size")), 0.0)
    rbar = BAR_DIA_IN.get(str(inputs.get("ring_bar_size")), 0.0)
    n = int(inputs.get("vert_count") or 0)
    if hoop <= 2 * (rbar + vbar):
        out.append(_finding("cage_does_not_fit", "impossible", "cover_in", ref,
                            f"{d_in:g}\" concrete less 2 × {cover:g}\" cover leaves a {hoop:g}\" hoop",
                            "The cover or the diameter is wrong: which?", [], [_VERTS, _RINGS]))
    elif n and vbar and math.pi * (hoop - 2 * rbar - vbar) / n < 2 * vbar:
        out.append(_finding("verticals_too_close", "unusual", "vert_count", ref,
                            f"{n} {inputs.get('vert_bar_size')} on a {hoop:g}\" hoop leave less than two bar "
                            f"diameters between bars", "Is the vertical count right for this diameter?", [], [_VERTS]))
    return "done"


def _ring_positions(inputs) -> Optional[Tuple[List[float], float]]:
    sched = str(inputs.get("ring_schedule") or "").strip()
    depth = inputs.get("cage_depth_ft")
    if not sched or depth in (None, ""):
        return None
    try:
        from vistadetail.engine.rules.cage_rules import _read_ring_schedule, ring_positions
        zones = _read_ring_schedule(sched).zones
        run = float(depth) * 12 - float(inputs.get("top_clear_in") or 3) - float(inputs.get("bot_clear_in") or 3)
        return [float(pos) for pos, _, _ in ring_positions(zones, run)], run
    except Exception:
        return None


def _check_rings(inputs, prov, rows, ref, out):
    placed = _ring_positions(inputs)
    ring_rows = [c for c in rows if _rule(c) == _RINGS]
    if not placed or not ring_rows:
        return "skipped"
    pos, run = placed
    qty = sum(int(c.get("quantity") or 0) for c in ring_rows)
    if qty and qty != len(pos):
        out.append(_finding("ring_count_mismatch", "conflict", "ring_schedule", ref,
                            f"the ring row lists {qty} but the schedule places {len(pos)}",
                            "How many ties?", [], [_RINGS]))
    if (prov.get("ring_schedule") or {}).get("class") == "UNRESOLVED":
        top = float(inputs.get("top_clear_in") or 0)
        out.append(_finding("ring_count_derived", "unusual", "ring_schedule", ref,
                            f"{len(pos)} ties: placed from {top:g}\" below the top to {top + max(pos):g}\" "
                            f"(run {run:g}\"); the drawing states the zones, not the count",
                            f"Is the tie count {len(pos)}? (The last tie sits {run - max(pos):g}\" above the "
                            f"bottom clearance.)", [], [_RINGS]))
    return "done"


def _check_verts_vs_ties(inputs, prov, ref, out):
    placed = _ring_positions(inputs)
    vl = prov.get("vert_length_in") or {}
    if not placed:
        return "skipped"
    pos, _run = placed
    top = float(inputs.get("top_clear_in") or 0)
    lowest_tie = top + max(pos)
    for label, length in (("printed", vl.get("printed_in")), ("commented", vl.get("markup_in"))):
        if length in (None, ""):
            continue
        if float(length) + top < lowest_tie - 0.5:
            out.append(_finding("ties_below_verticals", "conflict", "vert_length_in", ref,
                                f"with {float(length):g}\" ({label}) verticals starting at the top tie, the ties "
                                f"below {float(length) + top:g}\" wrap no vertical (lowest tie at {lowest_tie:g}\")",
                                f"If the verticals are {float(length):g}\", where do they sit, and do the lower "
                                f"ties stay?", [], [_VERTS, _RINGS]))
    return "done"


_HOOK_NOTE_RE = re.compile(r"\b(90|135|180)\s*(?:°|deg(?:ree)?s?)?\s*hook", re.I)


def _check_hooks(struct, rows, ref, out):
    m = _HOOK_NOTE_RE.search(_notes_text(struct))
    ring_rows = [c for c in rows if _rule(c) == _RINGS]
    if not m or not ring_rows:
        return "skipped"
    for c in ring_rows:
        fw = (c.get(_CLASSIC) or {}).get("fabrication_withheld") or {}
        if fw.get("placeholder_lap_in"):
            out.append(_finding("hook_note_vs_lap", "conflict", "ring_lap_in", ref,
                                f"the notes print {m.group(1)}° hooks at the tie ends, but the ring estimate adds the "
                                f"engine's {float(fw['placeholder_lap_in']):g}\" placeholder lap",
                                f"Are the ties hooked hoops ({m.group(1)}° hooks each end, no lap splice)? The "
                                f"estimate below is a lapped ring and will be wrong if so.", [], [_RINGS]))
    return "done"


def _check_shop_defaults(prov, ref, out):
    shop = sorted(f for f, pv in prov.items() if isinstance(pv, dict) and pv.get("class") == "COMPANY_STANDARD"
                  and f.startswith("brace"))
    if not shop:
        return "skipped"
    out.append(_finding("shop_default_braces", "info", "brace_count", ref,
                        "rack braces come from the shop standard (" + ", ".join(shop) + "), not the drawing",
                        "Add the shop's standard rack braces to this cage?", [], [_BRACES]))
    return "done"


def _check_duplicates(structs, page_bars, out):
    """Two rows for one family: within one cage (same rule, size and count twice), or a
    cage-like generic structure on the page restating a cage's family (a second read of
    the same cage that association did not join)."""
    from .parametric_dispatcher import _CAGE_KIND_RE
    cage_fams: Dict[Tuple[str, int], str] = {}
    for s in structs:
        if not isinstance(s, dict) or s.get("view_of"):
            continue
        ref = str(s.get("structure_ref") or s.get("structure_label") or "")
        seen = set()
        for c in s.get("rebar_callouts") or []:
            if not isinstance(c, dict) or not isinstance(c.get(_CLASSIC), dict):
                continue
            key = (_rule(c), str(c.get("bar_size")), int(c.get("quantity") or 0))
            if key in seen and key[2]:
                out.append(_finding("duplicate_family", "conflict", "rows", ref,
                                    f"{key[2]} {key[1]} ({key[0]}) listed twice in one cage",
                                    "Is this family listed twice?", [], [key[0]]))
            seen.add(key)
            cage_fams[(key[1], key[2])] = ref
    if not cage_fams:
        return "skipped"
    flagged = set()
    for b in page_bars:
        if getattr(b, _CLASSIC, None):
            continue
        fam = (str(getattr(b, "bar_size", "")), int(getattr(b, "quantity", 0) or 0))
        label = f"{getattr(b, 'structure_ref', '') or ''} {getattr(b, 'structure_label', '') or ''}".strip()
        if fam in cage_fams and _CAGE_KIND_RE.search(label) and (label, fam) not in flagged:
            flagged.add((label, fam))
            out.append(_finding("family_restated_outside_cage", "conflict", "rows", label,
                                f"{fam[1]} {fam[0]} under \"{label}\" repeats a family of cage \"{cage_fams[fam]}\"",
                                f"Is \"{label}\" a second read of cage \"{cage_fams[fam]}\"? If so its rows are "
                                f"duplicates.", [], []))
    return "done"


def investigate_solved(structs: List[Dict[str, Any]], findings: List[Dict[str, Any]],
                       page_bars: Iterable[Any] = (), evidence: Optional[List[Dict[str, Any]]] = None,
                       steps: Optional[List[Dict[str, Any]]] = None) -> None:
    """Run the post-solve checks over every solved cage; append findings and steps."""
    steps = steps if steps is not None else []
    comment_ids = [e["id"] for e in evidence or [] if e["kind"] == "pdf_comment"]
    for s in structs:
        if not isinstance(s, dict) or s.get("view_of"):
            continue
        inputs, prov, rows = _contract(s)
        if not rows:
            continue
        ref = s.get("structure_ref") or s.get("structure_label")
        for name, fn in (("bar_length_vs_concrete", lambda: _check_lengths(inputs, prov, ref, findings, comment_ids)),
                         ("cage_vs_concrete_and_cover", lambda: _check_section(inputs, ref, findings)),
                         ("ring_count_vs_zones", lambda: _check_rings(inputs, prov, rows, ref, findings)),
                         ("verticals_vs_tie_placement", lambda: _check_verts_vs_ties(inputs, prov, ref, findings)),
                         ("hooks_vs_notes", lambda: _check_hooks(s, rows, ref, findings)),
                         ("shop_defaults", lambda: _check_shop_defaults(prov, ref, findings))):
            if len(steps) >= MAX_STEPS:
                steps.append({"step": name, "structure_ref": ref, "status": "stopped: step budget"})
                return
            steps.append({"step": name, "structure_ref": ref, "status": fn()})
    if len(steps) < MAX_STEPS:
        steps.append({"step": "duplicated_families", "status": _check_duplicates(structs, list(page_bars), findings)})


def apply_findings_to_rows(structs: List[Dict[str, Any]], findings: List[Dict[str, Any]]) -> int:
    """Each finding's question on the rows it affects. A severe finding withholds a row's
    cut under ENGINEERING_CONFLICT_TOKEN when nothing else withholds it already."""
    touched = 0
    for s in structs:
        if not isinstance(s, dict) or s.get("view_of"):
            continue
        ref = s.get("structure_ref") or s.get("structure_label")
        mine = [f for f in findings if f["structure_ref"] == ref and f.get("question") and f["rows"]]
        for c in s.get("rebar_callouts") or []:
            payload = c.get(_CLASSIC) if isinstance(c, dict) else None
            if not isinstance(payload, dict):
                continue
            for f in (f for f in mine if _rule(c) in f["rows"]):
                text = f"investigation ({f['severity']}): {f['question']}"
                reasons = str(c.get("needs_review_reason") or "")
                if text in reasons:
                    continue
                if f["severity"] in _SEVERE and not payload.get("fabrication_withheld"):
                    payload["fabrication_withheld"] = {"token": ENGINEERING_CONFLICT_TOKEN, "field": f["field"],
                                                       "why": f["statement"]}
                    text = f"{ENGINEERING_CONFLICT_TOKEN}: {f['statement']} | {text}"
                c["needs_review_reason"] = " | ".join(x for x in (reasons, text) if x)
                c["needs_review"] = True
                payload["needs_review"] = True
                touched += 1
    return touched


def report(structure_refs: List[str], page_number: int, evidence: List[Dict[str, Any]],
           findings: List[Dict[str, Any]], steps: List[Dict[str, Any]]) -> Dict[str, Any]:
    used = {i for f in findings for i in f["evidence"]}
    for n, f in enumerate(findings, 1):
        f.setdefault("id", f"F{n}")
    return {"page_number": page_number, "structures": structure_refs, "mode": mode(),
            "budget": {"max_steps": MAX_STEPS, "steps_used": len(steps), "model_calls": MODEL_CALLS},
            "steps": steps, "findings": findings,
            "questions": [f"{f['structure_ref']}: {f['question']}" for f in findings if f.get("question")],
            "evidence": [e for e in evidence if e["kind"] != "model_read" or e["id"] in used] if evidence else [],
            "evidence_counts": {k: sum(1 for e in evidence if e["kind"] == k)
                                for k in ("text_layer", "pdf_comment", "model_read")}}
