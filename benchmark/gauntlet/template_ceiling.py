"""VISTA TEMPLATE CEILING — the vistadetail template Vista production actually routes to.

The LEGACY ENGINE CEILING (engine_ceiling.py) feeds verified facts to the old CNStruct
Classic engine (RebarGenerator). Vista production does not call that engine: when a
structure label matches a registered plan, `parametric_dispatcher.apply_parametric_solvers`
replaces the Vision rows with rows from a vistadetail template (or a Caltrans solver).
A legacy-ceiling PASS therefore says nothing about whether Vista's template can express
the answer.

Two measurements, both zero-API, production code imported and called unchanged:

  DIRECT   reviewer-supplied correct numeric inputs -> the registered solver's template
           (the exact VistaTemplateSolver.solve() production calls) -> engine rows vs gold.
           Answers: can the template express the right answer at all? Any drawing fact the
           template has no input for is listed as NOT_EXPRESSIBLE.
  ROUTED   a PERFECT model's answers (reviewer-built, in the format Vista's own prompts ask
           for) -> the real dispatcher (label routing, dimension parsing, schema param
           fallback answered by a stub returning the perfect params) -> template -> real
           calculator -> BarRecord. Answers: with perfect understanding, what does Vista's
           template path deliver?

Per case the result says which ceiling applies:
  TEMPLATE      Vista routes this structure to a template/solver -> Vista Template Ceiling applies
  NO_TEMPLATE   no registered plan matches -> Vista uses the Vision/calculator path; only the
                Legacy Engine Ceiling (if any) is shown, labelled as not Vista's path
  NOT_CURATED   routing probed from the case title only; perfect-understanding facts still
                need curating (done before that phase is reviewed)
Never blended with the Legacy Engine Ceiling.
"""
from __future__ import annotations

import copy
import logging
from typing import Any, Dict, List, Optional

from .common import parse_len

logging.getLogger().setLevel(logging.ERROR)
MODE = "VISTA_TEMPLATE_CEILING"


def _route(label: str) -> Optional[Dict[str, Any]]:
    from src.parametric_plans import best_label_match
    from src.param_solver_bridge import archetype_for_plan
    hit = best_label_match(label or "", min_confidence=0.35)
    if not hit:
        return None
    return {"plan_code": hit[0], "confidence": hit[1], "archetype": archetype_for_plan(hit[0])}


def _solver(plan_code: str):
    from src.parametric_plans import _REGISTRY, _ensure_solvers_loaded
    _ensure_solvers_loaded()
    return next((s for s in _REGISTRY if s.plan_code == plan_code), None)


def _engine_preds(gen, callouts) -> List[Dict[str, Any]]:
    """Engine captures as scorer predictions; spacing comes from the adapter callout text."""
    import re
    from .score import canon_shape, spacing_in
    by_idx = {}
    refs = gen.row_refs()
    for co in callouts:
        for r in co.get("_topology_refs") or ():
            for i, rr in enumerate(refs):
                if rr == tuple(r) or rr == r:
                    by_idx[i] = co
    out = []
    for c in gen.captures:
        co = by_idx.get(c.index, {})
        txt = " ".join(str(co.get(k) or "") for k in ("location", "notes", "evidence_text")) + " " + str((c.raw or {}).get("notes") or "")
        legs = {k.upper(): parse_len(v) for k, v in (c.piece.legs or {}).items() if parse_len(v) is not None}
        L = (c.raw or {}).get("length_in")
        out.append({"mark": c.piece.mark or "", "size": c.piece.bar_size, "qty": c.piece.qty,
                    "spacing": spacing_in(co.get("spacing")) or spacing_in((re.search(r"@\s*\d+(?:\.\d+)?", txt) or [None])[0]),
                    "mat": None, "direction": None,
                    "shape": canon_shape({"Str": "str", "L": "l", "U": "u", "S": "standee", "Rect": "closed"}.get(c.piece.shape_code or "Str", (c.piece.shape_code or "str").lower())),
                    "legs": ({"B": L, **legs} if legs and L else legs), "length": L, "text": txt[:160]})
    return out


