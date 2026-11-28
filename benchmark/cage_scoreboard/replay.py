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
from typing import Any, Dict, Iterator, List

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


def replay_cached(job: Dict[str, Any], out_dir: Path) -> Dict[str, Any]:
    """Replay one cached job. status: OK | CACHE_MISS | REFUSED | ERROR. Never spends."""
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
