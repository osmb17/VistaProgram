"""Report-only cross-view relationship graph (PRO Phase 1).

Builds reinforcement *observations* from already-extracted evidence (saved
vision structures, transcribed schedule cells, optional reference lines) and
classifies how pairs of observations MAY relate across drawing views.

Contract:
  * Pure and side-effect free. Inputs are deep-copied; nothing in the
    barlist path (bar_takeoff / rebar_calculator / pipeline / export) is
    imported, called or changed. The graph never merges, never deduplicates
    and never changes a quantity, mark, size, dimension or review flag.
  * No model calls. Only evidence that already exists is read.
  * Evidence is preserved verbatim. Every parsed field records where it came
    from: "printed" (parsed from the callout text), "model" (the vision
    model's structured answer or its location wording, i.e. interpretation),
    "transcribed" (a human transcription of printed text) or "reference".
  * View identity is only assigned when the structure names exactly one
    view. A structure that names several views ("PLAN VIEW / TRANSVERSE
    SECTION") leaves the per-callout view unresolved.
  * Coordinates stay in the frame they were produced in. A page-relative box
    is produced only from a coordinate_frames.Frame chain that reaches a
    PAGE_RASTER_PIXELS ancestor; otherwise page_bbox is None.

Relationship types: same_family_candidate, different_zone,
complementary_dimension, conflicting_evidence, defined_elsewhere, unresolved.

Safety rules (enforced in classify_pair):
  R1 matching size and spacing alone never yields same_family_candidate;
  R2 matching callout text alone never yields same_family_candidate
     (text equality is recorded as evidence, never counted as support);
  R3 a printed/known top-vs-bottom layer difference is always different_zone;
  R4 a known zone (element/position/direction/location) difference is
     different_zone; a partial zone overlap is unresolved;
  R5 conflicting printed dimensions are kept as conflicting_evidence, both
     values preserved;
  R6 a missing view identity is never guessed; such pairs are unresolved;
  R7 anything not positively supported stays unresolved.
"""
from __future__ import annotations

import copy
import hashlib
import itertools
import json
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA = "cross_view_graph_v1"

REL_SAME = "same_family_candidate"
REL_ZONE = "different_zone"
REL_COMPLEMENT = "complementary_dimension"
REL_CONFLICT = "conflicting_evidence"
REL_DEFINED = "defined_elsewhere"
REL_UNRESOLVED = "unresolved"
RELATIONSHIP_TYPES = (REL_SAME, REL_ZONE, REL_COMPLEMENT, REL_CONFLICT, REL_DEFINED, REL_UNRESOLVED)

PAGE_SPACE = "PAGE_RASTER_PIXELS"


# --------------------------------------------------------------------------- data

@dataclass
class Sourced:
    """A value plus where it came from. ``value`` None means not established."""
    value: Any = None
    source: Optional[str] = None      # printed | model | transcribed | reference | derived
    raw: Optional[str] = None

    def known(self) -> bool:
        return self.value is not None


@dataclass
class View:
    view_id: str
    label: str
    kind: str                          # plan | section | elevation | detail | schedule | unknown
    page: Optional[int]
    established_by: str                # which input field named it


@dataclass
class Observation:
    obs_id: str
    obs_kind: str                      # callout | dimension | schedule_entry | reference_line
    source_id: str
    page: Optional[int]
    view_id: Optional[str]             # None when the drawing does not establish it
    candidate_views: List[str]
    structure_ref: Optional[str]
    evidence_text: Optional[str]       # verbatim
    model_notes: Optional[str]         # verbatim model interpretation, never evidence
    model_location: Optional[str]
    mark: Sourced
    size: Sourced
    spacing_in: Sourced
    printed_quantity: Sourced
    quantity_multiplier: Sourced       # e.g. "TYP. 8 SPOTS"
    model_quantity: Optional[Any]      # model/engine number, kept for comparison only
    layer: Sourced                     # top | bottom | both
    direction: Sourced                 # vertical | horizontal | longitudinal | transverse | each_way
    zone_elements: Sourced             # sorted list of element keywords
    zone_position: Sourced             # top | bottom
    location_tag: Sourced              # side / end / spot identifiers
    printed_dims: List[str]            # ft-in tokens printed in the callout text
    model_dims: Dict[str, Any]         # dim_a.. from the model answer
    length_expression: Sourced         # e.g. L-6in
    descriptor: Sourced                # distinctive printed words (CONT BETWEEN CURB GAPS ...)
    value: Sourced                     # dimension / schedule value
    bbox: Optional[Dict[str, Any]]     # {"xywh", "frame_id", "page_relative"}
    page_bbox: Optional[List[float]]
    reference_trust: Optional[str]
    unresolved: List[str] = field(default_factory=list)


@dataclass
class Relationship:
    rel_id: str
    a: str
    b: str
    type: str
    rule: str
    confidence: str                    # high | medium | low
    evidence: Dict[str, Any]
    reasoning: str
    ambiguity: List[str] = field(default_factory=list)


@dataclass
class QuantityProvenance:
    """Data contract for later phases. Phase 1 never populates adjustments.

    drawing_quantity is what the drawing supports; estimator_adjustment is a
    signed whole number of bars added/removed by an estimator (never applied
    automatically); final_quantity = drawing_quantity + estimator_adjustment.
    """
    drawing_quantity: Optional[int] = None
    estimator_adjustment: int = 0
    final_quantity: Optional[int] = None
    adjustment_reason: Optional[str] = None
    adjustment_source: Optional[str] = None     # dane | shop_rule | customer | unknown

    ADJUSTMENT_SOURCES = ("dane", "shop_rule", "customer", "unknown")

    def validate(self) -> List[str]:
        errs = []
        if not isinstance(self.estimator_adjustment, int) or isinstance(self.estimator_adjustment, bool):
            errs.append("estimator_adjustment must be an int")
        elif self.estimator_adjustment != 0:
            if not self.adjustment_reason:
                errs.append("non-zero adjustment needs adjustment_reason")
            if self.adjustment_source not in self.ADJUSTMENT_SOURCES:
                errs.append("non-zero adjustment needs adjustment_source in %s" % (self.ADJUSTMENT_SOURCES,))
        if self.drawing_quantity is not None and self.final_quantity is not None \
                and isinstance(self.estimator_adjustment, int) \
                and self.final_quantity != self.drawing_quantity + self.estimator_adjustment:
            errs.append("final_quantity must equal drawing_quantity + estimator_adjustment")
        return errs