def _score(case, preds) -> Dict[str, Any]:
    from .common import VISTA
    from . import score as S
    gold = S.load_gold(case, VISTA)
    if gold is None:
        return {"status": "NOT_SCORED", "families": [], "dims": {}}
    golds = [S._gold_vals(f) for f in gold["families"]]
    prim = [i for i, f in enumerate(gold["families"]) if f.get("row_scoring", "SCORABLE") == "SCORABLE"]
    pp = S.pair([golds[i] for i in prim], preds)
    pairs = {prim[a]: b for a, b in pp.items()}
    fams, dims = [], {}
    for i in prim:
        f, g = gold["families"][i], golds[i]
        sc = f.get("scoring") or {}
        p = preds[pairs[i]] if i in pairs else None
        v = S.compare(g, p) if p else {}
        scorable = [k for k in S.DIMENSIONS if k != "family" and sc.get(k) == "SCORABLE"]
        bad = [k for k in scorable if v.get(k) == "WRONG"]
        ok = p is not None and not bad
        for k in ["family"] + scorable:
            d = dims.setdefault(k, {"ok": 0, "n": 0})
            if k == "family":
                d["n"] += 1
                d["ok"] += int(ok)
            elif p is None or v.get(k) in ("MATCH", "WRONG"):
                d["n"] += 1
                d["ok"] += int(p is not None and v.get(k) == "MATCH")
        fams.append({"family_id": f["family_id"], "label": f.get("label"), "primary": True, "found": p is not None, "correct": ok,
                     "wrong_scorable": bad, "fields": v, "vista": S._show(p),
                     "expected": {k: g[k] for k in ("size", "qty", "spacing", "shape")} | {"length": S.fmt_len(g["length"]) if g["length"] else None}})
    extras = [S._show(preds[j]) for j in range(len(preds)) if j not in pairs.values()]
    n, ok = dims.get("family", {}).get("n", 0), dims.get("family", {}).get("ok", 0)
    status = "PASS" if n and ok == n else ("FAIL" if ok < n * 0.5 or not n else "PARTIAL")
    return {"status": status, "families": fams, "dims": dims, "extras": extras}


