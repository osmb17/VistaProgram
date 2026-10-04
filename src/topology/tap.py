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
from typing import Any, Dict, List, Optional, Tuple
import uuid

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
    generation_id: str = ""          # "<tap session>:<generation>", unique per tap session

    def by_key(self) -> Dict[str, EngineRowCapture]:
        return dict(zip(self.technical_keys, self.captures))

    def row_refs(self) -> Tuple[Tuple[str, str], ...]:
        """Opaque per-row references: (generation_id, technical_key), in row order."""
        return tuple((self.generation_id, k) for k in self.technical_keys)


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
    {plan_code, template, inputs, rows, row_refs}. Fills `row_refs` (when the
    adapter offers the slot) with the same identity it records, so stamped
    `_topology_refs` resolve back to this tap's captures."""
    generations: List[EngineGeneration] = field(default_factory=list)
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def __call__(self, event: Dict[str, Any]) -> None:
        n = len(self.generations) + 1
        captures = capture_barlist(event["rows"], template=event["template"])
        gen = EngineGeneration(
            generation=n,
            plan_code=event["plan_code"],
            template=event["template"],
            inputs=dict(event.get("inputs") or {}),
            captures=captures,
            technical_keys=technical_keys(event["plan_code"], n, captures),
            generation_id=f"{self.session_id}:{n}",
        )
        self.generations.append(gen)
        # Offer the same identity to the adapter for stamping, one ref per row.
        # First observer to supply refs wins; never overwrite another's.
        if "row_refs" in event and event["row_refs"] is None:
            event["row_refs"] = gen.row_refs()

    def resolve(self, ref: Tuple[str, str]) -> Optional[EngineRowCapture]:
        """Find the capture an opaque `_topology_refs` entry points to."""
        for g in self.generations:
            if g.generation_id == ref[0]:
                return g.by_key().get(ref[1])
        return None
