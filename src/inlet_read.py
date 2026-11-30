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

_ONE_DIM_RE = re.compile(
    r"^\s*(?:\d+\s*'\s*(?:-?\s*\d+(?:\.\d+)?(?:\s+\d+/\d+)?\s*\"?)?|\d+(?:\.\d+)?(?:\s+\d+/\d+)?\s*\"|\d+(?:\.\d+)?\s*')\s*$")


def _norm(text: Any) -> str:
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = s.replace("′", "'").replace("’", "'").replace("″", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip().upper()


def _dim_in(d: Any, label: str, missing: List[str]) -> Optional[Tuple[float, str]]:
    """(inches, quote) for a quoted dimension: its text is ONE dimension and sits in its quote."""
    from .param_extract import normalize_dim
    if not isinstance(d, dict) or not str(d.get("value_text") or "").strip():
        return None
    text, verb = str(d["value_text"]), str(d.get("verbatim") or "")
    if not _ONE_DIM_RE.match(text):
        missing.append(f"{label}: \"{text.strip()}\" is not one printed dimension")
        return None
    if _norm(text).replace(" ", "") not in _norm(verb).replace(" ", ""):
        missing.append(f"{label}: quote does not contain the value")
        return None
    val = normalize_dim(text)
    if val is None or val <= 0:
        missing.append(f"{label}: could not read \"{text.strip()}\"")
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
    if c["inlet_type"] in VARIABLE_BOX_TYPES:
        lacking = [n for n, v in (("wall thickness", c["wall_thick_in"]), ("box length", c["box_length_in"]),
                                  ("grate type", c["grate_type"])) if v is None]
        if lacking:
            return f"{who}: Type {c['inlet_type']} needs a printed {', '.join(lacking)}"
    return None


def _key(c: Dict[str, Any]) -> tuple:
    return (c["inlet_type"], round(c["height"]["value_in"], 2), c["height"]["class"],
            c["wall_thick_in"], c["box_length_in"], c["grate_type"])


def _conflicting_marks(classified: List[Dict[str, Any]]) -> set:
    seen: Dict[str, set] = {}
    for c in classified:
        if c["mark"] and _why_unsolved(c) is None:
            seen.setdefault(c["mark"], set()).add(_key(c))
    return {m for m, keys in seen.items() if len(keys) > 1}


def unsolved_notes(classified: List[Dict[str, Any]]) -> List[str]:
    """One plain reason per inlet that gets no structure."""
    out = [w for w in (_why_unsolved(c) for c in classified) if w]
    out += [f"{m}: read twice with different values; not solved" for m in sorted(_conflicting_marks(classified))]
    return out


def inlet_structures(classified: List[Dict[str, Any]], page: int) -> List[Dict[str, Any]]:
    """One structure per group of identical solvable inlets, ready for the parametric dispatcher
    (plan code G_INLET). Rows are one inlet's bars; the group size rides as a count."""
    bad = _conflicting_marks(classified)
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for c in classified:
        if _why_unsolved(c) is None and c["mark"] not in bad:
            members = groups.setdefault(_key(c), [])
            if not c["mark"] or all(m["mark"] != c["mark"] for m in members):   # one mark counts once
                members.append(c)
    out = []
    for key, members in groups.items():
        first = members[0]
        marks = [m["mark"] for m in members if m["mark"]]
        params: Dict[str, Any] = {
            "plan_code": "G_INLET", "inlet_type": first["inlet_type"],
            "H_ft": round(first["height"]["value_in"] / 12.0, 4),
            "h_trust": first["height"]["class"], "h_evidence": first["height"]["evidence"],
            "structure_count": len(members), "count_trust": "INFERRED",
            "count_evidence": f"{len(members)} inlet(s) read: {', '.join(marks) or 'unmarked'}"}
        if first["wall_thick_in"] is not None:
            params["T_in"] = first["wall_thick_in"]
        if first["inlet_type"] in VARIABLE_BOX_TYPES:
            params["L1_ft"] = round(first["box_length_in"] / 12.0, 4)
            params["grate_type"] = first["grate_type"]
        out.append({"structure_label": f"Type {first['inlet_type']} inlet",
                    "structure_ref": ", ".join(marks)[:120] or f"Type {first['inlet_type']} inlets",
                    "element_type": "inlet", "page_number": page, "dimensions": {}, "rebar_callouts": [],
                    "caltrans_params": params, "inlet_read": {"marks": marks, "height": first["height"]}})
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


def call_inlet_model(client: Any, model: str, full: Any, debug_dir: Any, on_usage: Any = None) -> Optional[Dict[str, Any]]:
    """One tool call over the sheet. Returns the tool input, or None for no tool call, a bad
    shape, a reply cut off by the token limit, or any API error."""
    from datetime import datetime
    from pathlib import Path
    call_dir = None
    if debug_dir is not None:
        call_dir = Path(debug_dir) / "calls" / f"{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_inlet_read"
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
                debug_dir: Any, on_usage: Any = None) -> Dict[str, Any]:
    """Find the inlet page, make one call, classify, group.
    Returns {"structures": [...], "notes": [...], "page": int | None}."""
    from PIL import Image
    pages = [p for p in find_inlet_pages(page_words) if p in page_images]
    if not pages:
        return {"structures": [], "notes": [], "page": None}
    page_no = pages[0]
    with Image.open(page_images[page_no]) as im:
        full = im.convert("RGB")
    read = call_inlet_model(client, model, full, debug_dir, on_usage=on_usage)
    if not read:
        return {"structures": [], "notes": [], "page": page_no}
    classified = [classify_inlet(i) for i in read["inlets"]]
    return {"structures": inlet_structures(classified, page_no), "notes": unsolved_notes(classified), "page": page_no}
