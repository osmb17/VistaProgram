"""Deterministic order adapters + the extractor interface.

``OrderExtractor`` is the seam for future AI-assisted extraction. Any
implementation must return an ``OrderDraft`` that leaves unknowns as ``None``
and records provenance; the draft then goes through the same deterministic
validation and human approval as everything else. No model is called here.

The text adapter is intentionally conservative: it recognizes labeled header
lines and rebar item lines with explicit digits. A line that mentions a bar
size but cannot be parsed fully is still kept as an item (with ``None``
fields and its raw text) so validation flags it instead of dropping it.
"""
from __future__ import annotations

import csv
import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Protocol, Tuple

from . import rfq_facts
from .forwards import scan_forwards
from .schema import (Contact, Customer, FieldProvenance, Fulfillment,
                     FulfillmentMethod, OrderDraft, OrderItem, OrderSource,
                     Project, SourceKind)


class OrderExtractor(Protocol):
    """Interface for anything that turns a source into a draft."""

    def extract(self, source: OrderSource) -> OrderDraft: ...


class AIOrderExtractor:
    """Placeholder for a future model-backed extractor. Deliberately inert."""

    def extract(self, source: OrderSource) -> OrderDraft:  # pragma: no cover
        raise NotImplementedError(
            "AI extraction is not enabled in the Front Desk foundation; "
            "use TextOrderExtractor or FormOrderAdapter.")


# ── Length parsing ────────────────────────────────────────────────────────────

_FRAC = r"(?:\d+\s+)?\d+/\d+|\d+(?:\.\d+)?"
_FT_IN = re.compile(
    rf"(?P<ft>\d+(?:\.\d+)?)\s*(?:'|ft\b|feet\b)\s*-?\s*(?:(?P<in>{_FRAC})\s*(?:\"|in\b|inches\b))?",
    re.I)
_IN_ONLY = re.compile(rf"(?P<in>{_FRAC})\s*(?:\"|in\b|inches\b)", re.I)


def _num(text: str) -> float:
    text = text.strip()
    if "/" in text:
        whole, _, frac = text.rpartition(" ")
        n, d = frac.split("/")
        if float(d) == 0:
            raise ValueError("zero denominator")
        return (float(whole) if whole else 0.0) + float(n) / float(d)
    return float(text)


def parse_length_in(text: str) -> Optional[float]:
    """``20'-0"`` -> 240.0, ``6'-6 1/2"`` -> 78.5, ``30"`` -> 30.0, else None.

    A bare number without a unit is NOT a length (could be inches or feet).
    """
    if not text:
        return None
    m = _FT_IN.search(text)
    try:
        if m:
            inches = _num(m.group("in")) if m.group("in") else 0.0
            return round(float(m.group("ft")) * 12.0 + inches, 3)
        m = _IN_ONLY.search(text)
        if m:
            return round(_num(m.group("in")), 3)
    except (ValueError, ZeroDivisionError):
        return None
    return None


# ── Item lines ────────────────────────────────────────────────────────────────

_LEN_TOKEN = rf"\d+(?:\.\d+)?\s*(?:'|ft\b|feet\b)\s*-?\s*(?:(?:{_FRAC})\s*(?:\"|in\b|inches\b))?|(?:{_FRAC})\s*(?:\"|in\b|inches\b)"
_SIZE = re.compile(r"(?<![A-Za-z0-9])(?:F)?#\s*(\d{1,2})\b|\bno\.?\s*(\d{1,2})\s*bars?\b", re.I)
# The whole text before the bar size must be "[bullet] [line-no)] qty [unit]":
# a lone line number ("1) #5 ...") is never read as a quantity.
_QTY = re.compile(r"\s*(?:[-*\u2022]\s*)?(?:\d+\s*[).:]\s+)?(?:qty\s*:?\s*)?(\d+)\s*(?:pcs?|ea|bars?|x|-|of)?\s*", re.I)
_GRADE = re.compile(r"\b(?:gr(?:ade)?\.?\s*|a615\s*-?\s*|a706\s*-?\s*)(\d{2,3})\b", re.I)
_SHAPE = re.compile(r"\b(?:shape|type|bend)\s*(?:#|no\.?)?\s*([A-Za-z]?\d{1,3}[A-Za-z]?)\b", re.I)
_DIM = re.compile(rf"\b([A-K])\s*=\s*({_LEN_TOKEN})", re.I)
# Any "A=..." assignment, to find the ones _DIM could not read (no unit).
_DIM_ANY = re.compile(r"\b([A-K])\s*=\s*([^\s,;]+)", re.I)
UNREAD_DIMS_NOTE = "bend dims not read (no unit; inches or feet?)"
_MARK = re.compile(r"\bmark\s*:?\s*([A-Za-z0-9\-]{1,12})\b", re.I)
_STRAIGHT = re.compile(r"\b(straight|str\.?|stock)\b", re.I)
_BENT = re.compile(r"\b(bent|bend|hook(?:ed)?|stirrups?|ties?|l-?bars?|u-?bars?)\b", re.I)
_HEDGE = re.compile(r"\b(about|approx(?:imately|\.)?|around|roughly|maybe|or so|ish)\b|~", re.I)
_LENGTH_FIELD = re.compile(rf"(?:\bx\s*|@\s*|\blength\s*:?\s*|\s)({_LEN_TOKEN})", re.I)


