from __future__ import annotations

import logging
import os
import signal
import threading
import time

logger = logging.getLogger(__name__)


def run_worker(redis_url: str, queue_name: str = "cnstruct") -> None:
    """
    Start an RQ worker for Cnstruct background pipeline jobs.

    Tier 4 additions:
    - Graceful shutdown on SIGTERM/SIGINT (finish current job, then exit)
    - Watchdog thread that monitors the RQ worker and restarts on crash
    - Worker health signal via DB heartbeat (written by process_job)
    """
    if str(redis_url).startswith("local://"):
        # Local in-process queue mode runs jobs in background threads directly
        # from the API process, so a separate worker process is unnecessary.
        logger.info("Cnstruct worker: local queue mode — no separate worker needed.")
        print("Cnstruct worker: local queue mode detected; no worker needed.")
        return

    try:
        from redis import Redis
        from rq import Queue, Worker
    except Exception as exc:
        raise RuntimeError(
            "Worker dependencies missing. Install with: pip install redis rq"
        ) from exc

    _shutdown = threading.Event()

    def _handle_signal(signum, frame):
        logger.info("Worker: received signal %s — requesting graceful shutdown.", signum)
        _shutdown.set()
        from .cnstruct_tasks import request_shutdown
        request_shutdown()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    max_restarts = int(os.getenv("CNSTRUCT_WORKER_MAX_RESTARTS", "5"))
    restart_count = 0

    while not _shutdown.is_set() and restart_count <= max_restarts:
        conn = Redis.from_url(redis_url)
        queue = Queue(queue_name, connection=conn)
        worker = Worker([queue], connection=conn)

        worker_thread = threading.Thread(
            target=_run_rq_worker,
            args=(worker,),
            name="rq-worker",
            daemon=True,
        )
        worker_thread.start()
        logger.info("Worker: RQ worker thread started (attempt %d/%d).", restart_count + 1, max_restarts + 1)

        # Monitor the worker thread — restart if it dies unexpectedly
        while worker_thread.is_alive() and not _shutdown.is_set():
            time.sleep(5)

        if _shutdown.is_set():
            logger.info("Worker: shutdown flag set — exiting watchdog loop.")
            break

        if not worker_thread.is_alive():
            restart_count += 1
            if restart_count <= max_restarts:
                logger.warning(
                    "Worker: RQ worker thread died unexpectedly. Restarting (%d/%d)…",
                    restart_count,
                    max_restarts,
                )
                time.sleep(2)
            else:
                logger.error("Worker: max restarts (%d) reached — giving up.", max_restarts)

    logger.info("Worker: exited cleanly.")


def _run_rq_worker(worker) -> None:
    """Target for the watchdog thread — runs the RQ worker's event loop."""
    try:
        worker.work()
    except Exception:
        logger.exception("RQ worker raised an exception.")
