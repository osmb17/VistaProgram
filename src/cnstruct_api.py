from __future__ import annotations

import asyncio
import collections
import hashlib
import hmac
import io
import json
import logging
import math
import os
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd
from dotenv import load_dotenv
from typing import Annotated
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi import Path as PathParam
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel
from starlette.middleware.base import BaseHTTPMiddleware

_api_logger = logging.getLogger(__name__)

from .cnstruct_diff import build_addendum_diff
from .cnstruct_queue import enqueue_pipeline_job, get_local_queue_depth
from .cnstruct_store import JobStore
from . import pro_auth
from . import job_marked_copies as _job_marked
from .llm_claude import ClaudeExtractor, live_model, model_request_kwargs
from .logging_config import configure_logging, compress_old_debug_dirs


# ── Allowed model names whitelist ─────────────────────────────────────────────
# Only these Claude model strings are accepted from clients.
# Update when Anthropic releases new model versions.
_ALLOWED_MODELS = {
    "claude-sonnet-5-5",
    "claude-sonnet-4-6",
    "claude-opus-5-5",
    "claude-opus-4-5-20251101",
    "claude-haiku-4-5-20251001",
    "claude-3-5-sonnet-20241022",
    "claude-3-5-haiku-20241022",
    "claude-3-opus-20240229",
    "claude-3-haiku-20240307",
}

# Model for a NEW PRO job when the client names none. Opus 5.5 is the
# live-validated extraction model. Jobs already in the store keep the model they
# were created with: extract/reprocess/chat read it from the job row, and a row
# with no stored model uses this default, never a silent Sonnet fallback.
from .llm_claude import DEFAULT_PRO_MODEL  # noqa: E402

# Marked-copy numbers in paths and queries are bounded (SQLite cannot bind an
# int above 2**63-1; an unbounded number would end as a 500, not a 422).
_STUDIO_MAX = 2**31 - 1
_StudioNumber = Annotated[int, PathParam(ge=1, le=_STUDIO_MAX)]
_StudioBaseVersion = Annotated[int, Query(ge=0, le=_STUDIO_MAX)]
_StudioOptionalVersion = Annotated[Optional[int], Query(ge=1, le=_STUDIO_MAX)]
assert DEFAULT_PRO_MODEL in _ALLOWED_MODELS


# ── Authentication / authorization ────────────────────────────────────────────
# See src/pro_auth.py. The shared CNSTRUCT_API_KEY and Classic-signed job URLs
# are no longer credentials here: identity is the caller's Clerk session, and
# signed links are minted by this service for the job's owner, GET-only.


# Per-job serialization for paid enqueues (process-local; PRO runs one process).
_job_locks: Dict[str, threading.Lock] = {}
_job_locks_guard = threading.Lock()


def _job_lock(job_id: str) -> threading.Lock:
    with _job_locks_guard:
        return _job_locks.setdefault(job_id, threading.Lock())


# ── Upload rate limiting (per-IP sliding window) ──────────────────────────────
_upload_windows: Dict[str, collections.deque] = {}
_upload_lock = threading.Lock()


def _check_upload_rate_limit(client_ip: str, max_per_hour: int) -> bool:
    """
    Return True if the request is within the allowed rate.
    Uses a sliding 1-hour window stored in memory.
    Thread-safe — called from async upload handler (runs in threadpool).
    """
    now = time.monotonic()
    window_secs = 3600.0
    with _upload_lock:
        dq = _upload_windows.setdefault(client_ip, collections.deque())
        while dq and dq[0] < now - window_secs:
            dq.popleft()
        if len(dq) >= max_per_hour:
            return False
        dq.append(now)
        return True


class JobOut(BaseModel):
    job_id: str
    status: str
    message: Optional[str] = None
    error: Optional[str] = None        # human-readable failure reason (item 3)
    filename: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    model: Optional[str] = None
    ocr: Optional[bool] = None
    # Pages rendered to PNG so far. The sheet viewer keys its tabs off this:
    # before extraction there are no rows to infer page numbers from.
    page_count: Optional[int] = None


class AddendumIn(BaseModel):
    old_job_id: str
    new_job_id: str


class ChatIn(BaseModel):
    job_id: str
    question: str  # validated to max 2000 chars in endpoint



# ── Track B7: human review of a barlist row ──────────────────────────────────
#
# Field ownership. Only "source interpretation" fields — what the drawing
# says — are correctable here. Everything the calculator derives from them
# (cut lengths, bend dims, shape) stays owned by the deterministic engine, so
# a reviewer can never hand-edit a derived value into disagreeing with the
# inputs it was computed from.
REVIEWABLE_FIELDS = (
    "BarMark", "BarSize", "Quantity", "Spacing", "Location", "Description",
)
# Derived by src/rebar_calculator.py. Listed so the API can reject an attempt
# explicitly rather than silently ignoring it.
DERIVED_FIELDS = (
    "Length", "CutLength", "CutLengthRaw", "CutLengthFinal",
    "EstimatedCutLength", "FabricatorCutLength", "JipDeduction",
    "DimA", "DimB", "DimC", "DimG", "BarShape", "BendType", "BendChartType",
)
# A customer revision ("Carlos wants the verticals at 48in") changes what the
# job builds, not how the drawing was read, so it may also set the bar length.
# Everything the calculator derives from that length is settled by
# derived_recalc.derived_after_revision, never typed in by hand.
REVISABLE_FIELDS = REVIEWABLE_FIELDS + ("Length",)
# The in-place row editor (PATCH /rows/{idx}) saves what the screen's edit form
# offers (the source fields plus the bend type and legs) and NeedsReview, the
# per-row acknowledge (the gate never reads it). Anything else (the review
# reason, a cut length, the shape) is refused: an override of NeedsReviewReason
# used to clear a fabrication hold, and a stored cut length was served as if the
# engine had computed it.
ROW_EDIT_FIELDS = REVIEWABLE_FIELDS + ("BendChartType", "DimA", "DimB", "DimC", "DimG", "NeedsReview")

# fpdf's core fonts are latin-1 only: one em dash in any cell (the title, or an
# engine row's "Circular cage — rings") failed the whole PDF export with a 500.
_PDF_ASCII = str.maketrans({"\u2014": "-", "\u2013": "-", "\u2018": "'", "\u2019": "'",
                            "\u201c": '"', "\u201d": '"', "\u2022": "*", "\u2026": "...",
                            "\u00d7": "x", "\u2032": "'", "\u2033": '"', "\u2192": "->"})


def _pdf_text(value: Any) -> str:
    return str(value).translate(_PDF_ASCII).encode("latin-1", "replace").decode("latin-1")


class RowReviewIn(BaseModel):
    """Confirm a row as-is, or correct one or more source fields.

    A confirmation carries no field changes and is never stored as a
    correction where old == new — they are different signals.
    """
    action: str                                   # 'confirm' | 'correct' | 'revise'
    fields: Dict[str, str] = {}                   # correct/revise: {field: new_value}
    note: str = ""
    corrector: str = ""
    feed_to_gold: bool = False
    # Optional: where on the drawing the reviewer verified the row,
    # {"page": int, "bbox": [x, y, w, h]} in rendered page pixels. Stored as
    # reviewer-supplied provenance; it never becomes the row's BBox.
    evidence_location: Optional[Dict[str, Any]] = None


class RowOverrideIn(BaseModel):
    field: str
    new_value: str
    feed_to_gold: bool = False
    # Optional reviewer explanation for the correction ("qty was the weight
    # column", "mark propagated from wrong detail", …). Stored alongside the
    # override and surfaced with feed_to_gold training pairs.
    note: str = ""


class ClearanceDecisionIn(BaseModel):
    """An engineering clearance approval. There is deliberately NO reviewer field: the
    reviewer is the authenticated caller, and an unknown field is refused."""
    model_config = {"extra": "forbid"}
    structure_key: str
    family: str
    field: str
    value_in: Any = None
    confirm_value_in: Any = None            # the value typed a second time
    confirm_structure_ref: str = ""         # the cage the reviewer confirms this is for
    reason: str = ""
    calc_fingerprint: str = ""              # the calculation the reviewer was shown
    expected_head_id: Optional[int] = None  # the latest decision the reviewer was shown
    request_id: str = ""


class ClearanceRevokeIn(BaseModel):
    model_config = {"extra": "forbid"}
    structure_key: str
    family: str
    field: str
    reason: str = ""
    expected_head_id: Optional[int] = None
    request_id: str = ""


class ReprocessIn(BaseModel):
    model: Optional[str] = None
    ocr: Optional[bool] = None
    pages: Optional[str] = None


class TriageItem(BaseModel):
    job_id: str
    row_idx: int
    field: str


# Weekly-review triage outcomes for a customer edit. 'gold' teaches the
# retrieval memory; 'bug' flags an engine/product issue to fix; 'dismissed'
# is no-action; 'pending' clears back to the untriaged queue.
TRIAGE_STATUSES = {"pending", "gold", "bug", "dismissed"}


class TriageIn(BaseModel):
    items: List[TriageItem]
    status: str


class CageCompletionIn(BaseModel):
    """Values a detailer typed to finish a withheld cage (Classic form)."""
    page_number: Optional[int] = None
    structure_ref: Optional[str] = None
    status: str = ""
    inputs: Dict[str, Any] = {}
    corrector: str = ""


class JobFeedbackIn(BaseModel):
    low_confidence: bool = False
    comment: str = ""


# ── Plan-workspace markup ────────────────────────────────────────────────────
# Geometry is canonical PAGE SPACE (the rendered sheet's own pixel grid), never
# screen pixels. `type` and `source` stay open strings so the same endpoint can
# later carry source='ai'/'system' overlays (ai_evidence, structure_region,
# bar_callout, discrepancy, correction) without a schema change.
MARKUP_SOURCES = {"user", "ai", "system"}


class MarkupIn(BaseModel):
    page: int
    type: str
    geometry: Dict[str, Any]
    source: str = "user"
    metadata: Dict[str, Any] = {}


# Where a page's scale came from. Trust status is derived from this server
# side (see JobStore.CONFIRMED_SOURCES) so no client can mark a guess as
# confirmed. 'ai_detected' is accepted now so detection can be added later
# without touching this contract; nothing produces it yet.
SCALE_SOURCES = {"manual_calibration", "manual_scale_entry", "pdf_metadata", "ai_detected"}


class CalibrationIn(BaseModel):
    inches_per_page_px: float
    ref_page_px: float
    ref_inches: float
    source: str = "manual_calibration"
    label: str = ""
    scale_factor: Optional[float] = None
    confidence: Optional[float] = None


BUG_STATUSES = {"open", "resolved"}


class BugStatusIn(BaseModel):
    items: List[TriageItem]
    status: str  # 'open' | 'resolved'
    resolution: str = ""


import re as _re

# ── Input sanitization helpers (item 5) ──────────────────────────────────────

def _sanitize_filename(raw: str, max_len: int = 200) -> str:
    """
    Return a filesystem-safe version of an uploaded filename.

    Rules:
    - Keep only alphanumeric, dash, underscore, dot, and space characters
    - Collapse runs of spaces/underscores to a single underscore
    - Strip leading/trailing dots and spaces
    - Enforce max_len limit on stem (preserving extension)
    - Guarantee the result is non-empty; fall back to "upload.pdf"
    """
    if not raw:
        return "upload.pdf"
    # Split extension safely
    name = Path(raw).name  # drop any directory component
    stem, _, ext = name.rpartition(".")
    if not stem:
        stem = name
        ext = ""
    else:
        ext = "." + ext.lower()

    # Allow: letters, digits, dash, underscore, space, dot (but not leading/trailing)
    cleaned = _re.sub(r"[^\w\s\-.]", "_", stem)
    cleaned = _re.sub(r"[\s_]+", "_", cleaned).strip("_. ")
    if not cleaned:
        cleaned = "upload"
    # Truncate to preserve room for extension
    cleaned = cleaned[: max(1, max_len - len(ext))]
    return cleaned + ext


def _make_job_id(ts: str, stem: str, suffix: str = "") -> str:
    """Build a safe, length-bounded job ID from timestamp + filename stem."""
    # ASCII only: \w would also keep non-ASCII letters, producing ids that the
    # authorization layer (pro_auth.JOB_ID_RE) refuses — locking owners out.
    safe_stem = _re.sub(r"[^A-Za-z0-9_\-]", "_", stem)[:60]
    base = f"CN_{ts}_{safe_stem}"
    if suffix:
        base += f"_{suffix}"
    return base[:96]


_JOB_ID_MAX_SUFFIX = 999


def _allocate_job_dir(out_root: Path, base_id: str, taken: Callable[[str], bool]) -> Tuple[str, Path]:
    """Claim a job id and its folder; never reuse either.

    Candidates are base_id, then base_id_2 ... base_id_999. One is used only when
    taken(candidate) is False (no job row) and its folder is created here with
    exist_ok=False. mkdir is atomic, so of two racing requests exactly one wins.
    """
    candidates = [base_id] + [f"{base_id}_{n}" for n in range(2, _JOB_ID_MAX_SUFFIX + 1)]
    for candidate in candidates:
        if taken(candidate):
            continue
        job_dir = out_root / candidate
        try:
            job_dir.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            continue
        return candidate, job_dir
    raise RuntimeError("could not allocate a job id")


def _validate_job_id(job_id: str) -> bool:
    """Return True if job_id matches expected CN_ format or legacy UUID format."""
    if not job_id or len(job_id) > 128:
        return False
    # fullmatch: re.match(...$) would also accept a trailing newline.
    return bool(_re.fullmatch(r"[A-Za-z0-9_\-]+", job_id))


def _parse_pages_arg(pages: str) -> Optional[List[int]]:
    """Parse a pages string like "1,2,3" or "1-5" or "1,3-5,7".

    Raises HTTPException 422 on malformed input (e.g. "1-3-5" → int("3-5") would
    previously raise ValueError and produce a confusing 500 response).
    """
    if not pages:
        return None
    out: List[int] = []
    for part in str(pages).split(","):
        p = part.strip()
        if not p:
            continue
        try:
            if "-" in p:
                a, b = p.split("-", 1)
                out.extend(range(int(a), int(b) + 1))
            else:
                out.append(int(p))
        except ValueError:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid pages value: '{p}'. Use format like '1,2,3' or '1-5'.",
            )
    return sorted(set(out)) if out else None


def _rendered_page_count(out_dir: Any) -> Optional[int]:
    """How many pages have been rasterised for this job, or None.

    Counted off disk rather than stored: rendering happens in a worker, and the
    viewer needs the number as soon as the PNGs land — including for a
    render-only job, which never produces the rows the count used to come from.
    """
    if not out_dir:
        return None
    try:
        pages_dir = Path(str(out_dir)) / "pages"
        if not pages_dir.is_dir():
            return None
        return sum(1 for f in pages_dir.glob("page_*.png"))
    except OSError:
        return None


def _job_to_out(job: Dict[str, Any]) -> JobOut:
    # Provide a human-readable failure reason from the error field (item 3)
    error_str = job.get("error")
    if error_str:
        # Trim to last 500 chars of traceback for readability
        error_str = str(error_str).strip()[-500:]
    return JobOut(
        job_id=str(job["job_id"]),
        status=str(job["status"]),
        message=job.get("message"),
        error=error_str,
        filename=job.get("filename"),
        created_at=job.get("created_at"),
        updated_at=job.get("updated_at"),
        model=job.get("model"),
        ocr=bool(job.get("ocr", False)),
        page_count=_rendered_page_count(job.get("out_dir")),
    )


