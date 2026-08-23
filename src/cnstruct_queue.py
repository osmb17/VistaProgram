from __future__ import annotations

import logging
import threading
import uuid

logger = logging.getLogger(__name__)

DEFAULT_QUEUE_NAME = "cnstruct"

# ── Active thread registry for local-mode watchdog ────────────────────────────
_active_threads: dict[str, threading.Thread] = {}
_threads_lock = threading.Lock()


def enqueue_pipeline_job(
    job_id: str,
    db_path: str,
    out_root: str,
    model: str,
    redis_url: str,
    queue_name: str = DEFAULT_QUEUE_NAME,
    render_only: bool = False,
) -> str:
    """
    Enqueue a pipeline job on Redis/RQ or local thread.

    Returns the task id so API callers can correlate queue-level state.
    """
    # Local in-process fallback mode for environments without Redis.
    if str(redis_url).startswith("local://"):
        from .cnstruct_tasks import process_job

        task_id = f"local-{uuid.uuid4().hex[:12]}"
        t = threading.Thread(
            target=_local_job_wrapper,
            args=(task_id, job_id, db_path, out_root, model, render_only),
            name=f"cnstruct-{job_id}",
            daemon=True,
        )
        with _threads_lock:
            _active_threads[task_id] = t
        t.start()
        logger.info("Enqueued local job %s (task_id=%s)", job_id, task_id)
        return task_id

    try:
        from redis import Redis
        from rq import Queue
    except Exception as exc:
        raise RuntimeError(
            "Queue dependencies missing. Install with: pip install redis rq"
        ) from exc

    q = Queue(name=queue_name, connection=Redis.from_url(redis_url))
    job = q.enqueue(
        "src.cnstruct_tasks.process_job",
        job_id,
        db_path,
        out_root,
        model,
        render_only,
        job_timeout="6h",
        result_ttl=86400,
        failure_ttl=604800,
    )
    return str(job.id)


def _local_job_wrapper(task_id: str, job_id: str, db_path: str, out_root: str,
                       model: str, render_only: bool = False) -> None:
    """Wraps process_job so we can clean up the thread registry when done."""
    from .cnstruct_tasks import process_job
    try:
        process_job(job_id, db_path, out_root, model, render_only=render_only)
    finally:
        with _threads_lock:
            _active_threads.pop(task_id, None)


def get_local_queue_depth() -> int:
    """Return number of active local-mode job threads."""
    with _threads_lock:
        return sum(1 for t in _active_threads.values() if t.is_alive())
