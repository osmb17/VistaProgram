"""Front Desk HTTP routes, mounted under ``/api/v1/admin/frontdesk``.

Authorization is layered:
1. The app-wide PRO authorizer (src/pro_auth.py) treats every
   ``/api/v1/admin/*`` route as admin-only (server-side allowlist), so a
   non-staff user never reaches these handlers.
2. Inside, Front Desk roles come from server env only:
   ``CNSTRUCT_FRONTDESK_APPROVER_IDS`` (approve / reject / ready) and
   ``CNSTRUCT_FRONTDESK_EDITOR_IDS`` (intake / edit). Approvers can also edit.
   Service-key callers may intake/edit but can never approve. In local dev
   (no Clerk), the implicit dev principal gets both roles.
There is no route that submits an order anywhere.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi import Path as PathParam
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .. import pro_auth
from .marked_copies import MarkedCopyStore
from .pro_takeoff import ProJobs, send_to_pro, with_pro_status
from .workflow import (ROLE_APPROVER, ROLE_EDITOR, Actor, FrontDeskError,
                       FrontDeskStore)

PREFIX = "/api/v1/admin/frontdesk"

# Marked-copy numbers in paths and queries are bounded: SQLite cannot bind an int
# above 2**63-1, so an unbounded number would end as a 500 instead of a 422.
_MAX_NUMBER = 2**31 - 1
_PathNumber = Annotated[int, PathParam(ge=0, le=_MAX_NUMBER)]
_QueryNumber = Annotated[int, Query(ge=0, le=_MAX_NUMBER)]
_OptionalQueryNumber = Annotated[Optional[int], Query(ge=0, le=_MAX_NUMBER)]
# A stored copy or version number (storage numbering starts at 1).
_OptionalStoredNumber = Annotated[Optional[int], Query(ge=1, le=_MAX_NUMBER)]


def _ids(name: str) -> set:
    return {v.strip() for v in os.getenv(name, "").split(",") if v.strip()}


_SYSTEM_LABELS = {"local-dev": "Local dev", "service": "Service", "gmail-ingest": "Gmail intake"}


def actor_label(user_id: Optional[str]) -> str:
    """What the screen shows for an audit actor. The real id stays in the
    audit database; the screen never needs it (owner-only pilot: the single
    approver who is also the PRO admin is "Owner")."""
    uid = (user_id or "").strip()
    if uid in _SYSTEM_LABELS:
        return _SYSTEM_LABELS[uid]
    approvers = _ids("CNSTRUCT_FRONTDESK_APPROVER_IDS")
    if uid and uid in approvers and uid in _ids("CNSTRUCT_ADMIN_IDS"):
        return "Owner"
    if uid and uid in approvers:
        return "Approver"
    if uid and uid in _ids("CNSTRUCT_FRONTDESK_EDITOR_IDS"):
        return "Editor"
    return "Staff user"


def actor_for(request: Request) -> Actor:
    p = pro_auth.require_user_principal(request)
    if p.kind == "dev":
        return Actor("local-dev", frozenset({ROLE_EDITOR, ROLE_APPROVER}), is_human=True)
    if p.kind == "service":
        return Actor("service", frozenset({ROLE_EDITOR}), is_human=False)
    uid = p.user_id or ""
    roles = set()
    if uid in _ids("CNSTRUCT_FRONTDESK_APPROVER_IDS"):
        roles |= {ROLE_APPROVER, ROLE_EDITOR}
    if uid in _ids("CNSTRUCT_FRONTDESK_EDITOR_IDS"):
        roles.add(ROLE_EDITOR)
    if not roles:
        raise HTTPException(status_code=403, detail="Front Desk access is not enabled for this account.")
    return Actor(uid, frozenset(roles), is_human=True)


class IntakeIn(BaseModel):
    source_kind: str
    source_ref: Optional[str] = Field(default=None, max_length=200)
    text: Optional[str] = None
    form: Optional[Dict[str, Any]] = None


class EditIn(BaseModel):
    expected_version: int
    changes: Dict[str, Any]
    reason: Optional[str] = Field(default=None, max_length=1000)


class SourceIn(BaseModel):
    channel: str = Field(max_length=20)
    content_kind: str = Field(max_length=20)
    body: str = ""
    summary_by: Optional[str] = Field(default=None, max_length=200)
    occurred_at: Optional[str] = Field(default=None, max_length=100)
    participants: Optional[str] = Field(default=None, max_length=500)
    subject: Optional[str] = Field(default=None, max_length=300)


class AiReadIn(BaseModel):
    confirmed: bool = False
    force: bool = False
    pages: Optional[Dict[str, List[int]]] = None


class ApproveIn(BaseModel):
    expected_version: int
    acknowledged: List[str] = Field(default_factory=list)
    note: Optional[str] = Field(default=None, max_length=1000)


class RejectIn(BaseModel):
    expected_version: int
    reason: str = Field(max_length=1000)


class VersionIn(BaseModel):
    expected_version: int


def build_router(store: FrontDeskStore, pro: Optional["ProJobs"] = None,
                 page_reader=None, ai_model: Optional[str] = None,
                 marked: Optional[MarkedCopyStore] = None) -> APIRouter:
    """``pro`` connects Send to PRO Takeoff to PRO's upload path; without it
    (tests, tools) those routes answer 503. The marked-copy routes exist only
    when ``marked`` is given (CNSTRUCT_FRONTDESK_MARKUP_ENABLED)."""
    r = APIRouter(prefix=PREFIX)

    def call(fn, *a, **k):
        try:
            return fn(*a, **k)
        except FrontDeskError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None

    @r.post("/orders")
    def intake(body: IntakeIn, request: Request):
        return call(store.intake, actor_for(request), body.source_kind, text=body.text,
                    form=body.form, source_ref=body.source_ref)

    @r.post("/orders/email")
    async def intake_email(request: Request, file: UploadFile = File(...)):
        """A raw .eml file (an email saved from the mail client)."""
        actor = actor_for(request)
        from .email_intake import MAX_EML_BYTES
        raw = await file.read(MAX_EML_BYTES + 1)
        return call(store.intake_email, actor, raw)

    @r.get("/orders/{order_id}/attachments/{index}")
    def get_attachment(order_id: str, index: int, request: Request):
        actor_for(request)
        a = call(store.attachment, order_id, index)
        name = (a["filename"] or f"attachment-{index}").replace('"', "")
        # always a download: never rendered inline in the admin's browser
        return Response(content=a["data"], media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{name}"',
                                 "X-Content-Type-Options": "nosniff"})

    @r.get("/orders")
    def list_orders(request: Request, status: Optional[str] = None):
        actor_for(request)
        return {"orders": store.list(status)}

    @r.get("/orders/{order_id}")
    def get_order(order_id: str, request: Request):
        actor_for(request)
        return call(store.get, order_id)

    @r.patch("/orders/{order_id}")
    def edit(order_id: str, body: EditIn, request: Request):
        return call(store.edit, actor_for(request), order_id, body.expected_version,
                    body.changes, body.reason)

    @r.post("/orders/{order_id}/approve")
    def approve(order_id: str, body: ApproveIn, request: Request):
        return call(store.approve, actor_for(request), order_id, body.expected_version,
                    body.acknowledged, body.note)

    @r.post("/orders/{order_id}/reject")
    def reject(order_id: str, body: RejectIn, request: Request):
        return call(store.reject, actor_for(request), order_id, body.expected_version, body.reason)

    @r.get("/orders/{order_id}/audit")
    def audit(order_id: str, request: Request):
        actor_for(request)
        return {"events": [{**e, "actor_label": actor_label(e.get("actor"))}
                           for e in call(store.audit, order_id)]}

    # ── Source & Communication History ──────────────────────────────────
    @r.get("/orders/{order_id}/sources")
    def sources(order_id: str, request: Request):
        actor_for(request)
        return {"sources": [{**s, "added_by_label": actor_label(s.get("added_by"))}
                            for s in call(store.sources, order_id)]}

    @r.post("/orders/{order_id}/sources")
    def add_source(order_id: str, body: SourceIn, request: Request):
        """A pasted call transcript, text message, email text or note, as given."""
        return call(store.add_source, actor_for(request), order_id, channel=body.channel,
                    content_kind=body.content_kind, body=body.body, summary_by=body.summary_by,
                    occurred_at=body.occurred_at, participants=body.participants, subject=body.subject)

    @r.post("/orders/{order_id}/sources/file")
    async def add_source_file(order_id: str, request: Request, file: UploadFile = File(...),
                              channel: str = Form("document"), content_kind: str = Form("verbatim"),
                              body: str = Form(""), summary_by: Optional[str] = Form(None),
                              occurred_at: Optional[str] = Form(None),
                              participants: Optional[str] = Form(None), subject: Optional[str] = Form(None)):
        """A further .eml (parsed: text + attachments) or any file such as an
        RFQ document or drawing (kept byte-for-byte, always downloaded)."""
        actor = actor_for(request)
        from .email_intake import MAX_ATTACHMENT_BYTES, MAX_EML_BYTES
        name = (file.filename or "").lower()
        if channel == "email" and (name.endswith(".eml") or file.content_type == "message/rfc822"):
            raw = await file.read(MAX_EML_BYTES + 1)
            return call(store.add_source_eml, actor, order_id, raw)
        data = await file.read(MAX_ATTACHMENT_BYTES + 1)
        return call(store.add_source, actor, order_id, channel=channel, content_kind=content_kind,
                    body=body, summary_by=summary_by, occurred_at=occurred_at,
                    participants=participants, subject=subject,
                    files=[(file.filename, file.content_type or "application/octet-stream", data)])

    # ── Send to PRO Takeoff ─────────────────────────────────────────────
    def _link_view(link: Dict[str, Any]) -> Dict[str, Any]:
        return {**with_pro_status(link, pro), "requested_by_label": actor_label(link.get("requested_by"))}

    @r.get("/orders/{order_id}/pro-takeoffs")
    def pro_takeoffs(order_id: str, request: Request):
        """Each attachment sent to PRO, its PRO job and that job's live status."""
        actor_for(request)
        return {"links": [_link_view(x) for x in call(store.pro_links, order_id)]}

    @r.post("/orders/{order_id}/attachments/{index}/pro-takeoff")
    async def pro_takeoff(order_id: str, index: _PathNumber, request: Request,
                          copy: _OptionalStoredNumber = None, version: _OptionalStoredNumber = None):
        """Upload this original PDF into a new PRO job (extract=false: sheets
        only, no model call) and link it once its SHA-256 matches. A repeat
        returns the existing link.

        ``copy`` and ``version`` (both or neither; storage numbers, as the
        marked-copies summary lists them) send that stored marked-copy version
        instead, with its own link. Without the Markup switch that is 404."""
        actor = actor_for(request)
        if (copy is None) != (version is None):
            raise HTTPException(status_code=400, detail=(
                "Give both copy and version to send a marked copy, or neither to send the original."))
        if pro is None:
            raise HTTPException(status_code=503, detail="PRO Takeoff is not connected on this server.")
        principal = pro_auth.require_user_principal(request)
        source = None if copy is None or version is None else (copy, version)
        try:
            res = await send_to_pro(store, pro, actor, principal, request, order_id, index,
                                    marked=marked, source=source)
        except FrontDeskError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None
        return {"link": _link_view(res["link"]), "existing": res["existing"]}

    def _selection(pages: Optional[Dict[str, List[int]]]) -> Optional[Dict[int, List[int]]]:
        if not pages:
            return None
        try:
            sel = {int(k): [int(x) for x in v] for k, v in pages.items() if v}
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="pages must map an attachment number to page numbers") from None
        if any(x < 1 for v in sel.values() for x in v) or sum(len(v) for v in sel.values()) > 40:
            raise HTTPException(status_code=400, detail="Choose valid page numbers (at most 40).")
        return sel or None

    @r.get("/orders/{order_id}/ai-read")
    def ai_read_status(order_id: str, request: Request, force: bool = False):
        """The latest AI read of this draft (queued / reading / completed /
        needs_review / failed) and what a new read would do and roughly cost.
        No model call is made here."""
        actor_for(request)
        return {"enabled": page_reader is not None,
                "job": call(store.latest_read_job, order_id),
                "estimate": call(store.read_estimate, order_id, ai_model, force=force)}

    @r.post("/orders/{order_id}/ai-read")
    def ai_read_start(order_id: str, body: AiReadIn, request: Request):
        """Queue an AI read (or "Read again" with ``force``, or chosen
        ``pages``). Started by a signed-in person who has seen the estimate
        (``confirmed``); refused when today's budget is used up. The read
        itself runs in the background."""
        actor = actor_for(request)
        if not actor.is_human:
            raise HTTPException(status_code=403, detail="An AI read must be started by a signed-in person.")
        if page_reader is None:
            raise HTTPException(status_code=503, detail="The AI page reader is not enabled on this server.")
        if not body.confirmed:
            raise HTTPException(status_code=400, detail="Confirm the estimated cost before starting.")
        sel = _selection(body.pages)
        est = call(store.read_estimate, order_id, ai_model, force=body.force, selection=sel)
        if est["pages_to_read"] and not est["budget"]["pages_affordable"]:
            raise HTTPException(status_code=409, detail=(
                f"Today's AI budget (${est['budget']['daily_usd']:.2f}) is used up. Try again tomorrow."))
        return call(store.enqueue_read, actor, order_id, "manual", force=body.force, selection=sel)

    @r.get("/orders/{order_id}/pinnacle-dry-run")
    def dry_run(order_id: str, request: Request):
        actor_for(request)
        return call(store.dry_run, order_id)

    @r.post("/orders/{order_id}/ready")
    def ready(order_id: str, body: VersionIn, request: Request):
        return call(store.mark_ready, actor_for(request), order_id, body.expected_version)

    # ── Marked copies (Markup) ──────────────────────────────────────────
    if marked is not None:
        def _marked_view(summary: Dict[str, Any]) -> Dict[str, Any]:
            """Who saved each version as a label, never a raw user id (a copy's
            creator is the person who saved its version 1)."""
            for cp in summary["copies"]:
                cp.pop("created_by")
                for ver in cp["versions"]:
                    ver["saved_by_label"] = actor_label(ver.pop("saved_by"))
            return summary

        @r.get("/marked-copies/enabled")
        def marked_copies_enabled(request: Request):
            """Markup is switched on. With the switch off this route does not exist (404)."""
            actor_for(request)
            return {"enabled": True}

        @r.get("/orders/{order_id}/attachments/{index}/marked-copies")
        def marked_copies_summary(order_id: str, index: _PathNumber, request: Request):
            """The attachment's original and each marked copy with its versions."""
            actor_for(request)
            return _marked_view(call(marked.summary, order_id, index))

        @r.get("/orders/{order_id}/attachments/{index}/marked-copies/file")
        def marked_copy_file(order_id: str, index: _PathNumber, request: Request,
                             copy: _OptionalQueryNumber = None,
                             version: _OptionalQueryNumber = None):
            """No ``copy``: the original. ``copy`` alone: its latest version.
            Always a download, like the original attachment."""
            actor_for(request)
            if copy is None and version is not None:
                raise HTTPException(status_code=400, detail="A version needs its marked copy number.")
            data = call(marked.read, order_id, index, copy, version)
            # A neutral ASCII name: no customer file name in a response header.
            name = f"attachment-{index}"
            if copy is not None:
                name += f"-marked-copy-{copy}" + (f"-v{version}" if version is not None else "") + ".pdf"
            return Response(content=data, media_type="application/octet-stream",
                            headers={"Content-Disposition": f'attachment; filename="{name}"',
                                     "X-Content-Type-Options": "nosniff"})

        @r.post("/orders/{order_id}/attachments/{index}/marked-copies/{copy}/versions")
        async def save_marked_version(order_id: str, index: _PathNumber, copy: _PathNumber,
                                      base_version: _QueryNumber, request: Request):
            """The marked-up PDF is the raw request body. A save based on an older
            version than the copy's latest becomes a new conflict copy; nothing
            is overwritten. Front Desk editors and approvers only, signed in."""
            actor = actor_for(request)
            if not actor.is_human:   # refused before the body is read; the store checks again
                raise HTTPException(status_code=403, detail="A marked copy must be saved by a signed-in person.")
            data = await request.body()
            # PDF check, hashing, fsync and the SQLite write lock stay off the event loop.
            return await run_in_threadpool(call, marked.save, actor, order_id, index, copy,
                                           base_version, data)

    return r


def default_db_path(main_db: Path) -> Path:
    return Path(main_db).parent / "frontdesk.db"
