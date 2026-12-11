"""Inlet read: type, height and count of standard-plan drainage inlets.

One focused read per job of the sheet that carries the inlet schedule or callouts. The model
only QUOTES: every number the calculator runs on is parsed here from the quoted text, and
any arithmetic (top elevation minus flowline) is done here, never by the model.

Trust (docs/superpowers/specs/2026-11-30-takeoff-inlets-design.md):
- type: the quote must name it. A type with no routed calculator is listed, never solved.
- H printed (its text is one dimension and sits inside its quote) is OBSERVED;
  H = top elevation - flowline, both quoted, is DERIVED (held until confirmed);
  a printed H that disagrees with the elevations is a CONFLICT (no value).
- identical inlets become one structure with a count; the count is counted rows, so INFERRED.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from .foundation_read import _image_block, _write_json, quote_holds

SUPPORTED_TYPES = ("G1", "G3", "G4", "G5", "G6")
VARIABLE_BOX_TYPES = ("G4", "G6")
GRATE_TYPES = ("Type 24", "Type 18")
_H_TOL_IN = 0.5
H_MIN_IN, H_MAX_IN = 24.0, 144.0          # the G Inlet calculator's own input range (2 to 12 ft)
FIXED_BOX_MAX_H_IN = 78.0                 # 6'-6": standard maximum for G1 / G3 / G5 (D72B)

# ── schema ───────────────────────────────────────────────────────────────

_DIM = {"type": ["object", "null"],
        "properties": {"value_text": {"type": "string", "description": "ONLY the dimension as printed, e.g. 4'-6\""},
                       "verbatim": {"type": "string", "description": "the printed text around it, containing value_text"}},
        "required": ["value_text", "verbatim"]}
_ELEV = {"type": ["object", "null"],
         "properties": {"value": {"type": ["number", "null"]}, "verbatim": {"type": "string"}},
         "required": ["value", "verbatim"]}
_CHOICE = {"type": ["object", "null"],
           "properties": {"value": {"type": "string"}, "verbatim": {"type": "string"}}, "required": ["value", "verbatim"]}

SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "inlets": {"type": "array", "items": {"type": "object", "properties": {
            "mark": {"type": "string", "description": "inlet mark / number / station exactly as printed"},
            "inlet_type": {**_CHOICE, "description": "standard-plan type as printed, e.g. G1, G3, GT1, GO, OS"},
            "height": {"type": ["object", "null"],
                       "properties": {**_DIM["properties"],
                                      "how": {"type": "string", "enum": ["printed", "computed_from_elevations", "not_found"]}},
                       "required": ["value_text", "verbatim", "how"],
                       "description": "inlet height H ONLY if printed as a dimension; never computed"},
            "top_elev_ft": {**_ELEV, "description": "top of grate / top of inlet elevation as printed"},
            "flowline_elev_ft": {**_ELEV, "description": "flowline / invert elevation as printed"},
            "wall_thickness": _DIM, "box_length": _DIM,
            "grate_type": {**_CHOICE, "description": "grate type as printed (Type 24 or Type 18)"}},
            "required": ["mark", "inlet_type", "height"]}},
        "missing": {"type": "array", "items": {"type": "string"}}},
    "required": ["inlets", "missing"]}

# ── quotes ───────────────────────────────────────────────────────────────

_FT = r"(?:'|FT\.?|FEET|FOOT)"
_IN = r"(?:\"|IN\.?|INCH(?:ES)?)"
_FT_IN_RE = re.compile(rf"^\s*(\d+)\s*{_FT}\s*(?:-?\s*(\d+(?:\.\d+)?)(?:\s+(\d+)/(\d+))?\s*({_IN})?)?\s*$", re.I)
_IN_RE = re.compile(rf"^\s*(\d+(?:\.\d+)?)(?:\s+(\d+)/(\d+))?\s*{_IN}\s*$", re.I)
_DEC_FT_RE = re.compile(rf"^\s*(\d+\.\d+)\s*{_FT}\s*$", re.I)


def one_dimension_in(text: Any) -> Optional[float]:
    """Inches of a text that is exactly ONE printed dimension, else None.

    4'-6" / 4'-6 / 4' 6 1/2" / 4' / 54" / 6 1/2" / 4.5', and the same written out
    (5ft-0in, 5 ft 6 in, 66in, 5 feet 6 inches). Parsed here, not with the shared
    normalize_dim: that reader takes "4'-6" (no inch mark) as 4'-0", which is 6" short.
    """
    s = str(text or "")
    m = _DEC_FT_RE.match(s)
    if m:
        return float(m.group(1)) * 12.0
    m = _FT_IN_RE.match(s)
    if m:
        written_out = not re.search(r"'", s)
        if written_out and m.group(2) is not None and not m.group(5):
            return None                 # "5ft-0": a written-out dimension must say what the second number is
        frac = int(m.group(3)) / int(m.group(4)) if m.group(3) and int(m.group(4)) else 0.0
        return int(m.group(1)) * 12.0 + float(m.group(2) or 0.0) + frac
    m = _IN_RE.match(s)
    if m:
        frac = int(m.group(2)) / int(m.group(3)) if m.group(2) and int(m.group(3)) else 0.0
        return float(m.group(1)) + frac
    return None


def _norm(text: Any) -> str:
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = s.replace("′", "'").replace("’", "'").replace("″", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip().upper()


def _whole_dimension_in(text: str, verbatim: str) -> bool:
    """True when ``text`` appears in the quote as a WHOLE dimension, not as part of a longer one:
    4' is not in "4'-6\"", 4'-6" is not in "14'-6\"", 6" is not in "16\"", 4'-6 is not in
    "4'-6 1/2\"". Spaces are ignored on both sides."""
    t, v = _norm(text).replace(" ", ""), _norm(verbatim).replace(" ", "")
    if not t:
        return False
    after = r"(?![\d/.])" + (r"(?!-)" if t.endswith("'") else "")
    return re.search(r"(?<![\d'\-/.])" + re.escape(t) + after, v) is not None


def _dim_in(d: Any, label: str, missing: List[str]) -> Optional[Tuple[float, str]]:
    """(inches, quote) for a quoted dimension: its text is ONE dimension and sits in its quote."""
    if not isinstance(d, dict) or not str(d.get("value_text") or "").strip():
        return None
    text, verb = str(d["value_text"]), str(d.get("verbatim") or "")
    val = one_dimension_in(text)
    if val is None or val <= 0:
        missing.append(f"{label}: \"{text.strip()}\" is not one printed dimension")
        return None
    if not _whole_dimension_in(text, verb):
        missing.append(f"{label}: quote does not contain the value as a whole dimension")
        return None
    return float(val), verb.strip()


def _type_of(t: Any) -> Optional[str]:
    """The inlet type when its quote names it ("G1" in "TYPE G-1 INLET"; never in "G10")."""
    if not isinstance(t, dict):
        return None
    val = _norm(t.get("value")).replace("TYPE", "").replace("-", "").replace(" ", "")
    m = re.fullmatch(r"([A-Z]+)(\d*)", val)
    if not m:
        return None
    pat = rf"(?<![A-Z0-9]){m.group(1)}" + (rf"\s*-?\s*{m.group(2)}(?!\d)" if m.group(2) else r"(?![A-Z0-9])")
    return val if re.search(pat, _norm(t.get("verbatim"))) else None


def _elev(e: Any) -> Optional[Dict[str, Any]]:
    if isinstance(e, dict) and e.get("value") is not None and quote_holds(e["value"], e.get("verbatim")):
        return {"value": float(e["value"]), "verbatim": str(e.get("verbatim") or "").strip()}
    return None


# ── classify ─────────────────────────────────────────────────────────────

def _height(s: Dict[str, Any], missing: List[str]) -> Dict[str, Any]:
    h = s.get("height") if isinstance(s.get("height"), dict) else None
    printed = _dim_in(h, "height", missing) if h and h.get("how") == "printed" else None
    top, flow = _elev(s.get("top_elev_ft")), _elev(s.get("flowline_elev_ft"))
    derived, breakdown = None, {}
    if top and flow:
        breakdown = {"top_ft": top["value"], "flowline_ft": flow["value"]}
        if top["value"] > flow["value"]:
            derived = (top["value"] - flow["value"]) * 12.0
        else:
            missing.append("height: flowline is not below the top elevation")
    parts = ([f'printed H "{printed[1]}"'] if printed else []) + \
            ([f'top "{top["verbatim"]}"'] if top else []) + ([f'flowline "{flow["verbatim"]}"'] if flow else [])
    evidence = "; ".join(parts)
    if printed and derived is not None and abs(printed[0] - derived) > _H_TOL_IN:
        return {"value_in": None, "class": "CONFLICT", "evidence": evidence, "breakdown": breakdown}
    if printed:
        return {"value_in": printed[0], "class": "OBSERVED", "evidence": evidence, "breakdown": breakdown}
    if derived is not None:
        return {"value_in": round(derived, 3), "class": "DERIVED", "breakdown": breakdown,
                "evidence": f'top {top["value"]:g} ("{top["verbatim"]}") − flowline {flow["value"]:g} ("{flow["verbatim"]}")'}
    missing.append("height: not printed, and no quoted top and flowline elevations")
    return {"value_in": None, "class": None, "evidence": evidence, "breakdown": breakdown}


def classify_inlet(s: Dict[str, Any]) -> Dict[str, Any]:
    """Apply the trust rules to one inlet from the read."""
    missing: List[str] = []
    inlet_type = _type_of(s.get("inlet_type"))
    if inlet_type is None:
        missing.append("type: the quote does not name the inlet type")
    wall = _dim_in(s.get("wall_thickness"), "wall thickness", missing)
    box = _dim_in(s.get("box_length"), "box length", missing)
    grate = None
    g = s.get("grate_type")
    if isinstance(g, dict):
        m = re.search(r"\b(24|18)\b", _norm(g.get("value")))
        if m and re.search(rf"(?<!\d){m.group(1)}(?!\d)", _norm(g.get("verbatim"))):
            grate = f"Type {m.group(1)}"
    return {"mark": str(s.get("mark") or "").strip(), "inlet_type": inlet_type,
            "supported": inlet_type in SUPPORTED_TYPES, "height": _height(s, missing),
            "wall_thick_in": wall[0] if wall else None, "box_length_in": box[0] if box else None,
            "grate_type": grate, "missing": missing}


# ── structures ───────────────────────────────────────────────────────────

def _why_unsolved(c: Dict[str, Any]) -> Optional[str]:
    who = c["mark"] or "inlet"
    if c["inlet_type"] is None:
        return f"{who}: inlet type not read ({'; '.join(c['missing']) or 'no quote'})"
    if not c["supported"]:
        return f"{who}: Type {c['inlet_type']} has no routed calculator yet"
    h = c["height"]
    if h["class"] == "CONFLICT":
        return f"{who}: printed height and elevations disagree ({h['evidence']})"
    if h["value_in"] is None:
        return f"{who}: height not read ({'; '.join(m for m in c['missing'] if m.startswith('height')) or 'not printed'})"
    if not (H_MIN_IN <= h["value_in"] <= H_MAX_IN):
        return (f"{who}: height {h['value_in'] / 12.0:g} ft is outside the calculator's range "
                f"({H_MIN_IN / 12.0:g} to {H_MAX_IN / 12.0:g} ft)")
    if c["inlet_type"] in VARIABLE_BOX_TYPES:
        lacking = [n for n, v in (("wall thickness", c["wall_thick_in"]), ("box length", c["box_length_in"]),
                                  ("grate type", c["grate_type"])) if v is None]
        if lacking:
            return f"{who}: Type {c['inlet_type']} needs a printed {', '.join(lacking)}"
    return None


def _key(c: Dict[str, Any]) -> tuple:
    return (c["inlet_type"], round(c["height"]["value_in"], 2), c["height"]["class"],
            c["wall_thick_in"], c["box_length_in"], c["grate_type"])


def _mark_id(c: Dict[str, Any]) -> str:
    """A mark for comparing: DI-1, di - 1 and Di-1 are one inlet."""
    return re.sub(r"\s+", "", str(c.get("mark") or "")).upper()


def _conflicting_marks(classified: List[Dict[str, Any]]) -> set:
    """Marks read more than once with different results. An unreadable second reading counts:
    one good reading does not outvote it."""
    seen: Dict[str, set] = {}
    for c in classified:
        if _mark_id(c):
            seen.setdefault(_mark_id(c), set()).add(_key(c) if _why_unsolved(c) is None else ("unsolved",))
    return {m for m, keys in seen.items() if len(keys) > 1}


def _pages_of(members: List[Dict[str, Any]], default: Optional[int] = None) -> List[int]:
    """The pages these readings came from, in page order."""
    return sorted({int(p) for p in (m.get("page", default) for m in members) if p is not None})


def unsolved_notes_paged(classified: List[Dict[str, Any]]) -> List[Tuple[str, Optional[int]]]:
    """(reason, page) per inlet that gets no structure. A mark read differently on several
    pages names those pages and sits on the first of them."""
    bad = _conflicting_marks(classified)
    out = [(w, c.get("page")) for c in classified if _mark_id(c) not in bad for w in [_why_unsolved(c)] if w]
    for m in sorted(bad):
        pages = _pages_of([c for c in classified if _mark_id(c) == m])
        where = f" (pages {', '.join(str(p) for p in pages)})" if len(pages) > 1 else ""
        out.append((f"{m}: read twice with different values{where}; not solved", pages[0] if pages else None))
    return out


def unsolved_notes(classified: List[Dict[str, Any]]) -> List[str]:
    """One plain reason per inlet that gets no structure."""
    return [note for note, _ in unsolved_notes_paged(classified)]


def inlet_structures(classified: List[Dict[str, Any]], page: Optional[int] = None) -> List[Dict[str, Any]]:
    """One structure per group of identical solvable inlets, ready for the parametric dispatcher
    (plan code G_INLET). Rows are one inlet's bars; the group size rides as a count.
    Each reading's own "page" wins over ``page``; a group read on several pages sits on the first."""
    bad = _conflicting_marks(classified)
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for c in classified:
        if _why_unsolved(c) is None and _mark_id(c) not in bad:
            members = groups.setdefault(_key(c), [])
            if not _mark_id(c) or all(_mark_id(m) != _mark_id(c) for m in members):   # one mark counts once
                members.append(c)
    out = []
    for key, members in groups.items():
        first = members[0]
        marks = [m["mark"] for m in members if m["mark"]]
        pages = _pages_of(members, page)
        on_pages = f" on page(s) {', '.join(str(p) for p in pages)}" if len(pages) > 1 else ""
        trust, proof = first["height"]["class"], first["height"]["evidence"]
        if first["inlet_type"] not in VARIABLE_BOX_TYPES and first["height"]["value_in"] > FIXED_BOX_MAX_H_IN + 1e-6:
            # Deeper than the standard plan allows for this type: a detailer decides, never a release.
            trust = "REVIEW"
            proof = f"{proof}; over the 6'-6\" standard maximum for Type {first['inlet_type']}"
        params: Dict[str, Any] = {
            "plan_code": "G_INLET", "inlet_type": first["inlet_type"],
            "H_ft": round(first["height"]["value_in"] / 12.0, 4),
            "h_trust": trust, "h_evidence": proof,
            "structure_count": len(members), "count_trust": "INFERRED",
            "count_evidence": f"{len(members)} inlet(s) read: {', '.join(marks) or 'unmarked'}{on_pages}"}
        if first["wall_thick_in"] is not None:
            params["T_in"] = first["wall_thick_in"]
        if first["inlet_type"] in VARIABLE_BOX_TYPES:
            params["L1_ft"] = round(first["box_length_in"] / 12.0, 4)
            params["grate_type"] = first["grate_type"]
        out.append({"structure_label": f"Type {first['inlet_type']} inlet",
                    "structure_ref": ", ".join(marks)[:120] or f"Type {first['inlet_type']} inlets",
                    "element_type": "inlet", "page_number": pages[0] if pages else page, "dimensions": {}, "rebar_callouts": [],
                    "caltrans_params": params, "inlet_read": {"marks": marks, "height": first["height"], "pages": pages}})
    return out


