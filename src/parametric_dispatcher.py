"""
Parametric Dispatcher
=====================
Bridges Vision-extracted structure dicts to the parametric standard-plan solvers.

For each structure in `extracted_data["structures"]`, the dispatcher:
  1. Reads the structure_label and any dimension hints from the Vision output.
  2. Parses mixed-format dimension strings ("8ft 0in", "36in", "5'-11\"", etc.)
     into the numeric keys the solvers expect (L_ft, D_in, H_in, …).
  3. Calls match_standard_plan() to find the best-matching solver.
  4. On a high-confidence match (≥ HIGH_CONF):
       — replaces the structure's rebar_callouts with the parametric rows
       — sets a "parametric_plan" flag on the structure for traceability
  5. On a mid-confidence match (MID_CONF ≤ conf < HIGH_CONF):
       — appends parametric rows alongside Vision rows (augment mode)
       — marks each appended row with source="parametric_augment"

This is intentionally conservative:
  • Never removes a Vision row that already has a bar_mark.
  • Never fires if the structure already has high-confidence Vision coverage
    (≥ VISION_COVERAGE_THRESHOLD callouts with valid marks and quantities).
  • All changes are logged for auditability; nothing is silent.

Usage (called from bar_takeoff.py, after legend-row recovery and pdfplumber):
    from .parametric_dispatcher import apply_parametric_solvers
    extracted_data = apply_parametric_solvers(extracted_data, page_map)
"""

from __future__ import annotations

import logging
import copy
import re
from typing import Any, Dict, List, Optional, Tuple

from .engine_evidence import attach as attach_drawing_evidence
from .engine_evidence import collect_sources as collect_drawing_evidence

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Plan code normalization — maps short codes Claude may output → solver plan_code
# ---------------------------------------------------------------------------
_PLAN_CODE_ALIASES: Dict[str, str] = {
    "D89A": "CALTRANS_D89A",
    "D89B": "CALTRANS_D89B",   # now has its own solver (narrower footing, sizes)
    "D89C": "CALTRANS_D89A",
    "CALTRANS_D89A": "CALTRANS_D89A",
    "G2": "G2_INLET",
    "G2_INLET": "G2_INLET",
    "G2_INLET_STD": "G2_INLET",
    "G4": "G2_INLET",          # G4 shares solver (unchanged until the G2 comparison is reviewed)
    # Classic G Inlet calculator (src/vista_engine_adapter.GInletSolver); the code is the type.
    "G1": "VISTA_G_INLET",
    "G3": "VISTA_G_INLET",
    "G5": "VISTA_G_INLET",
    "G6": "VISTA_G_INLET",
    "G_INLET": "VISTA_G_INLET",
    "VISTA_G_INLET": "VISTA_G_INLET",
    "CAGE": "CALTRANS_CAGE",
    "CALTRANS_CAGE": "CALTRANS_CAGE",
    # RebarGenerator-backed solvers (src/vista_engine_adapter.py)
    "COLLAR": "VISTA_COLLAR",
    "VISTA_COLLAR": "VISTA_COLLAR",
    "EQUIPMENT_PAD": "VISTA_EQUIPMENT_PAD",
    "CONCRETE_PAD": "VISTA_EQUIPMENT_PAD",
    "VISTA_EQUIPMENT_PAD": "VISTA_EQUIPMENT_PAD",
    "SLAB_ON_GRADE": "VISTA_SLAB_ON_GRADE",
    "SOG": "VISTA_SLAB_ON_GRADE",
    "VISTA_SLAB_ON_GRADE": "VISTA_SLAB_ON_GRADE",
    "FLAT_SLAB": "VISTA_FLAT_SLAB",
    "VISTA_FLAT_SLAB": "VISTA_FLAT_SLAB",
    "SEATWALL": "VISTA_SEATWALL",
    "VISTA_SEATWALL": "VISTA_SEATWALL",
    "CONCRETE_HEADER": "VISTA_CONCRETE_HEADER",
    "VISTA_CONCRETE_HEADER": "VISTA_CONCRETE_HEADER",
    "PIPE_ENCASEMENT": "VISTA_PIPE_ENCASEMENT",
    "VISTA_PIPE_ENCASEMENT": "VISTA_PIPE_ENCASEMENT",
    "RECT_VAULT": "VISTA_RECT_VAULT",
    "CATCH_BASIN": "VISTA_RECT_VAULT",
    "VAULT": "VISTA_RECT_VAULT",
    "VISTA_RECT_VAULT": "VISTA_RECT_VAULT",
    "WINGWALL": "VISTA_WINGWALL",
    "D84": "VISTA_WINGWALL",
    "D85": "VISTA_WINGWALL",
    "VISTA_WINGWALL": "VISTA_WINGWALL",
}


def _normalize_plan_code(code: str) -> str:
    """Normalize a plan code string to the canonical solver plan_code."""
    return _PLAN_CODE_ALIASES.get(code.upper().strip(), code.upper().strip())


# ---------------------------------------------------------------------------
# Thresholds
# ---------------------------------------------------------------------------

# Replace Vision callouts with parametric rows when confidence is this high.
HIGH_CONF = 0.75

# Augment (add parametric rows alongside Vision) at this confidence.
MID_CONF = 0.50

# If a structure already has this many Vision callouts that have both a valid
# bar size AND a non-AUTO mark, don't touch it at all (Vision won).
VISION_COVERAGE_THRESHOLD = 5


# ---------------------------------------------------------------------------
# Dimension string parser
# ---------------------------------------------------------------------------

def _parse_dim_to_inches(text: Any) -> Optional[float]:
    """
    Convert a dimension string to decimal inches.

    Handles (case-insensitive):
        "36in" / "36 in" / "36\""
        "3ft" / "3 ft" / "3'"
        "3ft 6in" / "3'6\"" / "3'-6\""
        "3.5ft" / "3.5'"
        "36" (bare number — assumed inches if ≤ 48, else ambiguous; skip)

    Returns None if the string cannot be parsed reliably.
    """
    if text is None:
        return None
    s = str(text).strip()

    # Feet + inches: "8ft 4in", "8'4\"", "8'-4\""
    m = re.match(
        r"""^\s*(\d+(?:\.\d+)?)\s*(?:ft|feet|')\s*[-–]?\s*
            (\d+(?:\.\d+)?)\s*(?:in|inch|inches|")\s*$""",
        s, re.VERBOSE | re.IGNORECASE,
    )
    if m:
        return float(m.group(1)) * 12 + float(m.group(2))

    # Feet only: "8ft", "8'", "8 ft"
    m = re.match(r"""^\s*(\d+(?:\.\d+)?)\s*(?:ft|feet|')\s*$""", s, re.IGNORECASE)
    if m:
        return float(m.group(1)) * 12

    # Inches only: "36in", "36\"", "36 in"
    m = re.match(r"""^\s*(\d+(?:\.\d+)?)\s*(?:in|inch|inches|")\s*$""", s, re.IGNORECASE)
    if m:
        return float(m.group(1))

    # Bare number — only accept if it looks like a plausible inch value
    m = re.match(r"""^\s*(\d+(?:\.\d+)?)\s*$""", s)
    if m:
        val = float(m.group(1))
        if val <= 240:   # up to 20 ft expressed in inches — plausible
            return val

    return None


def _parse_dim_to_feet(text: Any) -> Optional[float]:
    """
    Like _parse_dim_to_inches but returns feet (decimal).
    Prefers ft+in strings; falls back to a bare number assumed to be feet
    only when the value is ≤ 30 (otherwise likely expressed in inches).
    """
    if text is None:
        return None
    s = str(text).strip()

    # Feet + inches: "8ft 4in", "8'4\"", "8'-4\""
    m = re.match(
        r"""^\s*(\d+(?:\.\d+)?)\s*(?:ft|feet|')\s*[-–]?\s*
            (\d+(?:\.\d+)?)\s*(?:in|inch|inches|")\s*$""",
        s, re.VERBOSE | re.IGNORECASE,
    )
    if m:
        return float(m.group(1)) + float(m.group(2)) / 12

    # Feet only
    m = re.match(r"""^\s*(\d+(?:\.\d+)?)\s*(?:ft|feet|')\s*$""", s, re.IGNORECASE)
    if m:
        return float(m.group(1))

    # Inches only — convert
    m = re.match(r"""^\s*(\d+(?:\.\d+)?)\s*(?:in|inch|inches|")\s*$""", s, re.IGNORECASE)
    if m:
        return float(m.group(1)) / 12

    # Bare number — assume feet only if ≤ 30
    m = re.match(r"""^\s*(\d+(?:\.\d+)?)\s*$""", s)
    if m:
        val = float(m.group(1))
        if val <= 30:
            return val

    return None


# ---------------------------------------------------------------------------
# Dimension dict extractor
# ---------------------------------------------------------------------------

# Canonical alias sets: each alias maps to a standard solver key.
_KEY_ALIASES: Dict[str, List[str]] = {
    # Length of structure (feet)
    "L_ft": [
        "L_ft", "l_ft", "length_ft", "length", "L", "span", "width_ft",
        "barrel_length", "barrel_len", "headwall_length", "wall_length",
    ],
    # Pipe/barrel diameter (inches)
    "D_in": [
        "D_in", "d_in", "diameter_in", "diameter", "D", "pipe_dia",
        "pipe_diameter", "barrel_dia", "culvert_dia", "opening_dia",
    ],
    # Headwall height above pipe crown (inches)
    "H_in": [
        "H_in", "h_in", "height_in", "height", "H", "headwall_height",
        "wall_height", "rise_in", "rise",
    ],
    # Wing wall length (feet) — future use
    "W_ft": [
        "W_ft", "w_ft", "wing_length", "wingwall_length", "wing_len",
    ],
    # Actual footing width (inches) read off the drawing (e.g. "FTG W = 3-3").
    # Lets the headwall solver cut transverse footing bars to the true width
    # instead of the D89A table.
    "ftg_w_in": [
        "ftg_w_in", "FTG_W", "ftg_w", "footing_width_in", "footing_width",
        "ftg_width", "footing_w",
    ],
    # Actual footing thickness/depth (inches), e.g. "FTG THK = 1-2".
    "ftg_thk_in": [
        "ftg_thk_in", "FTG_THK", "ftg_thk", "footing_thickness_in",
        "footing_thickness", "footing_depth_in", "ftg_depth",
    ],
    # Exact headwall length (inches), e.g. "L = 14-9" → 177.  Preferred over
    # whole-foot L_ft so length-based bar counts track the true length.
    "l_in": [
        "l_in", "L_in", "length_in", "wall_length_in", "headwall_length_in",
    ],
}


def _extract_solver_dims(
    raw_dims: Any,
) -> Dict[str, float]:
    """
    Parse a raw dimensions object (dict, str, or None) from the Vision output
    into a flat dict of solver keys → numeric values.

    Vision may return:
        {"length": "8ft 0in", "pipe_diameter": "36 in", "height": "71 in"}
        "8 ft × 36 in"
        None

    Returns {} if nothing parseable is found.
    """
    result: Dict[str, float] = {}

    if raw_dims is None:
        return result

    # Dict-style dimensions (most structured Vision output)
    if isinstance(raw_dims, dict):
        for canon_key, aliases in _KEY_ALIASES.items():
            for alias in aliases:
                raw_val = raw_dims.get(alias)
                if raw_val is None:
                    continue
                # L_ft and W_ft → need feet
                if canon_key in ("L_ft", "W_ft"):
                    val = _parse_dim_to_feet(raw_val)
                else:
                    # D_in, H_in → need inches
                    val = _parse_dim_to_inches(raw_val)
                if val is not None:
                    result.setdefault(canon_key, val)
                    break
        return result

    # String-style: "8ft x 36in x 71in" — extract all numeric tokens
    if isinstance(raw_dims, str):
        tokens = re.split(r"[×xX,;/\s]+", raw_dims.strip())
        parsed = []
        for tok in tokens:
            v = _parse_dim_to_inches(tok)
            if v is not None:
                parsed.append(v)
        # Heuristic assignment: smallest → D_in (pipe dia), largest → H_in,
        # middle-ish → L_ft (in feet).
        if len(parsed) >= 2:
            parsed_sorted = sorted(parsed)
            result["D_in"] = parsed_sorted[0]
            result["H_in"] = parsed_sorted[-1]
            if len(parsed_sorted) >= 3:
                result["L_ft"] = parsed_sorted[1] / 12
        return result

    return result



# ---------------------------------------------------------------------------
# Main-Vision cage parameters
# ---------------------------------------------------------------------------

# Cage extraction schema (src/archetype_schemas.py) → cage solver plan code.
_CAGE_ARCHETYPE_PLANS: Dict[str, str] = {
    "drilled_shaft_cage": "CAGE_DRILLED_PIER",
    "rectangular_cage": "CAGE_RECTANGULAR",
}

# Reviewer-only decisions. The model may cite an approval reference as
# evidence, but it never accepts a markup or verifies an approval.
_MODEL_FORBIDDEN_KEYS = frozenset({
    "_accepted", "accepted", "accepted_by", "_verified_approvals", "verified_approvals",
    "verified_by", "approval_verified", "verified", "reviewer_decision", "reviewer_decisions",
})


def _strip_model_reviewer_keys(node: Any, path: str, rejected: List[str]) -> Any:
    """Copy of `node` with reviewer-decision keys removed (recorded in `rejected`)."""
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if str(k) in _MODEL_FORBIDDEN_KEYS:
                rejected.append(f"{path}.{k}")
                continue
            out[k] = _strip_model_reviewer_keys(v, f"{path}.{k}", rejected)
        return out
    if isinstance(node, list):
        return [_strip_model_reviewer_keys(v, f"{path}[{i}]", rejected) for i, v in enumerate(node)]
    return node


