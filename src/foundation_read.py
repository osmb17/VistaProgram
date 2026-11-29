"""Foundation read: pile count and pile length for pile cages.

One focused read per job of the pile data table (and the plan around it) gives,
per support, how many piles it has and the elevations that set the pile length.
This module holds the trust rules (what may run cut-ready and what is held),
page finding, the model call, and attaching the facts to cage structures.

Trust (see docs/superpowers/specs/2026-11-28-pile-count-and-length-design.md):
- a count printed in a table / note is OBSERVED; a count of symbols or rows is
  INFERRED; two different counts for one support are a CONFLICT (no value);
- a printed pile length is OBSERVED, cut-off minus specified tip is DERIVED,
  a printed length that disagrees with the elevations is a CONFLICT;
- every value's quote must contain the value, or the value is dropped.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional

# ── schema ───────────────────────────────────────────────────────────────

_V = {"type": ["object", "null"],
      "properties": {"value": {"type": ["number", "null"]}, "verbatim": {"type": "string"}},
      "required": ["value", "verbatim"]}

COUNT_HOWS = ("printed_in_table", "printed_note", "pile_symbols_counted_on_plan",
              "coordinate_rows_counted", "not_found")
_PRINTED_HOWS = {"printed_in_table", "printed_note"}
_COUNTED_HOWS = {"pile_symbols_counted_on_plan", "coordinate_rows_counted"}

_COUNT = {"type": "object",
          "properties": {"value": {"type": ["integer", "null"]}, "verbatim": {"type": "string"},
                         "how": {"type": "string", "enum": list(COUNT_HOWS)}},
          "required": ["value", "verbatim", "how"]}

SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "supports": {"type": "array", "items": {"type": "object", "properties": {
            "location": {"type": "string", "description": "support / abutment / pier name exactly as printed"},
            "pile_type": {"type": "string", "description": "pile type text as printed, e.g. CIDH 24\" x 30'"},
            "pile_count": _COUNT,
            "alt_counts": {"type": "array", "items": _COUNT,
                           "description": "any other count for this same support seen elsewhere on the sheet"},
            "cutoff_elev_ft": _V, "specified_tip_elev_ft": _V, "design_tip_elev_ft": _V,
            "pile_length_ft": {**_V, "description": "only if a length is PRINTED (e.g. in the pile type); never computed"}},
            "required": ["location", "pile_count", "cutoff_elev_ft", "specified_tip_elev_ft"]}},
        "total_piles_printed": _V,
        "missing": {"type": "array", "items": {"type": "string"},
                    "description": "facts you looked for and could not see"}},
    "required": ["supports", "missing"]}

# ── quote check ──────────────────────────────────────────────────────────

_NUM_RE = re.compile(r"([+\-]?)(\d+(?:\.\d+)?)")


def quote_holds(value: Any, verbatim: Any) -> bool:
    """True when the printed quote contains the value (sign included).

    The quote is NFKC-normalized first so circled row numbers read as digits,
    and a Unicode minus counts as a minus. Unsigned numbers are positive.
    """
    if value is None or not verbatim:
        return False
    try:
        target = float(value)
    except (TypeError, ValueError):
        return False
    text = unicodedata.normalize("NFKC", str(verbatim)).replace("−", "-")
    for sign, num in _NUM_RE.findall(text):
        n = float(num)
        if sign == "-":
            n = -n
        if abs(n - target) < 1e-6:
            return True
    return False


_RANGE_RE = re.compile(r"(\d+)\s*(?:-|\u2013|\u2014|\bTO\b|\bTHRU\b|\bTHROUGH\b)\s*(\d+)", re.IGNORECASE)


def range_holds(count: Any, verbatim: Any) -> bool:
    """True when the quote prints a run of row / pile numbers that holds ``count`` items
    ("\u2464\u2013\u2469" = rows 5 to 10 = 6). Only for a count the reader made by counting rows."""
    if not verbatim or not isinstance(count, int):
        return False
    text = unicodedata.normalize("NFKC", str(verbatim))
    return any(int(b) - int(a) + 1 == count for a, b in _RANGE_RE.findall(text) if int(b) > int(a))


# ── diameter ─────────────────────────────────────────────────────────────

_FT_IN_RE = re.compile(r"(\d+)\s*'\s*-?\s*(\d+(?:\.\d+)?)\s*\"")
_IN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:\"|\bIN\b|\bINCH)", re.IGNORECASE)


def parse_diameter_in(pile_type: Any) -> Optional[float]:
    """Pile diameter in inches from the printed pile type, or None.

    `24" DIA CIDH`, `CIDH 24 in`, `2'-0" CISS`, `CIDH 24"X30'` all give 24.
    Feet-inches is tried first so `2'-0"` is not read as 0".
    (param_extract.normalize_dim is not used: it reads `24"X30'` as one 32'-0".)
    """
    if not pile_type:
        return None
    s = str(pile_type)
    m = _FT_IN_RE.search(s)
    if m:
        return float(m.group(1)) * 12 + float(m.group(2))
    m = _IN_RE.search(s)
    return float(m.group(1)) if m else None


# ── classify ─────────────────────────────────────────────────────────────

def _held_value(v: Any, label: str, missing: List[str]) -> Optional[Dict[str, Any]]:
    """{value, verbatim} when present and quoted; None (with a reason) otherwise."""
    if not isinstance(v, dict) or v.get("value") is None:
        return None
    if not quote_holds(v["value"], v.get("verbatim")):
        missing.append(f"{label}: quote does not contain the value")
        return None
    return {"value": float(v["value"]), "verbatim": str(v.get("verbatim", ""))}


def _classify_count(s: Dict[str, Any], missing: List[str]) -> Dict[str, Any]:
    reads = [s.get("pile_count")] + list(s.get("alt_counts") or [])
    good = []
    for r in reads:
        if not isinstance(r, dict) or r.get("how") not in (_PRINTED_HOWS | _COUNTED_HOWS):
            continue
        val = r.get("value")
        if not isinstance(val, (int, float)) or val != int(val) or int(val) < 1:
            continue
        if not quote_holds(val, r.get("verbatim")) and not (
                r["how"] in _COUNTED_HOWS and range_holds(int(val), r.get("verbatim"))):
            missing.append("pile count: quote does not contain the value")
            continue
        good.append((int(val), r["how"], str(r.get("verbatim", ""))))
    evidence = "; ".join(f'{how}: "{verb}"' for _, how, verb in good)
    if not good:
        return {"value": None, "class": None, "evidence": ""}
    if len({v for v, _, _ in good}) > 1:
        return {"value": None, "class": "CONFLICT", "evidence": evidence}
    cls = "OBSERVED" if any(how in _PRINTED_HOWS for _, how, _ in good) else "INFERRED"
    return {"value": good[0][0], "class": cls, "evidence": evidence}


def _classify_length(s: Dict[str, Any], missing: List[str]) -> Dict[str, Any]:
    printed = _held_value(s.get("pile_length_ft"), "pile length", missing)
    cutoff = _held_value(s.get("cutoff_elev_ft"), "cut-off elevation", missing)
    tip = _held_value(s.get("specified_tip_elev_ft"), "specified tip elevation", missing)
    design = _held_value(s.get("design_tip_elev_ft"), "design tip elevation", [])

    breakdown: Dict[str, Any] = {}
    derived = None
    if cutoff and tip:
        breakdown = {"cutoff_ft": cutoff["value"], "tip_ft": tip["value"]}
        if cutoff["value"] > tip["value"]:
            derived = (cutoff["value"] - tip["value"]) * 12.0
        else:
            missing.append("pile length: specified tip is not below the cut-off")
    else:
        if not cutoff:
            missing.append("pile length: cut-off elevation not printed")
        if not tip:
            missing.append("pile length: specified tip elevation not printed")

    parts = []
    if printed:
        parts.append(f'printed length "{printed["verbatim"]}"')
    if cutoff:
        parts.append(f'cut-off "{cutoff["verbatim"]}"')
    if tip:
        parts.append(f'specified tip "{tip["verbatim"]}"')
    if design:
        parts.append(f'design tip "{design["verbatim"]}" (evidence only)')
    evidence = "; ".join(parts)

    if printed:
        length = printed["value"] * 12.0
        breakdown = {"pile_length_ft": printed["value"], **breakdown}
        if derived is not None and abs(derived - length) > 1.0:
            return {"value": None, "class": "CONFLICT", "evidence": evidence, "breakdown": breakdown}
        return {"value": length, "class": "OBSERVED", "evidence": evidence, "breakdown": breakdown}
    if derived is not None:
        return {"value": derived, "class": "DERIVED", "evidence": evidence, "breakdown": breakdown}
    return {"value": None, "class": None, "evidence": evidence, "breakdown": breakdown}


def classify_support(s: Dict[str, Any]) -> Dict[str, Any]:
    """Apply the trust rules to one support from the read."""
    missing: List[str] = []
    count = _classify_count(s, missing)
    length = _classify_length(s, missing)
    if count["value"] is None and count["class"] is None:
        missing.append("pile count: not found")
    return {"location": str(s.get("location") or ""), "pile_type": str(s.get("pile_type") or ""),
            "diameter_in": parse_diameter_in(s.get("pile_type")),
            "count": count, "length_in": length, "missing": missing}


# ── page finding ─────────────────────────────────────────────────────────

PILE_WORDS = ("PILE DATA", "CIDH", "CISS", "TIP ELEV", "CUT-OFF", "CUT OFF")
_STRIP = ".,:;()[]"


def _norm_tokens(words: List[Dict[str, Any]]) -> List[str]:
    return [str(w.get("text", "")).strip().strip(_STRIP).upper() for w in words]


def _phrase_hits(tokens: List[str], phrase: str) -> int:
    parts = phrase.split()
    n = len(parts)
    return sum(1 for i in range(len(tokens) - n + 1) if tokens[i:i + n] == parts)


def find_pile_pages(pages: Dict[int, List[Dict[str, Any]]]) -> List[int]:
    """Pages whose words carry pile wording, most hits first (ties: lower page first)."""
    scored = []
    for page_no, words in pages.items():
        tokens = _norm_tokens(words or [])
        hits = sum(_phrase_hits(tokens, p) for p in PILE_WORDS)
        if hits:
            scored.append((-hits, page_no))
    return [p for _, p in sorted(scored)]


def table_crop(img: Any, words: List[Dict[str, Any]]) -> Any:
    """Crop around the "PILE DATA" heading: 30% of page width to its left through
    the right edge, 15% of page height above to 25% below. None without a heading.
    Word boxes must be in the image's pixel space."""
    tokens = _norm_tokens(words or [])
    W, H = img.size
    for i in range(len(tokens) - 1):
        if tokens[i] == "PILE" and tokens[i + 1] == "DATA":
            x, y = float(words[i]["bbox"][0]), float(words[i]["bbox"][1])
            box = (max(0, int(x - 0.30 * W)), max(0, int(y - 0.15 * H)), W, min(H, int(y + 0.25 * H)))
            return img.crop(box)
    return None


# ── model call ───────────────────────────────────────────────────────────

TOOL_NAME = "pile_data"
MAX_TOKENS = 3000
PROMPT = (
    "You are reading a structure foundation sheet for a rebar estimator. Image 1 is the whole sheet (small). "
    "Image 2, when present, is the pile data table area at full detail. Fill the tool with ONLY values printed "
    "on the sheet. Quote the printed text in every verbatim. Use null when a value is not visible; never use "
    "typical values. Pile count: give it only if printed, or if you counted pile symbols / coordinate rows "
    "yourself (say which in 'how'). If you see a second, different count for the same support, put it in "
    "alt_counts with its own quote. Answer only by calling the pile_data tool.")


def _image_block(img: Any) -> Dict[str, Any]:
    from .llm_claude import _encode_image_for_api  # keeps every image inside the model budget
    media_type, b64, _ = _encode_image_for_api(img)
    return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}}