def _direct_preds(spec) -> Dict[str, Any]:
    """Correct numeric facts -> the registered solver. vistadetail templates are solved directly
    (engine rows captured by the topology tap); Caltrans solvers are reached through the real
    dispatcher's direct-plan path (caltrans_params), whose rows only get geometry in the calculator."""
    from src import vista_engine_adapter as A
    from src.topology.tap import EngineRowTap
    from . import score as S
    solver = _solver(spec["plan_code"])
    engine_contract = None
    from .common import INPUT_MISSING, contract_inputs, has_input_contract
    if hasattr(solver, "_template_cls") and has_input_contract(solver):
        # Contract-checked solver (Classic Slab on Grade): the manifest inputs go in
        # exactly as given, through the adapter's own required-input check — never
        # pre-filled with template defaults (that silently produced a 20' x 10' slab).
        t = solver._template_cls()
        names = [f.name for f in t.inputs]
        inputs = dict(spec.get("direct_inputs") or {})
        ok, unknown, missing = contract_inputs(solver, inputs)
        if not ok:
            return {"kind": "vistadetail template", "template": type(t).__name__, "template_inputs": names,
                    "inputs_used": inputs, "inputs_defaulted": [], "preds": [], "n_callouts": 0,
                    "not_expressible": [], "matches_dane_golden": None, "status": INPUT_MISSING,
                    "unknown_inputs": unknown, "missing_inputs": missing}
        defaults_used = [n for n in names if n not in {solver._dim_aliases.get(k, k) for k in inputs}]
        tap = EngineRowTap()
        A.add_engine_row_observer(tap)
        try:
            callouts = solver.solve(inputs)
        finally:
            A.remove_engine_row_observer(tap)
        preds = _engine_preds(tap.generations[-1], callouts)
        kind, tname = "vistadetail template", type(t).__name__
    elif hasattr(solver, "_template_cls"):
        t = solver._template_cls()
        names = [f.name for f in t.inputs]
        inputs = {f.name: f.default for f in t.inputs if f.default is not None}
        inputs.update(spec.get("direct_inputs") or {})
        defaults_used = [n for n in names if n not in (spec.get("direct_inputs") or {})]
        tap = EngineRowTap()
        A.add_engine_row_observer(tap)
        try:
            callouts = solver.solve(inputs)
        finally:
            A.remove_engine_row_observer(tap)
        preds = _engine_preds(tap.generations[-1], callouts)
        kind, tname = "vistadetail template", type(t).__name__
    else:
        import inspect
        from src.parametric_dispatcher import apply_parametric_solvers
        from src.rebar_calculator import generate_full_barlist
        from src.bar_takeoff import convert_barlist_to_records
        from .common import CAGE_CONTRACT_METADATA, cage_contract, refusal_missing
        fn = {"CALTRANS_D89A": "src.caltrans_headwall.solve_d89a_headwall", "CAGE_DRILLED_PIER": "src.caltrans_cage.solve_cage",
              "CAGE_RECTANGULAR": "src.rect_cage_engine.solve_rectangular_cage"}.get(spec["plan_code"])
        import importlib
        mod, f = fn.rsplit(".", 1)
        inputs = dict(spec.get("direct_inputs") or {})
        contract = cage_contract(spec["plan_code"])
        if contract:
            # Cage engines take one dims dict, so their signature names nothing: the
            # contract is the engine's own field list. Unknown names are refused, never
            # dropped (a misspelt optional fact would otherwise run on a shop default).
            # The contract's own provenance metadata (_authority, _governing, ...) is
            # accepted; reviewer decisions (_accepted, _verified_approvals) are not.
            names = list(contract[0])
            unknown = sorted(k for k in inputs if k not in names and k not in CAGE_CONTRACT_METADATA)
            if unknown:
                return {"kind": "cage engine contract", "template": fn, "template_inputs": names,
                        "inputs_used": inputs, "inputs_defaulted": [], "preds": [], "n_callouts": 0,
                        "not_expressible": [], "matches_dane_golden": None, "status": INPUT_MISSING,
                        "unknown_inputs": unknown, "missing_inputs": []}
        else:
            names = list(inspect.signature(getattr(importlib.import_module(mod), f)).parameters)
        defaults_used = [n for n in names if n not in inputs]
        struct = {"structure_label": spec.get("label") or spec["plan_code"], "structure_ref": "P", "page_number": 1,
                  "caltrans_params": {"plan_code": spec["plan_code"], **inputs},
                  "dimensions": dict(spec.get("direct_dims") or {}), "rebar_callouts": []}
        out = apply_parametric_solvers({"job_id": "gauntlet_vtc", "structures": [struct]}, None)
        dispatched = list(out["structures"][0].get("rebar_callouts") or [])
        refusal = out["structures"][0].get("engine_refusal") or {}
        if refusal and not dispatched:
            # The engine refused these inputs and production records why. That is an
            # input-contract outcome to name, not an extraction accuracy failure.
            reason = str(refusal.get("reason") or "")
            return {"kind": "cage engine contract" if contract else "Caltrans solver", "template": fn,
                    "template_inputs": names, "inputs_used": inputs, "inputs_defaulted": defaults_used,
                    "preds": [], "n_callouts": 0, "not_expressible": [], "matches_dane_golden": None,
                    "status": INPUT_MISSING, "unknown_inputs": [], "missing_inputs": refusal_missing(reason),
                    "engine_refusal_reason": reason}
        barlist = generate_full_barlist(copy.deepcopy(out))
        recs = [r.model_dump() for r in convert_barlist_to_records(copy.deepcopy(barlist), "gauntlet_vtc", 1)]
        preds = [S._pred(r) for r in recs]
        callouts = dispatched
        engine_contract = _contract_summary(dispatched) if contract else None
        kind, tname = "Caltrans solver (rows get geometry in the calculator)", fn
        if spec.get("dane_golden"):
            raw = getattr(importlib.import_module(mod), f)(**inputs)
            sig_rows = [[r["quantity"], r["bar_size"], ",".join(r.get("bar_marks") or []), r["location"]] for r in raw]
            spec = dict(spec, _dane=sig_rows == spec["dane_golden"])
    not_expr = []
    for fact, val in (spec.get("drawing_facts") or {}).items():
        keys = {"spacing": ("spacing",), "bar_size": ("size",), "footing_width": ("ftg_w",), "cover": ("cover", "clr"), "mats": ("mat",),
                "hooks": ("hook", "return"), "spiral": ("spiral",), "hoop_size": ("hoop", "ring_bar", "spiral_size"),
                "longitudinal": ("long", "horiz", "cont"), "verticals": ("vert",)}.get(fact, (fact,))
        if not any(any(k in n.lower() for k in keys) for n in names):
            not_expr.append({"fact": fact, "drawing_value": val, "template_value": "no input: fixed or derived inside the solver"})
    res = {"kind": kind, "template": tname, "template_inputs": names, "inputs_used": inputs,
           "inputs_defaulted": defaults_used, "preds": preds, "n_callouts": len(callouts),
           "not_expressible": not_expr, "matches_dane_golden": spec.get("_dane")}
    if engine_contract:
        res["engine_contract"] = engine_contract
    return res


