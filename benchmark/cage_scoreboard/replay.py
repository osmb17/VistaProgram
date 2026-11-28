"""$0 replays for the cage scoreboard.

Cached jobs go through ``benchmark.gauntlet.e2e.run_case`` with a dummy API key, so answers can only
come from the exact cache: a request that changed fails as CACHE_MISS instead of spending. Gauntlet
runs go through the private ``run_all.py`` (answers from recordings). Job paths come from the private
jobs file; nothing here names a job.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .score import GoldFamily

DUMMY_KEY = "sk-ant-dummy-no-spend"
USD_CAP = 0.01
_MISS_HINTS = ("auth", "api key", "api-key", "x-api-key", "credit", "cache")


def load_jobs(path: Path) -> Dict[str, Any]:
    d = json.loads(Path(path).read_text())
    d["gold"] = {c: [GoldFamily(**f) for f in fams] for c, fams in d["gold"].items()}
    return d


@contextmanager
def _dummy_key() -> Iterator[None]:
    old = os.environ.get("ANTHROPIC_API_KEY")
    os.environ["ANTHROPIC_API_KEY"] = DUMMY_KEY
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("ANTHROPIC_API_KEY", None)
        else:
            os.environ["ANTHROPIC_API_KEY"] = old


def replay_recorded(job: Dict[str, Any], out_dir: Path, replay_script: Path) -> Dict[str, Any]:
    """Replay a job from its recorded model calls (keyed by invocation + context, not prompt text,
    so prompt edits still replay). A call the recording can't answer is a CACHE_MISS."""
    out = Path(out_dir) / job["case"]
    subprocess.run([sys.executable, str(replay_script), str(job["recording"]), str(job["input"]), str(out),
                    str(job.get("pages", 1))], cwd=str(Path.cwd()), capture_output=True, text=True, check=False)
    rep_f, barlist = out / "_replay.json", out / "barlist.csv"
    rep = json.loads(rep_f.read_text()) if rep_f.exists() else {"error": "no replay report"}
    if rep.get("misses"):
        return {"case": job["case"], "barlist": None, "status": "CACHE_MISS", "error": f"{len(rep['misses'])} unrecorded calls"}
    if barlist.exists():
        return {"case": job["case"], "barlist": barlist, "status": "OK"}
    err = str(rep.get("error") or "")
    return {"case": job["case"], "barlist": None, "status": "ERROR" if err else "REFUSED", "error": err[:200]}


def replay_cached(job: Dict[str, Any], out_dir: Path, replay_script: Optional[Path] = None) -> Dict[str, Any]:
    """Replay one job. status: OK | CACHE_MISS | REFUSED | ERROR. Never spends.
    Jobs with a ``recording`` replay from it; others go through the exact cache with a dummy key."""
    if job.get("recording") and replay_script:
        with _dummy_key():
            return replay_recorded(job, out_dir, replay_script)
    from benchmark.gauntlet import e2e
    case_dir = Path(out_dir) / job["case"]
    case = {k: job[k] for k in ("case_id", "input", "corpus_exclude")}
    with _dummy_key():
        try:
            r = e2e.run_case(case, config_name="deployed", case_dir=case_dir, usd_cap=USD_CAP)
        except Exception as exc:  # a dummy-key call that reached the API raises here
            r = {"error": f"{type(exc).__name__}: {exc}"}
    err = str(r.get("error") or "")
    barlist = case_dir / "vista_out" / "barlist.csv"
    if err and any(h in err.lower() for h in _MISS_HINTS):
        return {"case": job["case"], "barlist": None, "status": "CACHE_MISS", "error": err[:200]}
    if barlist.exists():
        return {"case": job["case"], "barlist": barlist, "status": "OK"}
    return {"case": job["case"], "barlist": None, "status": "ERROR" if err else "REFUSED", "error": err[:200]}


def replay_gauntlet(cfg: Dict[str, Any], label: str, worktree: Path) -> List[Dict[str, Any]]:
    """Run the private run_all.py from the worktree, then list one entry per run dir."""
    run_all = Path(cfg["run_all"])
    with _dummy_key():
        subprocess.run([sys.executable, str(run_all), label], cwd=str(worktree), check=False,
                       capture_output=True, text=True, env=dict(os.environ))
    return gauntlet_runs(cfg, label)


def gauntlet_runs(cfg: Dict[str, Any], label: str) -> List[Dict[str, Any]]:
    root = Path(cfg["run_all"]).parent / "runs" / label
    out = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()) if root.exists() else []:
        case = next((c for sub, c in cfg["case_of_run"].items() if sub in d.name), None)
        bl = d / "barlist.csv"
        out.append({"run": d.name, "case": case, "barlist": bl if bl.exists() else None})
    return out
