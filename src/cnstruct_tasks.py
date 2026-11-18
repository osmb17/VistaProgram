from __future__ import annotations

import json
import logging
import os
import threading
import time
import traceback
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .cnstruct_store import JobStore
from .pipeline import run as run_pipeline

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Alert webhook helper
# ---------------------------------------------------------------------------

def _send_alert_webhook(
    job_id: str,
    status: str,
    message: str,
    error: str = "",
    pdf_name: str = "",
) -> None:
    """
    POST a JSON alert to CNSTRUCT_ALERT_WEBHOOK_URL (if configured).
    Fires for job failures and timeouts.  Best-effort — never raises.
    """
    url = os.getenv("CNSTRUCT_ALERT_WEBHOOK_URL", "").strip()
    if not url:
        return
    payload = {
        "job_id": job_id,
        "status": status,
        "message": message,
        "error": error[-2000:] if error else "",  # truncate for payload size
        "pdf_name": pdf_name,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    try:
        data = json.dumps(payload).encode()
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            logger.info(
                "Alert webhook fired for job %s → HTTP %s", job_id, resp.status
            )
    except Exception as exc:
        logger.warning("Alert webhook failed for job %s: %s", job_id, exc)

# ── Concurrency cap ───────────────────────────────────────────────────────────
# Prevent >N simultaneous heavy LLM calls (configurable via env).
_MAX_CONCURRENT = int(os.getenv("CNSTRUCT_MAX_CONCURRENT_JOBS", "3"))
_job_semaphore = threading.Semaphore(_MAX_CONCURRENT)

# ── Graceful shutdown flag ────────────────────────────────────────────────────
_shutdown_requested = False


def request_shutdown() -> None:
    """Signal that the worker should not start new jobs after the current one."""
    global _shutdown_requested
    _shutdown_requested = True
    logger.info("Worker: graceful shutdown requested — will stop after current job.")


def process_job(job_id: str, db_path: str, out_root: str, model: str,
                render_only: bool = False) -> None:
    """
    RQ worker entrypoint for one Cnstruct extraction job.

    Enhancements (Tier 3/4):
    - Emits structured progress events via store.push_progress()
    - Writes worker heartbeat every 30s during extraction
    - Records per-job metrics (pages, LLM calls, elapsed time)
    - Respects graceful shutdown flag
    - Concurrency cap via semaphore
    """
    if _shutdown_requested:
        logger.info("process_job: shutdown requested — rejecting job %s", job_id)
        return

    store = JobStore(Path(db_path))
    job = store.get_job(job_id)
    if not job:
        logger.error("process_job: unknown job_id=%s", job_id)
        return

    pdf_path = Path(job["pdf_path"])
    out_dir = Path(job["out_dir"])
    pages = job.get("pages")
    ocr = bool(job.get("ocr", False))
    from .llm_claude import DEFAULT_PRO_MODEL
    model_name = model or str(job.get("model") or DEFAULT_PRO_MODEL)
    # Defence in depth for the model policy: whatever queued this, an
    # extraction never runs on another model and is never switched to Opus
    # behind the job's back. Render-only work makes no model call.
    if not render_only:
        from . import pro_model_policy
        blocked = pro_model_policy.extraction_block(model_name)
        if blocked:
            logger.error("process_job: model policy refused job %s on %s", job_id, model_name)
            store.update_job_status(job_id, "failed", message="Model policy: extraction not started", error=blocked)
            return
    logger.info("process_job: job %s runs on model %s (render_only=%s)", job_id, model_name, render_only)
    worker_pid = os.getpid()
    pdf_name = pdf_path.name

    # ── Wait for concurrency slot ─────────────────────────────────────────────
    acquired = _job_semaphore.acquire(blocking=True, timeout=300)
    if not acquired:
        logger.error("process_job: could not acquire concurrency slot for %s", job_id)
        store.update_job_status(job_id, "failed", message="Concurrency limit — try again")
        return

    try:
        _run_job(store, job_id, pdf_path, out_dir, pages, ocr, model_name, worker_pid,
                 pdf_name=pdf_path.name, render_only=render_only)
    finally:
        _job_semaphore.release()


def _run_job(
    store: JobStore,
    job_id: str,
    pdf_path: Path,
    out_dir: Path,
    pages,
    ocr: bool,
    model_name: str,
    worker_pid: int,
    pdf_name: str = "",
    render_only: bool = False,
) -> None:
    """Inner job runner with heartbeat thread, progress callbacks, and metrics."""

    # ── Init metrics ─────────────────────────────────────────────────────────
    store.init_metrics(job_id)

    # ── Heartbeat thread (writes every 30s while job is active) ───────────────
    _heartbeat_stop = threading.Event()

    def _heartbeat_loop():
        while not _heartbeat_stop.is_set():
            try:
                store.write_heartbeat(current_job_id=job_id, worker_pid=worker_pid)
            except Exception:
                pass
            _heartbeat_stop.wait(30)

    hb_thread = threading.Thread(target=_heartbeat_loop, name=f"hb-{job_id}", daemon=True)
    hb_thread.start()

    # ── Progress callback ─────────────────────────────────────────────────────
    _page_times: list[float] = []
    _last_page_ts: list[float] = [time.monotonic()]

    def _progress_cb(stage: str, message: str, pct: int, page_current=None, page_total=None):
        """Push a milestone to the DB so the SSE endpoint can stream it."""
        store.push_progress(
            job_id=job_id,
            stage=stage,
            message=message,
            pct=pct,
            page_current=page_current,
            page_total=page_total,
        )
        # Compute ETA from rolling average of per-page times
        if stage == "extracting" and page_current and page_total:
            now = time.monotonic()
            elapsed = now - _last_page_ts[0]
            _last_page_ts[0] = now
            if page_current > 1:  # skip first page (cold start skew)
                _page_times.append(elapsed)
            if _page_times and page_total:
                avg = sum(_page_times) / len(_page_times)
                remaining = avg * (page_total - page_current)
                eta_msg = f"{message} (ETA ~{int(remaining)}s)"
                # Update message with ETA inline (non-blocking best-effort)
                try:
                    store.update_job_status(job_id, "processing", message=eta_msg)
                except Exception:
                    pass

    store.update_job_status(job_id, "processing", message="Running pipeline")
    store.push_progress(job_id, "started", "Pipeline started", 2)

    # ── Job timeout guard (item 3) ────────────────────────────────────────────
    _job_timeout_s = int(os.getenv("CNSTRUCT_JOB_TIMEOUT_SECONDS", "900"))  # default 15 min
    _timed_out = threading.Event()

    def _on_timeout():
        _timed_out.set()
        logger.error(
            "process_job: job %s exceeded timeout of %ds — marking failed.",
            job_id, _job_timeout_s,
        )
        _timeout_msg = f"Job timed out after {_job_timeout_s}s (runaway LLM loop?)"
        _timeout_err = f"TimeoutError: job exceeded {_job_timeout_s}s limit"
        store.update_job_status(
            job_id,
            "failed",
            message=_timeout_msg,
            error=_timeout_err,
        )
        store.push_progress(job_id, "failed", f"Timed out after {_job_timeout_s}s", 100)
        _send_alert_webhook(job_id, "failed", _timeout_msg, _timeout_err, pdf_name)
        # Note: we cannot kill the thread from here, but the flag lets callers detect it.
        # For forcible kill, deploy with a separate watchdog process or use RQ job timeouts.

    _timeout_timer = threading.Timer(_job_timeout_s, _on_timeout)
    _timeout_timer.daemon = True
    _timeout_timer.start()

    started_at = time.monotonic()
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        run_pipeline(
            pdf=pdf_path,
            out_dir=out_dir,
            job_id=job_id,
            pages=pages,
            model=model_name,
            ocr=ocr,
            progress_cb=_progress_cb,
            render_only=render_only,
        )
        if _timed_out.is_set():
            # Timeout fired while pipeline was running — don't overwrite failed status
            logger.warning("process_job: pipeline completed after timeout was set for %s", job_id)
            return
        elapsed = time.monotonic() - started_at

        # ── Read token usage written by pipeline (item 4) ─────────────────────
        _token_metrics: dict = {}
        _token_file = out_dir / "debug" / "token_usage.json"
        if _token_file.exists():
            try:
                with open(_token_file) as _tf:
                    _td = json.load(_tf)
                _token_metrics = {
                    "llm_calls": int(_td.get("llm_calls", 0)),
                    "llm_tokens": int(_td.get("total_tokens", 0)),
                }
            except Exception:
                pass  # best-effort; don't break job completion

        store.update_metrics(
            job_id,
            processing_seconds=round(elapsed, 1),
            finished_at=datetime.now(timezone.utc).isoformat(),
            **_token_metrics,
        )
        if render_only:
            # Rendered but not extracted. A distinct state on purpose: the user
            # can open the sheets now, and "completed" would wrongly imply a
            # barlist exists.
            store.update_job_status(
                job_id, "rendered",
                message="Sheets ready — review them, then generate the barlist")
            logger.info("process_job: rendered %s in %.1fs (no extraction)",
                        job_id, elapsed)
            return
        store.update_job_status(job_id, "completed", message="Ready for review")
        logger.info(
            "process_job: completed %s in %.1fs  llm_calls=%d  tokens=%d",
            job_id, elapsed,
            _token_metrics.get("llm_calls", 0),
            _token_metrics.get("llm_tokens", 0),
        )

    except Exception:
        if _timed_out.is_set():
            return  # timeout handler already wrote the status
        elapsed = time.monotonic() - started_at
        err = traceback.format_exc()[-4000:]
        logger.exception("process_job failed for %s", job_id)

        # ── Partial result recovery (item 3) ─────────────────────────────────
        # If barlist.csv already exists (written by a previous partial export),
        # mark as "partial" instead of "failed" so partial results are accessible.
        barlist_path = out_dir / "barlist.csv"
        if barlist_path.exists() and barlist_path.stat().st_size > 0:
            status = "partial"
            message = f"Partial results available ({int(barlist_path.stat().st_size/1024)}KB barlist)"
        else:
            status = "failed"
            message = "Pipeline failed — no output produced"

        # Best-effort token read even on failure (partial run may have written usage)
        _err_token_metrics: dict = {}
        _token_file = out_dir / "debug" / "token_usage.json"
        if _token_file.exists():
            try:
                with open(_token_file) as _tf:
                    _td = json.load(_tf)
                _err_token_metrics = {
                    "llm_calls": int(_td.get("llm_calls", 0)),
                    "llm_tokens": int(_td.get("total_tokens", 0)),
                }
            except Exception:
                pass

        store.update_metrics(
            job_id,
            processing_seconds=round(elapsed, 1),
            finished_at=datetime.now(timezone.utc).isoformat(),
            **_err_token_metrics,
        )
        store.update_job_status(job_id, status, message=message, error=err)
        store.push_progress(job_id, "failed", message, 100)
        _send_alert_webhook(job_id, status, message, err, pdf_name)

    finally:
        _timeout_timer.cancel()
        _heartbeat_stop.set()
        hb_thread.join(timeout=5)