def _write_json(path: Any, data: Any) -> None:
    import json
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


def _valid_read(read: Any) -> bool:
    return (isinstance(read, dict) and isinstance(read.get("supports"), list)
            and all(isinstance(s, dict) for s in read["supports"]))


def call_foundation_model(client: Any, model: str, full: Any, table: Any, debug_dir: Any,
                          on_usage: Any = None) -> Optional[Dict[str, Any]]:
    """One tool call over the whole sheet (+ the table crop). Returns the tool input,
    or None for no tool call, a bad shape, or any API error (the cage then runs as today).

    tool_choice is "auto": Opus 5.5 rejects a forced tool choice, so a reply
    without a tool_use block is simply "not read"."""
    from datetime import datetime
    from pathlib import Path
    content = [_image_block(full)] + ([_image_block(table)] if table is not None else [])
    content.append({"type": "text", "text": PROMPT})
    call_dir = None
    if debug_dir is not None:
        call_dir = Path(debug_dir) / "calls" / f"{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_foundation_read"
        _write_json(call_dir / "request.json", {
            "model": model, "max_tokens": MAX_TOKENS, "tool_choice": {"type": "auto"},
            "images": [list(full.size)] + ([list(table.size)] if table is not None else []),
            "prompt": PROMPT})
    try:
        resp = client.messages.create(
            model=model, max_tokens=MAX_TOKENS,
            tools=[{"name": TOOL_NAME, "description": "Pile facts from the sheet", "input_schema": SCHEMA}],
            tool_choice={"type": "auto"},
            messages=[{"role": "user", "content": content}])
    except Exception as err:  # noqa: BLE001 — any failure means "not read"
        if call_dir is not None:
            _write_json(call_dir / "error.json", {"error_type": type(err).__name__, "error": str(err)[:500]})
        return None
    usage = {"context": "foundation_read",
             "input_tokens": int(getattr(resp.usage, "input_tokens", 0) or 0),
             "output_tokens": int(getattr(resp.usage, "output_tokens", 0) or 0),
             "stop_reason": getattr(resp, "stop_reason", None)}
    if on_usage is not None:
        on_usage(usage)
    read = next((getattr(b, "input", None) for b in (resp.content or [])
                 if getattr(b, "type", None) == "tool_use" and getattr(b, "name", TOOL_NAME) == TOOL_NAME), None)
    if not _valid_read(read) or usage["stop_reason"] == "max_tokens":   # a cut-off list would undercount
        read = None
    if call_dir is not None:
        _write_json(call_dir / "usage.json", usage)
        _write_json(call_dir / "response_parsed.json", read)
    return read


