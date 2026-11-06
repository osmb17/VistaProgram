"""The Gauntlet gold-fixture contract, and a validator for locally produced gold.

`score.py` consumes a gold file field by field; nothing there declares the shape
it expects. This module is that declaration, plus `validate_gold()`, so a gold
file transcribed on a local machine (where the confidential drawing and
estimator barlist PDFs live) can be checked for compatibility BEFORE it is used
to score anything — and without this process ever seeing the PDFs.

The validator never fills a value in, never derives a quantity, and never
guesses a scoring level: a gold file that is missing a required fact is
REJECTED with the field named. Inventing gold is the one failure mode a gold
pipeline cannot recover from.

Two fields are added here beyond what `score.py` reads today, both purely
additive (score.py ignores unknown keys, so old gold stays valid and new gold
scores identically):

``provenance``  page-level traceability for a PAIRED drawing + estimator
                barlist: which drawing page the bars are drawn on, which
                barlist page/row the estimator wrote them on.
``origin``      whether the family is a drawing fact or steel the estimator
                added (``ESTIMATOR_ALLOWANCE``). An allowance quantity is NOT
                a drawing-extraction target, so the validator refuses to let
                one be marked SCORABLE for qty — the mechanism `score.py`
                already uses to keep a field out of the primary score.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

# ── the contract ──────────────────────────────────────────────────────────────

SCHEMA = "gauntlet.gold.v2"

#: Gold-file top level. `case_id` must equal the manifest case_id.
TOP_REQUIRED = ("case_id", "quality", "source", "families")
TOP_OPTIONAL = ("schema", "transcribed", "reconciliation", "input_note", "note",
                "drawing_source", "barlist_source", "pairing")

#: One expected reinforcement row/group. `score.py` pairs a Vista row to one of
#: these and emits a verdict per dimension.
FAMILY_REQUIRED = ("family_id", "label", "size", "qty", "shape", "row_scoring", "scoring", "evidence")
FAMILY_OPTIONAL = ("mark", "length", "legs", "spacing", "mat", "direction",
                   "provenance", "origin", "allowance", "shape_accept")

#: The ten scored dimensions, in `score.py` order (`DIMENSIONS`).
DIMENSIONS = ("family", "mark", "size", "qty", "spacing", "mat", "direction", "shape", "legs", "length")

#: Per-field scoring levels. Only SCORABLE enters the primary score; the rest
#: are reported and never scored (manifest.json `rules.primary_score_note`).
SCORING_LEVELS = ("SCORABLE", "OBSERVED_ONLY", "NOT_ON_INPUT", "COMPANY_CONVENTION",
                  "PROVISIONAL", "NOT_SCORABLE", "GOLD_REVIEW", "GOLD_REVIEW_REQUIRED")
#: Whether the family enters the primary score at all. `score.py` compares
#: `row_scoring == "SCORABLE"`, so anything else excludes it; NOT_ON_INPUT is
#: how the corpus marks steel that is on the estimator sheet but not drawn
#: (G09 "bury bars").
ROW_SCORING_LEVELS = ("SCORABLE", "OBSERVED_ONLY", "NOT_ON_INPUT")

#: Gold quality, highest first (manifest.json `rules.gold_quality_levels`).
QUALITY_LEVELS = ("A_RECONCILED", "A_ENGINE_TRUTH", "B_RULES_CONFIRMED", "C_PROVISIONAL",
                  "D_DRAFT", "P_PENDING", "GOLD_REVIEW")
#: Qualities `score.py` will actually score (`load_gold` skips the others).
SCORED_QUALITIES = ("A_RECONCILED", "A_ENGINE_TRUTH", "B_RULES_CONFIRMED", "C_PROVISIONAL")

#: Shape and length validity are NOT redefined here: a gold shape is valid iff
#: `score.canon_shape` maps it into the scorer's own vocabulary, and a gold
#: length iff `common.parse_len` reads it. Duplicating either list is how a
#: validator drifts away from the thing it validates.
def _canon_shapes() -> Tuple[str, ...]:
    from .score import _SHAPE
    return tuple(sorted(set(_SHAPE.values())))

#: Where a family's steel comes from. Only DRAWING is a pure extraction target.
ORIGINS = ("DRAWING", "ESTIMATOR_ALLOWANCE", "DRAWING_PLUS_ALLOWANCE")

#: Page-level provenance keys. `drawing_page` / `barlist_page` are 1-based PDF
#: page numbers in the paired source files named at the top level.
PROVENANCE_KEYS = ("drawing_page", "drawing_ref", "barlist_page", "barlist_row", "note")

_FAMILY_ID = re.compile(r"^F\d{2,3}$")
_SIZE = re.compile(r"^#(?:[3-9]|1[0-8])$")
_LEG = re.compile(r"^[A-GJKORa-gjkor]$")


# ── validation ────────────────────────────────────────────────────────────────

def _len_ok(v: Any) -> bool:
    """Readable by `common.parse_len` (feet-inches, mixed or unicode fractions)."""
    if v is None or v == "":
        return True
    from .common import parse_len
    return parse_len(v) is not None


def _shape_ok(v: Any) -> bool:
    """Canonicalizes into the scorer's vocabulary, so it can actually pair."""
    from .score import canon_shape
    return canon_shape(v) in _canon_shapes()