def _load_engine_review(job: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Cages the pipeline withheld from fabrication (engine_review.json), or []."""
    p = Path(job["out_dir"]) / "engine_review.json"
    if not p.exists():
        return []
    try:
        items = json.loads(p.read_text(encoding="utf-8"))
        return items if isinstance(items, list) else []
    except (OSError, ValueError):
        return []


def _engine_review_summary(job: Dict[str, Any]) -> List[Dict[str, Any]]:
    from .engine_review import extracted_values, unique_items
    return [{
        "page_number": it.get("page_number"), "structure_ref": it.get("structure_ref"),
        "structure_label": it.get("structure_label"), "plan_code": it.get("plan_code"),
        "status": it.get("status"), "reason": it.get("reason"), "problems": it.get("problems") or [],
        "extracted_values": extracted_values(it),
        "withheld_rows": len(it.get("withheld_callouts") or []) + len(it.get("cross_pass_rows") or []),
        "cross_pass_conflict": bool(it.get("cross_pass_conflict")),
        "template_card": it.get("template_card"),
        "fabrication_rows": 0, "approval_ready": False,
    } for it in unique_items(_load_engine_review(job))]


def _blank_restricted_cut_lengths(df: Any, restricted: List[bool]) -> None:
    """Export view: a fabrication-restricted row prints no cut length, even one an
    older barlist.csv still carries (src/fabrication_gate.py)."""
    from .fabrication_gate import FABRICATION_COLUMNS
    if any(restricted):
        for c in (*FABRICATION_COLUMNS, "DimB"):
            if c in df.columns:
                df[c] = df[c].astype(object)      # a numeric column cannot hold the blank
    for i, flag in zip(df.index, restricted):
        if not flag:
            continue
        for c in FABRICATION_COLUMNS:
            if c in df.columns:
                df.at[i, c] = ""
        if "DimB" in df.columns and str(df.at[i, "BarShape"] if "BarShape" in df.columns else "").strip().lower() \
                in ("", "straight", "str"):
            df.at[i, "DimB"] = ""


def _barlist_has_restricted_cut(path: Path) -> bool:
    """True when barlist.csv holds a cut length on a row the fabrication gate restricts
    (a job written before the gate). Unreadable or missing: False, nothing to compare."""
    import csv as _csv
    from .fabrication_gate import gate_csv_row
    try:
        with path.open(newline="", encoding="utf-8") as f:
            return any(gate_csv_row(r) != r for r in _csv.DictReader(f))
    except (OSError, ValueError):
        return False


def _gated_barlist_response(path: Path, name: str, patches: Optional[Dict[int, Dict[str, str]]] = None) -> Any:
    import csv as _csv
    import io as _io
    from fastapi.responses import Response
    from .fabrication_gate import gate_csv_row
    with path.open(newline="", encoding="utf-8") as f:
        reader = _csv.DictReader(f)
        cols = list(reader.fieldnames or [])
        raw = list(reader)
    for i, patch in (patches or {}).items():      # engineering clearance approvals in force
        if 0 <= i < len(raw):
            raw[i].update({c: v for c, v in patch.items() if c in cols})
    rows = [gate_csv_row(r) for r in raw]
    buf = _io.StringIO()
    w = _csv.DictWriter(buf, fieldnames=cols)
    w.writeheader()
    w.writerows(rows)
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _barlist_missing(job: Dict[str, Any]) -> HTTPException:
    """No barlist.csv: say why. A job whose cages were all withheld is not 'not yet generated'."""
    items = _load_engine_review(job)
    if items:
        from .engine_review import describe
        return HTTPException(status_code=409, detail=describe(items, has_bars=False))
    return HTTPException(status_code=404, detail="Barlist not yet generated")


_BAR_SIZE_RE = re.compile(r"^#(?:[2-9]|1[0-8])$")


def _invalid_review_values(fields: Dict[str, Any]) -> Optional[str]:
    """Why a corrected value is unusable, or None. Never repairs the value:
    a reviewer typing "5" for a size is told so instead of guessed at."""
    if "Quantity" in fields:
        q = str(fields["Quantity"]).strip()
        if not q.isdigit() or int(q) > 100000:
            return "Quantity must be a whole number of bars (0-100000)"
    if "BarSize" in fields:
        if not _BAR_SIZE_RE.match(str(fields["BarSize"]).strip()):
            return "BarSize must be a standard size token #2-#18 (e.g. #5)"
    return None


def _load_barlist(job: Dict[str, Any]) -> pd.DataFrame:
    p = Path(job["out_dir"]) / "barlist.csv"
    if not p.exists():
        raise FileNotFoundError(str(p))
    df = pd.read_csv(p)
    if "Quantity" in df.columns and df["Quantity"].dtype.kind == "f":
        # One open count (blank Quantity: a withheld ring row, a count the drawing
        # does not print) makes pandas read the column as float, so every other
        # row would show "8.0" in /rows, the PDF and the XLSX. Keep whole counts
        # whole; the open one stays blank, never 0.
        vals = [None if pd.isna(v) else float(v) for v in df["Quantity"].tolist()]
        if None in vals and all(v is None or v.is_integer() for v in vals):
            df["Quantity"] = pd.Series([None if v is None else int(v) for v in vals], index=df.index, dtype=object)
    return df


_read_barlist_csv = _load_barlist      # the pipeline's own rows; create_app layers approvals on top


# Served at "/" everywhere except explicit open local development. Static: no
# scripts, no data, no links into the API.
_PRODUCTION_ROOT_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>CNSTRUCT PRO API</title>
<meta name="robots" content="noindex"></head>
<body><p>CNSTRUCT PRO API. Use the CNSTRUCT web app.</p></body></html>
"""


def create_app(
    out_root: Path = Path("out/cnstruct_jobs"),
    db_path: Path = Path("out/cnstruct/cnstruct.db"),
    redis_url: str = "local://inproc",
    queue_name: str = "cnstruct",
) -> FastAPI:
    load_dotenv()
    out_root = Path(out_root)
    db_path = Path(db_path)
    out_root.mkdir(parents=True, exist_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    preview_mode = str(os.getenv("CNSTRUCT_PREVIEW_MODE", "1")).strip().lower() not in {"0", "false", "no"}
    execution_redis_url = "local://inproc" if preview_mode else redis_url

    configure_logging()
    # A normal start ends maintenance mode: drop its marker so a database
    # restore can never run against this (writing) process.
    from . import ops_backup as _ops_backup
    _ops_backup.clear_maintenance_marker(db_path)
    store = JobStore(db_path)
    # PDF Studio in Takeoff: marked copies saved on the job. Off = no store, no routes.
    _studio = (_job_marked.JobMarkedCopyStore(db_path, _job_marked.default_marked_dir(db_path))
               if _job_marked.studio_enabled() else None)

    # ── Engineering clearance approvals (src/clearance_approval.py) ───────────
    # Every reader of the barlist inside this app (rows, XLSX, PDF, CSV download,
    # chat, diff) goes through _load_barlist below, so an approval in force and a
    # cut that is still withheld look the same on every output.
    from . import clearance_approval as _clearance

    def _clearance_items(job: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Pending / approved clearance items, computed from the pipeline's own rows."""
        try:
            rows = _read_barlist_csv(job).fillna("").to_dict(orient="records")
        except FileNotFoundError:
            rows = []
        return _clearance.pending_items(job, rows, store.list_clearance_decisions(job["job_id"]),
                                        store.get_overrides(job["job_id"]))

    def _clearance_patches(job: Dict[str, Any]) -> Dict[int, Dict[str, str]]:
        if not store.list_clearance_decisions(job["job_id"]):
            return {}                    # nothing was ever decided: the rows are as written
        try:
            return _clearance.row_patches(_clearance_items(job))
        except Exception:                # never let a recalculation problem release anything
            _api_logger.exception("clearance approvals could not be applied for %s; rows stay as written",
                             job.get("job_id"))
            return {}

    def _load_barlist(job: Dict[str, Any]) -> pd.DataFrame:   # noqa: F811 (shadows the module reader on purpose)
        df = _read_barlist_csv(job)
        for i, patch in _clearance_patches(job).items():
            if not (0 <= i < len(df)):
                continue
            for col, val in patch.items():
                if col in df.columns:
                    if df[col].dtype != object:
                        df[col] = df[col].astype(object)
                    df.at[i, col] = val
        return df

    # Compress old debug dirs on startup (non-blocking; runs in background)
    import threading as _threading
    _threading.Thread(
        target=compress_old_debug_dirs,
        args=(out_root,),
        daemon=True,
        name="log-retention",
    ).start()

    # Authorization runs as an app-wide dependency, i.e. after routing, on the
    # path parameters FastAPI resolved for the matched route (src/pro_auth.py).
    auth_cfg = pro_auth.AuthConfig.from_env()
    app = FastAPI(
        dependencies=[Depends(pro_auth.make_authorizer(auth_cfg, store))],
        title="Cnstruct API",
        version="0.1.0",
        # Hide OpenAPI schema in production to avoid leaking internal route details.
        docs_url=None if os.getenv("CNSTRUCT_HIDE_DOCS", "0").strip() not in {"0", "false"} else "/docs",
        redoc_url=None,
    )

    # ── Request body bounds (before CORS so a 413 still carries CORS headers;
    #    anonymous callers are refused earlier, before any body is read) ─────
    app.add_middleware(pro_auth.BodySizeLimitMiddleware)

    # ── CORS ─────────────────────────────────────────────────────────────────
    # Default: localhost origins only (safe for local dev / Docker).
    # Set CNSTRUCT_ALLOWED_ORIGINS=https://app.example.com for production.
    # Use "*" explicitly only if you truly need a public, unauthenticated API.
    # Includes the Vite dev server (5180) so the RebarGenerator desktop app's
    # "CnstructPRO" tab (upload-a-PDF flow, desktop/src/proApi.ts) can call this
    # API cross-origin in local dev without extra config. Widen via
    # CNSTRUCT_ALLOWED_ORIGINS for any other deployment.
    # https://app.cnstruct.io is in the defaults so the deployed frontend can
    # talk to a locally running extraction API (its VITE_PRO_API_BASE default
    # is 127.0.0.1:8081) until this backend is hosted properly.
    _cors_origins_env = os.getenv(
        "CNSTRUCT_ALLOWED_ORIGINS",
        "http://localhost:8081,http://127.0.0.1:8081,http://localhost:5180,http://127.0.0.1:5180,https://app.cnstruct.io",
    ).strip()
    _cors_origins = [o.strip() for o in _cors_origins_env.split(",") if o.strip()]
    if not _cors_origins:
        _cors_origins = ["http://localhost:8081", "http://127.0.0.1:8081",
                         "http://localhost:5180", "http://127.0.0.1:5180"]
    _cors_credentials = "*" not in _cors_origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=_cors_credentials,
        # PUT included: job feedback, plan-workspace markups and per-page scale
        # calibration are all idempotent upserts. Omitting it made those calls
        # fail from the browser with an opaque "Failed to fetch" while the same
        # request worked from curl.
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-API-Key", "Authorization"],
    )

    # ── Authentication / authorization (Clerk identity + job ownership) ─────
    # Keep signed-link signatures and any key-like query value out of every
    # log, including uvicorn's access log, which prints the full request target.
    pro_auth.install_log_redaction()
    app.add_middleware(pro_auth.ProAuthMiddleware, cfg=auth_cfg)
    _api_logger.info(
        "PRO auth: %s; signed read links %s; plan checks %s.",
        "Clerk sessions required" if auth_cfg.clerk_domain else "OPEN (local development only)",
        "on" if auth_cfg.link_secret else "off",
        "via CNSTRUCT Classic" if auth_cfg.classic_base else "not configured (signed-in paid calls are refused)",
    )

    def _dashboard_html() -> str:
        return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>cnstruct</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
  <link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'><rect width='32' height='32' rx='6' fill='%23000'/><text x='16' y='22' font-family='system-ui' font-size='14' font-weight='700' fill='%23fff' text-anchor='middle'>CN</text></svg>">
  <style>
    :root {
      --bg: #ffffff;
      --surface: #f7f7f8;
      --surface2: #eeeff1;
      --border: #d4d4d8;
      --border-strong: #a1a1aa;
      --ink: #18181b;
      --bright: #000000;
      --muted: #a1a1aa;
      --dim: #71717a;
      --accent: #000000;
      --accent-dim: #3f3f46;
      --accent-bg: rgba(0,0,0,0.04);
      --green: #16a34a;
      --red: #dc2626;
      --mono: 'SF Mono', 'Cascadia Code', 'JetBrains Mono', Consolas, 'Liberation Mono', monospace;
      --sans: -apple-system, BlinkMacSystemFont, 'Inter', 'Segoe UI', system-ui, sans-serif;
    }
    *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      color: var(--ink);
      font: 13px/1.45 var(--sans);
      background: var(--bg);
      min-height: 100vh;
      -webkit-font-smoothing: antialiased;
    }
    ::-webkit-scrollbar { width: 5px; height: 5px; }
    ::-webkit-scrollbar-track { background: transparent; }
    ::-webkit-scrollbar-thumb { background: #ccc; border-radius: 99px; }

    .shell {
      max-width: 1300px;
      margin: 0 auto;
      min-height: 100vh;
      position: relative;
      padding-top: 44px;
    }

    /* ── Top bar ── */
    .top-bar {
      background: #000;
      border-bottom: 1px solid #222;
      padding: 0 20px;
      height: 44px;
      display: flex;
      align-items: center;
      gap: 10px;
      position: fixed; top: 0; left: 0; right: 0; z-index: 30;
    }
    .logo {
      background: #fff; color: #000;
      font-family: var(--mono); font-weight: 800; font-size: 10px;
      letter-spacing: -0.5px; padding: 3px 6px; border-radius: 5px; line-height: 1;
    }
    .logo-text { font-family: var(--mono); font-size: 13px; font-weight: 700; color: #fff; }
    .logo-sep { color: #71717a; font-size: 12px; margin: 0 2px; }
    .logo-mod { font-family: var(--mono); font-size: 12px; color: #a1a1aa; }
    .top-actions { margin-left: auto; display: flex; gap: 8px; }

    /* ── Sidebar ── */
    .sidebar {
      position: fixed;
      top: 44px; left: 0;
      width: 260px;
      height: calc(100vh - 44px);
      background: var(--surface);
      border-right: 1px solid var(--border);
      z-index: 20;
      padding: 0;
      display: flex; flex-direction: column;
      transform: translateX(-100%);
      transition: transform .22s ease-out;
    }
    .shell.left-open .sidebar { transform: translateX(0); }
    .sb-head {
      padding: 12px 14px 8px;
      font-family: var(--mono); font-size: 10px; font-weight: 600;
      text-transform: uppercase; letter-spacing: 0.1em; color: var(--muted);
      border-bottom: 1px solid var(--border);
    }
    .sb-body { padding: 10px 12px; display: grid; gap: 6px; }
    .side-note { font-family: var(--mono); font-size: 10px; color: var(--muted); padding: 10px 14px; border-top: 1px solid var(--border); margin-top: auto; }

    /* ── Buttons ── */
    button {
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 7px 14px;
      background: var(--surface);
      color: var(--ink);
      font-family: var(--mono); font-size: 11px; font-weight: 600;
      cursor: pointer;
      transition: border-color .2s ease-out, background .2s ease-out, opacity .2s ease-out;
    }
    button:hover { border-color: var(--border-strong); background: var(--surface2); }
    .btn-primary {
      background: #000; color: #fff; border-color: #000;
      text-transform: uppercase; letter-spacing: 0.06em;
    }
    .btn-primary:hover { opacity: 0.82; background: #000; }
    .btn-primary[disabled] { opacity: 0.35; cursor: not-allowed; }
    .btn-ghost {
      background: none; border-color: #52525b; color: #d4d4d8;
      text-transform: uppercase; letter-spacing: 0.06em; font-size: 10px;
    }
    .btn-ghost:hover { color: #fff; border-color: #fff; }
    .rail-btn {
      width: 32px; height: 32px; padding: 0;
      border-radius: 7px;
      display: grid; place-items: center;
      font-size: 14px; color: #fff;
    }

    /* ── Pills ── */
    .pill {
      display: inline-flex; align-items: center; gap: 5px;
      border-radius: 20px; padding: 2px 10px;
      font-family: var(--mono); font-size: 9px; font-weight: 700;
      letter-spacing: 0.06em; text-transform: uppercase;
      border: 1px solid var(--border); background: var(--surface);
      color: var(--dim); white-space: nowrap;
    }
    .pill.good { color: var(--green); border-color: rgba(22,163,74,0.3); }
    .pill.bad { color: var(--red); border-color: rgba(220,38,38,0.3); }
    .pill.warn { color: #d97706; border-color: rgba(217,119,6,0.3); }

    /* ── Labels ── */
    .section-label {
      font-family: var(--mono); font-size: 9px; font-weight: 700;
      text-transform: uppercase; letter-spacing: 0.1em;
      color: var(--muted); margin-bottom: 6px;
    }
    .muted { color: var(--muted); }

    /* ── Main ── */
    .main-area {
      padding: 24px;
      max-width: 900px;
      margin: 0 auto;
    }

    /* ── Hero ── */
    .hero {
      margin-bottom: 24px;
      padding-bottom: 18px;
      border-bottom: 1px solid var(--border);
    }
    .hero h1 {
      font-family: var(--sans);
      font-size: 22px; font-weight: 700;
      color: var(--bright);
      letter-spacing: -0.5px;
      margin-bottom: 4px;
    }
    .hero p {
      font-size: 13px; color: var(--dim);
      font-family: var(--sans);
    }

    /* ── Composer ── */
    .composer {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 14px 16px;
      margin-bottom: 14px;
      box-shadow: 0 1px 4px rgba(0,0,0,0.05);
      transition: border-color .2s ease-out, box-shadow .2s ease-out;
    }
    .composer:focus-within {
      border-color: var(--border-strong);
      box-shadow: 0 2px 8px rgba(0,0,0,0.09);
    }
    .composer-row {
      display: grid;
      grid-template-columns: 34px 1fr 42px;
      gap: 8px; align-items: center;
    }
    .file-btn {
      width: 34px; height: 34px; padding: 0;
      border-radius: 8px;
      display: grid; place-items: center;
      font-size: 16px; color: var(--bright);
    }
    .composer textarea {
      width: 100%;
      min-height: 48px; max-height: 140px;
      resize: vertical;
      border: none; background: transparent;
      font: 13px/1.5 var(--sans);
      color: var(--ink); outline: none;
      padding: 8px 4px;
    }
    .composer textarea::placeholder { color: var(--muted); font-family: var(--sans); }
    .send-btn {
      width: 38px; height: 38px; padding: 0;
      border-radius: 9px;
      font-size: 16px; color: var(--bright);
    }
    .composer-tools {
      margin-top: 10px;
      display: flex; align-items: center; gap: 8px;
    }
    .file-chip {
      font-family: var(--mono); font-size: 11px;
      padding: 5px 12px; border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--bg);
      color: var(--dim);
      flex: 1; min-width: 0;
      white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
      transition: border-color .2s ease-out;
    }
    .file-chip.empty { color: var(--muted); }
    .file-chip.loaded { border-color: var(--border-strong); color: var(--ink); }
    input[type=file] { display: none; }

    /* ── Chips ── */
    .chip-row {
      display: flex; flex-wrap: wrap; gap: 6px;
      margin-bottom: 16px;
    }
    .chip {
      border: 1px solid var(--border); border-radius: 20px;
      padding: 5px 13px; background: var(--surface);
      font-family: var(--mono); font-size: 9px; font-weight: 600;
      text-transform: uppercase; letter-spacing: 0.06em;
      color: var(--dim); cursor: pointer;
      transition: color .2s ease-out, border-color .2s ease-out, background .2s ease-out;
    }
    .chip:hover { color: var(--bright); border-color: var(--bright); background: var(--surface2); }

    /* ── Card ── */
    .card {
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 12px;
      margin-bottom: 14px;
      box-shadow: 0 1px 4px rgba(0,0,0,0.06);
      overflow: hidden;
    }
    .card-head {
      display: flex; justify-content: space-between; align-items: center;
      padding: 10px 16px;
      border-bottom: 1px solid var(--border);
      background: var(--surface2);
    }
    .card-head h3 {
      font-family: var(--mono); font-size: 10px; font-weight: 700;
      text-transform: uppercase; letter-spacing: 0.1em;
      color: var(--dim);
    }
    .card-body { padding: 16px; }

    /* ── Chat log ── */
    .chat-log {
      min-height: 300px; max-height: 420px;
      overflow: auto;
      display: grid; gap: 6px; align-content: start;
      padding: 14px;
    }
    .bubble {
      padding: 10px 14px; border-radius: 10px;
      border: 1px solid var(--border);
      font-family: var(--mono); font-size: 12px;
      white-space: pre-wrap; word-break: break-word;
      background: var(--surface);
      color: var(--dim);
    }
    .bubble.user {
      background: #000;
      border-color: #000;
      color: #fff;
    }

    /* ── Status strip ── */
    .status-strip {
      display: grid; gap: 12px;
      padding: 14px;
      border-top: 1px solid var(--border);
    }
    .status-head {
      display: flex; justify-content: space-between;
      align-items: center; gap: 10px; flex-wrap: wrap;
    }
    .status-meta { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
    .progress-track {
      width: 100%; height: 3px;
      background: var(--surface2);
      border-radius: 99px; overflow: hidden;
    }
    .progress-bar {
      height: 100%; width: 0%;
      background: #000;
      transition: width .35s ease-out;
      border-radius: 99px;
    }
    .progress-grid { display: grid; gap: 5px; }
    .progress-row {
      display: flex; justify-content: space-between;
      align-items: center; gap: 10px;
      padding: 7px 12px;
      border: 1px solid var(--border); border-radius: 8px;
      background: var(--surface);
      font-size: 12px;
      transition: background .2s ease-out;
    }
    .progress-row.done { background: var(--surface2); }
    .progress-row .state {
      font-family: var(--mono); font-size: 9px; font-weight: 700;
      text-transform: uppercase; letter-spacing: 0.08em;
      color: var(--muted);
    }

    /* ── Artifact / meta rows ── */
    .artifact-list, .meta-list { display: grid; gap: 5px; }
    .artifact-row, .meta-row {
      display: flex; justify-content: space-between;
      gap: 12px; padding: 7px 12px;
      border: 1px solid var(--border); border-radius: 8px;
      background: var(--surface); font-size: 12px;
    }
    .artifact-list.inline { grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); }
    .artifact-list.inline .artifact-row { align-items: center; }
    .artifact-row a {
      font-family: var(--mono); font-size: 10px; font-weight: 700;
      text-transform: uppercase; letter-spacing: 0.06em;
      color: var(--bright); text-decoration: none;
    }
    .artifact-row a:hover { text-decoration: underline; }

    .mini-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
    input, select {
      width: 100%;
      border: 1px solid var(--border); border-radius: 8px;
      padding: 8px 12px;
      background: var(--bg); color: var(--ink);
      font: 12px/1.4 var(--mono);
      outline: none;
      transition: border-color .2s ease-out;
    }
    input:focus { border-color: var(--bright); }
    input::placeholder { color: var(--muted); }
    .checkbox {
      display: inline-flex; align-items: center; gap: 7px;
      font-family: var(--mono); font-size: 11px; color: var(--dim);
    }
    .checkbox input { width: auto; accent-color: #000; }
    pre {
      margin: 0; padding: 12px;
      border-radius: 8px;
      background: var(--surface); border: 1px solid var(--border);
      font-family: var(--mono); font-size: 11px;
      color: var(--dim);
      white-space: pre-wrap; word-break: break-word;
      overflow: auto; max-height: 260px;
    }

    /* ── Modal ── */
    .modal-backdrop {
      position: fixed; inset: 0;
      background: rgba(0,0,0,0.35);
      display: none; align-items: center; justify-content: center;
      z-index: 40; padding: 18px;
      backdrop-filter: blur(2px);
    }
    .modal-backdrop.open { display: flex; }
    .modal {
      width: min(100%, 480px);
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 20px;
      display: grid; gap: 14px;
      box-shadow: 0 12px 40px rgba(0,0,0,0.15);
    }
    .modal-head {
      display: flex; justify-content: space-between;
      align-items: start; gap: 12px;
    }
    .modal-title {
      font-family: var(--mono); font-size: 14px; font-weight: 700;
      color: var(--bright);
    }
    .modal-sub { font-family: var(--mono); font-size: 11px; color: var(--dim); margin-top: 3px; }
    .close-btn { width: 28px; height: 28px; padding: 0; font-size: 13px; border-radius: 7px; }
    .model-pills { display: flex; gap: 6px; flex-wrap: wrap; }
    .model-pill {
      border: 1px solid var(--border); background: var(--surface);
      color: var(--dim); border-radius: 8px;
      padding: 7px 14px; cursor: pointer;
      font: 11px/1.2 var(--mono);
      text-transform: uppercase; letter-spacing: 0.06em;
      transition: background .2s ease-out, border-color .2s ease-out, color .2s ease-out;
    }
    .model-pill.active {
      background: #000; border-color: #000; color: #fff;
    }
    .modal-actions { display: flex; justify-content: flex-end; gap: 8px; }

    @media (max-width: 1080px) {
      .sidebar { width: calc(100vw - 24px); }
    }
    @media (max-width: 720px) {
      .main-area { padding: 14px; }
      .composer-row { grid-template-columns: 34px 1fr; }
      .send-btn { grid-column: 2; justify-self: end; }
      .mini-grid { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>

<div class="top-bar">
  <button class="rail-btn" onclick="toggleLeftRail()" title="Jobs">&#9776;</button>
  <span class="logo">CN</span>
  <span class="logo-text">cnstruct</span>
  <span class="logo-sep">/</span>
  <span class="logo-mod">production api</span>
  <div class="top-actions">
    <button class="btn-ghost" onclick="openFilePicker()">+ NEW RUN</button>
    <button class="btn-ghost" onclick="clearWorkspace()">CLEAR</button>
  </div>
</div>

<div class="shell" id="shell">
  <aside class="sidebar">
    <div class="sb-head">Job History</div>
    <div style="padding:8px 12px;border-bottom:1px solid var(--border);">
      <input id="sbSearch" placeholder="Search filename…" oninput="debounceSbSearch()" style="font-size:11px;padding:5px 10px;" />
    </div>
    <div style="padding:6px 12px;border-bottom:1px solid var(--border);display:flex;gap:4px;flex-wrap:wrap;">
      <button class="chip" onclick="setSbFilter('')" id="sbFAll" style="font-size:9px;padding:3px 8px;">All</button>
      <button class="chip" onclick="setSbFilter('processing')" id="sbFProc" style="font-size:9px;padding:3px 8px;">Running</button>
      <button class="chip" onclick="setSbFilter('completed')" id="sbFDone" style="font-size:9px;padding:3px 8px;">Done</button>
      <button class="chip" onclick="setSbFilter('failed')" id="sbFFail" style="font-size:9px;padding:3px 8px;">Failed</button>
    </div>
    <div style="padding:6px 12px;border-bottom:1px solid var(--border);display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
      <span style="font-size:9px;color:var(--dim);white-space:nowrap;">Date range:</span>
      <input type="date" id="sbAfter" onchange="debounceSbSearch()" title="After date"
             style="font-size:9px;padding:3px 5px;flex:1;min-width:0;" />
      <span style="font-size:9px;color:var(--dim);">–</span>
      <input type="date" id="sbBefore" onchange="debounceSbSearch()" title="Before date"
             style="font-size:9px;padding:3px 5px;flex:1;min-width:0;" />
      <button onclick="clearSbDates()" title="Clear dates"
              style="font-size:9px;padding:2px 6px;line-height:1;">✕</button>
    </div>
    <div class="sb-body" id="sbJobList" style="overflow:auto;max-height:calc(100vh - 265px);gap:4px;"></div>
    <div class="side-note" id="sbNote">Loading…</div>
  </aside>

  <div class="main-area">
    <section class="hero">
      <h1>cnstruct</h1>
      <p>Production API &mdash; rebar extraction, chat, addendum diff</p>
    </section>

    <section class="composer">
      <div class="composer-row">
        <input type="file" id="file" name="file" accept=".pdf" multiple style="display:none" onchange="updateSelectedFile()" />
        <button class="file-btn" onclick="openFilePicker()" title="Add file">+</button>
        <textarea id="chatQ" placeholder="Ask about quantities, bar bends, review flags, addendums, or a specific structure..."></textarea>
        <button class="send-btn" onclick="handleSend()">&uarr;</button>
      </div>
      <div class="composer-tools">
        <div id="fileChip" class="file-chip empty">No file selected</div>
      </div>
    </section>

    <div class="chip-row">
      <button class="chip" onclick="setPrompt('Summarize the selected job and list the main structures with any missing information.')">Summary</button>
      <button class="chip" onclick="setPrompt('List all review-flagged bars in the selected job and explain why they need review.')">Review Flags</button>
      <button class="chip" onclick="setPrompt('Explain the barlist for the selected job like a rebar detailer would.')">Barlist</button>
      <button class="chip" onclick="setPrompt('Find all hoop, tie, and spiral bars in the selected job and summarize their sizes and counts.')">Cage Steel</button>
      <button class="chip" onclick="primeDiffPrompt()">Addendum Diff</button>
    </div>

    <div class="card">
      <div class="card-head">
        <h3>Console</h3>
        <div class="status-meta">
          <div id="selectedJobPill" class="pill">No job selected</div>
          <div id="jobStatusPill" class="pill">unknown</div>
        </div>
      </div>
      <div id="chatLog" class="chat-log">
        <div class="bubble">Upload a PDF to start a new run, or use this console to work from the current session once outputs exist.</div>
      </div>

      <div class="status-strip">
        <div class="status-head">
          <div class="section-label">Run Progress</div>
          <div id="progressStage" style="font-family:var(--mono);font-size:11px;color:var(--dim)">Waiting for upload</div>
        </div>
        <div class="progress-track"><div id="progressBar" class="progress-bar"></div></div>
        <div class="progress-grid" id="progressGrid">
          <div class="progress-row"><span>Upload received</span><span class="state">pending</span></div>
          <div class="progress-row"><span>Extraction running</span><span class="state">pending</span></div>
          <div class="progress-row"><span>Outputs exported</span><span class="state">pending</span></div>
        </div>

        <div class="mini-grid">
          <div>
            <div class="section-label">Selected Job</div>
            <div class="meta-list" id="jobMeta">
              <div class="meta-row"><span class="muted">Job</span><span>None</span></div>
            </div>
          </div>
          <div>
            <div class="section-label">Outputs</div>
            <div id="artifactList" class="artifact-list inline">
              <div class="artifact-row"><span class="muted">No job selected</span><span></span></div>
            </div>
          </div>
        </div>

        <div>
          <div class="section-label">Job Actions</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
            <button onclick="reprocessCurrentJob()" id="btnReprocess" style="font-size:10px;padding:5px 12px;" disabled>REPROCESS</button>
            <button onclick="exportXlsx()" id="btnXlsx" style="font-size:10px;padding:5px 12px;" disabled>EXPORT XLSX</button>
            <button onclick="exportPdf()" id="btnPdf" style="font-size:10px;padding:5px 12px;" disabled>EXPORT PDF</button>
            <button onclick="acceptAllRows(false)" id="btnAcceptAll" style="font-size:10px;padding:5px 12px;color:var(--green);border-color:rgba(34,197,94,0.35);" disabled>ACCEPT ALL</button>
            <button onclick="acceptAllRows(true)" id="btnAcceptReviewed" style="font-size:10px;padding:5px 12px;color:var(--green);border-color:rgba(34,197,94,0.35);" disabled>ACCEPT REVIEWED</button>
            <button onclick="deleteCurrentJob()" id="btnDelete" style="font-size:10px;padding:5px 12px;color:var(--red);border-color:rgba(220,38,38,0.3);" disabled>DELETE</button>
          </div>
        </div>

        <div id="clearancePanel" style="display:none;">
          <div class="section-label">Engineering Clearance Approval</div>
          <div id="clearanceNote" class="muted" style="font-size:11px;margin-bottom:8px;"></div>
          <div id="clearanceItems"></div>
          <div class="section-label" style="margin-top:10px;">Approval History (append-only)</div>
          <div id="clearanceHistory" style="font-family:var(--mono);font-size:10px;"></div>
        </div>

        <div>
          <div class="section-label">Revision Compare</div>
          <div class="mini-grid">
            <input id="oldJob" placeholder="Old job id" />
            <input id="newJob" placeholder="New job id" />
          </div>
          <div style="margin-top:8px; display:flex; gap:8px;">
            <button onclick="runDiff()">COMPARE REVISIONS</button>
          </div>
          <pre id="diffOut" style="margin-top:8px;">No diff run yet.</pre>
        </div>
      </div>
    </div>
  </div>
</div>

<div id="uploadModal" class="modal-backdrop" onclick="closeUploadModal(event)">
  <div class="modal" onclick="event.stopPropagation()">
    <div class="modal-head">
      <div>
        <div class="modal-title">New Run</div>
        <div class="modal-sub" id="modalFileName">No file selected</div>
      </div>
      <button class="close-btn" onclick="closeUploadModal()">&times;</button>
    </div>
    <input id="pages" name="pages" placeholder="Pages, e.g. 1-5,8" />
    <div>
      <div class="section-label">Model</div>
      <div class="model-pills">
        <button id="modelOpus55" class="model-pill active" onclick="setUploadModel('claude-opus-5-5')">Claude Opus 5.5</button>
        <button id="modelSonnet55" class="model-pill" onclick="setUploadModel('claude-sonnet-5-5')">Claude Sonnet 5.5</button>
        <button id="model46" class="model-pill" onclick="setUploadModel('claude-sonnet-4-6')">Claude 4.6</button>
      </div>
    </div>
    <label class="checkbox"><input id="ocr" name="ocr" type="checkbox" /> Force OCR</label>
    <div class="modal-actions">
      <button onclick="closeUploadModal()">Cancel</button>
      <button class="btn-primary" onclick="confirmUploadSettings()">USE THESE SETTINGS</button>
    </div>
  </div>
</div>

  <script>
    let selectedJobId = '';
    let pendingModel = 'claude-opus-5-5';
    let uploadReady = false;
    let _sseSource = null;
    let _sbFilterStatus = '';
    let _sbSearchTimer = null;

    function toggleLeftRail() {
      document.getElementById('shell').classList.toggle('left-open');
    }

    function openFilePicker() {
      document.getElementById('file').click();
    }

    function setUploadModel(value) {
      pendingModel = value;
      document.getElementById('modelOpus55').classList.toggle('active', value === 'claude-opus-5-5');
      document.getElementById('modelSonnet55').classList.toggle('active', value === 'claude-sonnet-5-5');
      document.getElementById('model46').classList.toggle('active', value === 'claude-sonnet-4-6');
    }

    function openUploadModal() {
      document.getElementById('uploadModal').classList.add('open');
      const files = document.getElementById('file').files;
      document.getElementById('modalFileName').textContent =
        files.length === 1 ? files[0].name : `${files.length} files selected`;
    }

    function closeUploadModal(evt) {
      if (evt && evt.target && evt.target.id !== 'uploadModal') return;
      document.getElementById('uploadModal').classList.remove('open');
    }

    function confirmUploadSettings() {
      uploadReady = document.getElementById('file').files.length > 0;
      closeUploadModal();
    }

    function handleSend() {
      if (uploadReady) {
        uploadJob();
      } else {
        askChat();
      }
    }

    async function api(url, opts={}) {
      const res = await fetch(url, opts);
      const ct = res.headers.get('content-type') || '';
      const body = ct.includes('application/json') ? await res.json() : await res.text();
      if (!res.ok) {
        const msg = (body && body.detail) ? body.detail : body;
        throw new Error(msg || ('HTTP ' + res.status));
      }
      return body;
    }

    function esc(s) {
      return String(s ?? '')
        .replaceAll('&', '&amp;')
        .replaceAll('<', '&lt;')
        .replaceAll('>', '&gt;')
        .replaceAll('"', '&quot;')
        .replaceAll("'", '&#39;');
    }

    function statusClass(status) {
      const s = String(status || '').toLowerCase();
      if (s === 'completed') return 'good';
      if (s === 'failed') return 'bad';
      if (s === 'partial') return 'warn';
      return '';
    }

    function computeProgress(job, artifacts) {
      const status = String(job?.status || '').toLowerCase();
      const message = String(job?.message || '');
      const rows = [
        { label: 'Upload received', done: !!job?.job_id, state: !!job?.job_id ? 'done' : 'pending' },
        {
          label: 'Extraction running',
          done: status === 'processing' || status === 'completed',
          state: status === 'processing' ? 'active' : (status === 'completed' ? 'done' : 'pending')
        },
        {
          label: 'Outputs exported',
          done: status === 'completed' || (Array.isArray(artifacts) && artifacts.some(a => a.exists)),
          state: status === 'failed' ? 'blocked' : ((status === 'completed' || (Array.isArray(artifacts) && artifacts.some(a => a.exists))) ? 'done' : 'pending')
        },
      ];
      let pct = 0;
      let stage = 'Waiting for upload';
      if (status === 'queued') {
        pct = 12;
        stage = 'Queued for processing';
      } else if (status === 'processing' || status === 'running') {
        pct = 58;
        stage = message || 'Extraction in progress';
      } else if (status === 'completed') {
        pct = 100;
        stage = message || 'Outputs ready';
      } else if (status === 'failed') {
        pct = 100;
        stage = message || 'Run failed';
      } else if (job?.job_id) {
        pct = 18;
        stage = message || 'Job created';
      }
      return { pct, stage, rows };
    }

    function renderProgress(job, artifacts=[]) {
      const progress = computeProgress(job, artifacts);
      document.getElementById('progressBar').style.width = `${progress.pct}%`;
      document.getElementById('progressStage').textContent = progress.stage;
      document.getElementById('progressGrid').innerHTML = progress.rows.map(r => `
        <div class="progress-row ${r.done ? 'done' : ''}">
          <span>${esc(r.label)}</span>
          <span class="state">${esc(r.state)}</span>
        </div>
      `).join('');
    }

    function addBubble(text, kind='assistant') {
      const log = document.getElementById('chatLog');
      const el = document.createElement('div');
      el.className = `bubble ${kind}`;
      el.textContent = text;
      log.appendChild(el);
      log.scrollTop = log.scrollHeight;
    }

    function setPrompt(text) {
      document.getElementById('chatQ').value = text;
      document.getElementById('chatQ').focus();
    }

    function primeDiffPrompt() {
      const oldId = document.getElementById('oldJob').value.trim();
      const newId = document.getElementById('newJob').value.trim();
      setPrompt(`Compare addendum changes between ${oldId || 'the old job'} and ${newId || 'the new job'} and summarize what changed in the barlist.`)
    }

    function updateSelectedFile() {
      const files = document.getElementById('file').files;
      const chip = document.getElementById('fileChip');
      if (!files || files.length === 0) {
        chip.textContent = 'No file selected';
        chip.classList.add('empty');
        chip.classList.remove('loaded');
        uploadReady = false;
        return;
      }
      chip.textContent = files.length === 1 ? files[0].name : `${files.length} PDFs selected`;
      chip.classList.remove('empty');
      chip.classList.add('loaded');
      uploadReady = false;
      openUploadModal();
    }

    function clearWorkspace() {
      selectedJobId = '';
      document.getElementById('selectedJobPill').textContent = 'No job selected';
      document.getElementById('jobStatusPill').textContent = 'unknown';
      document.getElementById('jobStatusPill').className = 'pill';
      document.getElementById('chatQ').value = '';
      document.getElementById('oldJob').value = '';
      document.getElementById('newJob').value = '';
      document.getElementById('diffOut').textContent = 'No diff run yet.';
      document.getElementById('chatLog').innerHTML =
        '<div class="bubble">Upload a PDF to start a new run, or use this console to work from the current session once outputs exist.</div>';
      document.getElementById('file').value = '';
      document.getElementById('pages').value = '';
      document.getElementById('ocr').checked = false;
      setUploadModel('claude-opus-5-5');
      updateSelectedFile();
      loadJobDetails('');
    }

    async function selectJob(jobId) {
      selectedJobId = jobId;
      document.getElementById('selectedJobPill').textContent = jobId || 'No job selected';
      document.getElementById('newJob').value = jobId;
      await loadJobDetails(jobId);
    }

    async function loadJobDetails(jobId) {
      const meta = document.getElementById('jobMeta');
      const artifacts = document.getElementById('artifactList');
      const statusPill = document.getElementById('jobStatusPill');
      if (!jobId) {
        meta.innerHTML = '<div class="meta-row"><span class="muted">Job</span><span>None</span></div>';
        artifacts.innerHTML = '<div class="artifact-row"><span class="muted">No job selected</span><span></span></div>';
        renderProgress(null, []);
        return;
      }
      try {
        const job = await api(`/api/v1/jobs/${encodeURIComponent(jobId)}`);
        const art = await api(`/api/v1/jobs/${encodeURIComponent(jobId)}/artifacts`);
        statusPill.textContent = job.status || 'unknown';
        statusPill.className = `pill ${statusClass(job.status)}`;
        meta.innerHTML = `
          <div class="meta-row"><span class="muted">Filename</span><span>${esc(job.filename || '')}</span></div>
          <div class="meta-row"><span class="muted">Updated</span><span>${esc(job.updated_at || '')}</span></div>
          <div class="meta-row"><span class="muted">Model</span><span>${esc(job.model || '')}</span></div>
          <div class="meta-row"><span class="muted">OCR</span><span>${job.ocr ? 'On' : 'Off'}</span></div>
          <div class="meta-row"><span class="muted">Message</span><span>${esc(job.message || '')}</span></div>
          ${job.status === 'failed' && job.error ? `
          <div class="meta-row" style="grid-column:1/-1;">
            <span class="muted">Error</span>
            <span style="color:var(--red);font-family:var(--mono);font-size:10px;white-space:pre-wrap;word-break:break-all;">${esc(job.error)}</span>
          </div>` : ''}
        `;
        const labelMap = {
          'barlist_interactive.html': 'Interactive Barlist',
          'barlist.csv': 'Barlist CSV',
          'structures.csv': 'Structures CSV',
          'review_queue.csv': 'Review Queue',
          'audit.json': 'Audit JSON',
        };
        artifacts.innerHTML = art.artifacts.map(a => `
          <div class="artifact-row">
            <span>${esc(labelMap[a.name] || a.name)}</span>
            <span>${a.exists ? `<a href="${a.download_url}" target="_blank">Open</a>` : '<span class="muted">Pending</span>'}</span>
          </div>
        `).join('');
        renderProgress(job, art.artifacts || []);
        loadClearance(jobId);
      } catch (e) {
        meta.innerHTML = `<div class="meta-row"><span class="muted">Error</span><span>${esc(e.message)}</span></div>`;
        artifacts.innerHTML = '<div class="artifact-row"><span class="muted">Artifacts unavailable</span><span></span></div>';
        renderProgress({ status: 'failed', message: e.message }, []);
      }
    }

    async function uploadJob() {
      const files = document.getElementById('file').files;
      if (!files || files.length === 0) {
        addBubble('Choose a PDF first.', 'assistant');
        return;
      }
      if (!uploadReady) {
        addBubble('Choose upload settings first.', 'assistant');
        return;
      }
      const model = pendingModel || 'claude-opus-5-5';
      const pages = document.getElementById('pages').value || '';
      const ocr = document.getElementById('ocr').checked ? 'true' : 'false';
      const total = files.length;
      let lastJobId = null;
      for (let i = 0; i < total; i++) {
        const file = files[i];
        try {
          const fd = new FormData();
          fd.append('file', file);
          fd.append('model', model);
          fd.append('pages', pages);
          fd.append('ocr', ocr);
          const job = await api('/api/v1/jobs/upload', { method: 'POST', body: fd });
          addBubble(
            `${total > 1 ? `(${i + 1}/${total}) ` : ''}Queued ${esc(file.name)} → job ${job.job_id}.`,
            'assistant'
          );
          lastJobId = job.job_id;
        } catch (e) {
          addBubble(`Upload failed for ${esc(file.name)}: ${e.message}`, 'assistant');
        }
      }
      if (lastJobId) await selectJob(lastJobId);
    }

    // ── Engineering clearance approval ─────────────────────────────────────
    // A vertical / longitudinal cut built on an end clearance the drawing does not
    // state is withheld. This panel is the only place it can be released: an
    // authorized reviewer enters the actual clearance for one cage, confirms it,
    // and the server re-runs the engine. ACCEPT ALL above never does this.
    let clearanceData = null;
    let clearanceSig = '';
    const SRC_BADGE = {
      drawing: ['ON THE DRAWING', 'var(--green)'],
      company_default: ['COMPANY DEFAULT \u2014 NOT ON THE DRAWING', '#d97706'],
      unresolved: ['UNRESOLVED', 'var(--red)'],
      inferred: ['INFERRED', 'var(--dim)'],
    };
    function clrBadge(source) {
      const [label, color] = SRC_BADGE[source] || [String(source || ''), 'var(--dim)'];
      return `<span style="font-family:var(--mono);font-size:9px;border:1px solid ${color};color:${color};border-radius:4px;padding:1px 5px;">${esc(label)}</span>`;
    }
    function clrInches(v) { return (v === null || v === undefined || v === '') ? '\u2014' : `${esc(v)}"`; }
    function newRequestId() {
      return (window.crypto && crypto.randomUUID) ? crypto.randomUUID() : ('r' + Date.now() + Math.random().toString(16).slice(2));
    }
    async function loadClearance(jobId) {
      const panel = document.getElementById('clearancePanel');
      if (!jobId) { panel.style.display = 'none'; return; }
      let fresh;
      try {
        fresh = await api(`/api/v1/jobs/${encodeURIComponent(jobId)}/clearance-approvals`);
      } catch (e) { panel.style.display = 'none'; return; }
      // The dashboard refreshes the selected job on a timer. Re-render only when the
      // server state changed, so a value a reviewer is typing is never wiped.
      const sig = JSON.stringify(fresh);
      if (sig === clearanceSig && panel.style.display !== 'none') return;
      clearanceSig = sig;
      clearanceData = fresh;
      if (!clearanceData.items.length && !clearanceData.history.length) { panel.style.display = 'none'; return; }
      panel.style.display = '';
      renderClearance();
    }
    function renderClearance() {
      const d = clearanceData;
      document.getElementById('clearanceNote').textContent = d.can_approve
        ? `Signed in as ${d.reviewer.id}. Enter the actual clearance for each missing end. Your identity and the time are recorded by the server.`
        : 'You can see what is withheld, but you are not authorized to approve engineering clearances.';
      document.getElementById('clearanceItems').innerHTML = d.items.map((it, i) => {
        const dims = (it.extent ? [Object.assign({}, it.extent, {name: 'Cage extent', extent: true})] : [])
          .concat(it.clearances.map(c => Object.assign({}, c, {name: c.label || c.field})));
        const dimRows = dims.map(c => `
          <tr>
            <td style="padding:3px 8px 3px 0;">${esc(c.name)}</td>
            <td style="padding:3px 8px;font-family:var(--mono);">${c.extent ? esc(c.value) + ' ft' : (c.unit && c.unit !== 'in') ? esc(c.value) + ' ' + esc(c.unit) : clrInches(c.value)}</td>
            <td style="padding:3px 8px;">${clrBadge(c.source)}</td>
            <td style="padding:3px 8px;font-size:10px;" class="muted">${c.needs_approval
              ? (c.state === 'approved' ? `approved ${clrInches(c.approved_value_in)} by ${esc(c.decided_by)} at ${esc(c.decided_at)}`
                : c.state === 'superseded' ? 'earlier approval no longer applies: the engineering inputs changed'
                : c.state === 'revoked' ? `approval withdrawn by ${esc(c.decided_by)} at ${esc(c.decided_at)}`
                : c.engine_default_in !== undefined ? `engine assumed ${clrInches(c.engine_default_in)}; needs approval`
                : `${(c.options || []).map(o => o.label).join(' / ') || 'shop estimate'}; needs approval`)
              : esc(c.verbatim || c.source_ref || '')}</td>
          </tr>`).join('');
        const out = it.outcome;
        const status = out.released
          ? `<span style="color:var(--green);font-weight:600;">CUT RELEASED: ${esc(out.cut_length)}</span>`
          : `<span style="color:#d97706;font-weight:600;">CUT WITHHELD</span> <span class="muted">estimate ${esc(it.estimated_length || '')} \u2014 ESTIMATE / NOT FOR FABRICATION</span>`;
        const blockers = out.blockers.length ? `<ul style="margin:4px 0 6px 16px;font-size:10px;">${out.blockers.map(b => `<li>${esc(b)}</li>`).join('')}</ul>` : '';
        const forms = !d.can_approve ? '' : it.clearances.filter(c => c.needs_approval).map(c => {
          const key = `${i}_${c.field}`;
          const name = (c.label || c.field).toLowerCase();
          if (c.state === 'approved') {
            return `<div style="margin-top:6px;font-size:11px;">
              ${esc(name)}: approved ${clrInches(c.approved_value_in)}.
              <input id="clrRevReason_${key}" placeholder="Reason for withdrawing" style="font-size:11px;padding:4px 8px;width:240px;" />
              <button onclick="revokeClearance(${i}, '${c.field}')" style="font-size:10px;padding:4px 10px;color:var(--red);">WITHDRAW APPROVAL</button>
            </div>`;
          }
          return `<div style="margin-top:8px;padding-top:8px;border-top:1px dashed var(--line, #333);font-size:11px;">
            <div style="margin-bottom:4px;">Approve the <b>${esc(name)}</b> for cage <b>${esc(it.structure_ref || it.structure_label)}</b> (the drawing does not state it):</div>
            <input id="clrVal_${key}" type="number" step="0.25" min="${d.limits.min_in}" max="${d.limits.max_in}" placeholder="Clearance, inches" style="font-size:11px;padding:4px 8px;width:130px;" />
            <input id="clrVal2_${key}" type="number" step="0.25" min="${d.limits.min_in}" max="${d.limits.max_in}" placeholder="Enter it again" style="font-size:11px;padding:4px 8px;width:130px;" />
            <input id="clrReason_${key}" placeholder="Reason / where this value comes from" style="font-size:11px;padding:4px 8px;width:300px;" />
            <label class="checkbox" style="display:block;margin:6px 0;"><input id="clrOk_${key}" type="checkbox" />
              I confirm this value is the actual ${esc(name)} for cage ${esc(it.structure_ref || it.structure_label)}, ${esc(it.bar.quantity)} ${esc(it.bar.size)} ${esc(it.family_label.toLowerCase())}.</label>
            <button onclick="approveClearance(${i}, '${c.field}')" style="font-size:10px;padding:5px 12px;color:var(--green);border-color:rgba(34,197,94,0.35);">APPROVE CLEARANCE</button>
            <span id="clrMsg_${key}" style="margin-left:8px;color:var(--red);font-size:10px;"></span>
          </div>`;
        }).join('');
        return `<div style="border:1px solid var(--line, #333);border-radius:8px;padding:10px;margin-bottom:10px;">
          <div style="font-weight:600;">${esc(it.structure_ref || '')} \u2014 ${esc(it.structure_label || '')} <span class="muted" style="font-weight:400;">(page ${esc(it.page_number)})</span></div>
          <div style="margin:2px 0 6px;">${esc(it.family_label)}: <span style="font-family:var(--mono);">${esc(it.bar.quantity)} \u00d7 ${esc(it.bar.size)}, mark ${esc(it.bar.mark)}</span></div>
          <div style="margin-bottom:6px;">${status}</div>
          ${blockers}
          <table style="border-collapse:collapse;font-size:11px;">${dimRows}</table>
          <div class="muted" style="font-size:10px;margin-top:6px;">Drawing evidence: ${esc(it.evidence.text || 'none recorded on this row')}</div>
          ${it.other_restrictions.length ? `<div style="font-size:10px;color:var(--red);margin-top:4px;">Also restricted: ${esc(it.other_restrictions.join(', '))}. Approving a clearance does not resolve this.</div>` : ''}
          ${forms}
        </div>`;
      }).join('') || '<div class="muted" style="font-size:11px;">No bar family on this job is waiting on a clearance.</div>';
      document.getElementById('clearanceHistory').innerHTML = d.history.length ? d.history.map(h =>
        `<div>#${esc(h.id)} ${esc(h.decided_at)} \u2014 ${esc(h.action.toUpperCase())} ${esc(h.field)}${h.value_in === null ? '' : ' = ' + esc(h.value_in) + '"'} \u2014 ${esc(h.structure_key)} \u2014 by ${esc(h.reviewer_id)} (${esc(h.reviewer_kind)}) \u2014 ${esc(h.reason)}</div>`
      ).join('') : '<div class="muted">No decisions recorded.</div>';
    }
    async function approveClearance(i, field) {
      const it = clearanceData.items[i], key = `${i}_${field}`;
      const msg = document.getElementById(`clrMsg_${key}`);
      const c = it.clearances.find(x => x.field === field);
      const num = id => { const v = document.getElementById(id).value; return v === '' ? null : Number(v); };
      try {
        clearanceData = await api(`/api/v1/jobs/${encodeURIComponent(selectedJobId)}/clearance-approvals`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            structure_key: it.structure_key, family: it.family, field,
            value_in: num(`clrVal_${key}`), confirm_value_in: num(`clrVal2_${key}`),
            confirm_structure_ref: document.getElementById(`clrOk_${key}`).checked ? (it.structure_ref || it.structure_label) : '',
            reason: document.getElementById(`clrReason_${key}`).value,
            calc_fingerprint: it.calc_fingerprint, expected_head_id: c.head_id, request_id: newRequestId(),
          })
        });
        clearanceSig = '';
        renderClearance();
      } catch (e) { msg.textContent = e.message; }
    }
    async function revokeClearance(i, field) {
      const it = clearanceData.items[i], key = `${i}_${field}`;
      const c = it.clearances.find(x => x.field === field);
      try {
        clearanceData = await api(`/api/v1/jobs/${encodeURIComponent(selectedJobId)}/clearance-approvals/revoke`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ structure_key: it.structure_key, family: it.family, field,
            reason: document.getElementById(`clrRevReason_${key}`).value,
            expected_head_id: c.head_id, request_id: newRequestId() })
        });
        clearanceSig = '';
        renderClearance();
      } catch (e) { alert(e.message); }
    }

    async function runDiff() {
      const out = document.getElementById('diffOut');
      out.textContent = 'Comparing revisions...';
      try {
        const old_job_id = document.getElementById('oldJob').value.trim();
        const new_job_id = document.getElementById('newJob').value.trim();
        const data = await api('/api/v1/addendum/diff', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ old_job_id, new_job_id })
        });
        out.textContent = JSON.stringify(data, null, 2);
      } catch (e) {
        out.textContent = 'Error: ' + e.message;
      }
    }

    async function askChat() {
      const question = document.getElementById('chatQ').value.trim();
      const job_id = selectedJobId;
      if (!job_id) {
        addBubble('Select a job first so chat has context.', 'assistant');
        return;
      }
      if (!question) return;
      addBubble(question, 'user');
      document.getElementById('chatQ').value = '';
      try {
        const data = await api('/api/v1/chat', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ job_id, question })
        });
        addBubble(data.answer || 'No answer returned.', 'assistant');
      } catch (e) {
        const msg = String(e.message || '');
        if (msg.toLowerCase().includes('job not completed') || msg.toLowerCase().includes('barlist missing')) {
          addBubble('This set is still processing. Wait for outputs to finish, or open a completed job to chat against its barlist.', 'assistant');
        } else {
          addBubble(`Chat failed: ${msg}`, 'assistant');
        }
      }
    }

    // ── Sidebar job list ────────────────────────────────────────────────────
    function debounceSbSearch() {
      clearTimeout(_sbSearchTimer);
      _sbSearchTimer = setTimeout(loadSidebar, 300);
    }

    function setSbFilter(status) {
      _sbFilterStatus = status;
      ['All','Proc','Done','Fail'].forEach(s => {
        const el = document.getElementById(`sbF${s}`);
        if (el) el.style.borderColor = '';
      });
      const map = {'':'sbFAll','processing':'sbFProc','completed':'sbFDone','failed':'sbFFail'};
      const active = document.getElementById(map[status]);
      if (active) active.style.borderColor = 'var(--bright)';
      loadSidebar();
    }

    async function loadSidebar() {
      const q = (document.getElementById('sbSearch')?.value || '').trim();
      const after = (document.getElementById('sbAfter')?.value || '').trim();
      const before = (document.getElementById('sbBefore')?.value || '').trim();
      let url = '/api/v1/jobs?limit=50';
      if (q) url += `&q=${encodeURIComponent(q)}`;
      if (_sbFilterStatus) url += `&status=${encodeURIComponent(_sbFilterStatus)}`;
      if (after) url += `&after=${encodeURIComponent(after)}`;
      if (before) url += `&before=${encodeURIComponent(before)}`;
      try {
        const jobs = await api(url);
        const list = document.getElementById('sbJobList');
        const note = document.getElementById('sbNote');
        if (!jobs || !jobs.length) {
          list.innerHTML = '';
          note.textContent = q ? 'No matches.' : 'No jobs yet.';
          return;
        }
        note.textContent = `${jobs.length} job(s)`;
        list.innerHTML = jobs.map(j => `
          <div onclick="selectJob('${esc(j.job_id)}')"
               style="padding:8px 12px;border-radius:8px;border:1px solid var(--border);cursor:pointer;
                      background:${j.job_id===selectedJobId?'var(--surface2)':'var(--bg)'};
                      transition:background .15s ease-out;"
               onmouseover="this.style.background='var(--surface2)'"
               onmouseout="this.style.background='${j.job_id===selectedJobId?'var(--surface2)':'var(--bg)'}'">
            <div style="font-family:var(--mono);font-size:10px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
              ${esc(j.filename || j.job_id)}
            </div>
            <div style="display:flex;justify-content:space-between;margin-top:3px;">
              <span class="pill ${statusClass(j.status)}" style="font-size:8px;padding:1px 7px;">${esc(j.status)}</span>
              <span style="font-family:var(--mono);font-size:9px;color:var(--muted);">${esc((j.updated_at||'').slice(0,10))}</span>
            </div>
          </div>
        `).join('');
      } catch (e) {
        const note = document.getElementById('sbNote');
        if (note) note.textContent = 'Error loading jobs.';
      }
    }

    // ── SSE progress subscription ────────────────────────────────────────────
    function subscribeSSE(jobId) {
      if (_sseSource) { _sseSource.close(); _sseSource = null; }
      if (!jobId) return;
      _sseSource = new EventSource(`/api/v1/jobs/${encodeURIComponent(jobId)}/stream`);
      _sseSource.onmessage = (e) => {
        try {
          const ev = JSON.parse(e.data);
          const pct = ev.pct || 0;
          document.getElementById('progressBar').style.width = `${pct}%`;
          document.getElementById('progressStage').textContent = ev.message || ev.stage || '';
          if (ev.stage === 'completed' || ev.stage === 'failed') {
            _sseSource.close(); _sseSource = null;
            loadJobDetails(jobId);
            loadSidebar();
          }
        } catch(_) {}
      };
      _sseSource.onerror = () => {
        if (_sseSource) { _sseSource.close(); _sseSource = null; }
      };
    }

    // ── Job actions ─────────────────────────────────────────────────────────
    async function deleteCurrentJob() {
      if (!selectedJobId) return;
      if (!confirm(`Delete job ${selectedJobId} and all its files? This cannot be undone.`)) return;
      try {
        await api(`/api/v1/jobs/${encodeURIComponent(selectedJobId)}`, { method: 'DELETE' });
        addBubble(`Job ${selectedJobId} deleted.`, 'assistant');
        clearWorkspace();
        loadSidebar();
      } catch (e) {
        addBubble(`Delete failed: ${e.message}`, 'assistant');
      }
    }

    async function reprocessCurrentJob() {
      if (!selectedJobId) return;
      const model = pendingModel || 'claude-opus-5-5';
      try {
        const job = await api(`/api/v1/jobs/${encodeURIComponent(selectedJobId)}/reprocess`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ model }),
        });
        addBubble(`Reprocess started → new job ${job.job_id}`, 'assistant');
        await selectJob(job.job_id);
        loadSidebar();
      } catch (e) {
        addBubble(`Reprocess failed: ${e.message}`, 'assistant');
      }
    }

    function exportXlsx() {
      if (!selectedJobId) return;
      window.open(`/api/v1/jobs/${encodeURIComponent(selectedJobId)}/export/xlsx`, '_blank');
    }

    function exportPdf() {
      if (!selectedJobId) return;
      window.open(`/api/v1/jobs/${encodeURIComponent(selectedJobId)}/export/pdf`, '_blank');
    }

    async function acceptAllRows(reviewedOnly) {
      if (!selectedJobId) return;
      const label = reviewedOnly ? 'reviewed' : 'all';
      if (!confirm(`Accept ${label} rows for this job? This will clear their NeedsReview flags.`)) return;
      try {
        const res = await api(
          `/api/v1/jobs/${encodeURIComponent(selectedJobId)}/accept?reviewed_only=${reviewedOnly}`,
          { method: 'POST' }
        );
        addBubble(`✓ Accepted ${res.accepted} row(s) — NeedsReview cleared.`, 'assistant');
        await selectJob(selectedJobId);  // refresh job view
      } catch (e) {
        addBubble(`Accept failed: ${e.message}`, 'assistant');
      }
    }

    function clearSbDates() {
      const a = document.getElementById('sbAfter');
      const b = document.getElementById('sbBefore');
      if (a) a.value = '';
      if (b) b.value = '';
      loadSidebar();
    }

    function _setJobActionButtons(enabled) {
      ['btnReprocess','btnXlsx','btnPdf','btnAcceptAll','btnAcceptReviewed','btnDelete'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.disabled = !enabled;
      });
    }

    setUploadModel('claude-opus-5-5');
    updateSelectedFile();
    renderProgress(null, []);

    // Extended selectJob to wire SSE + action buttons
    const _origSelectJob = selectJob;
    selectJob = async function(jobId) {
      _setJobActionButtons(!!jobId);
      subscribeSSE(jobId);
      await _origSelectJob(jobId);
    };

    // Sidebar + polling
    loadSidebar();
    setSbFilter('');
    setInterval(() => {
      if (selectedJobId) loadJobDetails(selectedJobId);
      loadSidebar();
    }, 12000);
  </script>
