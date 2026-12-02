"""
Provider-agnostic model benchmark: same drawings, same prompts, same scorer.

For every (model spec x case x repeat) the REAL pipeline runs with that model's
extractor behind ``pipeline.make_extractor``; the run's barlist is scored with
``regression.score_barlist`` (macro_qty_size_f1 etc.) when the case has gold, and
its cage outcomes are read from ``barlist.csv`` / ``engine_review.json``. Each run
leaves the usual ``debug/calls`` recording, so the whole benchmark can be
re-scored offline later with ``--offline`` (``ReplayExtractor``, no model calls).

Model reads vary between runs of the same PDF, so cases run ``--repeats`` times
with the exact cache OFF, and the comparison reports the spread, not one draw.

Outputs (in --out):
    bench_manifest.json   cases + specs, so --offline can replay this directory
    runs/<model>/<case>/r<k>/   full pipeline output per run (incl. debug/calls)
    per_run.csv           one row per run
    per_case.csv          model x case: mean / min / max over repeats
    comparison.csv / comparison.md   one row per model

Live runs call paid APIs. ``run_benchmark`` refuses known paid providers unless
``allow_live=True`` (CLI: ``--yes-spend``); without it the CLI only prints the
plan and a cost estimate.
"""
from __future__ import annotations

import contextlib
import csv
import json
import logging
import os
import re
import statistics
import time
import traceback
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

from . import llm_providers as LP
from . import regression as R

logger = logging.getLogger(__name__)

PAID_PROVIDERS = {"anthropic", "openai", "gemini", "glm"}

# Withholding tokens (docs/OUTPUT_CONTRACT.md §1): a row carrying one of these
# must have a BLANK cut length. A cut length beside one is a release without
# verification.
WITHHOLD_TOKENS = {"ring_lap_unconfirmed", "unverified_dimension", "shop_default_not_on_drawing",
                   "shop_rule_unconfirmed",
                   "printed_bend_not_modelled", "transverse_unresolved", "engineering_conflict",
                   "family_not_modelled",
                   # generic-calculator restrictions (PR #32 fabrication gate): a cut length beside
                   # one is a release the cage path would have withheld
                   "pdf_comment_pending", "pdf_comment_candidate", "markup_not_drawing_evidence", "transverse_shape_not_drawn",
                   "bend_leg_not_dimensioned", "bend_legs_not_dimensioned", "printed_hook_not_dimensioned",
                   "tie_end_hooks_not_detailed", "tie_end_treatment_in_note",
                   "tie_length_inconsistent_with_section", "symbolic_length_unresolved",
                   "run_length_not_on_view", "shape_not_drawn_straight_assumed"}
REFUSAL_STOP_REASONS = {"refusal", "content_filter", "safety"}