# ── page finding ─────────────────────────────────────────────────────────

_STRIP = ".,:;()[]"
_TYPE_TOKEN_RE = re.compile(r"^(?:G[1-6]|GT[1-4]|GO|GDO|GOL|OS|OL)$")
_SHEET_TOKEN_RE = re.compile(r"^D7[23][A-F]?$")


def find_inlet_pages(pages: Dict[int, List[Dict[str, Any]]]) -> List[int]:
    """Pages with inlet wording next to a standard-plan type or sheet, most hits first.
    "INLET" alone (inlet protection, general notes) does not count."""
    scored = []
    for page_no, words in pages.items():
        toks = [str(w.get("text", "")).strip().strip(_STRIP).upper() for w in words or []]
        inlet = sum(1 for t in toks if t in ("INLET", "INLETS"))
        typed = sum(1 for t in toks if _TYPE_TOKEN_RE.match(t.replace("-", "")) or _SHEET_TOKEN_RE.match(t))
        if inlet and typed:
            scored.append((-(inlet + typed), page_no))
    return [p for _, p in sorted(scored)]


# ── model call ───────────────────────────────────────────────────────────

TOOL_NAME = "inlet_data"
MAX_TOKENS = 4000
PROMPT = (
    "You are reading a drainage sheet for a rebar estimator. List every standard-plan drainage inlet on it "
    "(schedule rows or plan callouts). Fill the tool with ONLY text printed on the sheet. For each dimension give "
    "value_text = just the dimension as printed, and verbatim = the printed text around it. Never convert, round "
    "or compute: if the inlet height is not printed as a dimension, set how to not_found and give the top and "
    "flowline elevations exactly as printed instead. Use null for anything not visible; never use typical values. "
    "One entry per inlet. Answer only by calling the inlet_data tool.")


