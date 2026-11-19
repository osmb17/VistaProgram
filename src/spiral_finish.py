"""
Spiral finishing geometry for circular cages: each parameter separate, each with its source.

    active turns     = spiral height / pitch
    finishing turns  = extra turns at the top and at the bottom
    total turns      = ceil(active + 2 x finishing)          (the Classic engine's rule)
    body length      = total turns x pi x OD                 (the Classic engine's number)
    end hooks        = 2 x hook tail, when the drawing prints a hook
    length with hooks = body length + end hooks

PRO-only and read-only: it describes the row the Classic engine built from that row's own
legs (A = height, B = OD, C = pitch) and the contract's provenance. It changes no engine
number, and it releases nothing: a spiral with a printed end hook stays withheld
(cage_engine.fabrication_withheld), with a better estimate and a precise question.

Shop rules are scoped and recorded (who / when / source), like src/ring_lap.py:
  * the hook rule gives a tail only for the bar sizes confirmed, never for another size;
  * the finishing-turns rule describes the shop's practice. It is NEVER applied over a
    finishing-turn count printed on the drawing: that difference is reported, not resolved.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

_BY = "Dane (Vista Steel estimator)"
_SOURCE = "answers in Dane_cage_jobs_and_questions_2026-11-15.docx, returned 2026-11-18"


@dataclass(frozen=True)
class ShopSpiralHookRule:
    """Confirmed end-hook practice for spirals: the bend angle and the tail per bar size."""
    rule_id: str
    verified_by: str
    verified_on: str
    source: str
    angle_deg: int
    tail_in: Dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not (self.rule_id and self.verified_by and self.verified_on and self.source):
            raise ValueError("a shop spiral hook rule needs rule_id, verified_by, verified_on and source")

    def tail_for(self, bar_size: str) -> Optional[float]:
        return self.tail_in.get(str(bar_size or "").strip())


@dataclass(frozen=True)
class ShopSpiralTurnsRule:
    """Confirmed finishing-turns practice. ``applies_when`` is the only case it may speak for."""
    rule_id: str
    verified_by: str
    verified_on: str
    source: str
    turns_each_end: float
    applies_when: str = "drawing_silent"

    def __post_init__(self) -> None:
        if not (self.rule_id and self.verified_by and self.verified_on and self.source):
            raise ValueError("a shop spiral turns rule needs rule_id, verified_by, verified_on and source")


# "#5 = 5 hook, #4 bar = 4.5 hook, #3 bar = 4.0 hook ... a 4.5'' hook thats bent 135 degrees"
VERIFIED_SPIRAL_HOOK_RULES: Tuple[ShopSpiralHookRule, ...] = (
    ShopSpiralHookRule(rule_id="VISTA-SPIRAL-HOOK-001", verified_by=_BY, verified_on="2026-11-18", source=_SOURCE,
                       angle_deg=135, tail_in={"#3": 4.0, "#4": 4.5, "#5": 5.0}),
)
# "2 turns top and bottom"
VERIFIED_SPIRAL_TURNS_RULES: Tuple[ShopSpiralTurnsRule, ...] = (
    ShopSpiralTurnsRule(rule_id="VISTA-SPIRAL-TURNS-001", verified_by=_BY, verified_on="2026-11-18", source=_SOURCE,
                        turns_each_end=2.0),
)


def verified_hook_rule() -> Optional[ShopSpiralHookRule]:
    return VERIFIED_SPIRAL_HOOK_RULES[0] if VERIFIED_SPIRAL_HOOK_RULES else None


def verified_turns_rule() -> Optional[ShopSpiralTurnsRule]:
    return VERIFIED_SPIRAL_TURNS_RULES[0] if VERIFIED_SPIRAL_TURNS_RULES else None


_ANGLE_RE = re.compile(r"\b(90|135|180)\s*(?:°|deg(?:ree)?s?)?", re.I)
_QUOTED_RE = re.compile(r'\("(.+?)"\)')


def _turns(height_in: float, pitch_in: float, each_end: float) -> int:
    return int(math.ceil(height_in / pitch_in + 2.0 * each_end))


def describe(row: Any, contract: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The spiral row's finishing geometry, or None for any other row."""
    g = (lambda k: getattr(row, k, None)) if not isinstance(row, dict) else row.get
    if str(g("shape")) != "SPI":
        return None
    try:
        height, od, pitch = float(g("leg_a_in")), float(g("leg_b_in")), float(g("leg_c_in"))
        body = float(g("length_in"))
    except (TypeError, ValueError):
        return None
    if pitch <= 0 or od <= 0:
        return None
    size = str(g("size") or "")
    pv = (contract.get("provenance") or {}).get("spiral_end_turns") or {}
    each_end = float(pv.get("value") if pv.get("value") not in (None, "") else 2.0)
    source = "drawing" if str(pv.get("class")) == "OBSERVED" else "engine_default"
    total = _turns(height, pitch, each_end)

    # End hook: printed on the drawing or not (the bridge's spiral_end_hook finding).
    hook_note = next((a for a in contract.get("assumptions") or [] if a.get("field") == "spiral_end_hook"), None)
    text = ""
    if hook_note:
        m = _QUOTED_RE.search(str(hook_note.get("why") or ""))
        text = m.group(1) if m else str(hook_note.get("why") or "")
    angle = _ANGLE_RE.search(text)
    hook: Dict[str, Any] = {"printed": bool(hook_note), "text": text or None,
                            "angle_deg": int(angle.group(1)) if angle else None,
                            "tail_in": None, "tail_source": None, "rule_id": None, "allowance_in": 0.0}
    questions: List[str] = []
    rule = verified_hook_rule()
    if hook_note:
        tail = rule.tail_for(size) if rule else None
        printed_angle = hook["angle_deg"]
        if tail is not None and (printed_angle in (None, rule.angle_deg)):
            hook.update(tail_in=tail, tail_source="verified_shop_rule", rule_id=rule.rule_id, allowance_in=2.0 * tail)
            questions.append(f"The drawing prints the end hook; its tail length is not read from the drawing. "
                             f"{tail:g}\" each end is the shop rule {rule.rule_id}. Does the drawing's hook "
                             f"dimension agree?")
        else:
            hook["tail_source"] = "not_established"
            questions.append(f"The drawing prints an end hook on a {size or 'spiral'} bar; no confirmed tail "
                             f"length covers it. What is the hook tail?")

    out: Dict[str, Any] = {
        "bar_size": size, "pitch_in": pitch, "od_in": od, "height_in": height,
        "active_turns": height / pitch,
        "finishing_turns_each_end": {"value": each_end, "source": source},
        "total_turns": total, "body_length_in": body,
        "hook": hook, "length_with_hooks_in": body + hook["allowance_in"],
    }
    trule = verified_turns_rule()
    if trule:
        shop_total = _turns(height, pitch, trule.turns_each_end)
        differs = source == "drawing" and abs(each_end - trule.turns_each_end) > 1e-6
        shop_body = shop_total * math.pi * od
        out["shop_practice"] = {
            "rule_id": trule.rule_id, "turns_each_end": trule.turns_each_end, "total_turns": shop_total,
            "body_length_in": shop_body, "length_with_hooks_in": shop_body + hook["allowance_in"],
            "differs_from_drawing": differs, "agrees_with_default": source != "drawing"
            and abs(each_end - trule.turns_each_end) < 1e-6,
            "applied": False,                 # a printed count is never replaced; a default is only named
        }
        if differs:
            questions.append(f"The drawing prints {each_end:g} finishing turns each end; shop practice "
                             f"({trule.rule_id}) is {trule.turns_each_end:g}. The printed {each_end:g} is used. "
                             f"Which governs on this job?")
    out["open_questions"] = questions
    return out


