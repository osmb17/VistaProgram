"""DOWNSTREAM FIDELITY — does Vista preserve a known-correct engine result?

Truth = what the deterministic engine/solver produced (the topology tap's lossless
capture for vendored-engine templates; the solver's own rows for the Caltrans
solvers, whose quantities are Dane-validated in tests/test_parametric_golden_rows.py).
Each truth row is followed, by its opaque `_topology_refs`, through
    adapter callout -> rebar_calculator row(s) -> BarRecord
and every field is checked at every stage. The FIRST stage where a field departs
from truth is the attribution. Nothing is fixed; failures are the baseline.

Zero API. Production code is imported and called unchanged.
"""
from __future__ import annotations

import copy
import logging
from typing import Any, Dict, List, Optional, Tuple

from .common import fmt_len, parse_len

logging.getLogger().setLevel(logging.ERROR)

REF_KEY = "_topology_refs"
LEN_TOL = 0.5  # inches

# canonical engine shape -> what a faithful downstream representation must keep
_ENGINE_CANON = {"Str": "str", "L": "l", "Hook": "l", "U": "u", "S": "standee", "Rect": "rect",
                 "L13": "type13", "C": "c", "Rng": "ring", "S6": "s6", "T14": "t14"}
_ADAPTER_CANON = {"straight": "str", "l_bar": "l", "bent_type_2": "u", "bent_type_11": "c",
                  "bent_type_27": "standee"}
SUPPORT_HINTS = ("standee", "spreader", "support", "chair")


def _engine_canon(shape: str) -> str:
    return _ENGINE_CANON.get(shape or "Str", (shape or "str").lower())


def _stage_canon(shape_type: Optional[str], bend: Optional[str], legs: Optional[Dict[str, float]] = None) -> str:
    st = (shape_type or "").strip().lower()
    b = str(bend or "").strip()
    # Vista bend chart 0 with no leg other than B is fabricated as a straight bar, whatever the
    # shape_type label says (the calculator labels some straight rows "right_angle").
    if b in ("0", "") and legs is not None and set(legs) <= {"B"}:
        return "str"
    if st in _ADAPTER_CANON:
        return _ADAPTER_CANON[st]
    if st in ("", "none") and b in ("", "0", "None"):
        return "str"
    return st or f"bend{b}"


def _legs_from_dims(d: Dict[str, Any]) -> Dict[str, float]:
    out = {}
    for L in "abcdefg":
        v = parse_len(d.get(f"dim_{L}"))
        if v is not None:
            out[L.upper()] = v
    return out


def _truth_from_capture(c) -> Dict[str, Any]:
    raw = c.raw
    legs = {k: parse_len(v) for k, v in (c.piece.legs or {}).items()}
    return {"index": c.index, "mark": c.piece.mark or "", "size": c.piece.bar_size, "qty": c.piece.qty,
            "length_in": raw.get("length_in"), "shape": c.piece.shape_code or "Str",
            "bend_type": c.bend_type or "", "legs": legs, "source_rule": c.source_rule or "",
            "notes": (raw.get("notes") or "")[:160]}


def _truth_from_solver_row(i: int, r: Dict[str, Any]) -> Dict[str, Any]:
    shape = {"straight": "Str", "l_bar": "L", "bent_type_2": "U"}.get(str(r.get("shape_type") or "straight"), "Str")
    L = parse_len(r.get("length") or r.get("dim_b")) if shape == "Str" else None
    return {"index": i, "mark": ",".join(r.get("bar_marks") or []), "size": r.get("bar_size"),
            "qty": r.get("quantity"), "length_in": L, "shape": shape,
            "bend_type": str(r.get("bend_chart_type") or ""), "legs": {}, "source_rule": r.get("location", ""),
            "notes": str(r.get("location") or "")[:160]}


