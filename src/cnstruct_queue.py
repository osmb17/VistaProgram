from __future__ import annotations

import threading
import uuid
from typing import Optional


DEFAULT_QUEUE_NAME = "cnstruct"


def enqueue_pipeline_job(
    job_id: str,
    db_path: str,
    out_root: str,
    model: str,
    redis_url: str,
    queue_name: str = DEFAULT_QUEUE_NAME,
) -> str:
    """
    Enqueue a pipeline job on Redis/RQ.

    Returns the RQ task id so API callers can correlate queue-level state.
    """
    # Local in-process fallback mode for environments without Redis.
    # Use: --redis-url local://inproc
    if str(redis_url).startswith("local://"):
        from .cnstruct_tasks import process_job

        task_id = f"local-{uuid.uuid4().hex[:12]}"
        t = threading.Thread(
            target=process_job,
            args=(job_id, db_path, out_root, model),
            name=f"cnstruct-{job_id}",
            daemon=True,
        )
        t.start()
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
        job_timeout="6h",
        result_ttl=86400,
        failure_ttl=604800,
    )
    return str(job.id)
