"""
Dimension authority — who set a dimension, and whether it may govern fabrication.

Three independent concepts (never merged):

  provenance   OBSERVED | INFERRED | COMPANY_STANDARD | UNRESOLVED   (how we know it; existing)
  authority    DESIGN | MARKUP | APPROVED_REVISION | UNKNOWN          (who set it)
  resolution   RESOLVED | CONFLICT | UNRESOLVED                       (can one value govern?)

Rules (a value "governs" when it may drive fabrication without review):
  * DESIGN governs. Two different DESIGN values -> CONFLICT.
  * APPROVED_REVISION governs only when its approval is VERIFIED: the cited
    approval_ref matches an entry in _verified_approvals (supplied by an
    authorized reviewer through the application, never by drawing
    extraction). A model-extracted approval_ref is a claim, not verification:
    provisional, like a markup. Approval is never inferred from handwriting,
    colour, a cloud or recency.
  * MARKUP never overrides DESIGN. With no governing source a single markup
    value is kept as a PROVISIONAL candidate (resolution UNRESOLVED) until a
    detailer explicitly accepts it.
  * Different candidate values with nothing governing -> CONFLICT; no value is
    chosen and every candidate is preserved.
  * UNKNOWN (legacy inputs with no authority metadata) keeps working as before
    but is never promoted: the result reports approval_ready = False.

Inputs, all optional and backward compatible, carried in solver dims:
  _authority  {field: {"authority", "source_ref", "approval_ref", "verbatim"}}   the dims value's source
  _candidates {field: [{"value", "authority", "source_ref", "approval_ref", "verbatim"}, ...]}  competing values
  _accepted   {field: {"value", "accepted_by", "note"}}   explicit detailer acceptance of one candidate
  _verified_approvals {field: {"approval_ref", "verified_by"}}   reviewer-verified revision approvals

_accepted and _verified_approvals are reviewer decisions. The dispatcher strips
them from anything a model produced and injects them only from the caller's
reviewer_decisions argument.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

DESIGN = "DESIGN"
MARKUP = "MARKUP"
APPROVED_REVISION = "APPROVED_REVISION"
UNKNOWN = "UNKNOWN"
AUTHORITIES = (DESIGN, MARKUP, APPROVED_REVISION, UNKNOWN)

RESOLVED = "RESOLVED"
CONFLICT = "CONFLICT"
UNRESOLVED = "UNRESOLVED"


def _num(v: Any) -> Any:
    try:
        return round(float(v), 4)
    except (TypeError, ValueError):
        return v


def _candidate(value: Any, meta: Optional[Dict[str, Any]], origin: str,
               verified: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    meta = dict(meta or {})
    auth = str(meta.get("authority") or UNKNOWN).upper()
    if auth not in AUTHORITIES:
        auth = UNKNOWN
    c = {"value": value, "verbatim": meta.get("verbatim"), "authority": auth,
         "source_ref": meta.get("source_ref"), "approval_ref": meta.get("approval_ref") or None,
         "origin": origin}
    c["approval_verified"] = bool(
        auth == APPROVED_REVISION and c["approval_ref"] and verified and verified.get("verified_by")
        and str(verified.get("approval_ref") or "").strip() == str(c["approval_ref"]).strip())
    if auth == APPROVED_REVISION and not c["approval_ref"]:
        c["note"] = "revision claimed without a cited approval; treated as provisional"
    elif auth == APPROVED_REVISION and not c["approval_verified"]:
        c["note"] = (f"approval '{c['approval_ref']}' is cited but not verified by an authorized "
                     f"reviewer; treated as provisional")
    elif c["approval_verified"]:
        c["verified_by"] = verified.get("verified_by")
    return c


def _distinct(cands: Sequence[Dict[str, Any]]) -> List[Any]:
    out: List[Any] = []
    for c in cands:
        if _num(c["value"]) not in [_num(v) for v in out]:
            out.append(c["value"])
    return out


_INCLUDES_RE = None


def _related_overall(field: str, cands: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Candidates that are a DIFFERENT, larger measurement rather than a competing
    reading of `field`: the candidate's own evidence states that it includes a
    named offset, and its value equals the primary (dims) value plus exactly that
    offset. E.g. cage depth 10'-0" (base plate to bottom) with a candidate 11'-0"
    whose source says "overall ... includes 1'-0" to base plate".

    Nothing is computed into a design value here: the arithmetic only VERIFIES the
    relationship the drawing evidence states. Any mismatch, an unparsable offset,
    or an "includes" note on the primary instead of the candidate leaves the
    candidate competing (CONFLICT stays CONFLICT). The candidate is kept, marked.
    """
    import re
    global _INCLUDES_RE
    if _INCLUDES_RE is None:
        _INCLUDES_RE = re.compile(r"(?:\binclud(?:es|ing|ed)|\bincl\.?)\s+(?:an?\s+|the\s+)?"
                                  r"(\d+\s*'\s*-?\s*\d+(?:\s*\d+/\d+)?\s*\"?|\d+(?:\.\d+)?\s*(?:\"|'|in\b|ft\b))", re.I)
    primary = next((c for c in cands if c.get("origin") == "dims"), None)
    if primary is None or not isinstance(_num(primary["value"]), float):
        return []
    from src.param_extract import normalize_dim
    unit = 12.0 if field.endswith("_ft") else 1.0
    related = []
    for c in cands:
        if c is primary or c.get("origin") != "candidate" or not isinstance(_num(c["value"]), float):
            continue
        text = " ".join(str(c.get(k) or "") for k in ("source_ref", "verbatim"))
        if _primary_states_overall(primary, c, unit):
            related.append(c)
            continue
        for m in _INCLUDES_RE.finditer(text):
            off_in = normalize_dim(m.group(1))
            if not off_in or off_in <= 0:
                continue
            if abs(float(c["value"]) - (float(primary["value"]) + off_in / unit)) <= 0.1 / unit:   # within 0.1"
                c["relation"] = "OVERALL_INCLUDES_STATED_OFFSET"
                c["note"] = (f"different measurement, not a competing value: its own evidence says it "
                             f"includes {m.group(1).strip()}; {c['value']} = {primary['value']} + "
                             f"{round(off_in / unit, 4)}")
                related.append(c)
                break
    return related