def _contract_summary(callouts) -> Optional[Dict[str, Any]]:
    """What the cage engine's own contract says about these rows' standing, read from
    the dispatched rows (never recomputed): approval gate, provisional dimensions,
    details the drawing defers to but nobody has, UNRESOLVED assumptions, and rows
    held back from fabrication. Reported next to the score, never folded into it."""
    from src.cage_engine import CLASSIC_ROW_KEY
    payloads = [c.get(CLASSIC_ROW_KEY) for c in callouts if isinstance(c.get(CLASSIC_ROW_KEY), dict)]
    if not payloads:
        return None
    auth = payloads[0].get("dimension_authority") or {}
    fields = auth.get("fields") or {}
    unresolved = sorted({str(a.get("field")) for p in payloads for a in p.get("assumptions") or []
                         if str(a.get("class")).upper() == "UNRESOLVED"})
    return {"approval_ready": bool(auth.get("approval_ready")),
            "blocking": list(auth.get("blocking") or []),
            "unknown_authority": list(auth.get("unknown_authority") or []),
            "provisional": {f: {k: r.get(k) for k in ("value", "authority", "resolution", "source_ref")}
                            for f, r in fields.items() if r.get("provisional")},
            "missing_governing_details": [{k: d.get(k) for k in ("field", "governing_ref", "value", "value_origin")}
                                          for d in auth.get("missing_governing_details") or []],
            "unresolved_fields": unresolved,
            "rows": [{"mark": ((p.get("row") or {}).get("mark")), "needs_review": bool(p.get("needs_review")),
                      "fabrication_withheld": (p.get("fabrication_withheld") or {}).get("token")}
                     for p in payloads]}


def _direct(case, spec) -> Dict[str, Any]:
    insts = spec.get("instances") or [spec]
    parts, preds = [], []
    for inst in insts:
        r = _direct_preds({**{k: v for k, v in spec.items() if k != "instances"}, **inst})
        preds += r["preds"]
        parts.append({k: v for k, v in r.items() if k != "preds"} | {"instance": inst.get("name"),
                      "rows": [{k: (S_fmt(v) if k == "length" else v) for k, v in p.items() if k != "text"} for p in r["preds"]]})
    sc = _score(case, preds)
    nx = [x for p in parts for x in p["not_expressible"]]
    seen, uniq = set(), []
    for x in nx:
        if x["fact"] not in seen:
            seen.add(x["fact"])
            uniq.append(x)
    first = parts[0]
    input_missing = [{"instance": p["instance"], "unknown_inputs": p.get("unknown_inputs") or [],
                      "missing_inputs": p.get("missing_inputs") or []}
                     for p in parts if p.get("status") == "INPUT_MISSING"]
    if input_missing:
        sc = {**sc, "input_missing": input_missing}
        if not preds:
            sc = {**sc, "status": "INPUT_MISSING"}
    return {"template": first["template"], "kind": first["kind"], "template_inputs": first["template_inputs"],
            "inputs_used": first["inputs_used"] if len(parts) == 1 else [p["inputs_used"] for p in parts],
            "inputs_defaulted": first["inputs_defaulted"], "instances": parts,
            "engine_rows": [r for p in parts for r in p["rows"]], "not_expressible": uniq,
            "matches_dane_golden": first.get("matches_dane_golden"),
            **({"engine_contract": first["engine_contract"]} if first.get("engine_contract") else {}), **sc}


def S_fmt(v):
    from .common import fmt_len
    return fmt_len(v) if v else v


