"""
Lossless side-channel: vendored-engine BarRow → topology Piece.

READ-ONLY CAPTURE, NOT A CALCULATOR.
- Every field the BarRow actually has is copied exactly (`raw`), and mapped onto
  a topology Piece without reinterpretation:
    shape token  → Piece.shape_code, verbatim ("S", "L13", "Rng", …)
    leg_<x>_in   → Piece.legs[<X>], for every leg field present and not None
                   (0.0 is kept; only None means "absent")
    length_in    → Piece.length
  Display text uses the BarRow's own `*_ft_in` formatters (the engine's own
  convention). The exact numeric values stay in `raw`.
- No bend deductions, no shape inference from notes, no reconstruction of
  missing dimensions, and no mapping onto the production adapter's vocabulary.
- Fields the source does not have are NOT invented (e.g. no H leg, no
  rule_mark). Their absence is reported in `missing`.
- The capture never feeds back into production. Nothing in src/ outside
  src/topology imports this module, and it imports nothing from the pipeline
  or the engine: BarRow is read by duck typing over its dataclass fields.

The Piece model has one shape slot, so the engine's bend type is carried on
the capture record (`bend_type`) and in `raw`, next to the Piece.
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

from .model import Evidence, EvidenceKind, Piece

_LEG_FIELD = re.compile(r"^leg_([a-z])_in$")

# Identity fields worth reporting when a BarRow class lacks them. Their absence
# is a property of the vendored engine copy, not of the bar.
_EXPECTED_IDENTITY_FIELDS = {
    "source_rule": "rule that produced the row",
    "rule_mark": ("rule-local stable mark; exists in RebarGenerator's engine, "
                  "absent from this vendored copy (engine drift)"),
}


@dataclass
class EngineRowCapture:
    """One BarRow captured losslessly, plus its topology Piece view."""
    template: str
    index: int                       # position in the engine's barlist output
    piece: Piece
    bend_type: str                   # verbatim BarRow.bend_type ("" when blank)
    source_rule: Optional[str]       # None only if the BarRow class has no such field
    raw: Dict[str, Any]              # every BarRow dataclass field, exact values
    missing: Dict[str, str] = field(default_factory=dict)  # field → why it's absent

    @property
    def rule_key(self) -> Optional[str]:
        """Best available rule-level identity: (source_rule, order within that rule).
        Coarse: it is NOT a stable family key across input changes."""
        return self.raw.get("source_rule") or None


def _fmt(row: Any, name: str, value: Optional[float]) -> Optional[str]:
    """Format with the row's own `<name>_ft_in` property when it exists."""
    if value is None:
        return None
    prop = getattr(type(row), f"{name}_ft_in", None)
    if isinstance(prop, property):
        return getattr(row, f"{name}_ft_in")
    return repr(value)  # no engine formatter available: keep exact text


def capture_bar_row(row: Any, *, template: str, index: int) -> EngineRowCapture:
    if not dataclasses.is_dataclass(row):
        raise TypeError("capture_bar_row expects an engine BarRow dataclass instance")
    names = [f.name for f in dataclasses.fields(row)]
    raw = {n: getattr(row, n) for n in names}

    legs: Dict[str, str] = {}
    for n in names:
        m = _LEG_FIELD.match(n)
        if m and raw[n] is not None:
            legs[m.group(1).upper()] = _fmt(row, n[:-3], raw[n])

    missing = {k: why for k, why in _EXPECTED_IDENTITY_FIELDS.items() if k not in raw}
    source_rule = raw.get("source_rule") if "source_rule" in raw else None
    family_id = f"engine_rule:{source_rule or '<unknown>'}"

    def ev(field_name: str) -> List[Evidence]:
        return [Evidence(EvidenceKind.RULE, None,
                         f"vendored engine BarRow.{field_name} "
                         f"(template {template}, rule {source_rule or '?'}, row {index})")]

    evidence = {
        "mark": ev("mark"), "bar_size": ev("size"), "qty": ev("qty"),
        "length": ev("length_in"), "shape_code": ev("shape"),
        "legs": ev("leg_*_in"),
    }
    for meta in ("notes", "ref", "review_flag"):
        if raw.get(meta):
            evidence[meta] = [Evidence(EvidenceKind.RULE, None, f"BarRow.{meta}: {raw[meta]}")]

    piece = Piece(
        piece_id=f"{template}#{index}",
        family_id=family_id,
        mark=str(raw.get("mark", "")),
        bar_size=raw.get("size"),
        qty=raw.get("qty"),
        length=_fmt(row, "length", raw.get("length_in")),
        legs=legs,
        shape_code=raw.get("shape"),
        evidence=evidence,
    )
    return EngineRowCapture(template=template, index=index, piece=piece,
                            bend_type=str(raw.get("bend_type", "") or ""),
                            source_rule=source_rule, raw=raw, missing=missing)


def capture_barlist(rows: Iterable[Any], *, template: str) -> List[EngineRowCapture]:
    """Capture every row of one engine barlist, in engine order."""
    return [capture_bar_row(r, template=template, index=i) for i, r in enumerate(rows)]