def parse_item_line(line: str, line_no: int) -> Tuple[OrderItem, Dict[str, FieldProvenance]]:
    item = OrderItem(line_no=line_no, raw_text=line.strip())
    prov: Dict[str, FieldProvenance] = {}
    p = f"items[{line_no - 1}]"

    def note(name: str, ev: str, conf: float = 0.8) -> None:
        prov[f"{p}.{name}"] = FieldProvenance(method="parsed", evidence=ev.strip(), confidence=conf)

    m = _SIZE.search(line)
    if m:
        item.bar_size = f"#{int(m.group(1) or m.group(2))}"
        note("bar_size", m.group(0))
    # Quantity must precede the size token and be explicit digits.
    head = line[: m.start()] if m else line
    qm = _QTY.fullmatch(head)
    if qm:
        item.quantity = int(qm.group(1))
        note("quantity", qm.group(0))
    gm = _GRADE.search(line)
    if gm:
        item.grade = gm.group(1)
        note("grade", gm.group(0))
    # Strip bend-dimension assignments before looking for the cut length.
    no_dims = _DIM.sub(" ", line)
    for dm in _DIM.finditer(line):
        v = parse_length_in(dm.group(2))
        if v is not None:
            item.bend_dims_in[dm.group(1).upper()] = v
            note(f"bend_dims_in.{dm.group(1).upper()}", dm.group(0))
    unread = [dm.group(0) for dm in _DIM_ANY.finditer(line)
              if dm.group(1).upper() not in item.bend_dims_in]
    if unread:
        # kept for the reviewer, never guessed as inches or feet
        item.notes = f"{UNREAD_DIMS_NOTE}: {' '.join(unread)}"
    lm = _LENGTH_FIELD.search(no_dims[m.end():] if m else no_dims)
    if lm:
        item.length_text = lm.group(1).strip()
        item.length_in = parse_length_in(lm.group(1))
        if item.length_in is not None:
            note("length_in", lm.group(1))
    sm = _SHAPE.search(no_dims)
    if sm:
        item.shape_code = sm.group(1).upper()
        # "straight" written next to a shape is a conflict for the reviewer,
        # not something to resolve silently in favour of the shape.
        st = _STRAIGHT.search(line)
        item.straight = True if st else False
        note("shape_code", sm.group(0))
        if st:
            note("straight", st.group(0), 0.4)
    elif _STRAIGHT.search(line):
        item.straight = True
        note("straight", _STRAIGHT.search(line).group(0))  # type: ignore[union-attr]
    elif _BENT.search(line):
        item.straight = False  # bent, but no shape given -> validation flags it
        note("straight", _BENT.search(line).group(0))  # type: ignore[union-attr]
    hm = _HEDGE.search(line)
    if hm:
        item.notes = "; ".join(x for x in (f"hedged wording: {hm.group(0)!r}", item.notes) if x)
        for k in list(prov):
            prov[k].confidence = 0.4
    mm = _MARK.search(line)
    if mm:
        item.mark = mm.group(1)
        note("mark", mm.group(0))
    return item, prov


# ── Header fields ─────────────────────────────────────────────────────────────

_LABELS: List[Tuple[str, re.Pattern]] = [
    ("customer.name", re.compile(r"^\s*(?:customer|company|contractor|bill to)\s*:\s*(.+)$", re.I)),
    ("customer.account_number", re.compile(r"^\s*(?:account|acct)\s*(?:#|no\.?|number)?\s*:\s*(.+)$", re.I)),
    ("contact.name", re.compile(r"^\s*(?:contact|ordered by|caller)\s*:\s*(.+)$", re.I)),
    ("contact.phone", re.compile(r"^\s*(?:phone|tel|cell)\s*:\s*(.+)$", re.I)),
    ("contact.email", re.compile(r"^\s*e-?mail\s*:\s*(.+)$", re.I)),
    ("project.job_number", re.compile(r"^\s*job\s*(?:#|no\.?|number)\s*:?\s*(.+)$", re.I)),
    ("project.job_name", re.compile(r"^\s*(?:job|project)(?:\s*name)?\s*:\s*(.+)$", re.I)),
    # "PO: X", "PO# X", "PO 4512" -- never the start of a word ("POST", "POLE")
    ("project.po_number", re.compile(r"^\s*(?:p\.?\s?o\.?|purchase order)\s*(?:#|no\.?|number)?"
                                     r"\s*(?:[:#]\s*|\s+(?=\S*\d))(.+)$", re.I)),
    ("fulfillment.address", re.compile(r"^\s*(?:address|deliver to|delivery address|site address|ship to)\s*:\s*(.+)$", re.I)),
    ("fulfillment.site_contact", re.compile(r"^\s*site contact\s*:\s*(.+)$", re.I)),
    ("fulfillment.time_window", re.compile(r"^\s*(?:time|window|delivery window)\s*:\s*(.+)$", re.I)),
    ("special_instructions", re.compile(r"^\s*(?:notes?|instructions|special instructions)\s*:\s*(.+)$", re.I)),
]
_METHOD = re.compile(r"^\s*(delivery|deliver|pickup|pick up|pick-up|will call)\b"
                     r"(?!\s*(?:address|addr\b|location|window|time|instructions|contact|terms|charges?|fees?))"
                     r"\s*(?:date)?\s*:?\s*(.*)$", re.I)
