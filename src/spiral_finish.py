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
  * the hook rule gives a tail only for the bar sizes confirmed (#3 4", #4 4 1/2", #5 5", bent
    135 deg), never for another size or a different printed angle. When it covers a printed end
    hook, the two tails are part of the spiral's length (``apply_hook_rule``);
  * the finishing-turns rule is Vista's confirmed MVP convention (owner, 2026-11-22): 2 each end
    always builds the spiral (``apply_turns_convention``). A different count printed on the
    drawing is kept as evidence on the provenance (``printed``) and the cut waits for an
    authorized reviewer (cage_engine.fabrication_withheld). It is never silently overridden.
Finishing turns, laps and hook tails are separate parameters; neither rule touches the others.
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
    applies_when: str = "always"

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


TURNS_FIELD = "spiral_end_turns"
HOOK_FIELD = "spiral_end_hook"


def apply_turns_convention(inputs: Dict[str, Any], provenance: Dict[str, Any],
                           assumptions: List[Dict[str, Any]]) -> bool:
    """Build the spiral on the confirmed finishing-turns convention. False when no rule is recorded.

    The drawing's own statement is kept, not lost: a printed count that differs (or one the
    reader could not settle) goes on ``provenance[...]["printed"]``; a printed count equal to
    the convention stays the drawing's OBSERVED fact with the rule id beside it.
    """
    rule = verified_turns_rule()
    if rule is None:
        return False
    prior = provenance.get(TURNS_FIELD) if TURNS_FIELD in inputs else None
    unsettled = [a for a in assumptions if a.get("field") == TURNS_FIELD and a.get("class") == "UNRESOLVED"]
    rec: Dict[str, Any] = {
        "class": "COMPANY_STANDARD", "value": rule.turns_each_end, "rule_id": rule.rule_id,
        "value_origin": "shop_rule",
        "evidence": f"shop convention {rule.rule_id}: {rule.turns_each_end:g} finishing turns each end "
                    f"({rule.verified_by}, {rule.verified_on})"}
    if prior is not None:
        try:
            printed: Optional[float] = float(prior.get("value"))
        except (TypeError, ValueError):
            printed = None
        if printed is not None and abs(printed - rule.turns_each_end) < 1e-6 and prior.get("class") == "OBSERVED":
            prior["rule_id"] = rule.rule_id
            return True
        rec["printed"] = {"value": printed, "class": prior.get("class"), "evidence": prior.get("evidence")}
    elif unsettled:
        rec["printed"] = {"value": None, "class": "UNRESOLVED", "evidence": unsettled[0].get("why")}
    inputs[TURNS_FIELD] = rule.turns_each_end
    provenance[TURNS_FIELD] = rec
    return True


# Rack-brace legs on spiral cages (owner, 2026-11-22). The estimator's sheets show 1'-0" legs on
# every ring cage and 2'-0" on every spiral pier; what sets the leg (spiral vs hoops, cage height,
# diameter, the job) is not confirmed. Spiral cages show 2'-0" as an estimate and the cut is held
# (cage_engine.fabrication_withheld). Not a shop rule: no rule_id, nothing releases it but a reviewer.
BRACE_LEG_FIELD = "brace_leg_in"
SPIRAL_BRACE_LEG_IN = 24.0
SPIRAL_BRACE_WHY = ("spiral cage: rack-brace legs estimated at 2'-0\" as on the estimator's spiral-pier sheets "
                    "(ring cages use 1'-0\"); the rule that sets the leg length (spiral vs hoops, cage height, "
                    "diameter or job) is not confirmed")


def apply_spiral_brace_estimate(inputs: Dict[str, Any], provenance: Dict[str, Any],
                                assumptions: List[Dict[str, Any]]) -> None:
    """Spiral cage whose brace leg is still the engine default: show the 2'-0" estimate instead."""
    pv = provenance.get(BRACE_LEG_FIELD) or {}
    if BRACE_LEG_FIELD in inputs and not pv.get("assumed"):
        return                                    # a brace leg the drawing (or a reviewer) states is kept
    inputs[BRACE_LEG_FIELD] = SPIRAL_BRACE_LEG_IN
    provenance[BRACE_LEG_FIELD] = {"class": "COMPANY_STANDARD", "value": SPIRAL_BRACE_LEG_IN, "assumed": True,
                                   "value_origin": "spiral_estimate", "evidence": SPIRAL_BRACE_WHY}
    for a in assumptions:
        if a.get("field") == BRACE_LEG_FIELD:
            a.update(value=SPIRAL_BRACE_LEG_IN, why=SPIRAL_BRACE_WHY)


def apply_hook_rule(row: Any, contract: Dict[str, Any]) -> Any:
    """A printed spiral end hook the confirmed rule covers becomes part of the spiral's length.

    Returns the row with two tails added, and records the parts on the contract (body, tail,
    rule) so the review line can show them apart. A hook the rule does not cover (another bar
    size, another printed angle) is left as it was: the row stays withheld as unmodelled.
    """
    import dataclasses
    if str(getattr(row, "shape", "")) != "SPI":
        return row
    note = next((a for a in contract.get("assumptions") or [] if a.get("field") == HOOK_FIELD), None)
    rule = verified_hook_rule()
    if note is None or rule is None:
        return row
    text = str(note.get("why") or "")
    m = _QUOTED_RE.search(text)
    printed_text = m.group(1) if m else text
    angle = _ANGLE_RE.search(printed_text)
    tail = rule.tail_for(str(getattr(row, "size", "") or ""))
    if tail is None or (angle and int(angle.group(1)) != rule.angle_deg):
        return row
    body = float(row.length_in)
    note.update(modelled_by=rule.rule_id, tail_in=tail)
    contract.setdefault("provenance", {})[HOOK_FIELD] = {
        "class": "COMPANY_STANDARD", "value": tail, "rule_id": rule.rule_id, "value_origin": "shop_rule",
        "angle_deg": rule.angle_deg, "body_in": body, "allowance_in": 2.0 * tail, "printed": printed_text,
        "evidence": f"shop rule {rule.rule_id}: {rule.angle_deg} deg hook, tail {tail:g}\" each end "
                    f"({rule.verified_by}, {rule.verified_on})"}
    return dataclasses.replace(row, length_in=body + 2.0 * tail)