def read_foundation(client: Any, model: str, page_images: Dict[int, Any], page_words: Dict[int, List[Dict[str, Any]]],
                    debug_dir: Any, on_usage: Any = None) -> List[Dict[str, Any]]:
    """Find the pile page, crop its table, make one call, classify each support.
    [] when no page has pile wording or nothing was read."""
    from PIL import Image
    pages = [p for p in find_pile_pages(page_words) if p in page_images]
    if not pages:
        return []
    page_no = pages[0]
    with Image.open(page_images[page_no]) as im:
        full = im.convert("RGB")
    table = table_crop(full, page_words.get(page_no) or [])
    read = call_foundation_model(client, model, full, table, debug_dir, on_usage=on_usage)
    if not read:
        return []
    out = classify_read(read)
    for c in out:
        c["page"] = page_no
    return out


def classify_read(read: Dict[str, Any]) -> List[Dict[str, Any]]:
    """classify_support for each support, plus the read-level checks: the reader's own
    "missing" notes go on every support, and with several supports a "printed" count equal
    to the sheet's printed TOTAL is a total filed under one support, so it is INFERRED."""
    notes = [f"read: {m}" for m in (read.get("missing") or []) if isinstance(m, str)]
    total = _held_value(read.get("total_piles_printed"), "total piles", [])
    out = []
    for s in read.get("supports") or []:
        c = classify_support(s)
        c["missing"].extend(notes)
        out.append(c)
    if total and len(out) > 1:
        for c in out:
            if c["count"]["class"] == "OBSERVED" and c["count"]["value"] == int(total["value"]):
                c["count"]["class"] = "INFERRED"
                c["count"]["evidence"] += f' (equals the printed total "{total["verbatim"]}"; may be the job total)'
    return out