# A bare "Date:" is a document or message date (an RFP form, a drawing title
# block, a forwarded header), never a requested delivery / pickup date.
_DATE_LABEL = re.compile(r"^\s*(?:need(?:ed)? by|requested date|required by|date (?:needed|required))\s*:\s*(.+)$", re.I)
# Spacing notation marks a drawing callout ("#4 TIES @ 8\" O.C.", "8 #5 spaced evenly").
_SPACING = re.compile(r"@|\bo\.?\s?c\.?(?![a-z])|\bspaced\b|\beach way\b|\be\.w\.", re.I)
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_US = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_FROM = re.compile(r"^\s*from\s*:\s*(?:(.*?)\s*<([^>]+)>|(\S+@\S+))\s*$", re.I)
# An email address / phone number written inside a "Contact:" line.
_CONTACT_EMAIL = re.compile(r"<?\b([A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b>?")
_CONTACT_PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}"
                            r"(?:\s*(?:x|ext\.?)\s*\d+)?(?!\d)", re.I)
_WINDOW = re.compile(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm)?\s*-\s*\d{1,2}(?::\d{2})?\s*(?:am|pm)\b", re.I)


def parse_date(text: str) -> Optional[str]:
    """ISO date only when an explicit full date is present. 'Thursday' -> None."""
    try:
        m = _ISO.search(text)
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        m = _US.search(text)
        if m:
            return date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None
    return None


def _set(draft: OrderDraft, path: str, value: str) -> None:
    obj_name, _, attr = path.rpartition(".")
    target = getattr(draft, obj_name) if obj_name else draft
    setattr(target, attr or path, value)


# RFQ vs order: wording cues only. Both kinds present, or neither -> not
# decided (the reviewer sets it); never inferred from items or dates.
_RFQ_CUE = re.compile(r"\b(rfq|request for (?:a )?quot\w*|quot(?:e|es|ation|ing)|pricing|price (?:on|for|out)"
                      r"|bid(?:ding)?|estimate|how much|budget(?:ary)?)\b", re.I)
_ORDER_CUE = re.compile(r"\b(purchase order|p\.?\s?o\.?\s*(?:#|no\.?|number)?\s*[:#]\s*\S+"
                        r"|please (?:deliver|ship|release|fabricate)|release (?:for|to) (?:fab\w*|production)"
                        r"|place (?:an|this|the) order|we(?:'d| would)? like to order|order (?:for|the following)"
                        r"|confirm(?:ing)? (?:the|our|this) order)", re.I)


def classify_request(text: str) -> Tuple[Optional[str], Optional[str]]:
    """(request_type, evidence line). request_type is None when unclear."""
    rfq = order = None
    for raw in (text or "").splitlines():
        line = raw.strip().lstrip(">").strip()
        if rfq is None and _RFQ_CUE.search(line):
            rfq = line
        if order is None and _ORDER_CUE.search(line):
            order = line
    if rfq and not order:
        return "rfq", rfq
    if order and not rfq:
        return "order", order
    return None, (" | ".join(x for x in (rfq, order) if x) or None)


# ── Barlist tables (CSV / TSV pasted or attached) ──────────────────────────────
# A header row with a quantity and a size column starts a table; each following
# row with the same delimiter is one item, read by column name. A bare number
# in a length / bend-dim column is used only when the HEADER names the unit
# ("Length (in)", "A (ft)"); otherwise it is kept as written and flagged.
_COLS = {
    "quantity": {"qty", "quantity", "pcs", "pieces", "count", "no. of bars", "number of bars"},
    "bar_size": {"size", "bar size", "bar", "bar_size", "bar no", "bar no."},
    "grade": {"grade", "gr", "gr."},
    "length": {"length", "cut length", "len", "total length", "bar length"},
    "mark": {"mark", "bar mark", "mk"},
    "shape": {"shape", "type", "bend", "bend type", "shape code", "bend #", "bend no"},
    "notes": {"notes", "note", "remarks", "comments"},
}
_UNIT_HINT = re.compile(r"[\(\[]\s*(in|inch|inches|ft|feet)\s*[\)\]]|\b(in|inches|ft|feet)$", re.I)
_DELIMS = (",", "\t", ";", "|")
_ATTACH_DIVIDER = re.compile(r"^--- Attachment: (.*) ---$")


