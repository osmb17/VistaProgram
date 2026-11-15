"""The text of a bar row's NeedsReviewReason, composed from its review reasons.

A note is the row's review reasons, space-joined, with two cleanups that change only the
text (withholding audit 2026-11-14: a median 1,749-character note on a withheld production
row, up to 3,779):

* ``missing_or_bad_cut_length`` and ``zero_length`` describe a blank cut. On a row a
  fabrication restriction withheld (src/fabrication_gate.py), the blank is intended and the
  restriction says why, so the two words are left out. They stay on a row whose blank cut
  nothing explains.
* A sentence (the note split on `` | `` and then ``; ``) of at least MIN_REPEAT_CHARS that
  already appears inside an earlier sentence of the same note is said once. Only text that
  is still present earlier is dropped, so every token in the note survives.

Confidence is scored from the reasons themselves (bar_takeoff), not from this text, and the
readers that parse the note (fabrication gate, evidence panel, clearance approval) see the
same tokens and the same governing clause.
"""
from __future__ import annotations

from typing import List, Optional, Sequence

from .fabrication_gate import restriction

BLANK_CUT_WORDS = frozenset({"missing_or_bad_cut_length", "zero_length"})
CLAUSE_SEP = " | "
SENTENCE_SEP = "; "
# Shorter repeats ("not a verified dimension") carry no weight and may say different things.
MIN_REPEAT_CHARS = 40


def say_once(text: str) -> str:
    """``text`` without later sentences that repeat an earlier one (see module docstring)."""
    seen: List[str] = []
    clauses: List[str] = []
    for clause in text.split(CLAUSE_SEP):
        kept: List[str] = []
        for sentence in clause.split(SENTENCE_SEP):
            core = sentence.strip()
            if len(core) >= MIN_REPEAT_CHARS and any(core in earlier for earlier in seen):
                continue
            kept.append(sentence)
            seen.append(core)
        if kept:
            clauses.append(SENTENCE_SEP.join(kept))
    return CLAUSE_SEP.join(clauses)


def compose_review_note(reasons: Sequence[str]) -> Optional[str]:
    """NeedsReviewReason for one row: its review reasons, space-joined, cleaned as above."""
    if not reasons:
        return None
    if restriction(" ".join(reasons)):
        reasons = [r for r in reasons if r not in BLANK_CUT_WORDS]
    return say_once(" ".join(reasons)) or None