def validate_family(f: Any, idx: int, seen_ids: set) -> List[str]:
    """Problems with one family entry. Empty list = compatible with score.py."""
    p: List[str] = []
    where = f"families[{idx}]"
    if not isinstance(f, dict):
        return [f"{where} is not an object"]
    fid = f.get("family_id")
    where = f"{fid or where}"
    for k in FAMILY_REQUIRED:
        if k not in f:
            p.append(f"{where}: missing required field {k!r}")
    if fid is not None and not _FAMILY_ID.match(str(fid)):
        p.append(f"{where}: family_id must look like F01 / F002, got {fid!r}")
    if fid in seen_ids:
        p.append(f"{where}: duplicate family_id")
    seen_ids.add(fid)

    for k in f:
        if k not in FAMILY_REQUIRED + FAMILY_OPTIONAL:
            p.append(f"{where}: unknown field {k!r} (score.py would ignore it silently)")

    if "size" in f and not _SIZE.match(str(f["size"]).strip()):
        p.append(f"{where}: size must be #3..#18, got {f['size']!r}")
    qty = f.get("qty")
    if "qty" in f and (isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0):
        p.append(f"{where}: qty must be a positive integer (the estimator's count), got {qty!r}")
    if not _len_ok(f.get("length")):
        p.append(f"{where}: length {f['length']!r} is not readable by common.parse_len "
                 f"(use feet-inches text like \"5-6\", \"9-0 1/2\", or null)")
    if "shape" in f and not _shape_ok(f.get("shape")):
        p.append(f"{where}: shape {f['shape']!r} does not canonicalize into the scorer's "
                 f"vocabulary ({', '.join(_canon_shapes())}) — it could never pair with a "
                 f"Vista row. Use a token score.canon_shape knows (Str/U/L/C/Rng/SPI/Rect/Standee).")
    legs = f.get("legs")
    if legs is not None:
        if not isinstance(legs, dict):
            p.append(f"{where}: legs must be an object of leg letter -> feet-inches text")
        else:
            for k, v in legs.items():
                if not _LEG.match(str(k)):
                    p.append(f"{where}: legs key {k!r} is not a leg letter (A-G, J, K, O, R)")
                if not _len_ok(v):
                    p.append(f"{where}: legs[{k}] = {v!r} is not readable by common.parse_len")
    sp = f.get("spacing")
    if sp is not None and (isinstance(sp, bool) or not isinstance(sp, (int, float))):
        p.append(f"{where}: spacing must be a number in INCHES or null, got {sp!r}")
    if f.get("row_scoring") not in (None, *ROW_SCORING_LEVELS):
        p.append(f"{where}: row_scoring must be one of {ROW_SCORING_LEVELS}")

    sc = f.get("scoring")
    if "scoring" in f:
        if not isinstance(sc, dict):
            p.append(f"{where}: scoring must be an object of dimension -> level")
            sc = {}
        else:
            # A family in the primary score must say something about every
            # dimension; one that is excluded anyway may carry a sparse map
            # (a missing dimension is simply not SCORABLE).
            if f.get("row_scoring", "SCORABLE") == "SCORABLE":
                for d in DIMENSIONS:
                    if d not in sc:
                        p.append(f"{where}: scoring is missing dimension {d!r} "
                                 f"(say NOT_ON_INPUT rather than leaving it out)")
            for k, v in sc.items():
                if k not in DIMENSIONS:
                    p.append(f"{where}: scoring has unknown dimension {k!r}")
                elif v not in SCORING_LEVELS:
                    p.append(f"{where}: scoring[{k}] = {v!r} is not one of {', '.join(SCORING_LEVELS)}")
    sc = sc if isinstance(sc, dict) else {}

    # A field cannot be scored if the gold has no value for it.
    for d, val in (("length", f.get("length")), ("mark", f.get("mark")), ("spacing", f.get("spacing"))):
        if sc.get(d) == "SCORABLE" and val in (None, ""):
            p.append(f"{where}: scoring[{d}] is SCORABLE but the gold has no {d} value")
    if sc.get("legs") == "SCORABLE" and not (isinstance(legs, dict) and legs):
        p.append(f"{where}: scoring[legs] is SCORABLE but the gold lists no legs")

    origin = f.get("origin")
    if origin is not None and origin not in ORIGINS:
        p.append(f"{where}: origin {origin!r} is not one of {', '.join(ORIGINS)}")
    allowance = f.get("allowance")
    if allowance is not None:
        if not isinstance(allowance, dict):
            p.append(f"{where}: allowance must be an object {{bars, why}}")
        else:
            bars = allowance.get("bars")
            if isinstance(bars, bool) or not isinstance(bars, int) or bars <= 0:
                p.append(f"{where}: allowance.bars must be a positive integer, got {bars!r}")
            if not str(allowance.get("why") or "").strip():
                p.append(f"{where}: allowance.why must say why the estimator added these bars")
    if origin in ("ESTIMATOR_ALLOWANCE", "DRAWING_PLUS_ALLOWANCE") and not allowance:
        p.append(f"{where}: origin {origin} requires an allowance {{bars, why}}")
    if allowance and origin not in ("ESTIMATOR_ALLOWANCE", "DRAWING_PLUS_ALLOWANCE"):
        p.append(f"{where}: allowance is set but origin is {origin!r}")
    # The point of the split: an allowance count is not a drawing-extraction
    # target, so it must not enter the primary score as a qty miss.
    if origin in ("ESTIMATOR_ALLOWANCE", "DRAWING_PLUS_ALLOWANCE") and sc.get("qty") == "SCORABLE":
        p.append(f"{where}: origin {origin} but scoring[qty] is SCORABLE — an estimator "
                 f"allowance is not a drawing quantity; use OBSERVED_ONLY")
    if origin == "ESTIMATOR_ALLOWANCE" and f.get("row_scoring", "SCORABLE") == "SCORABLE":
        p.append(f"{where}: a pure ESTIMATOR_ALLOWANCE family must have "
                 f"row_scoring OBSERVED_ONLY — the drawing does not show it")

    prov = f.get("provenance")
    if prov is not None:
        if not isinstance(prov, dict):
            p.append(f"{where}: provenance must be an object")
        else:
            for k, v in prov.items():
                if k not in PROVENANCE_KEYS:
                    p.append(f"{where}: provenance has unknown key {k!r} "
                             f"(allowed: {', '.join(PROVENANCE_KEYS)})")
                if k.endswith("_page") and (isinstance(v, bool) or not isinstance(v, int) or v < 1):
                    p.append(f"{where}: provenance[{k}] must be a 1-based page number, got {v!r}")
    if not str(f.get("evidence") or "").strip():
        p.append(f"{where}: evidence must quote what on the sheet establishes this family")
    return p


