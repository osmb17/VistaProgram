from __future__ import annotations

from typing import Optional
import logging


def run_worker(redis_url: str, queue_name: str = "cnstruct") -> None:
    """
    Start an RQ worker for Cnstruct background pipeline jobs.
    """
    if str(redis_url).startswith("local://"):
        # Local in-process queue mode runs jobs in background threads directly 
        # from the API process, so a separate worker process is unnecessary.
        print("Cnstruct worker: local queue mode detected; no worker needed.")
        return

    try:
        from redis import Redis
        from rq import Queue, Worker
    except Exception as exc:
        raise RuntimeError(
            "Worker dependencies missing. Install with: pip install redis rq"
        ) from exc

    conn = Redis.from_url(redis_url)
    queue = Queue(queue_name, connection=conn)
    worker = Worker([queue], connection=conn)
    worker.work()
