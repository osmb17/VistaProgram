"""Cage Phase 1 replays: Classic raw rows (sibling RebarGenerator) vs PRO final rows, BEFORE vs AFTER.

BEFORE = git HEAD 4353be6 tree (exported to $VP_BEFORE) running the old PRO cage path.
AFTER  = working tree (cage/pro-classic-engine).
Both PRO paths: caltrans_params -> apply_parametric_solvers -> generate_full_barlist -> BarRecord.
Zero API. Writes replay_results.json next to this file.
"""
import copy, json, os, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VP = HERE.parents[2]
VS = VP.parent
UP = VS / "RebarGenerator"
BEFORE = Path(os.environ.get("VP_BEFORE", Path.home() / "vp_before"))
sys.path.insert(0, str(VP))

PRO_CHILD = r'''
import copy, json, logging, sys
logging.disable(logging.CRITICAL)
sys.path.insert(0, ".")
from src.parametric_dispatcher import apply_parametric_solvers
from src.rebar_calculator import generate_full_barlist
from src.bar_takeoff import convert_barlist_to_records
out = []
for sc in json.load(sys.stdin):
    struct = {"structure_label": sc["label"], "structure_ref": "P", "page_number": 1,
              "caltrans_params": {"plan_code": "CAGE_DRILLED_PIER", **sc["dims"]},
              "dimensions": sc.get("structure_dims") or {}, "rebar_callouts": []}
    d = apply_parametric_solvers({"job_id": "r", "structures": [struct]}, None)
    bl = generate_full_barlist(copy.deepcopy(d))
    try:
        recs = [r.model_dump() for r in convert_barlist_to_records(copy.deepcopy(bl), "r", 1)]
        err = None
    except Exception as e:
        recs, err = [], repr(e)
    out.append({"id": sc["id"], "records": recs, "error": err})
print(json.dumps(out, default=str))
'''

UP_CHILD = r'''
import io, contextlib, dataclasses, json, sys
from vistadetail.engine.calculator import generate_barlist, barlist_total_weight_lb
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.templates.cage import CageTemplate
out = []
for sc in json.load(sys.stdin):
    with contextlib.redirect_stdout(io.StringIO()):
        bars = generate_barlist(CageTemplate(), dict(sc["dims"]), ReasoningLogger(None), call_ai=False)
    out.append({"id": sc["id"], "rows": [dataclasses.asdict(b) for b in bars], "weight_lb": barlist_total_weight_lb(bars)})
print(json.dumps(out))
'''


