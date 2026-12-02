"""
Param → Solver Bridge
=====================
Joins the archetype parameter schemas (src/param_extract.py /
src/archetype_schemas.py) to the parametric standard-plan solvers
(src/parametric_plans.py, src/vista_engine_adapter.py).

Why this exists
---------------
The dispatcher's label matching can identify WHICH standard plan governs a
structure even when the general Vision pass captured no usable dimensions —
and today that case dead-ends ("no parseable dims — skipping"). The dedicated
schema extraction (`param_extract.extract_parameters`) was built exactly for
that gap: one focused call that reads the ~12 typed parameters for a known
archetype, with deterministic validation and cross-view conflict detection.

This module is the deterministic glue between the two:

    plan code  ->  which archetype schema to extract
    validated params instance  ->  flat numeric dims the solver understands

Conservative by design:
  * No LLM calls happen here — callers inject the extraction.
  * A param that fails to normalize is OMITTED, never guessed; the solver
    then reports which required inputs are missing instead of running on
    invented values.
  * Unmapped plan codes return None/{} so the dispatcher's existing skip
    path stays in charge.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .param_extract import normalize_dim

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# plan_code -> (archetype, {solver_dim_key: (param_name, unit)})
#
# `unit` is the unit the SOLVER key expects ("ft" or "in"); normalize_dim
# always returns inches, so "ft" keys divide by 12. Param names refer to the
# archetype schema's properties (verbatim dimension strings).
#
# Plans whose governing inputs go beyond the flat scalars also register an
# _EXTRA_BUILDERS entry for the nested reads (mat arrays, ring spacing, ...).
# ---------------------------------------------------------------------------
_PLAN_PARAM_MAP: Dict[str, Tuple[str, Dict[str, Tuple[str, str]]]] = {
    "VISTA_EQUIPMENT_PAD": (
        "equipment_pad",
        {
            "L_ft": ("pad_length", "ft"),
            "W_ft": ("pad_width", "ft"),
            "T_in": ("pad_thickness", "in"),
        },
    ),
    "VISTA_SLAB_ON_GRADE": (
        "equipment_pad",
        {
            "L_ft": ("pad_length", "ft"),
            "W_ft": ("pad_width", "ft"),
            "T_in": ("pad_thickness", "in"),
        },
    ),
    "VISTA_FLAT_SLAB": (
        "equipment_pad",
        {
            "L_ft": ("pad_length", "ft"),
            "W_ft": ("pad_width", "ft"),
        },
    ),
    "VISTA_RECT_VAULT": (
        "rect_vault",
        {
            "L_ft": ("outside_length", "ft"),
            "W_ft": ("outside_width", "ft"),
            "H_ft": ("overall_height", "ft"),
            "T_in": ("wall_thickness", "in"),
        },
    ),
    "CAGE_RECTANGULAR": ("rectangular_cage", {}),   # all reads in _rect_cage_extras
    "CAGE_DRILLED_PIER": (
        "drilled_shaft_cage",
        {
            "cage_depth_ft": ("cage_depth", "ft"),
            "hole_diameter_ft": ("hole_diameter", "ft"),
        },
    ),
}


def archetype_for_plan(plan_code: str) -> Optional[str]:
    """Archetype schema name to extract for a plan code, or None if unmapped."""
    entry = _PLAN_PARAM_MAP.get(plan_code)
    return entry[0] if entry else None


def _first_mat(arr: Any) -> Optional[Dict[str, Any]]:
    """First mat entry of a schema mat array ({bar_size, spacing, ...}), or None."""
    if isinstance(arr, list) and arr and isinstance(arr[0], dict):
        return arr[0]
    return None


def _rect_vault_extras(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    rect_vault carries more than the four aliased dims: the CatchBasinTemplate
    only trusts its defaults for the convention placeholders (default_ok in the
    adapter registration), so floor thickness and the per-mat size/spacing must
    come from the drawing. The schema captures them as mat arrays; the template
    takes one size+spacing per mat, so the first (primary) callout is used.
    """
    out: Dict[str, Any] = {}
    ft = normalize_dim(params.get("floor_thickness"))
    if ft is not None and ft > 0:
        out["floor_thickness_in"] = round(ft, 2)
    # overall_height is often not dimensioned directly — vault drawings give
    # rim and invert ELEVATIONS instead (e.g. "EL. 0'-1\"" / "EL. -4'-8\"").
    # top − bottom is exact engineering recovery, not a guess. Only derived
    # when overall_height itself is absent/unparseable, and only when the
    # difference is positive (elevations swapped or misread → omit, let the
    # solver refuse).
    if normalize_dim(params.get("overall_height")) in (None, 0):
        top = normalize_dim(params.get("top_elevation"))
        bottom = normalize_dim(params.get("bottom_elevation"))
        if top is not None and bottom is not None and top > bottom:
            out["overall_height_ft"] = round((top - bottom) / 12.0, 4)
            logger.info(
                "param_solver_bridge: overall_height derived from elevations "
                "(%s − %s = %.4f ft)",
                params.get("top_elevation"), params.get("bottom_elevation"),
                out["overall_height_ft"],
            )
    for pname, size_key, spacing_key in (
        ("wall_vertical", "wall_vert_size", "wall_vert_spacing_in"),
        ("wall_horizontal", "wall_horiz_size", "wall_horiz_spacing_in"),
        ("floor_mat", "floor_bar_size", "floor_spacing_in"),
    ):
        entry = _first_mat(params.get(pname))
        if not entry:
            continue
        bar_size = str(entry.get("bar_size") or "").strip()
        if bar_size:
            out[size_key] = bar_size
        spacing = normalize_dim(entry.get("spacing"))
        if spacing is not None and spacing > 0:
            out[spacing_key] = round(spacing, 2)
    return out


# A stated bar count immediately preceding a size token: "8 #5 VERT",
# "(8) #5", "8-#5", "12 - #8 EQ SP", and the "NO." size form some engineers
# print, "4-NO.6 BARS" / "4 - NO. 6". The count must come BEFORE the size, so
# a spacing ("#5 @ 12") or a printed length ("66\" LONG") can never be misread
# as a count. "NO" needs a digit right after it, so "NOT" never matches.
_SIZE_TOKEN = r"(?:#|\bNO\.?\s*)\s*\d"
_COUNT_BEFORE_SIZE_RE = re.compile(r"\(?\b(\d{1,3})\)?\s*[-–]?\s*" + _SIZE_TOKEN, re.I)
# A count written after the size as a place count: "NO.6 BARS 4 PLACES",
# "#6 BARS 4 PLCS", "#5 x 6 EA". Only these words count; never a bare number.
_PLACES_AFTER_SIZE_RE = re.compile(_SIZE_TOKEN + r"\d?\b[^,;\n@]*?\b(\d{1,3})\s*(?:PLACES|PLCS|PLS|EA\.?|EACH)\b", re.I)


def _stated_count(entry: Dict[str, Any]) -> Optional[int]:
    """Bar count explicitly written in a callout, or None.

    Deliberately does NOT derive a count from circumference ÷ spacing: for a
    circular cage that requires a bar-circle/cover convention which is still
    an open question (DANE_QUESTIONS C). Missing stays missing — the solver
    then refuses rather than running on an invented count.
    """
    for key in ("verbatim", "distribution"):
        text = str(entry.get(key) or "")
        m = _COUNT_BEFORE_SIZE_RE.search(text) or _PLACES_AFTER_SIZE_RE.search(text)
        if m:
            n = int(m.group(1))
            if 1 <= n <= 200:
                return n
    # "#5 VERTICAL REBAR TYPICAL OF 4" / "#6 VERT, TYP OF (12)": the count is
    # written after the size, but only in the clause that names the bar size.
    for clause in re.split(r"[;\n]", str(entry.get("verbatim") or "")):
        if not re.search(r"#\s*\d", clause):
            continue
        m = _TYP_OF_COUNT_RE.search(clause)
        if m:
            n = int(m.group(1))
            if 1 <= n <= 200:
                return n
    return None


_TYP_OF_COUNT_RE = re.compile(r"\bTYP(?:ICAL|\.)?\s*,?\s*OF\s*\(?(\d{1,3})\)?(?!\s*[\"'])", re.I)


_SPIRAL_RE = re.compile(r"\bspiral", re.I)
_NEGATED_SPIRAL_RE = re.compile(r"\b(?:no|not|without|w/o|none)\b[^.;]{0,40}\bspirals?\b", re.I)
_HOOK_RE = re.compile(r"\bhook", re.I)
# A bar length printed on the vertical callout: "66\" LONG", "5'-6\" LG". It is
# drawing evidence for the vertical length the engine computes from depth less
# clearances; the contract compares the two (src/cage_engine.build_contract).
_PRINTED_LONG_RE = re.compile(
    r"((?:\d+\s*'\s*-?\s*)?\d+(?:\s+\d/\d)?\s*(?:\"|''|in\b\.?))\s*(?:LONG|LG\.?)\b", re.I)


def _printed_vert_length_in(entries: List[Dict[str, Any]]) -> Optional[Tuple[float, str]]:
    """(inches, verbatim callout) when a vertical callout prints the bar length."""
    for e in entries:
        if not isinstance(e, dict):
            continue
        text = str(e.get("verbatim") or "")
        m = _PRINTED_LONG_RE.search(text)
        if m:
            val = _dim_in(m.group(1))
            if val and val > 0:
                return val, text.strip()
    return None
_TURNS_RE = re.compile(r"(\d+(?:\.\d+)?(?:\s+\d/\d)?|\d/\d)\s*(?:extra\s+|finishing\s+)?turns?\b", re.I)


# A negation that governs the hook itself: "NO HOOKS", "NO 135° HOOKS",
# "IN LIEU OF HOOKS", "HOOKS NOT REQUIRED". A "NO" elsewhere in the clause
# ("NO SPLICES ... PROVIDE 135° HOOKS") or the bar-size abbreviation "NO.4"
# does not negate the hook.
_NO_HOOK_RE = re.compile(
    r"\b(?:no|without|in\s+lieu\s+of|instead\s+of)\s+(?:[^\s;,]+\s+){0,2}?hooks?\b"
    r"|\bhooks?\s+(?:are\s+|is\s+)?not\s+(?:required|permitted|used)\b", re.I)
# A clause about another bar or about hardware: its hook is not the spiral's.
_OTHER_BAR_RE = re.compile(
    r"\b(?:vert(?:ical)?s?|longitudinals?|dowels?|anchors?|rods?|bolts?|[jl]-?bars?|ties?|stirrups?)\b", re.I)
# ...unless the clause ties the hook to the spiral's ends explicitly.
_SPIRAL_END_RE = re.compile(r"\bends?\s+of\s+(?:the\s+)?spiral\b|\bspiral\s+(?:ends?|(?:shall\s+)?terminat)", re.I)
_CLAUSE_SPLIT_RE = re.compile(r"[;\n,]|\s[-\u2013]\s")


def spiral_end_hook_ambiguity(texts: Sequence[str], own: Sequence[str] = ()) -> Optional[Dict[str, Any]]:
    """UNRESOLVED ``spiral_end_hook`` ambiguity when drawing text prints a hook on
    the spiral's ends, else None.

    ``texts`` are general drawing text (notes, callout evidence); one counts only
    when it is about the spiral (names it anywhere). ``own`` is the spiral's own
    callout text (its ``rings[]`` verbatim), which needs no "spiral" word.
    Within such a text, a clause qualifies when it names a hook that is not
    negated ("NO HOOKS", "IN LIEU OF HOOKS") and does not belong to another bar
    or hardware ("#5 VERT W/ 90° HOOK ... INSIDE SPIRAL", "ANCHOR RODS W/
    HOOK"), unless the clause ties it to the spiral's ends explicitly.

    The Classic Circular Cage engine builds a spiral from pitch turns plus
    finishing turns only, so a printed end hook makes its length short of the
    fabricated bar; ``cage_engine.fabrication_withheld`` withholds the cut length
    (``printed_bend_not_modelled``). No hook length is derived here. Callers
    pass drawing text only, never the model's ``distribution`` paraphrase.
    """
    candidates = [(str(t or ""), True) for t in own] + [(str(t or ""), False) for t in texts]
    for txt, is_own in candidates:
        if not (is_own or _SPIRAL_RE.search(txt)):
            continue
        for clause in _CLAUSE_SPLIT_RE.split(txt):
            c = clause.strip()
            if not c or not _HOOK_RE.search(c) or _NO_HOOK_RE.search(c):
                continue
            if _OTHER_BAR_RE.search(c) and not _SPIRAL_END_RE.search(c):
                continue
            return {"field": "spiral_end_hook", "class": "UNRESOLVED", "affects": ["rings"],
                    "why": f"drawing prints an end hook on the spiral (\"{txt.strip()}\") but the cage engine "
                           f"builds the spiral from turns only; hook tail not modelled — detail the hook"}
    return None


