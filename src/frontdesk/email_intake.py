"""Raw email (.eml) intake: headers, body text and attachments.

Pure standard-library MIME parsing plus PyMuPDF for PDF text layers. No
network, no model call, nothing sent anywhere.

What an attachment contributes:

* a text/plain or text/csv attachment: its text, as written;
* a PDF with a text layer: that text (page by page, as PyMuPDF reads it);
* anything else, or a PDF with no text (a scan, a photo): NO text. It is kept
  and flagged ``not_read`` / ``unsupported`` so a reviewer opens it. Nothing
  is guessed from a file that was not read.

The extractor then runs over the body plus the text of the attachments that
were read, each under a ``--- Attachment: name ---`` divider so a reviewer
can see where a value came from.
"""
from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from typing import List, Optional

MAX_EML_BYTES = 30 * 1024 * 1024          # whole message
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024   # one file
MAX_ATTACHMENTS = 20
MAX_PDF_PAGES = 40                        # longer PDFs: first pages only, noted
_TEXT_TYPES = ("text/plain", "text/csv")
_TAG = re.compile(r"<[^>]+>")
_BLANKS = re.compile(r"\n\s*\n\s*\n+")


class EmailIntakeError(ValueError):
    """The upload is not a usable email (empty, too large, not MIME)."""


@dataclass
class ParsedAttachment:
    index: int
    filename: Optional[str]
    content_type: str
    data: bytes
    sha256: str
    read_status: str                 # "read" | "ocr" | "not_read" | "unsupported"
    read_note: Optional[str] = None
    text: Optional[str] = None


def header_date_iso(value: Optional[str]) -> Optional[str]:
    """The Date header as ISO-8601, or None when it is absent, malformed or
    has no time zone (never guessed or defaulted)."""
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(str(value))
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None or dt.tzinfo is None:
        return None
    return dt.isoformat()


@dataclass
class ParsedEmail:
    message_id: Optional[str]
    from_name: Optional[str]
    from_addr: Optional[str]
    subject: Optional[str]
    date: Optional[str]
    body_text: str
    attachments: List[ParsedAttachment] = field(default_factory=list)

    def extraction_text(self) -> str:
        """What the text extractor reads: a From line, the body, then each
        attachment that was read, under a divider naming it."""
        parts: List[str] = []
        if self.from_addr:
            who = f"{self.from_name} <{self.from_addr}>" if self.from_name else self.from_addr
            parts.append(f"From: {who}")
        if self.subject:
            parts.append(f"Subject: {self.subject}")
        parts.append("")
        parts.append(self.body_text.strip())
        for a in self.attachments:
            # OCR text ("ocr") is shown to the reviewer but never parsed into
            # fields or items: a misread digit would look like a real quantity.
            if a.read_status == "read" and a.text and a.text.strip():
                parts.append("")
                parts.append(f"--- Attachment: {a.filename or f'#{a.index}'} ---")
                parts.append(a.text.strip())
        return "\n".join(parts).strip() + "\n"


def _html_to_text(s: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", "", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", s)
    s = _TAG.sub("", s)
    return _BLANKS.sub("\n\n", html.unescape(s)).strip()


def _pdf_text(data: bytes) -> tuple[Optional[str], str, Optional[str]]:
    """(text, status, note) for a PDF attachment."""
    try:
        import fitz  # PyMuPDF
    except Exception:
        return None, "unsupported", "PDF reader unavailable on this server"
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception:
        return None, "not_read", "PDF could not be opened (damaged or encrypted)"
    try:
        if doc.needs_pass:
            return None, "not_read", "PDF is password-protected"
        n = doc.page_count
        pages = [str(doc[i].get_text("text")) for i in range(min(n, MAX_PDF_PAGES))]
    finally:
        doc.close()
    text = "\n".join(p for p in pages if p and p.strip())
    if not text.strip():
        from .attachment_reader import ocr_pdf
        ocr_text, conf, why = ocr_pdf(data)
        if ocr_text:
            pct = f" (confidence {round(conf * 100)}%)" if conf is not None else ""
            return ocr_text, "ocr", (f"scanned PDF read by OCR{pct}; characters may be misread, "
                                     f"check against the original")
        return None, "not_read", ("PDF has no text layer (scanned or image only)"
                                  + (f"; {why}" if why else "; OCR found no text"))
    note = (f"first {MAX_PDF_PAGES} of {n} pages read" if n > MAX_PDF_PAGES else None)
    return text, "read", note


def _read_attachment(index: int, filename: Optional[str], ctype: str,
                     data: bytes) -> ParsedAttachment:
    sha = hashlib.sha256(data).hexdigest()

    def out(status: str, note: Optional[str] = None, text: Optional[str] = None) -> ParsedAttachment:
        return ParsedAttachment(index=index, filename=filename, content_type=ctype, data=data,
                                sha256=sha, read_status=status, read_note=note, text=text)

    name = (filename or "").lower()
    if len(data) > MAX_ATTACHMENT_BYTES:
        return out("not_read", "attachment too large to read")
    if ctype == "application/pdf" or name.endswith(".pdf"):
        text, status, note = _pdf_text(data)
        return out(status, note, text)
    if ctype in _TEXT_TYPES or name.endswith((".txt", ".csv")):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        if not text.strip():
            return out("not_read", "empty text file")
        return out("read", text=text)
    return out("unsupported", f"{ctype or 'unknown type'} is not read automatically")


def parse_eml(raw: bytes) -> ParsedEmail:
    """Parse one RFC 5322 message. Raises EmailIntakeError if unusable."""
    if not raw or not raw.strip():
        raise EmailIntakeError("The email file is empty.")
    if len(raw) > MAX_EML_BYTES:
        raise EmailIntakeError("The email file is too large.")
    try:
        msg: EmailMessage = BytesParser(policy=policy.default).parsebytes(raw)  # type: ignore[assignment]
    except Exception:
        raise EmailIntakeError("The file is not a readable email.") from None
    if not (msg.get("From") or msg.get("Subject") or msg.get("Message-ID")):
        raise EmailIntakeError("The file has no email headers (From / Subject / Message-ID).")

    name, addr = parseaddr(str(msg.get("From") or ""))
    body = msg.get_body(preferencelist=("plain", "html"))
    if body is None:
        body_text = ""
    else:
        try:
            content = body.get_content()
        except Exception:
            content = ""
        content = content if isinstance(content, str) else ""
        body_text = (_html_to_text(content) if body.get_content_type() == "text/html"
                     else content)

    atts: List[ParsedAttachment] = []
    for part in msg.iter_attachments():
        if len(atts) >= MAX_ATTACHMENTS:
            break
        try:
            payload = part.get_payload(decode=True)
        except Exception:
            payload = None
        data = payload if isinstance(payload, bytes) else b""
        atts.append(_read_attachment(len(atts), part.get_filename(),
                                     part.get_content_type(), data))

    return ParsedEmail(
        message_id=(str(msg.get("Message-ID")).strip()[:200] if msg.get("Message-ID") else None),
        from_name=name or None, from_addr=addr or None,
        subject=(str(msg.get("Subject")).strip() if msg.get("Subject") else None),
        date=(str(msg.get("Date")).strip() if msg.get("Date") else None),
        body_text=body_text, attachments=atts)
