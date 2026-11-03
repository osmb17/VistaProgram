"""Pinnacle MOCK adapter: dry-run only.

This module has no network, subprocess, GUI or file-writing code and must
stay that way. It turns an approved, validated draft into a PROPOSED entry
layout so reviewers can see what would be typed into Pinnacle, and lists
what the mapping cannot represent.

Every Pinnacle field name below is a placeholder (``proposed``): the real
screen layout, field names, bar-shape catalogue and length conventions of
Vista Steel's Linux Pinnacle install have NOT been inspected yet. See
docs/FRONTDESK_FOUNDATION.md, "Inspect on the Linux workstation".
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from .schema import OrderDraft
from .validation import has_errors, validate_order

ACCEPTED_STATUSES = {"approved", "ready_for_entry"}

# normalized path -> proposed Pinnacle header field
HEADER_MAP = {
    "customer.account_number": "CUST_ACCT",
    "customer.name": "CUST_NAME",
    "project.job_number": "JOB_NO",
    "project.job_name": "JOB_NAME",
    "project.po_number": "PO_NO",
    "fulfillment.method": "SHIP_VIA",
    "fulfillment.requested_date": "REQ_DATE",
    "fulfillment.address": "SHIP_TO_ADDR",
    "contact.name": "CONTACT",
    "contact.phone": "CONTACT_PHONE",
}
REQUIRED_HEADER = ("CUST_ACCT", "JOB_NO", "SHIP_VIA", "REQ_DATE")
# Pinnacle shape catalogue is unknown: only these placeholder codes "map".
PROPOSED_SHAPES: set = set()   # empty until the real catalogue is inspected
PROPOSED_DIM_SLOTS = ("A", "B", "C", "D", "E", "F", "G")
# Normalized fields with no known Pinnacle target yet.
UNMAPPED_FIELDS = ("contact.email", "fulfillment.time_window", "fulfillment.site_contact",
                   "special_instructions", "items[].mark", "items[].notes")


@dataclass
class DryRunReport:
    order_id: str
    ok: bool
    dry_run: bool = True
    submitted: bool = False
    entry: Dict[str, Any] = field(default_factory=dict)
    blocking: List[str] = field(default_factory=list)
    missing_mappings: List[str] = field(default_factory=list)
    unsupported_fields: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class NotEligible(Exception):
    pass


def _get(d: Dict[str, Any], path: str) -> Optional[Any]:
    cur: Any = d
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _ft_in(inches: float) -> str:
    ft, rem = divmod(round(inches * 8) / 8, 12)
    rem_s = f"{rem:g}"
    return f"{int(ft)}'-{rem_s}\""


def dry_run(record: Dict[str, Any]) -> DryRunReport:
    """Map a stored order record (from FrontDeskStore) to a proposed entry.

    Refuses (``ok=False``, empty entry) anything not approved or not valid.
    """
    oid = str(record.get("order_id"))
    status = record.get("status")
    if status not in ACCEPTED_STATUSES:
        return DryRunReport(oid, ok=False, blocking=[f"order status is {status}; only approved orders map"])
    draft = OrderDraft.from_dict(record["draft"])
    if has_errors(validate_order(draft)):
        return DryRunReport(oid, ok=False, blocking=["order no longer passes validation"])
    d = draft.to_dict()
    rep = DryRunReport(oid, ok=True)
    header: Dict[str, Any] = {}
    for path, target in HEADER_MAP.items():
        v = _get(d, path)
        if v not in (None, ""):
            header[target] = v
    for target in REQUIRED_HEADER:
        if target not in header:
            rep.missing_mappings.append(target)
    lines = []
    for it in d["items"]:
        ln: Dict[str, Any] = {
            "LINE": it["line_no"], "QTY": it["quantity"], "SIZE": it["bar_size"],
            "GRADE": it["grade"], "LENGTH": _ft_in(it["length_in"]) if it["length_in"] else None,
        }
        if it["shape_code"]:
            ln["SHAPE"] = it["shape_code"]
            if it["shape_code"] not in PROPOSED_SHAPES:
                rep.notes.append(f"line {it['line_no']}: shape {it['shape_code']} not in a verified "
                                 "Pinnacle shape catalogue; entry clerk must confirm")
            for k, v in sorted(it["bend_dims_in"].items()):
                if k in PROPOSED_DIM_SLOTS:
                    ln[f"DIM_{k}"] = _ft_in(v)
                else:
                    rep.unsupported_fields.append(f"items[{it['line_no'] - 1}].bend_dims_in.{k}")
        else:
            ln["SHAPE"] = "STRAIGHT"
        lines.append(ln)
    for path in UNMAPPED_FIELDS:
        if path.startswith("items[]"):
            attr = path.split(".", 1)[1]
            if any(it.get(attr) for it in d["items"]):
                rep.unsupported_fields.append(path)
        elif _get(d, path) not in (None, ""):
            rep.unsupported_fields.append(path)
    rep.entry = {"header": header, "lines": lines,
                 "field_names": "PROPOSED placeholders; not verified against Pinnacle"}
    if rep.missing_mappings:
        rep.blocking.append("missing required Pinnacle header fields: " + ", ".join(rep.missing_mappings))
        rep.ok = False
    return rep
