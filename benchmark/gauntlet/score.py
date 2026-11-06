"""Family-level scoring of a Vista run against Gauntlet gold, with stage attribution.

A FAMILY is one expected reinforcement row/group (e.g. "810 #8 @12 top transverse").
For each family:
  found?            paired with a final Vista row (size must match; mark/mat/direction/
                    length steer pairing; one-to-one)
  field verdicts    MATCH / WRONG / NOT_COMPARABLE per field; only fields the gold marks
                    SCORABLE enter the primary score
  stage evidence    the closest Vision callout, engine capture (if any), calculator row
                    and final row
  failure class     UNDERSTANDING  - Vision never had the family / misread drawing facts
                    ENGINEERING    - Vision facts right, computed qty/length/shape wrong
                    PRESERVATION   - right upstream, damaged/dropped downstream
Unpaired final rows are HALLUCINATED / extra (reported, never hidden).

Length policy: cut lengths MATCH within 1.0 in (fabrication rounding); otherwise WRONG.
Never invents a metric: a dimension with no SCORABLE gold is reported as n/a.
"""
from __future__ import annotations

import csv
import glob
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .common import fmt_len, parse_len, read_json

LEN_TOL = 1.0
LEG_TOL = 0.5
DIMENSIONS = ("family", "mark", "size", "qty", "spacing", "mat", "direction", "shape", "legs", "length")
ALL_DIMS = DIMENSIONS + ("routing",)

_SHAPE = {"straight": "str", "str": "str", "": "str", "0": "str", "u": "u", "u_bar": "u", "bent_type_2": "u",
          "hooked2": "u", "l": "l", "l_bar": "l", "right_angle": "l", "hooked1": "l", "standee": "standee",
          "s": "standee", "bent_type_27": "standee", "closed": "closed", "rect": "closed", "stirrup": "closed",
          "closed_tie": "closed", "tie": "closed", "circular_hoop": "ring", "ring": "ring", "hoop": "ring",
          # "Rng" is the Classic/RebarGenerator token for a ring (cage_engine._SHAPE_MAP,
          # success_regression cases). Without it a circular-cage gold written in Classic
          # tokens canonicalizes to "rng" and silently never pairs on shape.
          "rng": "ring",
          "spiral": "spiral", "spi": "spiral", "continuous_spiral": "spiral",
          "bent_type_11": "c", "c": "c"}


def canon_shape(s: Any, legs: Optional[Dict[str, Any]] = None) -> str:
    k = str(s or "").strip().lower()
    if k == "hooked" and legs is not None:
        n = len([x for x in legs if x.lower() != "b"])
        k = {1: "hooked1", 2: "hooked2"}.get(n, k)
    return _SHAPE.get(k, k)


def mat_of(text: str) -> Optional[str]:
    t = f" {text.lower()} "
    if re.search(r"t\s*&\s*b|top\s*(and|&)\s*bot", t):
        return "both"
    if re.search(r"\btop\b|\(t\)", t):
        return "top"
    if re.search(r"\bbot(t|tom)?\b|\(b\)", t):
        return "bottom"
    if re.search(r"\bside\b", t):
        return "side"
    return None


def _mat_pref(location: Any, text: str) -> Optional[str]:
    """The row's own location field names its layer; the free text (callout/evidence) often
    quotes the whole note ("TOP & BOT") and must not override it (v1.2)."""
    return mat_of(str(location or "")) or mat_of(text)


_PRED_DIRECTIONS = ("transverse", "longitudinal")   # everything dir_of can return


def dir_of(text: str) -> Optional[str]:
    t = text.lower()
    if re.search(r"transv|short", t):
        return "transverse"
    if re.search(r"longl|longit|\blong\b", t):
        return "longitudinal"
    return None


def spacing_in(v: Any) -> Optional[float]:
    if v in (None, ""):
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", str(v))
    return float(m.group(1)) if m else None


# ── gold ──────────────────────────────────────────────────────────────────────

