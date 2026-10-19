"""Run summaries and BEFORE -> AFTER deltas. Only aggregates what the gold supports;
a dimension with no scorable observations is absent, never 0% or 100%."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import HISTORY, RUNS, read_json

E2E_MODES = ("SUBSCRIPTION_ASSISTED", "VISTA_E2E", "EXPERIMENTAL_VISTA")


def load_run(run_id: str) -> Dict[str, Any]:
    d = RUNS / run_id
    run = read_json(d / "run.json") or {}
    res: Dict[str, Dict[str, Any]] = {}
    for f in sorted((d / "results").glob("*/*.json")):
        res.setdefault(f.parent.name, {})[f.stem] = read_json(f)
    run["results"] = res
    return run


def _pct(ok, n):
    return None if not n else round(100.0 * ok / n, 1)


def summarize(run: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for mode, cases in run.get("results", {}).items():
        s: Dict[str, Any] = {"cases": len(cases), "status": {}, "dims": {}, "families": {"ok": 0, "n": 0},
                             "hallucinated": 0, "human_decisions": 0, "fingerprints": {}, "root_causes": {},
                             "stages": {}, "cost_usd": 0.0, "seconds": 0.0}
        for cid, r in cases.items():
            st = r.get("status", "?")
            s["status"][st] = s["status"].get(st, 0) + 1
            if mode == "DOWNSTREAM_FIDELITY":
                s.setdefault("rows", {"truth": 0, "preserved": 0, "corrupted": 0})
                s["rows"]["truth"] += r.get("truth_rows", 0)
                s["rows"]["preserved"] += r.get("preserved_rows", 0)
                s["rows"]["corrupted"] += r.get("corrupted_rows", 0)
                for k, v in (r.get("fingerprint_counts") or {}).items():
                    s["fingerprints"][k] = s["fingerprints"].get(k, 0) + v
                for k, v in (r.get("earliest_wrong_stage_counts") or {}).items():
                    s["stages"][k] = s["stages"].get(k, 0) + v
                for row in r.get("rows", []):
                    if row.get("root_cause"):
                        s["root_causes"][row["root_cause"]] = s["root_causes"].get(row["root_cause"], 0) + 1
            for k, v in (r.get("dims") or {}).items():
                d = s["dims"].setdefault(k, {"ok": 0, "n": 0})
                d["ok"] += v["ok"]
                d["n"] += v["n"]
            fam = (r.get("dims") or {}).get("family")
            if fam:
                s["families"]["ok"] += fam["ok"]
                s["families"]["n"] += fam["n"]
            s["hallucinated"] += int(r.get("hallucinated_rows") or 0)
            for f in r.get("families", []):
                if f.get("root_cause") and f.get("primary"):
                    s["root_causes"][f["root_cause"]] = s["root_causes"].get(f["root_cause"], 0) + 1
                if f.get("earliest_wrong_stage") and f.get("primary"):
                    s["stages"][f["earliest_wrong_stage"]] = s["stages"].get(f["earliest_wrong_stage"], 0) + 1
                if f.get("primary") and f.get("correct") is False:
                    s["human_decisions"] += 1
            c = r.get("cost") or {}
            s["cost_usd"] += float(c.get("usd") or 0)
            s["seconds"] += float(r.get("seconds") or 0)
        s["dims_pct"] = {k: _pct(v["ok"], v["n"]) for k, v in s["dims"].items()}
        s["families_pct"] = _pct(s["families"]["ok"], s["families"]["n"])
        s["complete_structures"] = {"ok": s["status"].get("PASS", 0),
                                    "n": sum(v for k, v in s["status"].items() if k not in ("NOT_SCORED", "BLOCKED", "GOLD_REVIEW", "PENDING_ANSWERS"))}
        out[mode] = s
    return out


def _keyed(run: Dict[str, Any]) -> Dict[tuple, bool]:
    """(mode, case, item) -> correct?  Items are families (scored modes) or engine rows (DF)."""
    k: Dict[tuple, bool] = {}
    for mode, cases in run.get("results", {}).items():
        for cid, r in cases.items():
            if mode == "DOWNSTREAM_FIDELITY":
                for i, row in enumerate(r.get("rows", [])):
                    t = row["truth"]
                    k[(mode, cid, f"{i}:{t.get('mark')}:{t.get('size')}:{t.get('qty')}")] = bool(row.get("preserved"))
            else:
                for f in r.get("families", []):
                    if f.get("primary"):
                        k[(mode, cid, f["family_id"])] = bool(f.get("correct"))
    return k


def _fp_instances(run: Dict[str, Any]) -> set:
    inst = set()
    for cid, r in (run.get("results", {}).get("DOWNSTREAM_FIDELITY") or {}).items():
        for i, row in enumerate(r.get("rows", [])):
            for fp in row.get("fingerprints", []):
                inst.add((cid, i, fp))
    return inst


def delta(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    sb, sa = summarize(before), summarize(after)
    kb, ka = _keyed(before), _keyed(after)
    common = set(kb) & set(ka)
    fixed = sorted(k for k in common if not kb[k] and ka[k])
    regressed = sorted(k for k in common if kb[k] and not ka[k])
    still = sorted(k for k in common if not kb[k] and not ka[k])
    fb, fa = _fp_instances(before), _fp_instances(after)
    modes = {}
    for m in sorted(set(sb) | set(sa)):
        b, a = sb.get(m, {}), sa.get(m, {})
        dims = {}
        for d in sorted(set(b.get("dims_pct", {})) | set(a.get("dims_pct", {}))):
            pb, pa = b.get("dims_pct", {}).get(d), a.get("dims_pct", {}).get(d)
            dims[d] = {"before": pb, "after": pa, "delta": None if pb is None or pa is None else round(pa - pb, 1)}
        modes[m] = {"families_before": b.get("families"), "families_after": a.get("families"), "dims": dims,
                    "complete_before": b.get("complete_structures"), "complete_after": a.get("complete_structures"),
                    "hallucinated": [b.get("hallucinated"), a.get("hallucinated")],
                    "human_decisions": [b.get("human_decisions"), a.get("human_decisions")]}
        if m == "DOWNSTREAM_FIDELITY":
            modes[m]["corrupted_rows"] = [(b.get("rows") or {}).get("corrupted"), (a.get("rows") or {}).get("corrupted")]
    hb = ((before.get("freeze") or {}).get("hashes") or {})
    ha = ((after.get("freeze") or {}).get("hashes") or {})
    presentation = {"gauntlet/dashboard.py", "gauntlet/run.py", "gauntlet/compare.py", "gauntlet/blind.py"}
    fb_ = {k: v for k, v in ((hb.get("benchmark_code") or {}).get("files") or {}).items() if k not in presentation}
    fa_ = {k: v for k, v in ((ha.get("benchmark_code") or {}).get("files") or {}).items() if k not in presentation}
    same_code = fb_ == fa_   # only scoring-relevant benchmark code counts
    same_gold = all((hb.get(k) or {}) == (ha.get(k) or {}) for k in ("gauntlet_gold", "benchmark_expected")) and hb.get("gauntlet_manifest") == ha.get("gauntlet_manifest")
    same_gold = same_gold and hb.get("gauntlet_gold_confidence") == ha.get("gauntlet_gold_confidence")
    bc = (before.get("freeze") or {}).get("vista", {}).get("short")
    ac = (after.get("freeze") or {}).get("vista", {}).get("short")
    vista_same = bc == ac and (not hb.get("production_code") or not ha.get("production_code")
                               or hb["production_code"] == ha["production_code"])
    method_same = same_code and same_gold
    cause = ("NONE" if vista_same and method_same else "VISTA_CHANGED" if method_same else
             "METHODOLOGY_CHANGED" if vista_same else "VISTA_AND_METHODOLOGY_CHANGED")
    return {"before": before.get("run_id"), "after": after.get("run_id"),
            "benchmark_code_same": same_code, "gold_same": same_gold, "vista_same": vista_same,
            "change_cause": cause,
            "methodology_before": (before.get("freeze") or {}).get("gauntlet_version"),
            "methodology_after": (after.get("freeze") or {}).get("gauntlet_version"),
            "before_commit": (before.get("freeze") or {}).get("vista", {}).get("short"),
            "after_commit": (after.get("freeze") or {}).get("vista", {}).get("short"),
            "modes": modes, "fixed": [list(x) for x in fixed], "regressed": [list(x) for x in regressed],
            "still_broken": len(still), "comparable_items": len(common),
            "known_failures_fixed": sorted(list(x) for x in fb - fa),
            "new_known_failures": sorted(list(x) for x in fa - fb)}


def history() -> List[Dict[str, Any]]:
    out = []
    if HISTORY.exists():
        for line in HISTORY.read_text().splitlines():
            if line.strip():
                try:
                    import json
                    out.append(json.loads(line))
                except Exception:
                    pass
    return out


def previous_run_id(current: str, modes: List[str]) -> Optional[str]:
    prev = None
    for h in history():
        if h["run_id"] == current:
            break
        if set(modes) & set(h.get("modes", [])):
            prev = h["run_id"]
    return prev


def format_delta(d: Dict[str, Any]) -> str:
    L = [f"BEFORE {d['before']} ({d['before_commit']})  ->  AFTER {d['after']} ({d['after_commit']})",
         f"  change cause: {d.get('change_cause')}  (methodology {d.get('methodology_before')} -> {d.get('methodology_after')})"]
    if not d.get("benchmark_code_same", True):
        L.append("  WARNING: benchmark code changed between these runs - part of the delta may be the benchmark, not Vista")
    if not d.get("gold_same", True):
        L.append("  WARNING: gold/manifest changed between these runs")
    for m, v in d["modes"].items():
        L.append(f"  [{m}]")
        fb, fa = v.get("families_before") or {}, v.get("families_after") or {}
        if fb.get("n") or fa.get("n"):
            L.append(f"    families correct: {fb.get('ok', 0)}/{fb.get('n', 0)} -> {fa.get('ok', 0)}/{fa.get('n', 0)}")
        for dim, x in v["dims"].items():
            if dim == "family":
                continue
            fmt = lambda p: "n/a" if p is None else f"{p:.0f}%"
            dd = "" if x["delta"] is None else f" ({x['delta']:+.0f} pts)"
            L.append(f"    {dim:9}: {fmt(x['before'])} -> {fmt(x['after'])}{dd}")
        if "corrupted_rows" in v:
            L.append(f"    downstream corrupted rows: {v['corrupted_rows'][0]} -> {v['corrupted_rows'][1]}")
    L.append(f"  fixed: {len(d['fixed'])}   regressions: {len(d['regressed'])}   still broken: {d['still_broken']}")
    L.append(f"  known failure instances fixed: {len(d['known_failures_fixed'])}   new: {len(d['new_known_failures'])}")
    for r in d["regressed"][:20]:
        L.append(f"    REGRESSION {r}")
    return "\n".join(L)