# Status of a cage whose model-extracted inputs may not drive fabrication.
ENGINE_REFUSED = "ENGINE_REFUSED"   # the Classic engine (or its contract) rejected the inputs
INPUT_BLOCKED = "INPUT_BLOCKED"     # Vista's input checks stopped them before the engine ran

_FT_IN_RE = re.compile(r"(\d+)\s*'\s*-?\s*(\d+)(?:\s+\d+/\d+)?\s*\"")
_UNMARKED_DIM_RE = re.compile(r"^\s*\d+\s*-\s*\d+(?:\s+\d+/\d+)?\s*$")
_ARITHMETIC_RE = re.compile(r"\s[+=]\s|\bminus\b|\bplus\b|\bsum of\b|\btotal of\b|\bcomputed\b|\bcalculated\b",
                            re.I)
_CAGE_BAR_LISTS = ("vertical_bars", "rings", "longitudinal_bars", "ties")
_CAGE_NON_DIM_KEYS = {"archetype", "structure_label", "notes", "cover_notes", *_CAGE_BAR_LISTS}


def _cage_input_problems(params: Dict[str, Any], solver_dims: Dict[str, Any]) -> List[str]:
    """
    Blocking checks on model-extracted cage inputs. Each one is a failure seen on a
    real drawing (G06 Sonnet 4.5); each makes the value untrustworthy, so the cage
    is withheld from fabrication rather than run. Nothing is rewritten.

      * a bar size that is not a bar size ("#8#4"). The notation a drawing prints,
        "NO.6" / "NO. 6", is a bar size (#6); only the notation differs.
      * a malformed feet-inch dimension, inches >= 12 ("1'-12\"")
      * a dimension with no foot/inch marks ("12-0")
      * spiral pitch equal to the spiral OD or the hole diameter (a diameter read as a pitch)
      * a DESIGN value whose verbatim/source is model arithmetic ("1'-0\" + 10'-0\" + 1'-0\"")
    Engine/company-standard derivations are not checked here: they never carry DESIGN.
    """
    from .param_extract import normalize_dim
    from .param_solver_bridge import normalize_bar_size
    problems: List[str] = []
    for key in _CAGE_BAR_LISTS:
        for i, bar in enumerate(params.get(key) or []):
            size = bar.get("bar_size") if isinstance(bar, dict) else None
            if size in (None, ""):
                continue
            if normalize_bar_size(size) is None:
                problems.append(f"{key}[{i}].bar_size '{size}' is not a bar size (#3-#18)")
    for key, val in params.items():
        if key in _CAGE_NON_DIM_KEYS or str(key).startswith("_"):
            continue
        entries = []
        if isinstance(val, str):
            entries.append((key, val, None, None))
        elif isinstance(val, dict) and "verbatim" in val:
            entries.append((key, val.get("verbatim"), val.get("authority"), val.get("source_ref")))
            for j, c in enumerate(val.get("candidates") or []):
                if isinstance(c, dict):
                    entries.append((f"{key}.candidates[{j}]", c.get("verbatim"), c.get("authority"), c.get("source_ref")))
        for name, verbatim, authority, source_ref in entries:
            v = str(verbatim or "").strip()
            if not v:
                continue
            if any(int(m.group(2)) >= 12 for m in _FT_IN_RE.finditer(v)):
                problems.append(f"{name} '{v}' is a malformed dimension (inches >= 12)")
            if _UNMARKED_DIM_RE.match(v):
                problems.append(f"{name} '{v}' is ambiguous (no foot/inch marks)")
    pitch = solver_dims.get("ring_spacing_in")
    if pitch:
        od = params.get("ring_od")
        od_in = normalize_dim(od.get("verbatim") if isinstance(od, dict) else od)
        hole_ft = solver_dims.get("hole_diameter_ft")
        if od_in and abs(float(pitch) - od_in) < 0.01:
            problems.append(f"spiral pitch {pitch}\" equals the spiral OD {od_in}\" (a diameter read as a pitch?)")
        if hole_ft and abs(float(pitch) - float(hole_ft) * 12.0) < 0.01:
            problems.append(f"spiral pitch {pitch}\" equals the hole diameter {float(hole_ft) * 12.0}\"")
    return problems


# Text that says a dimension was not read off the drawing as printed: an AutoCAD
# text-edit artefact left in the sheet ("ddedit ROUND"), or the reader saying the
# text was edited / overwritten.
_EDITED_TEXT_RE = re.compile(r"\bddedit\b|\bedited\b|\boverwritten\b|\bover-?typed\b|\boverride\b", re.I)


def _cage_unverified_dimensions(params: Dict[str, Any], plan_code: str) -> List[Tuple[str, str]]:
    """
    (solver_key, why) for each cage dimension the drawing does not state as a
    single printed value: a DESIGN value the reader derived by arithmetic
    ("12\" above grade + 4'-0\" below"), or text flagged as edited CAD text
    ("ddedit ROUND 24\" BASE"). Until 2026-11-08 the arithmetic case was a
    BLOCKING input problem that withheld the whole cage -- every bar family
    with it. It is not an untrustworthy *reading*; it is an unverified
    *dimension*. The value runs, labelled UNRESOLVED, and the contract withholds
    only the cut lengths built on it (src/cage_engine.fabrication_withheld).
    The observed parts are kept in the evidence text; nothing is recomputed.
    """
    from .param_solver_bridge import _PLAN_PARAM_MAP
    entry = _PLAN_PARAM_MAP.get(plan_code)
    if not entry:
        return []
    out: List[Tuple[str, str]] = []
    for solver_key, (param_name, _unit) in entry[1].items():
        raw = params.get(param_name)
        if not isinstance(raw, dict):
            continue
        v = str(raw.get("verbatim") or "").strip()
        src = str(raw.get("source_ref") or "")
        if not v:
            continue
        summed_here = src.startswith("sum of printed dimension segments")      # _resolve_dimension_chains
        if summed_here or (str(raw.get("authority") or "").upper() == "DESIGN" and (
                _ARITHMETIC_RE.search(v) or _ARITHMETIC_RE.search(src))):
            out.append((solver_key, f"{param_name} '{v}' was derived by arithmetic ({src or v}), not printed as "
                                    f"one dimension; the derived value runs as UNRESOLVED and withholds the cuts "
                                    f"built on it"))
        elif _EDITED_TEXT_RE.search(v) or _EDITED_TEXT_RE.search(src) or any(
                isinstance(c, dict) and _EDITED_TEXT_RE.search(str(c.get("verbatim") or "")) for c in raw.get("candidates") or []):
            # (a competing candidate that is CAD placeholder text, e.g. "ddedit" under "24\" BASE",
            #  means the printed value was typed over: not a verified dimension either)
            out.append((solver_key, f"{param_name} '{v}' comes from edited drawing text ({src or v}); "
                                    f"not a verified dimension"))
    return out


def _cage_refusal_reason(plan_code: str, solver_dims: Dict[str, Any]) -> Optional[str]:
    """
    The engine's own reason for rejecting these dims, or None if it accepts them.

    Runs the same contract + Classic engine the solver runs (pure, deterministic),
    so a refusal raised inside Classic's own validation (e.g. spiral pitch > max)
    is reported verbatim instead of a generic "no result".
    """
    try:
        if plan_code == "CAGE_RECTANGULAR":
            from .rect_cage_engine import solve_rectangular_cage as solve
        else:
            from .cage_engine import solve_circular_cage as solve
        rows = solve(dict(solver_dims))
    except Exception as exc:  # the contract's / engine's ValueError carries the reason
        return str(exc)
    return None if rows else "cage engine produced no rows"


def _withhold_cage(struct: Dict[str, Any], plan_code: str, status: str, reason: str,
                   problems: Optional[List[str]] = None) -> None:
    """
    Keep a cage whose inputs may not drive fabrication OUT of the barlist.
    (Also used since 2026-10-23 for slab/pad structures the slab bridge cannot
    resolve to a definitive barlist; the record shape is the same.)

    The model's own callouts for this structure (its arithmetic lengths, guessed
    spiral rows) are moved to ``engine_refusal.withheld_callouts`` as evidence, so
    the calculator cannot turn them into fabrication rows. The structure carries
    one explicit review item instead: status, the exact reason, the problems, and
    the extracted cage parameters with their authority and source references.
    """
    import copy as _copy
    withheld = _copy.deepcopy(struct.get("rebar_callouts") or [])
    # Other reads of this detail (associate_cage_views): their callouts are
    # withheld evidence too, never dropped and never a second structure.
    for _v in ((struct.get("cage_views") or {}).get("views") or []):
        for _c in _v.get("model_callouts") or []:
            withheld.append({**_copy.deepcopy(_c), "from_view": _v.get("view") or _v.get("structure_ref")})
    struct["rebar_callouts"] = []
    struct["needs_review"] = True
    struct["engine_refusal"] = {
        "status": status,
        "plan_code": plan_code,
        "structure_ref": struct.get("structure_ref"),
        "structure_label": struct.get("structure_label") or struct.get("element_label"),
        "reason": reason,
        "problems": list(problems or []),
        "cage_params": _copy.deepcopy(struct.get("cage_params")),
        "param_extraction": _copy.deepcopy(struct.get("param_extraction")),
        "withheld_callouts": withheld,
        "fabrication_rows": 0,
        "approval_ready": False,
    }
    if isinstance(struct.get("cage_params_extraction"), dict):
        struct["cage_params_extraction"]["solver_refused"] = reason
        struct["cage_params_extraction"]["status"] = status
    logger.warning("parametric_dispatcher: %s %s for %r — %s (%d model callout(s) withheld from the barlist)",
                   status, plan_code, struct["engine_refusal"]["structure_label"], reason, len(withheld))


# A dimension written as a chain of printed segments, nothing else:
# "2' + 4'-0\"", "1'-6\" + 3'-0\" + 6\"". Each operand carries foot/inch marks.
_SEG = r"(?:\d{1,3}'(?:\s*-?\s*\d{1,2}(?:\s+\d/\d|-\d/\d)?\")?|\d{1,3}(?:\s+\d/\d|-\d/\d)?\")"
_CHAIN_RE = re.compile(rf"^\s*{_SEG}(?:\s*\+\s*{_SEG})+\s*$")


def _resolve_dimension_chains(params: Dict[str, Any]) -> List[str]:
    """
    A dimension whose verbatim is a chain of printed segments (the model
    copied the segments instead of adding them) is summed HERE, in code, and
    demoted to UNKNOWN authority: it may run, flagged, but never governs
    fabrication as a design value, because the extraction — not the drawing —
    asserts that the segments form one continuous chain. A value the model
    already added up ("12'-0\"" with "1'-0\" + 10'-0\" + 1'-0\"" as its
    source) is not a chain and stays blocked by _cage_input_problems.
    Returns the review problems it raises (non-blocking).
    """
    from .param_extract import normalize_dim
    from .param_solver_bridge import normalize_bar_size
    problems: List[str] = []
    for key, val in list(params.items()):
        if not (isinstance(val, dict) and "verbatim" in val):
            continue
        raw = str(val.get("verbatim") or "")
        # Annotations around the printed segments are allowed and dropped:
        # "(above grade)", "MIN.", a trailing "= 6'-0\" total". The stated result,
        # if any, must equal the sum computed here.
        v = re.sub(r"\([^()]*\)", " ", raw)
        qualifiers = sorted({q.upper().rstrip(".") for q in re.findall(r"\b(?:MIN|MAX|TYP)\b\.?", v, re.I)})
        v = re.sub(r"\b(?:MIN|MAX|TYP)\b\.?", " ", v, flags=re.I)
        stated = None
        if "=" in v:
            v, rhs = v.split("=", 1)
            rhs = re.sub(r"\b(?:total|overall|deep|depth|high|height)\b", " ", rhs, flags=re.I).strip()
            stated = normalize_dim(rhs)
            if stated is None:
                continue
        v = re.sub(r"\s+", " ", v).strip()
        if not _CHAIN_RE.match(v):
            continue
        parts = [normalize_dim(p.strip()) for p in v.split("+")]
        if any(p is None or p <= 0 for p in parts):
            continue
        total = sum(parts)
        if stated is not None and abs(stated - total) > 0.5:
            continue            # the model's own sum disagrees: leave it to the arithmetic block
        if qualifiers:
            problems.append(f"{key}: a printed segment is qualified {'/'.join(qualifiers)} ({raw.strip()})")
        ft, inch = divmod(round(total, 2), 12)
        inch_txt = f"{inch:g}"
        new = dict(val, verbatim=f"{int(ft)}'-{inch_txt}\"", authority="UNKNOWN",
                   source_ref=f"sum of printed dimension segments {raw.strip()}"
                              + (f" ({val.get('source_ref')})" if val.get("source_ref") else ""))
        params[key] = new
        problems.append(f"{key} = {new['verbatim']} is the sum of printed segments {raw.strip()} "
                        f"(computed by Vista, not printed as one dimension); verify the segments form "
                        f"one continuous dimension chain")
    return problems


def _spiral_hook_from_callouts(dims: Dict[str, Any], struct: Dict[str, Any]) -> None:
    """Carry a spiral end hook quoted only in the structure's callout evidence.

    The bridge reads ``cage_params`` (notes + ring verbatims). A read may quote
    the spiral note ("...; 135° SEISMIC HOOKS AT END OF SPIRAL") only in a
    ``rebar_callouts[].evidence_text`` / ``source_evidence[].text``; that is
    drawing text too, so the same UNRESOLVED ambiguity is added. Callout
    ``notes`` are the model's narrative and are not read.
    """
    from .param_solver_bridge import spiral_end_hook_ambiguity
    if str(dims.get("transverse_type") or "").lower() != "spiral":
        return
    if any(isinstance(a, dict) and a.get("field") == "spiral_end_hook" for a in dims.get("_ambiguities") or []):
        return
    texts: List[str] = []
    for c in struct.get("rebar_callouts") or []:
        if not isinstance(c, dict):
            continue
        texts.append(str(c.get("evidence_text") or ""))
        texts += [str(e.get("text") or "") for e in c.get("source_evidence") or [] if isinstance(e, dict)]
    hook = spiral_end_hook_ambiguity(texts)
    if hook:
        dims.setdefault("_ambiguities", []).append(hook)