# --------------------------------------------------------------------------- parsing

_VIEW_KINDS = (("schedule", re.compile(r"\bSCHEDULE\b|\bTABLE\b", re.I)),
               ("plan", re.compile(r"\bPLAN\b", re.I)),
               ("elevation", re.compile(r"\bELEVATION\b", re.I)),
               ("section", re.compile(r"\bSECTION\b", re.I)),
               ("detail", re.compile(r"\bDETAIL\b", re.I)))

_SIZE_RE = re.compile(r"#\s*(\d{1,2})\b")
_MK_RE = re.compile(r"\bMK\.?\s*([A-Z]?\d{2,4}[A-Z]?)\b", re.I)
_LETTER_MARK_RE = re.compile(r"\(\s*([A-Z])\s*\)\s*BARS?\b")
_SPACING_RE = re.compile(r"@\s*(\d+(?:\.\d+)?)\s*(?:\"|IN\b|''|”)?", re.I)
_LEAD_QTY_RE = re.compile(r"^\s*(\d{1,4})\s*(?:MK\b|#)", re.I)
_TOTAL_RE = re.compile(r"\bTOTAL\s+(\d{1,4})\b", re.I)
_SPOTS_RE = re.compile(r"\bTYP\.?\s*(\d{1,3})\s*SPOTS?\b", re.I)
_LENGTH_EXPR_RE = re.compile(r"L\s*=\s*\"?\s*L\s*\"?\s*-\s*(\d+)\s*\"", re.I)
_FTIN_RE = re.compile(r"(\d{1,3})\s*'\s*-?\s*(\d{1,2}(?:\s*\d/\d)?)\s*\"")
_FTIN_DASH_RE = re.compile(r"(?<![\d'#])(\d{1,3})-(\d{1,2}(?:\s*\d/\d)?)(?![\d\"])")

_ELEMENT_WORDS = (("curb", ("curb",)), ("slab", ("slab",)), ("headwall", ("headwall", "wall")),
                  ("ledge", ("ledge",)), ("footing", ("footing", "ftg")),
                  ("side_face", ("side face",)), ("mat", ("mat",)))


