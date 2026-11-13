"""Normalized Front Desk order schema.

Rules:
* Unknown means ``None``. Nothing is defaulted (no default grade, no default
  delivery method, no assumed straight bar).
* Lengths and bend dimensions are stored in inches, alongside the original
  text they were parsed from, so a reviewer can always see the source.
* ``provenance`` maps a dotted field path (``customer.name``,
  ``items[2].length_in``) to where the value came from and how sure we are.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from enum import Enum
from typing import Any, Dict, List, Optional


class SourceKind(str, Enum):
    EMAIL = "email"
    MESSAGE = "message"
    PHONE_TRANSCRIPT = "phone_transcript"
    CNSTRUCT_FORM = "cnstruct_form"


REQUEST_TYPES = (None, "rfq", "order")


class FulfillmentMethod(str, Enum):
    DELIVERY = "delivery"
    PICKUP = "pickup"


class OrderStatus(str, Enum):
    RECEIVED = "received"
    EXTRACTED = "extracted"
    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"
    READY_FOR_ENTRY = "ready_for_entry"
    REJECTED = "rejected"


@dataclass
class FieldProvenance:
    method: str                      # "parsed" | "form" | "human" | "ai" (future)
    evidence: Optional[str] = None   # source text span the value came from
    confidence: Optional[float] = None  # 0..1; None when not meaningful
    actor: Optional[str] = None      # set for human edits


@dataclass
class SourceAttachment:
    """One file that came with an email. The bytes are kept in the store
    (fd_attachments), not in the draft; this is what a reviewer sees.

    ``read_status``: "read" (its text went into extraction), "ocr" (a scan
    read by OCR: shown, never parsed into fields), "not_read" (a
    file type we read, but no text came out, e.g. a scanned PDF) or
    "unsupported" (a type we do not read). Nothing is guessed from a file
    that was not read; it is flagged for the reviewer instead."""
    index: int
    filename: Optional[str] = None
    content_type: Optional[str] = None
    size_bytes: Optional[int] = None
    sha256: Optional[str] = None
    read_status: Optional[str] = None
    read_note: Optional[str] = None
    text_chars: Optional[int] = None
    # The start of what the file says (text layer or OCR), for the reviewer.
    text_excerpt: Optional[str] = None


@dataclass
class OrderSource:
    kind: SourceKind
    source_ref: Optional[str] = None     # message id, call id, form id (opaque)
    received_at: Optional[str] = None    # ISO-8601
    raw_text: Optional[str] = None       # original content (never logged)
    subject: Optional[str] = None        # email subject, when the source is an email
    sent_at: Optional[str] = None        # the email's own Date header (ISO), only when it parses
    attachments: List[SourceAttachment] = field(default_factory=list)


@dataclass
class Customer:
    name: Optional[str] = None
    account_number: Optional[str] = None


@dataclass
class Contact:
    name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None


@dataclass
class Project:
    job_name: Optional[str] = None
    job_number: Optional[str] = None
    po_number: Optional[str] = None
    # Where the work is, as the customer wrote it. Not a delivery address:
    # that is fulfillment.address and is only set when delivery is asked for.
    site_address: Optional[str] = None


@dataclass
class Fulfillment:
    method: Optional[FulfillmentMethod] = None
    requested_date: Optional[str] = None     # ISO date when parseable
    requested_date_text: Optional[str] = None  # original wording
    time_window: Optional[str] = None
    address: Optional[str] = None
    site_contact: Optional[str] = None


@dataclass
class OrderItem:
    line_no: int
    quantity: Optional[int] = None
    bar_size: Optional[str] = None          # normalized "#5"
    grade: Optional[str] = None             # "60", "75", ... never defaulted
    length_in: Optional[float] = None
    length_text: Optional[str] = None
    straight: Optional[bool] = None         # True = explicitly straight
    shape_code: Optional[str] = None        # bend shape id as written
    bend_dims_in: Dict[str, float] = field(default_factory=dict)  # {"A": 12.0}
    mark: Optional[str] = None
    notes: Optional[str] = None
    raw_text: Optional[str] = None


@dataclass
class OrderDraft:
    source: OrderSource
    customer: Customer = field(default_factory=Customer)
    contact: Contact = field(default_factory=Contact)
    project: Project = field(default_factory=Project)
    fulfillment: Fulfillment = field(default_factory=Fulfillment)
    items: List[OrderItem] = field(default_factory=list)
    special_instructions: Optional[str] = None
    provenance: Dict[str, FieldProvenance] = field(default_factory=dict)
    # "rfq" (a request for a quote) | "order" (a purchase) | None (not clear yet)
    request_type: Optional[str] = None
    # A forwarded email: who forwarded it, each forwarded layer, and the
    # original sender, as read from the forwarded-message header blocks
    # (role "forwarded_by" | "original" | "ambiguous"). Read from the received
    # message; not editable.
    forward_chain: List[Dict[str, Optional[str]]] = field(default_factory=list)
    # Rebar callouts in an attachment that are not order lines (drawing notes:
    # no quantity or length, or a spacing such as "@ 12 o.c."). Shown to the
    # reviewer verbatim; never turned into items. Not editable.
    unread_callouts: List[Dict[str, Optional[str]]] = field(default_factory=list)
    # How many assemblies the customer asks for ("11 rebar cages"), each with
    # where it was read (the email, or an attachment) and the line it came
    # from. A count is never multiplied into bar quantities and never becomes
    # an item; the estimator confirms it. Not editable.
    requested_counts: List[Dict[str, Optional[str]]] = field(default_factory=list)
    # What each attachment page says, as read by the page reader
    # (attachment_reader.normalize): suggestions with their page, never
    # approved data. Not editable.
    attachment_readings: List[Dict[str, Any]] = field(default_factory=list)
    # Outcome of the latest AI read (read_jobs.py): its state, which pages
    # were read, which were NOT and why, and what it cost. Not editable.
    ai_read: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        def enc(v: Any) -> Any:
            if isinstance(v, Enum):
                return v.value
            if isinstance(v, dict):
                return {k: enc(x) for k, x in v.items()}
            if isinstance(v, list):
                return [enc(x) for x in v]
            return v
        return enc(asdict(self))

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "OrderDraft":
        """Strict rebuild: unknown keys raise ``ValueError`` (no silent drops)."""
        if not isinstance(d, dict):
            raise ValueError("order draft must be an object")

        def build(klass, data, path):
            if data is None:
                return klass()
            if not isinstance(data, dict):
                raise ValueError(f"{path} must be an object")
            names = {f.name for f in fields(klass)}
            extra = set(data) - names
            if extra:
                raise ValueError(f"unknown field(s) in {path}: {sorted(extra)}")
            for f in fields(klass):
                if f.name in data:
                    _check_type(str(f.type), data[f.name], f"{path}.{f.name}")
            return klass(**data)

        src = dict(d.get("source") or {})
        atts = src.pop("attachments", None) or []
        if not isinstance(atts, list):
            raise ValueError("source.attachments must be a list")
        try:
            src["kind"] = SourceKind(src.get("kind"))
        except ValueError:
            raise ValueError("source.kind must be one of "
                             + ", ".join(k.value for k in SourceKind)) from None
        ful = dict(d.get("fulfillment") or {})
        if ful.get("method") is not None:
            try:
                ful["method"] = FulfillmentMethod(ful["method"])
            except ValueError:
                raise ValueError("fulfillment.method must be delivery or pickup") from None
        items = []
        for i, it in enumerate(d.get("items") or []):
            items.append(build(OrderItem, it, f"items[{i}]"))
        prov = {k: build(FieldProvenance, v, f"provenance[{k}]")
                for k, v in (d.get("provenance") or {}).items()}
        top = {"source", "customer", "contact", "project", "fulfillment", "items",
               "special_instructions", "provenance", "request_type",
               "forward_chain", "unread_callouts", "requested_counts",
               "attachment_readings", "ai_read"}
        if d.get("request_type") not in REQUEST_TYPES:
            raise ValueError("request_type must be rfq, order or null")
        extra = set(d) - top
        if extra:
            raise ValueError(f"unknown field(s) in order: {sorted(extra)}")
        if d.get("items") is not None and not isinstance(d.get("items"), list):
            raise ValueError("items must be a list")
        _check_type("Optional[str]", d.get("special_instructions"), "special_instructions")
        chain = _str_dicts(d.get("forward_chain"), "forward_chain")
        callouts = _str_dicts(d.get("unread_callouts"), "unread_callouts")
        counts = _str_dicts(d.get("requested_counts"), "requested_counts")
        readings = d.get("attachment_readings") or []
        if not isinstance(readings, list) or not all(isinstance(x, dict) for x in readings):
            raise ValueError("attachment_readings must be a list of records")
        source = build(OrderSource, src, "source")
        source.attachments = [build(SourceAttachment, a, f"source.attachments[{i}]")
                              for i, a in enumerate(atts)]
        return cls(
            source=source,
            customer=build(Customer, d.get("customer"), "customer"),
            contact=build(Contact, d.get("contact"), "contact"),
            project=build(Project, d.get("project"), "project"),
            fulfillment=build(Fulfillment, ful, "fulfillment"),
            items=items,
            special_instructions=d.get("special_instructions"),
            provenance=prov,
            request_type=d.get("request_type"),
            forward_chain=chain,
            unread_callouts=callouts,
            requested_counts=counts,
            attachment_readings=[dict(x) for x in readings],
            ai_read=dict(d.get("ai_read") or {}) if isinstance(d.get("ai_read") or {}, dict) else {},
        )


def _str_dicts(v: Any, path: str) -> List[Dict[str, Optional[str]]]:
    """A list of flat {str: str | None} records (stored JSON / API input)."""
    if v is None:
        return []
    if not isinstance(v, list) or not all(
            isinstance(x, dict) and all(isinstance(k, str) and (y is None or isinstance(y, str))
                                        for k, y in x.items()) for x in v):
        raise ValueError(f"{path} must be a list of text records")
    return [dict(x) for x in v]


def _check_type(ann: str, v: Any, path: str) -> None:
    """Enforce the dataclass annotation on untrusted input (edits, stored JSON)
    so a wrong-typed value is refused as a 400 instead of being stored."""
    if v is None:
        if ann.startswith("Optional[") or ann.startswith("Dict["):
            return
        raise ValueError(f"{path} is required")
    base = ann[9:-1] if ann.startswith("Optional[") else ann
    ok = {
        "str": lambda x: isinstance(x, str),
        "int": lambda x: isinstance(x, int) and not isinstance(x, bool),
        "float": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool),
        "bool": lambda x: isinstance(x, bool),
        "Dict[str, float]": lambda x: isinstance(x, dict) and all(
            isinstance(k, str) and isinstance(y, (int, float)) and not isinstance(y, bool)
            for k, y in x.items()),
    }.get(base)
    if ok is not None and not ok(v):
        raise ValueError(f"{path} has the wrong type")


VALID_BAR_SIZES = tuple(f"#{n}" for n in (3, 4, 5, 6, 7, 8, 9, 10, 11, 14, 18))
KNOWN_GRADES = ("40", "60", "75", "80", "100")