def _routed_one(spec, inst) -> Dict[str, Any]:
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    from src.bar_takeoff import convert_barlist_to_records
    from src import vista_engine_adapter as A
    from src.topology.tap import EngineRowTap
    from . import score as S
    iv = copy.deepcopy(inst["ideal_vision"])
    struct = {"structure_label": iv["label"], "structure_ref": "P", "page_number": 1,
              "dimensions": iv.get("dims") or {}, "rebar_callouts": iv.get("callouts") or []}
    calls = []

    def stub(_s, archetype):
        calls.append(archetype)
        p = (inst.get("ideal_params") or {}).get(archetype)
        return {"params": copy.deepcopy(p), "problems": [], "conflicts": [], "needs_review": False} if p else None

    tap = EngineRowTap()
    A.add_engine_row_observer(tap)
    try:
        out = apply_parametric_solvers({"job_id": "gauntlet_vtc", "structures": [struct]}, None, param_extractor=stub)
    finally:
        A.remove_engine_row_observer(tap)
    s0 = out["structures"][0]
    srcs = sorted({str(c.get("source") or "vision") for c in s0.get("rebar_callouts") or []})
    plans = sorted({c.get("parametric_plan") for c in s0.get("rebar_callouts") or [] if c.get("parametric_plan")})
    gen = tap.generations[-1] if tap.generations else None
    tpreds = _engine_preds(gen, s0.get("rebar_callouts") or []) if gen else []
    barlist = generate_full_barlist(copy.deepcopy(out))
    try:
        recs = [r.model_dump() for r in convert_barlist_to_records(copy.deepcopy(barlist), "gauntlet_vtc", 1)]
        rec_err = None
    except Exception as e:
        recs, rec_err = [], repr(e)
    return {"name": inst.get("name"), "route": _route(iv["label"]), "param_extraction_calls": calls, "sources": srcs,
            "plans_fired": plans, "template_fired": bool(gen) or bool(plans),
            "template_inputs": (gen.inputs if gen else None), "tpreds": tpreds, "fpreds": [S._pred(r) for r in recs],
            "barrecord_error": rec_err, "dims_parsed_by_dispatcher": S_dims(iv.get("dims"))}


def _routed(case, spec) -> Dict[str, Any]:
    from . import score as S
    insts = spec.get("instances") or [spec]
    rs = [_routed_one(spec, i) for i in insts if i.get("ideal_vision")]
    tp = [p for r in rs for p in r["tpreds"]]
    fp = [p for r in rs for p in r["fpreds"]]
    return {"instances": [{k: v for k, v in r.items() if k not in ("tpreds", "fpreds")} for r in rs],
            "route": rs[0]["route"] if rs else None, "param_extraction_calls": [c for r in rs for c in r["param_extraction_calls"]],
            "sources": sorted({s for r in rs for s in r["sources"]}), "template_fired_all": all(r["template_fired"] for r in rs),
            "template_output": ({"inputs": rs[0]["template_inputs"], **_score(case, tp),
                                 "engine_rows": [{k: (S_fmt(v) if k == "length" else v) for k, v in p.items() if k != "text"} for p in tp]} if tp else None),
            "final": {**_score(case, fp), "rows": [S._show(p) for p in fp]}}


def S_dims(d):
    from src.parametric_dispatcher import _extract_solver_dims
    return _extract_solver_dims(d)


def run_case(case: Dict[str, Any]) -> Dict[str, Any]:
    spec = case.get("template_ceiling") or {}
    label = ((spec.get("ideal_vision") or (spec.get("instances") or [{}])[0].get("ideal_vision") or {}).get("label")
             or spec.get("label") or case.get("title") or "")
    route = _route(label)
    base = {"case_id": case["case_id"], "mode": MODE, "label_probed": label, "route": route,
            "phase": case.get("phase"), "gold_quality": case.get("gold_quality")}
    if not spec.get("applies") and not route:
        return {**base, "applies": "NO_TEMPLATE", "status": "NOT_APPLICABLE",
                "why": spec.get("why") or "no registered plan matches this structure's label: Vista uses the Vision/calculator path"}
    if not spec.get("plan_code"):
        return {**base, "applies": "NOT_CURATED", "status": "NOT_SCORED",
                "why": f"title routes to {route['plan_code']} (confidence {route['confidence']}); perfect-understanding facts not curated yet"}
    res = {**base, "applies": "TEMPLATE", "plan_code": spec["plan_code"], "why": spec.get("why")}
    res["direct"] = _direct(case, spec) if spec.get("direct_inputs") or spec.get("instances") else {"status": "NOT_SCORED", "why": "no direct inputs"}
    if spec.get("ideal_vision") or any(i.get("ideal_vision") for i in spec.get("instances") or []):
        res["routed"] = _routed(case, spec)
    res["fixture"] = {k: spec.get(k) for k in ("facts", "unresolved", "input_contract_limitations", "provenance", "field_confidence", "contamination") if spec.get(k)}
    d = res.get("direct") or {}
    res["status"] = d.get("status") if d.get("status") not in (None, "NOT_APPLICABLE") else (((res.get("routed") or {}).get("template_output") or {}).get("status") or "NOT_SCORED")
    res["dims"] = d.get("dims") or {}
    res["families"] = d.get("families") or []
    res["not_expressible"] = d.get("not_expressible") or []
    return res