def _split_row(line: str) -> Tuple[Optional[str], List[str]]:
    """csv rules: a quoted cell may hold the delimiter; a bare '"' inside a
    cell is an inch mark and is kept (12" stays 12")."""
    best: Tuple[Optional[str], List[str]] = (None, [line])
    for d in _DELIMS:
        if d not in line:
            continue
        try:
            cells = [c.strip() for c in next(csv.reader([line], delimiter=d, skipinitialspace=True))]
        except (csv.Error, StopIteration):
            continue
        if len(cells) >= 2 and len(cells) > len(best[1]):
            best = (d, cells)
    return best


def _header_map(cells: List[str]) -> Optional[Dict[int, Tuple[str, Optional[str]]]]:
    """Column index -> (field, unit hint). None unless qty AND size columns exist."""
    out: Dict[int, Tuple[str, Optional[str]]] = {}
    for i, raw in enumerate(cells):
        um = _UNIT_HINT.search(raw)
        unit = None
        if um:
            u = (um.group(1) or um.group(2)).lower()
            unit = "in" if u.startswith("in") else "ft"
        name = _UNIT_HINT.sub("", raw).strip().lower()
        if re.fullmatch(r"[a-k]", name):
            out[i] = (f"dim:{name.upper()}", unit)
            continue
        for field_name, names in _COLS.items():
            if name in names:
                out[i] = (field_name, unit)
                break
    fields_ = {f for f, _ in out.values()}
    return out if {"quantity", "bar_size"} <= fields_ else None


def _cell_length(cell: str, unit: Optional[str]) -> Optional[float]:
    v = parse_length_in(cell)
    if v is not None:
        return v
    if unit and re.fullmatch(r"\d+(?:\.\d+)?", cell):
        return float(cell) * (12.0 if unit == "ft" else 1.0)
    return None                                     # no unit anywhere: not guessed


def parse_table_row(cells: List[str], cols: Dict[int, Tuple[str, Optional[str]]], line: str,
                    line_no: int, where: str) -> Tuple[OrderItem, Dict[str, FieldProvenance]]:
    item = OrderItem(line_no=line_no, raw_text=line.strip())
    prov: Dict[str, FieldProvenance] = {}
    p = f"items[{line_no - 1}]"
    unread: List[str] = []

    def note(name: str, ev: str) -> None:
        prov[f"{p}.{name}"] = FieldProvenance("parsed", f"{where}: {ev}".strip(), 0.8)

    for i, (fld, unit) in cols.items():
        cell = cells[i] if i < len(cells) else ""
        if not cell:
            continue
        if fld == "quantity" and re.fullmatch(r"\d+", cell):
            item.quantity = int(cell); note("quantity", cell)
        elif fld == "bar_size":
            m = re.fullmatch(r"(?:#|no\.?\s*)?\s*(\d{1,2})", cell, re.I)
            if m:
                item.bar_size = f"#{int(m.group(1))}"; note("bar_size", cell)
        elif fld == "grade":
            m = re.search(r"(\d{2,3})", cell)
            if m:
                item.grade = m.group(1); note("grade", cell)
        elif fld == "length":
            item.length_text = cell
            v = _cell_length(cell, unit)
            if v is not None:
                item.length_in = v; note("length_in", cell)
        elif fld == "mark":
            item.mark = cell; note("mark", cell)
        elif fld == "shape":
            if _STRAIGHT.fullmatch(cell) or cell.lower() in {"str", "straight", "s"}:
                item.straight = True; note("straight", cell)
            else:
                item.shape_code = cell.upper(); item.straight = False; note("shape_code", cell)
        elif fld == "notes":
            item.notes = cell
        elif fld.startswith("dim:"):
            k = fld[4:]
            v = _cell_length(cell, unit)
            if v is not None:
                item.bend_dims_in[k] = v; note(f"bend_dims_in.{k}", f"{k}={cell}")
            else:
                unread.append(f"{k}={cell}")
    if item.bend_dims_in and item.straight is None and not item.shape_code:
        item.straight = False
    if unread:
        item.notes = "; ".join(x for x in (item.notes, f"{UNREAD_DIMS_NOTE}: {' '.join(unread)}") if x)
    return item, prov


# ── Fulfillment written in a sentence ─────────────────────────────────────────
# Used only when no "Delivery:" / "Pickup:" label was found. Clear wording of
# one kind only; both kinds -> left for the reviewer. Dates only when explicit.
_PICKUP_SENT = re.compile(r"\b(pick(?:ing|ed)?[\s-]?up|will[\s-]call|we(?:'ll| will) (?:come )?(?:get|grab) (?:it|them))\b", re.I)
_DELIVER_SENT = re.compile(r"\b(please deliver|deliver(?:ed|y)?\s+(?:to|on|by|at|this|next|mon|tue|wed|thu|fri|sat|sun|\d)"
                           r"|for delivery|ship(?:ped)? to|drop(?:ped)?(?: it| them)? off)", re.I)
