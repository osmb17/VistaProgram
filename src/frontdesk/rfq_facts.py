"""Facts an RFQ email states outside labeled lines.

Real quote requests rarely use "Customer:" / "Phone:" labels. The company is
in the sender's signature, the job site is two lines under "Project:", and
the number of cages is in a sentence ("11 rebar cages", "Bollard (7)") or on
an attached detail sheet ("11 cages total", "50 ea. Required").

Everything here is read from a literal line and kept with that line as
evidence. Nothing is inferred:

* a company is taken only when the signature line carries a company suffix
  (Inc., LLC ...) or matches the sender's email domain;
* a fax number is never a contact phone;
* a job-site address is kept as the job site, never as a delivery address;
* a count is recorded as a count. It is never multiplied into bar
  quantities and never becomes an order line; an estimator confirms it.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence, Tuple

_ANGLE = re.compile(r"<[^<>]*>")
_PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)")
_CLOSING = re.compile(r"^(?:thanks?(?: you)?|many thanks|(?:best |kind |warm )?regards|best|respectfully|"
                      r"sincerely|cheers)\b[\s,!.]*$", re.I)
_TITLE = re.compile(r"\b(manager|estimator|coordinator|superintendent|president|engineer|foreman|director|"
                    r"owner|detailer|administrator|supervisor|buyer|purchasing|assistant|principal)\b", re.I)
_SUFFIX = re.compile(r"\b(inc|incorporated|llc|l\.l\.c|corp|corporation|co|company|ltd|lp|llp)\b\.?", re.I)
_SUFFIX_WORDS = {"inc", "incorporated", "llc", "corp", "corporation", "co", "company", "ltd", "lp", "llp"}
_FREE_MAIL = {"gmail", "yahoo", "outlook", "hotmail", "aol", "icloud", "msn", "live", "me", "att",
              "sbcglobal", "verizon", "comcast", "cox", "protonmail"}
_FAX = re.compile(r"(?:\bfax|\bf)\s*[:)]?\s*$", re.I)
_MOBILE = re.compile(r"(?:\bcell|\bmobile|\bm|\bc)\s*[:)]?\s*$", re.I)
_DIRECT = re.compile(r"\bdirect\s*[:)]?\s*$", re.I)
_JOB_LABEL = re.compile(r"^(?:job|project)(?:\s*(?:name|site|location))?\s*:\s*\S", re.I)
_STREET = re.compile(r"^\d{1,6}\s+[A-Za-z0-9].{3,60}$")
_CITY = re.compile(r"^[A-Za-z .'-]{2,40},\s*[A-Z]{2}\.?\s+\d{5}(?:-\d{4})?$")

# What a count can be a count of. "bars" is deliberately absent: a bar count
# with a size and a length is an order line and is handled as one.
_UNIT = (r"cages?|bollards?|piers?|piles?|caissons?|footings?|pedestals?|columns?|posts?|pads?|"
         r"pieces|pcs|sets?|units?")
# "3 pedestal cages": two unit words in a row are one thing, so take both.
_COUNT_SENTENCE = re.compile(rf"(?<![#\d./'\"-])\b(\d{{1,4}})\s+((?:[A-Za-z-]+\s+){{0,3}}?)"
                             rf"((?:{_UNIT})(?:\s+(?:{_UNIT}))?)\b", re.I)
_COUNT_PAREN = re.compile(rf"\b({_UNIT})\s*\((\d{{1,4}})\)", re.I)
_COUNT_SHEET = (re.compile(r"^(\d{1,4})\s+(cages?)(?:\s+total)?$", re.I),
                re.compile(r"^(\d{1,4})\s*(ea)\.?\s+required$", re.I))
_BAR = re.compile(r"#\s*\d{1,2}\b|\bno\.?\s*\d{1,2}\s*bars?\b", re.I)
_PARTY_LABEL = re.compile(r"^(?:contractor|customer)\s*:\s*(.*)$", re.I)


def clean(line: str) -> str:
    """A line as a person reads it: no <link> targets, no bold marks."""
    return re.sub(r"\s{2,}", " ", _ANGLE.sub(" ", line).replace("*", " ")).strip(" |\t")


def _visible(lines: Sequence[str]) -> List[str]:
    """Cleaned lines; a line that was only a link target disappears, a real
    blank line stays (it separates paragraphs)."""
    out: List[str] = []
    for ln in lines:
        c = clean(ln)
        if c or not ln.strip():
            out.append(c)
    return out


def _letters(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def signature_start(lines: Sequence[str], contact_name: Optional[str]) -> Optional[int]:
    """Index of the sender's sign-off: the last line carrying their name,
    else the last closing word ("Thank you", "Respectfully")."""
    parts = [p for p in re.split(r"[^a-z]+", (contact_name or "").lower()) if len(p) > 1]
    if len(parts) >= 2:
        first, last = parts[0], parts[-1]
        for k in range(len(lines) - 1, -1, -1):
            low = lines[k].lower()
            if len(low) <= 80 and first in low and last in low and "@" not in low and ":" not in low:
                return k
    for k in range(len(lines) - 1, -1, -1):
        if _CLOSING.match(lines[k]):
            return k
    return None


def domain_matches(company: str, email: Optional[str]) -> bool:
    """"Maple Construction" ~ mapleconstruction.com (whole name), "XYZ
    Engineering" ~ xyzeng.com (leading word), "A&B Concrete Specialties" ~
    abcs.com (initials). Free-mail domains never match."""
    if not email or "@" not in email:
        return False
    labels = email.rsplit("@", 1)[1].lower().split(".")
    label = labels[-2] if len(labels) >= 2 else labels[0]
    if label in _FREE_MAIL or len(label) < 3:
        return False
    words = [w for w in re.split(r"[^a-z0-9]+", company.lower()) if w and w not in _SUFFIX_WORDS]
    if not words:
        return False
    joined = "".join(words)
    initials = "".join(w[0] for w in words)
    if joined == label or (len(label) >= 4 and joined.startswith(label)):
        return True
    if len(initials) >= 3 and initials == label:
        return True
    head = ""
    for w in words:                      # leading whole words: "xyz" + ... ~ "xyzeng"
        head += w
        if len(head) >= 3 and label.startswith(head):
            return True
    return False


def signature_company(sig: Sequence[str], contact_name: Optional[str],
                      email: Optional[str]) -> Optional[Tuple[str, str, float]]:
    """(company, evidence line, confidence) from the signature lines, or None."""
    name = _letters(contact_name or "")
    best: Optional[Tuple[str, str, float]] = None
    for ln in sig:
        if not ln or len(ln) > 70 or "@" in ln or re.search(r"https?://|www\.", ln, re.I):
            continue
        if ln[0].isdigit() or _PHONE.search(ln) or _TITLE.search(ln) or _CLOSING.match(ln):
            continue
        if name and _letters(ln) == name:
            continue
        if not re.search(r"[A-Za-z]{2}", ln):
            continue
        suffix = bool(_SUFFIX.search(ln))
        domain = domain_matches(ln, email)
        if not (suffix or domain):
            continue
        conf = 0.8 if (suffix and domain) else 0.7 if domain else 0.6
        if best is None or conf > best[2]:
            best = (ln.strip(" ,"), ln, conf)
    return best


def signature_phone(sig: Sequence[str]) -> Optional[Tuple[str, str]]:
    """(phone, evidence line): a cell first, then a direct line, then any
    other labeled or plain number. Never a fax."""
    ranked: List[Tuple[int, int, str, str]] = []
    order = 0
    for ln in sig:
        prev = 0
        for m in _PHONE.finditer(ln):
            label = ln[prev:m.start()]
            prev = m.end()
            if _FAX.search(label):
                continue
            rank = 0 if _MOBILE.search(label) else 1 if _DIRECT.search(label) else 2
            ranked.append((rank, order, m.group(0).strip(), ln))
            order += 1
    if not ranked:
        return None
    _rank, _o, phone, line = min(ranked)
    return phone, line


def site_address(lines: Sequence[str]) -> Optional[Tuple[str, str]]:
    """(address, evidence): a street line and a "City, ST 12345" line written
    directly under a "Project:" / "Job:" line."""
    for k, ln in enumerate(lines):
        if not _JOB_LABEL.match(ln):
            continue
        block = []
        for nxt in lines[k + 1:k + 4]:
            if not nxt:
                break
            block.append(nxt)
        for j in range(len(block) - 1):
            if _STREET.match(block[j]) and _CITY.match(block[j + 1]):
                return f"{block[j]}, {block[j + 1]}", f"{ln} / {block[j]} / {block[j + 1]}"
    return None


def _paragraphs(lines: Sequence[str]) -> List[str]:
    out, cur = [], []
    for ln in lines:
        if ln:
            cur.append(ln)
        elif cur:
            out.append(" ".join(cur))
            cur = []
    if cur:
        out.append(" ".join(cur))
    return out


def _sentence(par: str, pos: int) -> str:
    start = max(par.rfind(". ", 0, pos), par.rfind("? ", 0, pos), par.rfind("! ", 0, pos))
    ends = [e for e in (par.find(". ", pos), par.find("? ", pos), par.find("! ", pos)) if e != -1]
    end = min(ends) + 1 if ends else len(par)
    return par[start + 2 if start != -1 else 0:end].strip()[:240]


def message_counts(lines: Sequence[str]) -> List[Dict[str, Optional[str]]]:
    """Counts the customer wrote in sentences: "11 rebar cages", "Bollard (7)"."""
    out: List[Dict[str, Optional[str]]] = []
    seen = set()
    # A line with a bar size ("40 pcs #5 x 20'-0") is an order line, not a count.
    for par in _paragraphs([ln if not _BAR.search(ln) else "" for ln in lines]):
        hits = [(m.start(), m.group(1), f"{m.group(2)}{m.group(3)}".strip()) for m in _COUNT_SENTENCE.finditer(par)]
        hits += [(m.start(), m.group(2), m.group(1)) for m in _COUNT_PAREN.finditer(par)]
        for pos, count, what in sorted(hits):
            key = (int(count), what.lower().rstrip("s"))
            if int(count) == 0 or key in seen:
                continue
            seen.add(key)
            out.append({"count": str(int(count)), "what": what, "where": "email",
                        "evidence": _sentence(par, pos)})
    return out


def sheet_counts(filename: str, lines: Sequence[str]) -> List[Dict[str, Optional[str]]]:
    """Counts written on an attached sheet as a line of their own:
    "11 cages total", "50 ea. Required"."""
    out: List[Dict[str, Optional[str]]] = []
    seen = set()
    for ln in lines:
        for rx in _COUNT_SHEET:
            m = rx.match(ln.strip())
            if m and int(m.group(1)) > 0 and int(m.group(1)) not in seen:
                seen.add(int(m.group(1)))
                out.append({"count": str(int(m.group(1))), "what": m.group(2).lower(),
                            "where": filename, "evidence": ln.strip()})
    return out


def sheet_party(lines: Sequence[str]) -> Optional[Tuple[str, str]]:
    """(name, evidence) from a "Contractor:" label on an attached sheet whose
    value is on the next line (a detail-sheet title block)."""
    for k, ln in enumerate(lines):
        m = _PARTY_LABEL.match(ln.strip())
        if not m or m.group(1).strip():
            continue                                   # same-line values are read as labels already
        for nxt in lines[k + 1:k + 3]:
            v = nxt.strip()
            if not v:
                continue
            if 2 <= len(v) <= 60 and re.search(r"[A-Za-z]{2}", v) and ":" not in v and not v[0].isdigit():
                return v, f"{ln.strip()} {v}"
            break
    return None


def same_company(a: str, b: str) -> bool:
    def norm(s: str) -> str:
        return "".join(w for w in re.split(r"[^a-z0-9]+", s.lower()) if w and w not in _SUFFIX_WORDS)
    x, y = norm(a), norm(b)
    return bool(x and y) and (x in y or y in x)
