"""ENGINE CEILING via the existing vbench harness (unchanged): verified gold drawing
facts -> CNStruct Classic engine (RebarGenerator api._generate_bars). Answers "can the
engineering logic solve it when understanding is already correct?" — it says NOTHING
about whether Vista can read the drawing. Needs RebarGenerator's dependencies.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

FIELD_MAP = {"size": "size", "qty": "qty", "length": "length", "shape": "shape", "legs": "legs", "mark": "mark"}


def run_case(case: Dict[str, Any], out_dir: Path) -> Dict[str, Any]:
    """Runs vbench in a SEPARATE interpreter: RebarGenerator's `vistadetail` package must
    not collide with VistaProgram's vendored copy already imported by other modes."""
    import json as _json
    import subprocess
    import sys
    from .common import BENCH, read_json
    ex = case["engine_ceiling_example"]
    out_dir.mkdir(parents=True, exist_ok=True)
    code = ("import sys; from pathlib import Path; from vbench import zero_api; zero_api.install(); "
            "from vbench.run import run_example; run_example(sys.argv[1], 'engine_ceiling', Path(sys.argv[2]))")
    p = subprocess.run([sys.executable, "-c", code, ex, str(out_dir)], cwd=BENCH, capture_output=True, text=True,
                       env={k: v for k, v in __import__("os").environ.items() if k != "PYTHONPATH"} | {"MPLBACKEND": "Agg"})
    r = read_json(out_dir / ex / "result.json")
    if p.returncode != 0 or r is None:
        raise ImportError((p.stderr or p.stdout)[-1500:])
    fams, extras = [], []
    dims: Dict[str, Dict[str, int]] = {}

    def bump(k, ok):
        d = dims.setdefault(k, {"ok": 0, "n": 0})
        d["n"] += 1
        d["ok"] += 1 if ok else 0

    for d in r["diff"]:
        if d["expected"] is None:
            extras.append(r["vista_rows"][d["predicted"]])
            continue
        e = r["expected_rows"][d["expected"]]
        primary = d.get("row_scoring", "SCORABLE") == "SCORABLE"
        found = d["predicted"] is not None
        wrong = []
        for k, v in (d.get("fields") or {}).items():
            sc = (d.get("meta") or {}).get(k, {}).get("scoring", "SCORABLE")
            if sc != "SCORABLE" or v == "NOT_COMPARABLE":
                continue
            ok = v in ("MATCH", "LENGTH_ROUNDING")
            if primary:
                bump(FIELD_MAP.get(k, k), ok)
            if not ok:
                wrong.append(k)
        if primary:
            bump("family", found and not wrong)
            if not found:
                for k in ("size", "qty", "length", "shape"):
                    if (e.get("scoring") or {}).get(k, "SCORABLE") == "SCORABLE":
                        bump(k, False)
        fams.append({"family_id": f"F{d['expected'] + 1:02d}", "label": e.get("notes"), "primary": primary,
                     "found": found, "correct": (found and not wrong) if primary else None, "fields": d.get("fields"),
                     "wrong_scorable": wrong, "expected": {k: e.get(k) for k in ("mark", "size", "qty", "length_in", "shape")},
                     "vista": r["vista_rows"][d["predicted"]] if found else None,
                     "causes": d.get("causes"), "failure_classes": d.get("failure_classes"),
                     "earliest_wrong_stage": None if (found and not wrong) else "ENGINE",
                     "root_cause": None if (found and not wrong) else ("FAMILY_MISSING" if not found else
                                                                       {"qty": "QTY_RULE", "length": "CUT_LENGTH", "shape": "SHAPE_WRONG",
                                                                        "legs": "BEND_DIMENSIONS", "size": "OTHER", "mark": "MARK_RECOVERY"}.get(wrong[0], "OTHER"))})
    n, ok = dims.get("family", {}).get("n", 0), dims.get("family", {}).get("ok", 0)
    status = "PASS" if n and ok == n and not extras else ("FAIL" if ok < n * 0.5 else "PARTIAL")
    return {"case_id": case["case_id"], "mode": "ENGINE_CEILING", "status": status, "vbench_status": r["status"],
            "engine": r["engine"], "families": fams, "dims": dims, "extras": extras, "hallucinated_rows": len(extras),
            "vbench_correctness": r["metrics"]["correctness"], "failure_classes": r["failure_classes"],
            "gold_review_status": r["gold_review_status"], "artifact": str(out_dir / ex / "result.json")}
