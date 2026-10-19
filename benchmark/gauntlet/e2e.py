"""VISTA E2E and BEST-MODEL EXPERIMENTAL VISTA runner with full stage trace.

Runs the frozen production pipeline (src.pipeline.run) on a real PDF. The benchmark
only (a) chooses the model client, (b) isolates state, and (c) observes stages:

  drawing render ............ pipeline output pages/ (+ debug/page_routing.csv)
  region/page understanding . debug/calls/*  (every model request + response, by Vista itself)
  Vision result ............. trace/stage_vision_*.json   (input to apply_parametric_solvers)
  dispatcher ................ trace/stage_dispatch_*.json (output of apply_parametric_solvers)
  engine .................... trace/engine_generations.json (topology tap, if a template fired)
  adapter ................... callouts with _topology_refs inside stage_dispatch_*
  calculator ................ trace/stage_calculator_*.json (generate_full_barlist output)
  final ..................... trace/stage_records_*.json + pipeline barlist.csv

Isolation (so a benchmark can never be helped by its own answers, and never pollutes
production data):
  * VISTA_MEMORY_CORPUS_PATH -> leave-case-out copy of the retrieval corpus (entries
    whose source/label match the case input, expected sheet or declared leak keys are
    removed; the removal list is recorded).
  * VISTA_LLM_CACHE_DIR -> benchmark/gauntlet_cache/<config>/ (replay cache per model+effort;
    the key also hashes prompt+image, so a code change that alters a prompt misses).
  * VISTA_CAPTURE_DIR -> run-private correction-capture dir (pipeline writes there).
Wrappers record deep copies then call the real function; return values are untouched.
"""
from __future__ import annotations

import copy
import json
import os
import re
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import BENCH, VISTA, read_json, write_json
from .models import CONFIGS, BudgetExceeded, make_ledger_classes

CACHE_ROOT = BENCH / "gauntlet_cache"


def _leak_keys(case: Dict[str, Any]) -> List[str]:
    keys = set(case.get("corpus_exclude") or [])
    for f in ("input", "expected_source"):
        if case.get(f):
            stem = Path(case[f]).stem.lower()
            keys.add(stem)
            keys.update(t for t in re.split(r"[ _\-]+", stem) if len(t) >= 6 and not t.isalpha())
    return sorted(k for k in keys if k)


def leave_case_out_corpus(case: Dict[str, Any], out_path: Path) -> Dict[str, Any]:
    src = VISTA / "out/retrieval/structure_archetype_corpus.jsonl"
    keys = _leak_keys(case)
    kept, removed = [], []
    if src.exists():
        for line in src.read_text().splitlines():
            if not line.strip():
                continue
            e = json.loads(line)
            hay = f"{e.get('source_id', '')} {e.get('structure_label', '')}".lower()
            (removed if any(k in hay for k in keys) else kept).append(e)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("".join(json.dumps(e) + "\n" for e in kept))
    return {"source": str(src), "exists": src.exists(), "leak_keys": keys, "kept": len(kept),
            "removed": [e.get("source_id") for e in removed]}


class _Recorder:
    def __init__(self, trace_dir: Path):
        self.dir = trace_dir
        self.n = 0

    def dump(self, stage: str, obj: Any) -> None:
        self.n += 1
        write_json(self.dir / f"stage_{stage}_{self.n:03d}.json", obj)


def _install_hooks(rec: _Recorder):
    """Observation-only wrappers in the bar_takeoff namespace (where production calls them)."""
    import src.bar_takeoff as BT
    orig = {k: getattr(BT, k) for k in ("apply_parametric_solvers", "generate_full_barlist",
                                        "convert_barlist_to_records")}

    def w_dispatch(extracted_data, *a, **k):
        rec.dump("vision", copy.deepcopy(extracted_data))
        out = orig["apply_parametric_solvers"](extracted_data, *a, **k)
        rec.dump("dispatch", copy.deepcopy(out))
        return out

    def w_calc(extracted_data, *a, **k):
        out = orig["generate_full_barlist"](extracted_data, *a, **k)
        rec.dump("calculator", copy.deepcopy(out))
        return out

    def w_records(barlist, *a, **k):
        out = orig["convert_barlist_to_records"](barlist, *a, **k)
        try:
            rec.dump("records", [r.model_dump() for r in out])
        except Exception:
            rec.dump("records", [str(r) for r in out])
        return out

    BT.apply_parametric_solvers, BT.generate_full_barlist, BT.convert_barlist_to_records = w_dispatch, w_calc, w_records
    return lambda: [setattr(BT, k, v) for k, v in orig.items()]


