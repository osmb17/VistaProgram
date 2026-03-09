from __future__ import annotations

import logging
import traceback
from pathlib import Path

from .cnstruct_store import JobStore
from .pipeline import run as run_pipeline

logger = logging.getLogger(__name__)


def process_job(job_id: str, db_path: str, out_root: str, model: str) -> None:
    """
    RQ worker entrypoint for one Cnstruct extraction job.

    This function intentionally delegates all document logic to the existing
    pipeline so we do not fork behavior between CLI and API.
    """
    store = JobStore(Path(db_path))
    job = store.get_job(job_id)
    if not job:
        logger.error("process_job: unknown job_id=%s", job_id)
        return

    pdf_path = Path(job["pdf_path"])
    out_dir = Path(job["out_dir"])
    pages = job.get("pages")
    ocr = bool(job.get("ocr", False))
    model_name = model or str(job.get("model") or "claude-sonnet-4-5-20250929")

    store.update_job_status(job_id, "processing", message="Running pipeline")
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        run_pipeline(
            pdf=pdf_path,
            out_dir=out_dir,
            job_id=job_id,
            pages=pages,
            model=model_name,
            ocr=ocr,
        )
        store.update_job_status(job_id, "completed", message="Ready for review")
    except Exception:
        err = traceback.format_exc()[-4000:]
        logger.exception("process_job failed for %s", job_id)
        store.update_job_status(
            job_id,
            "failed",
            message="Pipeline failed",
            error=err,
        )

