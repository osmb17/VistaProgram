"""Deterministic order validation.

Every rule only FLAGS. Nothing here changes a draft or picks between
conflicting values. Severity:

* ``error``  - blocks approval until a human corrects the draft;
* ``review`` - a human must explicitly acknowledge it when approving.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from typing import Dict, Iterable, List, Optional, Tuple

from .schema import (KNOWN_GRADES, VALID_BAR_SIZES, FulfillmentMethod,
                     OrderDraft, OrderItem)

MAX_STOCK_LENGTH_IN = 60 * 12   # longer than stock: review, not error
MAX_QTY_REVIEW = 5000           # unusually large line quantity
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_PHONE_DIGITS = re.compile(r"\d")


@dataclass(frozen=True)
class Issue:
    code: str
    severity: str        # "error" | "review"
    field: str
    message: str

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)


def _e(code, field, msg):
    return Issue(code, "error", field, msg)


def _r(code, field, msg):
    return Issue(code, "review", field, msg)


def _blank(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def item_signature(it: OrderItem) -> Tuple:
    return (it.bar_size, it.grade, it.length_in, it.straight, it.shape_code,
            tuple(sorted(it.bend_dims_in.items())))


def validate_items(items: List[OrderItem]) -> List[Issue]:
    out: List[Issue] = []
    if not items:
        return [_e("items_missing", "items", "Order has no rebar items.")]
    for idx, it in enumerate(items):
        f = f"items[{idx}]"
        if it.quantity is None:
            out.append(_e("qty_missing", f"{f}.quantity", "Quantity is missing or not an explicit number."))
        elif isinstance(it.quantity, bool) or not isinstance(it.quantity, int) or it.quantity <= 0:
            out.append(_e("qty_invalid", f"{f}.quantity", "Quantity must be a positive whole number."))
        elif it.quantity > MAX_QTY_REVIEW:
            out.append(_r("qty_unusual", f"{f}.quantity", f"Quantity {it.quantity} is unusually large."))
        if _blank(it.bar_size):
            out.append(_e("size_missing", f"{f}.bar_size", "Bar size is missing."))
        elif it.bar_size not in VALID_BAR_SIZES:
            out.append(_e("size_invalid", f"{f}.bar_size", f"Bar size {it.bar_size!r} is not a standard size."))
        if _blank(it.grade):
            out.append(_r("grade_missing", f"{f}.grade", "Grade not stated; confirm with customer (not defaulted)."))
        elif it.grade not in KNOWN_GRADES:
            out.append(_r("grade_unknown", f"{f}.grade", f"Grade {it.grade!r} is not a known grade."))
        if it.length_in is None:
            msg = ("Length could not be read from "
                   f"{it.length_text!r}." if it.length_text else "Length is missing.")
            out.append(_e("length_missing", f"{f}.length_in", msg))
        elif not isinstance(it.length_in, (int, float)) or it.length_in <= 0:
            out.append(_e("length_invalid", f"{f}.length_in", "Length must be positive."))
        elif it.length_in > MAX_STOCK_LENGTH_IN:
            out.append(_r("length_over_stock", f"{f}.length_in", "Length exceeds 60 ft stock; confirm splice/length."))
        if it.straight is True and (not _blank(it.shape_code) or it.bend_dims_in):
            # Straight bars have no bend geometry. The values are kept (never
            # dropped silently): the reviewer decides which is right.
            what = " and ".join(x for x in (
                f"shape {it.shape_code}" if not _blank(it.shape_code) else "",
                "bend dimensions " + ", ".join(sorted(map(str, it.bend_dims_in))) if it.bend_dims_in else "") if x)
            out.append(_e("bend_conflict", f"{f}.bend_dims_in" if _blank(it.shape_code) else f"{f}.shape_code",
                          f"Marked straight but has {what}; clear them or mark the bar bent."))
        elif it.straight is None and _blank(it.shape_code):
            out.append(_e("bend_unspecified", f"{f}.shape_code",
                          "Not stated whether the bar is straight or bent."))
        elif it.straight is False and _blank(it.shape_code):
            out.append(_e("bend_shape_missing", f"{f}.shape_code", "Bent bar without a shape code."))
        elif not _blank(it.shape_code) and not it.bend_dims_in:
            out.append(_e("bend_dims_missing", f"{f}.bend_dims_in",
                          f"Shape {it.shape_code} has no bend dimensions."))
        if it.notes and "bend dims not read" in it.notes:
            # Clears once the reviewer has entered every letter the line named.
            named = re.findall(r"\b([A-Ka-k])\s*=", it.notes.split("bend dims not read", 1)[1])
            left = sorted({k.upper() for k in named} - {str(k).upper() for k in it.bend_dims_in})
            if left:
                out.append(_r("bend_dims_unread", f"{f}.bend_dims_in",
                              f"Line {it.line_no}: bend dimensions {', '.join(left)} were written without "
                              "a unit and not read; enter them in inches."))
        if it.notes and it.notes.startswith("hedged wording"):
            out.append(_r("item_hedged", f"{f}.raw_text",
                          f"Line {it.line_no} uses approximate wording; confirm exact values."))
        for k, v in it.bend_dims_in.items():
            if not (isinstance(k, str) and len(k) == 1 and k.isalpha() and k.isupper()):
                out.append(_e("bend_dim_invalid", f"{f}.bend_dims_in.{k}",
                              f"Bend dimension name {k!r} must be one letter A-Z."))
            elif isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0 or v != v:
                out.append(_e("bend_dim_invalid", f"{f}.bend_dims_in.{k}", f"Bend dimension {k} must be positive."))

    # Duplicate / conflicting lines.
    by_sig: Dict[Tuple, List[int]] = defaultdict(list)
    for idx, it in enumerate(items):
        if it.bar_size and it.length_in is not None:
            by_sig[item_signature(it)].append(idx)
    for sig, idxs in by_sig.items():
        if len(idxs) > 1:
            out.append(_r("item_duplicate", f"items[{idxs[1]}]",
                          f"Lines {[i + 1 for i in idxs]} describe identical bars; combine or confirm both."))
    by_mark: Dict[str, List[int]] = defaultdict(list)
    for idx, it in enumerate(items):
        if it.mark:
            by_mark[it.mark.upper()].append(idx)
    for mark, idxs in by_mark.items():
        sigs = {item_signature(items[i]) for i in idxs}
        if len(sigs) > 1:
            out.append(_e("mark_conflict", f"items[{idxs[1]}].mark",
                          f"Mark {mark} is used for different bars on lines {[i + 1 for i in idxs]}."))
    return out


def validate_order(draft: OrderDraft, today: Optional[date] = None) -> List[Issue]:
    out: List[Issue] = []
    if _blank(draft.customer.name):
        out.append(_e("customer_missing", "customer.name", "Customer name is missing."))
    c = draft.contact
    if _blank(c.phone) and _blank(c.email):
        out.append(_e("contact_missing", "contact", "No contact phone or email."))
    if not _blank(c.email) and not _EMAIL.fullmatch(c.email.strip()):  # type: ignore[union-attr]
        out.append(_r("contact_email_invalid", "contact.email", "Contact email looks malformed."))
    if not _blank(c.phone) and len(_PHONE_DIGITS.findall(c.phone or "")) < 7:
        out.append(_r("contact_phone_invalid", "contact.phone", "Contact phone looks incomplete."))
    p = draft.project
    if _blank(p.job_name) and _blank(p.job_number):
        out.append(_e("project_missing", "project", "No job name or job number."))
    if _blank(p.po_number):
        out.append(_r("po_missing", "project.po_number", "No PO number."))

    fl = draft.fulfillment
    if fl.method is None:
        out.append(_e("fulfillment_method_missing", "fulfillment.method", "Delivery or pickup not stated."))
    if fl.requested_date is None:
        if fl.requested_date_text:
            out.append(_r("date_ambiguous", "fulfillment.requested_date",
                          f"Requested date {fl.requested_date_text!r} is not an explicit calendar date."))
        else:
            out.append(_e("date_missing", "fulfillment.requested_date", "Requested date is missing."))
    else:
        try:
            d = date.fromisoformat(fl.requested_date)
            if d < (today or date.today()):
                out.append(_r("date_past", "fulfillment.requested_date", "Requested date is in the past."))
        except ValueError:
            out.append(_e("date_invalid", "fulfillment.requested_date", "Requested date is not a valid date."))
    if fl.method == FulfillmentMethod.DELIVERY:
        if _blank(fl.address):
            out.append(_e("delivery_address_missing", "fulfillment.address", "Delivery requires a site address."))
        if _blank(fl.site_contact):
            out.append(_r("site_contact_missing", "fulfillment.site_contact", "No site contact for delivery."))
        if _blank(fl.time_window):
            out.append(_r("time_window_missing", "fulfillment.time_window", "No delivery time window."))
    out.extend(validate_items(draft.items))
    out.extend(attachment_issues(draft))
    out.extend(forward_issues(draft))
    out.extend(rfq_fact_issues(draft))
    if getattr(draft, "request_type", None) is None:
        out.append(_r("request_type_unknown", "request_type",
                      "Not clear whether this is a quote request (RFQ) or an order; set the type."))
    elif draft.request_type == "rfq":
        out.append(_r("request_is_rfq", "request_type",
                      "This is a quote request (RFQ), not an order: it will not go to order entry."))
    return out


def attachment_issues(draft: OrderDraft) -> List[Issue]:
    """An attachment the system did not read may hold the order (a scanned
    barlist, a photo): a human has to open it. Review, not error -- the
    reviewer acknowledges it once they have looked."""
    out: List[Issue] = []
    for a in draft.source.attachments:
        if a.read_status == "ocr":
            name = a.filename or f"attachment #{a.index}"
            out.append(_r("attachment_ocr", f"source.attachments[{a.index}]",
                          f"{name} is a scan: {a.read_note}. Its text is shown for reference and was "
                          f"not used to fill any field."))
        if a.read_status in ("not_read", "unsupported"):
            name = a.filename or f"attachment #{a.index}"
            why = f" ({a.read_note})" if a.read_note else ""
            out.append(_r("attachment_not_read", f"source.attachments[{a.index}]",
                          f"{name} was not read automatically{why}. Open it and "
                          f"check for order details."))
    return out


def _who(x: Dict) -> str:
    name, email = x.get("name"), x.get("email")
    return f"{name} <{email}>" if name and email else (email or name or "unknown sender")


def forward_issues(draft: OrderDraft) -> List[Issue]:
    """A forwarded email: show who forwarded it and who originally sent it
    (with when), so the reviewer confirms the customer. Ambiguous forwards
    are flagged, never resolved by guessing."""
    out: List[Issue] = []
    chain = getattr(draft, "forward_chain", None) or []
    fwd = [x for x in chain if x.get("role") == "forwarded_by"]
    orig = next((x for x in chain if x.get("role") == "original"), None)
    amb = next((x for x in chain if x.get("role") == "ambiguous"), None)
    if amb:
        by = f" Forwarded by {_who(fwd[0])}." if fwd else ""
        out.append(_r("forward_ambiguous", "forward_chain",
                      f"{amb.get('reason')}{by} The original sender was not read; set the contact."))
    elif orig:
        by = ", then ".join(_who(x) for x in fwd) or "unknown"
        when = f", sent {orig['sent']}" if orig.get("sent") else ""
        out.append(_r("forwarded_email", "forward_chain",
                      f"Forwarded by {by}. Original from {_who(orig)}{when}"
                      f" (subject: {orig.get('subject') or 'none'}). Contact is the original sender; "
                      f"confirm the customer."))
    callouts = getattr(draft, "unread_callouts", None) or []
    by_file: Dict[str, List[str]] = defaultdict(list)
    for c in callouts:
        by_file[c.get("attachment") or "attachment"].append(c.get("line") or "")
    for name, lines in by_file.items():
        shown = "; ".join(f'"{ln}"' for ln in lines[:3]) + (f" (+{len(lines) - 3} more)" if len(lines) > 3 else "")
        out.append(_r("attachment_callouts_unread", "unread_callouts",
                      f"{name}: {len(lines)} rebar callout(s) look like drawing notes, not order lines "
                      f"(no quantity or length, or a spacing): {shown}. Not added as items; an "
                      f"estimator must take them off."))
    return out


def reading_text(r: Dict) -> str:
    """One page reading as a reviewer reads it. Quantities stay per assembly;
    nothing is multiplied."""
    bits: List[str] = []
    if r.get("summary"):
        bits.append(str(r["summary"]))
    who = [f'{p.get("role")}: {p.get("name")}' + (f' ({p.get("phone")})' if p.get("phone") else "")
           for p in r.get("parties") or [] if p.get("name")]
    if who:
        bits.append("Names: " + "; ".join(who) + ".")
    proj = r.get("project") or {}
    pj = [f"{k} {proj[k]}" for k in ("name", "number", "site") if proj.get(k)]
    if pj:
        bits.append("Project: " + ", ".join(pj) + ".")
    for a in r.get("assemblies") or []:
        head = (f'{a.get("count")} x ' if a.get("count") else "count not stated: ") + (a.get("name") or "assembly")
        per = [x for x in a.get("reinforcement") or [] if x.get("text")]
        each = "; ".join(x["text"] + ("" if x.get("per") == "assembly" else f' [{x.get("per")}]') for x in per[:8])
        more = f" (+{len(per) - 8} more)" if len(per) > 8 else ""
        bits.append(f"Asks for {head}." + (f" Per one (not multiplied): {each}{more}." if each else ""))
    if r.get("printed_totals"):
        bits.append("Totals printed on the page (not checked): "
                    + "; ".join(x["text"] for x in r["printed_totals"][:6]) + ".")
    dl = r.get("delivery") or {}
    dv = [str(dl[k]) for k in ("method", "address", "date") if dl.get(k)]
    if dv:
        bits.append("Delivery: " + ", ".join(dv) + ".")
    if r.get("unreadable"):
        bits.append("Could not read: " + "; ".join(
            x["what"] + (f' ({x["where"]})' if x.get("where") else "") for x in r["unreadable"][:6]) + ".")
    if r.get("conflicts"):
        bits.append("Conflicts: " + "; ".join(x["text"] for x in r["conflicts"][:4]) + ".")
    return " ".join(bits)


def reading_issues(draft: OrderDraft) -> List[Issue]:
    """What each attachment page says (AI page reader), shown as a review
    flag per page. It is a reading aid: unverified until a person checks it
    against the original."""
    out: List[Issue] = []
    ai = getattr(draft, "ai_read", None) or {}
    for sk in ai.get("pages_not_read") or []:
        pages = ", ".join(str(x) for x in sk.get("pages") or []) or "all"
        out.append(_r("ai_pages_not_read", f'ai_read.pages_not_read[{sk.get("attachment_index")}]',
                      f'{sk.get("filename")}: page(s) {pages} were NOT read by the AI ({sk.get("reason")}). '
                      f"Open the file, or choose those pages and read again."))
    for fp in ai.get("failed_pages") or []:
        out.append(_r("ai_page_failed", f'ai_read.failed_pages[{fp.get("attachment_index")}:{fp.get("page")}]',
                      f'{fp.get("filename")} page {fp.get("page")} could not be read by the AI. '
                      f"Read again to retry, or open the file."))
    for r in getattr(draft, "attachment_readings", None) or []:
        if r.get("reduced_resolution"):
            w, h = (r.get("sheet_in") or [None, None])[:2]
            out.append(_r("ai_large_sheet", f'attachment_readings[{r.get("attachment_index")}:{r.get("page")}]',
                          f'{r.get("attachment")} page {r.get("page")} is a large drawing sheet ({w} x {h} in). '
                          f"The AI saw it scaled down, so small text and dimensions may be missing or wrong. "
                          f"Check the sheet itself, or use Send to PRO Takeoff."))
        text = reading_text(r)
        if not text:
            continue
        out.append(_r("attachment_reading", f'attachment_readings[{r.get("attachment_index")}:{r.get("page")}]',
                      f'{r.get("attachment")} page {r.get("page")} of {r.get("pages")} '
                      f'(AI reading, unverified): {text}'))
    return out


def rfq_fact_issues(draft: OrderDraft) -> List[Issue]:
    """Values read from a signature, an attached sheet or a sentence are
    suggestions: each is shown with the line it came from and stays a
    review flag until a person confirms or edits it."""
    out: List[Issue] = []
    prov = draft.provenance
    cp = prov.get("customer.name")
    if cp is not None and cp.method in ("signature", "attachment", "ai") and draft.customer.name:
        src = {"signature": "the sender's signature", "attachment": "an attached sheet",
               "ai": "an attachment by the AI page reader"}[cp.method]
        out.append(_r("customer_unconfirmed", "customer.name",
                      f'Customer "{draft.customer.name}" was read from {src} ({cp.evidence}). '
                      f"Confirm it is the company to quote."))
    pp = prov.get("contact.phone")
    if pp is not None and pp.method == "signature" and draft.contact.phone:
        out.append(_r("phone_unconfirmed", "contact.phone",
                      f'Phone {draft.contact.phone} was read from the signature ("{pp.evidence}"). '
                      f"Fax numbers are skipped; confirm it is the right line."))
    sp = prov.get("project.site_address")
    if sp is not None and sp.method == "parsed" and draft.project.site_address:
        out.append(_r("site_address_unconfirmed", "project.site_address",
                      f"Job site read from the email: {draft.project.site_address}. "
                      f"It was not set as a delivery address."))
    for path, label in (("project.job_name", "Job name"), ("project.job_number", "Job number"),
                        ("project.site_address", "Job site")):
        fp = prov.get(path)
        val = getattr(draft.project, path.split(".")[1], None)
        if fp is not None and fp.method == "ai" and val:
            out.append(_r("ai_suggestion_unconfirmed", path,
                          f'{label} "{val}" is a suggestion from the AI page reader ({fp.evidence}). Confirm it.'))
    out.extend(reading_issues(draft))
    counts = getattr(draft, "requested_counts", None) or []
    if counts:
        parts = [f'{c.get("count")} {c.get("what")} ({c.get("where")}: "{c.get("evidence")}")' for c in counts]
        distinct = sorted({c.get("count") for c in counts}, key=lambda x: int(x or 0))
        clash = (f" More than one count is stated ({', '.join(str(d) for d in distinct)}); "
                 f"confirm which applies." if len(distinct) > 1 else "")
        out.append(_r("requested_count_unconfirmed", "requested_counts",
                      "Requested: " + "; ".join(parts) + "." + clash +
                      " Bar quantities on a drawing are per assembly and were not multiplied; "
                      "confirm the count before extending quantities."))
    elif (getattr(draft, "request_type", None) == "rfq" and not draft.items
          and draft.source.attachments):
        out.append(_r("requested_count_missing", "requested_counts",
                      "No number of cages or pieces is stated in the email or in readable attachment "
                      "text. Read it from the drawings or ask the customer."))
    return out


def order_fingerprint(draft: OrderDraft) -> Tuple:
    """Item content (order-independent) used for duplicate-order detection."""
    return tuple(sorted((str(it.quantity),) + tuple(map(str, item_signature(it))) for it in draft.items))


def duplicate_order_issues(draft: OrderDraft, others: Iterable[Tuple[str, OrderDraft]]) -> List[Issue]:
    """Flag (never merge) likely duplicates among other open/approved drafts."""
    out: List[Issue] = []
    cust = (draft.customer.name or "").strip().lower()
    po = (draft.project.po_number or "").strip().lower()
    fp = order_fingerprint(draft)
    for other_id, other in others:
        ocust = (other.customer.name or "").strip().lower()
        if not cust or cust != ocust:
            continue
        same_po = po and po == (other.project.po_number or "").strip().lower()
        same_items = draft.items and fp == order_fingerprint(other)
        if same_po or same_items:
            why = "same PO number" if same_po else "identical items"
            out.append(_r("order_possible_duplicate", "order",
                          f"Possible duplicate of order {other_id} ({why})."))
    return out


def has_errors(issues: Iterable[Issue]) -> bool:
    return any(i.severity == "error" for i in issues)
