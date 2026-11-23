"""Send to PRO Takeoff: one PDF attachment -> a new PRO job.

What is sent is the original attachment (the default) or, chosen explicitly,
one stored version of a marked copy of it. Each source (the original, or a
given copy and version) has its own link and its own PRO job.

The upload goes through PRO's own upload path (``_create_pdf_job`` in
src/cnstruct_api.py, the same code as ``POST /api/v1/jobs/upload``) with
``extract=False``: PRO renders the sheets and stops. No model call is made
here; the estimator starts paid extraction inside PRO, explicitly.

Front Desk never reads anything back from the job beyond its status: no bar
quantities are copied into the order, nothing is multiplied by a cage count,
nothing is approved or released. PRO's withheld-cut and evidence-review rules
stay where they are, in PRO.

Order of operations (each step is what makes the next one safe):
1. claim  - a pending link row reserves (order, attachment, source) in one
            write transaction, so a double click or a retry cannot make two
            jobs; a marked copy's bytes must hash to its version's SHA-256;
2. upload - those bytes, unchanged, through the PRO upload path;
3. verify - the PRO job's input file is re-read from disk and its SHA-256
            compared with the sent bytes'; only a match is accepted;
4. finish - the link becomes ``linked`` (or ``failed``, kept as history),
            with an audit event naming who started it and when.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from .marked_copies import MarkedCopyStore
from .workflow import Actor, FrontDeskError, FrontDeskStore, NotFound

log = logging.getLogger("cnstruct.frontdesk")

# Job states as PRO writes them (src/cnstruct_tasks.py). "rendered" is where
# a render-only job stops: sheets ready, no barlist.
STATUS_LABELS = {
    "queued": "Waiting to render sheets",
    "processing": "Rendering sheets",
    "rendered": "Sheets ready - start extraction in PRO",
    "completed": "Extracted in PRO - review there",
    "failed": "PRO job failed - open it in PRO",
}


@dataclass
class ProJobs:
    """What Front Desk needs from PRO; wired in src/cnstruct_api.py.

    ``create(principal, request, filename, data)`` runs PRO's upload path
    with ``extract=False`` and returns the job row; ``get(job_id)`` returns
    the job row or None."""
    create: Callable[[Any, Any, str, bytes], Awaitable[Dict[str, Any]]]
    get: Callable[[str], Optional[Dict[str, Any]]]


def _pdf_name(filename: Optional[str], index: int, source: Optional[Tuple[int, int]] = None) -> str:
    name = (filename or "").strip() or f"attachment-{index}.pdf"
    name = name if name.lower().endswith(".pdf") else name + ".pdf"
    if source is not None:
        # PRO names a job after its upload second and the first 60 characters
        # of the file name's stem, and writes the input file into that job's folder.
        # The marked copy's own name goes in front, so the original and each
        # marked version sent in the same second never share a PRO job id
        # (which would overwrite the earlier job's input file). PRO keeps only
        # the part after the last "/", so the prefix goes before the basename.
        # The version is shown in the app's numbering (stored version k = k+1;
        # 1 is the original); the API, link rows and audit keep storage numbers.
        base = PurePosixPath(name).name or f"attachment-{index}.pdf"
        name = f"Marked copy {source[0]} v{source[1] + 1} - {base}"
    return name


def _file_sha256(path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


async def send_to_pro(store: FrontDeskStore, pro: ProJobs, actor: Actor, principal: Any, request: Any,
                      order_id: str, index: int, *, marked: Optional[MarkedCopyStore] = None,
                      source: Optional[Tuple[int, int]] = None) -> Dict[str, Any]:
    """Claim, upload (extract=False), verify SHA-256, link. Returns
    ``{"link": ..., "existing": bool}``. A SHA mismatch is refused (409)
    after the failed attempt is recorded.

    ``source=(copy, version)`` (storage numbers) sends that stored marked-copy
    version instead of the original; it needs ``marked`` (the Markup switch)."""
    source_data: Optional[bytes] = None
    if source is not None:
        if marked is None:
            raise NotFound("Marked copies are not enabled.")
        # re-hashed against its version row here, and again inside the claim
        source_data = marked.read(order_id, index, source[0], source[1])
    claim = store.claim_pro_takeoff(actor, order_id, index, source=source, source_data=source_data)
    if claim["existing"]:
        return {"link": claim["link"], "existing": True}
    link = claim["link"]
    data: bytes = claim["data"]
    try:
        job = await pro.create(principal, request, _pdf_name(link["filename"], index, source), data)
    except Exception as exc:  # HTTPException from PRO's checks, or anything else
        detail = getattr(exc, "detail", None) or "PRO upload failed"
        store.finish_pro_takeoff(actor, link["link_id"], pro_job_id=None, pro_input_sha256=None,
                                 failure=f"upload_failed: {str(detail)[:300]}")
        log.info("frontdesk pro_takeoff upload failed order=%s link=%s", order_id, link["link_id"])
        raise
    job_id = str(job.get("job_id") or "") or None
    input_sha = _file_sha256(job.get("pdf_path"))
    final = store.finish_pro_takeoff(actor, link["link_id"], pro_job_id=job_id, pro_input_sha256=input_sha)
    if final["status"] != "linked":
        sent = "the original attachment" if source is None else "the marked copy"
        err = FrontDeskError(f"The PRO job's input does not match {sent} (SHA-256); "
                             "the link was not accepted.")
        err.status_code = 409
        raise err
    return {"link": final, "existing": False}


def with_pro_status(link: Dict[str, Any], pro: Optional[ProJobs]) -> Dict[str, Any]:
    """A link as the screen shows it: plus PRO's current job status (read
    live; nothing from the job's barlist)."""
    out = dict(link)
    job = pro.get(link["pro_job_id"]) if (pro and link.get("pro_job_id")) else None
    if link.get("pro_job_id") and job is None:
        out["pro"] = {"status": "missing", "label": "PRO job not found", "message": None,
                      "page_count": None, "updated_at": None}
    elif job is not None:
        status = str(job.get("status") or "")
        out["pro"] = {"status": status, "label": STATUS_LABELS.get(status, status),
                      "message": job.get("message"), "page_count": job.get("page_count"),
                      "updated_at": job.get("updated_at")}
    else:
        out["pro"] = None
    return out
