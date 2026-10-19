"""SUCCESS_REGRESSION runner — replays the frozen Cowork cage workflow.

What it does (and nothing more):
  1. Verifies each source PDF is byte-identical to the one the workflow read (sha256).
  2. Replays the FROZEN engine inputs (the parameters the model extracted on 2026-10-04)
     through RebarGenerator's Classic engine entry point
         vistadetail.engine.calculator.generate_barlist(template, params, ReasoningLogger(None), call_ai=False)
     in a child process whose import path is RebarGenerator ONLY. (VistaProgram vendors an
     older, different copy of vistadetail; importing that one would not reproduce the runs.)
  3. Checks four tiers per scenario:
       DRAWING_FACT      must PASS — sizes/counts/spacing/cover that the drawing states
       ARITHMETIC        must PASS — independent re-computation of ring length and weight
       CHARACTERIZATION  MATCH or CHANGED — frozen engine output from 2026-10-04 (NOT gold)
       KNOWN_WARNING     PRESENT or ABSENT — tracked fingerprints (expected PRESENT until fixed)
  4. Writes results/latest.json and results/<utc>.json.

It never calls a model, never reads gold, and never modifies production code.
Run:  python3 benchmark/gauntlet/success_regression/run_success_regression.py   (from VistaProgram/)
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VISTASTEEL = HERE.parents[3]                     # .../VistaSteel
CNSTRUCT = Path(os.environ.get("CNSTRUCT_REPO", VISTASTEEL / "RebarGenerator"))
ASTM_LB_FT = {"#3": 0.376, "#4": 0.668, "#5": 1.043, "#6": 1.502, "#7": 2.044, "#8": 2.670}
BAR_DIA = {"#3": 0.375, "#4": 0.5, "#5": 0.625, "#6": 0.75}

CHILD = r'''
import io, contextlib, json, re, sys
sys.path.insert(0, sys.argv[1])
import vistadetail
assert all(p.startswith(sys.argv[1]) for p in vistadetail.__path__), list(vistadetail.__path__)
from vistadetail.engine.templates import cage
from vistadetail.engine.calculator import generate_barlist, barlist_total_weight_lb
from vistadetail.engine.reasoning_logger import ReasoningLogger
req = json.loads(sys.stdin.read())
out = []
for sc in req:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        bars = generate_barlist(cage.TEMPLATE, dict(sc["engine_inputs"]), ReasoningLogger(None), call_ai=False)
    log = re.sub(r"\x1b\[[0-9;]*m", "", buf.getvalue())
    out.append({"id": sc["id"], "template": cage.TEMPLATE.name, "template_version": cage.TEMPLATE.version,
                "engine_file": cage.__file__, "log": log,
                "bars": [dict(vars(b)) for b in bars], "weight_lb": barlist_total_weight_lb(bars)})
print(json.dumps(out, default=str))
'''


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def git(*a):
    r = subprocess.run(["git", "-C", str(CNSTRUCT), *a], capture_output=True, text=True)
    return r.stdout.strip()


def run_engine(scenarios):
    r = subprocess.run([sys.executable, "-c", CHILD, str(CNSTRUCT)], input=json.dumps(scenarios),
                       capture_output=True, text=True, cwd=str(CNSTRUCT), env={"PATH": os.environ.get("PATH", ""), "NO_COLOR": "1", "COLUMNS": "200"})
    if r.returncode:
        raise RuntimeError(r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def by_rule(bars):
    return {b["rule_mark"]: b for b in bars}


def check_drawing(sc, out):
    res = []
    b = by_rule(out["bars"])
    for c in sc["drawing_fact_checks"]:
        row = b.get(c["rule_mark"])
        if row is None:
            res.append({**c, "status": "FAIL", "got": "row missing"})
            continue
        if c["kind"] == "equals":
            got = row.get(c["field"])
            ok = got == c["value"]
        elif c["kind"] == "notes_contains":
            got = row.get("notes", "")
            ok = c["value"] in got
        elif c["kind"] == "od_from_cover":
            od = row.get("leg_o_in") or row.get("leg_c_in")
            want = c["hole_diameter_in"] - 2 * c["cover_in"]
            got, ok = od, od is not None and abs(od - want) < 0.01
        else:
            got, ok = None, False
        res.append({**c, "status": "PASS" if ok else "FAIL", "got": got})
    return res


def check_arith(out):
    res = []
    for row in out["bars"]:
        if row["shape"] == "Rng":
            od = row.get("leg_o_in") or row.get("leg_c_in")
            lap = row.get("leg_k_in") or 36.0
            hooks = (row.get("leg_a_in") or 0) + (row.get("leg_g_in") or 0) if row["bend_type"] == "T13" else 0
            want = math.pi * od + lap + hooks
            res.append({"id": f"{row['rule_mark']}_ring_length", "status": "PASS" if abs(want - row["length_in"]) < 0.01 else "FAIL",
                        "want": round(want, 3), "got": round(row["length_in"], 3), "rule": "pi*OD + lap (+ 2 hooks for T13)"})
    w = sum(ASTM_LB_FT[r["size"]] * r["length_in"] / 12 * r["qty"] for r in out["bars"])
    res.append({"id": "total_weight_astm", "status": "PASS" if abs(w - out["weight_lb"]) < 0.05 else "FAIL",
                "want": round(w, 2), "got": round(out["weight_lb"], 2), "rule": "sum(qty * len_ft * ASTM A615 nominal lb/ft)"})
    return res


def check_char(sc, out):
    ref = sc["reference_output"]
    cur = [{k: r[k] for k in ("rule_mark", "mark", "size", "qty", "shape", "bend_type")} | {"length_in": round(r["length_in"], 3)} for r in out["bars"]]
    same = cur == ref["bars"] and abs(round(out["weight_lb"], 1) - ref["weight_lb"]) < 0.05
    return {"status": "MATCH" if same else "CHANGED", "reference": ref, "current": {"bars": cur, "weight_lb": round(out["weight_lb"], 1)}}


LINGO_CHILD = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from vistadetail.engine.rules.cage_lingo import parse_cage_lingo
print(json.dumps(parse_cage_lingo(sys.stdin.read())))
'''


def lingo_probe(case):
    """Could Vista's own callout reader have produced the engine inputs from the verbatim drawing text?"""
    txt = case.get("verbatim_callout")
    if not txt:
        return None
    r = subprocess.run([sys.executable, "-c", LINGO_CHILD, str(CNSTRUCT)], input=txt, capture_output=True, text=True, cwd=str(CNSTRUCT))
    got = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 else {"error": r.stderr[-500:]}
    f = got.get("fields", {})
    want = case["lingo_should_yield"]
    misses = [k for k, v in want.items() if (not f.get(k) if v == "__present__" else f.get(k) != v)]
    return {"verbatim": txt, "parsed": got, "should_yield": want, "missed_or_wrong": misses,
            "could_replace_model_extraction": not misses}