def _primary_states_overall(primary: Dict[str, Any], c: Dict[str, Any], unit: float) -> bool:
    """The primary reading's own note names the candidate as the overall it belongs to:
    "overall 16'-0\" incl. 1'-0\" recess" on a 15'-0\" reading, candidate 16'-0\". Both numbers
    are printed in the note and must add up (within 0.1"); otherwise nothing is related."""
    import re
    from src.param_extract import normalize_dim
    dim = r"(\d+\s*'\s*-?\s*\d+(?:\s*\d+/\d+)?\s*\"?|\d+(?:\.\d+)?\s*(?:\"|'|in\b|ft\b))"
    pat = re.compile(rf"\boverall\s+{dim}\s*,?\s*(?:includ(?:es|ing|ed)|incl\.?)\s+(?:an?\s+|the\s+)?{dim}", re.I)
    text = " ".join(str(primary.get(k) or "") for k in ("source_ref", "verbatim"))
    for m in pat.finditer(text):
        overall_in, off_in = normalize_dim(m.group(1)), normalize_dim(m.group(2))
        if not overall_in or not off_in:
            continue
        p_in, c_in = float(primary["value"]) * unit, float(c["value"]) * unit
        if abs(overall_in - c_in) <= 0.1 and abs(p_in + off_in - c_in) <= 0.1:
            c["relation"] = "OVERALL_INCLUDES_STATED_OFFSET"
            c["note"] = (f"different measurement, not a competing value: the reading's own note says "
                         f"overall {m.group(1).strip()} includes {m.group(2).strip()}")
            return True
    return False


