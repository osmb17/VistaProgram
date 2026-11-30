from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Tuple

import pandas as pd


def _norm(v: Any) -> str:
    return str(v or "").strip().lower()


def _sig(row: pd.Series) -> str:
    """
    Stable bar signature for addendum comparisons.

    We avoid raw row ids and instead use fabrication-critical attributes.
    Quantity is not part of this signature so we can detect quantity deltas.
    """
    parts = [
        _norm(row.get("StructureRef")) or _norm(row.get("StructureLabel")),
        _norm(row.get("BarMark")),
        _norm(row.get("BarSize")),
        _norm(row.get("BendType")) or _norm(row.get("BendChartType")),
        _norm(row.get("DimA")),
        _norm(row.get("DimB")),
        _norm(row.get("DimC")),
        _norm(row.get("DimD")),
        _norm(row.get("DimG")),
        _norm(row.get("CutLengthFinal")) or _norm(row.get("CutLength")),
        _norm(row.get("Location")),
    ]
    return "||".join(parts)


def _to_qty(v: Any) -> float:
    try:
        return float(v)
    except Exception:
        return 0.0


def build_addendum_diff(old_df: pd.DataFrame, new_df: pd.DataFrame) -> Dict[str, Any]:
    old = old_df.copy()
    new = new_df.copy()
    old["__sig__"] = old.apply(_sig, axis=1)
    new["__sig__"] = new.apply(_sig, axis=1)

    old_map: Dict[str, List[pd.Series]] = defaultdict(list)
    new_map: Dict[str, List[pd.Series]] = defaultdict(list)

    for _, row in old.iterrows():
        old_map[str(row.get("__sig__", ""))].append(row)
    for _, row in new.iterrows():
        new_map[str(row.get("__sig__", ""))].append(row)

    old_sigs = set(old_map.keys())
    new_sigs = set(new_map.keys())

    added_sigs = sorted(new_sigs - old_sigs)
    removed_sigs = sorted(old_sigs - new_sigs)
    common_sigs = sorted(old_sigs & new_sigs)

    qty_changes: List[Dict[str, Any]] = []
    for sig in common_sigs:
        old_qty = sum(_to_qty(r.get("Quantity")) for r in old_map[sig])
        new_qty = sum(_to_qty(r.get("Quantity")) for r in new_map[sig])
        if abs(old_qty - new_qty) > 1e-9:
            sample = new_map[sig][0] if new_map[sig] else old_map[sig][0]
            qty_changes.append(
                {
                    "signature": sig,
                    "structure": str(sample.get("StructureLabel") or sample.get("StructureRef") or ""),
                    "bar_mark": str(sample.get("BarMark") or ""),
                    "bar_size": str(sample.get("BarSize") or ""),
                    "old_qty": old_qty,
                    "new_qty": new_qty,
                    "delta_qty": new_qty - old_qty,
                }
            )

    return {
        "summary": {
            "signatures_added": len(added_sigs),
            "signatures_removed": len(removed_sigs),
            "signatures_qty_changed": len(qty_changes),
        },
        "details": {
            "added_signatures": added_sigs,
            "removed_signatures": removed_sigs,
            "quantity_changes": qty_changes,
        },
    }