def run_case(case: Dict[str, Any], *, config_name: str, case_dir: Path, usd_cap: float,
             temperature_ok: bool = False, dpi: int = 300, lane: str = "cowork",
             blind_job: Optional[str] = None) -> Dict[str, Any]:
    import hashlib
    from . import subscription as SUB
    if config_name == "subscription":
        cfg = {"label": "subscription", "model": SUB.model_id(lane), "effort": None, "lane": lane,
               "client": "SubscriptionExtractor (no API; answers from a Claude subscription session)"}
    else:
        cfg = CONFIGS[config_name]
    case_dir.mkdir(parents=True, exist_ok=True)
    out_dir = case_dir / "vista_out"
    trace = case_dir / "trace"
    blind_audit: List[Dict[str, Any]] = []
    if blind_job:
        from . import blind as BL
        pdf, mapping = BL.prepare_blind_pdf(blind_job, case_dir)
        (case_dir / "isolation").mkdir(parents=True, exist_ok=True)
        (case_dir / "isolation" / "corpus.jsonl").write_text("")          # no memory of any prior job
        corpus_info = {"blind": True, "corpus": "EMPTY", "inputs": len(mapping)}
    else:
        pdf = VISTA / case["input"]
        corpus_info = leave_case_out_corpus(case, case_dir / "isolation" / "corpus.jsonl")
    cache_dir = SUB.lane_cache(lane) if config_name == "subscription" else CACHE_ROOT / f"{cfg['model']}__{cfg.get('effort') or 'default'}"
    env = {"VISTA_MEMORY_CORPUS_PATH": str(case_dir / "isolation" / "corpus.jsonl"),
           "VISTA_LLM_CACHE_DIR": str(cache_dir), "VISTA_LLM_EXACT_CACHE": "1",
           "VISTA_CAPTURE_DIR": str(case_dir / "isolation" / "capture")}
    old_env = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    from dotenv import load_dotenv
    load_dotenv(VISTA / ".env")
    import src.pipeline as P
    from src import vista_engine_adapter as A
    from src.topology.tap import EngineRowTap
    LedgerExtractor, BenchmarkModelExtractor = make_ledger_classes()
    holder: Dict[str, Any] = {}

    def factory(model=None, debug_dir=None, token_budget=None):
        if config_name == "subscription":
            ex = SUB.make_subscription_extractor()(lane, debug_dir=debug_dir, token_budget=token_budget,
                                                   case_token=hashlib.sha256(case["case_id"].encode()).hexdigest()[:8])
            SUB.ensure_lane(lane)
        elif config_name == "deployed":
            ex = LedgerExtractor(model=cfg["model"], debug_dir=debug_dir, token_budget=token_budget, usd_cap=usd_cap)
        else:
            ex = BenchmarkModelExtractor(cfg, temperature_ok=temperature_ok, debug_dir=debug_dir,
                                         token_budget=token_budget, usd_cap=usd_cap)
        holder["ex"] = ex
        return ex

    rec = _Recorder(trace)
    restore = _install_hooks(rec)
    orig_make = P.make_extractor
    P.make_extractor = factory
    tap = EngineRowTap()
    A.add_engine_row_observer(tap)
    t0, err, pending = time.time(), None, None
    cwd = os.getcwd()
    from contextlib import nullcontext
    guard = nullcontext()
    if blind_job:
        from . import blind as BL
        guard = BL.guard(blind_job, blind_audit)
    try:
        os.chdir(VISTA)       # production resolves relative data paths from the repo root
        with guard:
            P.run(pdf, out_dir, job_id=("BLIND" if blind_job else case["case_id"]), model=cfg["model"], dpi=dpi)
    except SUB.SubscriptionPending as e:
        pending = str(e)
    except BudgetExceeded as e:
        err = f"BUDGET_STOP: {e}"
    except Exception as e:
        err = "".join(traceback.format_exception(type(e), e, e.__traceback__))[-4000:]
    finally:
        os.chdir(cwd)
        A.remove_engine_row_observer(tap)
        P.make_extractor = orig_make
        restore()
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    seconds = round(time.time() - t0, 1)
    gens = []
    for g in tap.generations:
        gens.append({"generation_id": g.generation_id, "plan_code": g.plan_code, "template": g.template,
                     "inputs": g.inputs, "technical_keys": g.technical_keys,
                     "captures": [{"index": c.index, "mark": c.piece.mark, "size": c.piece.bar_size, "qty": c.piece.qty,
                                   "length": c.piece.length, "shape": c.piece.shape_code, "bend_type": c.bend_type,
                                   "legs": c.piece.legs, "source_rule": c.source_rule} for c in g.captures]})
    write_json(trace / "engine_generations.json", gens)
    ex = holder.get("ex")
    ledger = getattr(ex, "bench_ledger", []) if ex else []
    write_json(case_dir / "ledger.json", ledger)
    calls = len([x for x in ledger if "usage" in x])
    usage_in = sum(int((x.get("usage") or {}).get("input_tokens") or 0) for x in ledger)
    usage_out = sum(int((x.get("usage") or {}).get("output_tokens") or 0) for x in ledger)
    cache_hits = 0
    calls_dir = out_dir / "debug" / "calls"
    if calls_dir.exists():
        for d in calls_dir.iterdir():
            meta = read_json(d / "cache.json") or read_json(d / "response_meta.json") or {}
            if meta.get("cache_hit") or meta.get("cached"):
                cache_hits += 1
    ex_q = sorted(set(getattr(ex, "queued", []) or [])) if ex else []
    if ex_q and not pending:
        # the pipeline reached its end with unanswered requests (Vista treated them as empty):
        # the output is NOT a valid answer to the drawing, so the case stays pending
        pending = f"{len(ex_q)} request(s) unanswered; pipeline completed on empty responses (discarded)"
    if blind_job:
        write_json(case_dir / "blind_audit.json", {"violations": blind_audit, "valid": not blind_audit})
    return {"case_id": case["case_id"], "config": cfg, "error": err, "seconds": seconds,
            "pending": pending, "queued_requests": ex_q,
            "blind": {"job": blind_job, "violations": blind_audit, "valid": not blind_audit} if blind_job else None,
            "isolation": {"env": env, "corpus": corpus_info}, "out_dir": str(out_dir), "trace_dir": str(trace),
            "cost": {"model_calls": calls, "input_tokens": usage_in, "output_tokens": usage_out,
                     "usd": round(sum(x.get("usd") or 0 for x in ledger), 4), "cache_hits_reported": cache_hits},
            "engine_generations": len(gens)}