def _apply_foundation(struct: Dict[str, Any], dims: Dict[str, Any], info: Dict[str, Any]) -> None:
    """Pile length / cage count from the job's foundation read (src/foundation_read.py).
    No-op without struct["foundation"] (VISTA_FOUNDATION_READ off, or no matching support)."""
    if isinstance(struct.get("foundation"), dict):
        from . import foundation_read
        saved_dims, saved_info = copy.deepcopy(dims), copy.deepcopy(info)
        try:
            foundation_read.apply_to_cage_dims(struct, dims, info)
        except Exception as exc:  # noqa: BLE001 — the cage runs as it would without the pile read
            logger.warning("parametric_dispatcher: pile read not applied to %r (%s)",
                           struct.get("structure_label"), exc)
            dims.clear(); dims.update(saved_dims)
            info.clear(); info.update(saved_info)
            struct["foundation"]["error"] = f"{type(exc).__name__}: {exc}"


def _spiral_turns_from_callouts(dims: Dict[str, Any], struct: Dict[str, Any]) -> None:
    """Printed spiral finishing turns quoted only in the structure's callout evidence.

    The bridge reads the turns from ``cage_params`` (notes + ring verbatims). Saved
    production reads of one drilled-pier family quote "1 1/2 TURNS TOP AND BOTTOM OF
    SPIRAL" in the spiral's ``rebar_callouts[].evidence_text`` every time, but the cage
    parameter reply sometimes leaves it out; the spiral then ran on the engine default.
    That evidence is drawing text, so it is a second source, read clause by clause: a
    clause counts when it states turns and names the spiral, or sits in a spiral callout
    and names no other bar. Callout ``notes`` are the model's narrative and are not read.

    One value across both sources is the drawing's value (OBSERVED). Different values are
    a conflict: the value is dropped and an UNRESOLVED ambiguity withholds the cut.
    """
    from .param_solver_bridge import _OTHER_BAR_RE, _SPIRAL_RE, _TURNS_RE, _turns_value
    if str(dims.get("transverse_type") or "").lower() != "spiral":
        return
    if any(isinstance(a, dict) and a.get("field") == "spiral_end_turns" for a in dims.get("_ambiguities") or []):
        return
    found: Dict[float, str] = {}
    for c in struct.get("rebar_callouts") or []:
        if not isinstance(c, dict):
            continue
        texts = [str(c.get("evidence_text") or "")]
        texts += [str(e.get("text") or "") for e in c.get("source_evidence") or [] if isinstance(e, dict)]
        for text in texts:
            spiral_text = bool(_SPIRAL_RE.search(text))
            for clause in re.split(r"[;\n]", text):
                if not (_SPIRAL_RE.search(clause) or (spiral_text and not _OTHER_BAR_RE.search(clause))):
                    continue
                for m in _TURNS_RE.finditer(clause):
                    v = _turns_value(m.group(1))
                    if v is not None and v > 0:
                        found.setdefault(v, clause.strip())
    if not found:
        return
    prov = dims.setdefault("_provenance", {})
    stated = dims.get("spiral_end_turns") if prov.get("spiral_end_turns") == "OBSERVED" else None
    values = set(found) | ({float(stated)} if stated is not None else set())
    if len(values) == 1:
        if stated is None:
            (v, clause), = found.items()
            dims["spiral_end_turns"] = v
            prov["spiral_end_turns"] = "OBSERVED"
            dims.setdefault("_evidence", {})["spiral_end_turns"] = clause
            # The value is the drawing's, so the estimate uses it. The cut is still withheld:
            # a cage reply that dropped this note may have dropped others (a sibling read lost
            # the printed 135° end hook too, and its spiral would have been released short).
            dims.setdefault("_ambiguities", []).append({
                "field": "spiral_end_turns", "class": "UNRESOLVED",
                "why": f'spiral finishing turns {v:g} each end read from the spiral callout ("{clause}"); the '
                       f"cage parameter read did not carry this note, so other spiral notes (end hooks) may be "
                       f"missing from it — cut withheld until a reviewer confirms the spiral notes"})
        return
    dims.pop("spiral_end_turns", None)
    prov.pop("spiral_end_turns", None)
    dims.setdefault("_ambiguities", []).append({
        "field": "spiral_end_turns", "class": "UNRESOLVED",
        "why": "the drawing states different spiral finishing turns: " + ", ".join(f"{t:g}" for t in sorted(values))})


def _cage_params_to_dims(cage_params: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[str], Dict[str, Any]]:
    """
    Main-Vision ``cage_params`` → (solver dims, plan code, extraction info).

    ``cage_params`` is ``{"archetype": "drilled_shaft_cage" | "rectangular_cage",
    **<an instance of that extraction schema>}``. It is validated against the
    existing schema and converted by the existing bridge
    (``params_to_solver_dims`` → ``_record_authority``), exactly as schema
    extraction output is — one contract, one resolver. Model-generated reviewer
    decisions are removed and flagged.
    """
    from .param_extract import detect_conflicts, validate_params_instance
    from .param_solver_bridge import params_to_solver_dims

    archetype = str(cage_params.get("archetype") or "")
    plan = _CAGE_ARCHETYPE_PLANS.get(archetype)
    info: Dict[str, Any] = {"archetype": archetype or None, "plan_hint": plan, "source": "main_vision",
                            "problems": [], "conflicts": [], "rejected_reviewer_keys": [],
                            "needs_review": False}
    if plan is None:
        info["problems"].append(f"cage_params.archetype {archetype!r} not in {sorted(_CAGE_ARCHETYPE_PLANS)}")
        info["needs_review"] = True
        return {}, None, info
    rejected: List[str] = []
    params = _strip_model_reviewer_keys(
        {k: v for k, v in cage_params.items() if k != "archetype"}, archetype, rejected)
    chained = _resolve_dimension_chains(params)
    info["rejected_reviewer_keys"] = rejected
    info["problems"] = ([f"{r}: reviewer decision in model output rejected" for r in rejected]
                        + validate_params_instance(archetype, params) + chained)
    info["conflicts"] = detect_conflicts(archetype, params)
    # What the extent reading measures (src/cage_dimension_referent.py), before any number is
    # taken from it: an embedment note is not a cage extent, several printed dimensions in
    # one reading are not one dimension, and neither may reach the engine as OBSERVED.
    from .cage_dimension_referent import SOLVER_KEYS, resolve_cage_extents
    arithmetic = _cage_unverified_dimensions(params, plan)
    referents, ref_unverified, ref_problems = resolve_cage_extents(
        archetype, params, already_unverified=any(k in SOLVER_KEYS.values() for k, _w in arithmetic))
    info["dimension_referents"] = referents
    info["problems"] += ref_problems
    dims = params_to_solver_dims(plan, params)
    renamed: Dict[str, str] = {}
    if archetype == "rectangular_cage":
        # An elevation-only pole base (one printed width, no section): a registered shop
        # rule builds it round. The same readings go to the circular contract, every row
        # carries the rule id, and no cut is released under an unconfirmed rule.
        from .shop_shape_rules import pole_base_round_rule, round_cage_dims
        shape_rule, _why_not = pole_base_round_rule(params)
        if shape_rule is not None:
            dims = round_cage_dims(params, dims, shape_rule)
            plan = "CAGE_DRILLED_PIER"
            renamed = {"section_width_in": "hole_diameter_ft", "cage_length_ft": "cage_depth_ft"}
            info["plan_hint"], info["shop_shape_rule"] = plan, dims["_shop_shape_rule"]
    info["blocking"] = _cage_input_problems(params, dims)
    info["problems"] += info["blocking"]
    info["unverified"] = [(renamed.get(k, k), w) for k, w in
                          _cage_unverified_dimensions(params, _CAGE_ARCHETYPE_PLANS[archetype]) + ref_unverified]
    for key, why in info["unverified"]:
        if key in dims:
            dims.setdefault("_provenance", {})[key] = "UNRESOLVED"
            dims.setdefault("_evidence", {})[key] = why
        info["problems"].append(why)
    info["needs_review"] = bool(info["problems"] or info["conflicts"])
    return dims, (plan if dims else None), info

# ---------------------------------------------------------------------------
# Vision coverage check
# ---------------------------------------------------------------------------

def _vision_coverage_count(struct: Dict[str, Any]) -> int:
    """
    Count how many Vision callouts already have both a valid bar size
    and a non-empty, non-AUTO bar mark.  If this is high, Vision already
    did a good job and we should not replace its output.
    """
    count = 0
    for callout in (struct.get("rebar_callouts") or []):
        size = str(callout.get("bar_size") or "").strip()
        marks = callout.get("bar_marks") or []
        mark = str(callout.get("bar_mark") or "").strip()
        has_mark = bool(
            (marks and str(marks[0]).strip().upper() not in ("", "AUTO"))
            or (mark and mark.upper() not in ("", "AUTO"))
        )
        if size and has_mark:
            count += 1
    return count


# ---------------------------------------------------------------------------
# Main dispatcher
# ---------------------------------------------------------------------------

