"""Cage scoreboard command ($0, no model calls).

    python -m benchmark.cage_scoreboard run --jobs PRIVATE/jobs.json --label LABEL [--skip-replay]
    python -m benchmark.cage_scoreboard save-baseline --jobs PRIVATE/jobs.json --label LABEL

Run from a worktree root: the replay uses that worktree's code. Everything written goes next to the
private jobs file (0600). Exit 0 = ok, 1 = more released-wrong rows than the baseline, 2 = a replay
missed the cache (incomplete; nothing was paid).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .replay import ForeignDir, claim_dir, gauntlet_runs, load_jobs, replay_cached, replay_gauntlet
from .score import cause_counts, drift, ready_set, score_job, totals

SETS = ("jobs", "gauntlet")


def _private_write(path: Path, text: str) -> None:
    path.write_text(text)
    os.chmod(path, 0o600)


def _rows(barlist: Optional[Path]) -> List[Dict[str, Any]]:
    if not barlist or not Path(barlist).exists():
        return []
    with Path(barlist).open(newline="") as fh:
        return list(csv.DictReader(fh))


def _collect(jobs: Dict[str, Any], base: Path, label: str, skip_replay: bool) -> Dict[str, Any]:
    out_dir = base / "runs" / label
    if skip_replay:
        out_dir.mkdir(parents=True, exist_ok=True)
    else:
        claim_dir(out_dir)
    lines: List[Dict[str, Any]] = []
    ready: Dict[str, List[List[str]]] = {}
    status: Dict[str, str] = {}
    piers = {"jobs": 0, "gauntlet": 0}
    for job in jobs.get("cached_jobs", []):
        if skip_replay:
            bl = out_dir / job["case"] / ("barlist.csv" if job.get("recording") else "vista_out/barlist.csv")
            res = {"status": "OK" if bl.exists() else "REFUSED", "barlist": bl if bl.exists() else None}
        else:
            script = jobs.get("replay_pipeline")
            res = replay_cached(job, out_dir, replay_script=Path(script) if script else None)
        status[job["case"]] = res["status"]
        rows = _rows(res["barlist"])
        ready[job["case"]] = sorted(map(list, ready_set(rows)))
        lines += [{**l, "set": "jobs"} for l in score_job(job["case"], rows, jobs["gold"][job["case"]])]
        piers["jobs"] += int(job.get("piers", 1))
    g = jobs.get("gauntlet")
    if g:
        runs = gauntlet_runs(g, label) if skip_replay else replay_gauntlet(g, label, Path.cwd())
        for r in runs:
            if r.get("missing"):
                status[r["run"]] = "MISSING_RUN"
            rows = _rows(r["barlist"])
            ready[r["run"]] = sorted(map(list, ready_set(rows)))
            if r["case"] in jobs["gold"]:
                lines += [{**l, "set": "gauntlet"} for l in score_job(r["run"], rows, jobs["gold"][r["case"]])]
                piers["gauntlet"] += int(g.get("piers", {}).get(r["case"], 1))
    return {"lines": lines, "ready": ready, "status": status, "piers": piers,
            "totals": {s: totals([l for l in lines if l["set"] == s], piers[s]) for s in SETS}}


def _fmt(t: Dict[str, Any]) -> str:
    return " ".join(f"{k}={v}" for k, v in t.items())


def cmd_run(a: argparse.Namespace) -> int:
    jobs_path = Path(a.jobs)
    base = jobs_path.parent
    jobs = load_jobs(jobs_path)
    try:
        res = _collect(jobs, base, a.label, a.skip_replay)
    except ForeignDir as exc:
        print("STOP:", exc)
        return 2
    misses = sorted(j for j, st in res["status"].items() if st in ("CACHE_MISS", "MISSING_RUN"))
    keys = ["set", "job", "fam", "state", "pro_qty", "pro_len", "gold_qty", "gold_len", "restrict", "disputed"]
    score_csv = base / f"score_{a.label}.csv"
    with score_csv.open("w", newline="") as fh:
        w = csv.DictWriter(fh, keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(res["lines"])
    os.chmod(score_csv, 0o600)
    summary = {"label": a.label, "incomplete": bool(misses), "totals": res["totals"], "ready": res["ready"],
               "states": {f"{l['set']}|{l['job']}|{l['fam']}": l["state"] for l in res["lines"]}}
    _private_write(base / f"summary_{a.label}.json", json.dumps(summary, indent=1))

    by_job: Dict[str, Dict[str, int]] = {}
    for l in res["lines"]:
        if l["set"] == "jobs":
            c = by_job.setdefault(l["job"], {})
            c[l["state"]] = c.get(l["state"], 0) + 1
    for job, c in sorted(by_job.items()):
        print(f"  {job:<10} {res['status'].get(job, '')} {dict(sorted(c.items()))}")
    for s in SETS:
        print(f"{s:<9} {_fmt(res['totals'][s])}")
    cf = base / "causes.csv"
    if cf.exists():
        with cf.open(newline="") as fh:
            print("causes:", cause_counts(res["lines"], list(csv.DictReader(fh))))
    if misses:
        print("INCOMPLETE, not replayed (nothing paid):", ", ".join(f"{j} {res['status'][j]}" for j in misses))

    code = 2 if misses else 0
    bf = base / "baseline.json"
    if not bf.exists():
        print("no baseline (save one with save-baseline)")
        return code
    b = json.loads(bf.read_text())
    print(f"vs baseline {b['label']}:")
    for k in sorted(set(summary["states"]) | set(b["states"])):
        old, new = b["states"].get(k, "-"), summary["states"].get(k, "-")
        if old != new:
            print(f"  {k}: {old} -> {new}")
    to_sets = lambda d: {k: set(map(tuple, v)) for k, v in d.items()}
    for line in drift(to_sets(summary["ready"]), to_sets(b["ready"])):
        print("  " + line)
    worse = [s for s in SETS if res["totals"][s]["released_wrong"] > b["totals"].get(s, {}).get("released_wrong", 0)]
    bad = ("WRONG_READY", "STRAY_READY")
    newly = sorted(k for k, st in summary["states"].items() if st in bad and b["states"].get(k) != st)
    if worse:
        print("FAIL: released_wrong went up in", ", ".join(worse))
    if newly:
        print("FAIL: newly released wrong:", ", ".join(newly))
    if worse or newly:
        return 1
    return code


def _run_dir(jobs: Dict[str, Any], base: Path, label: str, line: Dict[str, str]) -> Path:
    if line["set"] == "jobs":
        job = next(j for j in jobs.get("cached_jobs", []) if j["case"] == line["job"])
        d = base / "runs" / label / line["job"]
        return d if job.get("recording") else d / "vista_out"
    return Path(jobs["gauntlet"]["run_all"]).parent / "runs" / label / line["job"]


def _pdf_of(jobs: Dict[str, Any], line: Dict[str, str]) -> Optional[str]:
    if line["set"] == "jobs":
        return next((j["input"] for j in jobs.get("cached_jobs", []) if j["case"] == line["job"]), None)
    rf = Path(jobs["gauntlet"]["run_all"]).parent / "runs.json"
    runs = json.loads(rf.read_text()) if rf.exists() else []
    return next((r.get("pdf") for r in runs if r.get("name") == line["job"]), None)


def _text_chars(pdf: Optional[str]) -> Optional[int]:
    if not pdf or not Path(pdf).exists():
        return None
    try:
        import fitz
        with fitz.open(pdf) as doc:
            return len(doc[0].get_text().strip())
    except Exception:
        return None


def _params_reads(run_dir: Path) -> List[str]:
    """Each cage field the reader filled (last read of the page): value and the printed text it quoted."""
    last: Dict[str, Any] = {}
    for rp in sorted(run_dir.glob("debug/calls/*/response_normalized.json")):
        data = json.loads(rp.read_text())
        for st in (data.get("structures") or []) if isinstance(data, dict) else []:
            if isinstance(st, dict) and isinstance(st.get("cage_params"), dict):
                last = st["cage_params"]
    out = []
    for k, v in last.items():
        if isinstance(v, dict):
            out.append(f"{k}={v.get('value', v.get('bar_size', ''))!s} | {str(v.get('verbatim', ''))[:90]}")
        elif isinstance(v, list):
            out.append(f"{k}=[{len(v)}] " + "; ".join(str(x.get('verbatim', ''))[:60] for x in v if isinstance(x, dict))[:160])
        elif v not in (None, ""):
            out.append(f"{k}={str(v)[:90]}")
    return out


def _investigation(run_dir: Path) -> List[str]:
    f = run_dir / "cage_investigation.json"
    if not f.exists():
        return []
    data = json.loads(f.read_text())
    pages = data if isinstance(data, list) else [data]
    return [f"{i.get('severity', '')} {i.get('check', '')}: {str(i.get('question') or i.get('statement') or '')[:140]}"
            for pg in pages if isinstance(pg, dict) for i in (pg.get("findings") or []) if isinstance(i, dict)]


def cmd_explain(a: argparse.Namespace) -> int:
    """Terminal only: what the reader saw for every value that is not right."""
    jobs_path = Path(a.jobs)
    base = jobs_path.parent
    jobs = json.loads(jobs_path.read_text())
    score_csv = base / f"score_{a.label}.csv"
    if not score_csv.exists():
        print(f"no run for label {a.label}; run it first")
        return 2
    with score_csv.open(newline="") as fh:
        lines = [l for l in csv.DictReader(fh) if not l["state"].startswith("RIGHT")]
    seen = set()
    for l in lines:
        print(f"== {l['job']} {l['fam']} {l['state']}  pro: {l['pro_qty']} @ {l['pro_len'] or '-'}  "
              f"estimator: {l['gold_qty']} @ {l['gold_len'] or '-'}  disputed={l['disputed']}")
        if l["restrict"]:
            print("   held by:", l["restrict"])
        if l["job"] in seen:
            continue
        seen.add(l["job"])
        d = _run_dir(jobs, base, a.label, l)
        print(f"   page text chars: {_text_chars(_pdf_of(jobs, l))} (under 200 = scanned)")
        for s in _params_reads(d):
            print("   read:", s)
        for s in _investigation(d):
            print("   check:", s)
    return 0


def cmd_save_baseline(a: argparse.Namespace) -> int:
    base = Path(a.jobs).parent
    src = base / f"summary_{a.label}.json"
    if not src.exists():
        print(f"no run for label {a.label}; run it first")
        return 2
    if json.loads(src.read_text()).get("incomplete"):
        print(f"run {a.label} is incomplete (missed replays); not saved as baseline")
        return 2
    _private_write(base / "baseline.json", src.read_text())
    print("baseline =", a.label)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="python -m benchmark.cage_scoreboard")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--jobs", required=True)
    r.add_argument("--label", required=True)
    r.add_argument("--skip-replay", action="store_true")
    r.set_defaults(fn=cmd_run)
    s = sub.add_parser("save-baseline")
    s.add_argument("--jobs", required=True)
    s.add_argument("--label", required=True)
    s.set_defaults(fn=cmd_save_baseline)
    e = sub.add_parser("explain")
    e.add_argument("--jobs", required=True)
    e.add_argument("--label", required=True)
    e.set_defaults(fn=cmd_explain)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