def validate_gold(gold: Any, *, case_id: Optional[str] = None,
                  require_provenance: bool = False) -> Tuple[bool, List[str]]:
    """``(ok, problems)`` for one gold fixture.

    ``case_id``             when given, must equal ``gold["case_id"]``.
    ``require_provenance``  demand page-level provenance on every family — used
                            for a paired drawing + estimator-barlist case,
                            where the pages are knowable and traceability is
                            the whole point.
    """
    problems: List[str] = []
    if not isinstance(gold, dict):
        return False, ["gold is not a JSON object"]
    for k in TOP_REQUIRED:
        if k not in gold:
            problems.append(f"missing required top-level field {k!r}")
    for k in gold:
        if k not in TOP_REQUIRED + TOP_OPTIONAL:
            problems.append(f"unknown top-level field {k!r}")
    if case_id and gold.get("case_id") != case_id:
        problems.append(f"case_id {gold.get('case_id')!r} != manifest case_id {case_id!r}")
    q = gold.get("quality")
    if "quality" in gold and q not in QUALITY_LEVELS:
        problems.append(f"quality {q!r} is not one of {', '.join(QUALITY_LEVELS)}")
    if not str(gold.get("source") or "").strip():
        problems.append("source must name the sheet the gold was transcribed from")

    fams = gold.get("families")
    if not isinstance(fams, list) or not fams:
        problems.append("families must be a non-empty list")
        return False, problems
    seen: set = set()
    for i, f in enumerate(fams):
        problems.extend(validate_family(f, i, seen))
        if require_provenance and isinstance(f, dict):
            prov = f.get("provenance") or {}
            for k in ("drawing_page", "barlist_page"):
                if not isinstance(prov.get(k), int):
                    problems.append(f"{f.get('family_id') or f'families[{i}]'}: "
                                    f"provenance.{k} is required for a paired case")
    if q in SCORED_QUALITIES and not any(
            isinstance(f, dict) and (f.get("scoring") or {}).get("qty") == "SCORABLE"
            or isinstance(f, dict) and (f.get("scoring") or {}).get("size") == "SCORABLE"
            for f in fams):
        problems.append(f"quality {q} would be scored but no family has a SCORABLE size or qty — "
                        f"the case would contribute nothing to the primary score")
    return (not problems), problems