def apply_parametric_solvers(
    extracted_data: Dict[str, Any],
    page_map: Optional[Dict[str, Any]] = None,
    param_extractor: Optional[Any] = None,
    reviewer_decisions: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Attempt to match each structure in extracted_data against a parametric
    standard-plan solver and inject/augment its rebar_callouts.

    Args:
        extracted_data: The merged Vision extraction dict (with "structures" list).
        page_map:       Optional page-level metadata dict (used for additional
                        label hints from cross-refs / page type).
        param_extractor: Optional callable(struct, archetype) -> the
                        param_extract.extract_parameters result dict (or None).
                        When the label suggests a known plan but the general
                        Vision pass produced no parseable dims, the dispatcher
                        uses this to run the dedicated schema extraction and
                        derive solver dims from its params. The dispatcher
                        itself stays LLM-free — the caller owns the model call.
        reviewer_decisions: Optional {structure_ref: {"accepted": {field: {value,
                        accepted_by, note}}, "verified_approvals": {field:
                        {approval_ref, verified_by}}}} from an authorized
                        reviewer (src/dimension_authority.py). The only way a
                        markup is accepted or a revision approval is verified.

    Returns:
        A (possibly mutated) copy of extracted_data with updated rebar_callouts
        on matched structures.  Unmatched structures are returned unchanged.
    """
    # Lazy import so the module loads even if solver modules have import errors.
    try:
        from .parametric_plans import match_standard_plan
    except ImportError as exc:
        logger.warning("parametric_dispatcher: cannot import parametric_plans: %s", exc)
        return extracted_data

    structures: List[Dict[str, Any]] = extracted_data.get("structures") or []
    if not structures:
        return extracted_data
    # Several views of ONE cage detail on this page (plan view + section) are
    # combined before solving, so complementary facts are not solved -- or
    # refused -- separately. Distinct details are never merged.
    structures = associate_cage_views(structures)

    # Build extra label hints from page_map (cross-refs, page type)
    page_label_hints: List[str] = []
    if page_map:
        page_label_hints.append(str(page_map.get("page_type") or ""))
        page_label_hints.extend(str(x) for x in (page_map.get("cross_refs") or []))

    out_structures: List[Dict[str, Any]] = []

    for struct in structures:
        struct = dict(struct)  # shallow copy so we don't mutate the original

        # ── Build label for matching ─────────────────────────────────────
        label_parts: List[str] = []
        for field in ("structure_label", "structure_ref", "element_type", "element_label"):
            v = struct.get(field)
            if v:
                label_parts.append(str(v))
        label_parts.extend(page_label_hints)
        structure_label = " ".join(label_parts).strip()

        if not structure_label:
            out_structures.append(struct)
            continue

        if struct.get("view_of"):
            # Another view of a cage solved on this page (associate_cage_views):
            # its facts were combined into that cage; nothing is solved twice.
            out_structures.append(struct)
            continue

        # ── Switchboard pads: recognised, never sent to a pad solver ───────
        # No registered solver represents their hooked double mat, and the
        # pad templates would replace the drawing's own callouts. Keep the
        # callouts as extracted and put the structure in front of the
        # estimator instead.
        # Phase 2 (2026-10-24): solved by the Classic Slab on Grade engine only
        # when the structured extraction confirms every input the hooked
        # double mat needs (switchboard_pad_gate); otherwise exactly as before.
        if is_switchboard_pad(struct) and _normalize_plan_code(
                str((_caltrans_params_of(struct) or {}).get("plan_code") or "")) in _SWBD_BLOCKED_PLANS:
            if not _solve_switchboard_pad(struct, param_extractor):
                _flag_switchboard_pad(struct)
            out_structures.append(struct)
            continue

        # ── Check for structured caltrans_params (highest priority) ─────────
        # When Claude outputs caltrans_params: {"plan_code": "D89A", "L_ft": 8, ...}
        # we use it directly — no dimension string parsing needed.
        caltrans_params = struct.get("caltrans_params")
        direct_plan_code: Optional[str] = None
        schema_review_reason = ""
        cage_plan: Optional[str] = None       # set when this structure is routed to a cage engine
        slab_withhold: Optional[str] = None   # slab/pad bridge: inputs cannot give a definitive barlist
        slab_withhold_plan: Optional[str] = None
        cage_blocking: List[str] = []
        cage_unverified: List[str] = []   # derived / edited dimensions: review notes, never blocking
        if isinstance(caltrans_params, dict) and caltrans_params.get("plan_code"):
            direct_plan_code = _normalize_plan_code(str(caltrans_params["plan_code"]))
            # Most params are numeric dimensions, but some templates take
            # non-numeric enum inputs (e.g. wingwall_type="A"). Keep anything
            # that won't coerce to float as-is rather than crashing the dispatch.
            solver_dims = {}
            for k, v in caltrans_params.items():
                if k == "plan_code" or v is None:
                    continue
                try:
                    solver_dims[k] = float(v)
                except (TypeError, ValueError):
                    solver_dims[k] = v
            _raw_code = str(caltrans_params["plan_code"]).upper().strip()
            _from_inlet_read = isinstance(struct.get("inlet_read"), dict) and bool(struct["inlet_read"].get("marks") is not None
                                                                                   and struct["inlet_read"].get("height"))
            if direct_plan_code == "VISTA_G_INLET" and not _from_inlet_read:
                # Only structures the inlet read made (src/inlet_read.inlet_structures) reach the
                # G Inlet engine. A general extraction naming "G1" is handled as it always was.
                direct_plan_code = _raw_code
            if not _from_inlet_read:
                # Trust labels come only from the inlet read; a general extraction cannot assert
                # that a height was verified.
                for _k in ("h_trust", "h_evidence", "structure_count", "count_trust", "count_evidence"):
                    solver_dims.pop(_k, None)
            if direct_plan_code == "VISTA_G_INLET" and "inlet_type" not in solver_dims and _raw_code in ("G1", "G3", "G5", "G6"):
                solver_dims["inlet_type"] = _raw_code      # the plan code IS the inlet type
            if direct_plan_code in _CAGE_ARCHETYPE_PLANS.values():
                cage_plan = direct_plan_code
            logger.info(
                "parametric_dispatcher: caltrans_params found for %r — "
                "plan_code=%s dims=%s",
                structure_label, direct_plan_code, solver_dims,
            )
            # Backfill structure-level dimensions from caltrans_params when
            # Vision left them empty. Why: rebar_calculator drops fixed_qty
            # rows for structures with no dimensions at all (sanity gate), and
            # the parametric path must be self-sufficient — its rows carry
            # explicit lengths, so an empty dims dict should not void them.
            existing_dims = struct.get("dimensions")
            if not (isinstance(existing_dims, dict) and any(v for v in existing_dims.values())):
                _DIM_NAME = {"l": "length", "w": "width", "h": "height",
                             "t": "thickness", "d": "diameter"}
                synth: Dict[str, Any] = {}
                for k, v in caltrans_params.items():
                    if k == "plan_code" or v is None:
                        continue
                    if k.endswith("_ft"):
                        base, unit = k[:-3], "ft"
                    elif k.endswith("_in"):
                        base, unit = k[:-3], "in"
                    else:
                        continue
                    b = base.lower()
                    # Normalize to the standard dimension names the calculator
                    # recognizes (length/width/height/...). Handles single-letter
                    # bases (l/w/h) AND descriptive ones (wall_length->length,
                    # wall_height->height) so fixed_qty rows aren't dropped by the
                    # "no usable structure dimension" gate.
                    if "length" in b or b == "l":
                        name = "length"
                    elif "width" in b or b == "w":
                        name = "width"
                    elif "height" in b or b == "h":
                        name = "height"
                    elif "thick" in b or b == "t":
                        name = "thickness"
                    elif "diam" in b or b == "d":
                        name = "diameter"
                    else:
                        name = _DIM_NAME.get(b) or b
                    synth[name] = f"{v}{unit}"
                if synth:
                    struct["dimensions"] = synth
        elif isinstance(struct.get("cage_params"), dict):
            # ── Main-Vision cage parameters (dimension authority) ─────────────
            # The main Vision pass emits cage facts as an instance of the same
            # cage extraction schema the schema fallback uses, so both feed the
            # same bridge → dimension_authority resolver. Without this, cage
            # dims were reduced to headwall keys (D_in/H_in/L_ft) and their
            # verbatim text and authority were dropped here.
            cage_params = struct["cage_params"]
            if not str(cage_params.get("structure_label") or "").strip():
                # The bridge scopes cover notes by the structure's components; a
                # cage read without its own label uses the structure's label.
                cage_params = {**cage_params, "structure_label": structure_label}
            if isinstance(struct.get("cage_views"), dict):
                # Numbered drawing notes ("Note 1: TIES SHALL HAVE ... 135 DEGREE HOOK")
                # printed on another view of this detail reach the tie readers.
                # Parsing copy only; no verbatim is rewritten.
                extra = _numbered_notes_from_views(struct["cage_views"], cage_params.get("notes") or [])
                if extra:
                    cage_params = {**cage_params, "notes": list(cage_params.get("notes") or []) + extra}
                    struct["cage_views"]["notes_from_views"] = extra
            solver_dims, direct_plan_code, cage_info = _cage_params_to_dims(cage_params)
            if isinstance(struct.get("cage_views"), dict):
                _apply_view_facts(struct, solver_dims, cage_info)
            _spiral_hook_from_callouts(solver_dims, struct)
            _spiral_turns_from_callouts(solver_dims, struct)
            _apply_foundation(struct, solver_dims, cage_info)
            struct["cage_params_extraction"] = cage_info
            cage_plan = direct_plan_code
            cage_blocking = list(cage_info.get("blocking") or [])
            cage_unverified = [why for _k, why in (cage_info.get("unverified") or [])]
            if cage_info["needs_review"]:
                struct["needs_review"] = True
                schema_review_reason = (
                    "cage params from main Vision with "
                    f"{len(cage_info['problems'])} problem(s)/"
                    f"{len(cage_info['conflicts'])} conflict(s) — verify"
                    + _problem_detail(cage_info["problems"], cage_info["conflicts"])
                )
        else:
            # ── Parse dimensions from string / dict ───────────────────────────
            raw_dims = struct.get("structure_dimensions") or struct.get("dimensions")
            solver_dims = _extract_solver_dims(raw_dims)

        # ── Schema param-extraction fallback ─────────────────────────────
        # The label suggests a known plan but Vision captured no usable dims:
        # run the dedicated archetype extraction (one focused call with a
        # validated schema) and derive solver dims from its params. This is
        # the path that lets the deterministic engine fire on structures the
        # general pass under-read — the core of the takeoff architecture.
        # Opt-in (VISTA_SLAB_PAD_PARAM_FALLBACK=1, default OFF until accuracy and
        # cost are measured): a slab/pad whose Vision dims parsed but which
        # carries no reinforcement inputs also gets the schema extraction —
        # one extra model call per such structure.
        if (param_extractor is not None and direct_plan_code is None and solver_dims
                and _slab_pad_fallback_wanted(structure_label, solver_dims)):
            logger.info("parametric_dispatcher: slab/pad fallback flag on — schema extraction for %r "
                        "(Vision dims %s carry no reinforcement)", structure_label, sorted(solver_dims))
            struct["slab_pad_fallback"] = {"reason": "vision dims without reinforcement inputs",
                                           "vision_dims": dict(solver_dims)}
            solver_dims = {}
        if not solver_dims and param_extractor is not None and direct_plan_code is None:
            try:
                from .parametric_plans import best_label_match
                from .param_solver_bridge import archetype_for_plan, params_to_solver_dims
                # 0.35 catches the "right structure type, dims missing" tier
                # (0.4) that solvers deliberately score below MID_CONF — see
                # best_label_match's docstring.
                hint = best_label_match(structure_label, min_confidence=0.35)
                archetype = archetype_for_plan(hint[0]) if hint else None
                if hint and archetype:
                    px = param_extractor(struct, archetype)
                    if px and (isinstance(px.get("params"), dict) or "resolved_params" in px):
                        solver_dims = params_to_solver_dims(
                            hint[0], px["params"], context={"labels": _structure_titles(struct)})
                        struct["param_extraction"] = {
                            "archetype": archetype,
                            "plan_hint": hint[0],
                            "problems": px.get("problems") or [],
                            "conflicts": px.get("conflicts") or [],
                            "needs_review": bool(px.get("needs_review")),
                        }
                        # Slab bridge (Classic Slab on Grade): record where each input
                        # came from (drawing / company default / unresolved) and carry
                        # its review items onto the struct and any engine rows.
                        bridge_review = solver_dims.pop("_review", None) if isinstance(solver_dims, dict) else None
                        if isinstance(solver_dims, dict) and solver_dims.get("_withhold"):
                            slab_withhold, slab_withhold_plan = solver_dims.pop("_withhold"), hint[0]
                        if hint[0] in _SLAB_PAD_PLANS and isinstance(solver_dims, dict):
                            struct["param_extraction"]["provenance"] = dict(solver_dims.get("_provenance") or {})
                            struct["param_extraction"]["evidence"] = dict(solver_dims.get("_evidence") or {})
                        if bridge_review:
                            struct["param_extraction"]["review"] = list(bridge_review)
                            struct["needs_review"] = True
                        if hint[0] in _CAGE_ARCHETYPE_PLANS.values() and isinstance(px.get("params"), dict):
                            cage_plan = hint[0]
                            if isinstance(solver_dims, dict):
                                _spiral_hook_from_callouts(solver_dims, struct)
                                _spiral_turns_from_callouts(solver_dims, struct)
                            cage_blocking = _cage_input_problems(px["params"], solver_dims)
                            if cage_blocking:
                                struct["param_extraction"]["problems"] += cage_blocking
                                struct["param_extraction"]["needs_review"] = True
                        if archetype == "rect_vault" and (
                            "resolved_params" in px or "schema_version" in px["params"]
                        ):
                            from .vault_handoff import resolve_vault
                            resolved = resolve_vault(px["params"])
                            struct["param_extraction"].update({
                                "resolved_params": resolved,
                                "problems": resolved["problems"],
                                "conflicts": resolved["conflicts"],
                                "needs_review": resolved["needs_review"],
                            })
                            if resolved["needs_review"] or px.get("needs_review"):
                                struct["needs_review"] = True
                                out_structures.append(struct)
                                continue
                            solver_dims = resolved["solver_inputs"]
                            direct_plan_code = hint[0]
                            struct["needs_review"] = True
                            schema_review_reason = (
                                "Rectangular vault draft template: conventions and "
                                "shop extras require detailer review"
                            )
                        if solver_dims:
                            logger.info(
                                "parametric_dispatcher: schema params (%s) recovered dims "
                                "%s for %r [plan hint=%s]",
                                archetype, solver_dims, structure_label, hint[0],
                            )
                            if px.get("needs_review"):
                                schema_review_reason = (
                                    "dims from schema param extraction with "
                                    f"{len(px.get('problems') or [])} problem(s)/"
                                    f"{len(px.get('conflicts') or [])} conflict(s) — verify"
                                    + _problem_detail(px.get("problems"), px.get("conflicts"))
                                )
                            if bridge_review:
                                schema_review_reason = "; ".join(
                                    r for r in [schema_review_reason, *bridge_review] if r)
            except Exception as exc:
                logger.warning(
                    "parametric_dispatcher: schema param fallback failed for %r "
                    "(non-fatal): %s", structure_label, exc,
                )

        if cage_plan and cage_blocking:
            _withhold_cage(struct, cage_plan, INPUT_BLOCKED,
                           "cage input checks failed: " + "; ".join(cage_blocking), cage_blocking + cage_unverified)
            out_structures.append(struct)
            continue

        if slab_withhold:
            # Slab/pad whose drawn geometry cannot give a definitive barlist
            # (e.g. turned-down edge without an established total depth): no
            # engine rows, and the model's callouts are withheld too so the
            # calculator cannot invent hook legs. One estimator review item.
            _withhold_cage(struct, slab_withhold_plan or "", INPUT_BLOCKED, slab_withhold,
                           list((struct.get("param_extraction") or {}).get("review") or []))
            out_structures.append(struct)
            continue

        if not solver_dims:
            logger.debug(
                "parametric_dispatcher: no parseable dims for %r — skipping",
                structure_label,
            )
            out_structures.append(struct)
            continue

        # ── Check Vision coverage first ───────────────────────────────────
        # NOTE: explicit caltrans_params is exempt from this skip. The prompt
        # deliberately asks Vision to ALSO extract callouts for cross-checking,
        # so good Vision coverage must not suppress the deterministic solver —
        # caltrans_params is the authoritative signal that a standard plan governs.
        vision_count = _vision_coverage_count(struct)
        if direct_plan_code is None and vision_count >= VISION_COVERAGE_THRESHOLD:
            logger.debug(
                "parametric_dispatcher: %r already has %d well-marked Vision callouts — skipping",
                structure_label, vision_count,
            )
            out_structures.append(struct)
            continue

        # ── Reviewer decisions (dimension authority) ──────────────────────
        # Acceptance of a markup and verification of a revision approval may
        # only come from the caller (an authorized reviewer via the app), keyed
        # by structure_ref — never from model output, which is stripped here.
        if isinstance(solver_dims, dict):
            from .dimension_authority import REVIEWER_KEYS, strip_reviewer_keys
            solver_dims = strip_reviewer_keys(solver_dims)
            dec = (reviewer_decisions or {}).get(str(struct.get("structure_ref") or ""))
            if dec:
                for key in REVIEWER_KEYS:
                    if dec.get(key.lstrip("_")):
                        solver_dims[key] = dict(dec[key.lstrip("_")])

        # ── Try parametric match ──────────────────────────────────────────
        # If caltrans_params provided plan_code, use solve_by_code directly
        # (skips label matching, always fires at confidence=1.0).
        try:
            if direct_plan_code:
                from .parametric_plans import solve_by_code
                result = solve_by_code(direct_plan_code, solver_dims)
            else:
                result = match_standard_plan(structure_label, solver_dims, min_confidence=MID_CONF)
        except Exception as exc:
            logger.warning(
                "parametric_dispatcher: solver raised for %r: %s",
                structure_label, exc,
            )
            result = None

        if result is None:
            logger.debug(
                "parametric_dispatcher: no solver match for %r (dims=%s)",
                structure_label, solver_dims,
            )
            if cage_plan:
                # The cage engine refused (a required dimension in authority
                # CONFLICT, or Classic's own input validation). Its exact reason
                # becomes a review item and the model's own callouts for this
                # cage are withheld: they must never stand in for engine rows.
                reason = _cage_refusal_reason(cage_plan, solver_dims)
                if reason is not None:
                    # A reading set aside as "not a cage extent" explains a missing extent.
                    not_extents = [r["why"] for r in (struct.get("cage_params_extraction") or {}).get(
                        "dimension_referents") or [] if r.get("status") == "withdrawn"]
                    _withhold_cage(struct, cage_plan, ENGINE_REFUSED, reason, not_extents)
            out_structures.append(struct)
            continue

        conf = result.confidence
        parametric_rows = result.bar_rows
        # Dims that came from the schema-extraction fallback with validation
        # problems keep their review flag all the way into the barlist — a
        # solver run on uncertain dims must be visibly uncertain.
        if schema_review_reason:
            parametric_rows = [
                _with_review_reason(row, schema_review_reason) for row in parametric_rows
            ]
        # Company-standard values are labelled and any disagreement with the
        # drawing's own callouts (same standard-plan family) is recorded on the
        # row; solver values are kept until the estimator resolves it.
        if any(isinstance(r, dict) and r.get("value_provenance") for r in parametric_rows):
            from .engine_provenance import check_rows_against_drawing
            _run_in = None
            if isinstance(solver_dims, dict):
                for _k, _mult in (("l_in", 1), ("L_in", 1), ("L_ft", 12)):
                    try:
                        if solver_dims.get(_k) is not None:
                            _run_in = float(solver_dims[_k]) * _mult
                            break
                    except (TypeError, ValueError):
                        continue
            parametric_rows = check_rows_against_drawing(parametric_rows, struct, _run_in)

        if conf >= HIGH_CONF:
            # High confidence: replace Vision callouts entirely
            logger.info(
                "parametric_dispatcher: HIGH conf=%.2f → replacing %d Vision callout(s) "
                "with %d parametric rows for %r [plan=%s]",
                conf,
                len(struct.get("rebar_callouts") or []),
                len(parametric_rows),
                structure_label,
                result.plan_code,
            )
            # Link each engine row to the drawing text that governs it (or
            # record that none does) BEFORE the Vision callouts are replaced.
            # Kept in its own key: the calculator never reads it.
            _evidence_sources = collect_drawing_evidence(struct)
            struct["rebar_callouts"] = attach_drawing_evidence([
                _stamp_parametric(row, result.plan_code, "parametric_replace")
                for row in parametric_rows
            ], _evidence_sources)
            struct["parametric_plan"] = result.plan_code
            struct["parametric_confidence"] = conf

        else:
            # Mid confidence: augment — add parametric rows that don't duplicate
            # Vision rows (match by bar_size + approximate quantity).
            existing = struct.get("rebar_callouts") or []
            added = _augment_without_duplicates(existing, parametric_rows, result.plan_code)
            if added:
                added = attach_drawing_evidence(added, collect_drawing_evidence(struct))
                struct["rebar_callouts"] = existing + added
                struct["parametric_plan_augment"] = result.plan_code
                logger.info(
                    "parametric_dispatcher: MID conf=%.2f → augmented %r with %d "
                    "parametric row(s) (plan=%s, existing=%d)",
                    conf,
                    structure_label,
                    len(added),
                    result.plan_code,
                    len(existing),
                )
            else:
                logger.debug(
                    "parametric_dispatcher: MID conf=%.2f → no new rows to add for %r",
                    conf, structure_label,
                )

        # A circular cage whose ring row was withheld (unreadable tie note) keeps
        # its other rows but is listed as not approval-ready. None for any other
        # result (only that withheld ring row carries the token), however matched.
        from .cage_engine import transverse_review_item
        _partial = transverse_review_item(struct, parametric_rows)
        if _partial is None:
            # A rectangular cage listed with open rows (height not established).
            from .rect_cage_engine import length_review_item
            _partial = length_review_item(struct, parametric_rows)
            if _partial is not None and schema_review_reason:
                # what the read itself flagged (e.g. "an embedment requirement, not the cage extent")
                _partial["problems"] = list(_partial.get("problems") or []) + [schema_review_reason]
        if _partial is not None:
            struct["needs_review"] = True
            struct["engine_refusal"] = _partial

        out_structures.append(struct)

    # Structures governed by a standard plan PRO cannot solve (unsupported plan,
    # a solver for another structure kind, or its inputs not read) and with no
    # drawn reinforcement: one explicit review item instead of silence.
    from .standard_plan_review import review_unsolved_standard_plan
    for struct in out_structures:
        if not isinstance(struct, dict):
            continue
        item = review_unsolved_standard_plan(struct, _PLAN_CODE_ALIASES)
        if item is not None:
            struct["needs_review"] = True
            struct["engine_refusal"] = item
            logger.info("parametric_dispatcher: %s for %r — %s", item["status"],
                        item.get("structure_label"), item["reason"])

    # A concrete structure that is drawn but carries no reinforcement at all on
    # the drawing -- no callout, no solver, no standard plan, no referenced
    # detail (e.g. the AT&T generator pad: plan outline only). It used to reach
    # structures.csv / review_queue.csv but nothing the PRO app reads, so the pad
    # simply vanished from the barlist. One explicit review item instead; no
    # reinforcement is generated or borrowed from a neighbouring structure.
    for struct in out_structures:
        if not isinstance(struct, dict):
            continue
        item = review_reinforcement_not_shown(struct)
        if item is not None:
            struct["needs_review"] = True
            struct["engine_refusal"] = item
            logger.info("parametric_dispatcher: %s for %r", item["status"], item.get("structure_label"))

    out = dict(extracted_data)
    out["structures"] = out_structures
    return out


# ---------------------------------------------------------------------------
# Cross-view association of one cage detail (2026-11-08)
# ---------------------------------------------------------------------------
# A pole-base sheet draws the same foundation twice: a PLAN VIEW ("NO.6 BARS
# 4 PLACES", "3\" (TYP)") and a section ("4-NO.6 BARS 66\" LONG", depth, ties).
# The vision pass may return them as separate structures, each with its own
# cage_params. Solved apart, the plan view refuses (no depth) and the section
# may refuse too (count only on the plan). They are the SAME structure only
# when the drawing says so: an identical detail reference (structure_ref /
# section_ref / governing_detail_ref) on the same page. Shared bar notes alone
# never associate two structures (two details can share "#3 TIES @ 12").
#
# The primary view is the one with the most required cage facts. The others
# are marked ``view_of`` = primary and are not solved. Their facts are combined
# at the solver-dims level in ``_apply_view_facts``: a missing primary fact is
# filled from a view (evidence records the view), a differing value becomes a
# competing candidate for the dimension-authority resolver (never overwritten),
# and nothing in any view's cage_params verbatim is changed.

_VIEW_FACT_KEYS = ("cage_depth_ft", "hole_diameter_ft", "vert_bar_size", "vert_count", "ring_bar_size",
                   "ring_spacing_in", "ring_schedule", "transverse_type", "top_clear_in", "bot_clear_in",
                   "cover_in", "spiral_end_turns", "section_width_in", "section_depth_in", "cage_length_ft",
                   "long_bar_size", "long_count", "tie_bar_size", "tie_spacing_in", "tie_ear_in")
_CAGE_REQUIRED_PARAMS = {"drilled_shaft_cage": ("cage_depth", "hole_diameter", "vertical_bars", "rings"),
                         "rectangular_cage": ("section_width", "section_depth", "cage_length", "longitudinal_bars", "ties")}


# A detail IDENTIFIER inside a reference string: "Detail B", "DET. B", "B",
# "1/S3.1", "5/S101", "Section A-A", "N16". A descriptive phrase ("Pole
# Foundation Section (detail title clipped)") names no identifier and so
# contributes no key: it can only be associated as a fragment by its facts.
_DETAIL_ID_RE = re.compile(
    r"\b(?:DET(?:AIL)?\.?|SECT(?:ION)?\.?)\s*([A-Z]{1,2}(?:-[A-Z]{1,2})?|\d{1,3}[A-Z]?)\b"
    r"|\b(\d{1,3}[A-Z]?\s*/\s*[A-Z]{1,3}-?\d+(?:\.\d+)*)\b", re.I)
_GENERIC_VIEW_RE = re.compile(r"^(PLAN|TOP|SIDE|SECTION|ELEVATION|TYPICAL|DETAIL)?(VIEW)?$")


def _detail_keys(struct: Dict[str, Any]) -> List[str]:
    """Normalised explicit detail identifiers of a structure (never its bar notes,
    never a descriptive phrase)."""
    from .engine_review import _norm
    keys: List[str] = []
    for f in ("structure_ref", "section_ref", "governing_detail_ref"):
        raw = str(struct.get(f) or "").strip()
        if not raw or raw.lower() in ("null", "none"):
            continue
        n = _norm(raw)
        if _GENERIC_VIEW_RE.match(n):
            continue
        ids = [_norm(m.group(1) or m.group(2)) for m in _DETAIL_ID_RE.finditer(raw)]
        if ids:
            keys += [f"DETAIL{i}" if len(i) <= 3 else i for i in ids]
        elif len(n) <= 12:                       # a short reference IS the identifier ("N16", "P1", "B")
            keys.append(f"DETAIL{n}" if len(n) <= 3 else n)
    return sorted(set(keys))


def _view_name(struct: Dict[str, Any]) -> str:
    cp = struct.get("cage_params") or {}
    for e in (cp.get("vertical_bars") or []) + (cp.get("rings") or []) + (cp.get("longitudinal_bars") or []) \
            + (cp.get("ties") or []):
        if isinstance(e, dict) and e.get("evidence_view"):
            return str(e["evidence_view"])
    return str(cp.get("structure_label") or struct.get("plan_view_ref") or struct.get("structure_label") or "view")


_NOT_STATED = ("INFERRED", "COMPANY_STANDARD")


def _parsed_facts(struct: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[str], Optional[str]]:
    """(parsed solver dims, the STATED subset, plan, refusal-or-None) for a cage
    structure. "not shown" placeholders and page-context quotes parse to
    nothing, so this scores what a view states, not which fields the reader
    filled. The stated subset drops what the bridge only inferred (a cover
    taken from a note, an engine default): inferences never decide whether two
    reads describe the same cage."""
    dims, plan, _info = _cage_params_to_dims(struct["cage_params"])
    prov = dims.get("_provenance") or {}
    facts = {k: v for k, v in dims.items() if not k.startswith("_") and v not in (None, "")}
    stated = {k: v for k, v in facts.items() if str(prov.get(k) or "OBSERVED") not in _NOT_STATED}
    refusal = _cage_refusal_reason(plan, dims) if plan else "no plan"
    return facts, stated, plan, refusal


def _fact_score(struct: Dict[str, Any]) -> Tuple[int, int]:
    _facts, stated, _plan, refusal = _parsed_facts(struct)
    return (1 if refusal is None else 0, len(stated))


def _same_facts(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """Every fact STATED in both agrees, and at least a bar size and one other fact
    are shared. Nothing is inferred from facts stated on one side only."""
    shared = [k for k in a if k in b]
    if not any(k.endswith("bar_size") for k in shared) or len(shared) < 2:
        return False
    return not any(_differs(a[k], b[k]) for k in shared)


# A structure that reads as a cage / pier / pole foundation by its own type or
# label (never by page text). Used only to let a callout-only read of an
# IDENTIFIED cage detail be recognised as a view of it.
_CAGE_KIND_RE = re.compile(r"\b(pier|caisson|drilled|cage|pole\s+(?:base|foundation)|light\s+standard|"
                           r"pedestal|column|shaft)\b", re.I)


def _is_callout_only_cage_view(struct: Dict[str, Any]) -> bool:
    """No cage_params, but bar callouts and a cage-like type or label."""
    if not isinstance(struct, dict) or isinstance(struct.get("cage_params"), dict) or struct.get("view_of"):
        return False
    if not any(isinstance(c, dict) and c.get("bar_size") for c in struct.get("rebar_callouts") or []):
        return False
    kind = f"{struct.get('element_type') or ''} {struct.get('structure_label') or ''}".replace("_", " ")
    return bool(_CAGE_KIND_RE.search(kind))


def _callout_families(struct: Dict[str, Any], include_callouts: bool = True) -> set:
    """(bar_size, count) pairs a read states: its cage_params vertical entries with
    a printed count, and (``include_callouts``) its model callouts with a quantity.
    Corroboration only; never the basis for identity. A cage_params read is
    judged by its structured facts alone (its free callouts may disagree)."""
    from .param_solver_bridge import _stated_count, normalize_bar_size
    out = set()
    cp = struct.get("cage_params") or {}
    for key in ("vertical_bars", "longitudinal_bars"):
        for e in cp.get(key) or []:
            if isinstance(e, dict) and e.get("bar_size"):
                # "NO.6" and "#6" are the same family in two notations.
                out.add((normalize_bar_size(e["bar_size"]) or str(e["bar_size"]).replace(" ", ""),
                         _stated_count(e)))
    for c in (struct.get("rebar_callouts") or []) if include_callouts else []:
        if isinstance(c, dict) and c.get("bar_size") and c.get("quantity") not in (None, ""):
            try:
                out.add((str(c["bar_size"]).replace(" ", ""), int(c["quantity"])))
            except (TypeError, ValueError):
                continue
    return {f for f in out if f[1]}


def _anchor_unowned_callout_views(out: List[Any], groups: List[List[int]], association: Dict[int, str]) -> None:
    """Rule 0b: callout-only reads that name a detail no cage_params read names join
    the page's single UNIDENTIFIED cage, so the detail identifier can come from either side.

    Production, PRO v23 (2026-11-08, upload 222435): the model put cage_params only on
    reads with no detail letter (the plan view, the section crop) and the letter "B" only
    on callout-only reads. Rule 0 needs a cage group that already names the detail, so the
    section refused alone and both "Detail B" callout reads shipped generic rows (4 #6 twice).

    All of these must hold, or nothing is joined:
      * every unowned callout-only read on the page shares one detail identifier;
      * no cage group on the page names any detail identifier;
      * exactly one cage group (one cage kind) is on the page;
      * every such read corroborates the cage: a (size, count) family the cage states in
        its structured facts, and no size the cage states with a different count.
    The callouts become view evidence (never rows), as with rule 0.
    """
    unowned = [i for i, s in enumerate(out) if i not in association and _is_callout_only_cage_view(s)
               and _detail_keys(s)]
    if not unowned or len(groups) != 1:
        return
    group = groups[0]
    if any(_detail_keys(out[m]) for m in group):
        return
    common = set.intersection(*[set(_detail_keys(out[i])) for i in unowned])
    if not common:
        return
    cage_fams = set().union(*[_callout_families(out[m], include_callouts=False) for m in group])
    cage_counts: Dict[str, set] = {}
    for size, count in cage_fams:
        cage_counts.setdefault(size, set()).add(count)
    for i in unowned:
        fams = _callout_families(out[i])
        if not (fams & cage_fams):
            return
        if any(size in cage_counts and count not in cage_counts[size] for size, count in fams):
            return
    for i in unowned:
        group.append(i)
        association[i] = "single_cage_unidentified_detail"


def prefetch_cage_params(extracted_data: Optional[Dict[str, Any]], page_map: Optional[Dict[str, Any]],
                         param_extractor: Optional[Any]) -> Dict[str, Any]:
    """Give a label-routed cage read its cage_params BEFORE the page's cage reads are collected.

    A structure with no ``cage_params`` whose label matches a cage plan gets one focused schema
    extraction inside ``apply_parametric_solvers`` (``params_drilled_shaft_cage`` ...) and was
    then solved on its own. Two such reads of one detail (a plan view and a section, both
    "Detail B") became two cages: duplicate bar families, and the view that lacked a fact
    another view printed released a cut the other view withheld (GPT-5.1, UCSB pole base r3,
    once "NO.6" stopped blocking the plan-view read).

    Here the SAME call, under the SAME conditions as the dispatcher's schema fallback, runs
    first and its params are attached as the read's ``cage_params``; the page-level cage pass
    then associates it with the page's other reads of the detail (src/page_cage_pass.py) and
    solves the cage once. Nothing is inferred: params are the extractor's, verbatim; a read
    the dispatcher would not have sent to the extractor is untouched."""
    out = dict(extracted_data or {})
    if param_extractor is None or not out.get("structures"):
        return out
    try:
        from .parametric_plans import best_label_match
        from .param_solver_bridge import archetype_for_plan
    except ImportError:
        return out
    hints: List[str] = []
    if page_map:
        hints.append(str(page_map.get("page_type") or ""))
        hints.extend(str(x) for x in (page_map.get("cross_refs") or []))
    cage_plans = set(_CAGE_ARCHETYPE_PLANS.values())
    structures = []
    for s in out["structures"]:
        if not isinstance(s, dict) or isinstance(s.get("cage_params"), dict) or s.get("view_of"):
            structures.append(s)
            continue
        parts = [str(s.get(f)) for f in ("structure_label", "structure_ref", "element_type", "element_label")
                 if s.get(f)] + hints
        label = " ".join(parts).strip()
        cp = s.get("caltrans_params")
        if not label or (isinstance(cp, dict) and cp.get("plan_code")) or is_switchboard_pad(s) \
                or _extract_solver_dims(s.get("structure_dimensions") or s.get("dimensions")):
            structures.append(s)
            continue
        hint = best_label_match(label, min_confidence=0.35)
        archetype = archetype_for_plan(hint[0]) if hint else None
        if not hint or hint[0] not in cage_plans or not archetype:
            structures.append(s)
            continue
        px = param_extractor(s, archetype)
        if not (px and isinstance(px.get("params"), dict)):
            structures.append(s)
            continue
        s = dict(s)
        s["cage_params"] = {**px["params"], "archetype": archetype}
        s["cage_params_source"] = {"from": "schema_param_extraction", "plan_hint": hint[0],
                                   "problems": px.get("problems") or [], "conflicts": px.get("conflicts") or []}
        structures.append(s)
    out["structures"] = structures
    return out

def associate_cage_views(structures: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Group same-page structures that are reads of the SAME cage detail.

    Association rules, in order (2026-11-08 production read: the model put
    cage_params on different passes than before, and a callout-only crop of
    "Detail B" shipped as a second structure beside three refused candidates):
      0. a callout-only read (no cage_params, cage-like type/label) that names
         the same detail identifier as a cage_params read is a VIEW of it: its
         model callouts become evidence, never a second structure's rows;
      1. an identical explicit detail identifier ("Detail B", "DET. B", "B",
         "Detail B - Plan View" -> DETAILB), e.g. a plan view and a section;
      1b. a cage_params read with NO identifier of its own joins the page's
         single identified cage detail of the same kind when (i) no other
         identified cage detail is on the page, (ii) none of its stated facts
         contradicts the detail's, and (iii) a bar family it states (size and
         count) is stated by the detail too. Identity comes from (i); (iii) is
         corroboration. Two identified details, or any contradiction, and it
         stays separate;
      2. a read that cannot be solved on its own (a cropped pass, a page pass
         that saw one view) with no detail reference of its own, whose every
         stated fact agrees with a solvable cage on the page: a *fragment* of
         that cage. One differing value, or two possible owners, and it stays
         separate. Such a read produced no bars anyway, so nothing is lost;
         what is gained is one review item fewer and its facts as evidence.
      1. an identical explicit detail reference (structure_ref / section_ref /
         governing_detail_ref), e.g. a plan view and a section both labelled
         "Detail B";
      2. a read that cannot be solved on its own (a cropped pass, a page pass
         that saw one view) with no detail reference of its own, whose every
         stated fact agrees with a solvable cage on the page: a *fragment* of
         that cage. One differing value, or two possible owners, and it stays
         separate. Such a read produced no bars anyway, so nothing is lost;
         what is gained is one review item fewer and its facts as evidence.
    Secondary views are marked ``view_of`` (the primary's structure_ref), their
    model callouts move to the primary's ``cage_views`` as evidence (so nothing
    unvetted reaches the calculator), and the primary carries ``cage_views``.
    Pure: inputs are copied, verbatims untouched, distinct details never merged.
    """
    out = [dict(s) if isinstance(s, dict) else s for s in structures]
    cage_idx = [i for i, s in enumerate(out) if isinstance(s, dict) and isinstance(s.get("cage_params"), dict)
                and not s.get("view_of")]
    groups: List[List[int]] = []
    for i in cage_idx:
        placed = False
        for g in groups:
            a = out[g[0]]
            same_arch = (a["cage_params"].get("archetype") == out[i]["cage_params"].get("archetype"))
            if same_arch and set(_detail_keys(a)) & set(_detail_keys(out[i])):
                g.append(i)
                placed = True
                break
        if not placed:
            groups.append([i])
    scores = {i: _fact_score(out[i]) for i in cage_idx}
    stated = {i: _parsed_facts(out[i])[1] for i in cage_idx}
    association: Dict[int, str] = {}
    # Rule 0: callout-only reads of an identified cage detail are views of it.
    callout_idx = [i for i, s in enumerate(out) if _is_callout_only_cage_view(s)]
    for i in callout_idx:
        keys = set(_detail_keys(out[i]))
        owner = [g for g in groups if keys and keys & {k for m in g for k in _detail_keys(out[m])}]
        if len(owner) == 1:
            owner[0].append(i)
            association[i] = "same_detail_reference_callouts_only"
    # Rule 1b: an unidentified read joins the page's single identified cage detail.
    def _arch(i):
        return (out[i].get("cage_params") or {}).get("archetype")
    identified = [g for g in groups if any(_detail_keys(out[m]) for m in g)]
    other_ids = {tuple(_detail_keys(out[i])) for i in range(len(out))
                 if _is_callout_only_cage_view(out[i]) and _detail_keys(out[i])
                 and not any(i in g for g in identified)}
    if len(identified) == 1 and not other_ids:
        target = identified[0]
        arch = next((_arch(m) for m in target if _arch(m)), None)
        tgt_stated: Dict[str, Any] = {}
        for m in target:
            if m in stated:
                tgt_stated.update({k: v for k, v in stated[m].items() if k not in tgt_stated})
        tgt_fams = set().union(*[_callout_families(out[m]) for m in target])
        for g in [g for g in groups if g is not target and len(g) == 1]:
            i = g[0]
            if _detail_keys(out[i]) or _arch(i) != arch:
                continue
            clash = [k for k in stated[i] if k in tgt_stated and _differs(stated[i][k], tgt_stated[k])]
            if clash or not (_callout_families(out[i], include_callouts=False) & tgt_fams):
                continue
            target.append(i)
            groups.remove(g)
            association[i] = "single_identified_detail"
    # Rule 1c (page-level pass only, src/page_cage_pass.py): the same cage read again by
    # another extraction pass of the page (a region pass and the whole-page recovery pass).
    # Two groups merge only when they come from different passes, their detail
    # identifiers do not conflict (one has none, or they overlap), they are the same
    # kind of cage, and every fact both state agrees with a bar size among them.
    def _passes(g):
        return {out[m].get("_page_cage_invocation") for m in g if out[m].get("_page_cage_invocation")}

    def _keys(g):
        return {k for m in g for k in _detail_keys(out[m])}

    def _gstated(g):
        merged: Dict[str, Any] = {}
        for m in g:
            if m in stated:
                merged.update({k: v for k, v in stated[m].items() if k not in merged})
        return merged

    merged_any = True
    while merged_any:
        merged_any = False
        for a in groups:
            for b in groups:
                if a is b or not _passes(a) or not _passes(b) or _passes(a) & _passes(b):
                    continue
                arch_a = {_arch(m) for m in a if _arch(m)}
                if arch_a != {_arch(m) for m in b if _arch(m)}:
                    continue
                ka, kb = _keys(a), _keys(b)
                if ka and kb and not (ka & kb):
                    continue
                if not _same_facts(_gstated(a), _gstated(b)):
                    continue
                for m in b:
                    association[m] = "same_cage_other_pass"
                a.extend(b)
                groups.remove(b)
                merged_any = True
                break
            if merged_any:
                break
    _anchor_unowned_callout_views(out, groups, association)
    for g in groups:
        if len(g) > 1:
            for i in g:
                association.setdefault(i, "same_detail_reference")
    # The primary is always a cage_params read: solvable alone first, then most stated facts.
    def _pick(g):
        cands = [i for i in g if i in scores]
        return max(cands, key=lambda i: (scores[i], -g.index(i)))
    primaries = {(g[0] if len(g) == 1 else _pick(g)): g for g in groups}
    # Rule 2: fragments. Only solvable primaries can own one; the fragment must
    # refuse alone and agree on every shared fact with exactly one owner.
    solvable = [p for p, s in scores.items() if p in primaries and s[0] == 1]
    for p, g in list(primaries.items()):
        if len(g) > 1 or p not in cage_idx or scores[p][0] == 1:
            continue
        # A fragment names no detail identifier of its own (or only the owner's).
        owners = [o for o in solvable if o != p
                  and out[o]["cage_params"].get("archetype") == out[p]["cage_params"].get("archetype")
                  and set(_detail_keys(out[p])) <= set(_detail_keys(out[o]))
                  and _same_facts(stated[p], stated[o])]
        if len(owners) == 1:
            primaries[owners[0]].append(p)
            del primaries[p]
            association[p] = "same_facts_fragment"
    for primary, g in primaries.items():
        if len(g) < 2:
            continue
        # The cage is named by the drawing's own detail identifier when the read
        # chosen as primary carries none ("Pole foundation detail (detail number
        # not visible in crop)" -> "Detail B"); the read's own ref is kept.
        as_read = out[primary].get("structure_ref")
        if not _detail_keys(out[primary]):
            refs = [str(out[i].get("structure_ref") or "") for i in g if _detail_keys(out[i])]
            named = [r for r in refs if r and _DETAIL_ID_RE.search(r)]
            short = [r for r in refs if r]
            name = (sorted(named, key=len) or sorted(short, key=len) or [""])[0]
            if name:
                out[primary]["structure_ref"] = name
        views = []
        for i in g:
            if i == primary:
                continue
            out[i]["view_of"] = out[primary].get("structure_ref") or out[primary].get("structure_label")
            out[i]["view_association"] = association.get(i, "same_detail_reference")
            views.append({"index": i, "view": _view_name(out[i]), "structure_label": out[i].get("structure_label"),
                          "structure_ref": out[i].get("structure_ref"), "association": out[i]["view_association"],
                          "cage_params": copy.deepcopy(out[i].get("cage_params")) if isinstance(out[i].get("cage_params"), dict) else None,
                          # the view's own model callouts: evidence, never barlist input
                          "model_callouts": copy.deepcopy(out[i].get("rebar_callouts") or [])})
            out[i]["rebar_callouts"] = []
        out[primary]["cage_views"] = {"primary_view": _view_name(out[primary]), "views": views,
                                      "primary_ref_as_read": as_read,
                                      "facts_from_views": {}, "conflicts": []}
        logger.info("parametric_dispatcher: %d view(s) of cage %r combined (%s)", len(views),
                    out[primary].get("structure_ref"), ", ".join(sorted({v["association"] for v in views})))
    return out


# (role, size key, count key, entries key): the bar groups whose identity is a family.
_TRANSVERSE_WORDS_RE = re.compile(r"\b(?:ties|tie\s+@|hoops?|stirrups?|rings?|spirals?)\b", re.I)
_VIEW_FAMILY_ROLES = (("verts", "vert_bar_size", "vert_count", "vertical_bars"),
                      ("longs", "long_bar_size", "long_count", "longitudinal_bars"),
                      # transverse: the count comes from spacing, so only the size identifies the family
                      ("rings", "ring_bar_size", None, "rings"),
                      ("ties", "tie_bar_size", None, "ties"))


def _view_family_conflicts(dims: Dict[str, Any], vdims: Dict[str, Any], view: Dict[str, Any], vname: str,
                           cv: Dict[str, Any]) -> None:
    """Two views of ONE cage that disagree about a vertical / longitudinal bar family.

    A view's family (its engine group and any further family the bridge found in it)
    that matches none of the primary's families -- same bar size, and the same count
    where both print one -- is a conflicting observation, not a candidate value:
      * the engine's own row for that role is withheld (the existing ``vertical_family``
        ambiguity -> ``family_not_modelled``), since it may carry the wrong size or count;
      * the view's family becomes its own withheld family row (``_dropped_families``)
        with that view's size, printed count (or open) and verbatim.
    Neither row is cut-ready and nothing is added up: which view governs is a person's
    call. A view that agrees, or that shows another of the cage's own families, is no
    conflict; wording does not matter, only size and count.
    """
    from .param_solver_bridge import FAMILY_AMBIGUITY_FIELDS, _family

    def fams(d: Dict[str, Any], role: str, size_key: str, count_key: Optional[str],
             main_text: str = "") -> List[Tuple[str, Any, str]]:
        out = []
        longitudinal = role in ("verts", "longs")
        # A "vertical" entry whose own words name transverse steel ("(3) #3 REBAR TIES ...")
        # was misfiled by the read; it is not a competing vertical family (same rule as the
        # bridge's _extra_bar_families).
        if d.get(size_key) and not (longitudinal and _TRANSVERSE_WORDS_RE.search(main_text)):
            out.append((str(d[size_key]), d.get(count_key) if count_key else None, ""))
        for f in d.get("_dropped_families") or []:
            if isinstance(f, dict) and f.get("role") == role and f.get("bar_size") and \
                    not (longitudinal and _TRANSVERSE_WORDS_RE.search(str(f.get("evidence") or ""))):
                out.append((str(f["bar_size"]), f.get("quantity"), str(f.get("evidence") or "")))
        return out

    def count(v: Any) -> Optional[int]:
        try:
            return None if v in (None, "") else int(float(v))
        except (TypeError, ValueError):
            return None

    def same(a: Tuple[str, Any, str], b: Tuple[str, Any, str]) -> bool:
        ca, cb = count(a[1]), count(b[1])
        return a[0] == b[0] and (ca is None or cb is None or ca == cb)

    for role, size_key, count_key, entries_key in _VIEW_FAMILY_ROLES:
        main_text = next((str(e.get("verbatim") or "") for e in (view["cage_params"].get(entries_key) or [])
                          if isinstance(e, dict)), "")
        theirs = fams(vdims, role, size_key, count_key, main_text)
        if not theirs:
            continue
        ours = fams(dims, role, size_key, count_key)
        if not ours:
            continue                       # the primary states no family: the view fills it (below)
        verbatim = _view_verbatim(view["cage_params"], size_key) or next(
            (str(e.get("verbatim") or "") for e in (view["cage_params"].get(entries_key) or [])
             if isinstance(e, dict)), "")
        primary = f"{cv.get('primary_view')} {ours[0][0]} x {ours[0][1] if ours[0][1] not in (None, '') else '?'}"
        for fam in theirs:
            if any(same(fam, o) for o in ours):
                continue
            text = fam[2] or verbatim
            why = (f"views of this detail disagree on the bar family: {primary} vs {vname} {fam[0]} x "
                   f"{fam[1] if fam[1] not in (None, '') else '?'} (\"{text}\"); which view governs is not "
                   f"established, so neither family is cut-ready and they are not added together")
            dims.setdefault("_dropped_families", []).append(
                _family(role, "bar", fam[0], count(fam[1]), f"{vname}: {text}", why))
            ours.append(fam)               # a third view repeating it is not a second conflict row
            if not any(a.get("affects") == [role] and "views of this detail disagree on the bar family"
                       in str(a.get("why")) for a in dims.get("_ambiguities") or []):
                dims.setdefault("_ambiguities", []).append(
                    {"field": FAMILY_AMBIGUITY_FIELDS[role], "class": "UNRESOLVED", "affects": [role], "why": why})
            cv.setdefault("family_conflicts", []).append(
                {"role": role, "view": vname, "primary": list(ours[0][:2]), "other": [fam[0], fam[1]],
                 "verbatim": text})


def _apply_view_facts(struct: Dict[str, Any], dims: Dict[str, Any], info: Dict[str, Any]) -> None:
    """Fill the primary's missing solver facts from its other views; record every
    borrowed fact's view, and every disagreement as a dimension-authority
    candidate (the resolver decides; a required conflict refuses, as always)."""
    cv = struct["cage_views"]
    for view in cv.get("views") or []:
        if not isinstance(view.get("cage_params"), dict):
            continue                      # a callout-only view: evidence, no structured facts
        vdims, _plan, vinfo = _cage_params_to_dims(view["cage_params"])
        vprov = vdims.get("_provenance") or {}
        vev = vdims.get("_evidence") or {}
        vname = view["view"]
        _view_family_conflicts(dims, vdims, view, vname, cv)
        for key in _VIEW_FACT_KEYS:
            if key not in vdims or vdims[key] in (None, ""):
                continue
            if key not in dims or dims[key] in (None, ""):
                # Bar-size facts cross views only when the sizes agree where both state one.
                if key in ("vert_count", "long_count"):
                    size_key = "vert_bar_size" if key == "vert_count" else "long_bar_size"
                    if dims.get(size_key) and vdims.get(size_key) and dims[size_key] != vdims[size_key]:
                        cv["conflicts"].append({"field": key, "view": vname,
                                                "why": f"{vname} names {vdims[size_key]}, the primary view {dims[size_key]}"})
                        continue
                dims[key] = vdims[key]
                dims.setdefault("_provenance", {})[key] = vprov.get(key, "OBSERVED")
                dims.setdefault("_evidence", {})[key] = f"{vname}: {vev.get(key) or _view_verbatim(view['cage_params'], key)}"
                cv["facts_from_views"][key] = {"view": vname, "value": vdims[key]}
            elif _differs(dims[key], vdims[key]) and str(vprov.get(key) or "") == "OBSERVED" \
                    and str((dims.get("_provenance") or {}).get(key) or "") in ("INFERRED", "COMPANY_STANDARD"):
                # The primary only inferred this (e.g. cover from a note); the other
                # view prints it. The printed value governs; the inference is kept.
                prev = dims[key]
                dims[key] = vdims[key]
                dims["_provenance"][key] = "OBSERVED"
                dims.setdefault("_evidence", {})[key] = (
                    f"{vname}: {_view_verbatim(view['cage_params'], key)} (replaces the primary view's inferred {prev})")
                cv["facts_from_views"][key] = {"view": vname, "value": vdims[key], "replaced_inferred": prev}
            elif _differs(dims[key], vdims[key]) and str(vprov.get(key) or "") in ("INFERRED", "COMPANY_STANDARD") \
                    and str((dims.get("_provenance") or {}).get(key) or "") == "OBSERVED":
                # The other view only INFERRED this (a note, a default); the primary
                # prints it. An inference is not a competing observation: the printed
                # value stands, the inference is recorded, nothing is withheld for it.
                cv.setdefault("ignored_inferred", []).append(
                    {"field": key, "view": vname, "value": vdims[key], "kept": dims[key],
                     "why": f"{vname} inferred {vdims[key]} ({vev.get(key) or 'from a note'}); the primary view prints {dims[key]}"})
            elif _differs(dims[key], vdims[key]):
                cand = {"value": vdims[key], "verbatim": _view_verbatim(view["cage_params"], key),
                        "authority": ((vdims.get("_authority") or {}).get(key) or {}).get("authority"),
                        "source_ref": f"{vname}: " + str(((vdims.get("_authority") or {}).get(key) or {}).get("source_ref") or "")}
                dims.setdefault("_candidates", {}).setdefault(key, []).append(cand)
                cv["conflicts"].append({"field": key, "view": vname, "primary": dims[key], "other": vdims[key]})
                # Two views of one detail disagree: whichever value the authority
                # resolver runs with, the dimension is not verified until a person
                # says which view governs, so the cuts built on it are withheld.
                dims.setdefault("_provenance", {})[key] = "UNRESOLVED"
                dims.setdefault("_evidence", {})[key] = (
                    f"views of this detail disagree: {cv.get('primary_view')} {dims[key]} vs {vname} {vdims[key]} "
                    f"(\"{cand['verbatim']}\")")
        for p in vinfo.get("problems") or []:
            info["problems"].append(f"{vname}: {p}")
    if cv["conflicts"]:
        info["needs_review"] = True
        info["problems"].append("views of this detail disagree: " + "; ".join(
            f"{c['field']} ({c['view']})" for c in cv["conflicts"]))


# A numbered drawing note as printed: "Note 1: ...", "1. TIES SHALL ...", "GEN. NOTE 3 - ...".
_NUMBERED_NOTE_RE = re.compile(r"^\s*(?:(?:gen(?:eral|\.)?\s+)?note\s*#?\s*\d{1,2}\s*[:.)-]|\d{1,2}\s*[.)]\s+[A-Z])", re.I)


def _numbered_notes_from_views(cage_views: Dict[str, Any], own: List[Any]) -> List[str]:
    """Numbered drawing notes quoted by other views of the same detail, not
    already in the primary's notes. Only notes that read as printed numbered
    notes; a view's free-text observations never travel."""
    seen = {re.sub(r"\s+", " ", str(n)).strip().upper() for n in own}
    out: List[str] = []
    for v in cage_views.get("views") or []:
        for n in ((v.get("cage_params") or {}).get("notes") or []):
            t = str(n or "")
            key = re.sub(r"\s+", " ", t).strip().upper()
            if _NUMBERED_NOTE_RE.match(t) and key not in seen:
                seen.add(key)
                out.append(t)
    return out


def _differs(a: Any, b: Any) -> bool:
    try:
        return abs(float(a) - float(b)) > 1e-6
    except (TypeError, ValueError):
        return str(a).strip().upper() != str(b).strip().upper()


_PARAM_OF_DIM = {"cage_depth_ft": "cage_depth", "hole_diameter_ft": "hole_diameter", "top_clear_in": "top_clear",
                 "bot_clear_in": "bottom_clear", "cover_in": "side_cover", "section_width_in": "section_width",
                 "section_depth_in": "section_depth", "cage_length_ft": "cage_length", "tie_ear_in": "tie_ear",
                 "vert_count": "vertical_bars", "vert_bar_size": "vertical_bars", "long_count": "longitudinal_bars",
                 "long_bar_size": "longitudinal_bars", "ring_bar_size": "rings", "ring_spacing_in": "rings",
                 "ring_schedule": "rings", "transverse_type": "rings", "tie_bar_size": "ties", "tie_spacing_in": "ties"}


def _view_verbatim(cage_params: Dict[str, Any], key: str) -> str:
    raw = cage_params.get(_PARAM_OF_DIM.get(key, key))
    if isinstance(raw, dict):
        return str(raw.get("verbatim") or "")
    if isinstance(raw, list):
        return " ; ".join(str(e.get("verbatim") or "") for e in raw if isinstance(e, dict))
    return str(raw or "")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

REINFORCEMENT_NOT_SHOWN = "REINFORCEMENT_NOT_SHOWN"

# Structure kinds that are reinforced concrete when they appear in a rebar takeoff.
# Matched on the structure's own type/label only, never on page text.
_RC_STRUCTURE_RE = re.compile(
    r"\b(PAD|SLAB|FOOTING|FOUNDATION|FTG|MAT|WALL|HEADWALL|WINGWALL|VAULT|BASIN|BOX|"
    r"PIER|CAISSON|PILE|CAGE|COLLAR|ENCASEMENT|BEAM|COLUMN|CURB|STEM|INLET)\b",
    re.IGNORECASE,
)


def review_reinforcement_not_shown(struct: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Review item for a drawn reinforced-concrete structure that got NO
    reinforcement from the drawing, or None.

    Fires only when the structure has no rebar callouts, no solver result, no
    other review item, no governing detail / section reference (those are the
    cross-page resolver's job), at least one drawn dimension, and a type or label
    that names a concrete structure. It never generates or copies reinforcement.

    ``withholds_bars`` is False: unlike a withheld cage, this item must not pull
    bars out of the barlist. If another pass did read reinforcement for the same
    structure, that is evidence it IS shown, and those rows stay.
    """
    if struct.get("rebar_callouts") or struct.get("engine_refusal") or struct.get("parametric_plan") \
            or struct.get("parametric_plan_augment") or struct.get("view_of"):
        return None
    if struct.get("governing_detail_ref") or struct.get("section_ref"):
        return None
    dims = {k: v for k, v in (struct.get("dimensions") or {}).items() if v not in (None, "", "null")}
    if not dims:
        return None
    label = struct.get("structure_label") or struct.get("element_label") or ""
    kind_text = f"{struct.get('element_type') or ''} {label}".replace("_", " ")
    if not _RC_STRUCTURE_RE.search(kind_text):
        return None
    dims_txt = ", ".join(f"{k} {v}" for k, v in dims.items())
    missing = [w for w, k in (("thickness", "thickness"),) if k not in dims]
    return {
        "plan_code": None,
        "status": REINFORCEMENT_NOT_SHOWN,
        "structure_ref": struct.get("structure_ref"),
        "structure_label": label,
        "element_type": struct.get("element_type"),
        "reason": (f"{label}: drawn ({dims_txt}) but no reinforcement is shown for it on this sheet"
                   + (f" and no {', '.join(missing)}" if missing else "")
                   + ". No reinforcement generated. Confirm the design basis: a general note, "
                     "another sheet, or the estimator's standard"),
        "problems": ["no rebar callout, schedule, standard plan or referenced detail for this structure"]
                    + [str(r) for r in ((struct.get("param_extraction") or {}).get("review") or [])],
        "extracted_params": {"dimensions": dims},
        "evidence": {f: struct.get(f) for f in ("evidence_text", "row_bbox", "bbox", "source_details")
                     if struct.get(f)},
        "withheld_callouts": [],
        "withholds_bars": False,
        "fabrication_rows": 0,
        "approval_ready": False,
    }

_SWBD_RE = re.compile(r"\bSWITCH\s?BOARD\b|\bSWBD\w*\b", re.IGNORECASE)

# Plans a switchboard pad must not be solved by: none of them represents a
# hooked double mat ("" = no explicit plan, i.e. label matching / schema
# fallback, which reach the same pad templates).
_SWBD_BLOCKED_PLANS = {"", "VISTA_EQUIPMENT_PAD", "VISTA_SLAB_ON_GRADE", "VISTA_FLAT_SLAB"}

SWITCHBOARD_PAD_REVIEW = (
    "Switchboard pad: no PRO solver for its hooked double mat. Bars are as read "
    "off the drawing; check both mats are listed, the bar ends turn down (U-bars), "
    "and whether standees are needed"
)


def _caltrans_params_of(struct: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    cp = struct.get("caltrans_params")
    return cp if isinstance(cp, dict) else None


def is_switchboard_pad(struct: Dict[str, Any]) -> bool:
    """True when the structure itself is named a switchboard pad (SWBD, SWBD2A,
    SWITCHBOARD). Only the structure's own fields count: a page-level cross-ref
    to a switchboard must not capture the other structures on that sheet."""
    text = " ".join(str(struct.get(f) or "") for f in
                    ("structure_label", "structure_ref", "element_type", "element_label"))
    return bool(_SWBD_RE.search(text.replace("_", " ")))


def _flag_switchboard_pad(struct: Dict[str, Any]) -> None:
    """Keep the extracted callouts (and their evidence) unchanged, flag each one
    and the structure for review with the reason the solver was not run.
    A structured extraction that did not pass the gate keeps its status
    (INPUT_UNRESOLVED), its blocking items and its evidence."""
    struct["needs_review"] = True
    prior = struct.get("switchboard_pad_review") or {}
    struct["switchboard_pad_review"] = {
        **prior,
        "status": prior.get("status") or "NO_SOLVER",
        "reason": SWITCHBOARD_PAD_REVIEW,
        "structure_ref": struct.get("structure_ref"),
        "structure_label": struct.get("structure_label") or struct.get("element_label"),
    }
    struct["rebar_callouts"] = [
        _with_review_reason(c, SWITCHBOARD_PAD_REVIEW) if isinstance(c, dict) else c
        for c in (struct.get("rebar_callouts") or [])
    ]
    logger.info("parametric_dispatcher: switchboard pad %r kept as extracted, flagged for review",
                struct.get("structure_label") or struct.get("structure_ref"))


# ---------------------------------------------------------------------------
# Switchboard pads, Phase 2: structured hooked double mats (2026-10-24)
# ---------------------------------------------------------------------------

SWITCHBOARD_PAD_PLAN = "VISTA_EQUIPMENT_PAD"     # runs the pinned Classic Slab on Grade engine

# Inputs that must come from the drawing (provenance OBSERVED) before a
# switchboard pad is solved. Nothing here may be a template or company default.
_SWBD_REQUIRED_OBSERVED = ("L_ft", "W_ft", "T_in", "bar_size", "spacing_in", "mats",
                           "cover_in", "mat_ends", "structure_family")

SWITCHBOARD_STANDEES_WITHHELD = (
    "Standees withheld: no standee rule is confirmed for switchboard pads yet "
    "(pending Dane). Add the estimator's standees by hand")


def switchboard_pad_gate(dims: Dict[str, Any]) -> List[str]:
    """Why the structured inputs are NOT enough to solve a switchboard pad
    ([] = every required input is confirmed from the drawing).

    Required, all OBSERVED: plan dims, one bar size + spacing each way, an
    explicit mat count (top + bottom double mat), the stated edge cover, each
    mat's drawn end treatment, the equipment double-mat pad family and, when
    any end is turned, the total edge depth or dimensioned legs. A withheld
    bridge result (unknown end treatment / depth) always blocks.
    """
    prov = dims.get("_provenance") or {}
    problems: List[str] = []
    if dims.get("_withhold"):
        problems.append(str(dims["_withhold"]))
    for key in _SWBD_REQUIRED_OBSERVED:
        if key not in dims and prov.get(key) == "OBSERVED":
            # Read from the drawing, but the bridge did not pass it on (e.g. a
            # clear-cover conflict stopped the slab template): say so plainly.
            problems.append(f"{key} not confirmed by the drawing (read, but withheld by the bridge: "
                            f"see bridge_review)")
        elif key not in dims or prov.get(key) != "OBSERVED":
            problems.append(f"{key} not confirmed by the drawing ({prov.get(key) or 'missing'})")
    if dims.get("mats") == "double" and prov.get("bottom_mat_ends") != "OBSERVED":
        problems.append(f"bottom_mat_ends not confirmed by the drawing ({prov.get('bottom_mat_ends') or 'missing'})")
    if dims.get("mats") not in (None, "double"):
        problems.append(f"mat configuration {dims.get('mats')!r}: switchboard pads are solved only as double mats")
    if dims.get("structure_family") not in (None, "equipment_double_mat_pad"):
        problems.append(f"structure_family {dims.get('structure_family')!r} is not the equipment double-mat pad")
    turned = [k for k in ("mat_ends", "bottom_mat_ends") if str(dims.get(k) or "").startswith("hook")]
    if turned:
        depth_ok = prov.get("hooked_edge_depth_in") == "OBSERVED" and dims.get("hooked_edge_depth_in")
        legs_ok = dims.get("hook_leg_provenance") == "DRAWING"
        if not (depth_ok or legs_ok):
            problems.append("turned mat ends without a confirmed total edge depth or dimensioned legs")
    return list(dict.fromkeys(problems))


def _switchboard_params(struct: Dict[str, Any], param_extractor: Optional[Any]) -> Optional[Dict[str, Any]]:
    """Structured equipment_pad params: the structure's own `pad_params` (same
    schema, main Vision) or one schema extraction through the caller's
    extractor. None when neither is available."""
    if isinstance(struct.get("pad_params"), dict):
        return struct["pad_params"]
    if param_extractor is None:
        return None
    try:
        px = param_extractor(struct, "equipment_pad")
    except Exception as exc:                        # non-fatal: falls back to the review flag
        logger.warning("parametric_dispatcher: switchboard pad schema extraction failed for %r: %s",
                       struct.get("structure_label"), exc)
        return None
    return px.get("params") if isinstance(px, dict) and isinstance(px.get("params"), dict) else None


def _solve_switchboard_pad(struct: Dict[str, Any], param_extractor: Optional[Any]) -> bool:
    """Solve a switchboard pad as a hooked double mat when, and only when, the
    structured extraction confirms every required input. Returns True when
    engine rows replaced the callouts; False leaves the callouts untouched
    (the caller flags the structure) with the blocking items recorded."""
    params = _switchboard_params(struct, param_extractor)
    if params is None:
        return False
    from .param_solver_bridge import params_to_solver_dims
    dims = params_to_solver_dims(SWITCHBOARD_PAD_PLAN, params, context={"labels": _structure_titles(struct)})
    review = list(dims.pop("_review", None) or [])
    problems = switchboard_pad_gate(dims)
    record = {
        "plan_code": SWITCHBOARD_PAD_PLAN,
        "provenance": dict(dims.get("_provenance") or {}),
        "evidence": dict(dims.get("_evidence") or {}),
        "bridge_review": review,
        "structured_params": params,
    }
    if problems:
        struct["switchboard_pad_review"] = {**record, "status": "INPUT_UNRESOLVED", "blocking": problems}
        return False
    dims.pop("_withhold", None)
    try:
        from .parametric_plans import solve_by_code
        result = solve_by_code(SWITCHBOARD_PAD_PLAN, dims)
    except Exception as exc:
        result = None
        problems = [f"engine refused: {exc}"]
    if result is None or not result.bar_rows:
        struct["switchboard_pad_review"] = {**record, "status": "ENGINE_REFUSED",
                                            "blocking": problems or ["engine produced no rows"]}
        return False
    # Each row carries the standees note so the barlist itself (not only the
    # structure) says it is incomplete until the estimator adds them. Plan or
    # section dims tagged as markup run as provisional values (the Slab engine
    # does not read authority), so the rows say that too.
    markup = sorted(f for f, m in (dims.get("_authority") or {}).items()
                    if isinstance(m, dict) and m.get("authority") == "MARKUP")
    reasons = [SWITCHBOARD_STANDEES_WITHHELD]
    if markup:
        reasons.append(f"Dims {', '.join(markup)} are markup, not design: provisional until "
                       f"a detailer accepts them")
    rows = []
    for r in result.bar_rows:
        row = _stamp_parametric(r, result.plan_code, "parametric_replace")
        for why in reasons:
            row = _with_review_reason(row, why)
        rows.append(row)
    struct["rebar_callouts"] = attach_drawing_evidence(rows, collect_drawing_evidence(struct))
    struct["parametric_plan"] = result.plan_code
    struct["parametric_confidence"] = result.confidence
    struct["needs_review"] = True                    # standees are not on this barlist
    struct["switchboard_pad_review"] = {**record, "status": "SOLVED", "standees": SWITCHBOARD_STANDEES_WITHHELD,
                                        **({"provisional_dims": markup} if markup else {})}
    logger.info("parametric_dispatcher: switchboard pad %r solved as a hooked double mat (%d rows)",
                struct.get("structure_label") or struct.get("structure_ref"), len(rows))
    return True


def _problem_detail(problems: Any, conflicts: Any) -> str:
    """': <problem>; <conflict>' — the explanation behind a problem count."""
    items = [str(x) for x in list(problems or []) + list(conflicts or []) if str(x).strip()]
    return (": " + "; ".join(items)) if items else ""


# Plans that run the Classic Slab on Grade engine through param_solver_bridge._slab_extras.
_SLAB_PAD_PLANS = ("VISTA_SLAB_ON_GRADE", "VISTA_EQUIPMENT_PAD")
SLAB_PAD_FALLBACK_ENV = "VISTA_SLAB_PAD_PARAM_FALLBACK"


def _slab_pad_fallback_enabled() -> bool:
    """Read at call time so the flag can be flipped per run. Default OFF."""
    import os
    return str(os.environ.get(SLAB_PAD_FALLBACK_ENV, "0")).strip().lower() in {"1", "true", "yes", "on"}


def _slab_pad_fallback_wanted(structure_label: str, solver_dims: Dict[str, Any]) -> bool:
    """True only when the flag is on, the label points at a slab/pad plan and
    the Vision-derived dims hold no reinforcement (no bar_size / spacing_in)."""
    if not _slab_pad_fallback_enabled():
        return False
    if any(k in solver_dims for k in ("bar_size", "spacing_in")):
        return False
    from .parametric_plans import best_label_match
    hint = best_label_match(structure_label, min_confidence=0.35)
    return bool(hint and hint[0] in _SLAB_PAD_PLANS)


def _structure_titles(struct: Dict[str, Any]) -> List[str]:
    """The Vision structure's own titles (label, ref, plan-view title) — the
    text the pad-type cues may come from. Never notes or source_details."""
    return [str(struct.get(k)) for k in ("structure_label", "structure_ref", "plan_view_ref")
            if str(struct.get(k) or "").strip()]


def _with_review_reason(row: Dict[str, Any], reason: str) -> Dict[str, Any]:
    """Flag `row` for review and append `reason` to ``needs_review_reason``.

    ``needs_review_reason`` is the key the calculator carries onto the record;
    the row's own reasons (e.g. Classic engine flags) are kept ahead of it.
    """
    prior = str(row.get("needs_review_reason") or "").strip()
    text = reason if not prior else (prior if reason in prior else f"{prior} | {reason}")
    return {**row, "needs_review": True, "needs_review_reason": text}


def _stamp_parametric(
    row: Dict[str, Any],
    plan_code: str,
    source_tag: str,
) -> Dict[str, Any]:
    """Return a copy of row with parametric provenance fields added."""
    r = dict(row)
    r.setdefault("source", source_tag)
    r["parametric_plan"] = plan_code
    r["confidence"] = r.get("confidence", 1.0)
    # Safety net for ALL solvers: a parametric row with an explicit quantity is
    # a counted row. If bar_type is missing, the downstream calculator defaults
    # to "grid" and recomputes quantity from spacing × structure dims, replacing
    # the solver's deterministic counts with directional grid expansions.
    try:
        if float(r.get("quantity") or 0) > 0:
            r.setdefault("bar_type", "fixed_qty")
    except (TypeError, ValueError):
        pass
    return r


def _augment_without_duplicates(
    existing: List[Dict[str, Any]],
    candidates: List[Dict[str, Any]],
    plan_code: str,
) -> List[Dict[str, Any]]:
    """
    Return the subset of `candidates` that are not already represented in
    `existing`.  Match is by (bar_size_num, quantity_bucket).

    Quantity bucket = round(qty / 2) * 2 to tolerate ±1 from rounding.
    """
    def _key(row: Dict[str, Any]) -> Tuple[str, int]:
        size = str(row.get("bar_size") or "").strip().upper()
        qty = int(row.get("quantity") or 0)
        return (size, round(qty / 2) * 2)

    existing_keys = {_key(r) for r in existing}
    added: List[Dict[str, Any]] = []
    for cand in candidates:
        if _key(cand) not in existing_keys:
            added.append(_stamp_parametric(cand, plan_code, "parametric_augment"))
    return added