def check_warn(sc, out, fps, probe=None):
    res = []
    for fid in sc["known_warnings"]:
        sig = fps[fid]["detector"]
        if sig["type"] == "log":
            present = all(x in out["log"] for x in sig["log_contains_all"])
        elif sig["type"] == "lingo":
            present = bool(probe and probe["missed_or_wrong"])
        else:
            present = False
        res.append({"fingerprint": fid, "status": "PRESENT" if present else "ABSENT"})
    return res


def main():
    fps = {json.loads(p.read_text())["fingerprint"]: json.loads(p.read_text()) for p in sorted((HERE / "fingerprints").glob("*.json"))}
    report = {"category": "SUCCESS_REGRESSION", "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
              "engine_repo": str(CNSTRUCT), "engine_commit": git("rev-parse", "HEAD"),
              "engine_dirty_files_under_vistadetail_engine": git("status", "--porcelain", "--", "vistadetail/engine").splitlines(),
              "python": sys.version.split()[0], "cases": []}
    for cp in sorted((HERE / "cases").glob("SR*.json")):
        case = json.loads(cp.read_text())
        pdf = VISTASTEEL / case["source_pdf"]["path"]
        pdf_ok = pdf.exists() and sha256(pdf) == case["source_pdf"]["sha256"]
        outs = {o["id"]: o for o in run_engine(case["scenarios"])}
        probe = lingo_probe(case)
        scen = []
        for sc in case["scenarios"]:
            o = outs[sc["id"]]
            d, a, c, w = check_drawing(sc, o), check_arith(o), check_char(sc, o), check_warn(sc, o, fps, probe)
            hard_fail = any(x["status"] == "FAIL" for x in d + a)
            status = "FAIL" if hard_fail else ("REVIEW" if c["status"] == "CHANGED" else "PASS")
            scen.append({"id": sc["id"], "label": sc["label"], "status": status, "drawing_fact": d, "arithmetic": a,
                         "characterization": c, "known_warnings": w, "engine_file": o["engine_file"],
                         "template": f'{o["template"]} v{o["template_version"]}'})
        cstat = "FAIL" if not pdf_ok or any(s["status"] == "FAIL" for s in scen) else ("REVIEW" if any(s["status"] == "REVIEW" for s in scen) else "PASS")
        report["cases"].append({"case_id": case["case_id"], "title": case["title"], "status": cstat, "pdf_hash_ok": pdf_ok,
                                "vista_callout_reader_probe": probe, "scenarios": scen})
    rd = HERE / "results"
    rd.mkdir(exist_ok=True)
    txt = json.dumps(report, indent=1, default=str)
    (rd / "latest.json").write_text(txt)
    (rd / f"{report['ran_at'].replace(':', '').replace('+0000', 'Z')}.json").write_text(txt)
    for c in report["cases"]:
        print(f'{c["case_id"]:42s} {c["status"]:7s} pdf_hash={"ok" if c["pdf_hash_ok"] else "MISMATCH"}')
        for s in c["scenarios"]:
            nd = sum(x["status"] == "PASS" for x in s["drawing_fact"]); na = sum(x["status"] == "PASS" for x in s["arithmetic"])
            print(f'   {s["id"]:28s} {s["status"]:7s} drawing {nd}/{len(s["drawing_fact"])}  arith {na}/{len(s["arithmetic"])}  '
                  f'char {s["characterization"]["status"]}  warnings {[w["fingerprint"]+":"+w["status"] for w in s["known_warnings"]]}')
    return 1 if any(c["status"] == "FAIL" for c in report["cases"]) else 0


if __name__ == "__main__":
    sys.exit(main())