def call_inlet_model(client: Any, model: str, full: Any, debug_dir: Any, on_usage: Any = None,
                     page: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """One tool call over the sheet. Returns the tool input, or None for no tool call, a bad
    shape, a reply cut off by the token limit, or any API error."""
    from datetime import datetime
    from pathlib import Path
    call_dir = None
    if debug_dir is not None:
        call_dir = Path(debug_dir) / "calls" / f"{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_inlet_read{f'_p{page}' if page is not None else ''}"
        _write_json(call_dir / "request.json", {"model": model, "max_tokens": MAX_TOKENS, "tool_choice": {"type": "auto"},
                                                "images": [list(full.size)], "prompt": PROMPT})
    try:
        resp = client.messages.create(
            model=model, max_tokens=MAX_TOKENS,
            tools=[{"name": TOOL_NAME, "description": "Inlets printed on the sheet", "input_schema": SCHEMA}],
            tool_choice={"type": "auto"},
            messages=[{"role": "user", "content": [_image_block(full), {"type": "text", "text": PROMPT}]}])
    except Exception as err:  # noqa: BLE001 — any failure means "not read"
        if call_dir is not None:
            _write_json(call_dir / "error.json", {"error_type": type(err).__name__, "error": str(err)[:500]})
        return None
    usage = {"context": "inlet_read", "input_tokens": int(getattr(resp.usage, "input_tokens", 0) or 0),
             "output_tokens": int(getattr(resp.usage, "output_tokens", 0) or 0),
             "stop_reason": getattr(resp, "stop_reason", None)}
    if on_usage is not None:
        on_usage(usage)
    read = next((getattr(b, "input", None) for b in (resp.content or [])
                 if getattr(b, "type", None) == "tool_use" and getattr(b, "name", TOOL_NAME) == TOOL_NAME), None)
    ok = (isinstance(read, dict) and isinstance(read.get("inlets"), list)
          and all(isinstance(i, dict) for i in read["inlets"]) and usage["stop_reason"] != "max_tokens")
    if call_dir is not None:
        _write_json(call_dir / "usage.json", usage)
        _write_json(call_dir / "response_parsed.json", read if ok else None)
    return read if ok else None


def read_inlets(client: Any, model: str, page_images: Dict[int, Any], page_words: Dict[int, List[Dict[str, Any]]],
                debug_dir: Any, on_usage: Any = None, can_read: Any = None) -> Dict[str, Any]:
    """Read every inlet page (best first, one call each), classify, group across pages.
    No fixed page limit: ``can_read()`` is asked before each page (the job's AI budget); the
    pages left when it says no are named as not read. A page whose read fails reads nothing
    and is named; the others count.
    Returns {"structures", "notes", "note_pages" (page per note), "pages" (pages read),
    "page" (first page read, or the first inlet page when none was read; None without one)}."""
    from PIL import Image
    pages = [p for p in find_inlet_pages(page_words) if p in page_images]
    if not pages:
        return {"structures": [], "notes": [], "note_pages": [], "pages": [], "page": None}
    classified: List[Dict[str, Any]] = []
    read_pages: List[int] = []
    failed: List[Tuple[str, Optional[int]]] = []
    unread: List[int] = []
    for k, page_no in enumerate(pages):
        if can_read is not None and not can_read():
            unread = pages[k:]
            break
        try:
            with Image.open(page_images[page_no]) as im:
                full = im.convert("RGB")
        except Exception:  # noqa: BLE001 — one bad page image must not lose the other pages
            full = None
        read = call_inlet_model(client, model, full, debug_dir, on_usage=on_usage, page=page_no) if full else None
        if not read:
            failed.append((f"page {page_no}: inlet page could not be read; its inlets are not listed", page_no))
            continue
        read_pages.append(page_no)
        for i in read["inlets"]:
            classified.append({**classify_inlet(i), "page": page_no})
    paged = unsolved_notes_paged(classified) + failed
    if unread:
        paged.append((f"inlet wording also on page(s) {', '.join(str(p) for p in unread)}: not read "
                       "(the job's AI budget is spent)", unread[0]))
    return {"structures": inlet_structures(classified), "notes": [n for n, _ in paged],
            "note_pages": [p for _, p in paged], "pages": read_pages,
            "page": read_pages[0] if read_pages else pages[0]}
