"""
Upstream-parity barlist pipeline for templates PRO routes to the Classic engine.

WHY THIS EXISTS
---------------
VistaProgram vendors an older snapshot of RebarGenerator's ``vistadetail``
engine. Its ``calculator.generate_barlist`` post-processing has drifted from
upstream (mark numbering, rule_mark capture, merge key, empty-row drop,
structure count, 60'-0" stock gate). Re-vendoring the whole calculator would
renumber the marks of every other PRO template, so it is out of scope.

For templates listed in ``UPSTREAM_PARITY_TEMPLATES`` PRO must reproduce the
Classic (Cnstruct / RebarGenerator) barlist losslessly, so this module runs
them through the upstream post-processing, copied verbatim from
RebarGenerator ``vistadetail/engine/calculator.py`` at the commit pinned in
``vistadetail/UPSTREAM_CAGE.json``. The rule functions, template, schema and
bend chart are the re-vendored upstream files themselves. ``_apply_refs`` and
``_validate_bend_dims`` are imported from the vendored calculator because they
are byte-identical to upstream.

Parity is enforced by tests/test_cage_engine.py and tests/test_slab_classic_parity.py,
which compare this pipeline with the sibling RebarGenerator checkout when one is present.

Do not edit the copied functions here: fix upstream, then re-copy and re-pin.
"""

from __future__ import annotations

from vistadetail.engine.calculator import _apply_refs, _validate_bend_dims
from vistadetail.engine.dane_bend_types import dane_bend_type_review, to_dane_bend_type
from vistadetail.engine.gold_overrides import override_path
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.rules import RULE_REGISTRY
from vistadetail.engine.schema import BarRow
from vistadetail.engine.templates.base import BaseTemplate

UPSTREAM_COMMIT = "d6d2c41+63ea636"  # cage pin d6d2c41 + cherry-picked ring-lap input 63ea636; per-file commits in vistadetail/UPSTREAM_CAGE.json
# "Slab on Grade" (v2.5) is pinned separately in vistadetail/UPSTREAM_SLAB.json;
# upstream calculator.py is unchanged between UPSTREAM_COMMIT and that pin, so
# the post-processing below is the same for both.
UPSTREAM_PARITY_TEMPLATES = frozenset({"Circular Cage", "Rectangular Cage", "Slab on Grade", "G Inlet"})
# "G Inlet" is pinned in vistadetail/UPSTREAM_INLET.json at a later upstream commit, whose
# generate_barlist also relabels bend types (Dane 2026-10-23) right after the merge step.
# The cage and slab pins predate that step, so it runs ONLY for templates pinned at or after
# it: a slab U-bar with 1'-0" legs stays type 2 here until the slab pin itself moves.
DANE_BEND_TYPE_TEMPLATES = frozenset({"G Inlet"})


def generate_barlist_classic(
    template: BaseTemplate,
    params_raw: dict,
    log: ReasoningLogger,
) -> list[BarRow]:
    """Upstream ``generate_barlist`` (call_ai=False, store=None) for parity templates."""
    if template.name not in UPSTREAM_PARITY_TEMPLATES:
        raise ValueError(f"{template.name!r} is not an upstream-parity template")

    log.section(f"Template: {template.name}  (v{template.version})")
    log.step(f"Inputs received: {list(params_raw.keys())}")

    # Manual output does not waive the template's input contract.
    params = template.parse_and_validate(params_raw)
    log.step("All inputs validated ✓")
    log.blank()

    # Upstream honours a gold-override CSV here. The vendored override loader
    # is older than upstream's, so PRO refuses rather than load it differently.
    if override_path(template.name).exists():
        raise RuntimeError(
            f"Gold override CSV present for {template.name!r}; the PRO parity path "
            "does not load overrides (upstream loader differs). Remove it or route manually."
        )

    # A registry defect is a configuration error, not permission to emit a
    # partial schedule. Preflight before running even the first rule.
    missing = [name for name in template.rules if name not in RULE_REGISTRY]
    if missing:
        raise RuntimeError(f"Template {template.name!r} has missing rules: {', '.join(missing)}")

    # ── 2. Run rules ─────────────────────────────────────────────────────
    all_bars: list[BarRow] = []
    for rule_name in template.rules:
        rule_fn = RULE_REGISTRY[rule_name]
        log.section(rule_name)
        result = rule_fn(params, log)
        all_bars.extend(result)
        log.blank()

    # ── 3. Drop empty rows, then merge identical ones ────────────────────
    empties = [b for b in all_bars if b.qty <= 0]
    if empties:
        for b in empties:
            log.step(f"Dropped empty row: {b.mark or b.source_rule} qty={b.qty} "
                     f"({b.notes[:60] if b.notes else 'no notes'})")
        all_bars = [b for b in all_bars if b.qty > 0]

    all_bars = _merge_identical(all_bars)

    # ── 3-. Dane's bend types (2026-10-23), as upstream at the inlet pin ──
    if template.name in DANE_BEND_TYPE_TEMPLATES:
        _apply_dane_bend_types(all_bars, log)

    # ── 3a. Scale to the structure count ─────────────────────────────────
    _apply_structure_count(all_bars, params, log)

    # ── 3b. Assign numeric marks to bent bars (400-series, 500-series…) ──
    _apply_numeric_marks(all_bars)

    # ── 3c. Populate Ref column from source_rule lookup ──────────────────
    _apply_refs(all_bars)

    # ── 3d. Bend-dimension gate (deterministic) ──────────────────────────
    _validate_bend_dims(all_bars, log)

    # ── 3e. Mill-stock gate (deterministic) ──────────────────────────────
    _validate_stock_length(all_bars, log)

    # ── 6. Summary ───────────────────────────────────────────────────────
    mark_count = len({b.mark for b in all_bars})
    total_bars = sum(b.qty for b in all_bars)
    log.done(f"{mark_count} mark types, {total_bars} total bars")
    return all_bars