# ── attach to cages ──────────────────────────────────────────────────────

_CAGE_ARCHETYPES = {"drilled_shaft_cage"}
_PILE_LABEL_RE = re.compile(r" (?:PILES?|PILING|CIDH|CISS) ")
_DIA_TOL_IN = 0.5
_LEN_TOL_IN = 1.0


def _words_of(text: Any) -> str:
    return " " + " ".join(re.findall(r"[A-Z0-9]+", str(text or "").upper())) + " "


def _cage_diameter_in(struct: Dict[str, Any]) -> Optional[float]:
    from .param_extract import normalize_dim
    hd = (struct.get("cage_params") or {}).get("hole_diameter")
    return normalize_dim(hd.get("verbatim") if isinstance(hd, dict) else hd)


def _support_key(s: Dict[str, Any]) -> tuple:
    return (s.get("location", ""), s.get("pile_type", ""))


def _combine_count(sups: List[Dict[str, Any]], size_only: bool) -> Dict[str, Any]:
    counts = [s["count"] for s in sups]
    evidence = "; ".join(f'{s["location"]}: {s["count"]["evidence"] or "not found"}' for s in sups)
    if size_only:
        evidence += " (matched by pile size only)"
    if any(c["class"] == "CONFLICT" for c in counts):
        return {"value": None, "class": "CONFLICT", "evidence": evidence}
    if any(c["value"] is None for c in counts):
        return {"value": None, "class": None, "evidence": evidence}
    cls = "INFERRED" if size_only or any(c["class"] == "INFERRED" for c in counts) else "OBSERVED"
    return {"value": sum(c["value"] for c in counts), "class": cls, "evidence": evidence}


