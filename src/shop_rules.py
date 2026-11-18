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

from dataclasses import dataclass
from typing import Any, Optional, Tuple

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


# Confirmed on eight circular cage examples (drilled piers, pole bases, 3 ft
# cages): "Rack brace always added, 1-0, #4"; "Gut dimension is OD - bar
# diameter x 2". Circular cages only: the rectangular example's sheet shows a
# different brace and is still an open question.
VERIFIED_SHOP_BRACE_RULES: Tuple[ShopBraceRule, ...] = (
    ShopBraceRule(
        rule_id="VISTA-BRACE-001",
        verified_by="Dane (Vista Steel estimator)",
        verified_on="2026-11-18",
        source="answers in Dane_cage_jobs_and_questions_2026-11-15.docx, returned 2026-11-18",
        count=2, bar_size="#4", leg_in=12.0, brace_type="U-bar",
    ),
)


def verified_brace_rule(source_rule: str = _CIRCULAR_BRACES) -> Optional[ShopBraceRule]:
    """The verified brace rule for a brace rule row, or None."""
    return next((r for r in VERIFIED_SHOP_BRACE_RULES if source_rule in r.applies_to), None)
