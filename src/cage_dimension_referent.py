"""
Cage dimension referent: WHAT a cage extent reading measures, before it becomes a number.

Why (recorded reads of G06, G07 and the pole base by three model providers, 2026-11-11):
the cage contract has one slot for the cage's axis extent (``cage_depth`` /
``cage_length``) and records who set it (dimension authority), but not what it
measures. Readers put into that slot whatever vertical text is near the cage:

    "11'-0\" total (1'-0\" above finished surface + 10'-0\" below)"
    "10'-0\" pier depth (11'-0\" total ...; 25\" MIN EMBEDMENT FROM TOP OF NUT; ...)"
    "5ft 3in above grade + 4'-0\" min embedment below finish grade"
    "24\" MIN EMBED"

and ``normalize_dim`` reduces the string to one number by first match -- the first
feet token and the first inch token, wherever they are ("24\" MIN EMBED, 5'-3\""
gives 5 ft + 24 in). The result ran as an OBSERVED design dimension. The same drawing
gave 9'-7" cut-ready, 10'-7" withheld or a refused cage depending only on which
number the reader wrote first, and an embedment note listed as a second candidate
turned a readable cage into a dimension-authority CONFLICT with no rows.

What this does (pure, deterministic, no model call, nothing invented):

  1. ``read_dimensions`` splits a reading into its printed dimension tokens, each
     with the role words of its own clause (embedment, MIN/MAX, clear, above /
     below, total).
  2. ``resolve_extent`` decides what the slot may be used for:
       single     one printed value: used as before, untouched.
       unresolved several different extent values, a segment of a longer member, a
                  bare minimum, or a reader-declared non-member referent: ONE printed
                  token runs (never a blend), labelled UNRESOLVED, so the contract
                  withholds every cut built on it and names the alternatives.
       withdrawn  the reading is only an embedment / clearance requirement: it is not
                  a cage extent at all and never reaches the engine.
     Candidates that are requirements are moved out of the conflict set and kept as
     related evidence.
  3. ``resolve_cage_extents`` applies that to a cage_params instance and returns the
     canonical record (``dimension_referents``) carried in ``cage_params_extraction``.

Canonical, backward-compatible reader fields (optional; older reads carry none and
behave as before unless the text itself shows the problem):
    <extent>.measures   "member" | "overall" | "cage" | "segment" | "embedment" |
                        "clearance" | "unknown"
    <extent>.from / .to the datums the dimension runs between, verbatim
    axis_dimensions     every printed dimension along the cage axis:
                        [{"verbatim", "measures", "from", "to"}]
The engine's extent is the concrete member the cage sits in (it subtracts the end
clearances itself), so "cage" (the bars' own length) is not the same quantity.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

# archetype -> the slot holding the cage's axis extent
EXTENT_FIELDS = {"drilled_shaft_cage": "cage_depth", "rectangular_cage": "cage_length"}
SOLVER_KEYS = {"cage_depth": "cage_depth_ft", "cage_length": "cage_length_ft"}

# Reader fields this module understands in addition to the archetype schema
# (src/param_extract.validate_params_instance accepts them; nothing requires them).
DIM_REFERENT_KEYS = ("measures", "from", "to")
AXIS_DIMENSIONS_KEY = "axis_dimensions"

_MEMBER = {"member", "concrete", "pier", "hole", "shaft", "column", "pedestal", "overall", "total"}
_REQUIREMENT = {"embedment", "embed", "clearance", "clear", "cover", "anchor", "lap"}
_NOT_MEMBER = {"cage", "bars", "bar", "segment", "projection", "above_grade", "below_grade", "unknown", ""}

_FT = r"(?:'|\u2019|\u2032|ft\b\.?|feet\b|foot\b)"
_IN = r"(?:\"|''|\u201d|\u2033|in\b\.?|inch(?:es)?\b)"
_FRAC = r"(?:\s+\d+/\d+|-\d+/\d+|\.\d+)?"
_DIM_RE = re.compile(
    rf"(?<![\w#./])(?:(?P<ft>\d{{1,3}}(?:\.\d+)?)\s*{_FT}(?:\s*-?\s*(?P<fi>\d{{1,2}}{_FRAC})\s*{_IN}?)?"
    rf"|(?P<inch>\d{{1,3}}{_FRAC})\s*{_IN})", re.I)
_CLAUSE_SPLIT_RE = re.compile(r"[;()+=,\n]|\s[\u2013\u2014]\s|\band\b|\bplus\b", re.I)

_CUES = (
    ("embedment", re.compile(r"\bembed", re.I)),
    ("limit", re.compile(r"\bmin(?:imum)?\b\.?|\bmax(?:imum)?\b\.?", re.I)),
    ("clear", re.compile(r"\bcl(?:ea)?r\b\.?|\bclearance\b|\bcover\b", re.I)),
    ("above", re.compile(r"\babove\b|\bproject(?:s|ion|ing)?\b|\breveal\b|\bstick[\s-]?up\b|\bexposed\b", re.I)),
    ("below", re.compile(r"\bbelow\b", re.I)),
    ("total", re.compile(r"\btotal\b|\boverall\b", re.I)),
)
_SEGMENT_CUES = {"above", "below"}
# The reader says the extent is not on this view (real pile sheets, 2026-11-28: "not shown (cut-off to
# tip elevation per Note 1) + 4'-0\" rebar extension"). Any dimension in such a reading measures
# something else; it never becomes the cage extent as a single reading.
_ABSENT_RE = re.compile(r"\bnot\s+(?:shown(?!\s+to\s+scale)|dimensioned|defined|given|stated|indicated|legible|on\s+this\s+(?:sheet|page|view))\b",
                        re.I)


def _inches(m: "re.Match[str]") -> float:
    def num(tok: str) -> float:
        tok = tok.strip()
        fr = re.match(r"^(\d+)?(?:[\s-]+)?(\d+)/(\d+)$", tok)
        if fr:
            return float(fr.group(1) or 0) + float(fr.group(2)) / float(fr.group(3))
        return float(tok)
    if m.group("ft") is not None:
        return float(m.group("ft")) * 12.0 + (num(m.group("fi")) if m.group("fi") else 0.0)
    return num(m.group("inch"))


def read_dimensions(text: Any) -> List[Dict[str, Any]]:
    """Every printed dimension token in ``text``, in order, with the role words of
    its own clause. ``role`` is "requirement" for an embedment, clearance or bare
    minimum / maximum (a limit on something, not a measured extent), else "extent".
    Text with no marked dimension ("11-0", "NOT SHOWN") returns []."""
    out: List[Dict[str, Any]] = []
    for clause in _CLAUSE_SPLIT_RE.split(str(text or "")):
        for m in _DIM_RE.finditer(clause):
            try:
                value = round(_inches(m), 3)
            except (ValueError, ZeroDivisionError):
                continue
            if value <= 0:
                continue
            cues = [name for name, rx in _CUES if rx.search(clause)]
            role = "requirement" if {"embedment", "clear"} & set(cues) or "limit" in cues else "extent"
            out.append({"verbatim": m.group(0).strip(), "value_in": value, "cues": cues, "role": role,
                        "clause": " ".join(clause.split())})
    return out


def _distinct(readings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: List[Dict[str, Any]] = []
    for r in readings:
        if not any(abs(r["value_in"] - o["value_in"]) < 0.01 for o in seen):
            seen.append(r)
    return seen


def _describe(r: Dict[str, Any]) -> str:
    return f"{r['verbatim']} ({r['clause']})" if r["clause"] and r["clause"] != r["verbatim"] else r["verbatim"]


def resolve_extent(field: str, raw: Any, axis_dimensions: Any = None) -> Dict[str, Any]:
    """Canonical referent record for one extent slot.

    Returns {"field", "status": "absent" | "single" | "unresolved" | "withdrawn",
    "as_read", "runs_on": reading | None, "readings", "related", "why"}.
    ``runs_on`` is always one printed token; nothing is summed or blended here."""
    obj = raw if isinstance(raw, dict) else {}
    verbatim = obj.get("verbatim") if isinstance(raw, dict) else raw
    rec: Dict[str, Any] = {"field": field, "status": "absent", "as_read": verbatim, "runs_on": None,
                           "readings": [], "related": [], "why": ""}
    if not isinstance(verbatim, str) or not verbatim.strip():
        return rec
    readings = read_dimensions(verbatim)
    rec["readings"] = readings
    if not readings:
        rec["status"] = "single"      # unmarked / unparseable text: existing input checks own it
        return rec
    if _ABSENT_RE.search(verbatim):
        rec.update(status="unresolved", runs_on=readings[0],
                   why=f"{field} '{verbatim}': the reading says the extent is not shown here; "
                       f"{readings[0]['verbatim']} measures something else and runs as UNRESOLVED, "
                       f"withholding the cuts built on it")
        return rec
    extents = _distinct([r for r in readings if r["role"] == "extent"])
    reqs = _distinct([r for r in readings if r["role"] == "requirement"])
    rec["related"] = [_describe(r) for r in reqs]
    measures = str(obj.get("measures") or "").strip().lower().replace(" ", "_")
    declared = "measures" in obj

    if declared and measures in _REQUIREMENT:
        rec.update(status="withdrawn", why=f"{field} '{verbatim}' is declared a {measures} dimension by the reader, "
                                           f"not the extent of the member the cage sits in; not used as a cage extent")
        return rec
    if not extents:
        limit_only = [r for r in reqs if "limit" in r["cues"] and not {"embedment", "clear"} & set(r["cues"])]
        if limit_only:
            rec.update(status="unresolved", runs_on=limit_only[0],
                       why=f"{field} '{verbatim}' is a stated minimum / maximum, not a measured extent; "
                           f"{limit_only[0]['verbatim']} runs as UNRESOLVED and withholds the cuts built on it")
            return rec
        rec.update(status="withdrawn",
                   why=f"{field} '{verbatim}' is an embedment / clearance requirement, not the extent of the cage "
                       f"or of the member it sits in; not used as a cage extent")
        return rec
    lead = extents[0]
    if len(extents) > 1:
        rec.update(status="unresolved", runs_on=lead,
                   why=f"{field} reading holds {len(extents)} different printed dimensions "
                       f"({'; '.join(_describe(r) for r in extents)}); which one the cage spans is not stated — "
                       f"{lead['verbatim']} (written first) runs as UNRESOLVED and withholds the cuts built on it")
        return rec
    if reqs and _SEGMENT_CUES & set(lead["cues"]):
        rec.update(status="unresolved", runs_on=lead,
                   why=f"{field} '{verbatim}': {_describe(lead)} is one segment of a member that continues "
                       f"({'; '.join(_describe(r) for r in reqs)}); the cage extent is not stated — "
                       f"{lead['verbatim']} runs as UNRESOLVED and withholds the cuts built on it")
        return rec
    if declared and measures in _NOT_MEMBER:
        what = {"cage": "the cage's own length (the engine subtracts end clearances from a member length)",
                "bars": "the bars' own length (the engine subtracts end clearances from a member length)",
                "bar": "the bars' own length (the engine subtracts end clearances from a member length)"}.get(
                    measures, f"declared '{measures or 'unknown'}' by the reader, not the full member")
        rec.update(status="unresolved", runs_on=lead,
                   why=f"{field} '{verbatim}' is {what}; {lead['verbatim']} runs as UNRESOLVED and withholds "
                       f"the cuts built on it")
        return rec
    # A reader-listed axis: other printed dimensions along the cage, with no datums on the slot.
    others: List[Dict[str, Any]] = []
    for entry in axis_dimensions or []:
        e = entry if isinstance(entry, dict) else {"verbatim": entry}
        if str(e.get("measures") or "").strip().lower() in _REQUIREMENT:
            continue
        for r in read_dimensions(e.get("verbatim")):
            if r["role"] == "extent" and abs(r["value_in"] - lead["value_in"]) >= 0.01:
                others.append({**r, "clause": " ".join(str(e.get(k) or "") for k in ("verbatim", "measures", "from", "to")
                                                       if e.get(k)).strip()})
    others = _distinct(others)
    if others and not (str(obj.get("from") or "").strip() and str(obj.get("to") or "").strip()):
        rec.update(status="unresolved", runs_on=lead,
                   why=f"{field} '{verbatim}': the drawing prints other dimensions along the cage axis "
                       f"({'; '.join(_describe(r) for r in others)}) and the reading does not say between which "
                       f"datums the cage runs — {lead['verbatim']} runs as UNRESOLVED and withholds the cuts built on it")
        return rec
    rec.update(status="single", runs_on=lead)
    return rec


def _canonical(raw: Any, reading: Dict[str, Any], as_read: str) -> Dict[str, Any]:
    """The slot with ONE printed token as its verbatim; the full reading is kept."""
    base = dict(raw) if isinstance(raw, dict) else {}
    base["verbatim"] = reading["verbatim"]
    base["_as_read"] = as_read
    return base


def resolve_cage_extents(archetype: str, params: Dict[str, Any], already_unverified: bool = False
                         ) -> Tuple[List[Dict[str, Any]], List[Tuple[str, str]], List[str]]:
    """Apply ``resolve_extent`` to a cage_params instance, IN PLACE.

    Returns (records, unverified, problems):
      records     the canonical ``dimension_referents`` list (one per extent slot read)
      unverified  (solver_key, why) for values that run UNRESOLVED
      problems    review notes for withdrawn readings and set-aside candidates
    A slot the chain resolver already summed, and a single printed value, are left as read.
    ``already_unverified``: the arithmetic rule (parametric_dispatcher._cage_unverified_dimensions)
    already runs this slot UNRESOLVED; its value and reason stand, only the record is added."""
    field = EXTENT_FIELDS.get(archetype)
    if not field or field not in params:
        return [], [], []
    raw = params.get(field)
    if isinstance(raw, dict) and str(raw.get("source_ref") or "").startswith("sum of printed dimension segments"):
        return [], [], []
    rec = resolve_extent(field, raw, params.get(AXIS_DIMENSIONS_KEY))
    unverified: List[Tuple[str, str]] = []
    problems: List[str] = []
    key = SOLVER_KEYS[field]

    # Candidates: a requirement is not "another value for the SAME dimension".
    if isinstance(raw, dict) and raw.get("candidates"):
        kept, aside = [], []
        for c in raw["candidates"]:
            cv = c.get("verbatim") if isinstance(c, dict) else c
            rs = read_dimensions(cv)
            ext = _distinct([r for r in rs if r["role"] == "extent"])
            if rs and not ext:
                aside.append(str(cv))
                continue
            if isinstance(c, dict) and len(_distinct(rs)) > 1 and ext:
                c = _canonical(c, ext[0], str(cv))
            kept.append(c)
        if aside:
            raw = dict(raw, candidates=kept)
            params[field] = raw
            rec["related"] += aside
            problems.append(f"{field}: candidate(s) {aside} are embedment / clearance requirements, not other values "
                            f"of the cage extent; kept as evidence, not as a conflict")

    as_read = str(rec["as_read"] or "")
    if rec["status"] == "withdrawn":
        cands = (raw.get("candidates") if isinstance(raw, dict) else None) or []
        if cands:
            params[field] = {"verbatim": "", "authority": (raw.get("authority") if isinstance(raw, dict) else None)
                             or "UNKNOWN", "candidates": cands, "_as_read": as_read}
        else:
            params.pop(field)
        problems.append(rec["why"])
    elif rec["status"] == "unresolved" and already_unverified:
        rec["runs_on"] = None           # the arithmetic rule's value runs, not a token chosen here
    elif rec["status"] == "unresolved":
        if len(_distinct(rec["readings"])) > 1:
            params[field] = _canonical(raw, rec["runs_on"], as_read)
        unverified.append((key, rec["why"]))
    elif rec["status"] == "single" and rec["runs_on"] and len(_distinct(rec["readings"])) > 1:
        # one extent plus requirement notes in the same text: never let the parser blend them
        params[field] = _canonical(raw, rec["runs_on"], as_read)
    return [rec], unverified, problems
