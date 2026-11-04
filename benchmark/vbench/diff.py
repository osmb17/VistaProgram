"""Row pairing + field diff between expected (estimator) and Vista rows.

Pairing: same bar size, then the closest main length (greedy; pilot barlists are
small). Marks are separate numbering systems and are reported, never used to pair.

Every compared field carries:
  result      MATCH / WRONG_* / LENGTH_ROUNDING / MARK_DIFFERS / NOT_COMPARABLE
  scoring     SCORABLE | OBSERVED_ONLY  (from the expected row's `scoring` map)
  provenance  DRAWING | ESTIMATOR_CONVENTION | COMPANY_RULE | INFERENCE | UNSUPPORTED | CONFLICT | REVIEW_REQUIRED
  criticality FABRICATION_CRITICAL | NONCRITICAL | BORDERLINE
"""
from __future__ import annotations

from vbench.normalize import parse_len

ROUND_TOL_IN = 1.0
CRITICAL_FIELDS = {"size", "qty", "length", "shape", "legs"}


def _lengths(p):
    """Candidate comparable lengths of a predicted row: the cut length, and for a
    bent bar also its main (B) segment, which is what estimator sheets print."""
    out = [p["length_in"] or 0]
    b = parse_len((p.get("legs") or {}).get("b"))
    if b is not None and _shape_key(p["shape"]) in ("u", "l"):
        out.append(b)
    d = parse_len((p.get("legs") or {}).get("d"))
    if d is not None and _shape_key(p["shape"]) == "standee":
        out.append(d)
    return out


def pair_rows(expected, predicted):
    pool = list(range(len(predicted)))
    pairs = []
    for i, e in enumerate(expected):
        cands = [j for j in pool if predicted[j]["size"] == e["size"]]
        if not cands:
            pairs.append((i, None))
            continue
        j = min(cands, key=lambda j: (min(abs(x - (e["length_in"] or 0)) for x in _lengths(predicted[j])),
                                      _shape_key(predicted[j]["shape"], predicted[j].get("legs"))
                                      != _shape_key(e["shape"], e.get("legs")),
                                      abs(predicted[j]["qty"] - e["qty"])))
        pool.remove(j)
        pairs.append((i, j))
    return pairs, pool


def _shape_key(s, legs=None):
    """Canonical shape. 'Hooked' is a transcription label: on the estimator sheets
    it is drawn as a main segment with 90-degree legs, i.e. U (2 legs) or L (1)."""
    s = (s or "").lower()
    if s in ("", "str", "straight"):
        return "str"
    if s in ("standee", "s"):
        return "standee"       # Type 27 S-standee (engine "S"; estimator sheets write "Standee")
    if s == "j_hook":
        # provisional single 180-degree J-hook vertical (see normalize.classic_shape):
        # the single-hook class. Bare "hook" is NOT mapped - upstream overloads it.
        return "l"
    if s == "hooked" and legs is not None:
        n = len([k for k in legs if k != "b"])
        return {2: "u", 1: "l"}.get(n, s)
    return s


def _legs_in(legs):
    return sorted(round(parse_len(v), 2) for v in (legs or {}).values() if parse_len(v) is not None)