def load_gold(case: Dict[str, Any], vista_root: Path) -> Optional[Dict[str, Any]]:
    p = case.get("gold")
    if not p or case.get("gold_quality") in ("P_PENDING", "D_DRAFT", "GOLD_REVIEW"):
        return None
    path = vista_root / p
    g = read_json(path)
    if g is None:
        return None
    if "families" in g:
        return _apply_confidence(case, g)
    # benchmark/expected/*.expected.json -> families (scoring map preserved)
    fams = []
    for i, r in enumerate(g.get("rows", [])):
        sc = {f: "SCORABLE" for f in ("size", "qty", "length", "shape", "legs")}
        sc.update(r.get("scoring") or {})
        # A mark is scored only when the gold says it is printed on the drawing. Estimator /
        # detailer marks (400, 401, 300 ...) are company numbering, not drawing facts (v1.2).
        prov_mark = str((r.get("provenance") or {}).get("mark") or "").upper()
        sc["mark"] = ("SCORABLE" if r.get("mark") and prov_mark.startswith("DRAWING")
                      and (r.get("scoring") or {}).get("mark") != "OBSERVED_ONLY" else "COMPANY_CONVENTION"
                      if r.get("mark") else "NOT_ON_INPUT")
        sp = spacing_in(re.search(r"@\s*(\d+)", r.get("notes") or "").group(1)) if re.search(r"@\s*(\d+)", r.get("notes") or "") else None
        fams.append({"family_id": f"F{i + 1:02d}", "label": r.get("notes") or "", "mark": r.get("mark") or "",
                     "size": r["size"], "qty": r["qty"], "length": r.get("length"), "shape": r.get("shape"),
                     "legs": r.get("legs") or {}, "spacing": sp, "mat": mat_of(r.get("notes") or ""),
                     "direction": dir_of(r.get("notes") or ""),
                     "row_scoring": "SCORABLE" if r.get("row_scoring", "SCORABLE") == "SCORABLE" else "OBSERVED_ONLY",
                     "scoring": {**sc, "spacing": "SCORABLE" if sp else "NOT_ON_INPUT", "mat": "NOT_ON_INPUT",
                                 "direction": "NOT_ON_INPUT", "family": "SCORABLE"}})
    return _apply_confidence(case, {"case_id": case["case_id"], "source": str(path), "quality": case.get("gold_quality"), "families": fams})


def _apply_confidence(case: Dict[str, Any], gold: Dict[str, Any]) -> Dict[str, Any]:
    """Field-level gold confidence (gold_confidence.json, v1.3). Only VERIFIED fields are scored;
    PROVISIONAL / NOT_SCORABLE / GOLD_REVIEW_REQUIRED are reported, never scored. The gold files
    themselves are not edited."""
    conf = (read_json(Path(__file__).parent / "gold_confidence.json") or {}).get("cases", {}).get(case["case_id"])
    if not conf:
        return gold
    gold["confidence_basis"] = conf.get("basis")
    for f in gold["families"]:
        c = (conf.get("families") or {}).get(f["family_id"]) or (conf.get("families") or {}).get("*")
        if not c:
            continue
        sc = dict(f.get("scoring") or {})
        for k, lvl in c.items():
            if k in DIMENSIONS and k != "family":
                sc[k] = "SCORABLE" if lvl == "VERIFIED" else lvl
        f["scoring"] = sc
        f["confidence"] = {k: v for k, v in c.items() if k != "notes"}
        f["confidence_notes"] = c.get("notes") or {}
        if c.get("shape_accept"):
            f["shape_accept"] = c["shape_accept"]
    return gold


# ── vista stages ──────────────────────────────────────────────────────────────

def _stage_files(trace_dir: Path, stage: str) -> List[Path]:
    return sorted(Path(trace_dir).glob(f"stage_{stage}_*.json"))


