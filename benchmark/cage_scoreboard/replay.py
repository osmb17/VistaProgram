"""$0 replays for the cage scoreboard.

Cached jobs go through ``benchmark.gauntlet.e2e.run_case`` with a dummy API key, so answers can only
come from the exact cache: a request that changed fails as CACHE_MISS instead of spending. Gauntlet
runs go through the private ``run_all.py`` (answers from recordings). Job paths come from the private
jobs file; nothing here names a job.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .score import GoldFamily

DUMMY_KEY = "sk-ant-dummy-no-spend"
USD_CAP = 0.01
MARKER = ".cage_scoreboard"


class ForeignDir(Exception):
    """An output folder exists that the scoreboard did not create: never cleared, never reused."""


def claim_dir(path: Path) -> None:
    """Make ``path`` a scoreboard output folder. Refuses a non-empty folder without the marker."""
    path = Path(path)
    if path.exists() and any(path.iterdir()) and not (path / MARKER).exists():
        raise ForeignDir(f"{path} exists and was not made by the scoreboard; pick a new label")
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    (path / MARKER).write_text("")


def _clear(case_dir: Path, out_dir: Path) -> None:
    """Remove this case's old output, only inside a folder the scoreboard owns."""
    if (Path(out_dir) / MARKER).exists() and case_dir.exists():
        shutil.rmtree(case_dir)


def _unanswered_calls(vista_out: Path) -> int:
    """Calls that left no answer on disk (a dummy-key call the pipeline swallowed)."""
    n = 0
    for d in (vista_out / "debug" / "calls").glob("*"):
        if d.is_dir() and not any((d / f).exists() for f in
                                  ("response_parsed.json", "response_normalized.json", "cache_hit.json")):
            n += 1
    return n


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
    _clear(out, out_dir)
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
    _clear(case_dir, out_dir)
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
    unanswered = _unanswered_calls(case_dir / "vista_out")
    if unanswered:
        return {"case": job["case"], "barlist": None, "status": "CACHE_MISS", "error": f"{unanswered} unanswered calls"}
    if barlist.exists():
        return {"case": job["case"], "barlist": barlist, "status": "OK"}
    return {"case": job["case"], "barlist": None, "status": "ERROR" if err else "REFUSED", "error": err[:200]}


def replay_gauntlet(cfg: Dict[str, Any], label: str, worktree: Path) -> List[Dict[str, Any]]:
    """Run the private run_all.py from the worktree, then list one entry per run dir."""
    run_all = Path(cfg["run_all"])
    root = run_all.parent / "runs" / label
    claim_dir(root)
    for d in root.iterdir():
        if d.is_dir():
            shutil.rmtree(d)
    with _dummy_key():
        subprocess.run([sys.executable, str(run_all), label], cwd=str(worktree), check=False,
                       capture_output=True, text=True, env=dict(os.environ))
    return gauntlet_runs(cfg, label)


def gauntlet_runs(cfg: Dict[str, Any], label: str) -> List[Dict[str, Any]]:
    """One entry per run: every run on disk, plus every run listed in runs.json that has no folder
    (``missing: True``), so a run that silently didn't happen can't drop out of the totals."""
    base = Path(cfg["run_all"]).parent
    root = base / "runs" / label
    on_disk = sorted(p.name for p in root.iterdir() if p.is_dir()) if root.exists() else []
    rf = base / "runs.json"
    expected = [r["name"] for r in json.loads(rf.read_text())] if rf.exists() else []
    out = []
    for name in sorted(set(on_disk) | set(expected)):
        case = next((c for sub, c in cfg["case_of_run"].items() if sub in name), None)
        bl = root / name / "barlist.csv"
        out.append({"run": name, "case": case, "barlist": bl if bl.exists() else None,
                    "missing": name not in on_disk})
    return out
