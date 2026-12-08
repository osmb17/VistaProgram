"""Cage scoreboard: match PRO barlist rows to the estimator's values and count five numbers.

Why (2026-11-28, docs/superpowers/specs/2026-11-28-cage-reader-reliability-design.md, Step 0):
every reader change is judged by the same numbers, for $0, in minutes. ``released_wrong`` must
stay 0: a cut-ready row that does not match the estimator is the failure that matters.

Matching rule (same as the 2026-11-15 cage scoreboard): a family takes the unused row with the
same bar size and shape class whose quantity is closest; length within 1/2". Job data (paths,
values) never lives here: callers pass rows and gold in.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple

STATES = ("RIGHT_READY", "RIGHT_HELD", "WRONG_READY", "WRONG_HELD", "OPEN_HELD", "MISSING", "STRAY_READY")
LENGTH_TOL_IN = 0.5
_TOK = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+")
_TRANSVERSE = {"spiral", "ring", "closed_tie", "circular_hoop", "rectangular_hoop", "tie", "stirrup"}


@dataclass(frozen=True)
class GoldFamily:
    name: str
    size: str
    cls: str
    qty: int
    length_in: Optional[float]
    disputed: bool = False


def shape_class(shape: str) -> str:
    """``long`` / ``transverse`` / ``u_bar``. Anything not transverse or a U bar counts as long."""
    s = (shape or "").strip().lower()
    if s in _TRANSVERSE:
        return "transverse"
    if s == "u_bar":
        return "u_bar"
    return "long"


def ft_in(s: Any) -> Optional[float]:
    """'9-7' -> 115.0, '264-7.75' -> 3175.75, '42' -> 42.0, blank or garbage -> None."""
    s = str(s or "").strip()
    m = re.fullmatch(r"(\d+)-(\d+(?:\.\d+)?)", s)
    if m:
        return int(m.group(1)) * 12 + float(m.group(2))
    m = re.fullmatch(r"\d+(?:\.\d+)?", s)
    return float(s) if m else None


def _qty(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _ready(r: Dict[str, Any]) -> bool:
    return bool((r.get("CutLengthFinal") or "").strip())


def _line(job: str, g: GoldFamily, state: str, r: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    r = r or {}
    return {"job": job, "fam": g.name, "state": state, "pro_qty": r.get("Quantity", ""),
            "pro_len": (r.get("CutLengthFinal") or r.get("EstimatedCutLength") or "").strip(),
            "gold_qty": g.qty, "gold_len": g.length_in,
            "restrict": ",".join(sorted(set(_TOK.findall(r.get("NeedsReviewReason") or "")))),
            "disputed": g.disputed}


def score_job(job: str, rows: List[Dict[str, Any]], gold: List[GoldFamily]) -> List[Dict[str, Any]]:
    """One line per gold family, then one STRAY_READY line per unmatched released row."""
    used: Set[int] = set()
    out: List[Dict[str, Any]] = []
    for g in gold:
        cand = [(i, r) for i, r in enumerate(rows) if i not in used
                and (r.get("BarSize") or "").strip() == g.size and shape_class(r.get("BarShape", "")) == g.cls]
        if not cand:
            open_i = next((i for i, r in enumerate(rows) if i not in used and not (r.get("BarSize") or "").strip()
                           and shape_class(r.get("BarShape", "")) == g.cls), None)
            if open_i is not None:
                used.add(open_i)
                out.append(_line(job, g, "OPEN_HELD", rows[open_i]))
            else:
                out.append(_line(job, g, "MISSING"))
            continue
        i, r = min(cand, key=lambda c: abs((_qty(c[1].get("Quantity")) or 0) - g.qty))
        used.add(i)
        q = _qty(r.get("Quantity"))
        qty_ok = q is not None and int(q) == g.qty
        length = ft_in((r.get("CutLengthFinal") or r.get("EstimatedCutLength") or "").strip())
        len_ok = None if g.length_in is None else (length is not None and abs(length - g.length_in) <= LENGTH_TOL_IN)
        if _ready(r) and length is None:      # a released cut with no readable length is never right
            len_ok = False
        right = qty_ok and len_ok is not False
        out.append(_line(job, g, ("RIGHT" if right else "WRONG") + ("_READY" if _ready(r) else "_HELD"), r))
    left = [r for i, r in enumerate(rows) if i not in used and _ready(r)]
    out += [_line(job, GoldFamily(f"(not on estimator sheet) #{n}", "", "", 0, None), "STRAY_READY", r)
            for n, r in enumerate(left, 1)]
    return out


def totals(lines: List[Dict[str, Any]], piers: int) -> Dict[str, Any]:
    """The five scoreboard numbers."""
    n = {s: sum(1 for l in lines if l["state"] == s) for s in STATES}
    held = sum(1 for l in lines if not l["state"].endswith("_READY"))
    return {"released_wrong": n["WRONG_READY"] + n["STRAY_READY"],
            "right": n["RIGHT_READY"] + n["RIGHT_HELD"],
            "wrong_held": n["WRONG_HELD"],
            "blank": n["OPEN_HELD"] + n["MISSING"],
            "questions_per_pier": round(held / piers, 2) if piers else 0}


def ready_set(rows: List[Dict[str, Any]]) -> Set[Tuple[str, str, str, str]]:
    """Cut-ready rows of one run, as comparable tuples."""
    return {(r.get("BarSize", ""), r.get("Quantity", ""), r.get("BarShape", ""), r["CutLengthFinal"].strip())
            for r in rows if _ready(r)}


def drift(cur: Dict[str, Set[Tuple]], base: Dict[str, Set[Tuple]]) -> List[str]:
    """Cut-ready rows that appeared (+) or disappeared (-) per run vs the baseline."""
    out: List[str] = []
    for run in sorted(set(cur) | set(base)):
        c, b = cur.get(run, set()), base.get(run, set())
        out += [f"+ {run} {' '.join(map(str, t))}" for t in sorted(c - b)]
        out += [f"- {run} {' '.join(map(str, t))}" for t in sorted(b - c)]
    return out


CAUSES = ("not_seen", "wrong_meaning", "not_on_drawing", "pipeline")


def cause_counts(lines: List[Dict[str, Any]], causes: List[Dict[str, Any]]) -> Dict[str, int]:
    """Count the hand-sorted cause of every line that is not right; lines with no cause are ``unsorted``."""
    by = {(c["case"], c["fam"]): c.get("cause") or "unsorted" for c in causes}
    out: Dict[str, int] = {}
    for l in lines:
        if l["state"].startswith("RIGHT"):
            continue
        k = by.get((l["job"], l["fam"]), "unsorted")
        out[k] = out.get(k, 0) + 1
    return out