</body>
</html>"""

    @app.get("/", response_class=HTMLResponse)
    def dashboard() -> str:
        # The legacy built-in dashboard is a LOCAL-DEVELOPMENT tool only: it
        # calls the API with plain fetch()/EventSource and cannot send a Clerk
        # session. It is not a supported production interface (production
        # users work in the Clerk-authenticated CNSTRUCT web app). Outside
        # explicit open local development "/" is a static notice with no data
        # and no API calls; every /api/v1 operation stays behind auth anyway.
        if auth_cfg.dev_open:
            return _dashboard_html()
        return _PRODUCTION_ROOT_HTML

    @app.get("/api/v1/health")
    def health() -> Dict[str, Any]:
        """Public liveness only. Queue depth, job counts and worker detail are
        operational data: they live behind /api/v1/admin/metrics."""
        hb = store.get_heartbeat()
        worker_ok = True
        if hb:
            try:
                from datetime import timezone
                last_dt = datetime.fromisoformat(str(hb.get("last_seen")).replace("Z", "+00:00"))
                worker_ok = (datetime.now(timezone.utc) - last_dt).total_seconds() < 120
            except Exception:
                pass
        return {
            "ok": True,
            "name": "Cnstruct",
            "mode": ("preview" if preview_mode else "queue"),
            "worker_ok": worker_ok,
        }

    @app.get("/api/v1/jobs", response_model=List[JobOut])
    def list_jobs(
        request: Request,
        limit: int = 100,
        q: Optional[str] = Query(None, description="Filename substring search"),
        status: Optional[str] = Query(None, description="Filter by status"),
        after: Optional[str] = Query(None, description="Only jobs created after this ISO date"),
        before: Optional[str] = Query(None, description="Only jobs created before this ISO date"),
    ) -> List[JobOut]:
        # Callers see their own jobs; only administrators see every job
        # (including unclaimed ones from before ownership existed).
        principal = pro_auth.require_user_principal(request)
        owner_filter = None if pro_auth.is_admin(principal, auth_cfg) else (principal.user_id or "")
        rows = store.list_jobs(
            limit=max(1, min(int(limit), 500)),
            q=q,
            status=status,
            after=after,
            before=before,
            owner_id=owner_filter,
        )
        return [_job_to_out(r) for r in rows]

    @app.post("/api/v1/jobs/upload", response_model=JobOut)
    async def upload_job(
        request: Request,
        file: UploadFile = File(...),
        model: Optional[str] = Form(None),
        ocr: bool = Form(False),
        pages: str = Form(""),
        extract: bool = Form(True),
    ) -> JobOut:
        _principal = pro_auth.require_user_principal(request)
        if not file.filename:
            raise HTTPException(status_code=400, detail="No filename provided")
        job = await _create_pdf_job(_principal, request, file.filename, file, model=model, ocr=ocr,
                                    pages=pages, extract=extract, owner_source="upload")
        return _job_to_out(job)

    async def _create_pdf_job(_principal, request: Request, filename: str, file_or_bytes: Any, *,
                              model: Optional[str], ocr: bool, pages: str, extract: bool,
                              owner_source: str) -> Dict[str, Any]:
        """The one PRO upload path: rate limit, paid gate (only when
        ``extract``), model whitelist, PDF validation, job row, queue.
        Used by /jobs/upload and by Front Desk "Send to PRO Takeoff"
        (always ``extract=False``: render only, no model call)."""
        # ── Rate limiting ─────────────────────────────────────────────────────
        _max_uploads_per_hour = int(os.getenv("CNSTRUCT_MAX_UPLOADS_PER_HOUR", "20"))
        _client_ip = (f"user:{_principal.user_id}" if _principal.kind == "user"
                      else pro_auth.client_ip(request))
        if not _check_upload_rate_limit(_client_ip, _max_uploads_per_hour):
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded: max {_max_uploads_per_hour} uploads per hour per IP. Try again later.",
            )

        # Upload that also extracts is a paid model call.
        if extract:
            pro_auth.check_paid(_principal, auth_cfg)

        # ── Model whitelist ───────────────────────────────────────────────────
        # One model for PRO extraction (src/pro_model_policy.py): another model
        # is refused here, at job creation, never switched quietly.
        from . import pro_model_policy
        try:
            model = pro_model_policy.resolve_new_job_model(model)
        except pro_model_policy.ModelPolicyError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if model not in _ALLOWED_MODELS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported model '{model}'. Allowed: {sorted(_ALLOWED_MODELS)}",
            )

        # ── 2. File validation ────────────────────────────────────────────────
        _max_mb = int(os.getenv("CNSTRUCT_MAX_UPLOAD_MB", "50"))
        _max_pages = int(os.getenv("CNSTRUCT_MAX_PAGES_PER_JOB", "200"))

        # Sanitize filename before any path construction (item 5)
        safe_name = _sanitize_filename(filename)
        if not safe_name.lower().endswith(".pdf"):
            raise HTTPException(status_code=400, detail="Only PDF files are supported (.pdf extension required)")

        # Read entire upload into memory for validation before writing to disk
        content = (bytes(file_or_bytes) if isinstance(file_or_bytes, (bytes, bytearray))
                   else await file_or_bytes.read())

        # Size check
        if len(content) > _max_mb * 1024 * 1024:
            raise HTTPException(
                status_code=413,
                detail=f"File too large: {len(content)/1024/1024:.1f} MB exceeds {_max_mb} MB limit",
            )

        # MIME check via PDF magic bytes (%PDF header)
        if not content[:4] == b"%PDF":
            raise HTTPException(
                status_code=400,
                detail="Invalid file: not a PDF (missing %PDF header). Check the file type.",
            )

        # Page count guard — open with fitz for a zero-render count
        try:
            import fitz as _fitz  # type: ignore
            _doc = _fitz.open(stream=content, filetype="pdf")
            _page_count = _doc.page_count
            _doc.close()
            if _page_count > _max_pages:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"PDF has {_page_count} pages which exceeds the {_max_pages}-page limit. "
                        f"Use the 'pages' field to process a specific range, or split the PDF first."
                    ),
                )
        except HTTPException:
            raise
        except Exception as _fitz_err:
            # Log internal error details server-side only — don't expose to client.
            _api_logger.warning("PDF open failed for upload: %s", _fitz_err)
            raise HTTPException(
                status_code=400,
                detail="Could not read PDF. The file may be corrupt, password-protected, or an unsupported variant.",
            )

        # Everything that can refuse the request runs before a folder exists.
        page_list = _parse_pages_arg(pages)

        ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        stem = Path(safe_name).stem
        job_id, job_dir = _allocate_job_dir(
            out_root, _make_job_id(ts, stem), lambda j: store.get_job(j) is not None)
        try:
            input_pdf = job_dir / safe_name
            with open(input_pdf, "xb") as fh:
                fh.write(content)

            job = store.create_job(
                job_id=job_id,
                filename=safe_name,
                pdf_path=str(input_pdf),
                out_dir=str(job_dir),
                model=model,
                ocr=ocr,
                pages=page_list,
                owner_id=_principal.user_id if _principal.kind == "user" else None,
                owner_source=owner_source,
            )
        except FileExistsError:
            # The input already exists: that folder is not ours to remove.
            raise
        except BaseException:
            # Only the folder this request created; a refused upload leaves nothing.
            shutil.rmtree(job_dir, ignore_errors=True)
            raise

        try:
            rq_id = enqueue_pipeline_job(
                job_id=job_id,
                db_path=str(db_path),
                out_root=str(out_root),
                model=model,
                redis_url=execution_redis_url,
                queue_name=queue_name,
                render_only=not extract,
            )
            if preview_mode:
                store.update_job_status(job_id, "processing", message=f"Running in local preview ({rq_id})")
            else:
                store.update_job_status(job_id, "queued", message=f"Queued on {queue_name} ({rq_id})")
        except Exception as exc:
            _api_logger.exception("Queue enqueue failed for job %s", job_id)
            store.update_job_status(job_id, "failed", message="Queue enqueue failed", error=str(exc))
            raise HTTPException(status_code=500, detail="Failed to queue job for processing. Please try again.")

        fresh = store.get_job(job_id)
        if not fresh:
            raise HTTPException(status_code=500, detail="Job created but metadata read failed")
        return fresh

    @app.post("/api/v1/jobs/{job_id}/extract", response_model=JobOut)
    def extract_job(job_id: str) -> JobOut:
        """Run extraction on a job whose sheets are already rendered.

        The second half of the split upload: rendering is free, everything from
        here calls the model and bills credits, so it happens only when the user
        asks for it — after they have looked at the sheets and, if they want,
        narrowed the page range.

        Idempotent enough to be safe from a button: a job already extracting is
        left alone rather than queued twice, which would double the bill.
        """
        # One extraction decision per job at a time: two concurrent clicks must
        # not both pass the status check and enqueue (and bill) twice.
        with _job_lock(job_id):
            row = store.get_job(job_id)
            if not row:
                raise HTTPException(status_code=404, detail="Job not found")

            status = str(row.get("status") or "")
            if status in ("queued", "processing"):
                return _job_to_out(row)
            if status not in ("rendered", "completed", "failed"):
                raise HTTPException(
                    status_code=409,
                    detail=f"Job is '{status}' — wait for the sheets to finish rendering.",
                )
            if not _rendered_page_count(row.get("out_dir")):
                raise HTTPException(
                    status_code=409,
                    detail="No rendered pages for this job yet.",
                )

            # An older job created with another model is not extracted and not
            # switched: its record stays, and the caller is told to reprocess.
            from . import pro_model_policy
            _blocked = pro_model_policy.extraction_block(row.get("model"))
            if _blocked:
                raise HTTPException(status_code=409, detail=_blocked)

            try:
                rq_id = enqueue_pipeline_job(
                    job_id=job_id,
                    db_path=str(db_path),
                    out_root=str(out_root),
                    model=str(row.get("model") or DEFAULT_PRO_MODEL),
                    redis_url=execution_redis_url,
                    queue_name=queue_name,
                    render_only=False,
                )
            except Exception as exc:
                _api_logger.exception("Queue enqueue failed for extract %s", job_id)
                store.update_job_status(job_id, "failed",
                                        message="Queue enqueue failed", error=str(exc))
                raise HTTPException(status_code=500,
                                    detail="Failed to queue extraction. Please try again.")

            if preview_mode:
                store.update_job_status(job_id, "processing",
                                        message=f"Extracting ({rq_id})")
            else:
                store.update_job_status(job_id, "queued",
                                        message=f"Queued on {queue_name} ({rq_id})")
            if _studio is not None:
                # A record only: the pipeline reads the original, never a marked copy.
                try:
                    _studio.record_sent(job_id)
                except Exception:
                    _api_logger.exception("could not record the marked version sent for %s", job_id)
            fresh = store.get_job(job_id)
            return _job_to_out(fresh or row)

    # Artifact names /download/{name} serves (download_artifact's allowlist).
    _LINKABLE_ARTIFACTS = (
        "barlist_interactive.html", "barlist.csv", "structures.csv", "review_queue.csv",
        "audit.json", "engine_review.csv", "engine_review.json", "summary.csv",
        "accuracy_report.csv",
    )

    @app.get("/api/v1/jobs/{job_id}/link-token")
    def job_link_token(job_id: str, request: Request, resource: Optional[str] = None) -> Dict[str, Any]:
        """Short-lived signed queries for this job's browser-loaded read
        resources, ONE signature per exact resource path ("pages/3",
        "download/barlist.csv", "export/xlsx"). Minted only for a caller the
        middleware already allowed on this job; each is valid for GET/HEAD of
        that single path only and is re-checked against the job owner on use.

        `resource` mints just that one (e.g. a sheet rendered after the last
        mint); otherwise every page rendered so far, every downloadable
        artifact name and both exports are signed in one response."""
        principal = pro_auth.require_user_principal(request)
        if not _validate_job_id(job_id):
            raise HTTPException(status_code=400, detail="Invalid job ID format")
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        if not auth_cfg.link_secret:
            return {"enabled": False, "job_id": job_id}
        if resource is not None:
            resources = [resource]
        else:
            pages = sorted(
                int(p.stem.split("_")[-1])
                for p in (Path(row["out_dir"]) / "pages").glob("page_*.png")
                if p.stem.split("_")[-1].isdigit()
            ) if row.get("out_dir") else []
            resources = ([f"pages/{n}" for n in pages]
                         + [f"download/{n}" for n in _LINKABLE_ARTIFACTS]
                         + ["export/xlsx", "export/pdf"])
        owner = row.get("owner_id")
        as_admin = not (principal.kind == "user" and owner and owner == principal.user_id)
        user_id = principal.user_id or principal.kind
        links: Dict[str, str] = {}
        exp = None
        for res in resources:
            path = pro_auth.read_resources_path(job_id, res)
            kind, _, name = res.partition("/")
            allowed = ((kind == "pages" and name.isdigit() and 1 <= int(name) <= 999 and name == str(int(name)))
                       or (kind == "download" and name in _LINKABLE_ARTIFACTS)
                       or res in ("export/xlsx", "export/pdf"))
            if not allowed or not pro_auth.READ_PATH_RE.fullmatch(path):
                raise HTTPException(status_code=400, detail="Unsupported resource")
            link = pro_auth.mint_link(path, user_id, as_admin, auth_cfg.link_secret)
            links[res] = link["query"]
            exp = link["exp"]
        return {"enabled": True, "job_id": job_id, "exp": exp, "links": links}

    @app.get("/api/v1/jobs/{job_id}", response_model=JobOut)
    def get_job(job_id: str) -> JobOut:
        if not _validate_job_id(job_id):
            raise HTTPException(status_code=400, detail="Invalid job ID format")
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        return _job_to_out(row)

    @app.get("/api/v1/jobs/{job_id}/artifacts")
    def get_artifacts(job_id: str) -> Dict[str, Any]:
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        out_dir = Path(row["out_dir"])
        artifacts = [
            "barlist_interactive.html",
            "barlist.csv",
            "structures.csv",
            "review_queue.csv",
            "audit.json",
            "engine_review.csv",
            "engine_review.json",
        ]
        return {
            "job_id": job_id,
            "status": row["status"],
            "artifacts": [
                {
                    "name": name,
                    "exists": (out_dir / name).exists(),
                    "download_url": f"/api/v1/jobs/{job_id}/download/{name}",
                }
                for name in artifacts
            ],
        }

    @app.get("/api/v1/jobs/{job_id}/download/{name}")
    def download_artifact(job_id: str, name: str) -> FileResponse:
        allowed = {
            "barlist_interactive.html",
            "barlist.csv",
            "structures.csv",
            "review_queue.csv",
            "audit.json",
            "engine_review.csv",
            "engine_review.json",
            "summary.csv",
            "accuracy_report.csv",
        }
        if name not in allowed:
            raise HTTPException(status_code=400, detail="Unsupported artifact")
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        p = Path(row["out_dir"]) / name
        if not p.exists():
            raise HTTPException(status_code=404, detail="Artifact not found")
        if name == "barlist.csv":
            # Served through the fabrication gate: a job written before the gate
            # existed cannot hand out a cut length its own reason tokens restrict.
            return _gated_barlist_response(p, name, _clearance_patches(row))
        if name == "barlist_interactive.html" and _barlist_has_restricted_cut(Path(row["out_dir"]) / "barlist.csv"):
            # The HTML is rendered from the rows as written; a job from before the gate
            # would show a restricted cut there. It cannot be gated after the fact.
            raise HTTPException(status_code=409, detail=(
                "This job's interactive barlist was generated before the fabrication gate and shows "
                "cut lengths that are now restricted. Re-run the job, or use barlist.csv, the XLSX or "
                "the PDF export, which are gated."))
        return FileResponse(str(p), filename=name)

    # ── Rendered page image (for the evidence-linked review view) ────────────
    # Serves out_dir/pages/page_NNN.png. `page` is a 1-based integer, so there
    # is no path-traversal surface — the filename is fully derived, never
    # taken from the request string. Additive; does not touch the output
    # contract or any CSV.
    @app.get("/api/v1/jobs/{job_id}/pages/{page}")
    def get_page_image(job_id: str, page: int) -> FileResponse:
        if page < 1 or page > 999:
            raise HTTPException(status_code=400, detail="page out of range")
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        p = Path(row["out_dir"]) / "pages" / f"page_{page:03d}.png"
        if not p.exists():
            raise HTTPException(status_code=404, detail="Page render not found")
        return FileResponse(str(p), media_type="image/png")

    # ── PDF Studio in Takeoff (switch CNSTRUCT_TAKEOFF_PDF_STUDIO) ──────────
    # Off = none of these routes exist (404). The job's owner (and admins) are
    # authorized by pro_auth like every other /jobs/{job_id} route. No signed
    # links: these paths are not in READ_TEMPLATES.
    if _studio is not None:
        _STUDIO_HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}

        def _studio_call(fn, *a, **kw):
            try:
                return fn(*a, **kw)
            except _job_marked.MarkedCopyError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc))

        def _studio_job(job_id: str) -> Dict[str, Any]:
            row = store.get_job(job_id)
            if not row:
                raise HTTPException(status_code=404, detail="Job not found")
            return row

        @app.get("/api/v1/jobs/{job_id}/source")
        def get_job_source_pdf(job_id: str) -> FileResponse:
            """The job's original PDF, for PDF Studio. Always a download with a
            neutral name; the page checks %PDF- itself."""
            row = _studio_job(job_id)
            p = Path(row["pdf_path"])
            if not p.is_file():
                raise HTTPException(status_code=404, detail="Original PDF is no longer available")
            return FileResponse(str(p), media_type="application/octet-stream",
                                filename="original.pdf", headers=_STUDIO_HEADERS)

        @app.get("/api/v1/jobs/{job_id}/marked-copies")
        def get_job_marked_copies(job_id: str) -> Dict[str, Any]:
            """Each marked copy with its versions, the newest save, and the
            version that was current when the job last went to AI takeoff."""
            _studio_job(job_id)
            return {"enabled": True, **_studio.summary(job_id)}

        @app.get("/api/v1/jobs/{job_id}/marked-copies/{copy}/file")
        def get_job_marked_copy_file(job_id: str, copy: _StudioNumber,
                                     version: _StudioOptionalVersion = None) -> Response:
            """One marked copy as a download. No ``version`` = its latest."""
            _studio_job(job_id)
            data = _studio_call(_studio.read, job_id, copy, version)
            name = f"marked-copy-{copy}" + (f"-v{version}" if version is not None else "") + ".pdf"
            return Response(content=data, media_type="application/octet-stream",
                            headers={"Content-Disposition": f'attachment; filename="{name}"',
                                     **_STUDIO_HEADERS})

        @app.post("/api/v1/jobs/{job_id}/marked-copies/{copy}/versions")
        async def save_job_marked_version(job_id: str, copy: _StudioNumber,
                                          base_version: _StudioBaseVersion,
                                          request: Request) -> Dict[str, Any]:
            """The marked-up PDF is the raw request body. A save based on an
            older version becomes a new conflict copy; nothing is overwritten.
            Signed-in people only: no service key, no signed link."""
            row = _studio_job(job_id)
            who = pro_auth.current_principal(request)
            if who.kind != "user" or not who.user_id:   # refused before the body is read
                if not (who.kind == "dev" and not pro_auth.is_server()):
                    raise HTTPException(status_code=403,
                                        detail="A marked copy must be saved by a signed-in person.")
            data = await request.body()
            # PDF check, hashing, fsync and the SQLite write stay off the event loop.
            return await run_in_threadpool(
                _studio_call, _studio.save, job_id, str(row.get("filename") or ""), copy,
                base_version, data, user_id=who.user_id or "local-dev", email=who.email)

    @app.get("/api/v1/jobs/{job_id}/render-integrity")
    def get_render_integrity(job_id: str) -> Dict[str, Any]:
        """
        Which advertised sheets actually have an openable raster.

        Recorded at render time (src/render_integrity.py). Jobs rendered before
        this existed report `checked: false` rather than a false all-clear —
        absence of the record is not evidence that every sheet is fine.
        """
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        path = Path(job["out_dir"]) / "render_integrity.json"
        if not path.exists():
            return {"job_id": job_id, "checked": False}
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            return {"job_id": job_id, "checked": False}
        return {"job_id": job_id, "checked": True, **data}

    @app.get("/api/v1/jobs/{job_id}/sheets")
    def get_sheets(job_id: str) -> Dict[str, Any]:
        """
        Deterministic sheet identity per page, read from the PDF text layer at
        render time (src/sheet_identity.py). Available as soon as a job is
        rendered — no extraction required, no model involved.

        Pages with no readable identity are simply absent from `sheets`; the
        client falls back to "Page N" rather than being handed a guess.
        """
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        path = Path(job["out_dir"]) / "sheets.json"
        if not path.exists():
            # Older jobs rendered before this existed: not an error.
            return {"job_id": job_id, "version": None, "sheets": []}
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            return {"job_id": job_id, "version": None, "sheets": []}
        return {
            "job_id": job_id,
            "version": data.get("version"),
            "sheets": [s for s in (data.get("sheets") or []) if s.get("sheet_number")],
        }

    @app.get("/api/v1/jobs/{job_id}/pages/{page}/info")
    def get_page_info(job_id: str, page: int) -> Dict[str, Any]:
        """Rendered pixel size AND paper size for one page.

        A stated architectural scale ("1/4\" = 1'-0\"") is defined against
        PAPER inches, while canonical page space is the rendered PNG's pixels.
        Converting between them needs this page's real pixels-per-paper-inch,
        which is NOT a constant: render_pdf_to_pages raises DPI for small
        pages and _enhance_low_dpi_page can replace a page with an upscaled
        image. So it is measured per page here, never assumed.
        """
        if page < 1 or page > 999:
            raise HTTPException(status_code=400, detail="page out of range")
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")

        png = Path(row["out_dir"]) / "pages" / f"page_{page:03d}.png"
        if not png.exists():
            raise HTTPException(status_code=404, detail="Page render not found")
        try:
            from PIL import Image as _Image
            with _Image.open(png) as im:
                width_px, height_px = im.size
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Could not read page render: {exc}")

        width_pt = height_pt = None
        try:
            import fitz
            with fitz.open(row["pdf_path"]) as doc:
                if 1 <= page <= doc.page_count:
                    r = doc[page - 1].rect
                    width_pt, height_pt = float(r.width), float(r.height)
        except Exception as exc:
            # Paper size is optional: without it, two-point calibration still
            # works, only stated-scale entry is unavailable.
            _api_logger.info("page info: paper size unavailable for %s p%s: %s", job_id, page, exc)

        px_per_paper_inch = (
            width_px / (width_pt / 72.0) if width_pt and width_px else None
        )
        return {
            "job_id": job_id, "page": page,
            "width_px": width_px, "height_px": height_px,
            "width_pt": width_pt, "height_pt": height_pt,
            "px_per_paper_inch": px_per_paper_inch,
        }

    @app.post("/api/v1/addendum/diff")
    def addendum_diff(payload: AddendumIn, request: Request) -> Dict[str, Any]:
        pro_auth.require_user_principal(request)
        try:
            old_job = pro_auth.require_job_access(request, store, auth_cfg, payload.old_job_id)
            new_job = pro_auth.require_job_access(request, store, auth_cfg, payload.new_job_id)
        except HTTPException:
            raise HTTPException(status_code=404, detail="One or both jobs not found")
        try:
            old_df = _load_barlist(old_job)
            new_df = _load_barlist(new_job)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=400, detail=f"Missing barlist: {exc}")

        diff = build_addendum_diff(old_df, new_df)
        store.save_addendum_summary(payload.old_job_id, payload.new_job_id, diff)
        return diff

    @app.post("/api/v1/chat")
    def chat(payload: ChatIn, request: Request) -> Dict[str, str]:
        # Hard cap on question length — prevents prompt injection via very long inputs.
        if len(payload.question) > 2000:
            raise HTTPException(status_code=400, detail="Question too long (max 2000 characters)")
        principal = pro_auth.require_user_principal(request)
        row = pro_auth.require_job_access(request, store, auth_cfg, payload.job_id)
        pro_auth.check_paid(principal, auth_cfg)   # chat is a paid model call
        try:
            df = _load_barlist(row)
        except FileNotFoundError:
            raise HTTPException(status_code=400, detail="Job not completed or barlist missing")

        sample = df.head(40).fillna("").to_dict(orient="records")
        structure_labels = df.get("StructureLabel")
        if structure_labels is None:
            structure_labels = pd.Series(dtype=str)
        needs_review_series = df.get("NeedsReview")
        if needs_review_series is None:
            needs_review_series = pd.Series(dtype=bool)
        summary = {
            "rows": int(len(df)),
            "structures": int(structure_labels.astype(str).nunique()),
            "review_rows": int(
                (
                    needs_review_series
                    .astype(str)
                    .str.lower()
                    .isin({"true", "1", "yes"})
                ).sum()
            ),
        }

        recent_chat = store.get_recent_chat(payload.job_id, limit=8)
        conv_lines = [f"{m['role']}: {m['content']}" for m in recent_chat]
        context = (
            "You are Cnstruct AI support for rebar estimators.\n"
            "Answer only from the provided extracted job data.\n"
            "If data is missing, say what is missing and what file/page to review.\n\n"
            f"Job summary: {summary}\n"
            f"Sample rows (first 40 max): {sample}\n"
            f"Recent conversation: {conv_lines}\n"
            f"Question: {payload.question}\n"
        )

        # A job row keeps the model it ran on, which may since have been retired;
        # the chat reply is a new call, so it uses a model that can still answer.
        chat_model = live_model(row.get("model"))
        try:
            ext = ClaudeExtractor(model=chat_model)
            resp = ext.client.messages.create(
                model=chat_model,
                **model_request_kwargs(chat_model, 800),
                messages=[{"role": "user", "content": context}],
            )
            answer = ""
            for block in getattr(resp, "content", []):
                txt = getattr(block, "text", None)
                if txt:
                    answer += txt
            answer = answer.strip() or "No answer returned."
        except Exception:
            # Log the full error server-side; return a generic message to the client
            # to avoid leaking API keys, model names, or stack traces.
            _api_logger.exception("Chat LLM call failed for job %s", payload.job_id)
            raise HTTPException(
                status_code=500,
                detail="Chat request failed. Please try again in a moment.",
            )

        store.append_chat(payload.job_id, "user", payload.question)
        store.append_chat(payload.job_id, "assistant", answer)
        return {"answer": answer}

    # ── 11. SSE real-time progress stream ────────────────────────────────────
    @app.get("/api/v1/jobs/{job_id}/stream")
    async def stream_progress(job_id: str):
        """
        Server-Sent Events endpoint. Streams job progress milestones until the
        job reaches a terminal state (completed/failed) or the client disconnects.
        """
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")

        async def event_generator():
            last_id = 0
            terminal = {"completed", "failed"}
            idle_intervals = 0
            max_idle = 120   # give up after ~120×1s = 2 min of no new events
            while idle_intervals < max_idle:
                events = store.get_progress_since(job_id, since_id=last_id)
                if events:
                    idle_intervals = 0
                    for ev in events:
                        last_id = ev["id"]
                        data = json.dumps({
                            "stage":        ev["stage"],
                            "message":      ev["message"] or "",
                            "pct":          ev["pct"],
                            "page_current": ev["page_current"],
                            "page_total":   ev["page_total"],
                            "ts":           ev["ts"],
                        })
                        yield f"id:{last_id}\ndata:{data}\n\n"
                        if ev["stage"] in terminal:
                            return
                else:
                    idle_intervals += 1
                    # Also check job status directly (in case progress events were missed)
                    current = store.get_job(job_id)
                    if current and current.get("status") in terminal:
                        status = current["status"]
                        data = json.dumps({"stage": status, "message": current.get("message", ""), "pct": 100})
                        yield f"data:{data}\n\n"
                        return
                    yield f": heartbeat\n\n"
                await asyncio.sleep(1)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    # ── 11. Current progress snapshot (polling fallback) ─────────────────────
    @app.get("/api/v1/jobs/{job_id}/progress")
    def get_progress(job_id: str) -> Dict[str, Any]:
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        latest = store.get_latest_progress(job_id)
        metrics = store.get_metrics(job_id)
        return {
            "job_id": job_id,
            "status": row["status"],
            "message": row.get("message"),
            "latest_event": latest,
            "metrics": metrics,
        }

    # ── 13. Delete job ────────────────────────────────────────────────────────
    @app.delete("/api/v1/jobs/{job_id}")
    def delete_job(job_id: str) -> Dict[str, Any]:
        job = store.delete_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        # Remove output files
        out_dir = Path(job.get("out_dir", ""))
        if out_dir.exists():
            try:
                shutil.rmtree(str(out_dir))
            except Exception as exc:
                return {"ok": False, "job_id": job_id, "warning": f"DB deleted but files remain: {exc}"}
        return {"ok": True, "job_id": job_id, "deleted": True}

    # ── 13. Reprocess job ────────────────────────────────────────────────────
    @app.post("/api/v1/jobs/{job_id}/reprocess", response_model=JobOut)
    def reprocess_job(job_id: str, payload: ReprocessIn) -> JobOut:
        """Re-run an existing job with optional new settings (model/ocr/pages)."""
        original = store.get_job(job_id)
        if not original:
            raise HTTPException(status_code=404, detail="Job not found")
        if original.get("status") in ("queued", "processing"):
            raise HTTPException(status_code=409, detail="Job is still running")

        # Reprocess makes a NEW job. Under the model policy it is an Opus 5.5 job
        # whatever the original ran on; the original and its model record stay.
        from . import pro_model_policy
        try:
            model = pro_model_policy.resolve_new_job_model(payload.model)
        except pro_model_policy.ModelPolicyError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not pro_model_policy.policy_enabled():
            model = payload.model or original.get("model") or DEFAULT_PRO_MODEL
        ocr = payload.ocr if payload.ocr is not None else bool(original.get("ocr", False))
        page_list = _parse_pages_arg(payload.pages or "") or original.get("pages")
        orig_pdf = Path(original["pdf_path"])
        if not orig_pdf.is_file():
            raise HTTPException(status_code=404, detail="Original PDF is no longer available")

        # Build new job id using original stem + reprocess timestamp
        ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        stem = Path(original["filename"]).stem
        new_job_id, new_job_dir = _allocate_job_dir(
            out_root, _make_job_id(ts, stem, "reprocess"), lambda j: store.get_job(j) is not None)
        try:
            # Copy original PDF into new job dir
            new_pdf = new_job_dir / orig_pdf.name
            shutil.copy2(str(orig_pdf), str(new_pdf))

            new_job = store.create_job(
                job_id=new_job_id,
                filename=original["filename"],
                pdf_path=str(new_pdf),
                out_dir=str(new_job_dir),
                model=model,
                ocr=ocr,
                pages=page_list,
                owner_id=original.get("owner_id"),
                owner_source="reprocess",
            )
        except BaseException:
            shutil.rmtree(new_job_dir, ignore_errors=True)
            raise
        try:
            rq_id = enqueue_pipeline_job(
                job_id=new_job_id,
                db_path=str(db_path),
                out_root=str(out_root),
                model=model,
                redis_url=execution_redis_url,
                queue_name=queue_name,
            )
            store.update_job_status(new_job_id, "processing", message=f"Reprocess started ({rq_id})")
        except Exception as exc:
            _api_logger.exception("Reprocess enqueue failed for job %s", new_job_id)
            store.update_job_status(new_job_id, "failed", message="Queue enqueue failed", error=str(exc))
            raise HTTPException(status_code=500, detail="Failed to queue reprocess job. Please try again.")

        fresh = store.get_job(new_job_id)
        if not fresh:
            raise HTTPException(status_code=500, detail="Reprocess job created but metadata read failed")
        return _job_to_out(fresh)

    # ── 12. Barlist rows (with overrides applied) ─────────────────────────────
    @app.get("/api/v1/jobs/{job_id}/rows")
    def get_barlist_rows(job_id: str) -> Dict[str, Any]:
        """Return barlist rows with any user overrides merged in."""
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        try:
            df = _load_barlist(row)
        except FileNotFoundError:
            raise _barlist_missing(row)
        overrides = store.get_overrides(job_id)
        reviews = store.get_row_reviews(job_id)
        # Build override lookup: {row_idx: {field: new_value}}
        ov_map: Dict[int, Dict[str, str]] = {}
        for ov in overrides:
            ov_map.setdefault(ov["row_idx"], {})[ov["field"]] = ov["new_value"]
        from .row_evidence import evidence_summary, row_evidence
        from .derived_recalc import (ESTIMATE_LABEL, fabrication_restricted, geometry_edited,
                                     with_geometry_edit_token, withheld_override_fields)
        orig_map: Dict[int, Dict[str, Any]] = {}
        for ov in overrides:
            orig_map.setdefault(ov["row_idx"], {})[ov["field"]] = {
                "ai_value": ov.get("old_value"), "by": ov.get("override_by")}
        csv_rows = df.fillna("").to_dict(orient="records")
        rows_out = []
        for i, r in enumerate(csv_rows):
            # Evidence comes from the pipeline's own row, never from a
            # human-edited value, so a correction cannot move a highlight.
            r["_evidence"] = row_evidence(dict(r))
            r["_original"] = orig_map.get(i, {})
            if i in ov_map:
                masked = withheld_override_fields(r, ov_map[i])
                edited = geometry_edited(r, ov_map[i])
                r.update({f: v for f, v in ov_map[i].items() if f not in masked})
                if edited:
                    r["NeedsReviewReason"] = with_geometry_edit_token(r.get("NeedsReviewReason"))
                r["_overridden"] = True
            else:
                r["_overridden"] = False
            r["_row_idx"] = i
            # Fabrication approval, a separate state from review: Accept flagged
            # clears NeedsReview, never this.
            from .fabrication_gate import gate_csv_row
            r.update(gate_csv_row(r))           # a cut length on a restricted row is never served
            restricted = fabrication_restricted(r)
            r["_fabrication"] = {
                "status": "restricted" if restricted else "unrestricted",
                "label": ESTIMATE_LABEL if restricted else None,
                "estimate": (str(r.get("EstimatedCutLength") or "") or None) if restricted else None,
            }
            # Human review state. Absent means unreviewed — an AI row is never
            # presented as confirmed unless a person confirmed it.
            rv = reviews.get(i)
            r["_review_status"] = (rv or {}).get("status") or "unreviewed"
            r["_reviewed_at"] = (rv or {}).get("reviewed_at")
            r["_reviewed_by"] = (rv or {}).get("corrector")
            r["_review_note"] = (rv or {}).get("note")
            try:
                r["_review_evidence"] = json.loads((rv or {}).get("evidence_json") or "null")
            except (TypeError, ValueError):
                r["_review_evidence"] = None
            rows_out.append(r)
        return {"job_id": job_id, "total": len(rows_out), "rows": rows_out,
                "evidence_summary": evidence_summary(csv_rows),
                "engine_review": _engine_review_summary(row)}

    # ── 12b. Reverse link: drawing point -> barlist rows ─────────────────────
    @app.get("/api/v1/jobs/{job_id}/evidence/at")
    def evidence_at(job_id: str, page: int, x: float, y: float, pad: float = 0.0) -> Dict[str, Any]:
        """Rows whose recorded drawing evidence lies at (x, y) on `page`.

        Coordinates are rendered page pixels (pages/page_NNN.png). `hits` are
        exact boxes; `candidates` are boxes the pipeline flagged as ambiguous;
        `page_only` rows have drawing text on that page but no box. Nothing is
        inferred from proximity.
        """
        if page < 1 or page > 999:
            raise HTTPException(status_code=400, detail="page out of range")
        if not all(math.isfinite(v) for v in (x, y, pad)) or x < 0 or y < 0 or not 0 <= pad <= 200:
            raise HTTPException(status_code=400, detail="invalid point")
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        try:
            df = _load_barlist(job)
        except FileNotFoundError:
            raise _barlist_missing(job)
        from .row_evidence import rows_at_point
        return {"job_id": job_id,
                **rows_at_point(df.fillna("").to_dict(orient="records"), page, x, y, pad)}

    # ── 12a. Cages withheld from fabrication (structured review items) ───────
    @app.get("/api/v1/jobs/{job_id}/engine-review")
    def get_engine_review(job_id: str) -> Dict[str, Any]:
        """Withheld cages with reason, problems, extracted values and authority.

        Available whether or not a barlist exists, so a fully withheld job (409 on
        /rows) can still show its structured review. Never marks anything approved.
        """
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        return {"job_id": job_id, "engine_review": _engine_review_summary(row)}

    @app.post("/api/v1/jobs/{job_id}/cage-completions")
    def post_cage_completion(job_id: str, payload: CageCompletionIn) -> Dict[str, Any]:
        """Bank the values a detailer typed to finish a withheld cage.

        Pairs with the `refusal` event the pipeline banked for the same cage
        (same refusal_key). It only records the label; it changes no row and
        never marks the cage approved.
        """
        if not store.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        if not payload.inputs:
            raise HTTPException(status_code=422, detail="inputs must not be empty")
        from .correction_capture import TakeoffCaptureStore, refusal_key

        key = refusal_key(job_id, {
            "page_number": payload.page_number,
            "structure_ref": payload.structure_ref,
            "status": payload.status,
        })
        try:
            TakeoffCaptureStore().record_completion(
                job_id, key, payload.inputs, corrector=payload.corrector)
        except Exception as exc:                      # noqa: BLE001 - reported, not swallowed
            _api_logger.warning("cage completion bank write failed for %s: %s", job_id, exc)
            raise HTTPException(status_code=500, detail="Could not record the completion")
        return {"ok": True, "row_key": key}

    # ── 12a. Engineering clearance approvals ─────────────────────────────────
    def _clearance_payload(job: Dict[str, Any], request: Request) -> Dict[str, Any]:
        reviewer = pro_auth.clearance_reviewer(pro_auth.current_principal(request), auth_cfg)
        return {"job_id": job["job_id"],
                "items": [_clearance.public_item(it) for it in _clearance_items(job)],
                "history": store.list_clearance_decisions(job["job_id"]),
                "can_approve": reviewer is not None,
                "reviewer": {"id": reviewer["id"], "kind": reviewer["kind"]} if reviewer else None,
                "limits": {"min_in": _clearance.MIN_CLEAR_IN, "max_in": _clearance.MAX_CLEAR_IN,
                           "engine_default_in": _clearance.ENGINE_DEFAULT_IN}}

    def _clearance_target(job: Dict[str, Any], structure_key: str, family: str, field: str) -> Dict[str, Any]:
        item = next((it for it in _clearance_items(job)
                     if it["structure_key"] == structure_key and it["family"] == family), None)
        if item is None:
            raise HTTPException(status_code=404, detail="No bar family on this job is waiting on a reviewer "
                                                        "value for that cage.")
        if field not in [c["field"] for c in item["clearances"] if c["needs_approval"]]:
            raise HTTPException(status_code=409, detail="That value is stated on the drawing for this cage (or "
                                                        "not held); there is nothing to approve.")
        return item

    def _clearance_reviewer_or_403(request: Request) -> Dict[str, Any]:
        reviewer = pro_auth.clearance_reviewer(pro_auth.require_user_principal(request), auth_cfg)
        if reviewer is None:
            raise HTTPException(status_code=403, detail="You are not authorized to approve engineering clearances.")
        return reviewer

    def _clearance_append(job: Dict[str, Any], record: Dict[str, Any], expected_head_id: Optional[int]) -> Dict[str, Any]:
        from .cnstruct_store import ClearanceConflict
        try:
            stored, created = store.append_clearance_decision(expected_head_id=expected_head_id, **record)
        except ClearanceConflict:
            raise HTTPException(status_code=409, detail="Another decision was recorded for this clearance since "
                                                        "you loaded it. Reload and review it again.")
        if not created:
            same = all(stored[k] == record[k] for k in ("structure_key", "family", "field", "action")) and (
                stored["value_in"] == record["value_in"]) and stored["reviewer_id"] == record["reviewer_id"]
            if not same:
                raise HTTPException(status_code=409, detail="request_id was already used for a different decision.")
        return {"decision": stored, "created": created}

    @app.get("/api/v1/jobs/{job_id}/clearance-approvals")
    def get_clearance_approvals(job_id: str, request: Request) -> Dict[str, Any]:
        """Bar families whose cut is withheld on a clearance the drawing does not state,
        with their evidence, the state of each missing clearance, and the full history."""
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        return _clearance_payload(job, request)

    @app.post("/api/v1/jobs/{job_id}/clearance-approvals")
    def approve_clearance(job_id: str, payload: ClearanceDecisionIn, request: Request) -> Dict[str, Any]:
        """Record an authorized reviewer's approval of ONE end clearance for ONE cage.

        The reviewer is the authenticated caller; the time is the server's. The decision
        is refused unless it was made on the calculation currently stored (fingerprint)
        and on the latest decision (head id). Recording it does not by itself release a
        cut: the engine is re-run and every fabrication check must pass.
        """
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        reviewer = _clearance_reviewer_or_403(request)
        try:
            request_id = _clearance.clean_request_id(payload.request_id)
            item = _clearance_target(job, payload.structure_key, payload.family, payload.field)
            if item["drawing_revision"] is None:
                raise _clearance.DecisionError(409, "The job's drawing file is not available; a clearance "
                                                    "cannot be approved without the drawing it applies to.")
            if payload.calc_fingerprint != item["calc_fingerprint"]:
                raise _clearance.DecisionError(409, "This cage's engineering inputs changed since you loaded it. "
                                                    "Reload and review it again.")
            field_state = next(c for c in item["clearances"] if c["field"] == payload.field)
            value = _clearance.validate_field_value(field_state, payload.value_in)
            if isinstance(payload.confirm_value_in, bool) or not isinstance(payload.confirm_value_in, (int, float)) \
                    or float(payload.confirm_value_in) != value:
                raise _clearance.DecisionError(422, "Confirm the value by entering the same value twice.")
            if payload.confirm_structure_ref.strip() != str(item["structure_ref"] or item["structure_label"] or "").strip() \
                    or not payload.confirm_structure_ref.strip():
                raise _clearance.DecisionError(422, "Confirm the cage this clearance applies to.")
            reason = _clearance.validate_reason(payload.reason)
        except _clearance.DecisionError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail)
        out = _clearance_append(job, {
            "job_id": job_id, "structure_key": item["structure_key"], "family": item["family"],
            "field": payload.field, "action": "approve", "value_in": value, "reason": reason,
            "reviewer_id": reviewer["id"], "reviewer_kind": reviewer["kind"], "reviewer_email": reviewer["email"],
            "decided_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "calc_fingerprint": item["calc_fingerprint"], "drawing_revision": item["drawing_revision"],
            "request_id": request_id, "original_evidence": _clearance.evidence_snapshot(item, payload.field)},
            payload.expected_head_id)
        return {**out, **_clearance_payload(job, request)}

    @app.post("/api/v1/jobs/{job_id}/clearance-approvals/revoke")
    def revoke_clearance(job_id: str, payload: ClearanceRevokeIn, request: Request) -> Dict[str, Any]:
        """Withdraw the approval in force for one clearance. A new history row; the
        approval it withdraws stays in the record."""
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        reviewer = _clearance_reviewer_or_403(request)
        try:
            request_id = _clearance.clean_request_id(payload.request_id)
            item = _clearance_target(job, payload.structure_key, payload.family, payload.field)
            reason = _clearance.validate_reason(payload.reason)
        except _clearance.DecisionError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail)
        state = next(c for c in item["clearances"] if c["field"] == payload.field)
        if state["head_id"] is None or state["state"] == "revoked":
            dup = [d for d in store.list_clearance_decisions(job_id) if d["request_id"] == request_id]
            if not dup:
                raise HTTPException(status_code=409, detail="There is no approval to withdraw for this clearance.")
        out = _clearance_append(job, {
            "job_id": job_id, "structure_key": item["structure_key"], "family": item["family"],
            "field": payload.field, "action": "revoke", "value_in": None, "reason": reason,
            "reviewer_id": reviewer["id"], "reviewer_kind": reviewer["kind"], "reviewer_email": reviewer["email"],
            "decided_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "calc_fingerprint": item["calc_fingerprint"], "drawing_revision": item["drawing_revision"] or "unavailable",
            "request_id": request_id}, payload.expected_head_id)
        return {**out, **_clearance_payload(job, request)}

    # ── 12. Override a barlist row field ──────────────────────────────────────
    @app.patch("/api/v1/jobs/{job_id}/rows/{row_idx}")
    def override_row(job_id: str, row_idx: int, payload: RowOverrideIn) -> Dict[str, Any]:
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        if payload.field not in ROW_EDIT_FIELDS:
            raise HTTPException(status_code=400, detail=(
                f"{payload.field!r} cannot be edited here. Editable: {', '.join(ROW_EDIT_FIELDS)}. "
                "A length change is a revision (Review > Revise); a fabrication hold is resolved at its source."))
        # Read current value
        try:
            df = _load_barlist(row)
            if row_idx >= len(df):
                raise HTTPException(status_code=400, detail=f"row_idx {row_idx} out of range")
            old_value = str(df.iloc[row_idx].get(payload.field, ""))
        except FileNotFoundError:
            raise _barlist_missing(row)
        store.upsert_override(
            job_id=job_id,
            row_idx=row_idx,
            field=payload.field,
            old_value=old_value,
            new_value=payload.new_value,
            feed_to_gold=payload.feed_to_gold,
            note=payload.note,
        )
        if payload.field == "BarSize":
            # Same recalculation as Review > Correct: a size change moves the bend
            # deduction, so the cut is refreshed with the engine's own table.
            from .derived_recalc import recalculate_after_correction, withheld_override_fields
            base = {k: ("" if v is None else v) for k, v in df.iloc[row_idx].fillna("").to_dict().items()}
            row_ovs = {ov["field"]: ov["new_value"] for ov in store.get_overrides(job_id)
                       if int(ov["row_idx"]) == row_idx}
            masked = withheld_override_fields(base, row_ovs)     # values that are never served
            base.update({f: v for f, v in row_ovs.items() if f not in masked})
            for field, value in recalculate_after_correction(base, {"BarSize": payload.new_value}).items():
                store.upsert_override(job_id=job_id, row_idx=row_idx, field=field,
                                      old_value=str(df.iloc[row_idx].get(field, "")), new_value=value,
                                      feed_to_gold=False, note="recalculated from corrected bar size")
        return {
            "ok": True,
            "job_id": job_id,
            "row_idx": row_idx,
            "field": payload.field,
            "old_value": old_value,
            "new_value": payload.new_value,
            "note": payload.note.strip(),
        }

    # ── Track B7: review one row (confirm or correct) ────────────────────────
    @app.post("/api/v1/jobs/{job_id}/rows/{row_idx}/review")
    def review_row(job_id: str, row_idx: int, payload: RowReviewIn) -> Dict[str, Any]:
        """
        Record a human review of one barlist row.

        Confirm  -> review state only; the values are unchanged.
        Correct  -> one coherent action: every changed field is applied as an
                    override AND banked as a SINGLE correction event carrying
                    all of them, so a reviewer who fixes qty and size together
                    produces one reviewed decision, not two anonymous edits.

        The original prediction is never destroyed: barlist_overrides keeps the
        first old_value it saw, and the correction bank is append-only.
        """
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        action = (payload.action or "").strip().lower()
        if action not in ("confirm", "correct", "revise"):
            raise HTTPException(status_code=400, detail="action must be 'confirm', 'correct' or 'revise'")
        is_revision = action == "revise"
        if is_revision and not (payload.note or "").strip():
            # A revision overrides the drawing; it must say who asked for it.
            raise HTTPException(status_code=400,
                                detail="a revision needs a note naming who requested it and why")
        try:
            df = _load_barlist(job)
        except FileNotFoundError:
            raise _barlist_missing(job)
        if row_idx < 0 or row_idx >= len(df):
            raise HTTPException(status_code=400, detail=f"row_idx {row_idx} out of range")

        # Provenance: what drawing evidence the pipeline recorded for this row,
        # plus (optionally) where the reviewer says they checked it. Validated
        # before anything is written.
        from .row_evidence import parse_bbox, row_evidence
        evidence_record: Dict[str, Any] = {
            "pipeline": row_evidence(df.iloc[row_idx].fillna("").to_dict()),
            "reviewer_location": None,
        }
        if payload.evidence_location is not None:
            loc = payload.evidence_location or {}
            try:
                loc_page = int(str(loc.get("page")))
            except (TypeError, ValueError):
                loc_page = 0
            loc_bbox = parse_bbox(loc.get("bbox"))
            if not 1 <= loc_page <= 999 or loc_bbox is None:
                raise HTTPException(status_code=400,
                                    detail="evidence_location needs page >= 1 and bbox [x, y, w, h] with w, h > 0")
            evidence_record["reviewer_location"] = {
                "page": loc_page, "bbox": loc_bbox, "source": "reviewer"}

        # The row as the reviewer saw it: CSV plus any existing overrides.
        base = {k: ("" if v is None else v) for k, v in df.iloc[row_idx].fillna("").to_dict().items()}
        for ov in store.get_overrides(job_id):
            if int(ov["row_idx"]) == row_idx:
                base[ov["field"]] = ov["new_value"]

        applied: Dict[str, Dict[str, str]] = {}
        allowed = REVISABLE_FIELDS if is_revision else REVIEWABLE_FIELDS
        fields_in = dict(payload.fields or {})
        if is_revision and "Length" in fields_in:
            # Validate before anything is stored: a rejected revision leaves the
            # row exactly as it was. Stored in the barlist's own F-I form.
            from .derived_recalc import parse_revised_length
            from .rebar_calculator import _format_inches_with_step
            try:
                fields_in["Length"] = _format_inches_with_step(
                    parse_revised_length(fields_in["Length"]), step_in=0.25)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"invalid revised length: {exc}")
        if action in ("correct", "revise"):
            # Reject values the calculator cannot use rather than coercing them.
            bad = _invalid_review_values(fields_in)
            if bad:
                raise HTTPException(status_code=400, detail=bad)
            if not fields_in:
                raise HTTPException(status_code=400, detail=f"a {action} must change at least one field")
            for field, new_value in fields_in.items():
                if field in DERIVED_FIELDS and field not in allowed:
                    raise HTTPException(
                        status_code=400,
                        detail=(f"{field} is derived by the calculator and cannot be "
                                f"edited directly; correct the source fields instead"),
                    )
                if field not in allowed:
                    raise HTTPException(status_code=400, detail=f"{field} is not a {'revisable' if is_revision else 'reviewable'} field")
                old_value = str(base.get(field, ""))
                if str(new_value) == old_value:
                    continue                      # not a change; do not bank it
                store.upsert_override(
                    job_id=job_id, row_idx=row_idx, field=field,
                    old_value=old_value, new_value=str(new_value),
                    # a revision never teaches the extractor
                    feed_to_gold=False if is_revision else payload.feed_to_gold, note=payload.note,
                    override_by="revision" if is_revision else "user",
                )
                applied[field] = {"old_value": old_value, "new_value": str(new_value)}
            if not applied:
                raise HTTPException(status_code=400, detail="no field actually changed")

        # Refresh only the derived values the correction can legitimately move.
        # Correcting a bar's SIZE changes the bend-deduction inputs; leaving the
        # deduction stale would export a cut length that disagrees with its own
        # bar. Nothing else recomputes, and these are stored as system-owned
        # overrides so they are never mistaken for a human's edit.
        recalculated: Dict[str, str] = {}
        if applied:
            from .derived_recalc import derived_after_revision, recalculate_after_correction
            merged_row = {**base, **{f: v["new_value"] for f, v in applied.items()}}
            recalculated = recalculate_after_correction(merged_row, applied)
            note = "recalculated from corrected bar size"
            if is_revision and "Length" in applied:
                recalculated.update(derived_after_revision(merged_row, applied))
                note = "derived from the revised length"
            for field, value in recalculated.items():
                store.upsert_override(
                    job_id=job_id, row_idx=row_idx, field=field,
                    old_value=str(base.get(field, "")), new_value=value,
                    feed_to_gold=False, note=note,
                    override_by="revision" if is_revision else "user",
                )

        # Bank the signal against the same row identity the pipeline used when
        # it recorded its prediction. Capture failures must not lose the
        # reviewer's work, so the review state is written either way and the
        # outcome is reported honestly.
        banked, bank_error, key = False, None, None
        try:
            from .correction_capture import TakeoffCaptureStore, row_key as _row_key
            cap = TakeoffCaptureStore()
            key = _row_key({**base, "JobID": job_id})
            if action == "confirm":
                cap.record_confirmation(job_id, key, corrector=payload.corrector)
            elif is_revision:
                pass                      # a customer revision is not a reading correction
            else:
                cap.record_correction(
                    job_id, key,
                    {f: v["new_value"] for f, v in applied.items()},
                    reason=payload.note, corrector=payload.corrector,
                )
            banked = not is_revision
        except Exception as exc:                      # noqa: BLE001 - reported, not swallowed
            bank_error = str(exc)
            _api_logger.warning("correction bank write failed for %s row %s: %s", job_id, row_idx, exc)

        review = store.set_row_review(
            job_id, row_idx,
            {"confirm": "confirmed", "correct": "corrected", "revise": "revised"}[action],
            corrector=payload.corrector, note=payload.note, row_key=key,
            evidence_json=json.dumps(evidence_record, sort_keys=True),
        )
        return {
            "ok": True, "job_id": job_id, "row_idx": row_idx,
            "status": review.get("status"), "reviewed_at": review.get("reviewed_at"),
            "changed": applied, "recalculated": recalculated, "row_key": key,
            "banked": banked, "bank_error": bank_error,
        }

    @app.delete("/api/v1/jobs/{job_id}/rows/{row_idx}/review")
    def clear_review(job_id: str, row_idx: int) -> Dict[str, Any]:
        """Return a row to unreviewed. Values and banked history are untouched."""
        if not store.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        return {"ok": store.clear_row_review(job_id, row_idx), "row_idx": row_idx}

    # ── 12. Accept all / accept reviewed ─────────────────────────────────────
    @app.post("/api/v1/jobs/{job_id}/accept")
    def accept_rows(job_id: str, reviewed_only: bool = False) -> Dict[str, Any]:
        """Mark needs_review=False for all (or only reviewed) rows."""
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        try:
            df = _load_barlist(row)
        except FileNotFoundError:
            raise _barlist_missing(row)
        # Evaluate flags on the MERGED view (CSV + overrides), matching what
        # GET /rows serves — otherwise a row whose NeedsReview was changed by
        # an override is judged on stale CSV state and the accept silently
        # disagrees with what the user sees.
        ov_map: Dict[int, str] = {}
        qty_ov: Dict[int, str] = {}
        for ov in store.get_overrides(job_id):
            if ov["field"] == "NeedsReview":
                ov_map[int(ov["row_idx"])] = ov["new_value"]
            elif ov["field"] == "Quantity":
                qty_ov[int(ov["row_idx"])] = ov["new_value"]
        accepted = 0
        open_count: List[int] = []
        for i, r in df.fillna("").iterrows():
            flag_val = ov_map.get(int(i), str(r.get("NeedsReview", "false")))  # type: ignore[arg-type]
            needs_review = str(flag_val).lower() in {"true", "1", "yes"}
            if "Quantity" in df.columns and not str(qty_ov.get(int(i), r.get("Quantity", ""))).strip():  # type: ignore[arg-type]
                # No count on the row (e.g. a withheld circular-cage ring row):
                # a bulk accept cannot confirm a quantity nobody has given. It
                # stays flagged until a reviewer enters the count on that row.
                open_count.append(int(i))  # type: ignore[arg-type]
                continue
            if not reviewed_only or needs_review:
                store.upsert_override(
                    job_id=job_id,
                    row_idx=int(i),  # type: ignore[arg-type]
                    field="NeedsReview",
                    old_value=str(r.get("NeedsReview", "")),
                    new_value="false",
                    feed_to_gold=False,
                )
                accepted += 1
        out: Dict[str, Any] = {"ok": True, "accepted": accepted}
        if open_count:
            out["skipped_open_quantity"] = open_count    # row indexes left flagged
        return out

    # ── 12b. Customer-feedback review (weekly triage) ────────────────────────
    # The bank the team reviews each week: every customer row edit plus each
    # job's overall sentiment. Triage each edit (gold / bug / dismissed), then
    # rebuild the retrieval corpus — only gold-triaged edits teach.

    @app.get("/api/v1/feedback/corrections")
    def list_feedback_corrections(only_gold: bool = False) -> Dict[str, Any]:
        corrections = store.list_feedback_corrections(only_gold=only_gold)
        job_feedback = store.list_job_feedback()
        return {
            "total": len(corrections),
            "corrections": corrections,
            "job_feedback": job_feedback,
        }

    @app.post("/api/v1/feedback/corrections/triage")
    def triage_feedback_corrections(payload: TriageIn) -> Dict[str, Any]:
        if payload.status not in TRIAGE_STATUSES:
            raise HTTPException(
                status_code=422,
                detail=f"status must be one of {sorted(TRIAGE_STATUSES)}",
            )
        updated = 0
        for item in payload.items:
            updated += store.set_triage_status(
                item.job_id, item.row_idx, item.field, payload.status
            )
        return {"ok": True, "updated": updated, "status": payload.status}

    # ── Plan workspace: markups (the PDF itself is never modified) ───────────
    @app.get("/api/v1/jobs/{job_id}/markups")
    def list_markups(job_id: str, page: Optional[int] = None) -> Dict[str, Any]:
        if not store.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        return {"job_id": job_id, "markups": store.list_markups(job_id, page)}

    @app.put("/api/v1/jobs/{job_id}/markups/{markup_id}")
    def put_markup(job_id: str, markup_id: str, payload: MarkupIn) -> Dict[str, Any]:
        """Create or edit one markup (same call for both, so the client can
        drag-edit without tracking whether the row exists yet)."""
        if not store.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        if payload.source not in MARKUP_SOURCES:
            raise HTTPException(status_code=400, detail=f"Unknown source {payload.source!r}")
        if payload.page < 1:
            raise HTTPException(status_code=400, detail="page must be >= 1")
        if not payload.type.strip():
            raise HTTPException(status_code=400, detail="type is required")
        return store.upsert_markup(
            job_id, markup_id, payload.page, payload.type.strip(),
            payload.geometry, payload.source, payload.metadata,
        )

    @app.delete("/api/v1/jobs/{job_id}/markups/{markup_id}")
    def delete_markup(job_id: str, markup_id: str) -> Dict[str, Any]:
        if not store.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        return {"ok": store.delete_markup(job_id, markup_id), "id": markup_id}

    @app.delete("/api/v1/jobs/{job_id}/markups")
    def clear_markups(job_id: str, page: Optional[int] = None) -> Dict[str, Any]:
        """Clear a page's markups (or the whole job when page is omitted)."""
        if not store.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        return {"ok": True, "deleted": store.clear_markups(job_id, page)}

    # ── Plan workspace: per-page scale calibration ───────────────────────────
    @app.get("/api/v1/jobs/{job_id}/calibration")
    def get_calibration(job_id: str) -> Dict[str, Any]:
        if not store.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        return {"job_id": job_id, "pages": store.get_calibrations(job_id)}

    @app.put("/api/v1/jobs/{job_id}/calibration/{page}")
    def set_calibration(job_id: str, page: int, payload: CalibrationIn) -> Dict[str, Any]:
        if not store.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        if payload.inches_per_page_px <= 0 or payload.ref_page_px <= 0 or payload.ref_inches <= 0:
            raise HTTPException(status_code=400, detail="calibration values must be positive")
        if payload.source not in SCALE_SOURCES:
            raise HTTPException(status_code=400, detail=f"Unknown scale source {payload.source!r}")
        if payload.scale_factor is not None and payload.scale_factor <= 0:
            raise HTTPException(status_code=400, detail="scale_factor must be positive")
        applied = store.set_calibration(
            job_id, page, payload.inches_per_page_px,
            payload.ref_page_px, payload.ref_inches,
            source=payload.source, label=payload.label,
            scale_factor=payload.scale_factor, confidence=payload.confidence,
        )
        # Not an error: a suggested scale politely declines to overwrite a
        # scale a human already confirmed. The caller is told so it can say so.
        return {
            "ok": applied, "page": page,
            "skipped_reason": None if applied else "a confirmed scale is already set",
            "scale": store.get_calibrations(job_id).get(page),
        }

    @app.delete("/api/v1/jobs/{job_id}/calibration/{page}")
    def clear_calibration(job_id: str, page: int) -> Dict[str, Any]:
        if not store.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        return {"ok": store.clear_calibration(job_id, page), "page": page}

    @app.put("/api/v1/jobs/{job_id}/feedback")
    def set_job_feedback(job_id: str, payload: JobFeedbackIn) -> Dict[str, Any]:
        """Record the customer's overall read on a barlist (the "didn't feel
        good about this one" signal), independent of per-row edits."""
        if not store.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        store.set_job_feedback(job_id, payload.low_confidence, payload.comment)
        return {"ok": True, "job_id": job_id, **(store.get_job_feedback(job_id) or {})}

    @app.get("/api/v1/jobs/{job_id}/feedback")
    def get_job_feedback(job_id: str) -> Dict[str, Any]:
        if not store.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        fb = store.get_job_feedback(job_id)
        return fb or {"job_id": job_id, "low_confidence": False, "comment": None}

    @app.post("/api/v1/feedback/corpus/rebuild")
    def rebuild_feedback_corpus() -> Dict[str, Any]:
        """Rebuild the structure-archetype retrieval corpus from this store's
        gold-triaged edits (plus gold CSVs if VISTA_GOLD_DIR is set). Writes
        where the takeoff strategy reads: VISTA_MEMORY_CORPUS_PATH or the
        default out/retrieval path."""
        from .retrieval_memory import (
            DEFAULT_CORPUS_PATH,
            build_structure_archetype_corpus,
            write_structure_archetype_corpus,
        )

        gold_dir_env = os.getenv("VISTA_GOLD_DIR", "").strip()
        corpus_env = os.getenv("VISTA_MEMORY_CORPUS_PATH", "").strip()
        corpus_path = Path(corpus_env) if corpus_env else DEFAULT_CORPUS_PATH
        entries = build_structure_archetype_corpus(
            db_path=store.db_path,
            gold_dir=Path(gold_dir_env) if gold_dir_env else None,
        )
        write_structure_archetype_corpus(entries, corpus_path)
        return {"ok": True, "entries": len(entries), "corpus_path": str(corpus_path)}

    # ── 12c. Bug list (engine issues from 'bug'-triaged edits) ────────────────
    # Edits triaged 'bug' in the weekly review become engine issues to fix. The
    # list tracks open/resolved so the team can work them down.

    @app.get("/api/v1/bugs")
    def list_bugs(status: Optional[str] = Query(None)) -> Dict[str, Any]:
        if status is not None and status not in BUG_STATUSES:
            raise HTTPException(
                status_code=422, detail=f"status must be one of {sorted(BUG_STATUSES)}"
            )
        bugs = store.list_bugs(status=status)
        return {"total": len(bugs), "open": store.count_open_bugs(), "bugs": bugs}

    @app.post("/api/v1/bugs/status")
    def set_bug_status(payload: BugStatusIn) -> Dict[str, Any]:
        if payload.status not in BUG_STATUSES:
            raise HTTPException(
                status_code=422, detail=f"status must be one of {sorted(BUG_STATUSES)}"
            )
        updated = 0
        for item in payload.items:
            store.set_bug_status(
                item.job_id, item.row_idx, item.field, payload.status, payload.resolution
            )
            updated += 1
        return {"ok": True, "updated": updated, "status": payload.status}

    # ── 14. Excel export ─────────────────────────────────────────────────────
    @app.get("/api/v1/jobs/{job_id}/export/xlsx")
    def export_xlsx(job_id: str) -> StreamingResponse:
        """Export barlist + summary as a formatted Excel workbook."""
        try:
            import openpyxl
            from openpyxl.styles import Alignment, Font, PatternFill
        except ImportError:
            raise HTTPException(
                status_code=500,
                detail="openpyxl not installed. Run: pip install openpyxl"
            )
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        try:
            df = _load_barlist(row)
        except FileNotFoundError:
            raise _barlist_missing(row)

        # Apply overrides, except stale derived values of a withheld row (judged
        # on the pipeline's own row, before any override is merged).
        overrides = store.get_overrides(job_id)
        from .derived_recalc import geometry_edited, with_geometry_edit_token, withheld_override_fields
        row_ovs: Dict[Any, Dict[str, Any]] = {}
        for ov in overrides:
            row_ovs.setdefault(ov["row_idx"], {})[ov["field"]] = ov["new_value"]
        masked = {i: withheld_override_fields(r, row_ovs.get(i)) for i, r in df.fillna("").iterrows()}
        edited = [i for i, r in df.fillna("").iterrows() if geometry_edited(r.to_dict(), row_ovs.get(i))]
        for ov in overrides:
            ridx, field, new_val = ov["row_idx"], ov["field"], ov["new_value"]
            if field in df.columns and ridx < len(df) and field not in masked.get(ridx, ()):
                df.at[ridx, field] = new_val
        if edited:
            if "NeedsReviewReason" not in df.columns:
                df["NeedsReviewReason"] = ""
            df["NeedsReviewReason"] = df["NeedsReviewReason"].astype(object)
            for i in edited:
                df.at[i, "NeedsReviewReason"] = with_geometry_edit_token(df.at[i, "NeedsReviewReason"])
        from .derived_recalc import ESTIMATE_LABEL, fabrication_restricted
        restricted = [fabrication_restricted(r) for _, r in df.fillna("").iterrows()]
        _blank_restricted_cut_lengths(df, restricted)

        wb = openpyxl.Workbook()

        df["Fabrication"] = [ESTIMATE_LABEL if x else "" for x in restricted]

        # ── Sheet 1: Barlist ──────────────────────────────────────────────
        ws = wb.active
        ws.title = "Barlist"
        header_fill = PatternFill(start_color="000000", end_color="000000", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True, size=9)
        for ci, col in enumerate(df.columns, 1):
            cell = ws.cell(row=1, column=ci, value=col)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")
        for ri, r in enumerate(df.itertuples(index=False), 2):
            for ci, val in enumerate(r, 1):
                ws.cell(row=ri, column=ci, value=val)
        # Auto-width (capped at 40)
        for col in ws.columns:
            max_len = max((len(str(c.value or "")) for c in col), default=8)
            ws.column_dimensions[col[0].column_letter].width = min(max_len + 2, 40)
        ws.freeze_panes = "A2"

        # ── Sheet 2: Vista Steel format ───────────────────────────────────
        # NeedsReview / NeedsReviewReason are appended (never reordered) so the
        # shop-format sheet cannot present a row the engine or a reviewer flagged
        # as fabrication-ready. Overrides above are already applied, so a row a
        # human accepted shows NeedsReview False here.
        vista_cols = ["BarMark", "Quantity", "BarSize", "BendType", "DimA", "DimB", "DimG",
                      "EstCutLength", "FabCutLength", "Spacing", "Location", "StructureLabel",
                      "NeedsReview", "NeedsReviewReason", "Fabrication"]
        ws2 = wb.create_sheet(title="Vista Steel")
        for ci, col in enumerate(vista_cols, 1):
            cell = ws2.cell(row=1, column=ci, value=col)
            cell.fill = header_fill
            cell.font = header_font
        for ri, r in enumerate(df.fillna("").itertuples(index=False), 2):
            row_dict = df.fillna("").iloc[ri - 2].to_dict()
            for ci, col in enumerate(vista_cols, 1):
                ws2.cell(row=ri, column=ci, value=row_dict.get(col, ""))
        ws2.freeze_panes = "A2"

        # ── Sheet 3: Summary ──────────────────────────────────────────────
        ws3 = wb.create_sheet(title="Summary")
        metrics = store.get_metrics(job_id) or {}
        summary_rows = [
            ("Job ID", job_id),
            ("Filename", row.get("filename", "")),
            ("Status", row.get("status", "")),
            ("Model", row.get("model", "")),
            ("OCR", str(row.get("ocr", False))),
            ("Created", row.get("created_at", "")),
            ("Processing Time (s)", metrics.get("processing_seconds", "")),
            ("Total Bars", len(df)),
            ("Structures", df.get("StructureLabel", pd.Series()).nunique() if "StructureLabel" in df.columns else ""),
            ("Needs Review", int((df.get("NeedsReview", pd.Series()).astype(str).str.lower().isin({"true","1","yes"})).sum()) if "NeedsReview" in df.columns else ""),
        ]
        for ri, (k, v) in enumerate(summary_rows, 1):
            ws3.cell(row=ri, column=1, value=k).font = Font(bold=True)
            ws3.cell(row=ri, column=2, value=v)

        # ── Sheet 4: Changes — every value that differs from the generated barlist ──
        # The Barlist sheet shows the job as it will be built; this sheet keeps
        # what the drawing/engine produced, so a revised 48in vertical never
        # hides the 66in the drawing specifies.
        changes = [ov for ov in overrides if ov["field"] != "NeedsReview"]
        if changes:
            ws4 = wb.create_sheet(title="Changes")
            kinds = {"revision": "customer revision", "user": "correction"}
            heads = ("Row", "BarMark", "Field", "Generated value", "Value used", "Kind", "Note", "When")
            for ci, h in enumerate(heads, 1):
                c = ws4.cell(row=1, column=ci, value=h)
                c.fill = header_fill
                c.font = header_font
            for ri, ov in enumerate(changes, 2):
                ridx = int(ov["row_idx"])
                mark = str(df.at[ridx, "BarMark"]) if "BarMark" in df.columns and ridx < len(df) else ""
                by = str(ov.get("override_by") or "user")
                kind = kinds.get(by, by)
                if (ov.get("note") or "").startswith(("derived from", "recalculated from")):
                    kind += " (derived)"
                for ci, v in enumerate((ridx + 1, mark, ov["field"], ov.get("old_value") or "",
                                        ov.get("new_value") or "", kind, ov.get("note") or "",
                                        ov.get("created_at") or ""), 1):
                    ws4.cell(row=ri, column=ci, value=v)

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        safe_stem = Path(row.get("filename", "barlist")).stem.replace(" ", "_")
        filename = f"{safe_stem}_barlist.xlsx"
        return StreamingResponse(
            buf,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # ── 15. PDF barlist export ────────────────────────────────────────────────
    @app.get("/api/v1/jobs/{job_id}/export/pdf")
    def export_pdf(job_id: str) -> StreamingResponse:
        """Export barlist as a print-ready PDF table."""
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        try:
            df = _load_barlist(row)
        except FileNotFoundError:
            raise _barlist_missing(row)
        try:
            from fpdf import FPDF  # type: ignore[import]
        except ImportError:
            raise HTTPException(
                status_code=500,
                detail="fpdf2 not installed. Run: pip install fpdf2"
            )

        # Apply overrides, except stale derived values of a withheld row (judged
        # on the pipeline's own row, before any override is merged).
        overrides = store.get_overrides(job_id)
        from .derived_recalc import geometry_edited, with_geometry_edit_token, withheld_override_fields
        row_ovs: Dict[Any, Dict[str, Any]] = {}
        for ov in overrides:
            row_ovs.setdefault(ov["row_idx"], {})[ov["field"]] = ov["new_value"]
        masked = {i: withheld_override_fields(r, row_ovs.get(i)) for i, r in df.fillna("").iterrows()}
        edited = [i for i, r in df.fillna("").iterrows() if geometry_edited(r.to_dict(), row_ovs.get(i))]
        for ov in overrides:
            ridx, field, new_val = ov["row_idx"], ov["field"], ov["new_value"]
            if field in df.columns and ridx < len(df) and field not in masked.get(ridx, ()):
                df.at[ridx, field] = new_val
        if edited:
            if "NeedsReviewReason" not in df.columns:
                df["NeedsReviewReason"] = ""
            df["NeedsReviewReason"] = df["NeedsReviewReason"].astype(object)
            for i in edited:
                df.at[i, "NeedsReviewReason"] = with_geometry_edit_token(df.at[i, "NeedsReviewReason"])
        from .derived_recalc import ESTIMATE_LABEL, fabrication_restricted
        restricted = [fabrication_restricted(r) for _, r in df.fillna("").iterrows()]
        _blank_restricted_cut_lengths(df, restricted)

        # Columns to include (subset — wide tables would overflow landscape)
        # CutLengthFinal: a withheld cut length prints blank, never a guess.
        # (This list once named "EstCutLength", a column the barlist does not
        # have, so the PDF showed no cut length at all.)
        # Estimate: only for a restricted row, printed "EST <len>" under a header
        # that says NOT FOR FAB. Never in the Cut length column.
        df["Estimate"] = [f"EST {e}" if x and str(e or "").strip() else ""
                          for x, e in zip(restricted, df.get("EstimatedCutLength", pd.Series([""] * len(df))).fillna(""))]
        _PDF_COLS = [
            "BarMark", "Quantity", "BarSize", "BendType",
            "DimA", "DimB", "CutLengthFinal", "Estimate", "Spacing",
            "Location", "StructureLabel", "NeedsReview",
        ]
        _PDF_HEAD = {"CutLengthFinal": "Cut length", "Estimate": "Estimate-NOT FOR FAB"}
        pdf_cols = [c for c in _PDF_COLS if c in df.columns]
        display_df = df[pdf_cols].fillna("")

        pdf = FPDF(orientation="L", unit="mm", format="A3")
        pdf.set_auto_page_break(auto=True, margin=12)
        pdf.add_page()

        # ── Title block ────────────────────────────────────────────────────
        pdf.set_font("Helvetica", "B", 14)
        pdf.cell(0, 8, "Cnstruct - Rebar Barlist", ln=True, align="C")
        pdf.set_font("Helvetica", "", 9)
        pdf.cell(0, 5, _pdf_text(f"Job: {job_id}   File: {row.get('filename', '')}   "
                                 f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"),
                 ln=True, align="C")
        if any(restricted):
            pdf.set_font("Helvetica", "B", 10)
            pdf.set_text_color(180, 0, 0)
            pdf.cell(0, 6, _pdf_text(f"{sum(restricted)} row(s) carry an {ESTIMATE_LABEL} length. "
                                     f"Their cut length is withheld; do not cut from the estimate."),
                     ln=True, align="C")
            pdf.set_text_color(0, 0, 0)
        pdf.ln(3)

        # ── Column widths — distribute page width proportionally ──────────
        page_w = pdf.w - 2 * pdf.l_margin
        _MIN_COL_W = {"BarMark": 18, "Quantity": 16, "BarSize": 16,
                      "BendType": 20, "DimA": 14, "DimB": 14,
                      "CutLengthFinal": 22, "Estimate": 26, "Spacing": 18,
                      "Location": 40, "StructureLabel": 40, "NeedsReview": 18}
        raw_widths = [_MIN_COL_W.get(c, 24) for c in pdf_cols]
        total_raw = sum(raw_widths)
        col_widths = [w * page_w / total_raw for w in raw_widths]

        # ── Header row ─────────────────────────────────────────────────────
        pdf.set_font("Helvetica", "B", 8)
        pdf.set_fill_color(30, 30, 30)
        pdf.set_text_color(255, 255, 255)
        for col, cw in zip(pdf_cols, col_widths):
            pdf.cell(cw, 6, _PDF_HEAD.get(col, col), border=1, fill=True, align="C")
        pdf.ln()
        pdf.set_text_color(0, 0, 0)
        pdf.set_font("Helvetica", "", 7)

        # ── Data rows ──────────────────────────────────────────────────────
        row_fill = False
        for _, r in display_df.iterrows():
            if row_fill:
                pdf.set_fill_color(240, 240, 240)
            else:
                pdf.set_fill_color(255, 255, 255)
            needs_review = str(r.get("NeedsReview", "")).lower() in {"true", "1", "yes"}
            for col, cw in zip(pdf_cols, col_widths):
                val = str(r[col]) if col in r.index else ""
                # Highlight review rows in light amber
                if needs_review:
                    pdf.set_fill_color(255, 240, 200)
                pdf.cell(cw, 5, _pdf_text(val[:30]), border=1, fill=True, align="C")
                if needs_review:
                    pdf.set_fill_color(255, 255, 255) if not row_fill else pdf.set_fill_color(240, 240, 240)
            pdf.ln()
            row_fill = not row_fill

        # ── Summary footer ─────────────────────────────────────────────────
        pdf.ln(3)
        pdf.set_font("Helvetica", "I", 8)
        needs_rev_count = int(
            (display_df.get("NeedsReview", pd.Series()).astype(str)
             .str.lower().isin({"true", "1", "yes"})).sum()
        ) if "NeedsReview" in display_df.columns else 0
        pdf.cell(0, 5, f"Total bars: {len(display_df)}   Needs review: {needs_rev_count}", ln=True)

        # ── Review items: WHY each flagged row is not cut-ready ─────────────
        # The table only says True/False; the reasons are the provenance (e.g.
        # markup_not_drawing_evidence: the row rests on handwriting).
        if (needs_rev_count or any(restricted)) and "NeedsReviewReason" in df.columns:
            pdf.ln(2)
            pdf.set_font("Helvetica", "B", 9)
            pdf.cell(0, 6, "Review items (not fabrication-ready until resolved)", ln=True)
            pdf.set_font("Helvetica", "", 7)
            flagged = df.fillna("")
            for n, (_, r) in enumerate(flagged.iterrows(), 1):      # n = the row number on screen
                # A restricted row is listed even after Accept flagged cleared NeedsReview.
                if not restricted[n - 1] and str(r.get("NeedsReview", "")).lower() not in {"true", "1", "yes"}:
                    continue
                head = f"Row {n}  {r.get('BarMark', '')}  {r.get('Quantity', '')} {r.get('BarSize', '')}"
                if restricted[n - 1]:
                    head = f"NOT FOR FABRICATION  {head}"
                where = str(r.get("Location", "") or "")
                why = str(r.get("NeedsReviewReason", "") or "").strip() or "(no reason recorded)"
                # fpdf2 leaves the cursor at the right edge after multi_cell by default.
                pdf.multi_cell(0, 4, _pdf_text(f"{head}  {where}: {why}"), new_x="LMARGIN", new_y="NEXT")

        buf = io.BytesIO(pdf.output())
        buf.seek(0)
        safe_stem = Path(row.get("filename", "barlist")).stem.replace(" ", "_")
        filename = f"{safe_stem}_barlist.pdf"
        return StreamingResponse(
            buf,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # ── 16. System metrics dashboard ─────────────────────────────────────────
    @app.get("/api/v1/admin/metrics")
    def admin_metrics() -> Dict[str, Any]:
        agg = store.get_aggregate_metrics()
        hb = store.get_heartbeat()
        return {
            "aggregate": agg,
            "worker_heartbeat": hb,
            "queue_depth_local": get_local_queue_depth(),
        }

    # ── 17. Front Desk (internal order intake; off unless enabled) ───────────
    # Admin-only via the /api/v1/admin prefix; see src/frontdesk/api.py.
    if os.getenv("CNSTRUCT_FRONTDESK_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}:
        from .frontdesk import scheduled_backup as _fd_backup
        from .frontdesk.api import build_router, default_db_path
        from .frontdesk.workflow import FrontDeskStore
        from .frontdesk import gmail_ingest as _fd_gmail
        from .frontdesk.pro_takeoff import ProJobs as _FdProJobs
        _fd_store = FrontDeskStore(default_db_path(db_path))

        async def _fd_pro_create(principal, request, filename, data):
            # PRO's own upload path, render only: never a paid model call.
            return await _create_pdf_job(principal, request, filename, data, model=None, ocr=False,
                                         pages="", extract=False, owner_source="frontdesk")

        def _fd_pro_get(job_id):
            row = store.get_job(job_id)
            return None if not row else {**_job_to_out(row).model_dump(), "pdf_path": row.get("pdf_path")}

        # AI page reader for RFQ attachments (model calls through PRO's Claude
        # client, in a background thread, inside a daily dollar cap). Off by
        # default: "manual" = a signed-in person starts a read per draft;
        # "auto" = each new draft the Gmail poller creates is also queued.
        _fd_ai = (os.getenv("CNSTRUCT_FRONTDESK_AI_READ") or "").strip().lower()
        _fd_reader = None
        if _fd_ai in ("manual", "auto"):
            from .frontdesk.attachment_reader import pro_page_call as _fd_reader
            from .frontdesk import read_jobs as _fd_read_jobs
            _fd_read_jobs.start_worker(_fd_store, _fd_reader)
        app.include_router(build_router(_fd_store, _FdProJobs(create=_fd_pro_create, get=_fd_pro_get),
                                        page_reader=_fd_reader, ai_model=DEFAULT_PRO_MODEL))
        # Daily verified owner-only backup of frontdesk.db (counts-only logs,
        # never deletes). Exists only while Front Desk is enabled.
        _fd_backup.start(default_db_path(db_path))
        # Read-only Gmail ingestion of ONE authorized inbox into review drafts.
        # Off unless CNSTRUCT_FRONTDESK_GMAIL_ENABLED and its settings are set.
        _fd_gmail.start(_fd_store, auto_read=_fd_ai == "auto")

    return app


def run_api_server(
    host: str = "127.0.0.1",
    port: int = 8081,
    out_root: Path = Path("out/cnstruct_jobs"),
    db_path: Path = Path("out/cnstruct/cnstruct.db"),
    redis_url: str = "redis://127.0.0.1:6379/0",
    queue_name: str = "cnstruct",
) -> None:
    import uvicorn

    if os.getenv("CNSTRUCT_PRO_MAINTENANCE", "").strip().lower() in {"1", "true", "yes", "on"}:
        app = create_maintenance_app(Path(db_path))
    else:
        app = create_app(
            out_root=out_root,
            db_path=db_path,
            redis_url=redis_url,
            queue_name=queue_name,
        )
    uvicorn.run(app, host=host, port=int(port))


def create_maintenance_app(db_path: Path) -> FastAPI:
    """Maintenance mode (CNSTRUCT_PRO_MAINTENANCE=1), used to restore the database.

    Unlike CNSTRUCT_PRO_LOCKDOWN (which only refuses HTTP while the in-process
    extraction threads keep writing), this process never opens the database,
    starts no worker or background thread, and serves no data: health answers
    200 with mode "maintenance" (so the platform keeps the machine up) and
    every other path answers 503. It leaves a marker next to the database that
    `python -m src.ops_backup restore` requires before it replaces the file.
    """
    from . import ops_backup

    db_path = Path(db_path)
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _lifespan(_app):
        if db_path.parent.is_dir():
            ops_backup.write_maintenance_marker(db_path)
        try:
            yield
        finally:
            ops_backup.clear_maintenance_marker(db_path)

    mapp = FastAPI(title="CNSTRUCT PRO (maintenance)", docs_url=None, redoc_url=None,
                   openapi_url=None, lifespan=_lifespan)

    @mapp.get("/api/v1/health")
    def _health() -> Dict[str, Any]:
        return {"ok": False, "name": "Cnstruct", "mode": "maintenance", "worker_ok": False}

    @mapp.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    def _down(path: str) -> JSONResponse:
        return JSONResponse({"detail": "CNSTRUCT PRO is down for maintenance."}, status_code=503)

    return mapp
