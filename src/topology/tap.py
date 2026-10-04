"""
In-memory topology tap for real parametric generation.

`EngineRowTap` is a plain callable observer. Something OUTSIDE this package
registers it with the engine adapter's read-only observer hook. In production
that hook list is empty. Each `VistaTemplateSolver.solve()` then hands the tap
the exact BarRow objects that are about to enter `_bar_row_to_callout()`. The
tap captures them losslessly (from_bar_row) before the adapter narrows them.

Boundaries:
- In-memory only. Nothing is persisted, exported, or added to BarRecord.
- Observes; never feeds back. The adapter ignores the tap's return value and
  swallows its exceptions.
- Imports nothing from the production pipeline (dependency-injected).

TECHNICAL IDENTITY — execution-local, NOT a reinforcement-family identity:
    exec:<generation>:<plan_code>:<source_rule>:<rule_ordinal>:<row_index>
- generation   order of solve() calls seen by THIS tap instance (1, 2, …)
- rule_ordinal 0-based position of the row among rows from the same source_rule
- row_index    0-based position in the engine's barlist output
It is deterministic for identical inputs and solve order in one run. It does
NOT survive input changes, revisions, renumbering or a different run, and must
not be persisted as a physical identity. (The vendored engine has no
`rule_mark`; see from_bar_row.)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

from .from_bar_row import EngineRowCapture, capture_barlist

TECHNICAL_KEY_SCOPE = "execution-local technical identity (not a reinforcement-family identity)"


@dataclass
class EngineGeneration:
    """One engine run (one solve() call) as seen at the adapter boundary."""
    generation: int
    plan_code: str
    template: str
    inputs: Dict[str, Any]
    captures: List[EngineRowCapture]
    technical_keys: List[str]
    key_scope: str = TECHNICAL_KEY_SCOPE

    def by_key(self) -> Dict[str, EngineRowCapture]:
        return dict(zip(self.technical_keys, self.captures))


def technical_keys(plan_code: str, generation: int, captures: List[EngineRowCapture]) -> List[str]:
    seen: Dict[str, int] = {}
    keys = []
    for c in captures:
        rule = c.source_rule or "<no-rule>"
        ordinal = seen.get(rule, 0)
        seen[rule] = ordinal + 1
        keys.append(f"exec:{generation}:{plan_code}:{rule}:{ordinal}:{c.index}")
    return keys


@dataclass
class EngineRowTap:
    """Callable observer: `tap(event)` with the adapter's event dict
    {plan_code, template, inputs, rows}."""
    generations: List[EngineGeneration] = field(default_factory=list)

    def __call__(self, event: Dict[str, Any]) -> None:
        n = len(self.generations) + 1
        captures = capture_barlist(event["rows"], template=event["template"])
        self.generations.append(EngineGeneration(
            generation=n,
            plan_code=event["plan_code"],
            template=event["template"],
            inputs=dict(event.get("inputs") or {}),
            captures=captures,
            technical_keys=technical_keys(event["plan_code"], n, captures),
        ))
