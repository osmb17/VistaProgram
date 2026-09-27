"""Run the benchmark.  python -m vbench.run --mode engine_ceiling --examples sog_20x31

Engine Ceiling: verified gold evidence -> CNStruct Classic engine (the same
_build_params/_generate_bars path /api/generate uses) -> barlist -> diff vs the
estimator's expected barlist. Zero separate API spend is enforced, not assumed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

from vbench import zero_api
GUARD = zero_api.install()          # before any engine import

from vbench import BENCHMARK_VERSION, SCHEMA_VERSION  # noqa: E402
from vbench import diff as D, metrics as Mx, normalize as N, report  # noqa: E402

BENCH = Path(__file__).resolve().parent.parent
VISTA = BENCH.parent
CNSTRUCT = Path(os.environ.get("CNSTRUCT_REPO", VISTA.parent / "RebarGenerator"))


def _git(repo):
    try:
        sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
                                    capture_output=True, text=True).stdout.strip())
        return {"sha": sha, "dirty_tracked_files": dirty}
    except Exception as e:  # pragma: no cover
        return {"error": repr(e)}


CONFIRMED = ("CONFIRMED", "FAMILY_CONFIRMED")


def resolve_rule(rid, rules, seen=None):
    """Follow resolved_by links (a pending id replaced by a confirmed rule)."""
    seen = seen or set()
    r = rules.get(rid, {})
    nxt = r.get("resolved_by")
    if nxt and nxt not in seen:
        return resolve_rule(nxt, rules, seen | {rid})
    return rid, r


def input_families(engine_input):
    comps = engine_input.get("components") or [engine_input]
    return {c.get("inputs", {}).get("structure_family") for c in comps}


def effective_scoring(exp_row, rules, families):
    """Scoring map for this run. A field the gold marked OBSERVED_ONLY becomes
    SCORABLE when every cited rule that affects it now resolves to a confirmed
    rule whose family is the example's declared family. Historical runs keep
    the scoring they were produced with (stored in their result.json)."""
    sc = dict(exp_row.get("scoring") or {})
    basis = {}
    cited = (exp_row.get("derivation") or {}).get("rules", [])
    for field, val in list(sc.items()):
        if val != "OBSERVED_ONLY":
            continue
        relevant = [resolve_rule(c, rules) for c in cited if field in rules.get(c, {}).get("affects", [])]
        if relevant and all(r.get("status") in CONFIRMED and (not r.get("family") or r["family"] in families)
                            for _, r in relevant):
            sc[field] = "SCORABLE"
            basis[field] = "promoted: " + ", ".join(f"{rid} {r['status']}" for rid, r in relevant)
    return sc, basis


def with_conventions(engine_input, gold, key="estimator_convention_inputs"):
    """Representation probes only: add inputs the gold records separately from
    drawing evidence (estimator conventions, or the known fabrication form for a
    REPRESENTATION CEILING run). Never used for automation metrics."""
    conv = gold.get(key) or {}
    if not conv:
        return engine_input
    ei = json.loads(json.dumps(engine_input))
    comps = ei.get("components") or [ei]
    for i, c in enumerate(comps):
        extra = conv.get("components", [conv] * len(comps))[i] if "components" in conv else conv
        c["inputs"].update({k: v for k, v in extra.items() if not k.startswith("_")})
    return ei


def engine_cnstruct_classic(engine_input: dict):
    """One template, or several `components` for structures no single template covers."""
    sys.path.insert(0, str(CNSTRUCT))
    os.environ.setdefault("MPLBACKEND", "Agg")
    from api import main as M  # CNStruct Classic backend
    comps = engine_input.get("components") or [engine_input]
    rows, params = [], []
    for c in comps:
        tpl = M._resolve_template(c["template"])
        bars, params_raw, _ = M._generate_bars(tpl, dict(c["inputs"]))
        for b in bars:
            r = N.from_barrow(b)
            r["provenance"]["component"] = c.get("label", c["template"])
            r["provenance"]["source_rule"] = b.source_rule
            rows.append(r)
        params.append({"template": c["template"], "resolved": params_raw})
    return rows, params


TAXONOMY = {  # (field, rule-status) -> failure class
    "qty": "COUNT_RULE_FAILURE", "length": "LENGTH_RULE_FAILURE",
    "shape": "SHAPE_RULE_FAILURE", "legs": "SHAPE_RULE_FAILURE",
}


def classify(d, exp_row, rules, gaps):
    """Failure classes for one diff row (possibly several)."""
    out = set()
    if d["status"] == "EXTRA":
        return {"EXTRA_BAR"}
    if d["status"] == "MISSING":
        out.add("MISSING_BAR")
    cited = (exp_row or {}).get("derivation", {}).get("rules", [])
    for k, v in d["fields"].items():
        if v in ("MATCH", "NOT_COMPARABLE") or k == "mark":
            continue
        m = d["meta"][k]
        if m["provenance"] == "CONFLICT":
            out.add("SOURCE_CONFLICT")
        if m["scoring"] != "SCORABLE":
            out.add("GOLD_UNRESOLVED")
            continue
        out.add(TAXONOMY.get(k, "OTHER"))
    for g in gaps:
        if d["expected"] is not None and d["expected"] in g.get("rows", []):
            out.add("REPRESENTATION_GAP")
    if d["status"] == "MISSING" and (exp_row or {}).get("row_scoring", "SCORABLE") != "SCORABLE":
        out.discard("MISSING_BAR"); out.add("GOLD_UNRESOLVED")
    return out


def run_example(ex_id: str, mode: str, out_dir: Path) -> dict:
    gold = json.loads((BENCH / "gold" / f"{ex_id}.evidence.json").read_text())
    exp = json.loads((BENCH / "expected" / f"{ex_id}.expected.json").read_text())
    if mode not in ("engine_ceiling", "engine_ceiling_conventions", "representation_ceiling",
                    "standee_representation_ceiling", "aghs_representation_ceiling"):
        raise SystemExit(f"mode {mode!r} not implemented yet")
    rules = json.loads((BENCH / "rules" / "estimator_rules.json").read_text())["rules"]
    engine_input = gold["engine_input"]
    if mode == "engine_ceiling_conventions":
        engine_input = with_conventions(engine_input, gold)
    elif mode == "representation_ceiling":
        engine_input = with_conventions(engine_input, gold, "representation_ceiling_inputs")
    elif mode == "standee_representation_ceiling":
        engine_input = with_conventions(engine_input, gold, "standee_representation_inputs")
    elif mode == "aghs_representation_ceiling":
        engine_input = with_conventions(engine_input, gold, "aghs_representation_ceiling_inputs")
    pred_raw, params = engine_cnstruct_classic(engine_input)
    p_rows = [dict(N.norm_row(r, "vista"), review_flag=r.get("review_flag", "")) for r in pred_raw]
    res = evaluate(ex_id, mode, p_rows, params, engine_input)
    d = out_dir / ex_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "result.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def evaluate(ex_id, mode, p_rows, params, engine_input):
    """Score already-produced Vista rows against the CURRENT gold, expected
    barlist and rule registry. Also used by compare.py to re-score a stored
    baseline's rows under today's scoring without touching that run."""
    gold = json.loads((BENCH / "gold" / f"{ex_id}.evidence.json").read_text())
    exp = json.loads((BENCH / "expected" / f"{ex_id}.expected.json").read_text())
    rules = json.loads((BENCH / "rules" / "estimator_rules.json").read_text())["rules"]
    fams = input_families(gold["engine_input"])
    e_rows = []
    for r in exp["rows"]:
        n = N.norm_row(r, "expected")
        n.update({k: r[k] for k in ("provenance", "row_scoring", "cut_length") if k in r})
        if "scoring" in r:
            n["scoring"], basis = effective_scoring(r, rules, fams)
            if basis:
                n["scoring_basis"] = basis
        e_rows.append(n)
    rows = D.diff(e_rows, p_rows)
    gaps = gold.get("representation_gaps", [])
    for d in rows:
        er = exp["rows"][d["expected"]] if d["expected"] is not None else None
        bad = {k for k, v in d["fields"].items() if v not in ("MATCH", "NOT_COMPARABLE")}
        cited = (er or {}).get("derivation", {}).get("rules", [])
        d["causes"] = [r for r in cited if set(rules.get(r, {}).get("affects", [])) & bad]
        d["failure_classes"] = sorted(classify(d, er, rules, gaps))
    # unsupported engine output -> trust
    unsupported = [p for p in gold.get("unsupported_engine_rows", [])]
    for d in rows:
        if d["predicted"] is not None:
            comp = p_rows[d["predicted"]].get("provenance", {})
            if any(u.get("source_rule") == comp.get("source_rule") for u in unsupported) \
                    and not p_rows[d["predicted"]].get("review_flag"):
                d["failure_classes"] = sorted(set(d["failure_classes"]) | {"TRUST_FAILURE"})
    fab = Mx.fabrication(rows)
    tr = Mx.trust(p_rows, gold.get("flags", []), rows)
    fab.update(Mx.practical(rows, p_rows, e_rows))
    for d in rows:
        if d["expected"] is not None and d["predicted"] is not None:
            d["qty"] = Mx.qty_class(e_rows[d["expected"]]["qty"], p_rows[d["predicted"]]["qty"])
        d["touch"], d["touch_reasons"] = Mx.row_touch(d, p_rows, e_rows)
        d["correctness"] = Mx.row_correctness(d, p_rows, e_rows, gold.get("representation_gaps", []))
    if tr["verdict"].startswith("FAIL"):
        for d in rows:
            if "TRUST_FAILURE" in d["failure_classes"]:
                break
    classes = sorted({c for d in rows for c in d["failure_classes"]} | ({"TRUST_FAILURE"} if tr["verdict"].startswith("FAIL") else set()))
    c = fab["corrections"]
    status = ("PASS" if not (c["FABRICATION_CRITICAL"] + c["MINOR"] + c["MISSING"] + c["EXTRA"]) and not tr["verdict"].startswith("FAIL")
              else "FAIL" if c["FABRICATION_CRITICAL"] + c["MISSING"] + c["EXTRA"] else "PARTIAL")
    if status == "PASS" and c["OBSERVED_DIFF"]:
        status = "PASS_SCORABLE (observed-only diffs)"
    representable = gold.get("engine_capability", {})
    layers = {"evidence_extraction": "PASS (verified gold evidence supplied)",
              "evidence_association": "PASS (verified gold evidence supplied)",
              "engineering": "FAIL" if [x for x in classes if x.endswith("RULE_FAILURE") or x == "REPRESENTATION_GAP"] else "PASS",
              "fabrication": "PASS" if status.startswith("PASS") else "FAIL",
              "trust": tr["verdict"]}
    all_causes = sorted({x for d in rows for x in d.get("causes", [])})
    res = {"example_id": ex_id, "mode": mode, "status": status, "layers": layers,
           "failure_classes": classes,
           "could_engine_represent": representable.get("could_represent", "not assessed"),
           "representation_notes": representable.get("notes", []),
           "confirmed_causes": [x for x in all_causes if resolve_rule(x, rules)[1].get("status") in CONFIRMED],
           "other_causes": [{"id": x, "status": resolve_rule(x, rules)[1].get("status", "UNEXPLAINED")}
                            for x in all_causes if resolve_rule(x, rules)[1].get("status") not in CONFIRMED],
           "rule_defs": {x: rules[x] for x in all_causes if x in rules},
           "input_integrity": gold.get("input_integrity", ""),
           "family": gold.get("structure", {}).get("type", ""),
           "source_pdf": gold["source_pdf"], "expected_pdf": exp["source_pdf"],
           "gold_review_status": gold["review_status"], "expected_review_status": exp["review_status"],
           "gold_checks": exp.get("gold_checks", []),
           "engine": "cnstruct_classic (RebarGenerator api._generate_bars)",
           "engine_input": engine_input, "engine_params_resolved": params,
           "automation_metric": mode == "engine_ceiling",
           "evidence_classes": gold.get("evidence_classes", {}),
           "expected_rows": e_rows, "vista_rows": p_rows, "diff": rows,
           "metrics": {"evidence_extraction": "n/a (gold evidence supplied)",
                       "evidence_association": "n/a (gold evidence supplied)",
                       "fabrication": fab, "trust": tr,
                       "correctness": Mx.structure_correctness(rows)}}
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="engine_ceiling",
                    help="engine_ceiling (automation) | representation_ceiling (adds the gold's known fabrication "
                         "forms: CAN REPRESENT, not automation) | engine_ceiling_conventions (older probe)")
    ap.add_argument("--examples", nargs="+", required=True)
    a = ap.parse_args()
    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = BENCH / "runs" / f"{ts}_{a.mode}"
    out.mkdir(parents=True)
    results = [run_example(e, a.mode, out) for e in a.examples]
    prog = Mx.progress(results)
    meta = {"benchmark_version": BENCHMARK_VERSION, "schema_version": SCHEMA_VERSION,
            "timestamp_utc": ts, "mode": a.mode, "examples": a.examples,
            "vistaprogram_git": _git(VISTA), "cnstruct_git": _git(CNSTRUCT),
            "inference_occurred": False, "cache_used": False,
            "zero_api_guard": GUARD, "cost": zero_api.cost_block(),
            "rules_snapshot": json.loads((BENCH / "rules" / "estimator_rules.json").read_text()),
            "automation_metric": a.mode == "engine_ceiling",
            "label": {"standee_representation_ceiling": "STANDEE REPRESENTATION CEILING \u2014 NOT AUTOMATION",
                      "aghs_representation_ceiling": "AGHS REPRESENTATION CEILING \u2014 NOT AUTOMATION"
                      }.get(a.mode, ""),
            "progress": prog}
    (out / "run.json").write_text(json.dumps(meta, indent=1))
    report.write(out, meta, results)
    print(json.dumps({"run": str(out.relative_to(BENCH)), "cost": meta["cost"], "progress": prog,
                      "status": {r["example_id"]: r["status"] for r in results}}, indent=1))


if __name__ == "__main__":
    main()