_DATE_FRAG = re.compile(r"\b(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?\.?,?\s*)?"
                        r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?)"
                        r"|\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b", re.I)
_LABEL_PREFIX = re.compile(r"^\s*[A-Za-z][\w #./&()-]{0,30}:\s*\S")
_ONE_TIME = re.compile(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b", re.I)


def split_contact(value: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """'Test Person, t@x.com, 805-555-1212' -> (name, email, phone).

    Only an unmistakable email address or 10-digit phone number is lifted
    out; whatever is left (minus separators) is the name. Nothing is
    guessed: a part that is not clearly one of these stays in the name, and
    the original line is kept as provenance evidence."""
    rest = value
    email = phone = None
    em = _CONTACT_EMAIL.search(rest)
    if em:
        email = em.group(1)
        rest = rest[:em.start()] + " " + rest[em.end():]
    pm = _CONTACT_PHONE.search(rest)
    if pm:
        phone = pm.group(0).strip()
        rest = rest[:pm.start()] + " " + rest[pm.end():]
    name = re.sub(r"\s+", " ", re.sub(r"[,;|/()<>]+", " ", rest))
    name = re.sub(r"(?i)\b(?:e-?mail|phone|tel|cell)\s*:?\s*$", "", name.strip(" -:")).strip(" -:")
    return (name or None), email, phone


def _from_header(prov: Dict[str, FieldProvenance], path: str) -> bool:
    p = prov.get(path)
    return p is not None and (p.evidence or "").lower().startswith("from")


def _looks_like_item(line: str) -> bool:
    return bool(_SIZE.search(line))


class TextOrderExtractor:
    """Email / message / phone-transcript adapter (labeled lines + item lines)."""

    def extract(self, source: OrderSource) -> OrderDraft:
        text = source.raw_text or ""
        draft = OrderDraft(source=source)
        prov = draft.provenance
        notes: List[str] = []
        table: Optional[Tuple[Optional[str], Dict[int, Tuple[str, Optional[str]]]]] = None
        where = "body"
        body_lines: List[str] = []
        labeled_method = False
        lines = [raw.strip().lstrip(">").strip() for raw in text.splitlines()]
        n_body = next((k for k, ln in enumerate(lines) if _ATTACH_DIVIDER.match(ln)), len(lines))
        fwd = (scan_forwards(lines[:n_body], source.subject) if source.kind == SourceKind.EMAIL
               else scan_forwards([], None))
        # In a forward, the customer's own message runs from the innermost
        # header block to the forwarder's signature ("--"). Contact details
        # anywhere else (the forwarder's note or signature, an attached sketch
        # or title block) are not the customer's.
        orig_start = fwd.original_start if fwd.original_start is not None else n_body
        orig_end = next((k for k in range(n_body - 1, orig_start - 1, -1) if lines[k] == "--"), n_body)
        outer_from: Optional[str] = None
        for k, line in enumerate(lines):
            if k in fwd.header_lines:
                continue                       # forwarded From/Date/Subject: provenance only, never fields
            outside_original = fwd.is_forward and not (orig_start <= k < orig_end)
            dv = _ATTACH_DIVIDER.match(line)
            if dv:
                where, table = f"attachment {dv.group(1)}", None
                continue
            if not line:
                table = None                                   # a blank line ends a table
                continue
            if where == "body":
                body_lines.append(line)
            delim, cells = _split_row(line)
            if table is not None:
                if delim == table[0] and len(cells) >= 2:
                    item, iprov = parse_table_row(cells, table[1], line, len(draft.items) + 1, where)
                    draft.items.append(item)
                    prov.update(iprov)
                    continue
                table = None
            if delim is not None:
                cols = _header_map(cells)
                if cols is not None:
                    table = (delim, cols)
                    continue
            fm = _FROM.match(line)
            if fm and source.kind == SourceKind.EMAIL and fwd.is_forward and outer_from is None:
                outer_from = line                  # the forwarder, not the customer
                continue
            if fm and source.kind == SourceKind.EMAIL:
                name, addr = fm.group(1), fm.group(2) or fm.group(3)
                if name and draft.contact.name is None:
                    draft.contact.name = name.strip().strip('"')
                    prov["contact.name"] = FieldProvenance("parsed", line, 0.7)
                if addr and draft.contact.email is None:
                    draft.contact.email = addr.strip()
                    prov["contact.email"] = FieldProvenance("parsed", line, 0.9)
                continue
            if _looks_like_item(line):
                item, iprov = parse_item_line(line, len(draft.items) + 1)
                if where != "body" and (item.quantity is None or item.length_in is None
                                        or _SPACING.search(line)):
                    # A drawing note, not an order line: shown, never itemized
                    # (a per-cage count or a spacing is not an order quantity).
                    draft.unread_callouts.append({"attachment": where[len("attachment "):], "line": line})
                    continue
                draft.items.append(item)
                prov.update(iprov)
                continue
            mm = _METHOD.match(line)
            if mm:
                labeled_method = True
                word = mm.group(1).lower()
                draft.fulfillment.method = (FulfillmentMethod.DELIVERY if word.startswith("deliver")
                                            else FulfillmentMethod.PICKUP)
                rest = mm.group(2).strip()
                labeled = line[mm.end(1):].lstrip().lower().lstrip("date").lstrip().startswith(":")
                prov["fulfillment.method"] = FieldProvenance("parsed", line, 0.9 if labeled else 0.6)
                if rest and labeled:
                    self._date(draft, rest, line)
                elif rest:
                    # "Pickup Monday 11/16 please, 7am": a sentence, not a label;
                    # take only an explicit date/day and a time from it.
                    dm = _DATE_FRAG.search(rest)
                    if dm:
                        self._date(draft, dm.group(0).strip(" ,"), line)
                    tm = _WINDOW.search(rest) or _ONE_TIME.search(rest)
                    if tm and not draft.fulfillment.time_window:
                        draft.fulfillment.time_window = tm.group(0)
                        prov["fulfillment.time_window"] = FieldProvenance("parsed", line, 0.6)
                continue
            dm = _DATE_LABEL.match(line)
            if dm:
                self._date(draft, dm.group(1).strip(), line)
                continue
            for path, rx in _LABELS:
                lm = rx.match(line)
                if lm:
                    val = lm.group(1).strip()
                    if not re.search(r"[A-Za-z0-9]", val):
                        break                      # an empty form label ("Job No.:") sets nothing
                    if outside_original and path.startswith("contact."):
                        break                      # not the original sender's own details
                    if path == "contact.phone":
                        val = rfq_facts.clean(val)     # "805-555-0100 <(805)%20555-0100>" -> the number
                    if path == "special_instructions":
                        notes.append(val)
                    elif path == "contact.name":
                        self._contact(draft, val, line)
                        break
                    else:
                        _set(draft, path, val)
                    prov[path] = FieldProvenance("parsed", line, 0.9)
                    break
        if notes:
            draft.special_instructions = "\n".join(notes)
        if not labeled_method and draft.fulfillment.method is None:
            self._sentence_fulfillment(draft, body_lines)
        if fwd.is_forward:
            self._forward(draft, fwd, outer_from)
        if source.kind == SourceKind.EMAIL:
            self._rfq_facts(draft, lines, n_body, orig_start, orig_end, fwd)
        # RFQ vs order from the message itself, not attachment boilerplate
        # (an RFP form's terms mention purchase orders).
        rtype, ev = classify_request("\n".join(lines[:n_body]))
        draft.request_type = rtype
        if ev:
            prov["request_type"] = FieldProvenance("parsed", ev, 0.7 if rtype else 0.3)
        return draft

    @staticmethod
    def _forward(draft: OrderDraft, fwd, outer_from: Optional[str]) -> None:
        """Record who forwarded it and each layer; the original sender becomes
        the contact unless the customer's own message names one."""
        src = draft.source
        chain: List[Dict[str, Optional[str]]] = []
        fm = _FROM.match(outer_from or "")
        if fm:
            chain.append({"role": "forwarded_by", "name": (fm.group(1) or "").strip().strip('"') or None,
                          "email": (fm.group(2) or fm.group(3) or "").strip() or None,
                          "sent": src.sent_at, "sent_date": (src.sent_at or "")[:10] or None,
                          "subject": src.subject, "evidence": outer_from})
        chain.extend(dict(x) for x in fwd.layers)
        if fwd.ambiguous:
            chain.append({"role": "ambiguous", "reason": fwd.ambiguous})
        draft.forward_chain = chain
        orig = fwd.layers[-1] if fwd.layers and not fwd.ambiguous else None
        if orig is None:
            return                                          # reviewer decides who the customer is
        prov = draft.provenance
        if draft.contact.name is None and orig.get("name"):
            draft.contact.name = orig["name"]
            prov["contact.name"] = FieldProvenance("parsed", orig.get("evidence"), 0.8)
        if draft.contact.email is None and orig.get("email"):
            draft.contact.email = orig["email"]
            prov["contact.email"] = FieldProvenance("parsed", orig.get("evidence"), 0.8)

    @staticmethod
    def _rfq_facts(draft: OrderDraft, lines: List[str], n_body: int, orig_start: int, orig_end: int,
                   fwd) -> None:
        """Company, phone, job site and requested counts that the email states
        outside labeled lines (signature, lines under "Project:", sentences)
        or that an attached sheet states on a line of its own. Labeled values
        already read are never replaced."""
        prov = draft.provenance
        if fwd.is_forward:
            # only the customer's own message; unknown when the forward is ambiguous
            own = lines[orig_start:orig_end] if (fwd.layers and not fwd.ambiguous) else []
        else:
            own = lines[:n_body]
        msg = rfq_facts._visible(own)
        sig_at = rfq_facts.signature_start(msg, draft.contact.name)
        sig = [ln for ln in msg[sig_at:] if ln][:14] if sig_at is not None else []
        text = msg[:sig_at] if sig_at is not None else msg
        # attached sheets: (filename, lines)
        sheets: List[Tuple[str, List[str]]] = []
        for ln in lines[n_body:]:
            dv = _ATTACH_DIVIDER.match(ln)
            if dv:
                sheets.append((dv.group(1), []))
            elif sheets:
                sheets[-1][1].append(ln)

        if draft.customer.name is None:
            comp = rfq_facts.signature_company(sig, draft.contact.name, draft.contact.email)
            party = next(((f, p) for f, sl in sheets for p in [rfq_facts.sheet_party(sl)] if p), None)
            if comp:
                name, ev, conf = comp
                if party and rfq_facts.same_company(name, party[1][0]):
                    conf, ev = 0.9, f'{ev} | also "{party[1][1]}" on {party[0]}'
                elif party:
                    ev = f'{ev} | but {party[0]} says "{party[1][1]}"'
                draft.customer.name = name
                prov["customer.name"] = FieldProvenance("signature", ev, conf)
            elif party:
                draft.customer.name = party[1][0]
                prov["customer.name"] = FieldProvenance("attachment", f'"{party[1][1]}" on {party[0]}', 0.6)
        if draft.contact.phone is None:
            ph = rfq_facts.signature_phone(sig)
            if ph:
                draft.contact.phone = ph[0]
                prov["contact.phone"] = FieldProvenance("signature", ph[1], 0.7)
        if draft.project.site_address is None:
            site = rfq_facts.site_address(text)
            if site:
                draft.project.site_address = site[0]
                prov["project.site_address"] = FieldProvenance("parsed", site[1], 0.8)
        counts = rfq_facts.message_counts(text)
        for fname, sl in sheets:
            counts.extend(rfq_facts.sheet_counts(fname, sl))
        draft.requested_counts = counts

    @staticmethod
    def _contact(draft: OrderDraft, value: str, line: str) -> None:
        """A "Contact:" line may carry the email / phone too. Each part goes
        to its own field with the whole line as evidence. An explicit
        "Email:" / "Phone:" line is never overwritten; the From header's
        address is (the named contact is more specific than the sender)."""
        prov = draft.provenance
        name, email, phone = split_contact(value)
        if name:
            draft.contact.name = name
            prov["contact.name"] = FieldProvenance("parsed", line, 0.9 if not (email or phone) else 0.8)
        if email and (draft.contact.email is None or _from_header(prov, "contact.email")):
            draft.contact.email = email
            prov["contact.email"] = FieldProvenance("parsed", line, 0.9)
        if phone and draft.contact.phone is None:
            draft.contact.phone = phone
            prov["contact.phone"] = FieldProvenance("parsed", line, 0.8)

    @staticmethod
    def _sentence_fulfillment(draft: OrderDraft, lines: List[str]) -> None:
        """'Can you quote ..., pickup 2026-11-30' / 'please deliver Mon 11/16 7am'."""
        # Free sentences only: a "Label: value" line (Job, Address, Subject,
        # Notes ...) is never read as an instruction -- "Job: Pickup truck
        # wash" is not a pickup request.
        free = [ln for ln in lines if not _LABEL_PREFIX.match(ln) and not _looks_like_item(ln)]
        picks = [ln for ln in free if _PICKUP_SENT.search(ln)]
        dels = [ln for ln in free if _DELIVER_SENT.search(ln)]
        if bool(picks) == bool(dels):
            return                                       # none, or both kinds: reviewer decides
        line = (picks or dels)[0]
        prov = draft.provenance
        draft.fulfillment.method = FulfillmentMethod.PICKUP if picks else FulfillmentMethod.DELIVERY
        prov["fulfillment.method"] = FieldProvenance("parsed", line, 0.6)
        if draft.fulfillment.requested_date is None and not draft.fulfillment.requested_date_text:
            dm = _DATE_FRAG.search(line)
            if dm:
                draft.fulfillment.requested_date_text = dm.group(0).strip(" ,")
                iso = parse_date(dm.group(0))
                draft.fulfillment.requested_date = iso
                if iso:
                    prov["fulfillment.requested_date"] = FieldProvenance("parsed", line, 0.7)
        if not draft.fulfillment.time_window:
            tm = _WINDOW.search(line) or _ONE_TIME.search(line)
            if tm:
                draft.fulfillment.time_window = tm.group(0)
                prov["fulfillment.time_window"] = FieldProvenance("parsed", line, 0.6)

    @staticmethod
    def _date(draft: OrderDraft, text: str, line: str) -> None:
        draft.fulfillment.requested_date_text = text
        iso = parse_date(text)
        draft.fulfillment.requested_date = iso
        if iso:
            draft.provenance["fulfillment.requested_date"] = FieldProvenance("parsed", line, 0.9)
        wm = _WINDOW.search(text)
        if wm and not draft.fulfillment.time_window:
            draft.fulfillment.time_window = wm.group(0)
            draft.provenance["fulfillment.time_window"] = FieldProvenance("parsed", line, 0.8)


class FormOrderAdapter:
    """CNStruct structured form -> draft. Values are taken as typed by the user;
    lengths given as text are parsed, never guessed. Unknown keys are refused."""

    ITEM_KEYS = {"quantity", "bar_size", "grade", "length", "shape_code", "straight",
                 "bend_dims", "mark", "notes"}

    def extract(self, source: OrderSource, form: Dict[str, Any]) -> OrderDraft:
        draft = OrderDraft(source=source)
        prov = draft.provenance
        simple = {
            "customer_name": "customer.name", "account_number": "customer.account_number",
            "contact_name": "contact.name", "contact_phone": "contact.phone",
            "contact_email": "contact.email", "job_name": "project.job_name",
            "job_number": "project.job_number", "po_number": "project.po_number",
            "address": "fulfillment.address", "site_contact": "fulfillment.site_contact",
            "time_window": "fulfillment.time_window",
            "special_instructions": "special_instructions",
        }
        allowed = set(simple) | {"method", "requested_date", "items", "request_type"}
        extra = set(form) - allowed
        if extra:
            raise ValueError(f"unknown form field(s): {sorted(extra)}")
        for key, path in simple.items():
            v = form.get(key)
            if v not in (None, ""):
                _set(draft, path, str(v).strip())
                prov[path] = FieldProvenance("form", None, 1.0)
        method = form.get("method")
        if method:
            try:
                draft.fulfillment.method = FulfillmentMethod(str(method).lower())
                prov["fulfillment.method"] = FieldProvenance("form", None, 1.0)
            except ValueError:
                raise ValueError("method must be delivery or pickup") from None
        if form.get("requested_date"):
            txt = str(form["requested_date"])
            draft.fulfillment.requested_date_text = txt
            draft.fulfillment.requested_date = parse_date(txt)
        items = form.get("items") or []
        if not isinstance(items, list):
            raise ValueError("items must be a list")
        for i, row in enumerate(items):
            if not isinstance(row, dict) or set(row) - self.ITEM_KEYS:
                raise ValueError(f"items[{i}] has unknown or malformed fields")
            item = OrderItem(line_no=i + 1)
            q = row.get("quantity")
            if isinstance(q, int) and not isinstance(q, bool):
                item.quantity = q
            elif isinstance(q, str) and q.strip().isdigit():
                item.quantity = int(q.strip())
            elif q not in (None, ""):
                item.notes = f"unparsed quantity: {q!r}"
            size = str(row.get("bar_size") or "").strip()
            sm = _SIZE.search(size) if size else None
            item.bar_size = f"#{int(sm.group(1) or sm.group(2))}" if sm else (size or None)
            item.grade = str(row["grade"]).strip() if row.get("grade") not in (None, "") else None
            if row.get("length") not in (None, ""):
                item.length_text = str(row["length"])
                item.length_in = parse_length_in(item.length_text)
            item.shape_code = str(row["shape_code"]).strip().upper() if row.get("shape_code") else None
            if isinstance(row.get("straight"), bool):
                item.straight = row["straight"]
            elif item.shape_code:
                item.straight = False
            dims = row.get("bend_dims") or {}
            if not isinstance(dims, dict):
                raise ValueError(f"items[{i}].bend_dims must be an object")
            for k, v in dims.items():
                val = parse_length_in(str(v))
                if val is not None and re.fullmatch(r"[A-Ka-k]", str(k)):
                    item.bend_dims_in[str(k).upper()] = val
            mark = row.get("mark")
            if mark not in (None, "") and not isinstance(mark, (str, int)):
                raise ValueError(f"items[{i}].mark must be text")
            item.mark = str(mark) if mark not in (None, "") else None
            if row.get("notes"):
                item.notes = (item.notes + "; " if item.notes else "") + str(row["notes"])
            draft.items.append(item)
            for name in ("quantity", "bar_size", "grade", "length_in", "shape_code"):
                if getattr(item, name) is not None:
                    prov[f"items[{i}].{name}"] = FieldProvenance("form", None, 1.0)
        rt = form.get("request_type")
        if rt is not None:
            if rt not in ("rfq", "order"):
                raise ValueError("request_type must be rfq or order")
            draft.request_type = rt
            prov["request_type"] = FieldProvenance("form", None, 1.0)
        elif str(form.get("po_number") or "").strip():
            draft.request_type = "order"                # a PO on the order form = an order
            prov["request_type"] = FieldProvenance("form", "po_number", 0.9)
        return draft


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