def summarize(gold: Dict[str, Any]) -> Dict[str, Any]:
    """Counts for a handoff report. No drawing content, safe to print or log."""
    fams = [f for f in gold.get("families") or [] if isinstance(f, dict)]
    by_origin: Dict[str, int] = {}
    for f in fams:
        by_origin[str(f.get("origin") or "UNSET")] = by_origin.get(str(f.get("origin") or "UNSET"), 0) + 1
    scorable = {d: sum(1 for f in fams if (f.get("scoring") or {}).get(d) == "SCORABLE") for d in DIMENSIONS}
    drawing_qty = sum(int(f.get("qty") or 0) for f in fams if f.get("origin") in (None, "DRAWING"))
    allow_qty = sum(int((f.get("allowance") or {}).get("bars") or 0) for f in fams)
    return {"case_id": gold.get("case_id"), "quality": gold.get("quality"),
            "families": len(fams), "by_origin": by_origin, "scorable_fields": scorable,
            "drawing_bar_count": drawing_qty, "estimator_allowance_bars": allow_qty,
            "drawing_pages": sorted({(f.get("provenance") or {}).get("drawing_page")
                                     for f in fams if (f.get("provenance") or {}).get("drawing_page")}),
            "barlist_pages": sorted({(f.get("provenance") or {}).get("barlist_page")
                                     for f in fams if (f.get("provenance") or {}).get("barlist_page")})}