# USD per million tokens (input, output). List prices as known when written —
# VERIFY before trusting a cost column; override with --prices FILE.json
# ({"model": [in, out], ...}). A model missing here gets a blank cost.
DEFAULT_PRICES: Dict[str, tuple] = {
    "claude-sonnet-4-5-20250929": (3.0, 15.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-haiku-4-5": (1.0, 5.0),
    "claude-opus-4-5": (5.0, 25.0),
    "claude-opus-4-6": (5.0, 25.0),
    # claude-api skill models.md, checked 2026-11-11; thinking (always on) bills as output
    "claude-opus-5-5": (4.0, 20.0),
    "gpt-5": (1.25, 10.0),
    "gpt-5.1": (1.25, 10.0),
    "gpt-5-mini": (0.25, 2.0),
    "gemini-2.5-pro": (1.25, 10.0),
    "gemini-2.5-flash": (0.30, 2.50),
    # ai.google.dev/gemini-api/docs/pricing, checked 2026-11-11: standard tier, prompts <= 200k
    # (ours are ~10k); thinking tokens bill as output. gemini-2.5-pro is closed to new API users.
    "gemini-3.1-pro-preview": (2.0, 12.0),
}


# ─────────────────────────────────────────────────────────────────────────────
# Cases
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class Case:
    case_id: str
    pdf: str
    expected: Optional[str] = None          # gold PDF / .gold.csv; None = cage outcomes only
    pages: Optional[List[int]] = None       # None = every page (as regression does)
    recording: Optional[str] = None         # a debug/calls dir that already answered this case
    source: str = "gold"                    # gold | job
    gauntlet: Optional[Dict[str, Any]] = None   # gauntlet manifest entry: field-level gold + its quality


def gold_cases(gold_dir: Path, manifest: Optional[Path] = None,
               statuses: Optional[set] = None) -> List[Case]:
    """Cases from a gold suite's pair manifest (same filter as `regress`)."""
    pairs = R._load_manifest_pairs(manifest or (gold_dir / "pair_manifest.csv"), include_statuses=statuses)
    return [Case(case_id=Path(p.input_pdf).stem, pdf=str(gold_dir / p.input_pdf),
                 expected=str(gold_dir / p.expected_pdf)) for p in pairs]


def gauntlet_cases(ids: List[str], root: Path, manifest: Optional[Path] = None) -> List[Case]:
    """Cases from the gauntlet manifest (field-level gold with its quality grade).
    ``root`` is the checkout that holds the (gitignored) inputs and gold."""
    root = Path(root)
    mpath = manifest or next((p for p in (root / "benchmark/gauntlet/manifest.private.json",
                                          root / "benchmark/gauntlet/manifest.json") if p.exists()), None)
    if mpath is None:
        raise FileNotFoundError(f"no gauntlet manifest under {root}")
    entries = {c["case_id"]: c for c in json.loads(Path(mpath).read_text())["cases"]}
    out = []
    for cid in ids:
        e = entries.get(cid)
        if e is None:
            raise KeyError(f"gauntlet case {cid!r} not in {mpath}")
        out.append(Case(case_id=cid, pdf=str(root / e["input"]), gauntlet=e,
                        pages=e.get("pages")))
    return out


def job_case(spec: str) -> Case:
    """A saved job folder, ``PATH`` or ``PATH@1,2`` (pages). Uses its PDF and its
    debug/calls recording; gold may sit beside it as ``gold.csv``."""
    path, _, pages = str(spec).partition("@")
    job = Path(path).expanduser()
    pdfs = sorted(job.glob("*.pdf"))
    if not pdfs:
        raise FileNotFoundError(f"no PDF in job folder {job}")
    calls = job / "debug" / "calls"
    gold = job / "gold.csv"
    return Case(case_id=job.name[:60], pdf=str(pdfs[0]),
                expected=str(gold) if gold.exists() else None,
                pages=[int(p) for p in pages.split(",") if p.strip()] or None,
                recording=str(calls) if calls.is_dir() else None, source="job")


# ─────────────────────────────────────────────────────────────────────────────
# Per-call metering
# ─────────────────────────────────────────────────────────────────────────────

class CallMeter:
    """Time every provider call without touching llm_claude.

    Wraps the instance's ``_invoke_model`` (the provider seam), so cache hits —
    which never reach it — are not timed. Replay runs take latency/usage from the
    recording instead (see ``replay_records``).
    """

    def __init__(self, ex):
        self.records: List[Dict[str, Any]] = []
        orig = ex._invoke_model

        def timed(**kw):
            from .spend_guard import attempt_scope
            t0 = time.perf_counter()
            rec: Dict[str, Any] = {"context": kw.get("context", ""), "cached": False}
            try:
                with attempt_scope():          # SpendGuard: one billable request per call
                    out = orig(**kw)
            except Exception as exc:
                rec.update(latency_s=time.perf_counter() - t0, error=type(exc).__name__)
                self.records.append(rec)
                raise
            rec["latency_s"] = time.perf_counter() - t0
            if isinstance(out, dict):
                rec.update(input_tokens=int(out.get("input_tokens") or 0),
                           output_tokens=int(out.get("output_tokens") or 0),
                           stop_reason=out.get("stop_reason"))
                if "provider_cost_usd" in out:
                    rec["provider_cost_usd"] = out["provider_cost_usd"]
            self.records.append(rec)
            return out

        ex._invoke_model = timed


def replay_records(ex: "LP.ReplayExtractor") -> List[Dict[str, Any]]:
    """Recorded usage + wall time of the calls a replay served."""
    from datetime import datetime
    out = []
    for c in ex.served:
        lat = None
        try:
            if c.requested_at and c.completed_at:
                lat = (datetime.fromisoformat(c.completed_at) - datetime.fromisoformat(c.requested_at)).total_seconds()
        except ValueError:
            lat = None
        out.append({"context": c.context, "cached": bool(c.usage.get("cached")),
                    "latency_s": lat, "input_tokens": int(c.usage.get("input_tokens") or 0),
                    "output_tokens": int(c.usage.get("output_tokens") or 0), "stop_reason": c.stop_reason})
    return out


def call_cost(rec: Dict[str, Any], model: str, prices: Dict[str, tuple]) -> Optional[float]:
    if "provider_cost_usd" in rec:
        return float(rec["provider_cost_usd"])
    p = prices.get(model)
    if not p:
        return None
    return (rec.get("input_tokens", 0) * p[0] + rec.get("output_tokens", 0) * p[1]) / 1e6


# ─────────────────────────────────────────────────────────────────────────────
# Cage outcomes
# ─────────────────────────────────────────────────────────────────────────────

def _read_csv(p: Path) -> List[Dict[str, str]]:
    if not p.exists():
        return []
    with p.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def cage_outcomes(run_dir: Path) -> Dict[str, int]:
    """Rows, withheld rows, refusals and unverified cut-length releases.

    - rows: barlist.csv rows.
    - withheld_rows: rows with no cut length (CutLengthFinal and CutLength blank)
      — kept for review, not fabrication-ready.
    - refusals: engine_review items with status ENGINE_REFUSED.
    - withheld_callouts: callouts a refused/withheld engine item held back.
    - unverified_cut_released: rows WITH a cut length that either carry a
      withholding token or belong to a structure whose cage the engine refused.
      Should always be 0; anything else is a fabrication-gate leak.
    """
    rows = _read_csv(run_dir / "barlist.csv")
    er_path = run_dir / "engine_review.json"
    try:
        items = json.loads(er_path.read_text(encoding="utf-8")) if er_path.exists() else []
    except ValueError:
        items = []
    items = [it for it in items if isinstance(it, dict)]
    refused = [it for it in items if it.get("status") == "ENGINE_REFUSED"]
    refused_refs = {str(it.get("structure_ref") or "") for it in refused
                    if str(it.get("plan_code") or "").startswith("CAGE")} - {""}

    def has_cut(r):
        return bool(str(r.get("CutLengthFinal") or "").strip() or str(r.get("CutLength") or "").strip())

    leaks = [r for r in rows if has_cut(r) and (
        WITHHOLD_TOKENS & set(re.findall(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+", str(r.get("NeedsReviewReason") or "")))
        or str(r.get("StructureRef") or "") in refused_refs)]
    return {
        "rows": len(rows),
        "withheld_rows": sum(1 for r in rows if not has_cut(r)),
        "refusals": len(refused),
        "withheld_callouts": sum(len(it.get("withheld_callouts") or []) for it in items),
        "cage_items": sum(1 for it in items if str(it.get("plan_code") or "").startswith("CAGE")),
        "unverified_cut_released": len(leaks),
    }


def _json_parse_failures(run_dir: Path) -> int:
    n = 0
    for p in (run_dir / "debug" / "calls").glob("*/error.json"):
        try:
            n += json.loads(p.read_text(encoding="utf-8")).get("stage") == "json_parse"
        except ValueError:
            pass
    return n


# ─────────────────────────────────────────────────────────────────────────────
# One run
# ─────────────────────────────────────────────────────────────────────────────

@contextlib.contextmanager
def _isolated_env(run_dir: Path, offline: bool, keep_memory: bool) -> Iterator[None]:
    """Same environment for every model: empty retrieval memory, private capture
    dir and LLM cache; offline adds dummy keys and an unroutable base URL so a
    stray client fails locally instead of billing."""
    iso = run_dir / "_isolation"
    iso.mkdir(parents=True, exist_ok=True)
    env = {"VISTA_CAPTURE_DIR": str(iso / "capture"), "VISTA_LLM_CACHE_DIR": str(iso / "llm_cache"),
           # the real PRO path for every provider: Investigator V1 on, whatever the shell says
           "VISTA_CAGE_INVESTIGATOR": "full"}
    if not keep_memory:
        (iso / "empty_corpus.jsonl").write_text("")
        env["VISTA_MEMORY_CORPUS_PATH"] = str(iso / "empty_corpus.jsonl")
    if offline:
        env.update({"ANTHROPIC_API_KEY": "replay-no-key", "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",
                    "OPENAI_API_KEY": "replay-no-key", "OPENAI_BASE_URL": "http://127.0.0.1:9",
                    "VISTA_ANTHROPIC_CLIENT_RETRIES": "0"})
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@contextlib.contextmanager
def _extractor_installed(ex) -> Iterator[None]:
    """pipeline.run builds its extractor via the module-level make_extractor;
    swap it for this run only (same seam demo_replay and the tests use)."""
    import src.pipeline as P
    orig = P.make_extractor
    P.make_extractor = lambda **kw: ex
    try:
        yield
    finally:
        P.make_extractor = orig


def _default_runner(*, pdf: Path, out_dir: Path, job_id: str, pages, model: str, dpi: int, ocr: bool) -> None:
    from .pipeline import run
    run(pdf, out_dir, job_id, pages=pages, dpi=dpi, model=model, ocr=ocr)


PipelineRunner = Callable[..., None]


def run_case(case: Case, spec: str, run_dir: Path, *, label: Optional[str] = None,
             dpi: int = 300, ocr: bool = False, use_cache: bool = False, keep_memory: bool = False,
             prices: Optional[Dict[str, tuple]] = None, runner: Optional[PipelineRunner] = None,
             gold_root: Optional[Path] = None) -> Dict[str, Any]:
    """Run one case with one model spec; return its per_run.csv row."""
    provider, model = LP.parse_spec(spec)
    offline = provider == "replay"
    run_dir.mkdir(parents=True, exist_ok=True)
    row: Dict[str, Any] = {"model": label or spec, "spec": spec, "case": case.case_id,
                           "source": case.source, "status": "ok", "error": ""}
    meter = None
    ex = None
    from .bench_inspect import StageTrace, inspect_run, stage_summary
    trace = StageTrace()
    t0 = time.perf_counter()
    try:
        with _isolated_env(run_dir, offline, keep_memory):
            ex = LP.build_extractor(spec, debug_dir=run_dir / "debug")
            if not offline:
                ex._exact_cache_enabled = bool(use_cache)   # repeats must be independent reads
                meter = CallMeter(ex)
            with _extractor_installed(ex), trace.installed():
                (runner or _default_runner)(pdf=Path(case.pdf), out_dir=run_dir,
                                            job_id=f"BENCH_{case.case_id}"[:80], pages=case.pages,
                                            model=getattr(ex, "model", model), dpi=dpi, ocr=ocr)
    except Exception:
        row["status"] = "run_failed"
        row["error"] = traceback.format_exc()[-600:].replace("\n", " | ")
    row["wall_s"] = round(time.perf_counter() - t0, 2)

    # ── score (same functions as `regress`) ─────────────────────────────────
    row["scored"] = False
    if row["status"] == "ok" and case.expected:
        try:
            s = R.score_barlist(run_dir / "barlist.csv", Path(case.expected))
            row.update(s)
            row["scored"] = bool(s["has_gold_signatures"])
        except Exception:
            row["status"] = "score_failed"
            row["error"] = traceback.format_exc()[-600:].replace("\n", " | ")
    row.update(cage_outcomes(run_dir))

    # ── calls: tokens, cost, latency, truncation, refusals ──────────────────
    if offline and isinstance(ex, LP.ReplayExtractor):
        recs = replay_records(ex)
        row["replay_misses"] = len(ex.misses)
        row["replay_unused"] = len(ex.unused_nonempty)
        if ex.misses or ex.unused_nonempty:
            row["status"] = "replay_unfaithful" if row["status"] == "ok" else row["status"]
        cost_model = ex.model
    else:
        recs = meter.records if meter else []
        cost_model = model
    row.update(summarize_calls(recs, cost_model, prices or DEFAULT_PRICES))
    row["json_parse_failures"] = _json_parse_failures(run_dir)
    from .vlm_eval import classify_call
    lanes: Dict[str, int] = {}
    for r in recs:
        lane = classify_call(str(r.get("context") or ""))[0]
        lanes[lane] = lanes.get(lane, 0) + 1
    row["calls_by_lane"] = json.dumps(lanes, sort_keys=True)

    # ── what PRO produced from this provider's facts (bench_inspect) ─────────
    tr = trace.to_json()
    row["run_dir"] = str(run_dir)
    row["stages"] = stage_summary(tr)
    row["stage_errors"] = sum(len(v["errors"]) for v in tr.values())
    insp = inspect_run(run_dir, row, tr, case.gauntlet, gold_root or Path(__file__).resolve().parents[1])
    cages = insp["definition"]["cages"]
    row["cages"] = len(cages)
    row["investigator_ran"] = tr["investigator"]["calls"] > 0
    row["engine_reproducible"] = all(r["reproduced"] for r in insp["reproducibility"]) if cages else None
    row["extraction_failures"] = len(insp["failures"]["extraction"])
    row["calculation_failures"] = len(insp["failures"]["calculation"])
    row["harness_issues"] = len(insp["failures"]["harness"])
    gold = insp["gold"] or {}
    row["gold_quality"] = gold.get("gold_quality") or ""
    row["gold_status"] = gold.get("status") or ""
    row["gold_families_wrong"] = sum(1 for f in gold.get("families") or [] if f["primary"] and (f["wrong"] or not f["found"]))
    return row


def summarize_calls(recs: List[Dict[str, Any]], model: str, prices: Dict[str, tuple]) -> Dict[str, Any]:
    live = [r for r in recs if not r.get("cached")]
    lats = [float(r["latency_s"]) for r in live if r.get("latency_s") is not None]
    costs = [call_cost(r, model, prices) for r in live]
    known = [c for c in costs if c is not None]
    return {
        "calls": len(recs),
        "call_errors": sum(1 for r in recs if r.get("error")),
        "input_tokens": sum(int(r.get("input_tokens") or 0) for r in recs),
        "output_tokens": sum(int(r.get("output_tokens") or 0) for r in recs),
        "truncated_calls": sum(1 for r in recs if r.get("stop_reason") == "max_tokens"),
        "model_refusals": sum(1 for r in recs if str(r.get("stop_reason") or "") in REFUSAL_STOP_REASONS),
        "cost_usd": round(sum(known), 4) if live and len(known) == len(live) else None,
        "latency_mean_s": round(statistics.mean(lats), 2) if lats else None,
        "latency_max_s": round(max(lats), 2) if lats else None,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Whole benchmark
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class BenchmarkPlan:
    specs: List[str]
    cases: List[Case]
    repeats: int = 1
    labels: Dict[str, str] = field(default_factory=dict)


def _check_spend(specs: List[str], allow_live: bool, guard: Any = None) -> None:
    paid = [s for s in specs if LP.parse_spec(s)[0] in PAID_PROVIDERS]
    if paid and not allow_live:
        raise PermissionError(f"live model calls would be billed ({', '.join(paid)}); "
                              "pass allow_live=True / --yes-spend after approving the estimate")
    if paid and guard is None:
        raise PermissionError("live paid runs need a hard spending cap: pass a SpendGuard / --max-spend")


def run_benchmark(plan: BenchmarkPlan, out_dir: Path, *, allow_live: bool = False,
                  runner: Optional[PipelineRunner] = None, prices: Optional[Dict[str, tuple]] = None,
                  guard: Any = None, **run_kw) -> Dict[str, Any]:
    """Run every spec x case x repeat, then write the comparison tables.

    With a ``SpendGuard`` every billable request is reserved at its worst case
    first; once the guard trips the benchmark stops (no further case starts)."""
    _check_spend(plan.specs, allow_live, guard)
    with (guard.installed() if guard is not None else contextlib.nullcontext()):
        return _run_all(plan, out_dir, runner=runner, prices=prices, guard=guard, **run_kw)


def _run_all(plan: BenchmarkPlan, out_dir: Path, *, runner, prices, guard, **run_kw) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "bench_manifest.json").write_text(json.dumps({
        "specs": plan.specs, "repeats": plan.repeats, "labels": plan.labels,
        "cases": [asdict(c) for c in plan.cases]}, indent=2))
    rows: List[Dict[str, Any]] = []
    # Balanced rounds: round k runs every case on every model before round k+1
    # starts, so a budget stop never leaves one provider with fewer runs.
    for k in range(1, plan.repeats + 1):
        round_start = guard.spent if guard is not None else 0.0
        for case in plan.cases:
            for spec in plan.specs:
                label = plan.labels.get(spec, spec)
                run_dir = out_dir / "runs" / LP.spec_slug(label) / case.case_id / f"r{k}"
                row = run_case(case, spec, run_dir, label=label, runner=runner, prices=prices, **run_kw)
                row["repeat"] = k
                if guard is not None:
                    row["budget_spent_usd"] = round(guard.spent, 4)
                    row["budget_remaining_usd"] = round(guard.remaining, 4)
                    if guard.tripped:
                        row["status"] = "budget_stop"
                        row["error"] = guard.tripped
                rows.append(row)
                logger.info("%s | %s r%d: %s f1=%s rows=%s withheld=%s refusals=%s leaks=%s",
                            label, case.case_id, k, row["status"], row.get("qty_size_f1"), row["rows"],
                            row["withheld_rows"], row["refusals"], row["unverified_cut_released"])
                _write_csv(out_dir / "per_run.csv", rows)
                if guard is not None and guard.tripped:
                    logger.warning("spend guard tripped (%s); benchmark stopped mid-round %d", guard.tripped, k)
                    return write_reports(rows, out_dir)
        if guard is not None and k < plan.repeats:
            # start the next round only if what is left covers this round's real cost with a margin
            need = (guard.spent - round_start) * ROUND_MARGIN
            if guard.remaining < need:
                logger.warning("round %d cost $%.2f; $%.2f left < $%.2f needed for another balanced round; "
                               "stopping with %d complete round(s)", k, guard.spent - round_start,
                               guard.remaining, need, k)
                (out_dir / "budget_stop.txt").write_text(
                    f"stopped after {k} complete round(s): ${guard.remaining:.2f} left of ${guard.cap:.2f}, "
                    f"next round needs ~${need:.2f}\n")
                break
    return write_reports(rows, out_dir)
    return write_reports(rows, out_dir)


def offline_plan(bench_dir: Optional[Path] = None, jobs: Optional[List[Case]] = None) -> List[tuple]:
    """Turn recordings into replay specs: every run of a previous benchmark
    directory, and every job case that carries its own debug/calls."""
    specs: List[tuple] = []        # (label, case, repeat, replay spec)
    if bench_dir is not None:
        m = json.loads((Path(bench_dir) / "bench_manifest.json").read_text())
        cases = [Case(**c) for c in m["cases"]]
        for spec in m["specs"]:
            label = m.get("labels", {}).get(spec, spec)
            for case in cases:
                for k in range(1, int(m.get("repeats", 1)) + 1):
                    calls = Path(bench_dir) / "runs" / LP.spec_slug(label) / case.case_id / f"r{k}" / "debug" / "calls"
                    if calls.is_dir():
                        specs.append((f"{label} [replay]", case, k, f"replay:{calls}"))
    for case in jobs or []:
        if case.recording:
            specs.append(("recorded job [replay]", case, 1, f"replay:{case.recording}"))
    return specs


def run_offline(entries: List[tuple], out_dir: Path, *, runner: Optional[PipelineRunner] = None,
                prices: Optional[Dict[str, tuple]] = None, **run_kw) -> Dict[str, Any]:
    """Re-score recorded responses through the CURRENT code. No model is called."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for label, case, k, spec in entries:
        run_dir = out_dir / "runs" / LP.spec_slug(label) / case.case_id / f"r{k}"
        row = run_case(case, spec, run_dir, label=label, runner=runner, prices=prices, **run_kw)
        row["repeat"] = k
        rows.append(row)
        _write_csv(out_dir / "per_run.csv", rows)
    return write_reports(rows, out_dir)


# ─────────────────────────────────────────────────────────────────────────────
# Reports
# ─────────────────────────────────────────────────────────────────────────────

ROUND_MARGIN = 1.5   # next balanced round must fit 1.5x the last round's actual cost

CAGE_COLS = ("rows", "withheld_rows", "refusals", "withheld_callouts", "unverified_cut_released")


def _spread(vals: List[float]) -> Dict[str, Optional[float]]:
    if not vals:
        return {"mean": None, "min": None, "max": None}
    return {"mean": round(statistics.mean(vals), 4), "min": round(min(vals), 4), "max": round(max(vals), 4)}


def write_reports(rows: List[Dict[str, Any]], out_dir: Path) -> Dict[str, Any]:
    _write_csv(out_dir / "per_run.csv", rows)
    models = list(dict.fromkeys(r["model"] for r in rows))

    per_case = []
    for m in models:
        for case in dict.fromkeys(r["case"] for r in rows if r["model"] == m):
            rs = [r for r in rows if r["model"] == m and r["case"] == case]
            f1 = _spread([float(r["qty_size_f1"]) for r in rs if r.get("scored")])
            per_case.append({"model": m, "case": case, "runs": len(rs),
                             "ok_runs": sum(r["status"] == "ok" for r in rs),
                             "qty_size_f1_mean": f1["mean"], "qty_size_f1_min": f1["min"],
                             "qty_size_f1_max": f1["max"],
                             **{f"{c}_mean": round(statistics.mean(float(r[c]) for r in rs), 2) for c in CAGE_COLS}})
    _write_csv(out_dir / "per_case.csv", per_case)

    comparison = []
    for m in models:
        rs = [r for r in rows if r["model"] == m]
        # macro F1 per repeat (each repeat is one full pass over the suite), then the spread
        per_repeat = []
        for k in sorted({r["repeat"] for r in rs}):
            scored = [r for r in rs if r["repeat"] == k and r.get("scored") and r["status"] in ("ok", "replay_unfaithful")]
            if scored:
                per_repeat.append(R.aggregate_scores(scored))
        macro = _spread([a["macro_qty_size_f1"] for a in per_repeat])
        live_calls = sum(int(r["calls"]) for r in rs)
        costs = [r["cost_usd"] for r in rs]
        lat = [float(r["latency_mean_s"]) for r in rs if r.get("latency_mean_s") is not None]
        comparison.append({
            "model": m,
            "runs": len(rs),
            "failed_runs": sum(r["status"] not in ("ok",) for r in rs),
            "scored_cases": len({r["case"] for r in rs if r.get("scored")}),
            "macro_qty_size_f1": macro["mean"],
            "macro_qty_size_f1_min": macro["min"],
            "macro_qty_size_f1_max": macro["max"],
            "micro_qty_size_f1": _spread([a["micro_qty_size_f1"] for a in per_repeat])["mean"],
            "macro_mark_f1": _spread([a["macro_mark_f1"] for a in per_repeat])["mean"],
            **{c: sum(int(r[c]) for r in rs) for c in CAGE_COLS},
            "calls": live_calls,
            "truncated_calls": sum(int(r["truncated_calls"]) for r in rs),
            "model_refusals": sum(int(r["model_refusals"]) for r in rs),
            "json_parse_failures": sum(int(r["json_parse_failures"]) for r in rs),
            "extraction_failures": sum(int(r.get("extraction_failures") or 0) for r in rs),
            "calculation_failures": sum(int(r.get("calculation_failures") or 0) for r in rs),
            "engine_not_reproducible": sum(1 for r in rs if r.get("engine_reproducible") is False),
            "investigator_missing": sum(1 for r in rs if r.get("cages") and not r.get("investigator_ran")),
            "cost_usd": round(sum(costs), 4) if costs and all(c is not None for c in costs) else None,
            "cost_per_call_usd": (round(sum(costs) / live_calls, 5)
                                  if live_calls and costs and all(c is not None for c in costs) else None),
            "latency_mean_s": round(statistics.mean(lat), 2) if lat else None,
        })
    _write_csv(out_dir / "comparison.csv", comparison)
    (out_dir / "comparison.md").write_text(_markdown(comparison))
    from .bench_inspect import write_side_by_side
    write_side_by_side(rows, out_dir)
    return {"comparison": comparison, "per_case": per_case, "rows": rows}


def _fmt(v: Any) -> str:
    return "—" if v is None or v == "" else str(v)


def _markdown(comparison: List[Dict[str, Any]]) -> str:
    cols = [("model", "Model"), ("runs", "Runs"), ("failed_runs", "Failed"),
            ("macro_qty_size_f1", "macro qty·size F1"), ("macro_qty_size_f1_min", "min"),
            ("macro_qty_size_f1_max", "max"), ("macro_mark_f1", "mark F1"),
            ("rows", "Rows"), ("withheld_rows", "Withheld"), ("refusals", "Refusals"),
            ("unverified_cut_released", "Unverified cuts released"),
            ("calls", "Calls"), ("truncated_calls", "Truncated"), ("json_parse_failures", "Bad JSON"),
            ("extraction_failures", "Extraction failures"), ("calculation_failures", "Calculation failures"),
            ("engine_not_reproducible", "Engine not reproducible"),
            ("cost_usd", "Cost $"), ("cost_per_call_usd", "$ / call"), ("latency_mean_s", "s / call")]
    lines = ["| " + " | ".join(h for _, h in cols) + " |",
             "|" + "|".join("---" for _ in cols) + "|"]
    for r in comparison:
        lines.append("| " + " | ".join(_fmt(r.get(k)) for k, _ in cols) + " |")
    note = ("\nmin / max = spread of the suite's macro F1 across repeats. Rows / withheld / refusals / "
            "unverified cuts are totals over every run. Cost is blank when the price of a model is unknown "
            "(see --prices).\n")
    return "\n".join(lines) + "\n" + note


def _write_csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    if not rows:
        return
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow(r)


# ─────────────────────────────────────────────────────────────────────────────
# Cost estimate (no calls)
# ─────────────────────────────────────────────────────────────────────────────

def estimate(plan: BenchmarkPlan, prices: Optional[Dict[str, tuple]] = None,
             default_calls: int = 25, default_in: int = 6000, default_out: int = 2500) -> List[Dict[str, Any]]:
    """Rough spend before any live run.

    Calls per case come from the case's recording when it has one; tokens per
    call from the recordings' usage, else the defaults. Non-Claude models are
    assumed to use as many tokens as Claude did (image tokenisation differs, so
    treat this as an order of magnitude).
    """
    prices = prices or DEFAULT_PRICES
    calls_total, tin, tout, n = 0, 0, 0, 0
    max_in, max_req_out = 0, 0
    for c in plan.cases:
        rec_dir = Path(c.recording) if c.recording else None
        recs = LP.load_recording(rec_dir) if rec_dir is not None and rec_dir.is_dir() else []
        calls_total += len(recs) or default_calls
        for r in recs:
            try:
                req = json.loads((Path(str(rec_dir)) / r.call_dir / "request.json").read_text())
                max_req_out = max(max_req_out, int(req.get("max_tokens") or 0))
            except (OSError, ValueError):
                pass
            if not r.usage.get("cached") and r.usage.get("input_tokens"):
                tin += int(r.usage.get("input_tokens") or 0)
                tout += int(r.usage.get("output_tokens") or 0)
                max_in = max(max_in, int(r.usage.get("input_tokens") or 0))
                n += 1
    avg_in, avg_out = (tin / n, tout / n) if n else (default_in, default_out)
    # Worst case per call: twice the largest recorded input, and the full output
    # limit the request would carry (+ the reasoning headroom the provider adds).
    worst_in = 2 * max_in if max_in else 4 * default_in
    worst_out = max_req_out or 2 * default_out
    out = []
    for spec in plan.specs:
        provider, model = LP.parse_spec(spec)
        calls = calls_total * plan.repeats
        p = prices.get(model)
        usd = None if not p else round(calls * (avg_in * p[0] + avg_out * p[1]) / 1e6, 2)
        headroom = 16000 if provider in ("openai", "gemini") else 0
        worst = None if not p else round(calls * (worst_in * p[0] + (worst_out + headroom) * p[1]) / 1e6, 2)
        out.append({"spec": spec, "provider": provider, "paid": provider in PAID_PROVIDERS,
                    "est_calls": calls, "avg_in_tokens": int(avg_in), "avg_out_tokens": int(avg_out),
                    "est_usd": usd, "worst_usd": worst})
    return out


def load_prices(path: Optional[str]) -> Dict[str, tuple]:
    prices = dict(DEFAULT_PRICES)
    if path:
        for k, v in json.loads(Path(path).read_text()).items():
            prices[k] = tuple(v)
    return prices