def child(code, cwd, payload, pythonpath):
    env = dict(os.environ, PYTHONPATH=str(pythonpath))
    r = subprocess.run([sys.executable, "-c", code], input=json.dumps(payload), cwd=str(cwd),
                       capture_output=True, text=True, env=env, timeout=600)
    if r.returncode:
        raise RuntimeError(r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def scenarios():
    out = []
    g06 = json.load(open(VS / "blind_tests/G06/outputs/attempt_01/inputs.json"))
    f = g06["scenarios"][0]["fields"]
    dims = {k: v["value"] for k, v in f.items() if v["class"] != "ENGINE_DEFAULT" and v["value"] is not None}
    prov = {k: {"DRAWING_OBSERVED": "OBSERVED", "DRAWING_INFERRED": "INFERRED"}.get(v["class"], "OBSERVED")
            for k, v in f.items() if k in dims}
    out.append({"id": "G06_locked_S1", "case": "G06", "label": "Drilled pier footing - RBP", "dims": dims, "provenance": prov})
    for cf in sorted((VP / "benchmark/gauntlet/success_regression/cases").glob("SR0*.json")):
        c = json.load(open(cf))
        for sc in c["scenarios"]:
            out.append({"id": f"{c['case_id'][:4]}_{sc['id']}", "case": c["case_id"], "label": "Drilled pier cage",
                        "dims": dict(sc["engine_inputs"])})
    return out


LEGS = ["a", "b", "c", "d", "e", "f", "g", "o", "k", "j", "r"]
FAB = {"mark", "size", "qty", "length_in", "shape", "bend_type", *[f"leg_{L}_in" for L in LEGS]}


def compare(classic_rows, pro_recs):
    """Field-by-field: Classic raw row vs PRO final record (by position: engine order, PRO keeps it)."""
    from src.rebar_calculator import _length_text_to_inches as L
    out = []
    by_mark = {}
    for r in pro_recs:
        by_mark.setdefault(r.get("bar_mark"), []).append(r)
    for c in classic_rows:
        p = (by_mark.get(c["mark"]) or [None])[0]
        res = {"mark": c["mark"], "fields": {}}
        if p is None:
            res["fields"] = {k: "LOST" for k in c}
            out.append(res)
            continue
        pay = (p.get("classic_engine_row") or {}).get("row") or {}
        for k, v in c.items():
            if pay.get(k) != v:
                res["fields"][k] = "LOST" if k not in pay else "CHANGED"
                continue
            # payload identical; also check the legacy column view
            legacy = {"mark": p.get("bar_mark"), "size": p.get("bar_size"), "qty": int(p.get("quantity") or 0),
                      "length_in": L(p.get("cut_length_final")), "notes": p.get("description"), "ref": p.get("location"),
                      "bend_type": p.get("bend_chart_type") or "",
                      "leg_a_in": L(p.get("dim_a")), "leg_b_in": L(p.get("dim_b")), "leg_c_in": L(p.get("dim_c")),
                      "leg_g_in": L(p.get("dim_g"))}
            if k in ("mark", "size", "qty", "notes", "ref", "bend_type"):
                res["fields"][k] = "IDENTICAL" if legacy[k] == v else "PRESERVED_EQUIVALENT"
            elif k == "length_in":
                res["fields"][k] = "IDENTICAL" if legacy[k] == v else ("PRESERVED_EQUIVALENT" if abs(legacy[k] - v) <= 0.125 else "CHANGED")
            elif k in ("leg_a_in", "leg_c_in", "leg_g_in", "leg_b_in"):
                if v is None:
                    res["fields"][k] = "NOT_APPLICABLE" if (legacy[k] is None or (k == "leg_b_in" and c["shape"] == "Str")) else "CHANGED"
                else:
                    res["fields"][k] = "IDENTICAL" if legacy[k] == v else ("PRESERVED_EQUIVALENT" if abs(legacy[k] - v) <= 0.125 else "CHANGED")
            elif k.startswith("leg_"):
                res["fields"][k] = "NOT_APPLICABLE" if v is None else "PRESERVED_EQUIVALENT"   # payload only
            else:  # shape, source_rule, review_flag, rule_mark
                res["fields"][k] = "PRESERVED_EQUIVALENT"
        out.append(res)
    return out


def _ftin(ft):
    tot = round(float(ft) * 12)
    return f"{tot // 12}-{tot % 12}"


def main():
    scs = scenarios()
    for sc in scs:   # the old calculator path needs structure dims (as the gauntlet's direct_dims)
        sc["structure_dims"] = {"length": _ftin(sc["dims"]["cage_depth_ft"]), "width": _ftin(sc["dims"]["hole_diameter_ft"])}
    up = {r["id"]: r for r in child(UP_CHILD, UP, scs, UP)}
    after = {r["id"]: r for r in child(PRO_CHILD, VP, scs, VP)}
    before = {r["id"]: r for r in child(PRO_CHILD, BEFORE, scs, BEFORE)}
    results = []
    for sc in scs:
        u, a, b = up[sc["id"]], after[sc["id"]], before[sc["id"]]
        cmp = compare(u["rows"], a["records"])
        counts = {}
        for row in cmp:
            for k, v in row["fields"].items():
                counts[v] = counts.get(v, 0) + 1
        def brief(recs):
            return [{"mark": r.get("bar_mark"), "size": r.get("bar_size"), "qty": r.get("quantity"),
                     "cut": r.get("cut_length_final"), "shape": r.get("bar_shape"), "bend": r.get("bend_chart_type"),
                     "A": r.get("dim_a"), "B": r.get("dim_b"), "C": r.get("dim_c"), "G": r.get("dim_g"),
                     "review": r.get("needs_review")} for r in recs]
        results.append({"id": sc["id"], "case": sc["case"], "inputs": sc["dims"],
                        "classic": [{k: v for k, v in r.items() if v not in (None, "")} for r in u["rows"]],
                        "classic_weight_lb": u["weight_lb"],
                        "after": brief(a["records"]), "after_error": a["error"],
                        "before": brief(b["records"]), "before_error": b["error"],
                        "after_weight_lb": round(sum((r.get("classic_engine_row") or {}).get("weight_lb") or 0 for r in a["records"]), 1),
                        "rowcount": {"classic": len(u["rows"]), "after": len(a["records"]), "before": len(b["records"])},
                        "field_comparison": cmp, "field_counts": counts})
    (HERE / "replay_results.json").write_text(json.dumps(results, indent=1, default=str))
    for r in results:
        print(r["id"], "rows C/A/B", r["rowcount"], "counts", r["field_counts"], "wt", r["classic_weight_lb"], r["after_weight_lb"])
        for x in r["before"]: print("   BEFORE", x)
        for x in r["after"]: print("   AFTER ", x)


if __name__ == "__main__":
    main()