def _turns(height_in: float, pitch_in: float, each_end: float) -> int:
    return int(math.ceil(height_in / pitch_in + 2.0 * each_end))


def describe(row: Any, contract: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The spiral row's finishing geometry, or None for any other row."""
    g = (lambda k: getattr(row, k, None)) if not isinstance(row, dict) else row.get
    if str(g("shape")) != "SPI":
        return None
    try:
        height, od, pitch = float(g("leg_a_in")), float(g("leg_b_in")), float(g("leg_c_in"))
        length = float(g("length_in"))
    except (TypeError, ValueError):
        return None
    hook_pv = (contract.get("provenance") or {}).get(HOOK_FIELD) or {}
    body = float(hook_pv["body_in"]) if hook_pv.get("body_in") is not None else length
    if pitch <= 0 or od <= 0:
        return None
    size = str(g("size") or "")
    pv = (contract.get("provenance") or {}).get("spiral_end_turns") or {}
    each_end = float(pv.get("value") if pv.get("value") not in (None, "") else 2.0)
    if pv.get("value_origin") == "shop_rule" or (pv.get("rule_id") and str(pv.get("class")) != "OBSERVED"):
        source = "shop_convention"
    elif str(pv.get("class")) == "OBSERVED":
        source = "drawing"
    else:
        source = "engine_default"
    printed = pv.get("printed")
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
            hook.update(tail_in=tail, tail_source="verified_shop_rule", rule_id=rule.rule_id, allowance_in=2.0 * tail,
                        in_length=bool(hook_pv.get("body_in") is not None))
        else:
            hook["tail_source"] = "not_established"
            questions.append(f"The drawing prints an end hook on a {size or 'spiral'} bar; no confirmed tail "
                             f"length covers it. What is the hook tail?")

    out: Dict[str, Any] = {
        "bar_size": size, "pitch_in": pitch, "od_in": od, "height_in": height,
        "active_turns": height / pitch,
        "finishing_turns_each_end": {"value": each_end, "source": source,
                                     **({"printed": dict(printed)} if printed else {})},
        "total_turns": total, "body_length_in": body,
        "hook": hook, "length_with_hooks_in": body + hook["allowance_in"],
    }
    trule = verified_turns_rule()
    if trule:
        shop_total = _turns(height, pitch, trule.turns_each_end)
        differs = bool(printed) or (source == "drawing" and abs(each_end - trule.turns_each_end) > 1e-6)
        shop_body = shop_total * math.pi * od
        out["shop_practice"] = {
            "rule_id": trule.rule_id, "turns_each_end": trule.turns_each_end, "total_turns": shop_total,
            "body_length_in": shop_body, "length_with_hooks_in": shop_body + hook["allowance_in"],
            "differs_from_drawing": differs, "agrees_with_default": source != "drawing"
            and abs(each_end - trule.turns_each_end) < 1e-6,
            "applied": source == "shop_convention",
        }
        if printed:
            shown = f"{printed['value']:g}" if printed.get("value") is not None else "conflicting counts"
            questions.append(f"The drawing prints {shown} finishing turns each end; the shop convention "
                             f"{trule.rule_id} ({trule.turns_each_end:g}) builds the spiral. An authorized "
                             f"reviewer confirms the convention for this job before the cut is released.")
    out["open_questions"] = questions
    return out


def summary_line(f: Dict[str, Any]) -> str:
    """One review line for the row: the parts, their sources, and what is open."""
    from vistadetail.engine.schema import fmt_inches
    ft = f["finishing_turns_each_end"]
    src = {"drawing": "printed on the drawing", "shop_convention": f"shop convention {(f.get('shop_practice') or {}).get('rule_id', '')}".strip(),
           "engine_default": "not on the drawing; engine default"}[ft["source"]]
    parts = [f"spiral finish: {f['active_turns']:.2f} active turns ({fmt_inches(f['height_in'])} at "
             f"{f['pitch_in']:g}\" pitch) + {ft['value']:g} finishing turns each end ({src}) = "
             f"{f['total_turns']} turns x pi x {fmt_inches(f['od_in'])} OD = {fmt_inches(f['body_length_in'])}"]
    h = f["hook"]
    if h["printed"] and h["tail_in"] is not None:
        parts.append(f"end hooks printed ({h['angle_deg'] or '?'} deg): tail {h['tail_in']:g}\" each end from shop rule "
                     f"{h['rule_id']} adds {h['allowance_in']:g}\" = {fmt_inches(f['length_with_hooks_in'])}"
                     + (" (included in the length)" if h.get("in_length") else ""))
    elif h["printed"]:
        parts.append("end hooks printed: no confirmed tail length for this bar size, none added")
    pr = ft.get("printed")
    if pr:
        shown = f"{pr['value']:g}" if pr.get("value") is not None else "conflicting counts"
        parts.append(f"the drawing prints {shown} finishing turns each end ({pr.get('class')}); kept as evidence, "
                     f"awaiting an authorized reviewer")
    return "; ".join(parts)