def _combine_length(sups: List[Dict[str, Any]]) -> Dict[str, Any]:
    lens = [s["length_in"] for s in sups]
    evidence = "; ".join(f'{s["location"]}: {s["length_in"]["evidence"] or "no elevations"}' for s in sups)
    breakdown = next((L["breakdown"] for L in lens if (L.get("breakdown") or {}).get("cutoff_ft") is not None),
                     lens[0].get("breakdown") or {})
    if any(L["class"] == "CONFLICT" for L in lens):
        return {"value": None, "class": "CONFLICT", "evidence": evidence, "breakdown": breakdown}
    if any(L["value"] is None for L in lens):
        return {"value": None, "class": None, "evidence": evidence, "breakdown": breakdown}
    vals = [L["value"] for L in lens]
    if max(vals) - min(vals) > _LEN_TOL_IN:
        return {"value": None, "class": "CONFLICT", "evidence": evidence, "breakdown": breakdown}
    cls = "DERIVED" if any(L["class"] == "DERIVED" for L in lens) else "OBSERVED"
    return {"value": vals[0], "class": cls, "evidence": evidence, "breakdown": breakdown}


_MATCH_WHY = {"location": "named", "pile_size": "only cage of this pile size on the page",
              "pile_size_label": "the only cage of this pile size on the page labelled as a pile"}


