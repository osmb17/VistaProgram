"""Forwarded-email layers, read from the forwarded-message header blocks.

An RFQ often reaches the inbox as a forward ("Dane forwarded what the
contractor sent him", sometimes a forward of a forward). The outer email's
From is then the forwarder, not the customer. This module finds each
forwarded-message block in the body (Gmail ``---------- Forwarded message
---------``, Apple Mail ``Begin forwarded message:``, Outlook ``-----Original
Message-----``) and reads its From / Date / Subject header lines, outermost
first. The original sender is the innermost block's From.

Nothing is guessed: a block whose sender address cannot be read, or a
"Fwd:" subject with no block in the body (forwarded as an attachment, or
retyped), is reported as ambiguous and left for the reviewer. The received
message itself is never changed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from email.utils import parseaddr
from typing import Dict, List, Optional, Set

_MARKER = re.compile(r"^(?:-{2,}\s*(?:forwarded message|original message)\s*-{2,}"
                     r"|begin forwarded message\s*:?)$", re.I)
_HDR = re.compile(r"^\*?(from|date|sent|subject|to|cc)\*?\s*:\s*(.*)$", re.I)
_FWD_SUBJECT = re.compile(r"^\s*(?:fwd?|fw)\s*:", re.I)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH_DATE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})\b", re.I)
_US_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_ADDR = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_HEADER_LINES = 12


@dataclass
class ForwardScan:
    """Forwarded layers (outermost first; the last one is the original)."""
    layers: List[Dict[str, Optional[str]]] = field(default_factory=list)
    header_lines: Set[int] = field(default_factory=set)   # marker + header lines (never read as fields)
    original_start: Optional[int] = None                  # first line of the original message
    ambiguous: Optional[str] = None

    @property
    def is_forward(self) -> bool:
        return bool(self.layers) or self.ambiguous is not None


def sent_date(text: Optional[str]) -> Optional[str]:
    """ISO date of an explicit full date in a forwarded Date line, else None.
    'Thu, Nov 12, 2026 at 8:53 AM' -> '2026-11-12'. The time is kept only as
    written (the zone is usually not given)."""
    if not text:
        return None
    try:
        m = _MONTH_DATE.search(text)
        if m:
            return date(int(m.group(3)), _MONTHS.index(m.group(1).lower()[:3]) + 1, int(m.group(2))).isoformat()
        m = _US_DATE.search(text)
        if m:
            return date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None
    return None


def _sender(value: str):
    v = re.sub(r"\[mailto:([^\]]+)\]", r"<\1>", value).replace("*", "").strip()
    name, addr = parseaddr(v)
    addr = addr.strip()
    return (name.strip().strip('"') or None), (addr if _ADDR.match(addr) else None)


def scan_forwards(lines: List[str], subject: Optional[str]) -> ForwardScan:
    """``lines`` are the message body lines (stripped, quote marks removed)."""
    scan = ForwardScan()
    i, n = 0, len(lines)
    while i < n:
        if not _MARKER.match(lines[i]):
            i += 1
            continue
        start = i
        j = i + 1
        while j < n and not lines[j] and j - start <= 2:      # blank lines after the marker
            j += 1
        hdr: Dict[str, str] = {}
        from_line: Optional[str] = None
        last = None
        while j < n and lines[j] and j - start <= MAX_HEADER_LINES:
            m = _HDR.match(lines[j])
            if m:
                last = m.group(1).lower()
                key = "date" if last == "sent" else last
                if key not in hdr:
                    hdr[key] = m.group(2).strip()
                    if key == "from":
                        from_line = lines[j]
            elif last is None:
                break                                         # not a header block
            j += 1                                            # (a wrapped To/Cc line is skipped)
        scan.header_lines.update(range(start, j))
        name, addr = _sender(hdr.get("from", ""))
        scan.layers.append({"role": "forwarded_by", "name": name, "email": addr,
                            "sent": hdr.get("date") or None, "sent_date": sent_date(hdr.get("date")),
                            "subject": hdr.get("subject") or None, "evidence": from_line})
        if addr is None and scan.ambiguous is None:
            scan.ambiguous = "A forwarded-message block has no readable sender address."
        scan.original_start = j
        i = j
    if scan.layers:
        scan.layers[-1]["role"] = "original"
    elif subject and _FWD_SUBJECT.match(subject):
        scan.ambiguous = ("The subject says forwarded, but no forwarded-message block was found "
                          "(forwarded as an attachment, or retyped?).")
    return scan
