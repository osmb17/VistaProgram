"""Which job an order belongs to: the key jobs are matched by.

Owner decision 2026-12-09: one job, one record. An order opens a job in
Caltrans Structures (the job roster, keyed by Project + Job #); a second
request for the same job attaches to it instead of making another.

Two jobs are the same only when their keys are EQUAL. The key forgives what a
person would never mean as a difference (case, runs of spaces, a stray period
at the end) and nothing more. Anything closer than that but not equal is a
near match: shown to a person, never merged on its own.

The same rule runs in the browser for display only
(desktop/src/frontdesk/jobKey.ts in cnstruct_v1); the cases in
tests/test_frontdesk_job_link.py pin both.
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional

_SPACES = re.compile(r"\s+")
_EDGE = re.compile(r"^[\s.,;:'\"\-_/#]+|[\s.,;:'\"\-_/#]+$")


def key_part(text: Optional[str]) -> str:
    """One field as it is compared: trimmed, inner spaces collapsed to one,
    case folded, punctuation at the ends dropped. Inner punctuation stays:
    "T-1001" and "T1001" are different job numbers until a person says so."""
    s = _SPACES.sub(" ", (text or "").strip()).casefold()
    return _EDGE.sub("", s)


def job_key(customer: Optional[str], project: Optional[str], job_number: Optional[str]) -> Dict[str, str]:
    return {"customer_key": key_part(customer), "project_key": key_part(project),
            "job_number_key": key_part(job_number)}


def same_job(a: Dict[str, str], b: Dict[str, str]) -> bool:
    return (a["customer_key"] == b["customer_key"] and a["project_key"] == b["project_key"]
            and a["job_number_key"] == b["job_number_key"])


def near(a: Dict[str, str], b: Dict[str, str]) -> bool:
    """Not the same job, but close enough that a person should look first:
    the same job number under another customer or project, or the same
    customer and project with another job number."""
    if same_job(a, b):
        return False
    if a["job_number_key"] and a["job_number_key"] == b["job_number_key"]:
        return True
    return bool(a["project_key"]) and a["project_key"] == b["project_key"] \
        and a["customer_key"] == b["customer_key"]


def near_matches(key: Dict[str, str], others: Iterable[Dict[str, str]]) -> List[Dict[str, str]]:
    seen, out = set(), []
    for o in others:
        k = (o["customer_key"], o["project_key"], o["job_number_key"])
        if k not in seen and near(key, o):
            seen.add(k)
            out.append(o)
    return out