def _check_stage(truth: Dict[str, Any], stage: Dict[str, Any], *, check_length: bool) -> Dict[str, str]:
    """Field verdicts for one stage's view of a truth row."""
    v: Dict[str, str] = {}
    v["qty"] = "OK" if stage.get("qty") == truth["qty"] else f"{truth['qty']}→{stage.get('qty')}"
    v["size"] = "OK" if stage.get("size") == truth["size"] else f"{truth['size']}→{stage.get('size')}"
    tm, sm = truth["mark"], stage.get("mark") or ""
    v["mark"] = "OK" if (tm == sm or (not tm and sm in ("", "auto"))) else f"{tm or '∅'}→{sm or '∅'}"
    ec = _engine_canon(truth["shape"])
    sc = stage.get("shape_canon")
    shape_ok = (ec == "str" and sc == "str") or (ec != "str" and sc == ec) or \
               (ec != "str" and sc not in ("str",) and truth["bend_type"] and str(stage.get("bend")) == truth["bend_type"]
                and sc not in ("str",))
    v["shape"] = "OK" if shape_ok else f"{truth['shape']}(type {truth['bend_type'] or '—'})→{sc}(bend {stage.get('bend') or '—'})"
    if truth["legs"]:
        have = stage.get("legs") or {}
        missing = [k for k in truth["legs"] if k not in have]
        wrong = [k for k in truth["legs"] if k in have and truth["legs"][k] is not None
                 and abs(have[k] - truth["legs"][k]) > LEN_TOL]
        v["legs"] = "OK" if not (missing or wrong) else \
            ("missing " + "".join(missing) if missing else "") + (" wrong " + "".join(wrong) if wrong else "")
    if check_length and truth.get("length_in"):
        sl = stage.get("length_in")
        v["length"] = "OK" if (sl is not None and abs(sl - truth["length_in"]) <= LEN_TOL) else \
            f"{fmt_len(truth['length_in'])}→{fmt_len(sl)}"
    return v


def _adapter_view(co: Dict[str, Any]) -> Dict[str, Any]:
    return {"qty": co.get("quantity"), "size": co.get("bar_size"), "mark": ",".join(co.get("bar_marks") or []),
            "shape_canon": _stage_canon(co.get("shape_type"), co.get("bend_chart_type"), _legs_from_dims(co)),
            "bend": co.get("bend_chart_type"), "legs": _legs_from_dims(co),
            "dim_b": parse_len(co.get("dim_b"))}


