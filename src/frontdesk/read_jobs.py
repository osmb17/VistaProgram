"""Automatic AI page reading for Front Desk drafts: which pages, at what
cost, in what state.

A *read job* reads up to ``max_pages`` attachment pages of one draft with the
page reader (attachment_reader.read_page) and stores what each page says as
unapproved suggestions. This module decides:

* **which pages** (``plan_pages``): pages are scored from free signals (the
  text layer, the file name, the sheet size) so RFQ forms, cage detail sheets,
  bar schedules and drawing pages that mention reinforcement go first. Pages
  that were not chosen are listed, with the reason, so the screen never
  implies the whole document was read;
* **whether it may run** (``Budget``): a daily dollar cap, checked before any
  page is sent. A page already read with the same file, page and reading
  configuration is reused from the cache and costs nothing;
* **what state it is in**: queued -> reading -> completed | needs_review |
  failed. ``needs_review`` means it finished but a person should look:
  pages left unread, a large sheet read at reduced size, something
  unreadable or conflicting, or the budget stopped it.

Nothing here approves, multiplies, calculates or sends anything.
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import attachment_reader as ar

MAX_PAGES_PER_ORDER = 8
DEFAULT_DAILY_USD = 3.00
DEFAULT_EST_PAGE_USD = 0.10          # measured ~$0.08/page on letter-size sheets; kept above it on purpose
DEFAULT_USD_PER_MTOK = (4.00, 20.00)  # input, output: the PRO default model's list price

STATES = ("queued", "reading", "completed", "needs_review", "failed")
ACTIVE = ("queued", "reading")

_RFQ_FORM = re.compile(r"request for (?:quote|quotation|proposal|pricing)|\brfq\b|\brfp\b|purchase order|"
                       r"\bquantity\b.*\bunit\b|\bunit\b.*\bquantity\b", re.I | re.S)
_CAGE_SHEET = re.compile(r"\bcages?\s+total\b|qty\s+per\s+cage|\bper\s+cage\b|rack\s+brace|\bea\.?\s+required\b", re.I)
_SCHEDULE = re.compile(r"\bbar\s+(?:list|schedule)\b|bending\s+schedule|\bbarlist\b|reinforc\w*\s+schedule", re.I)
_BAR = re.compile(r"#\s?\d{1,2}\b")
_REBAR_WORDS = re.compile(r"\b(?:rebar|reinforc\w*|ties?|stirrups?|verts?|verticals?|hoops?|spirals?|cages?|"
                          r"footings?|piers?|piles?|caissons?|bollards?|pedestals?|dowels?)\b", re.I)
_NAME_HINT = re.compile(r"cage|detail|rebar|reinf|rfq|rfp|proposal|quote|schedule|barlist|bar.?list", re.I)


def _f(name: str, default: float, env=os.environ) -> float:
    try:
        v = float(str(env.get(name, default)).strip())
        return v if v >= 0 else default
    except ValueError:
        return default


@dataclass
class Budget:
    """Daily dollar cap for the page reader, from the environment."""
    daily_usd: float = DEFAULT_DAILY_USD
    est_page_usd: float = DEFAULT_EST_PAGE_USD
    usd_per_mtok_in: float = DEFAULT_USD_PER_MTOK[0]
    usd_per_mtok_out: float = DEFAULT_USD_PER_MTOK[1]

    @classmethod
    def from_env(cls, env=os.environ) -> "Budget":
        return cls(daily_usd=_f("CNSTRUCT_FRONTDESK_AI_DAILY_USD", DEFAULT_DAILY_USD, env),
                   est_page_usd=_f("CNSTRUCT_FRONTDESK_AI_EST_PAGE_USD", DEFAULT_EST_PAGE_USD, env),
                   usd_per_mtok_in=_f("CNSTRUCT_FRONTDESK_AI_USD_PER_MTOK_IN", DEFAULT_USD_PER_MTOK[0], env),
                   usd_per_mtok_out=_f("CNSTRUCT_FRONTDESK_AI_USD_PER_MTOK_OUT", DEFAULT_USD_PER_MTOK[1], env))

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return round(input_tokens * self.usd_per_mtok_in / 1e6 + output_tokens * self.usd_per_mtok_out / 1e6, 4)

    def pages_affordable(self, spent_today: float) -> int:
        """How many NEW pages may still be sent today (estimate, rounded down)."""
        left = self.daily_usd - spent_today
        if left <= 0 or self.est_page_usd <= 0:
            return 0 if left <= 0 else 10 ** 6
        return int((left + 1e-9) / self.est_page_usd)


def config_key(model: Optional[str]) -> str:
    """Identity of a reading configuration: a change of model, prompt or
    render settings makes earlier readings non-reusable."""
    raw = f"{model}|{ar.PROMPT_VERSION}|{ar.READ_DPI}|{ar.READ_MAX_TOKENS}|{ar.LARGE_SHEET_IN}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def cache_key(attachment_sha256: str, page: int, config: str) -> str:
    return hashlib.sha256(f"{attachment_sha256}|{page}|{config}".encode()).hexdigest()


@dataclass
class PagePlan:
    attachment_index: int
    filename: str
    sha256: str
    page: int
    pages: int
    score: int
    why: List[str] = field(default_factory=list)
    large: bool = False
    relevant: bool = True


SHORT_FILE_PAGES = 3      # a file this short is read whole; in a longer one, only pages that look relevant
_CONTENT_SIGNALS = ("RFQ form", "cage detail sheet", "bar schedule", "bar callouts", "reinforcement words",
                    "scanned or image page")


def score_page(filename: str, info: Dict[str, Any], n_pages: int) -> Tuple[int, List[str], bool]:
    """(score, reasons, large sheet) for one page, from free signals only."""
    text = str(info.get("text") or "")
    why: List[str] = []
    score = 0
    if _RFQ_FORM.search(text):
        score += 6
        why.append("RFQ form")
    if _CAGE_SHEET.search(text):
        score += 6
        why.append("cage detail sheet")
    if _SCHEDULE.search(text):
        score += 5
        why.append("bar schedule")
    bars = len(_BAR.findall(text))
    if bars >= 2:
        score += 3
        why.append("bar callouts")
    if len(_REBAR_WORDS.findall(text)) >= 2:
        score += 2
        why.append("reinforcement words")
    if not text and info.get("has_images"):
        score += 3
        why.append("scanned or image page")       # content unknown until it is read
    large = max(float(info.get("width_in") or 0), float(info.get("height_in") or 0)) > ar.LARGE_SHEET_IN
    if not large:
        score += 2
        why.append("letter-size sheet")
    if _NAME_HINT.search(filename or ""):
        score += 1
        why.append("file name")
    if int(info.get("number") or 0) == 1:
        score += 1
    return score, why, large


def plan_pages(files: Sequence[Tuple[int, Optional[str], str, bytes]], max_pages: int = MAX_PAGES_PER_ORDER,
               selection: Optional[Dict[int, List[int]]] = None
               ) -> Tuple[List[PagePlan], List[Dict[str, Any]]]:
    """Choose the pages to read. ``files`` are (index, filename, sha256, bytes).

    Returns (chosen pages in reading order, pages NOT chosen grouped by file
    with the reason). With ``selection`` ({attachment index: [pages]}) only
    those pages are considered (a person picked them), still capped at
    ``max_pages``."""
    cand: List[PagePlan] = []
    skipped: List[Dict[str, Any]] = []
    for idx, filename, sha, data in files:
        name = filename or f"attachment-{idx}.pdf"
        if data[:4] != b"%PDF":
            continue
        try:
            n, infos = ar.page_info(data)
        except Exception:
            skipped.append({"attachment_index": idx, "filename": name, "pages": [],
                            "reason": "PDF could not be opened (damaged or password-protected)"})
            continue
        want = set(selection.get(idx, [])) if selection is not None else None
        for info in infos:
            if want is not None and info["number"] not in want:
                continue
            score, why, large = score_page(name, info, n)
            relevant = n <= SHORT_FILE_PAGES or want is not None or any(w in _CONTENT_SIGNALS for w in why)
            cand.append(PagePlan(idx, name, sha, int(info["number"]), n, score, why, large, relevant))
        if n > len(infos) and selection is None:
            skipped.append({"attachment_index": idx, "filename": name,
                            "pages": [f"{len(infos) + 1}-{n}"],
                            "reason": f"pages after {len(infos)} were not examined"})
    # In a longer file, a page whose text shows no RFQ or reinforcement content
    # is not worth a model call: it is listed as unread, and a person can pick it.
    plain: Dict[int, List[PagePlan]] = {}
    for p in cand:
        if not p.relevant:
            plain.setdefault(p.attachment_index, []).append(p)
    for idx, ps in sorted(plain.items()):
        skipped.append({"attachment_index": idx, "filename": ps[0].filename, "pages": sorted(p.page for p in ps),
                        "reason": "no RFQ or reinforcement content found in the page text"})
    cand = [p for p in cand if p.relevant]
    ranked = sorted(cand, key=lambda p: (-p.score, p.attachment_index, p.page))
    chosen = sorted(ranked[:max_pages], key=lambda p: (p.attachment_index, p.page))
    left: Dict[int, List[PagePlan]] = {}
    for p in ranked[max_pages:]:
        left.setdefault(p.attachment_index, []).append(p)
    if selection is None:
        for idx, ps in sorted(left.items()):
            skipped.append({"attachment_index": idx, "filename": ps[0].filename,
                            "pages": sorted(p.page for p in ps),
                            "reason": f"over the {max_pages}-page limit for one request; lower priority"})
    return chosen, skipped


def needs_review_reasons(readings: Sequence[Dict[str, Any]], skipped: Sequence[Dict[str, Any]],
                         failed_pages: int, budget_stopped: int) -> List[str]:
    """Why a finished read still needs a person (empty = completed)."""
    out: List[str] = []
    if failed_pages:
        out.append(f"{failed_pages} page(s) could not be read")
    if budget_stopped:
        out.append(f"{budget_stopped} page(s) not read: the daily AI budget was reached")
    n_unread = sum(len(s.get("pages") or []) or 1 for s in skipped)
    if n_unread:
        out.append("some pages were not read")
    if any(r.get("reduced_resolution") for r in readings):
        out.append("a large drawing sheet was read at reduced size; small text may be missed")
    if any(r.get("unreadable") for r in readings):
        out.append("parts of a page were unreadable")
    if any(r.get("conflicts") for r in readings):
        out.append("a page states conflicting information")
    if any(x.get("per") == "unclear" and x.get("qty") for r in readings for a in r.get("assemblies") or []
           for x in a.get("reinforcement") or []):
        out.append("a quantity could be per assembly or for the job")
    return out


# ── background worker ────────────────────────────────────────────────────────

def work_once(store, page_reader) -> bool:
    """Run the oldest queued read, if any. Returns True when one was run.
    Any error closes that read as failed; it never stops the worker."""
    job = store.claim_read_job()
    if job is None:
        return False
    try:
        call, model = page_reader()
        store.run_read_job(job["job_id"], call, model)
    except Exception as exc:                       # never log content or credentials
        store.fail_read_job(job["job_id"], f"{type(exc).__name__}; read again to retry")
    return True


def start_worker(store, page_reader, *, stop=None, idle_s: float = 3.0):
    """Start the reader thread. Reads left running by a previous process are
    closed as failed first (their finished pages stay stored)."""
    import logging
    import threading
    log = logging.getLogger("cnstruct.frontdesk")
    stop = stop or threading.Event()
    recovered = store.recover_read_jobs()
    if recovered:
        log.info("frontdesk ai reader: %s interrupted read(s) closed as failed", recovered)

    def loop() -> None:
        while not stop.is_set():
            try:
                ran = work_once(store, page_reader)
            except Exception as exc:
                log.error("frontdesk ai reader error: %s", type(exc).__name__)
                ran = False
            if not ran:
                stop.wait(idle_s)

    t = threading.Thread(target=loop, name="frontdesk-ai-reader", daemon=True)
    t.start()
    log.info("frontdesk ai reader: started (daily cap $%.2f, %s pages per draft)",
             Budget.from_env().daily_usd, MAX_PAGES_PER_ORDER)
    return t
