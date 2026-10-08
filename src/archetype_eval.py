"""
Archetype closed-loop evaluation.

Proves the central thesis for archetype-matched structures: given a handful of
correctly-extracted PARAMETERS, the deterministic vistadetail engine reproduces
the gold fabricator barlist — including bars that never appear on the drawing
(e.g. a drilled-shaft cage's "rack brace") and dimensions derived by cover /
deduction math that pure Vision extraction cannot recover.

For each ArchetypeCase this harness:
  1. Loads the engine template by name (TEMPLATE_REGISTRY).
  2. Runs generate_barlist(params) — the SAME deterministic path the
     vista_engine_adapter solvers use, and the same `_apply_numeric_marks`
     convention the gold barlists were generated with.
  3. Extracts qty/size signatures from the generated barlist AND from the gold
     barlist PDF (reusing the regression scorer for an apples-to-apples number).
  4. Scores qty/size precision / recall / F1, and reports how many rows the
     bend-dimension gate flagged.

This isolates PARAMETER-extraction error (the VLM's remaining job) from
COMPUTATION error (already correct in the engine): if a case scores < 1.0 here
with correct params, the template or the gold has a real gap worth fixing.

No API calls, no PDF rendering of inputs — pure deterministic, fast.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, cast

from .regression import _counter_prf, _extract_expected_signatures

logger = logging.getLogger(__name__)

# Repo root: src/archetype_eval.py → parent.parent
REPO_ROOT = Path(__file__).resolve().parent.parent


class _NullLog:
    """Silent ReasoningLogger stand-in. The engine narrates its reasoning; for
    a batch eval we discard it. Any method name resolves to a no-op."""

    def __getattr__(self, _name: str):
        def _noop(*_a: Any, **_k: Any) -> None:
            return None

        return _noop


@dataclass
class ArchetypeCase:
    """One (template + params + gold) triple to verify the engine against."""

    label: str
    template_name: str          # key into TEMPLATE_REGISTRY (== template.name)
    params: Dict[str, Any]      # raw inputs for the template's InputFields
    gold_pdf: str               # path to gold barlist (relative to repo root or absolute)


def _gen_signatures(bars: List[Any]) -> Tuple[Counter, Set[str]]:
    """Build (qty, '#size') multiset + mark set from generated BarRow objects,
    matching how the regression scorer reads predicted barlists."""
    qty_size: Counter = Counter()
    marks: Set[str] = set()
    for b in bars:
        size = str(getattr(b, "size", "") or "").strip().upper().replace(" ", "")
        try:
            qty = int(getattr(b, "qty", 0) or 0)
        except Exception:
            qty = 0
        if size and qty:
            qty_size[(qty, size)] += 1
        mark = str(getattr(b, "mark", "") or "").strip().upper()
        if mark and mark not in {"AUTO", "NAN"}:
            marks.add(mark)
    return qty_size, marks


def _bend_dim_flags(bars: List[Any]) -> int:
    """Count rows the bend-dimension gate flagged (column invalid for type)."""
    return sum(
        1 for b in bars if "bend-dim mismatch" in str(getattr(b, "review_flag", "") or "")
    )


def _fmt_counter(c: Counter) -> str:
    """Compact human-readable signature multiset, e.g. '6x#4;10x#4;2x#4(*2)'."""
    parts = []
    for (qty, size), n in sorted(c.items()):
        token = f"{qty}x{size}"
        parts.append(f"{token}(*{n})" if n > 1 else token)
    return ";".join(parts)


def evaluate_archetype_case(case: ArchetypeCase) -> Dict[str, Any]:
    """Run one case through the engine and score it against its gold barlist."""
    from vistadetail.engine.calculator import generate_barlist
    from vistadetail.engine.templates import TEMPLATE_REGISTRY

    result: Dict[str, Any] = {
        "label": case.label,
        "template": case.template_name,
        "gold_pdf": case.gold_pdf,
        "status": "ok",
        "gen_rows": 0,
        "gen_qty_size_items": 0,
        "gold_qty_size_items": 0,
        "qty_size_precision": 0.0,
        "qty_size_recall": 0.0,
        "qty_size_f1": 0.0,
        "bend_dim_flagged": 0,
        "gen_signatures": "",
        "gold_signatures": "",
        "error": "",
    }

    template = TEMPLATE_REGISTRY.get(case.template_name)
    if template is None:
        result["status"] = "unknown_template"
        result["error"] = f"'{case.template_name}' not in TEMPLATE_REGISTRY"
        return result

    try:
        # _NullLog is an intentional duck-typed ReasoningLogger stand-in.
        bars = generate_barlist(template, dict(case.params), cast(Any, _NullLog()), call_ai=False)
    except Exception as exc:  # noqa: BLE001 — surface engine failures as status
        result["status"] = "engine_error"
        result["error"] = str(exc)[:300]
        return result

    gen_counter, _gen_marks = _gen_signatures(bars)

    gold_path = Path(case.gold_pdf)
    if not gold_path.is_absolute():
        gold_path = REPO_ROOT / case.gold_pdf
    if not gold_path.exists():
        result["status"] = "gold_missing"
        result["error"] = f"gold not found: {gold_path}"
        result["gen_rows"] = len(bars)
        result["gen_signatures"] = _fmt_counter(gen_counter)
        return result

    try:
        exp_counter, _exp_marks = _extract_expected_signatures(gold_path)
    except Exception as exc:  # noqa: BLE001
        result["status"] = "gold_read_failed"
        result["error"] = str(exc)[:300]
        return result

    _, gen_items, exp_items, prec, rec, f1 = _counter_prf(gen_counter, exp_counter)
    result.update(
        {
            "gen_rows": len(bars),
            "gen_qty_size_items": gen_items,
            "gold_qty_size_items": exp_items,
            "qty_size_precision": round(prec, 4),
            "qty_size_recall": round(rec, 4),
            "qty_size_f1": round(f1, 4),
            "bend_dim_flagged": _bend_dim_flags(bars),
            "gen_signatures": _fmt_counter(gen_counter),
            "gold_signatures": _fmt_counter(exp_counter),
        }
    )
    if exp_items == 0:
        # Gold PDF had no parseable qty/size signatures — cannot score this case.
        result["status"] = "no_gold_signatures"
    return result


# ---------------------------------------------------------------------------
# Seed cases — parameters read directly from the input drawings, gold barlists
# are the matching ../barlistexpected/*.pdf. Extend as more archetypes are
# parameter-mapped.
# ---------------------------------------------------------------------------

DEFAULT_CASES: List[ArchetypeCase] = [
    ArchetypeCase(
        label="equipment_pad__1.s3.concrete.pad",
        template_name="Equipment Pad",
        # Drawing: 8'-6" x 4'-1" pad, 6" thick, #4 @ 12 o.c.
        params={
            "pad_length_ft": 8.5,
            "pad_width_ft": 4.0 + 1.0 / 12.0,  # 4'-1"
            "pad_thickness_in": 6.0,
            "has_vertical_dowels": 0.0,
        },
        gold_pdf="data/gold/barlistexpected/1.s3.concrete.pad.barlist.pdf",
    ),
    ArchetypeCase(
        label="cage__5ft.tall.3ft.wide.rings16oc",
        template_name="Circular Cage",
        # Drawing: 5 ft deep, 3 ft wide hole; 4 #5 verts; rings #5 @ 16 o.c.
        # (Upstream Circular Cage, re-vendored 2026-10-08; it replaced the old
        # "Drilled Shaft Cage" template and takes the ring size explicitly.)
        params={
            "cage_depth_ft": 5.0,
            "hole_diameter_ft": 3.0,
            "vert_bar_size": "#5",
            "vert_count": 4.0,
            "ring_bar_size": "#5",
            "ring_spacing_in": 16.0,
            "transverse_type": "T3 Rings",
        },
        gold_pdf="data/gold/barlistexpected/cage.example.barlist.5ft.tall.3ft.wide.rings16oc.pdf",
    ),
    ArchetypeCase(
        label="catch_basin__yara.port.hueneme",
        template_name="Catch Basin (Draft)",
        # Drawing: 13'-2" x 7'-0" x ~4'-9"; walls 18"; floor #8@10 T&B EW;
        # verts #8@10 EF; horiz #6@12 EF (yara_params.json).
        # Gold is Dane's barlist TRANSCRIPTION (unverified — see the CSV);
        # the template is v0.1-DRAFT, so this case MEASURES the convention
        # gap (A1-A11) rather than asserting success.
        params={
            "outside_length_ft": 13.167,
            "outside_width_ft": 7.0,
            "overall_height_ft": 4.75,
            "wall_thickness_in": 18.0,
            "floor_thickness_in": 12.0,
            "floor_bar_size": "#8",
            "floor_spacing_in": 10.0,
            "wall_vert_size": "#8",
            "wall_vert_spacing_in": 10.0,
            "wall_horiz_size": "#6",
            "wall_horiz_spacing_in": 12.0,
            "mat_hook_return_in": 24.0,
            "wall_horiz_return_in": 42.0,
            "vert_foot_in": 18.0,
        },
        gold_pdf="data/gold/yara/dane_barlist_TRANSCRIBED_UNVERIFIED.csv",
    ),
]


def run_archetype_eval(
    out_dir: Path, cases: Optional[List[ArchetypeCase]] = None
) -> List[Dict[str, Any]]:
    """Evaluate all cases, write archetype_eval.csv, return the per-case rows."""
    import pandas as pd

    cases = cases if cases is not None else DEFAULT_CASES
    rows = [evaluate_archetype_case(c) for c in cases]

    out_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(out_dir / "archetype_eval.csv", index=False)

    for r in rows:
        logger.info(
            "archetype_eval: %s status=%s f1=%.3f gen=[%s] gold=[%s]",
            r["label"], r["status"], r["qty_size_f1"],
            r["gen_signatures"], r["gold_signatures"],
        )
    return rows


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    import json

    out = REPO_ROOT / "out" / "archetype_eval"
    results = run_archetype_eval(out)
    print(json.dumps(results, indent=2))