def _norm_text(text: Optional[str]) -> str:
    t = (text or "").upper().replace("”", '"').replace("“", '"').replace("’", "'")
    t = re.sub(r"\.\.\.+|…", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def view_kind(label: Optional[str]) -> Optional[str]:
    for kind, rx in _VIEW_KINDS:
        if label and rx.search(label):
            return kind
    return None


def _ftin_token(ft: str, inch: str) -> str:
    return "%d-%s" % (int(ft), re.sub(r"\s+", " ", inch.strip()))


def parse_printed(text: Optional[str]) -> Dict[str, Any]:
    """Parse only what is literally printed in the callout text."""
    t = _norm_text(text)
    out: Dict[str, Any] = {}
    if not t:
        return out
    m = _SIZE_RE.search(t)
    if m:
        out["size"] = "#%d" % int(m.group(1))
    m = _MK_RE.search(t)
    if m:
        out["mark"] = m.group(1).upper()
    else:
        m = _LETTER_MARK_RE.search(t)
        if m:
            out["mark"] = m.group(1)
    m = _SPACING_RE.search(t)
    if m:
        out["spacing_in"] = float(m.group(1))
    m = _LEAD_QTY_RE.search(t) or _TOTAL_RE.search(t)
    if m:
        out["quantity"] = int(m.group(1))
    else:
        m = re.search(r"\b(\d{1,3})\s*#\s*\d{1,2}\b", t)       # "4#6"
        if m:
            out["quantity"] = int(m.group(1))
    m = _SPOTS_RE.search(t)
    if m:
        out["multiplier"] = "TYP. %s SPOTS" % m.group(1)
    if re.search(r"\(\s*T\s*\)|\bTOP\b(?!\s+SUPPORT)", t) and not re.search(r"\bT\s*&\s*B\b", t):
        out["layer"] = "top"
    if re.search(r"\(\s*B\s*\)|\bBOTT(?:OM)?\b", t) and not re.search(r"\bT\s*&\s*B\b", t):
        out["layer"] = "bottom" if "layer" not in out else None
    if re.search(r"\bT\s*&\s*B\b", t):
        out["layer"] = "both"
    if re.search(r"\bE(?:ACH)?\.?\s*W(?:AY)?\b", t):
        out["direction"] = "each_way"
    m = _LENGTH_EXPR_RE.search(t)
    if m:
        out["length_expression"] = "L-%sin" % m.group(1)
    t_dims = _LENGTH_EXPR_RE.sub(" ", t)
    dims = [_ftin_token(a, b) for a, b in _FTIN_RE.findall(t_dims)]
    t_rest = _FTIN_RE.sub(" ", t_dims)
    dims += [_ftin_token(a, b) for a, b in _FTIN_DASH_RE.findall(t_rest)]
    if dims:
        out["dims"] = dims
    desc = []
    if re.search(r"\bCONT\b", t):
        desc.append("CONT")
    m = re.search(r"BETWEEN\s+([A-Z ]+)", t)
    if m:
        desc.append("BETWEEN " + m.group(1).strip())
    if "FULL HT" in t:
        desc.append("FULL HT")
    if re.search(r"\bAT SIDE\b", t):
        desc.append("AT SIDE")
    if desc:
        out["descriptor"] = desc
    return {k: v for k, v in out.items() if v is not None}


def _model_layer(location: str) -> Optional[str]:
    loc = location.lower()
    top = bool(re.search(r"\btop mat\b|\btop layer\b", loc))
    bot = bool(re.search(r"\bbottom mat\b|\bbottom layer\b", loc))
    if top and not bot:
        return "top"
    if bot and not top:
        return "bottom"
    return None


def _model_direction(callout: Dict[str, Any]) -> Optional[str]:
    loc = (callout.get("location") or "").lower()
    if re.search(r"\bvertical\b", loc) and not re.search(r"\bhorizontal\b", loc):
        return "vertical"
    if re.search(r"\bhorizontal\b", loc) and not re.search(r"\bvertical\b", loc):
        return "horizontal"
    return None


def _zone(location: str) -> Tuple[Optional[List[str]], Optional[str]]:
    loc = location.lower()
    els = sorted({name for name, words in _ELEMENT_WORDS
                  if any(re.search(r"\b%s\b" % re.escape(w), loc) for w in words)})
    if len(els) > 1 and "mat" in els:
        els.discard("mat") if isinstance(els, set) else els.remove("mat")
    pos = None
    loc = re.sub(r"\b(?:top|bottom)\s+(?:long\s+side|short\s+end|side|end)\b", " ", loc)
    first_top = re.search(r"\btop\b", loc)
    first_bot = re.search(r"\bbottom\b", loc)
    if first_top and (not first_bot or first_top.start() < first_bot.start()):
        pos = "top"
    elif first_bot:
        pos = "bottom"
    return (els or None), pos


def _location_tag(location: str) -> Optional[str]:
    loc = location.lower()
    for rx, tag in ((r"left (?:short )?end", "left_end"), (r"right (?:short )?end", "right_end"),
                    (r"top long side", "top_long_side"), (r"bottom long side", "bottom_long_side"),
                    (r"opposite (?:long )?side", "opposite_side"), (r"opposite end", "opposite_end")):
        if re.search(rx, loc):
            return tag
    return None


def _spacing_in(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*(?:in|\"|)\s*$", str(raw), re.I)
    return float(m.group(1)) if m else None


def _h(*parts: Any) -> str:
    return hashlib.sha1("\x1f".join(json.dumps(p, sort_keys=True, default=str) for p in parts)
                       .encode()).hexdigest()[:12]


# --------------------------------------------------------------------------- views

def _structure_views(struct: Dict[str, Any], page: Optional[int]) -> Tuple[Optional[View], List[str]]:
    """Return (view, candidate_labels). A view is only returned when the
    structure names views of exactly one kind; several kinds -> unresolved."""
    fields = ("structure_ref", "section_ref", "plan_view_ref", "governing_detail_ref")
    labels: Dict[str, Tuple[str, str]] = {}
    for f in fields:
        raw = struct.get(f)
        if not raw:
            continue
        parts = [x for x in re.split(r"\s+/\s+", str(raw)) if view_kind(x)]
        if len(parts) <= 1:
            parts = [str(raw)]
        for part in parts:
            k = view_kind(part)
            if k:
                labels.setdefault(_norm_text(part), (k, f))
    kinds = {k for k, _ in labels.values()}
    cands = sorted(labels)
    if len(kinds) == 1 and len(cands) >= 1:
        # one view kind; pick the most specific label (longest) and require the
        # others to be contained in it (e.g. "SECTION B-B" and "B-B").
        best = max(cands, key=len)
        if all(c in best or best in c for c in cands):
            kind, f = labels[best]
            vid = "view:p%s:%s" % (page if page is not None else "?", re.sub(r"[^A-Z0-9]+", "-", best).strip("-"))
            return View(vid, best, kind, page, f), cands
    return None, cands


# --------------------------------------------------------------------------- frames

def _page_bbox(xywh: Optional[Sequence[float]], frame: Any) -> Optional[List[float]]:
    if not xywh or frame is None:
        return None
    try:
        from .coordinate_frames import Box
    except ImportError:  # pragma: no cover - running as a script
        from src.coordinate_frames import Box  # type: ignore
    if frame.ancestor(PAGE_SPACE) is None:
        return None
    box = Box.from_xywh(xywh, frame)
    while box.frame.space != PAGE_SPACE:
        box = box.to_parent()
    return [round(v, 2) for v in box.xywh()]


# --------------------------------------------------------------------------- builders

def _sourced_pick(printed: Any, model: Any) -> Sourced:
    if printed is not None:
        return Sourced(printed, "printed")
    if model not in (None, "", []):
        return Sourced(model, "model")
    return Sourced()


_STRUCT_TEXT = ("structure_ref", "structure_label", "section_ref", "plan_view_ref", "governing_detail_ref",
                "source_details")
_CALLOUT_TEXT = ("evidence_text", "location", "notes", "spacing", "bar_size")


def _as_text(v: Any) -> Any:
    """Saved responses sometimes hold a list where a string is expected
    (e.g. source_details: ["TOP VIEW", "... section"]). Join lists with
    ' / ' so nothing is lost; leave None alone."""
    if v is None or isinstance(v, str):
        return v
    if isinstance(v, (list, tuple)):
        return " / ".join(str(x) for x in v if x not in (None, ""))
    return str(v)


def _coerce_text_fields(struct: Dict[str, Any]) -> Dict[str, Any]:
    s = dict(struct)
    for k in _STRUCT_TEXT:
        s[k] = _as_text(s.get(k))
    calls = []
    for c in s.get("rebar_callouts") or []:
        c = dict(c) if isinstance(c, dict) else {}
        for k in _CALLOUT_TEXT:
            c[k] = _as_text(c.get(k))
        calls.append(c)
    s["rebar_callouts"] = calls
    if not isinstance(s.get("dimensions"), dict):
        s["dimensions"] = {}
    return s


def observations_from_structures(structures: Iterable[Dict[str, Any]], *, source_id: str,
                                 page: Optional[int] = None, frame: Any = None,
                                 frame_id: Optional[str] = None
                                 ) -> Tuple[List[Observation], List[View]]:
    obs: List[Observation] = []
    views: Dict[str, View] = {}
    seen: Dict[str, int] = {}
    for s_idx, struct in enumerate(structures):
        struct = _coerce_text_fields(struct)
        view, cands = _structure_views(struct, page)
        if view:
            views.setdefault(view.view_id, view)
        for callout in struct.get("rebar_callouts") or []:
            text = callout.get("evidence_text")
            p = parse_printed(text)
            loc = callout.get("location") or ""
            els, pos = _zone(loc)
            marks = [str(m) for m in (callout.get("bar_marks") or []) if m not in (None, "")]
            raw_bbox = callout.get("row_bbox")
            key = (source_id, page, struct.get("structure_ref"), text, raw_bbox)
            seen[str(key)] = seen.get(str(key), -1) + 1
            oid = "o-" + _h(key, seen[str(key)])
            unresolved = []
            if view is None:
                unresolved.append("view")
            size = _sourced_pick(p.get("size"), callout.get("bar_size"))
            if size.source != "printed":
                unresolved.append("size_printed")
            mark = _sourced_pick(p.get("mark"), marks[0] if marks else None)
            layer = Sourced(p["layer"], "printed") if p.get("layer") else (
                Sourced(_model_layer(loc), "model") if _model_layer(loc) else Sourced())
            direction = Sourced(p["direction"], "printed") if p.get("direction") and p["direction"] != "each_way" \
                else (Sourced(_model_direction(callout), "model") if _model_direction(callout) else
                      (Sourced("each_way", "printed") if p.get("direction") else Sourced()))
            pq = p.get("quantity")
            if pq is None:
                unresolved.append("printed_quantity")
            if "multiplier" in p and "layer" in p and p["layer"] == "both":
                unresolved.append("count_scope")
            length_expr = Sourced(p["length_expression"], "printed") if p.get("length_expression") else Sourced()
            if "FULL HT" in (p.get("descriptor") or []):
                unresolved.append("length:FULL_HT_defined_off_view")
            if length_expr.known():
                unresolved.append("length:variable_L_defined_elsewhere")
            bbox = None
            if raw_bbox:
                bbox = {"xywh": list(raw_bbox), "frame_id": frame_id or (frame.frame_id if frame else None),
                        "page_relative": False}
            page_box = _page_bbox(raw_bbox, frame)
            if bbox is not None and page_box is not None:
                bbox["page_relative"] = False  # raw stays in its own frame; page box is separate
            obs.append(Observation(
                obs_id=oid, obs_kind="callout", source_id=source_id, page=page,
                view_id=view.view_id if view else None, candidate_views=cands,
                structure_ref=struct.get("structure_ref"), evidence_text=text,
                model_notes=callout.get("notes"), model_location=loc or None,
                mark=mark, size=size,
                spacing_in=_sourced_pick(p.get("spacing_in"), _spacing_in(callout.get("spacing"))),
                printed_quantity=Sourced(pq, "printed") if pq is not None else Sourced(),
                quantity_multiplier=Sourced(p["multiplier"], "printed") if p.get("multiplier") else Sourced(),
                model_quantity=callout.get("quantity"),
                layer=layer, direction=direction,
                zone_elements=Sourced(els, "model") if els else Sourced(),
                zone_position=Sourced(pos, "model") if pos else Sourced(),
                location_tag=Sourced(_location_tag(loc), "model") if _location_tag(loc) else Sourced(),
                printed_dims=p.get("dims", []),
                model_dims={k: callout.get(k) for k in ("dim_a", "dim_b", "dim_c", "dim_g") if callout.get(k)},
                length_expression=length_expr,
                descriptor=Sourced(p["descriptor"], "printed") if p.get("descriptor") else Sourced(),
                value=Sourced(), bbox=bbox, page_bbox=page_box, reference_trust=None,
                unresolved=unresolved))
        # Structure-level dimensions become dimension observations. Their view is
        # only attributed when the structure itself is a single established view.
        for dname, dval in (struct.get("dimensions") or {}).items():
            if dval in (None, ""):
                continue
            oid = "o-" + _h(source_id, page, struct.get("structure_ref"), "dim", dname, dval)
            vo = _value_obs(oid, "dimension", source_id, page, view, cands,
                            struct.get("structure_ref"), "%s %s" % (dname, dval),
                            dname, str(dval), "model", ["view"] if view is None else [])
            if view is None:
                hint = _view_hint(struct.get("source_details"), cands, dname)
                if hint:
                    vo.value.value["view_hint"] = hint
                    vo.value.value["view_hint_source"] = "model source_details (not verified)"
            obs.append(vo)
    return obs, list(views.values())


_DIM_WORDS = {"length": ("length",), "width": ("width",), "thickness": ("depth", "thickness"),
              "footing_extension": ("footing",)}


def _view_hint(details: Optional[str], cands: List[str], dname: str) -> Optional[str]:
    """Model-stated attribution like 'Plan view gives the length, width ...'."""
    if not details:
        return None
    for sent in re.split(r"(?<=\.)\s+", details):
        st = _norm_text(sent)
        for c in cands:
            if st.startswith(c) or st.startswith(c.split()[0] + " VIEW") and view_kind(c) == "plan":
                if any(w.upper() in st for w in _DIM_WORDS.get(dname, (dname,))):
                    return c
    return None


def _value_obs(oid, kind, source_id, page, view, cands, sref, text, name, value, source, unresolved):
    return Observation(
        obs_id=oid, obs_kind=kind, source_id=source_id, page=page,
        view_id=view.view_id if view else None, candidate_views=cands, structure_ref=sref,
        evidence_text=text, model_notes=None, model_location=None,
        mark=Sourced(), size=Sourced(), spacing_in=Sourced(), printed_quantity=Sourced(),
        quantity_multiplier=Sourced(), model_quantity=None, layer=Sourced(), direction=Sourced(),
        zone_elements=Sourced(), zone_position=Sourced(), location_tag=Sourced(), printed_dims=[],
        model_dims={}, length_expression=Sourced(), descriptor=Sourced(),
        value=Sourced({"name": name, "value": value}, source), bbox=None, page_bbox=None,
        reference_trust=None, unresolved=list(unresolved))


def observations_from_schedule(entries: Iterable[Dict[str, Any]], *, source_id: str,
                               page: Optional[int] = None) -> Tuple[List[Observation], List[View]]:
    """Schedule cells: {"view": label, "header": "(A) BARS" | '"L"', "value": "#10 @ 6\"",
    "source": "transcribed"}. Header/value are kept verbatim."""
    obs, views = [], {}
    for e in entries:
        label = _norm_text(e["view"])
        vid = "view:p%s:%s" % (page if page is not None else "?", re.sub(r"[^A-Z0-9]+", "-", label).strip("-"))
        views.setdefault(vid, View(vid, label, view_kind(label) or "schedule", page, "schedule_entry"))
        header, value = e.get("header"), e.get("value")
        text = "%s: %s" % (header, value)
        oid = "o-" + _h(source_id, page, label, header, value)
        o = _value_obs(oid, "schedule_entry", source_id, page, views[vid], [label], label, text,
                       _norm_text(header).strip('"'), value, e.get("source", "transcribed"), [])
        p = parse_printed("%s %s" % (header, value))
        src = e.get("source", "transcribed")
        if p.get("mark"):
            o.mark = Sourced(p["mark"], src, header)
        if p.get("size"):
            o.size = Sourced(p["size"], src, value)
        if p.get("spacing_in"):
            o.spacing_in = Sourced(p["spacing_in"], src, value)
        obs.append(o)
    return obs, list(views.values())


def observations_from_reference(families: Iterable[Dict[str, Any]], *, source_id: str,
                                trust: str) -> List[Observation]:
    """Reference/gold lines become reference observations. They are never
    treated as drawing evidence; relations to them only report agreement or
    conflict."""
    obs = []
    for i, f in enumerate(families):
        ev = f.get("evidence") or ""
        p = parse_printed(ev)
        oid = "o-" + _h(source_id, i, f.get("mark"), f.get("qty"), ev)
        o = _value_obs(oid, "reference_line", source_id, None, None, [], None, ev,
                       "reference_quantity", f.get("qty"), "reference", [])
        o.mark = Sourced(str(f["mark"]), "reference") if f.get("mark") else Sourced()
        o.size = Sourced(f.get("size"), "reference") if f.get("size") else Sourced()
        o.printed_quantity = Sourced(f.get("qty"), "reference") if f.get("qty") is not None else Sourced()
        t = _norm_text(ev)
        has_t, has_b = bool(re.search(r"\(\s*T\s*\)", t)), bool(re.search(r"\(\s*B\s*\)", t))
        if has_t != has_b:
            o.layer = Sourced("top" if has_t else "bottom", "reference")
        o.reference_trust = trust
        obs.append(o)
    return obs


# --------------------------------------------------------------------------- relationship rules

def _rel(a: Observation, b: Observation, typ: str, rule: str, conf: str, evidence: Dict[str, Any],
         reasoning: str, ambiguity: Optional[List[str]] = None) -> Relationship:
    x, y = sorted((a.obs_id, b.obs_id))
    return Relationship("r-" + _h(x, y, typ, rule), x, y, typ, rule, conf, evidence, reasoning,
                        list(ambiguity or []))


def _same_text(a: Observation, b: Observation) -> bool:
    ta, tb = _norm_text(a.evidence_text), _norm_text(b.evidence_text)
    if not ta or not tb:
        return False
    return ta == tb or (min(len(ta), len(tb)) >= 12 and (ta.startswith(tb) or tb.startswith(ta)))


def _descriptor_match(a: Observation, b: Observation) -> bool:
    da = [d for d in (a.descriptor.value or []) if d.startswith("BETWEEN ")]
    db = [d for d in (b.descriptor.value or []) if d.startswith("BETWEEN ")]
    for x in da:
        for y in db:
            if len(min(x, y, key=len)) >= 12 and (x.startswith(y) or y.startswith(x)):
                return True
    return False


def _signature(o: Observation):
    return (o.size.value, o.spacing_in.value, tuple(sorted(o.printed_dims)),
            tuple(sorted(d for d in (o.descriptor.value or []) if not d.startswith("BETWEEN "))),
            o.length_expression.value, o.mark.value if o.mark.source == "printed" else None)


def _look_alike(a: Observation, b: Observation) -> bool:
    if not (a.size.known() and b.size.known() and a.size.value == b.size.value):
        return False
    if a.mark.known() and b.mark.known():
        return True
    if a.spacing_in.known() and b.spacing_in.known():
        return a.spacing_in.value == b.spacing_in.value
    if _same_text(a, b):
        return True
    da, db = a.descriptor.value or [], b.descriptor.value or []
    return "CONT" in da and "CONT" in db


def _unique_in_view(o: Observation, pool: List[Observation]) -> bool:
    if o.view_id is None:
        return False
    peers = [p for p in pool if p.view_id == o.view_id and p.obs_kind == "callout"
             and p.size.value == o.size.value and p.spacing_in.value == o.spacing_in.value]
    return len(peers) == 1


def _zone_compare(a: Observation, b: Observation) -> Tuple[str, Dict[str, Any]]:
    """'differ' | 'overlap' | 'same' | 'unknown' plus details."""
    ea, eb = set(a.zone_elements.value or []), set(b.zone_elements.value or [])
    pa, pb = a.zone_position.value, b.zone_position.value
    det = {"elements": [sorted(ea), sorted(eb)], "position": [pa, pb], "source": "model_location"}
    if not ea or not eb:
        return "unknown", det
    if pa and pb and pa != pb:
        return "differ", det
    if ea.isdisjoint(eb):
        return "differ", det
    if ea != eb:
        return "overlap", det
    return "same", det


def classify_pair(a: Observation, b: Observation, pool: List[Observation]) -> Optional[Relationship]:
    """Classify one look-alike drawing pair. Returns None for pairs that are
    not look-alikes (different printed size/mark/spacing are already distinct)."""
    if a.obs_kind != "callout" or b.obs_kind != "callout":
        return None
    if not _look_alike(a, b):
        return None
    if a.mark.known() and b.mark.known() and a.mark.value != b.mark.value:
        return None  # different marks: distinct by printed mark, nothing to report
    text_equal = _same_text(a, b)
    same_signature = _signature(a) == _signature(b)
    if not text_equal and not same_signature:
        # Different printed callouts. A look-alike in a known different zone is
        # reported as different_zone (false-merge protection). Otherwise, in one
        # view they are simply separate callouts; across views they are only
        # compared when each is the unique look-alike in its own view
        # (possible conflicting reads of one bar).
        zc0, zdet0 = _zone_compare(a, b)
        if zc0 == "differ":
            return _rel(a, b, REL_ZONE, "R4_zone", "medium",
                        {"size": a.size.value, "spacing_in": [a.spacing_in.value, b.spacing_in.value],
                         "evidence_text": [a.evidence_text, b.evidence_text], "text_equal": False,
                         "views": [a.view_id, b.view_id], "zone": zdet0,
                         "printed_quantity": [a.printed_quantity.value, b.printed_quantity.value]},
                        "Look-alike callouts (same size, both continuous or same spacing) in different "
                        "elements or positions.")
        if a.view_id is not None and a.view_id == b.view_id:
            return None
        if not (_unique_in_view(a, pool) and _unique_in_view(b, pool)):
            return None
    base = {"size": a.size.value, "spacing_in": [a.spacing_in.value, b.spacing_in.value],
            "evidence_text": [a.evidence_text, b.evidence_text], "text_equal": text_equal,
            "views": [a.view_id, b.view_id]}

    # R3 layer
    la, lb = a.layer.value, b.layer.value
    if la in ("top", "bottom") and lb in ("top", "bottom") and la != lb:
        return _rel(a, b, REL_ZONE, "R3_layer", "high" if "printed" in (a.layer.source, b.layer.source) else "medium",
                    dict(base, layer=[la, lb], layer_source=[a.layer.source, b.layer.source]),
                    "Top and bottom reinforcement are different physical bars even when mark, size, spacing and text match.")
    # R4a direction
    da, db = a.direction.value, b.direction.value
    if da and db and "each_way" not in (da, db) and da != db:
        return _rel(a, b, REL_ZONE, "R4_direction", "medium",
                    dict(base, direction=[da, db], direction_source=[a.direction.source, b.direction.source]),
                    "Different bar directions (e.g. the two components of an each-way mat) are different bars.")
    # R4b same mark at separately labelled locations
    if a.mark.known() and b.mark.known():
        ta, tb = a.location_tag.value, b.location_tag.value
        separate_print = text_equal and a.bbox and b.bbox and a.bbox.get("xywh") != b.bbox.get("xywh") \
            and a.view_id == b.view_id
        if (ta and tb and ta != tb) or separate_print:
            return _rel(a, b, REL_ZONE, "R4_location", "medium",
                        dict(base, mark=a.mark.value, location=[ta, tb],
                             printed_quantity=[a.printed_quantity.value, b.printed_quantity.value]),
                        "Same mark printed separately at different locations: same bar type, different physical bars."
                        " Quantities are per location and must not be deduplicated.",
                        ["whether the printed quantity is per location or a total is not stated"]
                        if a.printed_quantity.known() else [])
    # R6 missing view
    if a.view_id is None or b.view_id is None:
        return _rel(a, b, REL_UNRESOLVED, "R6_view_missing", "low", dict(base, candidate_views=[a.candidate_views, b.candidate_views]),
                    "View identity is not established for at least one observation; not guessed.",
                    ["view identity"])
    # R4c zones
    zc, zdet = _zone_compare(a, b)
    if zc == "differ":
        return _rel(a, b, REL_ZONE, "R4_zone", "medium", dict(base, zone=zdet),
                    "Matching size/spacing/text but the observations sit in different elements or positions.")
    if zc in ("overlap", "unknown"):
        return _rel(a, b, REL_UNRESOLVED, "R7_zone_ambiguous", "low", dict(base, zone=zdet),
                    "Zones partly overlap or are unknown; matching size, spacing or text is not enough.",
                    ["reinforcement zone"])
    if a.view_id == b.view_id:
        return _rel(a, b, REL_UNRESOLVED, "R7_same_view", "low", dict(base, zone=zdet),
                    "Two look-alike observations in the same view and zone; could be one bar read twice or two bars.",
                    ["repeat read vs separate bars"])
    # cross-view, same zone
    supports = []
    if a.mark.known() and b.mark.known():
        supports.append("same_printed_mark")
    if a.length_expression.known() and a.length_expression.value == b.length_expression.value:
        supports.append("same_printed_length_expression")
    if _descriptor_match(a, b):
        supports.append("same_printed_location_descriptor")
    unique = _unique_in_view(a, pool) and _unique_in_view(b, pool)
    dims_a, dims_b = sorted(a.printed_dims), sorted(b.printed_dims)
    if dims_a and dims_b and dims_a != dims_b and (supports or unique):
        return _rel(a, b, REL_CONFLICT, "R5_printed_dims", "medium",
                    dict(base, zone=zdet, printed_dims=[a.printed_dims, b.printed_dims],
                         supports=supports, unique_in_view=unique),
                    "Look-alike in the same zone in two views, but the printed dimensions differ; both values kept.",
                    ["which printed dimension governs", "same bar drawn twice vs two different bars"])
    if supports:
        return _rel(a, b, REL_SAME, "R_cross_view_supported", "medium",
                    dict(base, zone=zdet, supports=supports, unique_in_view=unique),
                    "Same zone in two views with a distinctive printed feature (%s). Candidate only; not merged."
                    % ", ".join(supports),
                    ["candidate only: not confirmed as one physical family"])
    return _rel(a, b, REL_UNRESOLVED, "R1_R2_no_distinctive_support", "low",
                dict(base, zone=zdet, unique_in_view=unique),
                "Only size/spacing/text and zone agree; R1/R2 forbid treating that as family identity.",
                ["same family vs repeated look-alike"])


def _definition_relations(obs: List[Observation]) -> Tuple[List[Relationship], List[Dict[str, Any]]]:
    rels, missing = [], []
    sched = [o for o in obs if o.obs_kind == "schedule_entry"]
    for o in obs:
        if o.obs_kind != "callout" or not o.mark.known() or o.mark.source != "printed":
            continue
        if o.size.source == "printed" and o.spacing_in.known():
            continue  # fully specified where printed
        hits = [s for s in sched if s.mark.known() and s.mark.value == o.mark.value]
        if hits:
            for s in hits:
                rels.append(_rel(o, s, REL_DEFINED, "R_schedule_mark", "high",
                                 {"mark": o.mark.value, "callout": o.evidence_text, "definition": s.evidence_text,
                                  "definition_view": s.view_id, "definition_source": s.value.source},
                                 "Callout gives only a mark; size/spacing are defined in a schedule entry with the same mark."))
        elif o.size.source != "printed":
            missing.append({"obs_id": o.obs_id, "mark": o.mark.value, "evidence_text": o.evidence_text,
                            "missing": [f for f, ok in (("size", o.size.source == "printed"),
                                                         ("spacing", o.spacing_in.known())) if not ok],
                            "reason": "mark printed without its full definition and no matching schedule/table entry in the inputs"})
    return rels, missing


def _complement_relations(obs: List[Observation]) -> List[Relationship]:
    rels = []
    values = [o for o in obs if o.obs_kind in ("dimension", "schedule_entry") and o.value.known()]
    for o in obs:
        if o.obs_kind != "callout":
            continue
        # variable-length expression -> schedule variable definition
        if o.length_expression.known():
            for v in values:
                if v.obs_kind == "schedule_entry" and v.value.value.get("name") == "L":
                    rels.append(_rel(o, v, REL_COMPLEMENT, "R_variable_definition", "low",
                                     {"expression": o.length_expression.value, "variable": "L",
                                      "definition": v.evidence_text, "definition_view": v.view_id,
                                      "callout_view": o.view_id},
                                     "Callout length uses variable L; L is defined in another view.",
                                     ["the definition's scope (slab schedule) is not stated to apply to this element"]))
        # location wording naming a printed dimension value of the same structure
        loc = o.model_location or ""
        for v in values:
            if v.obs_kind != "dimension" or v.structure_ref != o.structure_ref:
                continue
            val = str(v.value.value.get("value"))
            if re.search(r"(?<![\d-])%s(?![\d])" % re.escape(val), loc):
                rels.append(_rel(o, v, REL_COMPLEMENT, "R_location_dimension", "low",
                                 {"dimension": v.value.value, "location": loc, "location_source": "model",
                                  "callout": o.evidence_text, "callout_view": o.view_id,
                                  "dimension_view": v.view_id, "dimension_candidate_views": v.candidate_views},
                                 "The bar's run is tied to a dimension printed elsewhere (per the model's location reading).",
                                 ["link comes from model location wording, not a printed leader"]
                                 + (["dimension view not established"] if v.view_id is None else [])))
    return rels


def _reference_relations(obs: List[Observation]) -> List[Relationship]:
    rels = []
    refs = [o for o in obs if o.obs_kind == "reference_line" and o.mark.known()]
    calls = [o for o in obs if o.obs_kind == "callout" and o.mark.known()]
    for r in refs:
        matches = [c for c in calls if c.mark.value == r.mark.value
                   and (r.layer.value is None or c.layer.value in (None, r.layer.value))]
        if r.layer.value is not None:
            exact = [c for c in matches if c.layer.value == r.layer.value]
            matches = exact or matches
        if not matches:
            continue
        printed = [c.printed_quantity.value for c in matches if c.printed_quantity.known()]
        printed_total = sum(printed) if printed and len(printed) == len(matches) else None
        for c in matches:
            spots = None
            if c.quantity_multiplier.known():
                m = re.search(r"(\d+)", c.quantity_multiplier.value)
                spots = int(m.group(1)) if m else None
            derived = c.printed_quantity.value * spots if (spots and c.printed_quantity.known()) else None
            ev = {"mark": r.mark.value, "printed_quantity": c.printed_quantity.value,
                  "printed_multiplier": c.quantity_multiplier.value, "derived_quantity": derived,
                  "printed_locations": len(matches), "printed_total_over_locations": printed_total,
                  "reference_quantity": r.printed_quantity.value, "reference_trust": r.reference_trust,
                  "reference_evidence": r.evidence_text}
            refq = r.printed_quantity.value
            if not c.printed_quantity.known():
                rels.append(_rel(c, r, REL_UNRESOLVED, "R_reference_quantity_not_printed", "low", ev,
                                 "The drawing does not print a quantity for this mark; the reference value cannot be checked.",
                                 ["reference is not drawing truth", "quantity not printed"]))
                continue
            agree = refq in (c.printed_quantity.value, derived) or (len(matches) > 1 and refq == printed_total)
            if agree:
                ev["agreement_basis"] = ("per_callout" if refq == c.printed_quantity.value else
                                         "printed_x_multiplier" if refq == derived else "total_over_locations")
                rels.append(_rel(c, r, REL_SAME, "R_reference_mark", "medium", ev,
                                 "Reference line with the same mark and layer agrees with the printed quantity.",
                                 ["reference is not drawing truth"]))
            else:
                rels.append(_rel(c, r, REL_CONFLICT, "R_reference_quantity", "medium", ev,
                                 "Printed quantity differs from the reference quantity; both kept, nothing changed.",
                                 ["reference is not drawing truth", "printed value may be a drafting error"]))
    return rels


# --------------------------------------------------------------------------- graph

def build_graph(*, structures_by_source: Sequence[Tuple[str, Optional[int], List[Dict[str, Any]]]] = (),
                schedule_entries: Sequence[Tuple[str, Optional[int], List[Dict[str, Any]]]] = (),
                reference: Optional[Tuple[str, str, List[Dict[str, Any]]]] = None,
                frames: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Build the report-only graph. Inputs are deep-copied and never mutated."""
    structures_by_source = copy.deepcopy(list(structures_by_source))
    schedule_entries = copy.deepcopy(list(schedule_entries))
    reference = copy.deepcopy(reference)
    frames = frames or {}
    obs: List[Observation] = []
    views: Dict[str, View] = {}
    for source_id, page, structs in structures_by_source:
        o, v = observations_from_structures(structs, source_id=source_id, page=page,
                                            frame=frames.get(source_id),
                                            frame_id=None if frames.get(source_id) else "unverified:%s" % source_id)
        obs += o
        views.update({x.view_id: x for x in v})
    for source_id, page, entries in schedule_entries:
        o, v = observations_from_schedule(entries, source_id=source_id, page=page)
        obs += o
        views.update({x.view_id: x for x in v})
    if reference:
        ref_id, trust, fams = reference
        obs += observations_from_reference(fams, source_id=ref_id, trust=trust)

    rels: List[Relationship] = []
    callouts = [o for o in obs if o.obs_kind == "callout"]
    for a, b in itertools.combinations(callouts, 2):
        r = classify_pair(a, b, obs)
        if r:
            rels.append(r)
    d_rels, missing_defs = _definition_relations(obs)
    rels += d_rels + _complement_relations(obs) + _reference_relations(obs)
    counts = {t: sum(1 for r in rels if r.type == t) for t in RELATIONSHIP_TYPES}
    return {
        "schema": SCHEMA,
        "report_only": True,
        "note": "Relationships are hypotheses for review. Nothing here changes the barlist.",
        "views": [asdict(v) for v in views.values()],
        "observations": [asdict(o) for o in obs],
        "relationships": [asdict(r) for r in rels],
        "missing_definitions": missing_defs,
        "summary": {"observations": len(obs), "callouts": len(callouts),
                    "views": len(views), "relationships": len(rels), "by_type": counts,
                    "observations_without_view": sum(1 for o in callouts if o.view_id is None)},
    }


def load_structures(path: Path) -> List[Dict[str, Any]]:
    d = json.loads(Path(path).read_text())
    if isinstance(d, dict) and "structures" in d:
        return d["structures"]
    if isinstance(d, dict) and "rebar_callouts" in d:
        return [d]
    if isinstance(d, list):
        return d
    raise ValueError("no structures in %s" % path)


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Report-only cross-view relationship graph (no model calls).")
    ap.add_argument("--structures", nargs="+", default=[], help="saved vision structure JSON(s); SRC[:PAGE]=PATH or PATH")
    ap.add_argument("--schedule", nargs="*", default=[], help="schedule entry JSON(s); SRC[:PAGE]=PATH or PATH")
    ap.add_argument("--reference", help="gold JSON with 'families' (marked reference, never drawing truth)")
    ap.add_argument("--reference-trust", default="unverified")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)

    def _spec(s):
        if "=" in s:
            head, path = s.split("=", 1)
            src, _, pg = head.partition(":")
            return src, (int(pg) if pg else None), Path(path)
        return Path(s).stem, None, Path(s)

    structs = [(src, pg, load_structures(p)) for src, pg, p in map(_spec, a.structures)]
    sched = []
    for src, pg, p in map(_spec, a.schedule):
        d = json.loads(p.read_text())
        sched.append((src, pg if pg is not None else d.get("page"), d["entries"]))
    ref = None
    if a.reference:
        g = json.loads(Path(a.reference).read_text())
        ref = (Path(a.reference).stem, a.reference_trust, g["families"])
    graph = build_graph(structures_by_source=structs, schedule_entries=sched, reference=ref)
    Path(a.out).write_text(json.dumps(graph, indent=1, default=str))
    print(json.dumps(graph["summary"]))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
