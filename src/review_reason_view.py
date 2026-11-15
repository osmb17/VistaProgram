"""
The PRO review panel's view of a row's review note: GET /rows ``_review_reason``.

``NeedsReviewReason`` is one string, clauses joined with `` | ``. On a withheld cage row it
runs 800-3,800 characters (withholding audit, 2026-11-14), and the panel shows it whole. This
module splits the same string for display. It never changes it:

* ``details``: every clause of the note, verbatim and in order, each with a ``kind``. After
  them come two facts the panel never showed: the row's ``ConflictSummary`` (e.g. the PDF
  comment that disputes a printed length) and the ``why`` of each ``FieldProvenanceJson``
  field. Provenance values (an unused calculation, a count) are not copied, because the
  pipeline did not use them.
* ``summary``: one line. On a withheld row it is the clause that withholds the cut: its token,
  then its reason up to the first `` — ``. That part is the plain sentence when the pipeline
  wrote one (``<token>: <plain sentence> — <the rule's why>``, docs/OUTPUT_CONTRACT.md). A
  token-only note gets the token and what the restriction means (src/fabrication_gate.RULES).
  Any other restriction on the row is named after it. On a row nothing withholds, the summary
  is its first clause.

Read-only. The column, the tokens its readers parse (fabrication gate, evidence panel,
clearance approval) and every output file stay as the pipeline wrote them.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from .clearance_approval import APPROVED_TOKEN
from .derived_recalc import ESTIMATE_LABEL
from .fabrication_gate import RESTRICTION_TOKENS, RULES, tokens_of
# The evidence panel's own markers (src/row_evidence.py), so both read a clause the same way.
from .row_evidence import _AMBIGUOUS_TOKENS, _MISLOCATED_TOKENS, _UNAVAILABLE_TOKENS

CLAUSE_SEP = " | "
REASON_DASH = " — "

_MEANING: Dict[str, str] = {t: why for rule in RULES.values() for t, why in rule.items()}
_EVIDENCE_MARKS = (*_AMBIGUOUS_TOKENS, *_UNAVAILABLE_TOKENS, *_MISLOCATED_TOKENS)
_TOKEN = r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+"
_TOKEN_RE = re.compile(_TOKEN)
_TOKENS_ONLY_RE = re.compile(rf"{_TOKEN}(?: {_TOKEN})*")
_PREFIX_KINDS = (
    (ESTIMATE_LABEL, "estimate"),
    ("unresolved:", "open_input"),
    ("company_standard:", "company_standard"),
    ("investigation (", "question"),
    ("engine:", "engine"),
    ("engine review:", "engine"),
    (f"{APPROVED_TOKEN}:", "approval"),
)


def _text(value: Any) -> str:
    s = str(value if value is not None else "").strip()
    return "" if s.lower() == "nan" else s


def _kind(clause: str) -> str:
    for prefix, kind in _PREFIX_KINDS:
        if clause.startswith(prefix):
            return kind
    if RESTRICTION_TOKENS.intersection(tokens_of(clause)):
        return "withholding"
    if any(mark in clause for mark in _EVIDENCE_MARKS):
        return "evidence"
    if _TOKENS_ONLY_RE.fullmatch(clause):
        return "checks"
    return "note"


def _head(text: str) -> str:
    return text.split(REASON_DASH, 1)[0].strip()


def _rule_line(clause: str) -> Tuple[str, str]:
    """(token, summary line) for a clause that withholds the cut (kind ``withholding``).

    ``[words] <token>: <reason>`` (cage engine, investigator) gives ``<token>: <reason head>``;
    the words before the token are the validator's, and they stay in ``details``. A token-only
    clause (generic calculator) gives its first restriction token and what it means. Any other
    clause is shown up to its first dash.
    """
    head, sep, rest = clause.partition(": ")
    words = head.split()
    if sep and words and words[-1] in RESTRICTION_TOKENS and all(_TOKEN_RE.fullmatch(w) for w in words):
        return words[-1], f"{words[-1]}: {_head(rest)}"
    token = next(t for t in tokens_of(clause) if t in RESTRICTION_TOKENS)
    if _TOKENS_ONLY_RE.fullmatch(clause):
        return token, f"{token}: {_MEANING[token]}"
    return token, _head(clause)


def _provenance_reasons(raw: Any) -> List[Dict[str, str]]:
    try:
        prov = json.loads(_text(raw) or "null")
    except (ValueError, RecursionError):     # any column can be overridden; /rows must still answer
        return []
    if not isinstance(prov, dict):
        return []
    return [{"kind": "field", "text": f"{field}: {entry['why'].strip()}"}
            for field, entry in prov.items()
            if isinstance(entry, dict) and isinstance(entry.get("why"), str) and entry["why"].strip()]


def review_reason_view(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """``{"summary", "details"}`` for one served barlist row, or None when it has no note."""
    reason = _text(row.get("NeedsReviewReason"))
    if not reason:
        return None
    clauses = [c.strip() for c in reason.split(CLAUSE_SEP) if c.strip()]
    details: List[Dict[str, str]] = [{"kind": _kind(c), "text": c} for c in clauses]

    governing = next((_rule_line(c) for c, d in zip(clauses, details) if d["kind"] == "withholding"), None)
    token, summary = governing or (None, _head(clauses[0]))
    others = [t for t in dict.fromkeys(tokens_of(reason)) if t in RESTRICTION_TOKENS and t != token]
    if others:
        summary += f" (also: {', '.join(others)})"

    conflict = _text(row.get("ConflictSummary"))
    if conflict:
        details.append({"kind": "conflict", "text": conflict})
    details += _provenance_reasons(row.get("FieldProvenanceJson"))
    return {"summary": summary, "details": details}