def summary_line(f: Dict[str, Any]) -> str:
    """One review line for the row: the parts, their sources, and what is open."""
    from vistadetail.engine.schema import fmt_inches
    ft = f["finishing_turns_each_end"]
    src = "printed on the drawing" if ft["source"] == "drawing" else "not on the drawing; engine default"
    parts = [f"spiral finish: {f['active_turns']:.2f} active turns ({fmt_inches(f['height_in'])} at "
             f"{f['pitch_in']:g}\" pitch) + {ft['value']:g} finishing turns each end ({src}) = "
             f"{f['total_turns']} turns x pi x {fmt_inches(f['od_in'])} OD = {fmt_inches(f['body_length_in'])}"]
    h = f["hook"]
    if h["printed"] and h["tail_in"] is not None:
        parts.append(f"end hooks printed ({h['angle_deg'] or '?'} deg): tail {h['tail_in']:g}\" each end from shop rule "
                     f"{h['rule_id']} adds {h['allowance_in']:g}\" = {fmt_inches(f['length_with_hooks_in'])}")
    elif h["printed"]:
        parts.append("end hooks printed: no confirmed tail length for this bar size, none added")
    s = f.get("shop_practice")
    if s and s["differs_from_drawing"]:
        parts.append(f"shop practice {s['rule_id']} is {s['turns_each_end']:g} finishing turns each end = "
                     f"{s['total_turns']} turns = {fmt_inches(s['body_length_in'])}"
                     + (f" ({fmt_inches(s['length_with_hooks_in'])} with hooks)" if h["allowance_in"] else "")
                     + "; NOT applied, the drawing's count is used")
    elif s and s["agrees_with_default"]:
        parts.append(f"the default equals shop practice {s['rule_id']}; the drawing states no finishing turns")
    return "; ".join(parts)
