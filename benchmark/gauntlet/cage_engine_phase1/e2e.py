"""PRO end-to-end for a cage: caltrans_params → dispatcher → calculator → BarRecord (zero API)."""
import copy, json, sys, logging
logging.disable(logging.WARNING)
sys.path.insert(0, ".")

def run_pro(dims, label="Drilled pier cage", provenance=None):
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    from src.bar_takeoff import convert_barlist_to_records
    cp = {"plan_code": "CAGE_DRILLED_PIER", **dims}
    if provenance:
        cp["_provenance"] = provenance
    struct = {"structure_label": label, "structure_ref": "P", "page_number": 1,
              "caltrans_params": cp, "dimensions": {}, "rebar_callouts": []}
    out = apply_parametric_solvers({"job_id": "cage_p1", "structures": [struct]}, None)
    callouts = out["structures"][0].get("rebar_callouts") or []
    barlist = generate_full_barlist(copy.deepcopy(out))
    recs = convert_barlist_to_records(copy.deepcopy(barlist), "cage_p1", 1)
    return callouts, barlist, recs

if __name__ == "__main__":
    dims = json.loads(sys.argv[1])
    co, bl, recs = run_pro(dims)
    for r in recs:
        d = r.model_dump()
        c = d.pop("classic_engine_row") or {}
        print(d["bar_mark"], d["bar_size"], d["quantity"], d["cut_length_final"], d["bar_shape"], d["bend_chart_type"],
              "A", d["dim_a"], "B", d["dim_b"], "C", d["dim_c"], "G", d["dim_g"], "| review:", d["needs_review"], (d["needs_review_reason"] or "")[:160])
        print("   classic:", {k: v for k, v in (c.get("row") or {}).items() if v not in (None, "")})