def compare(e, p):
    out = {"size": "MATCH" if e["size"] == p["size"] else "WRONG_SIZE",
           "qty": "MATCH" if e["qty"] == p["qty"] else "WRONG_QTY"}
    el, pl = e["length_in"], p["length_in"]
    main = parse_len((p.get("legs") or {}).get("b"))
    if e.get("legs") and main is not None and _shape_key(p["shape"]) in ("u", "l"):
        # estimator prints the main segment over the sketch; the cut length is reported, not scored
        pl = main
    if _shape_key(p["shape"]) == "rect" and _shape_key(e["shape"]) == "rect" and e.get("legs") \
            and parse_len(e.get("cut_length")) is None:
        # estimator tie sketches print the SIDES (the transcribed "length" is a side), not a cut
        # length: the tie is compared on its sides (+ ears) below; cut length only if supplied
        el = pl = None
    elif _shape_key(p["shape"]) == "rect" and parse_len(e.get("cut_length")) is not None:
        el = parse_len(e.get("cut_length"))
    top = parse_len((p.get("legs") or {}).get("d"))
    if _shape_key(p["shape"]) == "standee" and _shape_key(e["shape"]) == "standee" and top is not None:
        # estimator sheets print the standee top over the sketch; legs/feet are compared below
        pl = top
    if el is None or pl is None:
        out["length"] = "NOT_COMPARABLE"
    elif abs(el - pl) < 1e-6:
        out["length"] = "MATCH"
    elif 0 < el - pl < ROUND_TOL_IN:
        out["length"] = "LENGTH_ROUNDING"
    else:
        out["length"] = "WRONG_LENGTH"
    out["shape"] = ("MATCH" if _shape_key(e["shape"], e.get("legs")) == _shape_key(p["shape"], p.get("legs"))
                    else "WRONG_SHAPE")
    if e.get("legs"):
        # expected legs list includes the main (B) leg when printed; compare the hook/return legs only
        exp_hooks = _legs_in({k: v for k, v in e["legs"].items() if k != "b"})
        pred_hooks = _legs_in({k: v for k, v in (p.get("legs") or {}).items() if k not in ("b", "d")})
        if _shape_key(p["shape"]) == "rect" and _shape_key(e["shape"]) == "rect":
            # closed tie: every side on the sketch vs the engine's A, B, A, B, plus any hook ears
            # (engine stock = 2(A+B) + 2 ears), so an eared tie never matches a plain one
            exp_hooks = _legs_in(e["legs"])
            pl_ = p.get("legs") or {}
            A, B = parse_len(pl_.get("a")), parse_len(pl_.get("b"))
            sides = [x for x in (A, B, A, B) if x is not None]
            ear = ((p.get("length_in") or 0) - 2 * ((A or 0) + (B or 0))) / 2 if A is not None and B is not None else 0
            if ear > 0.01:
                sides += [ear, ear]
            pred_hooks = sorted(round(x, 2) for x in sides)
        if _shape_key(p["shape"]) == "standee" and _shape_key(e["shape"]) == "standee":
            # sheet letters are positional (a, c = legs; d, e = feet); engine is Type 27
            # (B, F feet; C, E legs; D top): compare legs + feet as a multiset, top excluded
            exp_hooks = _legs_in(e["legs"])
            pred_hooks = _legs_in({k: v for k, v in (p.get("legs") or {}).items() if k != "d"})
        out["legs"] = "MATCH" if exp_hooks == pred_hooks else "WRONG_LEGS"
    out["mark"] = "MATCH" if not e["mark"] or e["mark"] == p["mark"] else "MARK_DIFFERS"
    return out


def _criticality(field, result):
    if result in ("MATCH", "NOT_COMPARABLE"):
        return None
    if field == "mark":
        return "NONCRITICAL"
    if result == "LENGTH_ROUNDING":
        return "BORDERLINE"      # <1" short of the estimator's whole-inch length; tolerance not set
    return "FABRICATION_CRITICAL" if field in CRITICAL_FIELDS else "NONCRITICAL"


def diff(expected, predicted):
    pairs, extras = pair_rows(expected, predicted)
    rows = []
    for i, j in pairs:
        e = expected[i]
        if j is None:
            rows.append({"expected": i, "predicted": None, "status": "MISSING", "fields": {}, "meta": {},
                         "row_scoring": e.get("row_scoring", "SCORABLE")})
            continue
        f = compare(e, predicted[j])
        meta = {k: {"scoring": (e.get("scoring") or {}).get(k, e.get("row_scoring", "SCORABLE")),
                    "provenance": (e.get("provenance") or {}).get(k, ""),
                    "criticality": _criticality(k, v)} for k, v in f.items()}
        rows.append({"expected": i, "predicted": j, "fields": f, "meta": meta,
                     "row_scoring": e.get("row_scoring", "SCORABLE"), "status": row_status(f, meta)})
    for j in extras:
        rows.append({"expected": None, "predicted": j, "status": "EXTRA", "fields": {}, "meta": {},
                     "row_scoring": "SCORABLE"})
    return rows


def row_status(fields, meta):
    bad = {k for k, v in fields.items() if v not in ("MATCH", "NOT_COMPARABLE")}
    if not bad:
        return "ACCEPTED"
    scor = {k for k in bad if meta[k]["scoring"] == "SCORABLE"}
    if any(meta[k]["criticality"] == "FABRICATION_CRITICAL" for k in scor):
        return "FABRICATION_CRITICAL"
    if scor:
        return "MINOR"
    return "OBSERVED_DIFF"       # differs only on fields whose gold is not yet scorable