def resolve_field(field: str, cands: List[Dict[str, Any]],
                  accepted: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Decide what (if anything) governs `field` from its candidates."""
    all_cands = cands
    related = _related_overall(field, cands)
    cands = [c for c in cands if c not in related]
    res = _resolve(field, cands, accepted)
    res["candidates"] = all_cands                    # every observation kept, related ones marked
    if related:
        res["related"] = [{k: c.get(k) for k in ("value", "verbatim", "authority", "source_ref", "relation", "note")}
                          for c in related]
        res["why"] = (res["why"] + "; " if res["why"] else "") + "kept as a separate measurement: " + \
            "; ".join(f"{c['verbatim'] or c['value']} ({c['note']})" for c in related)
    return res


def _resolve(field: str, cands: List[Dict[str, Any]],
             accepted: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    res: Dict[str, Any] = {"field": field, "candidates": cands, "value": None, "authority": UNKNOWN,
                           "source_ref": None, "approval_ref": None, "verbatim": None,
                           "resolution": UNRESOLVED, "governing": False, "provisional": False,
                           "accepted_by": None, "why": ""}

    def _take(c, resolution, governing, provisional, why):
        res.update(value=c["value"], authority=c["authority"], source_ref=c["source_ref"],
                   approval_ref=c["approval_ref"], verbatim=c["verbatim"], resolution=resolution,
                   governing=governing, provisional=provisional, why=why)
        return res

    approved = [c for c in cands if c["authority"] == APPROVED_REVISION and c.get("approval_verified")]
    design = [c for c in cands if c["authority"] == DESIGN]
    for tier, label in ((approved, "verified approved revision"), (design, "design dimension")):
        if not tier:
            continue
        vals = _distinct(tier)
        if len(vals) > 1:
            res.update(resolution=CONFLICT, why=f"{len(vals)} different {label} values: {vals}")
            return res
        others = [c for c in cands if c not in tier and _num(c["value"]) != _num(vals[0])]
        why = f"{label} governs" + (f"; differing candidates kept for review: "
                                     f"{[(c['authority'], c['value']) for c in others]}" if others else "")
        return _take(tier[0], RESOLVED, True, False, why)

    # Nothing governing: markups, unapproved revisions, unknown-authority values.
    vals = _distinct(cands)
    if accepted is not None:
        hit = next((c for c in cands if _num(c["value"]) == _num(accepted.get("value"))), None)
        if hit is not None and accepted.get("accepted_by"):
            r = _take(hit, RESOLVED, True, False,
                      f"{hit['authority']} value accepted by {accepted['accepted_by']}"
                      + (f" ({accepted['note']})" if accepted.get("note") else ""))
            r["accepted_by"] = accepted["accepted_by"]
            return r
    if len(vals) > 1:
        res.update(resolution=CONFLICT,
                   why=f"competing values with no governing source: "
                       f"{[(c['authority'], c['value'], c['source_ref']) for c in cands]}")
        return res
    if not cands:
        return res
    if all(c["authority"] == UNKNOWN for c in cands):
        # Legacy input: runs as before, never promoted to design authority.
        return _take(cands[0], RESOLVED, True, False, "authority not recorded (legacy input)")
    c = next(c for c in cands if c["authority"] != UNKNOWN)
    return _take(c, UNRESOLVED, False, True,
                 f"{c['authority'].lower().replace('_', ' ')} value is evidence, not approval; "
                 f"provisional until a detailer accepts it")


def apply_authority(dims: Dict[str, Any], fields: Sequence[str],
                    required: Sequence[str]) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]]]:
    """
    Resolve every dimension field in `fields`. Returns (dims, report):
    dims carries the value to run with (governing or provisional) and loses
    CONFLICT values; report maps field -> resolution. A CONFLICT on a required
    field raises ValueError listing every candidate (nothing is chosen).
    """
    dims = dict(dims)
    meta = dict(dims.pop("_authority", None) or {})
    extra = dict(dims.pop("_candidates", None) or {})
    accepted = dict(dims.pop("_accepted", None) or {})
    verified = dict(dims.pop("_verified_approvals", None) or {})
    report: Dict[str, Dict[str, Any]] = {}
    for f in fields:
        cands: List[Dict[str, Any]] = []
        if dims.get(f) not in (None, ""):
            cands.append(_candidate(dims[f], meta.get(f), "dims", verified.get(f)))
        for c in extra.get(f) or []:
            if isinstance(c, dict) and c.get("value") not in (None, ""):
                cands.append(_candidate(c["value"], c, "candidate", verified.get(f)))
        if not cands:
            continue
        r = resolve_field(f, cands, accepted.get(f))
        report[f] = r
        if r["resolution"] == CONFLICT:
            dims.pop(f, None)
            if f in required:
                raise ValueError(f"dimension authority: {f} is in CONFLICT ({r['why']}); "
                                 f"no value chosen")
        else:
            dims[f] = r["value"]
    return dims, report


def summarize(report: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    blocking = [f for f, r in report.items() if r["resolution"] != RESOLVED]
    unknown = [f for f, r in report.items() if r["resolution"] == RESOLVED and r["authority"] == UNKNOWN]
    return {"approval_ready": not blocking and not unknown, "blocking": blocking, "unknown_authority": unknown,
            "fields": {f: {**{k: r[k] for k in ("value", "authority", "resolution", "source_ref", "approval_ref",
                                                "provisional", "accepted_by", "why")},
                           **({"related": r["related"]} if r.get("related") else {})}
                       for f, r in report.items()}}


def provenance_extras(r: Dict[str, Any]) -> Dict[str, Any]:
    """Keys added to a contract provenance entry for a dimension field."""
    return {"authority": r["authority"], "resolution": r["resolution"], "source_ref": r["source_ref"],
            "approval_ref": r["approval_ref"], "verbatim": r["verbatim"], "provisional": r["provisional"],
            "accepted_by": r["accepted_by"],
            "candidates": [{k: c.get(k) for k in ("value", "authority", "source_ref", "approval_ref",
                                                  "approval_verified", "verbatim", "note", "relation")}
                           for c in r["candidates"]]}


REVIEWER_KEYS = ("_accepted", "_verified_approvals")


def strip_reviewer_keys(d: Dict[str, Any]) -> Dict[str, Any]:
    """Remove reviewer-decision keys from model-produced data (they grant governance)."""
    return {k: v for k, v in d.items() if k not in REVIEWER_KEYS}