def attach_foundation(structs: List[Dict[str, Any]], supports: List[Dict[str, Any]],
                      used: Optional[set] = None, eligible: Any = None) -> List[Dict[str, Any]]:
    """Set struct["foundation"] on the pile cages the supports belong to. Returns structs.

    A cage takes the supports of its pile diameter (±0.5") that its label / ref names.
    When none is named and it is the page's only cage of that diameter (a typical
    detail), it takes every support of that diameter, and the match is by pile size
    only (a printed count is then INFERRED). A support named by two cages attaches to
    neither; ``used`` (shared across the job's pages) lets a support attach only once.
    ``eligible(struct) -> bool``: only cage reads the engine can build take part (the page
    cage pass passes one; a plan view or a pile table read as a "cage" never takes the facts).
    """
    used = used if used is not None else set()
    cages = [(i, s, _cage_diameter_in(s)) for i, s in enumerate(structs)
             if isinstance(s.get("cage_params"), dict)
             and s["cage_params"].get("archetype") in _CAGE_ARCHETYPES and not s.get("view_of")
             and (eligible is None or eligible(s))]
    free = [s for s in supports if _support_key(s) not in used and s.get("diameter_in") is not None]

    def same_dia(a: Optional[float], b: Optional[float]) -> bool:
        return a is not None and b is not None and abs(a - b) <= _DIA_TOL_IN

    named: Dict[int, List[int]] = {}
    for ci, s, dia in cages:
        text = _words_of(f'{s.get("structure_label", "")} {s.get("structure_ref", "")}')
        for si, sup in enumerate(free):
            loc = _words_of(sup["location"])
            if loc.strip() and loc in text and same_dia(dia, sup["diameter_in"]):
                named.setdefault(si, []).append(ci)

    plan: Dict[int, tuple] = {}
    for ci, s, dia in cages:
        mine = [si for si, cis in named.items() if ci in cis]
        if mine:
            if all(len(named[si]) == 1 for si in mine):
                plan[ci] = ([free[si] for si in mine], "location")
            continue
        peers = [c for c in cages if same_dia(c[2], dia)]
        if len(peers) > 1:
            # Several cage reads of this size: the one labelled as a pile is the pile cage
            # (e.g. an abutment section read as a cage is not); two such, or none, is ambiguous.
            peers = [c for c in peers if _PILE_LABEL_RE.search(_words_of(
                f'{c[1].get("structure_label", "")} {c[1].get("structure_ref", "")}'))]
            if len(peers) != 1 or peers[0][0] != ci:
                continue
            tie = True
        else:
            tie = False
        sized = [sup for si, sup in enumerate(free) if same_dia(dia, sup["diameter_in"]) and si not in named]
        if len(peers) == 1 and sized:
            plan[ci] = (sized, "pile_size_label" if tie else "pile_size")

    for ci, (sups, how) in plan.items():
        s = structs[ci]
        s["foundation"] = {
            "count": _combine_count(sups, size_only=(how != "location")),
            "length_in": _combine_length(sups),
            "supports": [x["location"] for x in sups],
            "match": how,
            "missing": sorted({m for x in sups for m in x.get("missing", [])}),
            "why": (f'{_MATCH_WHY[how]}; '
                    f'pile type {sups[0]["pile_type"]}')}
        used.update(_support_key(x) for x in sups)
    return structs


# ── into the cage solver dims ────────────────────────────────────────────

DEPTH_KEY = "cage_depth_ft"
COUNT_DIM_KEY = "_cage_count"
_EXT_RE = re.compile(r"\b(EXTENSION|PROJECTION|EMBED(?:MENT)?\s+INTO)\b", re.IGNORECASE)


def _ft_in(inches: float) -> str:
    ft, rem = divmod(round(float(inches), 2), 12.0)
    rem = round(rem, 2)
    return f"{int(ft)}'-{rem:g}\""


def _extension_in(reading: Any) -> tuple:
    """(inches, clause) for ONE printed extension / projection / embed clause on the
    cage's own depth reading; (None, None) for none or more than one."""
    from .param_extract import normalize_dim
    text = str(reading.get("verbatim") if isinstance(reading, dict) else reading or "")
    clauses = [c.strip() for c in re.split(r"[,;+]|\bPLUS\b", text, flags=re.IGNORECASE) if c.strip()]
    hits = [(normalize_dim(c), c) for c in clauses if _EXT_RE.search(c)]
    hits = [h for h in hits if h[0] is not None and h[0] > 0]
    return hits[0] if len(hits) == 1 else (None, None)