_SEE_NOTE_RE = re.compile(r"\bSEE\s+(?:GEN(?:ERAL|\.)?\s+)?NOTES?\s*#?\s*(\d{1,2})\b", re.I)
_TIE_WORD_RE = re.compile(r"\b(?:ties?|rings?|hoops?|stirrups?)\b", re.I)


def _hooked_tie_note(params: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """(provenance, note text) when a printed note gives the tie ends a hook.

    OBSERVED when a tie callout says "SEE NOTE n" and note n is a tie-hook note;
    INFERRED when an unreferenced note states that ties are hooked."""
    tie_text = " ".join(str(e.get("verbatim") or "") for e in (params.get("rings") or []) if isinstance(e, dict))
    refs = set(_SEE_NOTE_RE.findall(tie_text))
    fallback = None
    for note in params.get("notes") or []:
        t = str(note or "")
        if not (_HOOK_RE.search(t) and _TIE_WORD_RE.search(t)) or _SPIRAL_RE.search(t):
            continue
        m = re.match(r"\s*(?:(?:gen(?:eral|\.)?\s+)?note\s*#?\s*)?(\d{1,2})\s*[:.)-]", t, re.I)
        if m and m.group(1) in refs:
            return "OBSERVED", t.strip()
        fallback = fallback or ("INFERRED", t.strip())
    return fallback


_NOTE_NUMBER_RE = re.compile(r"\s*(?:(?:gen(?:eral|\.)?\s+)?note\s*#?\s*)?(\d{1,2})\s*[:.)-]", re.I)


def _unread_tie_note(params: Dict[str, Any]) -> Optional[str]:
    """Evidence text when a tie callout cites a note ("SEE NOTE 1") that no read
    of this detail captured, else None.

    The citation puts the tie ends in that note, so the end type is stated by
    reference, not silent: plain lapped ring and 135° hooked tie are both
    possible, and the engine's default must not be presented as the shop's
    answer. Only printed notes count as read (a numbered note in ``notes``); a
    read's narrative about the note (``rings[].notes``, "Note 1 is cropped")
    never does."""
    cited: Dict[str, str] = {}
    for e in params.get("rings") or []:
        if isinstance(e, dict):
            text = str(e.get("verbatim") or "").strip()
            for n in _SEE_NOTE_RE.findall(text):
                cited.setdefault(n, text)
    if not cited:
        return None
    read = {m.group(1) for m in (_NOTE_NUMBER_RE.match(str(n or "")) for n in params.get("notes") or []) if m}
    missing = sorted(set(cited) - read, key=int)
    if not missing:
        return None
    n = missing[0]
    return (f'tie callout "{cited[n]}" puts the tie ends in Note {n}, but Note {n} was not read on any view '
            f"of this detail; plain lapped ring vs 135° hooked tie not established — read Note {n}")


def _turns_value(tok: str) -> Optional[float]:
    tok = tok.strip()
    try:
        if " " in tok:
            whole, frac = tok.split(None, 1)
            n, d = frac.split("/")
            return float(whole) + float(n) / float(d)
        if "/" in tok:
            n, d = tok.split("/")
            return float(n) / float(d)
        return float(tok)
    except (ValueError, ZeroDivisionError):
        return None


def _turns_clause(texts: Sequence[str], value: float) -> Optional[str]:
    """The drawing clause that states ``value`` spiral finishing turns (the first one found),
    kept as review evidence for the printed count. Clauses split on ``;`` and new lines, as in
    the callout reader (src/parametric_dispatcher.py)."""
    for txt in texts:
        for clause in re.split(r"[;\n]", txt or ""):
            for m in _TURNS_RE.finditer(clause):
                v = _turns_value(m.group(1))
                if v is not None and abs(v - value) < 1e-9:
                    return clause.strip()
    return None


_MIXED_IN_RE = re.compile(r"^\s*(\d+)[\s-]+(\d+)\s*/\s*(\d+)\s*(?:\"|in\b|inch)", re.I)


_NOT_PRINTED_RE = re.compile(r"\bno\s+(?:explicit\s+)?\w*\s*(?:clear|clr|cover)\w*\s+(?:is\s+)?(?:printed|shown|stated|given)"
                             r"|\bnot\s+(?:explicitly\s+)?(?:printed|shown|stated|dimensioned|given)\b", re.I)
_CLEAR_WORD_RE = re.compile(r"\b(?:CLR|CLEAR|CLEARANCE|COVER|COV|CL)\b\.?", re.I)
_BARE_DIM_RE = re.compile(r"^\s*[\d\s/'\"\-.]+(?:\s*\(?\s*(?:TYP|MIN|MAX)\.?\s*\)?)?\s*$", re.I)


def _described_not_quoted(raw: Any) -> Optional[str]:
    """Why a clearance reading is not a printed clearance, or None when it is one.

    A printed clearance reads as one ("2\" CLR", "3\" CLEAR", "2\" COVER", or a bare
    dimension such as "2\"" / "3\" TYP"). A sentence that describes where the cage sits,
    or a reading whose own text says no clearance is printed, is the reader's inference."""
    if isinstance(raw, dict):
        text, ref = str(raw.get("verbatim") or ""), str(raw.get("source_ref") or "")
    else:
        text, ref = str(raw or ""), ""
    if _NOT_PRINTED_RE.search(f"{text} {ref}"):
        return f"the reader says no clearance is printed (\"{text.strip()}\"; {ref.strip()})"
    if _CLEAR_WORD_RE.search(text) or _BARE_DIM_RE.match(text):
        return None
    return f"described, not a printed clearance: \"{text.strip()}\""


def _dim_in(raw: Any) -> Optional[float]:
    """Inches, reading a mixed fraction ("2 1/2\" CLR", "2-1/2\"") that
    normalize_dim would truncate to the whole number. Accepts the optional
    object form {"verbatim", "authority", "source_ref", ...} too."""
    if isinstance(raw, dict):
        raw = raw.get("verbatim") or raw.get("value")
    m = _MIXED_IN_RE.match(str(raw or ""))
    if m:
        return int(m.group(1)) + int(m.group(2)) / int(m.group(3))
    return normalize_dim(raw)


# ── Family completeness (2026-11-07) ─────────────────────────────────────────
# Both Classic cage engines carry ONE vertical group and ONE transverse type.
# A second family the drawing calls (another vertical size, another ring size,
# a spiral plus hoops, rectangular cross-ties) has no engine input, and used to
# vanish while the rows that did run shipped cut-ready. These readers find such
# families in the verbatim drawing text (never Vision's paraphrase) so the
# contract keeps each one as its own withheld row (cage_engine.
# unmodelled_family_callout). Nothing here makes a count, size or length up:
# the count is the one printed before the family's own size, or open.
_SIZE_TOKEN_RE = re.compile(r"#\s*(\d{1,2})\b")
_COUNTED_SIZE_RE = re.compile(r"\(?\b(\d{1,3})\)?\s*[-–]?\s*#\s*(\d{1,2})\b")
_TRANSVERSE_WORD_RE = re.compile(r"\b(?:ties?|rings?|hoops?|stirrups?|spirals?|cross[\s-]*ties?|crossties?)\b", re.I)
_CROSS_TIE_RE = re.compile(r"\bcross[\s-]*ties?\b|\bcrossties?\b|\b(?:intermediate|interior|inner)\s+ties?\b", re.I)
_CLAUSE_SPLIT_RE = re.compile(r"[;,\n]")


# A bar_size FIELD written whole as a size: "#6", "# 6", "#06", and the "NO."
# form some drawings print, "NO.6" / "NO. 6" / "No 6". The whole string must be
# the size: "#8#4", "18M", "NO.6 BARS" are not sizes. Free text is never read
# with the "NO." form ("SEE NOTE NO. 3" is not a #3 bar).
_BAR_SIZE_FIELD_RE = re.compile(r"^(?:#|NO\.?)\s*(\d{1,2})$", re.I)


def normalize_bar_size(raw: Any) -> Optional[str]:
    """A bar_size field → '#N' when it is exactly one US bar size #3-#18, else None.

    Only the notation is normalised ("NO.6" → "#6"); the number is the one the
    read states. The entry's own ``bar_size`` / ``verbatim`` are left untouched.
    """
    m = _BAR_SIZE_FIELD_RE.match(str(raw or "").strip())
    if not m or not 3 <= int(m.group(1)) <= 18:
        return None
    return f"#{int(m.group(1))}"


def _size_field(entry: Dict[str, Any]) -> str:
    """An entry's bar_size for the engine contract: '#N' when it is a bar size in
    either notation, otherwise the stripped text as read (so the input checks and
    the contract still see, and refuse, what is not a size)."""
    raw = str(entry.get("bar_size") or "").strip()
    return normalize_bar_size(raw) or raw


def _bar_size(raw: Any) -> str:
    """'#5', '# 5', '#05' → '#5'; a whole-string 'NO.5' / 'NO. 5' / 'No 5' → '#5';
    anything else without a #-size → ''."""
    whole = normalize_bar_size(raw)
    if whole:
        return whole
    m = _SIZE_TOKEN_RE.search(str(raw or ""))
    return f"#{int(m.group(1))}" if m else ""


def _entries(arr: Any) -> List[Dict[str, Any]]:
    return [e for e in (arr or []) if isinstance(e, dict)] if isinstance(arr, list) else []


def _family(role: str, kind: str, size: str, qty: Optional[int], evidence: str, why: str) -> Dict[str, Any]:
    return {"role": role, "kind": kind, "bar_size": size, "quantity": qty,
            "evidence": evidence.strip(), "why": why}


def _extra_bar_families(entries: List[Dict[str, Any]], role: str) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Vertical / longitudinal families beyond the one the engine runs.

    Returns (families, shared_count). The engine runs ``entries[0]``'s size and
    its stated count. A further family is
      * another entry with a different bar size ("(8) #6 VERT ALTERNATE"), or
      * another #-size inside the first callout's own clauses
        ("(4) #8 CORNER + (6) #6 FACE BARS", "(10) #8 & #6 VERTS").
    Clauses that name transverse steel ("..., #3 CLOSED TIES @ 6\"") are not
    vertical text and are skipped. ``shared_count`` is True when a further
    size has no count printed before it in the same clause as the engine's
    count: the printed count may cover both sizes, so the engine's row is not
    a safe count either.
    """
    if not entries:
        return [], False
    first = entries[0]
    primary = _bar_size(first.get("bar_size")) or _bar_size(first.get("verbatim"))
    found: Dict[str, Dict[str, Any]] = {}
    shared = False
    for e in entries[1:]:
        size = _bar_size(e.get("bar_size")) or _bar_size(e.get("verbatim"))
        if size and size != primary and size not in found:
            text = str(e.get("verbatim") or e.get("bar_size") or "")
            found[size] = _family(role, "bar", size, _stated_count(e), text,
                                  f"the drawing calls a second {role} size ({size}) the engine does not carry")
    for clause in _CLAUSE_SPLIT_RE.split(str(first.get("verbatim") or "")):
        if _TRANSVERSE_WORD_RE.search(clause):
            continue
        counted = {f"#{int(m.group(2))}": int(m.group(1)) for m in _COUNTED_SIZE_RE.finditer(clause)}
        for m in _SIZE_TOKEN_RE.finditer(clause):
            size = f"#{int(m.group(1))}"
            if size == primary or size in found:
                continue
            qty = counted.get(size)
            if qty is None and primary in counted:
                shared = True
            found[size] = _family(role, "bar", size, qty, clause,
                                  f"the {role} callout names a second bar size ({size}) the engine does not carry")
    return list(found.values()), shared


def _extra_ring_families(entries: List[Dict[str, Any]], spiral: bool, primary: str) -> List[Dict[str, Any]]:
    """
    Circular transverse families beyond the one the engine runs: a spiral next
    to hoops/ties, or rings of another bar size. ``spiral`` / ``primary`` are
    the transverse type and ring size the engine runs. Same-size tie notes
    (a counted top band plus a spacing) are ONE family and are not listed.
    A spiral's count is never taken from text (it is one continuous bar).
    """
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for e in entries:
        text = str(e.get("verbatim") or "")
        kind = "spiral" if _SPIRAL_RE.search(text) else "ring"
        size = _bar_size(e.get("bar_size")) or _bar_size(text)
        if kind == ("spiral" if spiral else "ring") and (not size or not primary or size == primary):
            continue
        groups.setdefault((kind, size), []).append(e)
    out = []
    for (kind, size), es in groups.items():
        qty = _stated_count(es[0]) if kind == "ring" and len(es) == 1 else None
        words = "a spiral" if kind == "spiral" else f"{size or 'other'} rings/hoops"
        out.append(_family("rings", kind, size, qty, " ; ".join(str(e.get("verbatim") or "") for e in es),
                           f"the drawing also calls {words}; the engine runs one transverse family "
                           f"({'spiral' if spiral else 'rings'} {primary or ''}) per cage"))
    return out


def _extra_tie_families(params: Dict[str, Any], primary: str) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Rectangular transverse families beyond the closed tie the engine runs.

    Returns (families, mixes_ties). Cross-ties / intermediate ties (a tie entry,
    a clause of the tie callout, or a printed note with its own #-size) are a
    family of their own and leave the closed-tie row standing. Another tie
    entry of a different size that is not a cross-tie means the closed-tie
    reading itself mixes two families (``mixes_ties``).
    """
    entries = _entries(params.get("ties"))
    found: List[Dict[str, Any]] = []
    mixes = False
    seen = set()

    def add(size: str, qty: Optional[int], text: str, why: str) -> None:
        key = (size, re.sub(r"\s+", " ", text.strip().upper()))
        if key not in seen:
            seen.add(key)
            found.append(_family("ties", "cross_tie", size, qty, text, why))

    for i, e in enumerate(entries):
        text = str(e.get("verbatim") or "")
        if i and _CROSS_TIE_RE.search(text):
            add(_bar_size(e.get("bar_size")) or _bar_size(text) or primary, _stated_count(e), text,
                "cross-ties are drawn; the engine builds the closed perimeter tie only")
            continue
        if i:
            size = _bar_size(e.get("bar_size")) or _bar_size(text)
            if size and primary and size != primary:
                mixes = True
                found.append(_family("ties", "tie", size, _stated_count(e), text,
                                     f"a second tie size ({size}) is called; the engine runs one tie family"))
            continue
        for clause in _CLAUSE_SPLIT_RE.split(text):
            if _CROSS_TIE_RE.search(clause):
                size = _bar_size(clause)
                add(size or primary, None, clause,
                    "the tie callout also calls cross-ties; the engine builds the closed perimeter tie only"
                    + ("" if size else f" (size {primary} is the callout's own; confirm)"))
    for note in params.get("notes") or []:
        t = str(note or "")
        if _CROSS_TIE_RE.search(t) and _bar_size(t):
            add(_bar_size(t), None, t, "a drawing note calls cross-ties; the engine builds the closed perimeter tie only")
    return found, mixes


# A printed hook on the longitudinal bars ("(4) #4 Vert. Bars w/ 8\" Hooks").
_HOOK_LEN_RE = re.compile(
    r"((?:\d+\s*'\s*-?\s*)?\d+(?:\.\d+)?(?:\s+\d/\d)?\s*(?:\"|in\b\.?|inch(?:es)?\b))\s*"
    r"(?:(?:std|standard)\.?\s*|\d{2,3}\s*(?:°|deg\.?)\s*)?(?:hooks?|hk)\b", re.I)
_HOOK_WORD_RE = re.compile(r"\bhook|\b(?:J|L)-?\s*BARS?\b", re.I)
_HOOK_NEGATED_RE = re.compile(r"\b(?:no|without|w/o|not)\b[\s\w-]{0,12}\bhooks?\b", re.I)


def _printed_long_hook(entries: List[Dict[str, Any]]) -> Optional[Tuple[str, Optional[float]]]:
    """(callout text, printed hook length in inches or None) when the drawing
    prints a hook on the longitudinal bars; None when it prints none (or says
    "NO HOOKS"). Only verbatim drawing text counts."""
    for e in entries:
        text = str(e.get("verbatim") or "")
        if not _HOOK_WORD_RE.search(text) or _HOOK_NEGATED_RE.search(text):
            continue
        m = _HOOK_LEN_RE.search(text)
        return text.strip(), (_dim_in(m.group(1)) if m else None)
    return None


FAMILY_AMBIGUITY_FIELDS = {"verts": "vertical_family", "longs": "vertical_family",
                           "rings": "transverse_family", "ties": "transverse_family"}


def _record_families(out: Dict[str, Any], families: List[Dict[str, Any]], withhold: Optional[str]) -> None:
    """Carry dropped families to the contract (``_dropped_families``), and, when
    the engine's own row of ``withhold`` role was read from the mix, an
    UNRESOLVED ambiguity that withholds that row (cage_engine.fabrication_withheld)."""
    if not families:
        return
    out.setdefault("_dropped_families", []).extend(families)
    if withhold:
        quoted = "; ".join(f"\"{f['evidence']}\"" for f in families)
        out.setdefault("_ambiguities", []).append({
            "field": FAMILY_AMBIGUITY_FIELDS[withhold], "class": "UNRESOLVED", "affects": [withhold],
            "why": f"this row was read from a callout that also names another bar family ({quoted}); "
                   f"its count, size or spacing may belong to both — the engine carries one family"})


def _cage_extras(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    Nested reads for the drilled-shaft cage → Classic Circular Cage contract
    (src/cage_engine.py). Every fact carries a provenance class in
    ``_provenance``; anything not read here is left out so the contract labels
    it (COMPANY_STANDARD / UNRESOLVED) and flags the rows it affects.

    The vertical count is parsed from the callout text when the drawing states
    it ("8 #5 VERT"); it is never derived from circumference / spacing.
    """
    out: Dict[str, Any] = {}
    prov: Dict[str, str] = {"cage_depth_ft": "OBSERVED", "hole_diameter_ft": "OBSERVED"}
    verts = _first_mat(params.get("vertical_bars"))
    if verts:
        size = _size_field(verts)
        if size:
            out["vert_bar_size"] = size
            prov["vert_bar_size"] = "OBSERVED"
        count = _stated_count(verts)
        if count is not None:
            out["vert_count"] = count
            prov["vert_count"] = "OBSERVED"
        else:
            logger.info(
                "param_solver_bridge: cage vertical count not stated in %r — "
                "omitted (solver will refuse rather than infer)",
                verts.get("verbatim"),
            )
        printed = _printed_vert_length_in(params.get("vertical_bars") or [])
        if printed:
            out["_printed_vert_length_in"] = {"value": round(printed[0], 2), "verbatim": printed[1]}
            from .pdf_comments import describe, markup_bar_length
            mk = markup_bar_length(params.get("_markup_notes") or [], printed[0])
            if mk:
                # A PDF comment replacing the printed length (MARKUP): evidence for the
                # contract, never an input the engine builds from.
                out["_printed_vert_length_in"]["markup"] = {"value": mk["value_in"], "evidence": describe(mk)}
        vtext = " ".join(str(v.get("verbatim") or "") for v in (params.get("vertical_bars") or [])
                         if isinstance(v, dict))
        if _HOOK_RE.search(vtext) or re.search(r"\b(?:J|L)-?\s*BARS?\b|\bBEND\b", vtext, re.I):
            # The Circular Cage engine builds straight verticals only. A hook the
            # drawing prints on the verticals ("STANDARD 180° J-HOOK AT BOTTOM")
            # must not disappear: the straight row is flagged, never presented
            # as the fabricated shape.
            out.setdefault("_ambiguities", []).append({
                "field": "vertical_end_hook", "class": "UNRESOLVED", "affects": ["verts"],
                "why": f"drawing specifies a hooked vertical end (\"{vtext.strip()}\") but the cage engine "
                       f"builds straight verticals; hook leg and length not modelled — detail the hook"})
    rings = _first_mat(params.get("rings"))
    notes_txt = " ".join(str(n) for n in (params.get("notes") or []) if n)
    if rings:
        spacing = normalize_dim(rings.get("spacing"))
        if spacing is not None and spacing > 0:
            out["ring_spacing_in"] = round(spacing, 2)
            prov["ring_spacing_in"] = "OBSERVED"
        size = _size_field(rings)
        if size:
            out["ring_bar_size"] = size
            prov["ring_bar_size"] = "OBSERVED"
        verb = " ".join(str(rings.get(k) or "") for k in ("verbatim", "distribution"))
        if _SPIRAL_RE.search(verb):
            out["transverse_type"] = "Spiral"
            prov["transverse_type"] = "OBSERVED"
        elif _HOOK_RE.search(verb):
            out["transverse_type"] = "T13 Rings"
            prov["transverse_type"] = "OBSERVED"
    if out.get("transverse_type") == "Spiral":
        _flag_spiral_pitch_zones(params.get("rings") or [], out, prov)
    if "transverse_type" not in out and any(_SPIRAL_RE.search(n) and not _NEGATED_SPIRAL_RE.search(n)
                                            for n in (str(x) for x in (params.get("notes") or []) if x)):
        # A note that merely mentions spirals to deny them ("No hoops or spirals
        # are shown on the plan view") is not a spiral.
        out["transverse_type"] = "Spiral"
        prov["transverse_type"] = "INFERRED"
    if "transverse_type" not in out and rings:
        # Tie end hooks are often specified in a general note the tie callout
        # points to ("#3 TIES @ 12\" ... SEE NOTE 3"; Note 3: "TIES SHALL HAVE AT
        # EACH END A 135 DEGREE HOOK"). A hooked tie must never run as a plain
        # lapped ring because the hook text sits in a note.
        hooked = _hooked_tie_note(params)
        if hooked:
            out["transverse_type"] = "T13 Rings"
            prov["transverse_type"] = hooked[0]
            out.setdefault("_evidence", {})["transverse_type"] = hooked[1]
        else:
            unread = _unread_tie_note(params)
            if unread:
                # The callout states the end type by reference; nobody read it.
                # No value is set: the engine's default shape runs UNRESOLVED.
                prov["transverse_type"] = "UNRESOLVED"
                out.setdefault("_evidence", {})["transverse_type"] = unread
    if out.get("transverse_type") != "Spiral":
        # Real tie/ring notes → the Classic engine's ring_schedule (one reader,
        # shared with Classic). Ambiguities are carried, never resolved here.
        from .cage_tie_schedule import normalize_tie_callouts
        tie = normalize_tie_callouts(params)
        if tie is not None:
            ev = out.setdefault("_evidence", {})
            if tie["ring_schedule"]:
                out["ring_schedule"] = tie["ring_schedule"]
                prov["ring_schedule"] = "OBSERVED"
                ev["ring_schedule"] = " | ".join(tie["sources"])
                # The schedule governs ring placement; a single structured
                # spacing alongside it would be a second, competing fact.
                out.pop("ring_spacing_in", None)
                prov.pop("ring_spacing_in", None)
                if tie["ring_bar_size"] and "ring_bar_size" not in out:
                    out["ring_bar_size"] = tie["ring_bar_size"]
                    prov["ring_bar_size"] = "OBSERVED"
            elif len([e for e in (params.get("rings") or []) if isinstance(e, dict)]) > 1:
                # Several tie notes and no safe reading: do not let the first
                # entry's spacing stand in for all of them.
                out.pop("ring_spacing_in", None)
                prov.pop("ring_spacing_in", None)
            if tie["ambiguities"] or tie["notes"]:
                out["_ambiguities"] = list(out.get("_ambiguities") or []) + [{"field": "ring_schedule", "why": w, "class": "UNRESOLVED"}
                                       for w in tie["ambiguities"]] + \
                                      [{"field": "ring_schedule", "why": w, "class": "INFERRED"}
                                       for w in tie["notes"]]
    if rings and out.get("transverse_type") != "Spiral":
        # What the drawing says about the ring lap, verbatim. The contract
        # (cage_engine._resolve_lap) decides: stated -> OBSERVED, else a verified
        # shop rule, else UNRESOLVED with the cut length withheld. The model's
        # `distribution` paraphrase is never a source.
        from .ring_lap import stated_laps
        texts = [str(e.get("verbatim") or "") for e in (params.get("rings") or []) if isinstance(e, dict)]
        texts += [str(n) for n in (params.get("notes") or []) if n]
        lap_field = params.get("lap")
        if lap_field not in (None, ""):
            lap_txt = str(lap_field.get("verbatim") or lap_field.get("value") or "") if isinstance(lap_field, dict) \
                else str(lap_field)
            texts.append(lap_txt if re.search(r"\blap", lap_txt, re.I) else f"LAP {lap_txt}")
        stated, unvalued = stated_laps(texts, str(out.get("ring_bar_size") or ""))
        if stated or unvalued:
            out["_ring_lap_reading"] = {"stated": stated, "unvalued": unvalued}
    if out.get("transverse_type") == "Spiral":
        # Finishing turns are drawing text: a general note, or -- where the
        # schema puts a spiral's own note -- the ring entry's verbatim callout
        # ("SPIRAL #4 @ 3\" SPACING; 1 1/2 TURNS TOP AND BOTTOM OF SPIRAL").
        # Reading only the notes missed the verbatim, so a drawn 1 1/2 became
        # the engine's company default of 2 with the reason "not stated".
        # The model's `distribution` paraphrase is never a source. Every stated
        # value must agree; a conflict is left unset and flagged.
        ring_verbs = [str(e.get("verbatim") or "") for e in (params.get("rings") or [])
                      if isinstance(e, dict)]
        texts = [notes_txt] + ring_verbs
        found = sorted({t for t in (_turns_value(m.group(1)) for txt in texts if txt
                                    for m in _TURNS_RE.finditer(txt)) if t is not None and t > 0})
        if len(found) == 1:
            out["spiral_end_turns"] = found[0]
            prov["spiral_end_turns"] = "OBSERVED"
            clause = _turns_clause(texts, found[0])
            if clause:          # the reviewer sees the drawing's own words beside the printed count
                out.setdefault("_evidence", {})["spiral_end_turns"] = clause
        elif len(found) > 1:
            out.setdefault("_ambiguities", []).append({
                "field": "spiral_end_turns", "class": "UNRESOLVED",
                "why": "the drawing states different spiral finishing turns: "
                       + ", ".join(f"{t:g}" for t in found)})
        # A printed end hook on the spiral (same sources as the turns, each note
        # on its own so one note's "NO ..." never negates another's hook).
        hook = spiral_end_hook_ambiguity([str(n) for n in (params.get("notes") or []) if n], own=ring_verbs)
        if hook:
            out.setdefault("_ambiguities", []).append(hook)
    # Explicit clearance fields (drawing dimensions) → OBSERVED. Engine field
    # names: top_clear_in, bot_clear_in, cover_in. Values outside what the
    # engine accepts are omitted (logged) so the contract flags the default.
    for field, key, lo, hi in (("top_clear", "top_clear_in", 0.0, 12.0),
                               ("bottom_clear", "bot_clear_in", 0.0, 12.0),
                               ("side_cover", "cover_in", 1.5, 6.0)):
        raw = params.get(field)
        if raw in (None, ""):
            continue
        val = _dim_in(raw)
        if val is None or not (lo <= val <= hi):
            logger.info(
                "param_solver_bridge: cage %s=%r unparseable or outside the engine "
                "range %s-%s in — omitted (engine default will be flagged)", field, raw, lo, hi,
            )
            # Stated on the drawing but not usable: UNRESOLVED, never "not stated".
            prov[key] = "UNRESOLVED"
            out.setdefault("_evidence", {})[key] = f"drawing states {field}={raw!r}; outside engine range {lo:g}-{hi:g} in"
            continue
        described = _described_not_quoted(raw)
        if described:
            # The reader described where the cage sits instead of quoting a printed
            # clearance (2026-11-30: a sentence about the cage top was read as a 12" top
            # clear and the cut released). Never OBSERVED: no value, UNRESOLVED.
            prov[key] = "UNRESOLVED"
            out.setdefault("_evidence", {})[key] = described
            continue
        out[key] = round(val, 2)
        prov[key] = "OBSERVED"
        _record_authority(out, key, raw)
    # A cover note that names a top / bottom clearance the reader could not place
    # (e.g. "a 2\" CLEAR appears near the top ... reference unclear"): the drawing
    # is NOT silent, so the default that runs is UNRESOLVED, never a plain
    # company standard. The value is not taken from the note.
    for note in params.get("cover_notes") or []:
        t = str(note or "")
        if _dim_in(t) is None:
            continue
        for word, key in (("top", "top_clear_in"), ("bot|bottom", "bot_clear_in")):
            if re.search(rf"\b({word})\b", t, re.I) and key not in out and key not in prov:
                prov[key] = "UNRESOLVED"
                out.setdefault("_evidence", {})[key] = f"drawing note mentions it but gives no usable value: \"{t.strip()}\""
    if "cover_in" not in out:
        for note in params.get("cover_notes") or []:
            # A note naming the top or bottom is a clearance, not side cover.
            if re.search(r"\b(top|bot|bottom)\b", str(note), re.I):
                continue
            cov = _dim_in(note)
            if cov is not None and 0 < cov <= 12:
                out["cover_in"] = round(cov, 2)
                prov["cover_in"] = "INFERRED"   # a clear-cover note, face not always stated
                break
    if "cover_in" not in out:
        od = normalize_dim(params.get("ring_od"))
        hole = normalize_dim(params.get("hole_diameter"))
        if od and hole and hole > od:
            out["cover_in"] = round((hole - od) / 2.0, 2)
            prov["cover_in"] = "INFERRED"   # (hole − stated ring OD) / 2
    verts_fams, shared = _extra_bar_families(_entries(params.get("vertical_bars")), "verts")
    ring_fams = _extra_ring_families(_entries(params.get("rings")), out.get("transverse_type") == "Spiral",
                                     str(out.get("ring_bar_size") or ""))
    # Any second transverse family means the engine's one ring/spiral row was
    # placed from a mix of notes (P4c: 59 hoops @ 4" over the whole cage).
    _record_families(out, verts_fams, "verts" if shared else None)
    _record_families(out, ring_fams, "rings" if ring_fams else None)
    _apply_deferrals(params, out, prov, _CIRC_DEFERRED)
    out["_provenance"] = prov
    return out


_PAREN_COUNT_RE = re.compile(r"\((\d{1,3})\)(?!\s*[\"'])")
_TOP_BAND_RE = re.compile(r"\(?(\d+)\)?\s*(?:extra\s+)?(?:#\s*\d+\s*)?(?:ties?|stirrups?|hoops?)?\s*"
                          r"(?:within|in|at)\s+(?:the\s+)?top\s+([\d.]+)\s*(?:\"|in\b)", re.I)

# Tie-note content the Classic Rectangular Cage engine has no input for
# (it runs floor(run / spacing) + 1, plus 2 for the "(2) WITHIN TOP 5\"" band).
_TIE_SPACING_RE = re.compile(r"@\s*(\d+(?:\.\d+)?(?:\s*'\s*-?\s*\d+(?:\.\d+)?\s*\"?|\s*'|\s*(?:\"|in\b))?)", re.I)
_TIE_ZONE_RE = re.compile(r"\b(?:(?:within|in|at|over|for)\s+(?:the\s+)?)?(?:top|bottom|bot|first|last)\s+[\d(]"
                          r"|\b(?:within|in|at|over|for)\s+(?:the\s+)?(?:top|bottom|bot|first|last)\b"
                          r"|\b(?:remainder|balance|remaining|rest)\b", re.I)


def _tie_note_text(entries: List[Dict[str, Any]], field: str = "verbatim") -> str:
    """
    One field of every tie callout, joined with " ; " so no pattern can match
    across two callouts. `verbatim` is the drawing text and the evidence;
    `distribution` is Vision's own paraphrase and is only ever a secondary
    warning signal (see _unmodelled_tie_note), never a measured fact.
    """
    parts = (re.sub(r"\s+", " ", str(e.get(field) or "")).strip() for e in entries)
    return " ; ".join(p for p in parts if p)


def _tie_note_findings(text: str) -> Dict[str, str]:
    """Unmodelled tie-note content in one text, keyed by kind (count / spacing / zone)."""
    consumed = [m.span() for m in _TOP_BAND_RE.finditer(text)]

    def free(m: "re.Match[str]") -> bool:
        return not any(a <= m.start() and m.end() <= b for a, b in consumed)

    found: Dict[str, str] = {}
    counts = [m for m in _COUNT_BEFORE_SIZE_RE.finditer(text) if free(m)]
    if counts:
        found["count"] = (f"tie note states {counts[0].group(1)} ties (\"{counts[0].group(0).strip()}\"); "
                          "the engine counts ties from the spacing and does not use a stated count")
    spacings = sorted({v for v in (_dim_in(m.group(1)) for m in _TIE_SPACING_RE.finditer(text)) if v})
    if len(spacings) > 1:
        found["spacing"] = ("tie note gives more than one spacing (" + ", ".join(f'{v:g}"' for v in spacings)
                            + "); the engine runs a single spacing over the whole cage")
    zones = [m.group(0).strip() for m in _TIE_ZONE_RE.finditer(text) if free(m)]
    if zones:
        found["zone"] = f"tie zone \"{zones[0]}\" is not modelled; the engine spaces ties evenly over the run"
    return found


def _unmodelled_tie_note(entries: List[Dict[str, Any]]) -> Tuple[List[str], bool]:
    """
    Reasons a rectangular tie note says more than the engine models, and
    whether any of them is a tie band (so "no top band stated" would be false).

    Flag only: nothing here changes a count, a length or a provenance class.
    Read from the verbatim drawing text:
      * a tie count written before the bar size, "(8) #4 CLOSED STIRRUPS";
      * more than one spacing, "@ 6\" ... TOP 2'-0\", @ 12\" REMAINDER";
      * a band other than the modelled top band: bottom / first / last zones,
        a top band in words ("FOUR WITHIN TOP 12\""), "remainder" / "balance";
      * a `spacing` field that is not a spacing the note gives (conflict);
      * more than one tie callout (only the first reaches the engine).
    Top bands _TOP_BAND_RE reads are not reasons here: the modelled 2-in-top-5"
    runs, and any other count/length already has its own UNRESOLVED reason.
    Vision's `distribution` paraphrase only adds a secondary warning, for a kind
    the verbatim text did not already raise (one flag per requirement), and its
    numbers are quoted as the paraphrase's, never as drawing facts.
    """
    verbatim = _tie_note_text(entries, "verbatim")
    paraphrase = _tie_note_text(entries, "distribution")
    primary = _tie_note_findings(verbatim)
    secondary = {k: v for k, v in _tie_note_findings(paraphrase).items() if k not in primary}
    reasons = list(primary.values())
    reasons += [f"secondary warning from Vision's paraphrase, not the drawing text: {why}; "
                "confirm against the drawing" for why in secondary.values()]

    stated = sorted({v for v in (_dim_in(m.group(1)) for m in _TIE_SPACING_RE.finditer(verbatim)) if v})
    field = normalize_dim(entries[0].get("spacing")) if entries else None
    if stated and field and all(abs(field - v) > 1e-6 for v in stated):
        reasons.append(f"tie spacing field {field:g}\" is not a spacing the tie note gives "
                       f"(\"{str(entries[0].get('verbatim') or '').strip()}\"); the engine runs {field:g}\"")
    if (not list(_TOP_BAND_RE.finditer(verbatim))
            and any(int(m.group(1)) == 2 and abs(float(m.group(2)) - 5.0) < 1e-6
                    for m in _TOP_BAND_RE.finditer(paraphrase))):
        reasons.append("the 2 extra ties within the top 5\" come only from Vision's paraphrase "
                       f"(\"{paraphrase}\"), not the drawing text; confirm against the drawing")

    callouts = {c.upper() for c in (_tie_note_text([e]) for e in entries) if c}
    if len(callouts) > 1:
        reasons.append(f"{len(callouts)} tie callouts read; the engine uses only the first "
                       f"(\"{str(entries[0].get('verbatim') or '').strip()}\")")
    banded = bool({"spacing", "zone"} & (primary.keys() | secondary.keys())) or len(callouts) > 1
    return reasons, banded


# ── Cover notes belong to a component (2026-11-08, AGHS pedestal) ─────────────
# An isolated-pad detail prints "3\" Cover" once, at the footing's bottom; the
# pedestal cage above it has no cover dimension. Read as the cage's cover, that
# footing note sized the pedestal ties (10" - 2x3" = 4" legs) and shipped them
# cut-ready. A note names the cage only when its words do; a bare note is the
# cage's only when the drawing shows no other concrete component.
_OTHER_COMPONENT_RE = re.compile(r"\b(?:footings?|ftg\.?|pads?|mats?|slabs?|grade\s+beams?|base\s+plates?|walls?)\b", re.I)
_CAGE_COMPONENT_RE = re.compile(r"\b(?:pedestals?|piers?|columns?|cages?|ties?|stirrups?|hoops?|verts?|vertical|"
                                r"longitudinal|longs?|caissons?|shafts?)\b", re.I)
_COMPOSITE_LABEL_RE = re.compile(r"\b(?:footings?|ftg\.?|pads?|mats?|slabs?|foundations?)\b", re.I)


def _cover_from_notes(params: Dict[str, Any], out: Dict[str, Any], prov: Dict[str, str]) -> None:
    """Side cover for the rectangular cage from a cover NOTE (no explicit side_cover).

    * a note naming the top or bottom is a clearance, not side cover: skipped;
    * a note naming another component (footing, pad, mat, slab, wall) is that
      component's cover: never the cage's. Recorded as UNRESOLVED evidence so
      the tie cut is withheld rather than built on the engine default in silence;
    * a note naming the cage (pedestal, pier, ties, stirrups ...) applies, INFERRED;
    * a bare note applies, INFERRED, only when the structure is a single
      component. When the label shows a footing/pad as well as the cage, which
      component the note covers is not stated: UNRESOLVED, quoted.
    Nothing is read from the model's prose; only the drawing text of the note and
    the structure label. An explicitly supplied side_cover never reaches here.
    """
    label = str(params.get("structure_label") or "")
    composite = bool(_COMPOSITE_LABEL_RE.search(label)) and bool(_CAGE_COMPONENT_RE.search(label))
    for note in params.get("cover_notes") or []:
        t = str(note or "")
        cov = _dim_in(t)
        if cov is None or not (1.5 <= cov <= 4.0):
            continue
        if _OTHER_COMPONENT_RE.search(t) and not _CAGE_COMPONENT_RE.search(t):
            # (checked before the top/bottom skip: "3\" cover at bottom of footing"
            # is the footing's cover, and the cage's cover stays unstated)
            prov["cover_in"] = "UNRESOLVED"
            out.setdefault("_evidence", {})["cover_in"] = (
                f"cover note \"{t.strip()}\" names another component, not the cage ties; the cage's own "
                f"cover is not stated — engine default runs, tie cut withheld")
            return
        if re.search(r"\b(top|bot|bottom)\b", t, re.I):
            continue                                    # a clearance, not side cover
        if composite and not _CAGE_COMPONENT_RE.search(t):
            prov["cover_in"] = "UNRESOLVED"
            out.setdefault("_evidence", {})["cover_in"] = (
                f"cover note \"{t.strip()}\" is printed once on a drawing with a footing and a cage "
                f"(\"{label.strip()}\"); which component it covers is not stated — engine default runs, "
                f"tie cut withheld")
            return
        out["cover_in"], prov["cover_in"] = round(cov, 2), "INFERRED"
        return


# height_chain "measures" -> the Classic engine's pedestal-link input (vistadetail/engine/pedestal_link.py).
_HEIGHT_FIELDS = {
    "pedestal_top_above_grade": "pedestal_top_above_grade_in",
    "footing_bottom_below_grade": "footing_bottom_below_grade_in",
    "footing_top_below_grade": "footing_top_below_grade_in",
    "footing_thickness": "footing_thickness_in",
}
_MIN_WORD_RE = re.compile(r"\bmin(?:imum)?\b\.?", re.I)
_MAX_WORD_RE = re.compile(r"\bmax(?:imum)?\b\.?", re.I)


def _height_chain(params: Dict[str, Any], out: Dict[str, Any], prov: Dict[str, str]) -> None:
    """
    Printed height parts -> the engine's pedestal -> footing link inputs.

    Each part keeps its verbatim text, the component it belongs to, the view it
    is printed in and whether it is exact or a minimum / maximum (the read's
    qualifier, or MIN / MAX in the text itself). Nothing is summed and no
    governing route is chosen here: the engine derives the run from the parts,
    and reports it unresolved when two routes disagree. A part printed twice
    with different values is not passed at all.
    """
    segs = [s for s in (params.get("height_chain") or []) if isinstance(s, dict)]
    meta: List[Dict[str, Any]] = []
    seen: Dict[str, List[float]] = {}
    for s in segs:
        field = _HEIGHT_FIELDS.get(str(s.get("measures") or ""))
        text = str(s.get("verbatim") or "").strip()
        value = _dim_in(text)
        if not field or value is None or value <= 0:
            continue
        q = str(s.get("qualifier") or "unknown").lower()
        if _MIN_WORD_RE.search(text):
            q = "min"                                   # the printed word wins over the read's label
        elif _MAX_WORD_RE.search(text):
            q = "max"
        elif q not in ("exact", "min", "max"):
            q = "unknown"
        seen.setdefault(field, []).append(round(value, 3))
        meta.append({"field": field, "value_in": round(value, 3), "verbatim": text, "qualifier": q,
                     "component": str(s.get("component") or "").strip() or None,
                     "evidence_view": str(s.get("evidence_view") or "").strip() or None})
    if not meta:
        return
    out["_height_chain"] = meta
    clash = {f for f, vals in seen.items() if len(set(vals)) > 1}
    for m in meta:
        f = m["field"]
        if f in clash:
            prov[f] = "UNRESOLVED"
            out.setdefault("_evidence", {})[f] = "printed with different values: " + ", ".join(
                x["verbatim"] for x in meta if x["field"] == f)
            continue
        out[f] = m["value_in"]
        prov[f] = "OBSERVED" if m["qualifier"] == "exact" else "UNRESOLVED"
        out.setdefault("_evidence", {})[f] = m["verbatim"] + (
            "" if m["qualifier"] == "exact" else f" ({ {'min': 'a minimum', 'max': 'a maximum'}.get(m['qualifier'], 'exact or minimum not stated') }, not an installed dimension)")
    has_top = "pedestal_top_above_grade_in" in out
    has_bottom = "footing_bottom_below_grade_in" in out or (
        "footing_top_below_grade_in" in out and "footing_thickness_in" in out)
    if has_top and has_bottom:
        out["supporting_footing"], prov["supporting_footing"] = "footing below", "INFERRED"
        out["pedestal_link_source"], prov["pedestal_link_source"] = "DRAWING", "INFERRED"
        basis = _footing_bottom_basis(meta, clash)
        if basis:
            out["footing_bottom_basis"], prov["footing_bottom_basis"] = basis["basis"], "INFERRED"
            out.setdefault("_evidence", {})["footing_bottom_basis"] = basis["why"]
            out["_height_basis"] = basis


_FOOTING_WORDS = re.compile(r"\b(footing|ftg|pad|spread)\b", re.I)
_BASIS_DIRECT = "direct: grade to footing bottom"                       # vistadetail pedestal_link.BASIS_DIRECT
_BASIS_INDIRECT = "indirect: grade to footing top + thickness"          # vistadetail pedestal_link.BASIS_INDIRECT


def _footing_bottom_basis(meta: List[Dict[str, Any]], clash: set) -> Optional[Dict[str, Any]]:
    """
    Which route to the footing bottom governs, when the drawing prints both and
    they give different depths; None when that cannot be shown.

    Both routes measure grade -> footing bottom (directly, or as footing top +
    footing thickness). A MINIMUM is a lower bound, not a dimension: "24 MIN" and
    "6 MIN + 12 MIN" are both satisfied by a footing bottom 24" or more below
    grade, so two minimums never conflict; the larger one is the governing lower
    bound. An exact depth that meets the other route's minimum governs as exact.
    Two exact depths that differ, or an exact depth below the other route's
    minimum, cannot both hold: that is a conflict and nothing is chosen (the
    engine reports the run unresolved).

    Only when every part of both routes is printed for the footing itself: a
    part filed under another member, or under none, is not demonstrably the same
    endpoint. A maximum or an unqualified part is not resolved either.
    """
    by = {m["field"]: m for m in meta if m["field"] not in clash}
    d, t, th = (by.get(f) for f in ("footing_bottom_below_grade_in", "footing_top_below_grade_in",
                                    "footing_thickness_in"))
    if not (d and t and th):
        return None                                   # one route only: the engine uses it, nothing to decide
    if not all(_FOOTING_WORDS.search(str(m.get("component") or "")) for m in (d, t, th)):
        return None
    if any(m["qualifier"] not in ("exact", "min") for m in (d, t, th)):
        return None
    direct, indirect = float(d["value_in"]), float(t["value_in"]) + float(th["value_in"])
    if abs(direct - indirect) < 1e-6:
        return None                                   # the routes agree: no basis is needed
    d_min = d["qualifier"] == "min"
    i_min = "min" in (t["qualifier"], th["qualifier"])
    routes = (f"{d['verbatim']} to the footing bottom, and {t['verbatim']} to the footing top plus "
              f"{th['verbatim']} footing thickness")
    if d_min and i_min:
        pick = _BASIS_DIRECT if direct > indirect else _BASIS_INDIRECT
        return {"basis": pick, "bound": "min", "kind": "compatible_minimums",
                "why": f"both routes are minimums to the same footing bottom ({routes}); a depth of "
                       f"{max(direct, indirect):g}\" or more satisfies both, so the larger is the governing lower "
                       f"bound. It is a minimum, not an installed depth"}
    if not d_min and i_min and direct >= indirect:
        return {"basis": _BASIS_DIRECT, "bound": "exact", "kind": "exact_meets_minimum",
                "why": f"the exact depth meets the other route's minimum ({routes})"}
    if d_min and not i_min and indirect >= direct:
        return {"basis": _BASIS_INDIRECT, "bound": "exact", "kind": "exact_meets_minimum",
                "why": f"the exact depth meets the other route's minimum ({routes})"}
    return None                                       # exact vs exact, or an exact depth below a minimum: a conflict


def _rect_cage_extras(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    Nested reads for the rectangular cage → Classic Rectangular Cage contract
    (src/rect_cage_engine.py). Same rules as the circular cage: counts only when
    stated, clearances only when dimensioned, provenance on every fact, and the
    engine's T1/T2 tie chart never inferred here (left UNRESOLVED by the contract).
    """
    out: Dict[str, Any] = {}
    prov: Dict[str, str] = {}
    ambig: List[Dict[str, Any]] = []
    for key, field, unit in (("section_width_in", "section_width", "in"), ("section_depth_in", "section_depth", "in"),
                             ("cage_length_ft", "cage_length", "ft")):
        v = _dim_in(params.get(field))
        if v is not None and v > 0:
            out[key] = round(v / 12.0, 4) if unit == "ft" else round(v, 2)
            prov[key] = "OBSERVED"
        _record_authority(out, key, params.get(field), unit)   # also when only candidates exist
    longs = _first_mat(params.get("longitudinal_bars"))
    if longs:
        size = _size_field(longs)
        if size:
            out["long_bar_size"], prov["long_bar_size"] = size, "OBSERVED"
        count = _stated_count(longs)
        if count is None:
            m = _PAREN_COUNT_RE.search(str(longs.get("verbatim") or ""))   # "#6 VERT, TYP OF (12)"
            count = int(m.group(1)) if m else None
        if count is not None:
            out["long_count"], prov["long_count"] = count, "OBSERVED"
    hook = _printed_long_hook(_entries(params.get("longitudinal_bars")))
    if hook:
        text, length = hook
        if length is not None and 0 < length <= 48:
            # The engine builds the drawn hook as one 90° end leg of that length
            # (rule_rect_cage_longs). Whether the printed length is the hook tail
            # or the out-to-out leg is not established (a pedestal sheet lists the
            # bar as 2-2 beside a drawn 8" hook), so it runs UNRESOLVED: the shape
            # is right, the cut waits.
            out["long_hook_in"], prov["long_hook_in"] = round(length, 2), "UNRESOLVED"
            out.setdefault("_evidence", {})["long_hook_in"] = (
                f"drawing prints \"{text}\"; whether {length:g}\" is the hook tail or the out-to-out leg "
                f"is not established")
        else:
            ambig.append({"field": "vertical_end_hook", "class": "UNRESOLVED", "affects": ["longs"],
                          "why": f"drawing specifies a hooked long bar (\"{text}\") with no usable hook length; "
                                 f"the engine builds it straight — detail the hook"})
    ties = _first_mat(params.get("ties"))
    if ties:
        size = _size_field(ties)
        if size:
            out["tie_bar_size"], prov["tie_bar_size"] = size, "OBSERVED"
        spacing = normalize_dim(ties.get("spacing"))
        if spacing is not None and spacing > 0:
            out["tie_spacing_in"], prov["tie_spacing_in"] = round(spacing, 2), "OBSERVED"
        text = " ".join(str(t.get(k) or "") for t in (params.get("ties") or []) if isinstance(t, dict)
                        for k in ("verbatim", "distribution"))
        m = _TOP_BAND_RE.search(text)
        if m and int(m.group(1)) == 2 and abs(float(m.group(2)) - 5.0) < 1e-6:
            out["has_confinement_zone"], prov["has_confinement_zone"] = 1, "OBSERVED"
        elif m:
            # The engine only models "2 extra ties within the top 5\"".
            ambig.append({"field": "has_confinement_zone", "class": "UNRESOLVED",
                          "why": f"top tie band \"{m.group(0).strip()}\" is not the engine's 2-in-top-5\" pattern; not modelled"})
            out["has_confinement_zone"], prov["has_confinement_zone"] = 0, "UNRESOLVED"
        else:
            out["has_confinement_zone"], prov["has_confinement_zone"] = 0, "INFERRED"   # no top band stated
        entries = [t for t in (params.get("ties") or []) if isinstance(t, dict)]
        reasons, banded = _unmodelled_tie_note(entries)
        for why in reasons:
            ambig.append({"field": "tie_count", "class": "UNRESOLVED", "why": why})
        if banded and prov["has_confinement_zone"] == "INFERRED":
            prov["has_confinement_zone"] = "UNRESOLVED"   # a band IS stated, just not one the engine models
    for field, key, lo, hi in (("top_clear", "top_clear_in", 0.0, 12.0), ("bottom_clear", "bot_clear_in", 0.0, 12.0),
                               ("side_cover", "cover_in", 1.5, 4.0), ("tie_ear", "tie_ear_in", 0.0, 8.0)):
        raw = params.get(field)
        if raw in (None, ""):
            continue
        val = _dim_in(raw)
        if val is None or not (lo <= val <= hi):
            prov[key] = "UNRESOLVED"
            out.setdefault("_evidence", {})[key] = f"drawing states {field}={raw!r}; outside engine range {lo:g}-{hi:g} in"
            continue
        out[key], prov[key] = round(val, 2), "OBSERVED"
        _record_authority(out, key, raw)
    if "cover_in" not in out and prov.get("cover_in") != "UNRESOLVED":
        _cover_from_notes(params, out, prov)
    _height_chain(params, out, prov)
    long_fams, shared = _extra_bar_families(_entries(params.get("longitudinal_bars")), "longs")
    tie_fams, mixes = _extra_tie_families(params, str(out.get("tie_bar_size") or ""))
    _record_families(out, long_fams, "longs" if shared else None)
    _record_families(out, tie_fams, "ties" if mixes else None)
    # "FOR ... HOOKS, LAPS, AND COVER, SEE (1/S3.1)": the facts live on a
    # referenced detail; see _apply_deferrals.
    _apply_deferrals(params, out, prov, _RECT_DEFERRED)
    if ambig or out.get("_ambiguities"):
        out["_ambiguities"] = ambig + list(out.get("_ambiguities") or [])
    out["_provenance"] = prov
    return out


# What a "FOR BENDS, HOOKS, LAPS AND COVER, SEE (x/Sy)" note defers, per cage
# contract. Fields with no engine input (lap_splice, bend_details) are review
# metadata only (src.cage_engine.REQUIREMENT_ONLY).
_RECT_DEFERRED = {
    "cover": ("cover_in", "top_clear_in", "bot_clear_in"),
    "hooks": ("tie_ear_in", "long_hook_in"),
    "bends": ("tie_bend_type",),
    "laps": ("lap_splice",),
}
_CIRC_DEFERRED = {
    "cover": ("cover_in", "top_clear_in", "bot_clear_in"),
    "hooks": ("transverse_type",),        # ring/spiral end hooks
    "bends": ("bend_details",),
    "laps": ("transverse_type", "lap_splice"),   # T3 = plain lapped ring
}
_DEFER_TOPIC_RE = {
    "cover": re.compile(r"\bcover\b", re.I),
    "hooks": re.compile(r"\bhooks?\b", re.I),
    "bends": re.compile(r"\bbends?\b", re.I),
    "laps": re.compile(r"\b(laps?|splices?|lap\s+splices?)\b", re.I),
}


def _apply_deferrals(params: Dict[str, Any], out: Dict[str, Any], prov: Dict[str, str],
                     mapping: Dict[str, Tuple[str, ...]]) -> None:
    """
    A "SEE (detail)" note for cover / hooks / bends / laps defers those facts to a
    referenced detail. Anything it governs that was not dimensioned here is
    UNRESOLVED (missing referenced detail), not a silent company default, and
    carries the detail reference in _governing. The note may arrive in notes or
    cover_notes (Opus 5.5 on G07 used cover_notes). Never adds geometry.
    """
    for note in [*(params.get("notes") or []), *(params.get("cover_notes") or [])]:
        t = str(note or "").strip()
        if not re.search(r"\bsee\b", t, re.I):
            continue
        keys = [k for topic, rx in _DEFER_TOPIC_RE.items() if rx.search(t) for k in mapping.get(topic, ())]
        if not keys:
            continue
        ref = _detail_ref(t)
        for key in dict.fromkeys(keys):
            if key not in out and key not in prov:
                prov[key] = "UNRESOLVED"
                out.setdefault("_evidence", {})[key] = f"deferred to a referenced detail: \"{t}\""
                out.setdefault("_governing", {})[key] = {"ref": ref, "note": t}


_DETAIL_REF_RE = re.compile(r"\(?\s*(\d{1,3}\s*/\s*[A-Z]{1,3}-?\d+(?:\.\d+)*)\s*\)?", re.I)


def _detail_ref(note: str) -> Optional[str]:
    """The detail a 'SEE (1/S3.1)' note points to, e.g. '1/S3.1'; None if not named."""
    m = _DETAIL_REF_RE.search(str(note or ""))
    return re.sub(r"\s+", "", m.group(1)).upper() if m else None


_AUTH_KEYS = ("authority", "source_ref", "approval_ref", "candidates")


def _record_authority(out: Dict[str, Any], key: str, raw: Any, unit: str = "in") -> None:
    """
    Optional dimension-authority metadata (src/dimension_authority.py). A
    dimension may arrive as {"verbatim", "authority", "source_ref",
    "approval_ref", "candidates": [...]}; plain strings carry none (UNKNOWN).
    """
    if not isinstance(raw, dict) or not any(k in raw for k in _AUTH_KEYS):
        return
    if any(k in raw for k in ("authority", "source_ref", "approval_ref")):
        out.setdefault("_authority", {})[key] = {
            "authority": raw.get("authority"), "source_ref": raw.get("source_ref"),
            "approval_ref": raw.get("approval_ref"), "verbatim": raw.get("verbatim")}
    cands = []
    for c in raw.get("candidates") or []:
        if not isinstance(c, dict):
            continue
        v = _dim_in(c.get("verbatim") if c.get("verbatim") is not None else c.get("value"))
        if v is None:
            continue
        cands.append({"value": round(v / 12.0, 4) if unit == "ft" else round(v, 2),
                      "verbatim": c.get("verbatim"), "authority": c.get("authority"),
                      "source_ref": c.get("source_ref"), "approval_ref": c.get("approval_ref")})
    if cands:
        out.setdefault("_candidates", {})[key] = cands


# ---------------------------------------------------------------------------
# Slab on grade (Classic Slab on Grade v2.5, pinned in vistadetail/UPSTREAM_SLAB.json)
# ---------------------------------------------------------------------------
# Only DRAWING text is read for classification / mat count: the structure label
# and each mat callout's verbatim + distribution. The model's own notes are
# commentary ("mat count (single vs double) ... not stated") and are never
# mined for facts.

_SLAB_BAR_SIZES = ("#3", "#4", "#5", "#6", "#7", "#8", "#9", "#10", "#11")
_SLAB_NEGATION_RE = re.compile(r"\b(?:no|not|non|without|w/o)\b[\s\-]*(?:\w+[\s\-]+){0,2}$", re.I)
_SLAB_SOG_RE = re.compile(r"\bslab[\s\-]*on[\s\-]*grade\b|\bS\.?O\.?G\b\.?", re.I)
_SLAB_PAD_RE = re.compile(r"\bpad\b|\bequipment\b|\bswitch\s*board\b|\btransformer\b|\bgenerator\b|\bAT\s*&\s*T\b", re.I)
_SLAB_DOUBLE_RE = re.compile(
    r"\bT\s*&\s*B\b|\btop\s*(?:&|and)\s*bot(?:tom|t)?\b|\b(?:double|two|2)[\s\-]*(?:mats?|layers?)\b", re.I)
_SLAB_SINGLE_RE = re.compile(
    r"\b(?:single|one|1)[\s\-]*(?:mat|layer)\b|\bcent(?:er|re)(?:ed)?\s+(?:of|in)\s+(?:the\s+)?slab\b", re.I)
_SLAB_COVER_RE = re.compile(
    r"(\d+\s+\d/\d|\d+-\d/\d|\d/\d|\d+(?:\.\d+)?)\s*(?:\"|in\.?|inch(?:es)?)?\s*(?:CLR\.?|CLEAR|COVER|CL\.)", re.I)
_SLAB_TOP_BOT_RE = re.compile(r"\b(?:top|bot(?:tom|t)?|T\s*&\s*B)\b", re.I)
_PAD_ATT_RE = re.compile(r"\bAT\s*&\s*T\b", re.I)
# SWBD2A..SWBD6A are the same switchboard pads (sheet numbering suffix).
_PAD_EQUIP_RE = re.compile(r"\bSWBD\w*\b|\bswitch[\s\-]*board\b|\btransformer\b", re.I)
_PAD_TURNED_DOWN_EDGES = ("thickened_edge", "footing")
_SLAB_OPTIONAL_RE = {
    "hooks": re.compile(r"\bhook", re.I),
    "edge bars": re.compile(r"\b(?:thicken|turn(?:ed)?[\s\-]*down|edge\s+beam|grade\s+beam)", re.I),
    "standees": re.compile(r"\b(?:standee|chair)s?\b", re.I),
}


def _positive_hits(rx: "re.Pattern[str]", text: str) -> int:
    """Matches of `rx` in `text` that are not negated ("no T&B stated")."""
    return sum(1 for m in rx.finditer(text) if not _SLAB_NEGATION_RE.search(text[:m.start()]))


def _slab_text(entry: Dict[str, Any]) -> str:
    return " ".join(str(entry.get(k) or "") for k in ("verbatim", "distribution"))


def _slab_cover(texts: List[str]) -> Tuple[Optional[float], str, Optional[str]]:
    """(cover_in, verbatim, problem). Only an unqualified clear-cover note sets
    the slab's edge cover; top/bottom clears are not side cover."""
    values: Dict[float, str] = {}
    for t in texts:
        for m in _SLAB_COVER_RE.finditer(t):
            window = t[max(0, m.start() - 12):m.end() + 12]
            if _SLAB_TOP_BOT_RE.search(window):
                continue
            v = _dim_in(m.group(1).replace("-", " ") + '"')
            if v is not None and 0 < v <= 12:
                values.setdefault(v, t.strip())
    if len(values) == 1:
        (v, src), = values.items()
        return v, src, None
    if len(values) > 1:
        return None, "", "conflicting clear-cover values on the drawing: " + "; ".join(
            f"{v:g}\"" for v in sorted(values))
    return None, "", None


# Structured mat layers (archetype_schemas.PAD_MAT_LAYER, 2026-10-24) -> the
# Classic Slab on Grade end-treatment inputs.
_PAD_END_TO_CLASSIC = {"straight": "straight", "turned_both_ends": "hook both ends",
                       "turned_one_end": "hook one end"}


def _pad_layers(params: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The schema's structured mat layers, or [] when the extraction has none
    (older cached answers: the legacy `mats` reading applies unchanged)."""
    return [m for m in (params.get("mat_layers") or []) if isinstance(m, dict)]


def _layer_text(m: Dict[str, Any]) -> str:
    view = str(m.get("evidence_view") or "").strip()
    return (str(m.get("verbatim") or "").strip() + (f" [{view}]" if view else "")).strip()


def _structured_pad_mats(layers: List[Dict[str, Any]], out: Dict[str, Any], prov: Dict[str, str],
                         ev: Dict[str, str], review: List[str]) -> None:
    """B + D from structured layers: one size/spacing pair each way, and the
    mat count from the layers the section identifies. Anything the Classic
    engine cannot represent (different mats, one direction only) removes the
    size/spacing pair so the solver refuses instead of guessing."""
    pairs, incomplete, directions = set(), False, set()
    for m in layers:
        size = str(m.get("bar_size") or "").strip().replace(" ", "")
        spacing = _dim_in(m.get("spacing"))
        directions.add(str(m.get("direction") or "unknown"))
        if size not in _SLAB_BAR_SIZES or spacing is None or spacing <= 0:
            incomplete = True
            continue
        pairs.add((size, spacing))
    if len(pairs) == 1 and not incomplete and directions == {"each_way"}:
        (size, spacing), = pairs
        out["bar_size"], out["spacing_in"] = size, spacing
        prov["bar_size"] = prov["spacing_in"] = "OBSERVED"
        ev["bar_size"] = ev["spacing_in"] = "; ".join(_layer_text(m) for m in layers)
    else:
        prov["bar_size"] = prov["spacing_in"] = "UNRESOLVED"
        if len(pairs) > 1:
            why = ("mat layers differ in bar size/spacing (" + "; ".join(f"{a}@{b:g}" for a, b in sorted(pairs))
                   + "): the slab engine places one size and spacing in every mat")
        elif incomplete:
            why = "a mat layer is missing its bar size or spacing"
        else:
            why = ("mat direction is not stated each way (" + ", ".join(sorted(directions))
                   + "): the slab engine places the same bars each way")
        review.append(f"{why} — slab template not run")

    kinds = sorted(str(m.get("layer") or "unknown") for m in layers)
    if kinds == ["bottom", "top"]:
        out["mats"], prov["mats"] = "double", "OBSERVED"
    elif kinds == ["single"]:
        out["mats"], prov["mats"] = "single", "OBSERVED"
    else:
        prov["mats"] = "UNRESOLVED"
        review.append("mat layers not identified as one top + one bottom (or one single) mat ("
                      + ", ".join(kinds) + ") — slab template not run")
        out.pop("bar_size", None)
        out.pop("spacing_in", None)
    if "mats" in out:
        ev["mats"] = "; ".join(f"{m.get('layer')}: {_layer_text(m)}" for m in layers)


_PAD_DIM_QUALIFIER_RE = re.compile(r"\b(?:MIN|MAX|MINIMUM|MAXIMUM)\b|\u00b1|\+/-|\bAPPROX", re.I)
_PAD_CHAIN_START, _PAD_CHAIN_END = "top_of_pad", "bottom_of_edge"


def _pad_edge_chain(segments: Any) -> Tuple[Optional[float], str, Optional[str]]:
    """(total_in, text, problem) for the edge dimension string. A total only
    when the string runs unbroken from the top of the pad to the bottom of the
    turned-down edge (each segment ends where the next starts) and every
    dimension parses; otherwise (None, text, why). No string -> (None, "", None)."""
    segs = [x for x in (segments or []) if isinstance(x, dict)]
    if not segs:
        return None, "", None
    parts, total, problem = [], 0.0, None
    for i, sg in enumerate(segs):
        raw = sg.get("dimension")
        if isinstance(raw, dict):
            raw = raw.get("verbatim") or raw.get("value")
        raw = str(raw or "").strip()
        frm, to = str(sg.get("from_ref") or "unknown"), str(sg.get("to_ref") or "unknown")
        parts.append(f"{raw} ({frm.replace('_', ' ')} to {to.replace('_', ' ')})")
        v = _dim_in(_PAD_DIM_QUALIFIER_RE.sub("", raw).strip())
        if v is None or v <= 0:
            problem = problem or f"dimension {raw!r} does not parse"
            continue
        total += v
        if i == 0 and frm != _PAD_CHAIN_START:
            problem = problem or "the string does not start at the top of the pad"
        if i > 0 and frm != str(segs[i - 1].get("to_ref") or ""):
            problem = problem or "the dimensions do not join end to end"
        if frm in ("other", "unknown") or to in ("other", "unknown"):
            problem = problem or "a dimension's end lines are not identified"
    if str(segs[-1].get("to_ref") or "") != _PAD_CHAIN_END:
        problem = problem or "the string does not reach the bottom of the edge"
    text = " + ".join(parts)
    if problem:
        return None, text, problem
    return total, f"{text} = {total:g}\"", None


def _structured_pad_ends(params: Dict[str, Any], layers: List[Dict[str, Any]], out: Dict[str, Any],
                         prov: Dict[str, str], ev: Dict[str, str], review: List[str]) -> bool:
    """H from structured layers. Returns True when any mat end is turned.

    End treatment per mat only as the section draws it. A turned end needs
    the TOTAL concrete depth at the edge (Classic MAT_HOOK_LEG_FROM_EDGE_DEPTH:
    leg = total - 6"), established only by:
      * `edge_depth_total` dimensioned as the full depth, or
      * a flat (full-depth) edge: the depth there IS the stated pad thickness,
      * an unbroken `edge_depth_chain` (top of pad -> bottom of edge), summed,
      * or every turned layer's own dimensioned leg (`end_leg`).
    Otherwise the structure is withheld for the estimator, as before.
    """
    by_layer = {str(m.get("layer") or "unknown"): m for m in layers}
    targets = [("top", "mat_ends", "mat_hook_leg_in"), ("bottom", "bottom_mat_ends", "bottom_mat_hook_leg_in")]
    if out.get("mats") == "single":
        targets = [("single", "mat_ends", "mat_hook_leg_in")]
    turned, legs, unknown = [], {}, []
    for layer, key, leg_key in targets:
        m = by_layer.get(layer)
        end = str((m or {}).get("end_condition") or "unknown")
        if end not in _PAD_END_TO_CLASSIC:
            unknown.append(layer)
            prov[key] = "UNRESOLVED"
            continue
        out[key], prov[key] = _PAD_END_TO_CLASSIC[end], "OBSERVED"
        turn = str(m.get("turn_direction") or "unknown")
        ev[key] = f"{layer} mat {end.replace('_', ' ')}" + (f" ({turn})" if end != "straight" else "") \
            + f": {_layer_text(m)}"
        if end != "straight":
            turned.append(layer)
            leg = _dim_in(m.get("end_leg"))
            if leg is not None and leg > 0:
                legs[leg_key] = (leg, str(m.get("end_leg")))
    if unknown:
        out["_withhold"] = ("the bar end treatment is not drawn clearly for the "
                            + " and ".join(unknown) + " mat: straight or turned bars cannot be decided")
        review.append(f"end condition of the {' and '.join(unknown)} mat not established — estimator review")
        return bool(turned)
    if not turned:
        return False

    total = _dim_in(params.get("edge_depth_total"))
    edge = str(params.get("edge_condition") or "").strip().lower()
    chain, chain_text, chain_problem = _pad_edge_chain(params.get("edge_depth_chain"))
    if chain_problem:
        review.append(f"edge dimension string not used: {chain_problem}")
    if total is not None and total > 0 and chain is not None and abs(total - chain) > 1e-6:
        prov["hooked_edge_depth_in"] = "UNRESOLVED"
        out["_withhold"] = (f"the total edge depth {params.get('edge_depth_total')} disagrees with the edge "
                            f"dimension string {chain_text}: hook legs cannot be calculated")
        review.append(f"edge depth conflict: {params.get('edge_depth_total')} vs {chain_text} — estimator review")
        return True
    if total is not None and total > 0:
        out["hooked_edge_depth_in"], prov["hooked_edge_depth_in"] = total, "OBSERVED"
        ev["hooked_edge_depth_in"] = f"total edge depth {params.get('edge_depth_total')}"
    elif chain is not None:
        # MAT_HOOK_LEG_FROM_EDGE_DEPTH: the depth is the drawn geometry, here an
        # unbroken dimension string from the top of the pad to the bottom of
        # the edge (e.g. 4" MIN + 1'-0" = 16").
        out["hooked_edge_depth_in"], prov["hooked_edge_depth_in"] = chain, "OBSERVED"
        ev["hooked_edge_depth_in"] = f"edge dimension string {chain_text}"
        if _PAD_DIM_QUALIFIER_RE.search(chain_text):
            review.append(f"total edge depth from dimensions marked MIN/MAX ({chain_text}): hook legs use "
                          f"the drawn values — confirm")
    elif edge == "flat" and prov.get("T_in") == "OBSERVED":
        out["hooked_edge_depth_in"], prov["hooked_edge_depth_in"] = out["T_in"], "OBSERVED"
        ev["hooked_edge_depth_in"] = (f"flat full-depth edge: total depth at the turn = pad thickness "
                                      f"{ev.get('T_in', out['T_in'])}")
    if "hooked_edge_depth_in" in out:
        out["hooked_edge_depth_source"] = "from drawing"
    if legs and len(legs) == len(turned):
        for k, (v, raw) in legs.items():
            out[k], prov[k], ev[k] = v, "OBSERVED", f"dimensioned leg {raw}"
        out["hook_leg_provenance"], prov["hook_leg_provenance"] = "DRAWING", "OBSERVED"
    elif "hooked_edge_depth_in" not in out:
        prov["hooked_edge_depth_in"] = "UNRESOLVED"
        out["_withhold"] = ("turned mat bars are shown but neither the total concrete depth at the edge nor "
                            "the turned legs are established: hook legs and cut lengths cannot be calculated")
        raw_depth = params.get("footing_depth")
        if isinstance(raw_depth, dict):
            raw_depth = raw_depth.get("verbatim") or raw_depth.get("value")
        if str(raw_depth or "").strip():
            ev["hooked_edge_depth_in"] = f"footing_depth {raw_depth} (reference not established)"
        review.append("turned mat bars: total edge depth (or the turned legs) not established — estimator "
                      "to supply the total edge depth (leg = total - 6\")")
    return True


def _slab_extras(params: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Slab-on-grade / pad inputs for the Classic Slab on Grade template. Every value is either read
    from the drawing (OBSERVED) or left to the Classic company default with its
    provenance recorded; nothing is inferred from the plan code itself.

    A. structure_family = slab_on_grade only when the drawing text positively
       says slab on grade (and no pad wording competes). Otherwise left unset:
       Classic's 'unclassified' legacy count + its own review note.
    B. bar_size + spacing_in only as a pair, and only when every mat callout
       agrees. Missing or conflicting -> omitted, so the solver refuses.
    C. cover_in only from a stated (unqualified) clear cover; else the Classic
       company default applies and is labelled COMPANY_STANDARD.
    D. mats only from explicit wording (T&B, top and bottom, double/single mat,
       or separate top and bottom callouts). Negated wording is ignored. Unknown
       -> Classic default single, labelled UNRESOLVED and flagged for review.
    E. exact feet (inches / 12, unrounded) override the 4-dp map values.
    F. edge bars and standees are never switched on here.
    G. pad structure type (approved 2026-10-23), only when A did not set one
       and the drawing text names exactly one pad type:
         "SWBD" / "switchboard" / "transformer" + an explicit double mat (D)
           -> equipment_double_mat_pad
       "AT&T" is CONTEXT ONLY (revised 2026-10-23): AT&T pads with turned-down
       edges follow different estimator counts (one confirmed floor+1, one
       pending extra-bar count) and nothing in the extracted geometry tells
       them apart, so the name never selects a count rule. It is recorded as
       evidence and the structure is flagged for estimator review.
       A named type without its required drawing fact, two named types, or a
       slab-on-grade/pad conflict -> unknown (Classic 'unclassified') + review.
       Text read: the schema label and mat verbatims, plus the Vision
       structure's own label/ref/plan-view title passed in `context`. Model
       notes and commentary are never read.
    H. turned-down mat ends only from the schema's edge_condition
       (thickened_edge / footing): hook both ends. The hook leg needs the
       TOTAL concrete depth at the edge (MAT_HOOK_LEG_FROM_EDGE_DEPTH), but the
       schema's single footing_depth does not say whether it is the total or
       the depth below the slab (one AT&T pad reads 1'-6" total, another
       1'-0" below a 4" slab edge = 16"). No depth is ever passed: Classic
       leaves the hook legs blank and flags them, and the drawn value is kept
       as evidence for the estimator. `_withhold` tells the dispatcher to keep
       the structure out of the barlist (estimator review item) rather than
       publish bars with unknown legs. Double mats: the bottom-mat end treatment is not in the
       schema, so Classic's "same as top" is used and flagged.
    I. Structured double mats (2026-10-24): when the extraction carries
       `mat_layers`, B, D and H come from them (one top + one bottom layer,
       each way, one size/spacing, each mat's own drawn end treatment; see
       _structured_pad_mats / _structured_pad_ends), and `clear_cover.sides`
       is the stated edge cover. Without `mat_layers` nothing changes.
    """
    out: Dict[str, Any] = {}
    prov: Dict[str, str] = {}
    ev: Dict[str, str] = {}
    review: List[str] = []

    # E. exact dimensions
    for key, pname in (("L_ft", "pad_length"), ("W_ft", "pad_width"), ("T_in", "pad_thickness")):
        raw = params.get(pname)
        if isinstance(raw, dict):
            raw = raw.get("verbatim") or raw.get("value")
        inches = normalize_dim(raw)
        if inches is not None and inches > 0:
            out[key] = inches / 12.0 if key.endswith("_ft") else inches
            prov[key] = "OBSERVED"
            ev[key] = str(raw)

    mats = [m for m in (params.get("mats") or []) if isinstance(m, dict)]
    mat_texts = [_slab_text(m) for m in mats]
    layers = _pad_layers(params)
    label = str(params.get("structure_label") or "")

    # A. structure type
    type_text = " ".join([label, *mat_texts])
    sog, pad = _positive_hits(_SLAB_SOG_RE, type_text), _positive_hits(_SLAB_PAD_RE, type_text)
    if sog and not pad:
        out["structure_family"] = "slab_on_grade"
        prov["structure_family"] = "OBSERVED"
        ev["structure_family"] = next((t for t in [*(str(m.get("verbatim") or "") for m in mats), label]
                                       if _SLAB_SOG_RE.search(t)), type_text).strip()
    else:
        prov["structure_family"] = "UNRESOLVED"
    type_review = ("slab structure type not confirmed by the drawing"
                   + (" (pad wording present)" if pad else "")
                   + ": Classic 'unclassified' count used — confirm the structure type")

    # I. structured layers replace B + D
    if layers:
        _structured_pad_mats(layers, out, prov, ev, review)

    # B. reinforcement: one size + spacing pair shared by every callout
    pairs = set()
    incomplete = False
    for m in ([] if layers else mats):
        size = str(m.get("bar_size") or "").strip().replace(" ", "")
        spacing = _dim_in(m.get("spacing"))
        if not size and spacing is None:
            continue
        if size not in _SLAB_BAR_SIZES or spacing is None or spacing <= 0:
            incomplete = True
            continue
        pairs.add((size, spacing))
    if layers:
        pass
    elif len(pairs) == 1 and not incomplete:
        (size, spacing), = pairs
        out["bar_size"], out["spacing_in"] = size, spacing
        prov["bar_size"] = prov["spacing_in"] = "OBSERVED"
        ev["bar_size"] = ev["spacing_in"] = next(
            str(m.get("verbatim") or _slab_text(m)).strip() for m in mats if _slab_text(m).strip())
    else:
        prov["bar_size"] = prov["spacing_in"] = "UNRESOLVED"
        if len(pairs) > 1:
            why = "mat callouts disagree on bar size/spacing: " + "; ".join(
                f"{s}@{sp:g}" for s, sp in sorted(pairs))
        elif incomplete:
            why = "mat callout is missing its bar size or spacing"
        else:
            why = "no mat bar size/spacing extracted"
        review.append(f"{why} — slab template not run")

    # D. mat count (explicit only)
    if layers:
        doubles = singles = 0
    else:
        doubles = sum(_positive_hits(_SLAB_DOUBLE_RE, t) for t in mat_texts)
        singles = sum(_positive_hits(_SLAB_SINGLE_RE, t) for t in mat_texts)
    dists = {str(m.get("distribution") or "").strip().lower() for m in mats}
    if len(mats) == 2 and any(d.startswith("top") for d in dists) and any(d.startswith("bot") for d in dists):
        doubles += 1
    if layers:
        pass
    elif doubles and not singles:
        out["mats"], prov["mats"] = "double", "OBSERVED"
    elif singles and not doubles:
        out["mats"], prov["mats"] = "single", "OBSERVED"
    else:
        prov["mats"] = "UNRESOLVED"
        if doubles and singles:
            review.append("drawing states both single and double mats — slab template not run")
            out.pop("bar_size", None)
            out.pop("spacing_in", None)
        else:
            review.append("mat count not stated on the drawing: Classic default single mat used — verify")
    if "mats" in out and not layers:
        ev["mats"] = "; ".join(f"{m.get('verbatim') or ''} [{m.get('distribution') or ''}]".strip()
                               for m in mats if _slab_text(m).strip())

    # C. cover
    cc = params.get("clear_cover") if isinstance(params.get("clear_cover"), dict) else {}
    for face in ("top", "bottom"):
        if str(cc.get(face) or "").strip():
            ev[f"{face}_clear_in"] = f"{face} clear {cc.get(face)} (recorded; the leg rule is total depth - 6\")"
    sides = _dim_in(cc.get("sides")) if str(cc.get("sides") or "").strip() else None
    cover_texts = ([str(n or "") for n in (params.get("cover_notes") or [])] + mat_texts
                   + [str(n or "") for n in (cc.get("verbatim") or [])])
    cover, src, problem = _slab_cover(cover_texts)
    if sides is not None and 0 < sides <= 12:
        if cover is not None and abs(cover - sides) > 1e-6:
            prov["cover_in"] = "UNRESOLVED"
            review.append(f"stated side clear {cc.get('sides')} disagrees with the cover note "
                          f"{src!r} — slab template not run")
            out.pop("bar_size", None)
            out.pop("spacing_in", None)
        else:
            out["cover_in"], prov["cover_in"] = sides, "OBSERVED"
            ev["cover_in"] = f"side clear {cc.get('sides')}" + (
                "; " + "; ".join(str(v) for v in cc.get("verbatim") or []) if cc.get("verbatim") else "")
    elif cover is not None:
        out["cover_in"], prov["cover_in"], ev["cover_in"] = cover, "OBSERVED", src
    elif problem:
        prov["cover_in"] = "UNRESOLVED"
        review.append(f"{problem} — slab template not run")
        out.pop("bar_size", None)
        out.pop("spacing_in", None)
    else:
        _apply_deferrals(params, out, prov, {"cover": ("cover_in",)})
        if prov.get("cover_in") == "UNRESOLVED":
            review.append("cover deferred to a referenced detail: Classic company default used — verify")
        else:
            prov["cover_in"] = "COMPANY_STANDARD"
            ev["cover_in"] = "not stated on the drawing: Classic company default for the structure type"

    # H. turned-down mat ends from the documented edge condition
    edge = str(params.get("edge_condition") or "").strip().lower()
    turned_down = edge in _PAD_TURNED_DOWN_EDGES
    if layers:
        turned_down = _structured_pad_ends(params, layers, out, prov, ev, review)
    elif turned_down:
        out["mat_ends"], prov["mat_ends"] = "hook both ends", "OBSERVED"
        ev["mat_ends"] = f"edge_condition={edge} (section at the pad edge)"
        raw_depth = params.get("footing_depth")
        if isinstance(raw_depth, dict):
            raw_depth = raw_depth.get("verbatim") or raw_depth.get("value")
        prov["hooked_edge_depth_in"] = "UNRESOLVED"
        # No definitive barlist without the total edge depth: hook legs, cut
        # lengths (and, for pads, which count rule applies) depend on it. The
        # dispatcher withholds the structure for estimator review.
        out["_withhold"] = ("turned-down mat bars are shown but the total concrete depth at the edge is "
                            "not established: hook legs and cut lengths cannot be calculated")
        if str(raw_depth or "").strip():
            ev["hooked_edge_depth_in"] = f"footing_depth {raw_depth} (reference not established)"
            review.append(f"turned-down edge depth {raw_depth} does not say whether it is the total concrete "
                          "depth at the edge or the depth below the slab: hook legs left blank — "
                          "estimator to supply the total edge depth (leg = total - 6\")")
        else:
            review.append("turned-down edge shown but its depth is not dimensioned: hook legs left blank "
                          "— estimator to supply the total edge depth")
        if out.get("mats") == "double":
            prov["bottom_mat_ends"] = "UNRESOLVED"
            review.append("bottom-mat end treatment not read from the drawing: Classic "
                          "'same as top' used — verify the bottom mat")
    elif edge == "flat":
        prov["mat_ends"] = "OBSERVED"
        ev["mat_ends"] = "edge_condition=flat"

    # G. pad structure type (approved cues only; never from the plan code)
    if "structure_family" not in out:
        ctx = [str(t) for t in ((context or {}).get("labels") or []) if str(t or "").strip()]
        cue_texts = [label, *(str(m.get("verbatim") or "") for m in mats), *ctx]
        att = [t for t in cue_texts if _positive_hits(_PAD_ATT_RE, t)]
        equip = [t for t in cue_texts if _positive_hits(_PAD_EQUIP_RE, t)]
        sog_named = [t for t in cue_texts if _positive_hits(_SLAB_SOG_RE, t)]
        double = out.get("mats") == "double" and prov.get("mats") == "OBSERVED"
        if att and equip:
            review.append("drawing names both an AT&T pad and a switchboard/transformer pad: "
                          "structure type left unknown")
        elif (att or equip) and sog_named:
            review.append("drawing text names both a slab on grade and a pad: structure type left unknown")
        elif att:
            ev["structure_context"] = "AT&T named: " + att[0].strip()
            review.append("AT&T pad: the drawing does not establish which AT&T pad count rule applies "
                          "(confirmed floor+1 vs pending extra-bar count) — structure type left unknown, "
                          "estimator review required")
        elif equip and not double:
            review.append("switchboard/transformer pad named but no explicit double mat: "
                          "structure type left unknown")
        elif equip:
            out["structure_family"], prov["structure_family"] = "equipment_double_mat_pad", "OBSERVED"
            ev["structure_family"] = equip[0].strip() + f"; {ev.get('mats', 'double mat')}"
        if "structure_family" not in out:
            review.append(type_review)

    # F. optional reinforcement is reported, never generated
    optional = {k: v for k, v in _SLAB_OPTIONAL_RE.items() if not (k == "hooks" and turned_down)}
    shown = [name for name, rx in optional.items()
             if any(_positive_hits(rx, t) for t in [*mat_texts, str(params.get("edge_condition") or "")])]
    if shown:
        review.append(f"{', '.join(shown)} shown on the drawing but not generated — detail them manually")

    out["_provenance"] = prov
    out.setdefault("_evidence", {}).update(ev)
    if review:
        out["_review"] = review
    return out


# Per-plan builders for inputs beyond the flat alias map (nested schema reads).
_EXTRA_BUILDERS = {
    "VISTA_RECT_VAULT": _rect_vault_extras,
    "CAGE_DRILLED_PIER": _cage_extras,
    "CAGE_RECTANGULAR": _rect_cage_extras,
    "VISTA_SLAB_ON_GRADE": _slab_extras,
    # Same Classic Slab on Grade engine (2026-10-23): the old Equipment Pad
    # template hard-coded #4 @ 12" and ignored the drawn reinforcement.
    "VISTA_EQUIPMENT_PAD": _slab_extras,
}
# Builders that also read the Vision structure's own titles (pad-type cues).
_CONTEXT_BUILDERS = {_slab_extras}


def _flag_spiral_pitch_zones(rings: List[Any], out: Dict[str, Any], prov: Dict[str, Any]) -> None:
    """A spiral printed with more than one pitch (e.g. 4\" for the upper 10', 5\" below) has no single
    pitch. The engine builds one pitch over the whole cage, so the first note's pitch would stand in for
    all of them (real pile sheet, 2026-11-28: spiral released ~14 ft long). The pitch runs UNRESOLVED,
    which withholds the spiral cut; the verticals are not affected."""
    pitches = []
    for e in rings:
        text = " ".join(str(e.get(k) or "") for k in ("verbatim", "distribution")) if isinstance(e, dict) else ""
        # Only the spiral's own notes ("#4 SPIRAL @ 4\"", "THEN #4 AT 5\" PITCH"); a separate tie / hoop
        # note beside the spiral is another bar, not a second pitch.
        if isinstance(e, dict) and (_SPIRAL_RE.search(text) or re.search(r"\bpitch\b", text, re.I)):
            v = normalize_dim(e.get("spacing"))
            if v is not None and v > 0 and all(abs(v - p) >= 0.01 for p in pitches):
                pitches.append(v)
    if len(pitches) < 2:
        return
    shown = ", ".join(f'{p:g}"' for p in pitches)
    prov["ring_spacing_in"] = "UNRESOLVED"
    out.setdefault("_evidence", {})["ring_spacing_in"] = f"spiral pitch zones: {shown}"
    out.setdefault("_ambiguities", []).append({
        "field": "ring_spacing_in", "class": "UNRESOLVED", "affects": ["rings"],
        "why": f"spiral is printed with {len(pitches)} pitches ({shown}); pitch zones are not modelled, so no "
               f"single pitch gives the spiral length — cut withheld until the zones are detailed"})


def params_to_solver_dims(plan_code: str, params: Dict[str, Any],
                          context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Convert a raw extracted params instance into solver dims for `plan_code`.

    Values in `params` are verbatim drawing strings ("8'-6\"", "6 in", …) or
    already-numeric values. Anything normalize_dim cannot parse is omitted.
    Non-positive dims are omitted too — a 0 or negative dimension is always a
    misread, and passing it through would let a solver divide by it. Bar-size
    tokens ("#8") pass through as strings.
    """
    entry = _PLAN_PARAM_MAP.get(plan_code)
    if not entry or not isinstance(params, dict):
        return {}
    if plan_code == "VISTA_RECT_VAULT" and "schema_version" in params:
        from .vault_handoff import resolve_vault
        return resolve_vault(params)["solver_inputs"] or {}
    _, mapping = entry
    dims: Dict[str, Any] = {}
    for solver_key, (param_name, unit) in mapping.items():
        raw = params.get(param_name)
        # Schemas sometimes nest a dimension as {"verbatim": ..., "value": ...};
        # accept the plain string form (current schemas) and the nested form.
        if isinstance(raw, dict):
            raw = raw.get("verbatim") or raw.get("value")
        inches = normalize_dim(raw)
        if inches is None or inches <= 0:
            if raw not in (None, ""):
                logger.info(
                    "param_solver_bridge: %s.%s=%r not parseable — omitted",
                    plan_code, param_name, raw,
                )
            continue
        dims[solver_key] = round(inches / 12.0, 4) if unit == "ft" else round(inches, 2)
    for solver_key, (param_name, unit) in mapping.items():
        _record_authority(dims, solver_key, params.get(param_name), unit)
    extras = _EXTRA_BUILDERS.get(plan_code)
    if extras:
        more = extras(params, context) if extras in _CONTEXT_BUILDERS else extras(params)
        for k in ("_authority", "_candidates"):
            if k in more and k in dims:
                dims[k].update(more.pop(k))
        dims.update(more)
    return dims
