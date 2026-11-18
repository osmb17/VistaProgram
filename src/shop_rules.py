"""
Verified shop rules for cages: practices a shop's estimator has confirmed.

A shop rule is not a drawing fact. It answers what the shop does when the
drawing is silent, and it may release a row only when someone with authority
confirmed it, with that confirmation recorded on the rule: who, when, and
where the answer lives. Same model as the ring-lap registry (src/ring_lap.py).

A rule releases a row only when the row the engine generated is exactly what
the rule says. It never overrides a printed value and it never changes a
number: it changes who vouches for a number the engine already produced.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

_CIRCULAR_BRACES = "rule_cage_rack_braces"


@dataclass(frozen=True)
class ShopBraceRule:
    """One confirmed rack-brace practice.

    ``gut`` documents the middle leg the shop confirmed. The circular engine
    builds it as ring OD - 1" for its #4 brace, which is OD - 2 x 0.5".
    """
    rule_id: str
    verified_by: str
    verified_on: str              # ISO date
    source: str                   # where the confirmation lives
    count: int
    bar_size: str
    leg_in: float
    brace_type: str
    gut: str = "ring OD less two brace-bar diameters"
    applies_to: Tuple[str, ...] = (_CIRCULAR_BRACES,)
    # Cage kinds the confirmation does not settle, and why (shown on the row).
    excluded_transverse: Tuple[str, ...] = ()
    open_question: str = ""

    def __post_init__(self) -> None:
        if not (self.rule_id and self.verified_by and self.verified_on and self.source):
            raise ValueError("a shop brace rule needs rule_id, verified_by, verified_on and source")

    def covers_defaults(self, count: Any, leg_in: Any, brace_type: Any) -> bool:
        """True when the engine's default brace inputs are the confirmed practice."""
        try:
            return (int(float(count)) == self.count and abs(float(leg_in) - self.leg_in) < 1e-6
                    and str(brace_type) == self.brace_type)
        except (TypeError, ValueError):
            return False

    def covers_row(self, row: Any) -> bool:
        """True when a generated brace row is exactly the confirmed brace."""
        g = (lambda k: getattr(row, k, None)) if not isinstance(row, dict) else row.get
        try:
            return (str(g("source_rule")) in self.applies_to and str(g("size")) == self.bar_size
                    and int(g("qty")) == self.count and str(g("shape")) == "U"
                    and abs(float(g("leg_a_in")) - self.leg_in) < 1e-6
                    and abs(float(g("leg_g_in")) - self.leg_in) < 1e-6)
        except (TypeError, ValueError):
            return False

    def label(self) -> str:
        return (f"verified shop rule {self.rule_id}: {self.count} {self.bar_size} rack braces per cage, "
                f"{self.leg_in:g}\" legs, gut = {self.gut} (confirmed by {self.verified_by}, {self.verified_on})")


# Confirmed in writing on circular cage examples: "Rack brace always added,
# 1-0, #4"; "Gut dimension is OD - bar diameter x 2".
#
# Scope is the cages where that answer and the estimator's own reference
# barlists agree: ring (hoop) cages, whose sheets all show 1'-0" legs. On the
# spiral drilled-pier family the same written answer says 1'-0" while five
# reference barlists show 2'-0" legs. Neither source is taken as authoritative
# there: spiral cages are excluded until the estimator settles it. Rectangular
# cages are not covered either (their sheet shows a different brace).
VERIFIED_SHOP_BRACE_RULES: Tuple[ShopBraceRule, ...] = (
    ShopBraceRule(
        rule_id="VISTA-BRACE-001",
        verified_by="Dane (Vista Steel estimator)",
        verified_on="2026-11-18",
        source="answers in Dane_cage_jobs_and_questions_2026-11-15.docx, returned 2026-11-18",
        count=2, bar_size="#4", leg_in=12.0, brace_type="U-bar",
        excluded_transverse=("Spiral",),
        open_question=("rack-brace leg length on spiral pier cages is disputed: the estimator's written answer "
                       "says 1'-0\" legs, his reference barlists for the same pier family show 2'-0\" legs; "
                       "the engine's 1'-0\" brace is shown but not released until he confirms which governs"),
    ),
)


def verified_brace_rule(source_rule: str = _CIRCULAR_BRACES) -> Optional[ShopBraceRule]:
    """The verified brace rule for a brace rule row, or None."""
    return next((r for r in VERIFIED_SHOP_BRACE_RULES if source_rule in r.applies_to), None)


# ── cover evidence ──────────────────────────────────────────────────────────
# The brace's gut is cut to the ring OD (hole diameter - 2 x side cover). A
# model can report any dimension as "the cover" and call it drawing-derived;
# that is a claim, not evidence. The cover counts as verified only when the
# drawing text behind it says what it is.

_COVER_LABEL = re.compile(r"""(?ix)
      \d[\d\s/.'\-]*(?:"|in\.?|inch(?:es)?)?\s*(?:min(?:imum)?\.?\s*)?(?:clr\b\.?|clear(?:ance)?\b|cover\b|cvr\b)
    | \b(?:clr\.?|clear(?:ance)?|cover|cvr)\s*(?:=|:|of|to)?\s*\d
    | \bbetween\s+(?:steel|rebar|reinforc\w*|bars?)\s+and\b
""")
_FIRST_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def cover_is_labelled(pv: Optional[Dict[str, Any]]) -> Tuple[bool, str]:
    """(True, "") when the side cover is backed by drawing text that identifies
    it as cover / clearance; otherwise (False, why).

    Accepted: a cover or clearance annotation ('3" CLR', 'COVER = 3"') or an
    unambiguous note ('3" MINIMUM BETWEEN STEEL AND ... CONCRETE'), read from
    the value's own text or from the cross-view evidence that replaced it.
    Rejected: a bare dimension, a value with no drawing text, a value that is
    not resolved, and competing printed values.
    """
    pv = pv or {}
    value = pv.get("value")
    if str(pv.get("class") or "") not in ("OBSERVED", "INFERRED") or str(pv.get("resolution") or "RESOLVED") != "RESOLVED":
        return False, "the side cover is not resolved on the drawing"
    seen = []
    for c in pv.get("candidates") or []:
        m = _FIRST_NUMBER.search(str((c or {}).get("verbatim") or (c or {}).get("value") or "")) if isinstance(c, dict) else None
        if m and float(m.group(0)) not in seen:
            seen.append(float(m.group(0)))
    if len(seen) > 1:
        return False, "conflicting side cover values on the drawing: " + ", ".join(f'{v:g}"' for v in seen)
    texts = [str(t).strip() for t in (pv.get("verbatim"), pv.get("evidence")) if isinstance(t, str) and t.strip()]
    if not texts:
        return False, f"there is no drawing text behind the side cover ({value!r} was inferred)"
    if any(_COVER_LABEL.search(t) for t in texts):
        return True, ""
    return False, (f"the side cover value {texts[0]!r} is not labelled as cover or clearance on the drawing "
                   f"(no cover or clearance wording); a bare dimension is not verified cover")