def final_rows(case_dir: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for f in _stage_files(case_dir / "trace", "records"):
        rows.extend(r for r in (read_json(f) or []) if isinstance(r, dict))
    if not rows:  # fall back to the pipeline's exported barlist
        p = case_dir / "vista_out" / "barlist.csv"
        if p.exists():
            for r in csv.DictReader(p.open()):
                rows.append({"bar_mark": r.get("BarMark"), "bar_size": r.get("BarSize"), "quantity": r.get("Quantity"),
                             "spacing": r.get("Spacing"), "location": r.get("Location"), "description": r.get("Description"),
                             "shape_type": r.get("BarShape"), "bend_chart_type": r.get("BendChartType"),
                             "dim_a": r.get("DimA"), "dim_b": r.get("DimB"), "dim_c": r.get("DimC"), "dim_g": r.get("DimG"),
                             "cut_length_final": r.get("CutLengthFinal"), "structure_label": r.get("StructureLabel"),
                             "evidence_text": r.get("EvidenceText")})
    return rows


def vision_callouts(case_dir: Path) -> List[Dict[str, Any]]:
    out = []
    for f in _stage_files(case_dir / "trace", "vision"):
        d = read_json(f) or {}
        for s in d.get("structures", []):
            for c in s.get("rebar_callouts") or []:
                out.append({**c, "_structure": s.get("structure_label"), "_dims": s.get("dimensions"), "_file": f.name})
    return out


def calculator_rows(case_dir: Path) -> List[Dict[str, Any]]:
    out = []
    for f in _stage_files(case_dir / "trace", "calculator"):
        for e in read_json(f) or []:
            for b in e.get("bars", []):
                out.append({**b, "_structure": e.get("structure_label"), "_file": f.name})
    return out


def _pred(r: Dict[str, Any]) -> Dict[str, Any]:
    txt = " ".join(str(r.get(k) or "") for k in ("location", "description", "evidence_text"))
    legs = {L.upper(): parse_len(r.get(f"dim_{L}")) for L in "abcdefg" if parse_len(r.get(f"dim_{L}")) is not None}
    try:
        q = int(float(str(r.get("quantity") or 0)))
    except ValueError:
        q = None
    return {"mark": str(r.get("bar_mark") or "").strip(), "size": str(r.get("bar_size") or "").strip(), "qty": q,
            "spacing": spacing_in(r.get("spacing")) or spacing_in((re.search(r"@\s*\d+", txt) or [None])[0]),
            "mat": _mat_pref(r.get("location"), txt), "direction": dir_of(txt),
            "shape": canon_shape(r.get("shape_type") or r.get("bar_shape") or r.get("bend_chart_type")),
            "legs": legs, "length": parse_len(r.get("cut_length_final") or r.get("cut_length")), "text": txt[:200]}


def _gold_vals(f: Dict[str, Any]) -> Dict[str, Any]:
    return {"mark": str(f.get("mark") or ""), "size": f["size"], "qty": f.get("qty"),
            "spacing": f.get("spacing"), "mat": f.get("mat"), "direction": f.get("direction"),
            "shape": canon_shape(f.get("shape"), f.get("legs")),
            "legs": {k.upper(): parse_len(v) for k, v in (f.get("legs") or {}).items()},
            "length": parse_len(f.get("length"))}


def _segments(legs: Dict[str, Optional[float]]) -> List[float]:
    return sorted(round(v, 2) for v in legs.values() if v is not None)


def like_for_like_lengths(g: Dict[str, Any], p: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
    """The (gold, predicted) lengths that are actually comparable.

    Estimator-sheet conventions (same as vbench.diff since 0.2.4): bent L/U rows
    print the MAIN (B) segment as "length" and the hook legs separately; a closed
    tie prints its SIDES (no comparable length); a standee prints its top (D).

    Both compare() and _pair_cost() use this, so pairing and scoring always mean
    the same thing by "length". They used to disagree: pairing compared the gold
    B segment against the predicted CUT length, so two families differing only
    in length (G03's 12 x 9'-6" and 20 x 5'-6" #5 U mats) paired crosswise and
    each correct row was scored against the other family's gold.
    """
    gl = {k: x for k, x in (g.get("legs") or {}).items() if x is not None}
    pl = {k: x for k, x in (p.get("legs") or {}).items() if x is not None}
    if g["shape"] in ("u", "l") and gl and pl.get("B") is not None:
        return g["length"], pl["B"]
    if g["shape"] == "closed":
        return None, None
    if g["shape"] == "standee" and pl.get("D") is not None:
        return g["length"], pl["D"]
    return g["length"], p["length"]


def compare(g: Dict[str, Any], p: Dict[str, Any]) -> Dict[str, str]:
    v: Dict[str, str] = {}
    v["size"] = "MATCH" if g["size"] == p["size"] else "WRONG"
    v["mark"] = "MATCH" if (not g["mark"] or g["mark"] == p["mark"]) else "WRONG"
    v["qty"] = "NOT_COMPARABLE" if g["qty"] is None or p["qty"] is None else ("MATCH" if g["qty"] == p["qty"] else "WRONG")
    v["spacing"] = "NOT_COMPARABLE" if g["spacing"] is None else (
        "MATCH" if p["spacing"] is not None and abs(p["spacing"] - g["spacing"]) < 0.01 else "WRONG")
    for k in ("mat", "direction"):
        v[k] = "NOT_COMPARABLE" if g[k] is None else ("MATCH" if p[k] == g[k] or (g[k] == "both" and p[k] in ("top", "bottom", "both")) else "WRONG")
    v["shape"] = "MATCH" if g["shape"] == p["shape"] else "WRONG"
    # Estimator-sheet conventions (same as vbench.diff since 0.2.4): bent L/U rows print the
    # MAIN (B) segment as "length" and the hook legs separately; a closed tie prints its SIDES;
    # a standee prints its top (D). Compare like with like (v1.2).
    glen, plen = like_for_like_lengths(g, p)
    gl = {k: x for k, x in (g["legs"] or {}).items() if x is not None}
    pl = {k: x for k, x in (p["legs"] or {}).items() if x is not None}
    if g["shape"] in ("u", "l") and gl and pl.get("B") is not None:
        gl = {k: x for k, x in gl.items() if k != "B"}
        pl = {k: x for k, x in pl.items() if k not in ("B", "D")}
    elif g["shape"] == "closed":
        if p["shape"] == "closed" and pl.get("A") is not None and pl.get("B") is not None:
            pl = {"A": pl["A"], "B": pl["B"], "C": pl["A"], "D": pl["B"]}
    if gl:
        gs, ps = _segments(gl), _segments(pl)
        v["legs"] = "MATCH" if len(gs) == len(ps) and all(abs(a - b) <= LEG_TOL for a, b in zip(gs, ps)) else "WRONG"
    else:
        v["legs"] = "NOT_COMPARABLE"
    v["length"] = "NOT_COMPARABLE" if glen is None or plen is None else (
        "MATCH" if abs(glen - plen) <= LEN_TOL else "WRONG")
    return v


def _pair_cost(g, p) -> Optional[float]:
    if g["size"] != p["size"]:
        return None
    c = 0.0
    if g["mark"] and p["mark"] != g["mark"]:
        c += 50
    if g["mat"] and p["mat"] and g["mat"] != p["mat"] and g["mat"] != "both":
        c += 20
    # Only a direction the prediction side can express may steer pairing. dir_of()
    # emits transverse/longitudinal only; a gold "vertical" (cage verticals, wall
    # verts) could never match, so it used to charge every directional row +10 and
    # hand the family to a row with no direction at all (G06: a lengthless brace).
    if g["direction"] in _PRED_DIRECTIONS and p["direction"] and g["direction"] != p["direction"]:
        c += 10
    glen, plen = like_for_like_lengths(g, p)
    if glen and plen:
        c += abs(glen - plen) / 12.0
    if g["qty"] and p["qty"]:
        c += min(abs(g["qty"] - p["qty"]), 50) / 10.0
    if g["shape"] != p["shape"]:
        c += 3
    return c


def pair(golds: List[Dict[str, Any]], preds: List[Dict[str, Any]]) -> Dict[int, int]:
    cands = []
    for i, g in enumerate(golds):
        for j, p in enumerate(preds):
            c = _pair_cost(g, p)
            if c is not None:
                cands.append((c, i, j))
    out, used_g, used_p = {}, set(), set()
    for c, i, j in sorted(cands):
        if i in used_g or j in used_p:
            continue
        out[i] = j
        used_g.add(i)
        used_p.add(j)
    return out


def _closest(g, rows: List[Dict[str, Any]], conv) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    best = None
    for r in rows:
        p = conv(r)
        c = _pair_cost(g, p)
        if c is not None and (best is None or c < best[0]):
            best = (c, r, p)
    return (best[1], best[2]) if best else None


def _vision_view(c: Dict[str, Any]) -> Dict[str, Any]:
    txt = " ".join(str(c.get(k) or "") for k in ("location", "description", "evidence_text", "notes"))
    legs = {L.upper(): parse_len(c.get(f"dim_{L}")) for L in "abcdefg" if parse_len(c.get(f"dim_{L}")) is not None}
    q = c.get("quantity")
    try:
        q = int(float(q)) if q not in (None, "") else None
    except Exception:
        q = None
    return {"mark": ",".join(c.get("bar_marks") or []) if isinstance(c.get("bar_marks"), list) else str(c.get("bar_marks") or ""),
            "size": str(c.get("bar_size") or ""), "qty": q, "spacing": spacing_in(c.get("spacing")),
            "mat": _mat_pref(c.get("location"), txt), "direction": dir_of(txt),
            "shape": canon_shape(c.get("shape_type") or c.get("bar_shape")) if (c.get("shape_type") or c.get("bar_shape")) else "unknown",
            "legs": legs,
            "length": parse_len(c.get("length") or c.get("dim_b")), "text": txt[:200]}


def score_case(case: Dict[str, Any], case_dir: Path, vista_root: Path) -> Dict[str, Any]:
    gold = load_gold(case, vista_root)
    finals = final_rows(case_dir)
    preds = [_pred(r) for r in finals]
    vis = vision_callouts(case_dir)
    calc = calculator_rows(case_dir)
    engines = read_json(case_dir / "trace" / "engine_generations.json") or []
    has_trace = bool(_stage_files(case_dir / "trace", "vision"))
    base = {"case_id": case["case_id"], "gold_quality": case.get("gold_quality"), "n_final_rows": len(finals),
            "n_vision_callouts": len(vis), "n_calculator_rows": len(calc),
            "engine_invoked": [g.get("plan_code") for g in engines],
            "dispatcher_trace": _dispatch_summary(case_dir)}
    routing = None
    if case.get("expected_route"):
        plans = sorted({p for s in base["dispatcher_trace"] for p in s.get("parametric_plan", [])} | set(base["engine_invoked"]))
        routing = {"expected": case["expected_route"], "observed": plans, "ok": case["expected_route"] in plans}
        base["routing"] = routing
    if gold is None:
        base.update({"status": "GOLD_REVIEW" if case.get("gold_quality") == "GOLD_REVIEW" else "NOT_SCORED",
                     "reason": f"gold {case.get('gold_quality')}", "families": [], "final_rows": preds})
        if routing:
            base["dims"] = {"routing": {"ok": int(routing["ok"]), "n": 1}}
        return base
    golds = [_gold_vals(f) for f in gold["families"]]
    # primary families pair first, then double-mat second layers, then OBSERVED_ONLY families
    # take what is left (an observed-only row must never consume a primary family's row) (v1.2)
    prim = [i for i, f in enumerate(gold["families"]) if f.get("row_scoring", "SCORABLE") == "SCORABLE"]
    pp = pair([golds[i] for i in prim], preds)
    pairs = {prim[a]: b for a, b in pp.items()}
    layer2 = _double_mat_layers(gold["families"], golds, preds, pairs)
    obs = [i for i in range(len(golds)) if i not in prim]
    left = [j for j in range(len(preds)) if j not in pairs.values() and j not in layer2.values()]
    po = pair([golds[i] for i in obs], [preds[j] for j in left])
    pairs.update({obs[a]: left[b] for a, b in po.items()})
    engine_sizes = _engine_sizes(case_dir)
    fams, dims = [], {d: {"ok": 0, "n": 0} for d in DIMENSIONS}
    for i, (f, g) in enumerate(zip(gold["families"], golds)):
        sc = f.get("scoring") or {}
        primary = f.get("row_scoring", "SCORABLE") == "SCORABLE"
        j = pairs.get(i)
        p = preds[j] if j is not None else None
        verdict = compare(g, p) if p else {}
        if p and f.get("shape_accept") and p["shape"] in f["shape_accept"]:
            verdict["shape"] = "MATCH"   # gold establishes the class (e.g. any closed tie), not the sub-form
        q = preds[layer2[i]] if i in layer2 else None
        if p and q:
            # gold family covers BOTH layers ("double mat"): the second Vista layer row is part of
            # this family, not an extra; shape must hold on both layers, qty is the sum (v1.2)
            if compare(g, q)["shape"] == "WRONG":
                verdict["shape"] = "WRONG"
            if g["qty"] is not None and p["qty"] is not None and q["qty"] is not None:
                verdict["qty"] = "MATCH" if g["qty"] == p["qty"] + q["qty"] else "WRONG"
        scorable = [k for k in DIMENSIONS if k != "family" and sc.get(k) == "SCORABLE"]
        primary_bad = [k for k in scorable if verdict.get(k) == "WRONG"]
        correct = (p is not None and not primary_bad) if primary else None
        vc = _closest(g, vis, _vision_view)
        cc = _closest(g, calc, _pred)
        if not primary:
            att = {"failure_class": None, "earliest_wrong_stage": None, "root_cause": None,
                   "why": f"excluded from primary score ({f.get('row_scoring')})"}
        elif not has_trace and not (p is not None and not primary_bad):
            att = {"failure_class": "UNKNOWN", "earliest_wrong_stage": "UNKNOWN (no stage trace)",
                   "root_cause": "UNATTRIBUTED", "why": "run has no stage trace; only the final barlist is available"}
        else:
            att = _attribute(g, f, sc, p, verdict, vc, cc, primary_bad, engine_sizes=engine_sizes, layer2=q)
        if primary:
            dims["family"]["n"] += 1
            dims["family"]["ok"] += 1 if correct else 0
            for k in scorable:
                if p is None:
                    dims[k]["n"] += 1
                elif verdict.get(k) in ("MATCH", "WRONG"):
                    dims[k]["n"] += 1
                    dims[k]["ok"] += verdict[k] == "MATCH"
        fams.append({"family_id": f["family_id"], "label": f.get("label"), "primary": primary,
                     "row_scoring": f.get("row_scoring", "SCORABLE"), "scoring": sc,
                     "confidence": f.get("confidence"), "confidence_notes": f.get("confidence_notes"),
                     "expected": {**{k: g[k] for k in ("mark", "size", "qty", "spacing", "mat", "direction", "shape")},
                                  "length": fmt_len(g["length"]) if g["length"] else None,
                                  "legs": {k: fmt_len(v) for k, v in g["legs"].items()}},
                     "found": p is not None, "correct": correct, "fields": verdict, "wrong_scorable": primary_bad,
                     "vista": _show(p), "vista_second_layer": _show(q),
                     "vision": _show(vc[1]) if vc else None, "calculator": _show(cc[1]) if cc else None,
                     "evidence": f.get("evidence"), **att})
    extras = [_show(preds[j]) for j in range(len(preds)) if j not in pairs.values() and j not in layer2.values()]
    n_p = dims["family"]["n"]
    ok_p = dims["family"]["ok"]
    status = "PASS" if n_p and ok_p == n_p and not extras else ("FAIL" if ok_p < n_p * 0.5 or not n_p else "PARTIAL")
    if not n_p:
        status = "GOLD_REVIEW"
    if routing:
        dims["routing"] = {"ok": int(routing["ok"]), "n": 1}
    try:
        base["uncertainty"] = uncertainty_tracking(case_dir, preds, finals, pairs, golds, fams, layer2)
    except Exception as e:   # never hides a score; recorded
        base["uncertainty"] = {"error": repr(e)}
    base.update({"status": status, "gold_source": gold.get("source"), "families": fams,
                 "dims": {k: v for k, v in dims.items() if v["n"]}, "extras": extras,
                 "hallucinated_rows": len(extras)})
    return base


def _main_len(p: Dict[str, Any]) -> Optional[float]:
    legs = p.get("legs") or {}
    return legs.get("B") if legs.get("B") is not None else p.get("length")


def _double_mat_layers(fams, golds, preds, pairs) -> Dict[int, int]:
    """Gold rows that cover both layers in one count ("@12oc double mat EW") vs Vista rows split
    per layer: attach the unpaired other-layer row (same size, same main length) to the family."""
    used = set(pairs.values())
    out: Dict[int, int] = {}
    for i, (f, g) in enumerate(zip(fams, golds)):
        if i not in pairs or "double mat" not in str(f.get("label") or "").lower():
            continue
        p = preds[pairs[i]]
        for k, q in enumerate(preds):
            if k in used or k in out.values() or q["size"] != g["size"]:
                continue
            a, b = _main_len(p), _main_len(q)
            if a is not None and b is not None and abs(a - b) <= LEN_TOL and q.get("mat") != p.get("mat"):
                out[i] = k
                break
    return out


def _engine_sizes(case_dir: Path) -> set:
    """Bar sizes whose final rows came from a deterministic template (dispatcher stage)."""
    out = set()
    for f in _stage_files(case_dir / "trace", "dispatch"):
        for s in (read_json(f) or {}).get("structures", []):
            for c in s.get("rebar_callouts") or []:
                if str(c.get("source") or "").startswith("vista_engine"):
                    out.add(str(c.get("bar_size") or ""))
    return out



# ── uncertainty preservation (v1.3) ───────────────────────────────────────────
_UNSURE = r"(not\s+dimensioned|not\s+resolved|unresolved|unknown|ambiguous|not\s+label+ed|not\s+shown|not\s+given|depends\s+on|not\s+stated)"


def _explicit_unresolved(c: Dict[str, Any]) -> Dict[str, str]:
    """Properties the model EXPLICITLY left unresolved on one Vision callout -> the evidence."""
    notes = " ".join(str(c.get(k) or "") for k in ("notes", "evidence_text")).lower()
    raw_shape = str(c.get("shape_type") or c.get("bar_shape") or "").strip().lower()
    out: Dict[str, str] = {}
    shape_note = re.search(r"(shape|topology|square|round|sonotube|hook\s+vs|u-bar|closed)[^.;]{0,60}" + _UNSURE, notes) or \
        re.search(_UNSURE + r"[^.;]{0,40}(shape|topology)", notes)
    if raw_shape == "unknown" or (raw_shape in ("", "none") and shape_note):
        out["shape"] = f"shape_type={raw_shape or 'absent'}" + (f"; note: '{shape_note.group(0)[:80]}'" if shape_note else "")
    hook_note = re.search(r"hook[^.;]{0,30}" + _UNSURE, notes)
    if not any(c.get(f"dim_{L}") for L in "acg") and (hook_note or "shape" in out):
        out["hook_legs"] = "no dim_a/dim_c/dim_g" + (f"; note: '{hook_note.group(0)[:80]}'" if hook_note else "; shape unresolved")
    ext_note = re.search(r"(vertical|extent|body|main)[^.;]{0,30}" + _UNSURE, notes)
    if not c.get("dim_b") and ext_note:
        out["extent"] = f"no dim_b; note: '{ext_note.group(0)[:80]}'"
    return out


def uncertainty_tracking(case_dir: Path, preds: List[Dict[str, Any]], finals: List[Dict[str, Any]],
                         gold_pairs: Dict[int, int], golds: List[Dict[str, Any]], fams: List[Dict[str, Any]],
                         layer2: Optional[Dict[int, int]] = None) -> Dict[str, Any]:
    """UNRESOLVED_OVERWRITTEN: the model explicitly left a row property unresolved and a later stage
    replaced it with a concrete value. Recorded even when the guess happens to match gold."""
    vis = vision_callouts(case_dir)
    disp = []
    for f in _stage_files(case_dir / "trace", "dispatch"):
        for st in (read_json(f) or {}).get("structures", []):
            disp.extend(st.get("rebar_callouts") or [])
    by_final_gold = {j: i for i, j in gold_pairs.items()}
    by_final_gold.update({j: i for i, j in (layer2 or {}).items()})
    events, unresolved_up, absent_filled = [], [], []
    for c in vis:
        ex = _explicit_unresolved(c)
        loc, size = str(c.get("location") or "").strip().lower(), str(c.get("bar_size") or "")
        rows = [j for j, r in enumerate(finals) if str(r.get("location") or "").strip().lower() == loc and str(r.get("bar_size") or "") == size]
        dmatch = [d for d in disp if str(d.get("location") or "").strip().lower() == loc and str(d.get("bar_size") or "") == size]
        for prop, why in ex.items():
            unresolved_up.append({"structure": c.get("_structure"), "location": c.get("location"), "property": prop, "upstream": why})
        for j in rows:
            p = preds[j]
            gi = by_final_gold.get(j)
            g = golds[gi] if gi is not None else None
            fam = fams[gi]["family_id"] if gi is not None else None
            for prop in ex:
                if prop == "shape" and p["shape"] not in ("", "unknown"):
                    val, gold_v = p["shape"], (g or {}).get("shape")
                elif prop == "hook_legs" and any(k in p["legs"] for k in ("A", "C", "G")):
                    val = {k: fmt_len(v) for k, v in p["legs"].items() if k in ("A", "C", "G")}
                    gl = {k: v for k, v in ((g or {}).get("legs") or {}).items() if k != "B"}
                    gold_v = {k: fmt_len(v) for k, v in gl.items()} if gl else None
                elif prop == "extent" and p["legs"].get("B") is not None:
                    val, gold_v = fmt_len(p["legs"]["B"]), None
                else:
                    continue
                stage = "DISPATCHER/TEMPLATE" if any(str(d.get("source") or "").startswith("vista_engine") for d in dmatch) else "CALCULATOR"
                match = None
                if gold_v is not None:
                    if prop == "shape":
                        match = val == gold_v
                    elif prop == "hook_legs":
                        match = sorted(parse_len(v) for v in val.values()) == sorted(parse_len(v) for v in gold_v.values())
                events.append({"tag": "UNRESOLVED_OVERWRITTEN", "case": case_dir.name, "structure": c.get("_structure"),
                               "family": fam, "row_location": c.get("location"), "property": prop, "upstream_unresolved": ex[prop],
                               "downstream_value": val, "introduced_at": stage, "supported_by_drawing_evidence": False,
                               "support_basis": "no later drawing-reading stage supplied it; value comes from a default/rule",
                               "matches_gold": match})
            if c.get("spacing") in (None, "") and p.get("spacing") is not None and str(c.get("bar_type") or "") == "fixed_qty":
                absent_filled.append({"tag": "ABSENT_FILLED", "case": case_dir.name, "row_location": c.get("location"),
                                      "property": "spacing", "downstream_value": p["spacing"], "introduced_at": "CALCULATOR"})
    # hook legs left open only because the shape was open are subsumed when the shape was replaced by
    # a bar with no hook legs (the shape event already records the assertion)
    shape_hit = {e["row_location"] for e in events if e["property"] == "shape"}
    leg_hit = {e["row_location"] for e in events if e["property"] == "hook_legs"}
    unresolved_up = [u for u in unresolved_up if not (u["property"] == "hook_legs" and u["location"] in shape_hit
                                                      and u["location"] not in leg_hit and "shape unresolved" in u["upstream"])]
    distinct = sorted({(e["row_location"], e["property"]) for e in events})
    preserved = [u for u in unresolved_up if (u["location"], u["property"]) not in distinct]
    return {"explicit_unresolved_upstream": len(unresolved_up), "unresolved_preserved": len(preserved),
            "unresolved_overwritten_distinct": len(distinct), "unresolved_overwritten_rows": len(events),
            "overwritten_matching_gold": sum(1 for e in events if e["matches_gold"]),
            "events": events, "unresolved_upstream": unresolved_up, "preserved": preserved, "absent_filled": absent_filled}


def _show(p: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not p:
        return None
    return {k: (fmt_len(v) if k == "length" and v else ({kk: fmt_len(vv) for kk, vv in v.items()} if k == "legs" else v))
            for k, v in p.items()}


MODEL = "MODEL/REASONING"
ORCH = "ORCHESTRATION"
ENG = "ENGINEERING"
DOWN = "DOWNSTREAM PRESERVATION"


def _attribute(g, f, sc, p, verdict, vc, cc, primary_bad, engine_sizes=None, layer2=None) -> Dict[str, Any]:
    """Earliest meaningful stage where this family went wrong (None if correct).

    Stages: DRAWING -> PAGE MAP -> BAR TAKEOFF (vision) -> DISPATCHER/TEMPLATE -> ENGINE ->
    TOPOLOGY TAP -> ADAPTER -> CALCULATOR -> FINAL BARLIST. Failure classes (v1.2):
    MODEL/REASONING, ORCHESTRATION, ENGINEERING, DOWNSTREAM PRESERVATION (GOLD/SCORING is
    assigned in the review, never automatically)."""
    if p is not None and not primary_bad:
        return {"failure_class": None, "earliest_wrong_stage": None, "root_cause": None, "why": "correct"}
    drawing_fields = [k for k in ("size", "mark", "spacing", "mat", "direction") if sc.get(k) == "SCORABLE"]
    if vc is None:
        return {"failure_class": MODEL, "earliest_wrong_stage": "BAR TAKEOFF",
                "root_cause": "FAMILY_MISSING", "why": "no Vision callout of this bar size resembles the family"}
    vv = vc[1]
    vcmp = compare(g, vv)
    vbad = [k for k in drawing_fields if vcmp.get(k) == "WRONG"]
    if vbad:
        rc = "MARK_RECOVERY" if vbad == ["mark"] else ("FACE_MAT_DIRECTION" if set(vbad) <= {"mat", "direction"} else "VISION_MISREAD")
        return {"failure_class": MODEL, "earliest_wrong_stage": "BAR TAKEOFF", "root_cause": rc,
                "why": f"Vision callout already wrong on {', '.join(vbad)}"}
    if p is None and cc is None:
        dims = (vc[0].get("_dims") or {}) if isinstance(vc[0].get("_dims"), dict) else {}
        if not any(parse_len(v) for v in dims.values() if isinstance(v, (str, int, float))):
            return {"failure_class": MODEL, "earliest_wrong_stage": "BAR TAKEOFF",
                    "root_cause": "REGION_OR_STRUCTURE_WRONG",
                    "why": "Vision saw the callout but gave the structure no usable dimensions, so the calculator could not size it"}
    if p is None:
        return {"failure_class": DOWN,
                "earliest_wrong_stage": "CALCULATOR" if cc is None else "FINAL BARLIST",
                "root_cause": "DEDUP_MERGE", "why": "Vision had the family; no matching final row (dropped or merged)"}
    bad = primary_bad
    if g["size"] in (engine_sizes or set()):
        lost = [k for k in bad if k in drawing_fields]
        if lost:
            return {"failure_class": ORCH, "earliest_wrong_stage": "DISPATCHER/TEMPLATE", "root_cause": "CONTEXT_PROPAGATION",
                    "why": f"Vision read {', '.join(lost)} correctly; the template path replaced the Vision rows and did not "
                           f"carry it (also wrong: {', '.join(k for k in bad if k not in lost) or 'nothing else'})"}
        rc = {"qty": "QTY_RULE", "length": "CUT_LENGTH", "legs": "BEND_DIMENSIONS", "shape": "SHAPE_WRONG"}.get(bad[0], "OTHER")
        return {"failure_class": ENG, "earliest_wrong_stage": "ENGINE", "root_cause": rc,
                "why": f"template rows computed {', '.join(bad)} wrong from Vision facts"}
    unresolved = vv.get("shape") == "unknown" or (layer2 is not None and verdict.get("shape") == "WRONG")
    if unresolved and set(bad) & {"shape", "legs", "length"}:
        return {"failure_class": DOWN, "earliest_wrong_stage": "CALCULATOR", "root_cause": "CALCULATOR_REINTERPRETATION",
                "why": f"Vision left the bar shape unresolved; the calculator filled a default ({', '.join(bad)} wrong)"}
    if cc is not None:
        ccmp = compare(g, cc[1])
        cbad = [k for k in bad if ccmp.get(k) == "WRONG"]
        if not cbad:
            return {"failure_class": DOWN, "earliest_wrong_stage": "FINAL BARLIST",
                    "root_cause": "BARRECORD_SCHEMA_LOSS", "why": f"calculator row right, final record wrong on {', '.join(bad)}"}
    rc = {"qty": "QTY_RULE", "length": "CUT_LENGTH", "legs": "BEND_DIMENSIONS", "shape": "SHAPE_WRONG",
          "spacing": "SPACING_RULE", "mark": "MARK_RECOVERY", "mat": "FACE_MAT_DIRECTION",
          "direction": "FACE_MAT_DIRECTION", "size": "VISION_MISREAD"}.get(bad[0], "OTHER")
    if set(bad) <= set(drawing_fields):
        return {"failure_class": DOWN, "earliest_wrong_stage": "CALCULATOR", "root_cause": rc,
                "why": f"Vision right; calculator/final changed {', '.join(bad)}"}
    return {"failure_class": ENG, "earliest_wrong_stage": "CALCULATOR", "root_cause": rc,
            "why": f"Vision facts right; computed {', '.join(bad)} wrong"}


def _dispatch_summary(case_dir: Path) -> List[Dict[str, Any]]:
    out = []
    for f in _stage_files(case_dir / "trace", "dispatch"):
        d = read_json(f) or {}
        for s in d.get("structures", []):
            srcs = sorted({str(c.get("source") or "vision") for c in s.get("rebar_callouts") or []})
            out.append({"structure": s.get("structure_label"), "callouts": len(s.get("rebar_callouts") or []),
                        "sources": srcs, "parametric_plan": sorted({c.get("parametric_plan") for c in s.get("rebar_callouts") or [] if c.get("parametric_plan")})})
    return out