# ---------------------------------------------------------------------------
# Verbatim from upstream calculator.py @ UPSTREAM_COMMIT
# ---------------------------------------------------------------------------

def _apply_dane_bend_types(bars: list[BarRow], log: ReasoningLogger) -> int:
    """Relabel right-angle and long-tail U-bars to type 17. Returns the count.

    See ``bend_types.to_dane_bend_type``. Runs before the bend-dimension gate,
    which then checks the new letters against the type 17 chart.
    """
    changed = [b for b in bars if to_dane_bend_type(b)]
    if changed:
        log.step(f"Bend type 17 (Dane 10-23): {len(changed)} row(s) relabelled "
                 f"— {', '.join(b.mark or b.source_rule for b in changed)}")
    # U-bars the relabel leaves alone on purpose get a review reason instead of
    # a guessed type (mixed tails, a second tail written in C). Flag only.
    flagged = []
    relabelled = {id(b) for b in changed}
    for b in bars:
        if id(b) in relabelled:
            continue
        reason = dane_bend_type_review(b)
        if reason and reason not in (b.review_flag or ""):
            b.review_flag = f"{b.review_flag} | {reason}" if b.review_flag else reason
            flagged.append(b)
    if flagged:
        log.warn(f"Bend type 17 (Dane 10-23): {len(flagged)} U-bar row(s) left as typed "
                 f"and flagged for review — {', '.join(b.mark or b.source_rule for b in flagged)}")
    return len(changed)


def _apply_structure_count(bars: list[BarRow], params, log: ReasoningLogger) -> int:
    """Multiply every quantity by the template's structure count.

    Rules compute a single unit — the same "per unit qty" column Dane writes
    on his hand barlists — and this scales it to the job. Returns the count
    used so callers/tests can assert on it.
    """
    n = int(getattr(params, "num_structures", 1) or 1)
    if n <= 1:
        return 1
    for bar in bars:
        bar.qty *= n
    log.step(f"Structure count: x{n} units — every quantity scaled from the "
             f"per-unit barlist ({sum(b.qty for b in bars)} bars total)")
    return n


def _apply_numeric_marks(bars: list[BarRow]) -> None:
    """
    Assign sequential numeric marks to all non-straight bars, in list order.

    Bar size drives the hundreds digit: #4 → 400-series, #5 → 500-series, etc.
    Within each size, bars are numbered 0, 1, 2… in the order they appear in
    the barlist (top to bottom as the estimator sees them).

    Straight bars (shape == "Str") take the same series with an "S" prefix and
    their OWN counter per size, the way Waldo's shop sheets call them out
    (2026-09-14: "MK S600 @4oc" / "MK S601 @4oc" beside the bent 600s).
    """
    counters: dict[tuple[int, bool], int] = {}
    for bar in bars:
        # Keep the rule's own name before it is overwritten. The numeric mark
        # is positional, so it is not a stable key; rule_mark is what the
        # diagram tag layer keys zones on.
        if not bar.rule_mark:
            bar.rule_mark = bar.mark
        try:
            size_num = int(bar.size.lstrip("#"))
        except (ValueError, AttributeError):
            continue   # unrecognised size — leave mark unchanged
        straight = bar.shape == "Str"
        n = counters.get((size_num, straight), 0)
        bar.mark = ("S" if straight else "") + str(size_num * 100 + n)
        counters[(size_num, straight)] = n + 1


# Mill stock: rebar is produced in 60'-0" lengths. Anything longer has to be
# spliced.
_MAX_STOCK_IN = 60.0 * 12.0


def _validate_stock_length(bars: list[BarRow], log: ReasoningLogger) -> int:
    """Flag any bar longer than one 60'-0" stock length. Returns the count."""
    from vistadetail.engine.schema import fmt_inches

    flagged = 0
    for bar in bars:
        if bar.length_in is None or bar.length_in <= _MAX_STOCK_IN:
            continue
        reason = (f"{fmt_inches(bar.length_in)} exceeds the 60'-0\" mill stock "
                  f"length — needs a lap splice")
        bar.review_flag = (
            f"{bar.review_flag} | {reason}" if bar.review_flag else reason
        )
        flagged += 1

    if flagged:
        log.warn(f"Stock-length gate flagged {flagged} bar(s) over 60'-0\" — "
                 f"these cannot be fabricated as a single piece")
    return flagged


def _merge_identical(bars: list[BarRow]) -> list[BarRow]:
    """
    Merge rows that are truly identical into one row, summing quantities.
    Preserves first-seen row order.

    Two rows are merged only when their mark, size, length, shape, bend type AND
    every stored leg dimension and provenance/review field match.
    """
    def _leg(v: float | None) -> float | None:
        return round(v, 3) if v is not None else None

    seen: dict[tuple, BarRow] = {}
    for bar in bars:
        key = (
            bar.mark, bar.size, round(bar.length_in, 3), bar.shape, bar.bend_type,
            _leg(bar.leg_a_in), _leg(bar.leg_b_in), _leg(bar.leg_c_in),
            _leg(bar.leg_d_in), _leg(bar.leg_g_in),
            _leg(bar.leg_j_in), _leg(bar.leg_k_in), _leg(bar.leg_o_in),
            _leg(bar.leg_e_in), _leg(bar.leg_f_in), _leg(bar.leg_r_in),
            bar.source_rule, bar.rule_mark, bar.ref, bar.notes, bar.review_flag,
        )
        if key in seen:
            seen[key].qty += bar.qty
        else:
            seen[key] = bar
    return list(seen.values())