def apply_to_cage_dims(struct: Dict[str, Any], dims: Dict[str, Any], info: Dict[str, Any]) -> None:
    """Feed struct["foundation"] into the circular cage solver dims, IN PLACE.

    Depth: a pile length is not the cage length (the cage may run into a cap), so it
    never makes the depth OBSERVED. It fills a depth the read left empty, plus one
    extension printed on the cage's own depth reading, and runs UNRESOLVED (the
    verticals are withheld until the estimator confirms). A printed depth that
    differs from it by more than 1" runs UNRESOLVED with both values.
    Count: dims["_cage_count"] for the engine contract; rows are untouched.
    """
    f = struct.get("foundation")
    if not isinstance(f, dict):
        return
    dims[COUNT_DIM_KEY] = {**f.get("count", {}), "supports": list(f.get("supports") or []), "match": f.get("match")}
    L = f.get("length_in") or {}
    reading = (struct.get("cage_params") or {}).get("cage_depth")
    ext_in, ext_clause = _extension_in(reading)
    depth_ft = dims.get(DEPTH_KEY)
    printed_in = float(depth_ft) * 12.0 if depth_ft not in (None, "") else None
    if printed_in is not None and ext_in is not None and abs(printed_in - ext_in) <= _LEN_TOL_IN:
        printed_in = None            # the only number on the depth reading is the extension
    prov = dims.setdefault("_provenance", {})
    evidence = dims.setdefault("_evidence", {})
    unverified = info.setdefault("unverified", [])
    already_unresolved = str(prov.get(DEPTH_KEY) or "").upper() == "UNRESOLVED" or \
        any(u[0] == DEPTH_KEY for u in unverified)
    source = L.get("evidence") or ""

    def hold(value_in: float, why: str, confirmable: bool = True) -> None:
        dims[DEPTH_KEY] = round(value_in / 12.0, 4)
        prov[DEPTH_KEY] = "UNRESOLVED"
        evidence[DEPTH_KEY] = why
        unverified[:] = [u for u in unverified if u[0] != DEPTH_KEY] + [(DEPTH_KEY, why)]
        f["applied"] = {"cage_depth_in": round(value_in, 2), "why": why}
        if not confirmable:
            return
        # Marks the depth as the pile read's, so the Release panel offers it for confirmation.
        dims.setdefault("_provenance_extra", {})[DEPTH_KEY] = {
            "source": "foundation_read", "supports": list(f.get("supports") or []),
            "breakdown": {**(L.get("breakdown") or {}), "pile_length_in": L.get("value"),
                          "extension_in": ext_in, "extension_text": ext_clause,
                          "printed_cage_depth_in": printed_in}}

    if L.get("value") is None:
        why = (f"pile length {'conflicts' if L.get('class') == 'CONFLICT' else 'not set'} "
               f"({source or 'no elevations read'})")
        f["applied"] = {"cage_depth_in": None, "why": why}
        if printed_in is None and depth_ft not in (None, ""):
            hold(float(depth_ft) * 12.0, f"the printed value is the rebar extension ({ext_clause}), "
                                         f"not the cage depth; {why}", confirmable=False)
        return
    if printed_in is not None and already_unresolved:
        # The read's own depth is already held for its own reason: kept as it is (never
        # replaced, never offered as the pile read's); the pile length is added as evidence.
        evidence[DEPTH_KEY] = f"{evidence.get(DEPTH_KEY) or 'cage depth unresolved'}; pile read: {source}"
        f["applied"] = {"cage_depth_in": None, "why": "the read's own depth is unresolved; kept, pile length is evidence"}
        unverified[:] = [(k, evidence[DEPTH_KEY] if k == DEPTH_KEY else w) for k, w in unverified]
        return
    length = float(L["value"])
    if L.get("class") == "DERIVED":
        b = L.get("breakdown") or {}
        basis = (f"derived from the pile table: cut-off {b['cutoff_ft']:g} − tip {b['tip_ft']:g} = {_ft_in(length)}"
                 if b.get("cutoff_ft") is not None and b.get("tip_ft") is not None
                 else f"pile length {_ft_in(length)} from the pile table ({source})")
    else:
        basis = f"printed pile length {_ft_in(length)} ({source}); a pile length is not always the cage length"
    if printed_in is None:
        total = length + (ext_in or 0.0)
        ext_txt = f" + printed extension {_ft_in(ext_in)} (\"{ext_clause}\")" if ext_in else ""
        hold(total, f"{basis}{ext_txt} = {_ft_in(total)} cage depth; confirm before cutting")
    elif abs(printed_in - length) > _LEN_TOL_IN:
        hold(printed_in, f"printed cage depth {_ft_in(printed_in)} differs from the pile length: {basis}; "
                         f"confirm which governs")
    else:
        hold(printed_in, f"cage depth {_ft_in(printed_in)} equals the pile length ({basis}); it may be the pile "
                         f"length copied from the pile table, and the cage may run into the cap: confirm the cage length")