def _calc_view(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not rows:
        return {}
    r = rows[0]
    return {"qty": sum(int(x.get("quantity") or 0) for x in rows), "size": r.get("bar_size"),
            "mark": r.get("bar_mark") or "", "shape_canon": _stage_canon(r.get("shape_type") or r.get("bar_shape"),
                                                                         r.get("bend_chart_type"), _legs_from_dims(r)),
            "bend": r.get("bend_chart_type"), "legs": _legs_from_dims(r),
            "length_in": parse_len(r.get("cut_length_final")), "n_rows": len(rows)}


def _record_view(recs: List[Any]) -> Dict[str, Any]:
    if not recs:
        return {}
    r = recs[0]
    g = lambda k: getattr(r, k, None)
    d = {f"dim_{L}": g(f"dim_{L}") for L in "abcdefg"}
    q = sum(int(str(getattr(x, "quantity", 0) or 0) or 0) for x in recs)
    return {"qty": q, "size": g("bar_size"), "mark": g("bar_mark") or "",
            "shape_canon": _stage_canon(g("shape_type") or g("bar_shape"), g("bend_chart_type"), _legs_from_dims(d)),
            "bend": g("bend_chart_type"), "legs": _legs_from_dims(d),
            "length_in": parse_len(g("cut_length_final")), "n_rows": len(recs)}


STAGES = ("ADAPTER", "CALCULATOR", "BARRECORD")


def _attribute(truth, views, *, solver_path: bool) -> Dict[str, Any]:
    """Earliest wrong stage + fingerprints for one truth row."""
    verdicts = {}
    for st in STAGES:
        view = views.get(st) or {}
        if st != "ADAPTER" and not view:
            verdicts[st] = {"present": "DROPPED"}
            continue
        if st == "ADAPTER" and solver_path:
            verdicts[st] = {"present": "n/a (solver emits callouts directly)"}
            continue
        vv = _check_stage(truth, view, check_length=(st != "ADAPTER"))
        if solver_path:
            vv = {k: vv[k] for k in ("qty", "size", "mark") if k in vv}
        verdicts[st] = vv
    earliest, fields_wrong = None, {}
    for st in STAGES:
        bad = {k: v for k, v in verdicts[st].items() if v not in ("OK",) and not str(v).startswith("n/a")}
        if bad:
            earliest, fields_wrong = st, bad
            break
    fps = []
    ec = _engine_canon(truth["shape"])
    calc = views.get("CALCULATOR") or {}
    adp = views.get("ADAPTER") or {}
    if not calc:
        is_support = ec == "standee" or any(h in (truth["source_rule"] + " " + truth["notes"]).lower() for h in SUPPORT_HINTS)
        fps.append("SUPPORT_STEEL_LOSS" if is_support else "ROW_DROP")
    if not solver_path and ec != "str" and adp and adp.get("shape_canon") == "str":
        fps.append("SHAPE_FLATTENING")
    if ec == "rect" and earliest:
        fps.append("RECT_CORRUPTION")
    if ec == "type13" and earliest:
        fps.append("TYPE13_CORRUPTION")
    if not solver_path and truth.get("length_in") and calc.get("length_in") is not None and abs(calc["length_in"] - truth["length_in"]) > LEN_TOL:
        if (not solver_path and truth["legs"] and adp.get("dim_b") is not None
                and abs(adp["dim_b"] - truth["length_in"]) <= LEN_TOL and calc["length_in"] > truth["length_in"]):
            fps.append("FINISHED_LENGTH_REINTERPRETATION")
        else:
            fps.append("LENGTH_CHANGED")
    if not solver_path and truth["legs"] and "legs" in verdicts.get("ADAPTER", {}) and verdicts["ADAPTER"]["legs"] != "OK":
        fps.append("LEG_LOSS_AT_ADAPTER")
    rec = views.get("BARRECORD") or {}
    if truth["legs"] and rec and any(k in truth["legs"] for k in "DEF"):
        fps.append("BARRECORD_SCHEMA_CANNOT_HOLD_LEGS_D_E_F")
    for f in ("qty", "size", "mark"):
        if earliest and f in fields_wrong:
            fps.append(f"{f.upper()}_CHANGED")
    root = {None: None, "ADAPTER": "ADAPTER_INFORMATION_LOSS", "CALCULATOR": "CALCULATOR_REINTERPRETATION",
            "BARRECORD": "BARRECORD_SCHEMA_LOSS"}[earliest]
    if "SUPPORT_STEEL_LOSS" in fps:
        root = "SUPPORT_STEEL"
    elif "ROW_DROP" in fps:
        root = "DEDUP_MERGE"   # pruning/dedup removed a correct row (P2-C class)
    return {"verdicts": verdicts, "earliest_wrong_stage": earliest, "fields_wrong": fields_wrong,
            "fingerprints": sorted(set(fps)), "root_cause": root, "preserved": earliest is None}


def _calc_and_records(callouts, label, dims, job="gauntlet_df"):
    from src.rebar_calculator import generate_full_barlist
    from src.bar_takeoff import convert_barlist_to_records
    data = {"job_id": job, "structures": [{"structure_label": label, "structure_ref": "P", "page_number": 1,
                                           "dimensions": dims, "rebar_callouts": copy.deepcopy(callouts)}]}
    barlist = generate_full_barlist(data)
    bars = [b for e in barlist for b in e.get("bars", [])]
    try:
        recs = convert_barlist_to_records(copy.deepcopy(barlist), job, 1)
    except Exception as e:  # recorded, never hidden
        recs, rec_err = [], repr(e)
    else:
        rec_err = None
    return bars, recs, rec_err


def _follow(truths, callouts, bars, recs, ref_of, *, solver_path):
    """Map each truth row to its stage views via refs; return per-row results + extras."""
    by_ref: Dict[Any, List[int]] = {}
    for j, b in enumerate(bars):
        for r in b.get(REF_KEY) or ():
            by_ref.setdefault(r, []).append(j)
    rec_aligned = len(recs) == len(bars)
    rows, used = [], set()
    for t, co in zip(truths, callouts):
        ref = ref_of(t)
        js = by_ref.get(ref, [])
        used.update(js)
        views = {"ADAPTER": _adapter_view(co) if not solver_path else {},
                 "CALCULATOR": _calc_view([bars[j] for j in js]),
                 "BARRECORD": _record_view([recs[j] for j in js]) if rec_aligned else {}}
        att = _attribute(t, views, solver_path=solver_path)
        shared = [j for j in js if len(bars[j].get(REF_KEY) or ()) > 1]
        rows.append({"truth": t, "views": views, "merged_with_other_rows": bool(shared), **att})
    extras = [bars[j] for j in range(len(bars)) if j not in used]
    return rows, extras, rec_aligned


def run_template_case(case: Dict[str, Any]) -> Dict[str, Any]:
    """case['downstream'] = {plan_code, label, dims, inputs?} for a VistaTemplateSolver,
    or {latent_template: 'l_headwall'} for an unregistered vendored template."""
    from src import vista_engine_adapter as A
    from src.topology.tap import EngineRowTap
    spec = case["downstream"]
    tap = EngineRowTap()
    if spec.get("latent_template"):
        import importlib
        from vistadetail.engine.calculator import generate_barlist
        mod = importlib.import_module(f"vistadetail.engine.templates.{spec['latent_template']}")
        tcls = getattr(mod, spec["template_class"])
        t = tcls()
        inputs = {f.name: f.default for f in t.inputs if f.default is not None}
        rows = generate_barlist(t, inputs, A._SilentReasoningLog(), call_ai=False)
        ev = {"plan_code": spec["plan_code"], "template": tcls.__name__, "inputs": inputs,
              "rows": tuple(rows), "row_refs": None}
        tap(ev)  # same identity the adapter stamps in production
        callouts = [A._bar_row_to_callout(r, spec["plan_code"]) for r in rows]
        for co, ref in zip(callouts, ev["row_refs"]):
            co[REF_KEY] = (ref,)
        how = "latent (unregistered template): engine rows -> real _bar_row_to_callout -> calculator"
    else:
        from src.parametric_plans import _REGISTRY, _ensure_solvers_loaded
        _ensure_solvers_loaded()
        solver = next(s for s in _REGISTRY if s.plan_code == spec["plan_code"])
        t = solver._template_cls()
        from .common import INPUT_MISSING, contract_inputs, has_input_contract
        if has_input_contract(solver):
            # Contract-checked solver (Classic Slab on Grade): explicit manifest inputs
            # only, checked as in production — no template-default pre-fill.
            inputs = dict(spec.get("inputs") or {})
            ok, unknown, missing = contract_inputs(solver, inputs)
            if not ok:
                return {"case_id": case["case_id"], "mode": "DOWNSTREAM_FIDELITY", "status": INPUT_MISSING,
                        "how": "registered VistaTemplateSolver: manifest inputs fail the adapter contract",
                        "inputs": inputs, "unknown_inputs": unknown, "missing_inputs": missing,
                        "truth_rows": 0, "preserved_rows": 0, "corrupted_rows": 0, "final_rows": 0,
                        "extra_rows": 0, "earliest_wrong_stage_counts": {}, "fingerprint_counts": {},
                        "dims": {}, "rows": [], "extras": []}
        else:
            inputs = spec.get("inputs") or {f.name: f.default for f in t.inputs if f.default is not None}
        A.add_engine_row_observer(tap)
        try:
            callouts = solver.solve(inputs)
        finally:
            A.remove_engine_row_observer(tap)
        how = "registered VistaTemplateSolver.solve() with the topology tap"
    gen = tap.generations[-1]
    truths = [_truth_from_capture(c) for c in gen.captures]
    refs = gen.row_refs()
    bars, recs, rec_err = _calc_and_records(callouts, spec["label"], spec["dims"])
    rows, extras, aligned = _follow(truths, callouts, bars, recs, lambda t: refs[t["index"]], solver_path=False)
    return _summarize(case, rows, extras, how, inputs, aligned, rec_err, n_final=len(bars))


def run_solver_case(case: Dict[str, Any]) -> Dict[str, Any]:
    """Caltrans solvers (D89A/G2/cage): run the REAL dispatcher exactly as production
    does (caltrans_params -> apply_parametric_solvers), then stamp refs on the
    dispatched rows (private copies) so the calculator passthrough can be followed.
    Truth = the dispatched solver rows. Solver rows do not fully specify shape/length
    (the calculator derives those from location text), so only presence, qty, size
    and mark are checked; Dane-validated (qty,size,mark,location) is checked separately."""
    import importlib
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    from src.bar_takeoff import convert_barlist_to_records
    spec = case["downstream"]
    struct = {"structure_label": spec["label"], "structure_ref": "P", "page_number": 1,
              "caltrans_params": {"plan_code": spec["plan_code"], **spec["kwargs"]},
              "dimensions": dict(spec["dims"]), "rebar_callouts": []}
    out = apply_parametric_solvers({"job_id": "gauntlet_df", "structures": [struct]}, None)
    s0 = out["structures"][0]
    dispatched = list(s0.get("rebar_callouts") or [])
    refusal = s0.get("engine_refusal") or {}
    if refusal and not dispatched:
        # Truth here is the dispatched rows; with none, every check would pass vacuously.
        # A refusal is an input-contract outcome and is reported with the engine's reason.
        from .common import INPUT_MISSING, refusal_missing
        reason = str(refusal.get("reason") or "")
        return {"case_id": case["case_id"], "mode": "DOWNSTREAM_FIDELITY", "status": INPUT_MISSING,
                "how": "real dispatcher (caltrans_params): the engine refused the manifest inputs",
                "inputs": spec["kwargs"], "unknown_inputs": [], "missing_inputs": refusal_missing(reason),
                "engine_refusal_reason": reason, "dispatched_rows": 0,
                "truth_rows": 0, "preserved_rows": 0, "corrupted_rows": 0, "final_rows": 0,
                "extra_rows": 0, "earliest_wrong_stage_counts": {}, "fingerprint_counts": {},
                "dims": {}, "rows": [], "extras": []}
    callouts = []
    for i, r in enumerate(dispatched):
        c = dict(r)
        c[REF_KEY] = (("solver", i),)
        callouts.append(c)
    s0["rebar_callouts"] = callouts
    truths = [_truth_from_solver_row(i, r) for i, r in enumerate(dispatched)]
    golden_check = None
    if spec.get("dane_golden"):
        mod, fn = spec["solver"].rsplit(".", 1)
        raw = getattr(importlib.import_module(mod), fn)(**spec["kwargs"])
        sig = [[r["quantity"], r["bar_size"], ",".join(r.get("bar_marks") or []), r["location"]] for r in raw]
        golden_check = {"matches_dane_golden": sig == spec["dane_golden"], "n_rows": len(sig)}
    barlist = generate_full_barlist(copy.deepcopy(out))
    bars = [b for e in barlist for b in e.get("bars", [])]
    try:
        recs, rec_err = convert_barlist_to_records(copy.deepcopy(barlist), "gauntlet_df", 1), None
    except Exception as e:
        recs, rec_err = [], repr(e)
    rows, extras, aligned = _follow(truths, callouts, bars, recs, lambda t: ("solver", t["index"]), solver_path=True)
    res = _summarize(case, rows, extras, "real dispatcher (caltrans_params) -> calculator; refs stamped by harness",
                     spec["kwargs"], aligned, rec_err, n_final=len(bars))
    res["engine_correctness"] = golden_check
    res["dispatched_rows"] = len(dispatched)
    return res


def _summarize(case, rows, extras, how, inputs, aligned, rec_err, n_final):
    fp_counts: Dict[str, int] = {}
    for r in rows:
        for f in r["fingerprints"]:
            fp_counts[f] = fp_counts.get(f, 0) + 1
    n = len(rows)
    preserved = sum(1 for r in rows if r["preserved"])
    by_stage: Dict[str, int] = {}
    for r in rows:
        if r["earliest_wrong_stage"]:
            by_stage[r["earliest_wrong_stage"]] = by_stage.get(r["earliest_wrong_stage"], 0) + 1
    dims: Dict[str, Dict[str, int]] = {}
    fields = sorted({k for r in rows for k in (r["verdicts"].get("CALCULATOR") or {}) if k != "present"})
    for f in fields:
        ok = n_ = 0
        for r in rows:
            calc = r["verdicts"].get("CALCULATOR") or {}
            if calc.get("present") == "DROPPED":
                n_ += 1
                continue
            if f not in calc:
                continue
            n_ += 1
            rec = r["verdicts"].get("BARRECORD") or {}
            if calc[f] == "OK" and rec.get(f, "OK") == "OK":
                ok += 1
        if n_:
            dims[f] = {"ok": ok, "n": n_}
    status = "PASS" if preserved == n and not extras else ("FAIL" if preserved < n else "PARTIAL")
    return {"case_id": case["case_id"], "mode": "DOWNSTREAM_FIDELITY", "status": status,
            "how": how, "inputs": inputs, "truth_rows": n, "preserved_rows": preserved,
            "corrupted_rows": n - preserved, "final_rows": n_final, "extra_rows": len(extras),
            "earliest_wrong_stage_counts": by_stage, "fingerprint_counts": fp_counts, "dims": dims,
            "barrecord_aligned": aligned, "barrecord_error": rec_err, "rows": rows,
            "extras": [{k: b.get(k) for k in ("bar_mark", "bar_size", "quantity", "cut_length_final", "location")}
                       for b in extras]}


def run_case(case):
    return run_solver_case(case) if case["downstream"].get("solver") else run_template_case(case)
