"""
Core bar list generator.

generate_barlist(template, params_raw, log) → list[BarRow]

Flow:
  1. Validate raw inputs via template
  2. Run each rule function in order
  3. Assign sequential marks (H1, V1, C1…)
  4. Merge identical rows (same mark/size/length/shape)
  5. Evaluate Claude triggers; call AI for edge-case notes
  6. Optionally log run to CorrectionStore
  7. Return ordered BarRow list
"""

from __future__ import annotations

from vistadetail.engine.bend_types import validate_bar_row_dims
from vistadetail.engine.claude_assistant import call_claude_for_notes
from vistadetail.engine.gold_overrides import load_gold_override
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.rules import RULE_REGISTRY
from vistadetail.engine.schema import BarRow
from vistadetail.engine.templates.base import BaseTemplate


def generate_barlist(
    template: BaseTemplate,
    params_raw: dict,
    log: ReasoningLogger,
    *,
    call_ai: bool = True,
    store=None,           # optional CorrectionStore instance for Feature A/C logging
) -> list[BarRow]:
    """
    Run the full deterministic pipeline for one template invocation.

    Args:
        template:   loaded template instance
        params_raw: dict of raw user input values (strings / floats from Excel)
        log:        ReasoningLogger instance (writes to Excel or stdout)
        call_ai:    if False, skip the Claude annotation step

    Returns:
        Ordered list of BarRow objects ready for the BarList tab.

    Raises:
        ValueError: if any required input is missing or out of bounds.
    """
    log.section(f"Template: {template.name}  (v{template.version})")
    log.step(f"Inputs received: {list(params_raw.keys())}")

    # ── 0. Gold override check ────────────────────────────────────────────
    gold_bars = load_gold_override(template.name, log)
    if gold_bars is not None:
        # Override replaces computed output entirely — skip rules and AI
        total = sum(b.qty for b in gold_bars)
        log.done(f"{len(gold_bars)} mark types, {total} total bars  [GOLD OVERRIDE]")
        if store is not None:
            try:
                params_stub = template.parse_and_validate(params_raw)
                store.log_run(template.name, template.version,
                              params_stub.to_dict(), gold_bars)
            except Exception as exc:
                log.warn(f"CorrectionStore.log_run failed (gold override): {exc}")
        return gold_bars

    # ── 1. Validate ──────────────────────────────────────────────────────
    params = template.parse_and_validate(params_raw)
    log.step("All inputs validated ✓")
    log.blank()

    # ── 2. Run rules ─────────────────────────────────────────────────────
    all_bars: list[BarRow] = []
    for rule_name in template.rules:
        rule_fn = RULE_REGISTRY.get(rule_name)
        if rule_fn is None:
            log.warn(f"Rule '{rule_name}' not found in RULE_REGISTRY — skipped")
            continue
        log.section(rule_name)
        result = rule_fn(params, log)
        all_bars.extend(result)
        log.blank()

    # ── 3. Merge identical rows ──────────────────────────────────────────
    all_bars = _merge_identical(all_bars)

    # ── 3b. Assign numeric marks to bent bars (400-series, 500-series…) ──
    _apply_numeric_marks(all_bars)

    # ── 3c. Populate Ref column from source_rule lookup ──────────────────
    _apply_refs(all_bars)

    # ── 3d. Bend-dimension gate (deterministic) ──────────────────────────
    # Verify every populated leg column is valid for the bar's bend type per
    # the gold chart in bend_types.py. A dimension in the wrong column is a
    # silent, high-cost shop error — flag it for review rather than ship it.
    _validate_bend_dims(all_bars, log)

    # ── 4. Apply learned adjustments (Feature A) ─────────────────────────
    if store is not None:
        _apply_learned_adjustments(all_bars, template.name, store, log)

    # ── 5. Claude edge-case notes ────────────────────────────────────────
    if call_ai:
        triggers = template.evaluate_triggers(params)
        if triggers:
            log.section("REVIEWER NOTES  (AI-assisted)")
            notes = call_claude_for_notes(
                template.name, params.to_dict(), triggers
            )
            for note in notes:
                log.ai_note(note)
            log.blank()

    # ── 6. Summary ───────────────────────────────────────────────────────
    mark_count = len({b.mark for b in all_bars})
    total_bars = sum(b.qty for b in all_bars)
    log.done(f"{mark_count} mark types, {total_bars} total bars")

    # ── 7. Log run to CorrectionStore (Feature A/C) ──────────────────────
    if store is not None:
        try:
            store.log_run(template.name, template.version, params.to_dict(), all_bars)
        except Exception as exc:
            # Never let logging errors break generation, but surface them.
            log.warn(f"CorrectionStore.log_run failed: {exc}")

    return all_bars


# ---------------------------------------------------------------------------
# Post-processing helpers
# ---------------------------------------------------------------------------

def _apply_learned_adjustments(
    bars: list[BarRow],
    template_name: str,
    store,
    log: ReasoningLogger,
) -> None:
    """
    Feature A: Apply learned qty/length offsets from correction history.

    Adjustments are applied in-place. Each applied change is written to the
    ReasoningLog in pale green so estimators can see exactly what was changed
    and why. Only consistent patterns (same direction, >= 3 corrections) are applied.
    """
    adjustments = store.get_adjustments(template_name)
    if not adjustments:
        return

    bar_map = {b.mark: b for b in bars}
    log.section("LEARNED ADJUSTMENTS")

    for adj in adjustments:
        bar = bar_map.get(adj["mark"])
        if bar is None:
            continue

        if adj["field"] == "qty":
            original = bar.qty
            bar.qty = max(1, bar.qty + int(adj["delta"]))
            log.learned_adj(
                adj["mark"], "qty",
                original, bar.qty,
                adj["count"],
            )

        elif adj["field"] == "length_in":
            from vistadetail.engine.schema import fmt_inches
            original_len = bar.length_in
            bar.length_in = max(1.0, bar.length_in + adj["delta"])
            log.learned_adj(
                adj["mark"], "length",
                fmt_inches(original_len), fmt_inches(bar.length_in),
                adj["count"],
            )

    log.blank()


# ---------------------------------------------------------------------------
# Ref column — maps source_rule → governing ACI 318-19 / Caltrans BDS clause
# ---------------------------------------------------------------------------

_REF_MAP: dict[str, str] = {
    # ── Headwall (D89A / D89B) ────────────────────────────────────────────
    "rule_hw_d_bars":           "Caltrans D89A — top invert transverse bars",
    "rule_hw_trans_footing":    "Caltrans D89A — transverse footing bars",
    "rule_hw_long_invert":      "Caltrans D89A — longitudinal invert bars, 2 layers",
    "rule_hw_long_wall":        "Caltrans D89A — longitudinal wall bars, 2 faces",
    "rule_hw_top_wall":         "Caltrans D89A — top of wall bars",
    "rule_hw_vert_wall":        "Caltrans D89A — vertical wall bars",
    "rule_hw_c_bars":           "Caltrans D89A — C-bar (Type 11)",
    "rule_hw_spreaders":        "Caltrans D89A — wall spreaders",
    "rule_hw_standees":         "Caltrans D89A — mat standees",
    "rule_validate_headwall":   "Caltrans D89A — height validation",
    # ── Spread Footing ───────────────────────────────────────────────────
    "rule_bottom_transverse":   "Spread footing — transverse bottom bars",
    "rule_bottom_longitudinal": "Spread footing — longitudinal bottom bars",
    "rule_dowels":              "Spread footing — column base dowels",
    # ── Inlet – 9in Wall ─────────────────────────────────────────────────
    "rule_horizontal_bars_EF":  "Inlet wall — horizontal bars EF",
    "rule_vertical_bars_EF":    "Inlet wall — vertical bars EF",
    "rule_corner_L_bars":       "Inlet wall — corner L-bars",
    # ── Double Box Culvert (D81) ──────────────────────────────────────────
    "rule_dbc_a_bars":          "Caltrans D81 — a-bars (C-bars, invert DA1 / roof DA2)",
    "rule_dbc_b_bars":          "Caltrans D81 — b-bars (L-bars, outer DB1 / center DB2)",
    "rule_dbc_e_bars":          "Caltrans D81 — e-bars (straight vertical)",
    "rule_dbc_f_bars":          "Caltrans D81 — f-bars (transverse, long)",
    "rule_dbc_h_bars":          "Caltrans D81 — h-bars (horizontal longitudinal)",
    "rule_dbc_i_bars":          "Caltrans D81 — i-bars (longitudinal, roof)",
    # ── Box Culvert (D80) ────────────────────────────────────────────────
    "rule_bc_a_bars":           "Caltrans D80 — a-bars (C-bars, invert/roof)",
    "rule_bc_b_bars":           "Caltrans D80 — b-bars (wall L-bars)",
    "rule_bc_e_bars":           "Caltrans D80 — e-bars (vertical wall)",
    "rule_bc_f_bars":           "Caltrans D80 — f-bars (transverse long)",
    "rule_bc_h_bars":           "Caltrans D80 — h-bars (horizontal long)",
    "rule_bc_i_bars":           "Caltrans D80 — i-bars (invert long)",
    "rule_bc_roof_long_bars":   "Caltrans D80 — roof longitudinal bars",
    "rule_bc_well_spreaders":   "Caltrans D80 — wall spreader bars",
    "rule_bc_hoops":            "Caltrans D80 — barrel hoops",
    "rule_bc_haunch_bars":      "Caltrans D80 — haunch corner bars",
    "rule_bc_notch_bars":       "Caltrans D80 — barrel-end notch bars",
    "rule_bc_validate":         "Caltrans D80 — box culvert validation",
    "rule_dbc_geometry":        "Caltrans D81 — double box geometry",
    "rule_dbc_validate":        "Caltrans D81 — double box validation",
    # ── G-type Inlets (G1–G6, D74/D75) ──────────────────────────────────
    "rule_g1_geometry":         "Caltrans D74 — G1 inlet geometry",
    "rule_g1_bottom_mat":       "Caltrans D74 — G1 inlet bottom mat",
    "rule_g1_wall_bars":        "Caltrans D74 — G1 inlet wall bars",
    "rule_g1_hoops":            "Caltrans D74 — G1 inlet hoops",
    "rule_g1_top_slab":         "Caltrans D74 — G1 inlet top slab",
    "rule_g1_validate":         "Caltrans D74 — G1 inlet validation",
    "rule_g2_inlet_geometry":   "Caltrans D74 — G2 inlet geometry",
    "rule_g3_geometry":         "Caltrans D74 — G3 inlet geometry",
    "rule_g3_bottom_mat":       "Caltrans D74 — G3 inlet bottom mat",
    "rule_g3_wall_bars":        "Caltrans D74 — G3 inlet wall bars",
    "rule_g3_hoops":            "Caltrans D74 — G3 inlet hoops",
    "rule_g3_top_slab":         "Caltrans D74 — G3 inlet top slab",
    "rule_g3_validate":         "Caltrans D74 — G3 inlet validation",
    "rule_g4_geometry":         "Caltrans D74 — G4 inlet geometry",
    "rule_g4_bottom_mat":       "Caltrans D74 — G4 inlet bottom mat",
    "rule_g4_wall_bars":        "Caltrans D74 — G4 inlet wall bars",
    "rule_g4_hoops":            "Caltrans D74 — G4 inlet hoops",
    "rule_g4_top_slab":         "Caltrans D74 — G4 inlet top slab",
    "rule_g4_validate":         "Caltrans D74 — G4 inlet validation",
    "rule_g5_geometry":         "Caltrans D75 — G5 inlet geometry",
    "rule_g5_bottom_mat":       "Caltrans D75 — G5 inlet bottom mat",
    "rule_g5_wall_bars":        "Caltrans D75 — G5 inlet wall bars",
    "rule_g5_hoops":            "Caltrans D75 — G5 inlet hoops",
    "rule_g5_top_slab":         "Caltrans D75 — G5 inlet top slab",
    "rule_g5_validate":         "Caltrans D75 — G5 inlet validation",
    "rule_g6_geometry":         "Caltrans D75 — G6 inlet geometry",
    "rule_g6_bottom_mat":       "Caltrans D75 — G6 inlet bottom mat",
    "rule_g6_wall_bars":        "Caltrans D75 — G6 inlet wall bars",
    "rule_g6_hoops":            "Caltrans D75 — G6 inlet hoops",
    "rule_g6_top_slab":         "Caltrans D75 — G6 inlet top slab",
    "rule_g6_validate":         "Caltrans D75 — G6 inlet validation",
    # ── G2 Inlet Top ─────────────────────────────────────────────────────
    "rule_g2top_geometry":      "Caltrans D73A — G2 inlet top geometry",
    "rule_g2top_verticals":     "Caltrans D73A — G2 inlet top vertical bars",
    # ── Validation rules (produce no bars — ref not shown in barlist) ────
    "rule_validate_cage":             "Drilled shaft — cage validation",
    "rule_validate_collar":           "Pipe collar — validation",
    "rule_validate_concrete_header":  "Concrete header — validation",
    "rule_validate_ct_rw":            "CT retaining wall — validation",
    "rule_validate_dual_slab":        "Dual slab — validation",
    "rule_validate_equipment_pad":    "Equipment pad — validation",
    "rule_validate_flat_slab":        "Flat slab — validation",
    "rule_validate_footing_cover":    "Footing — cover validation",
    "rule_validate_fuel_foundation":  "Fuel foundation — validation",
    "rule_validate_max_spacing_ACI":  "ACI max bar spacing validation",
    "rule_validate_min_cover":        "Min cover validation",
    "rule_validate_pipe_encasement":  "Pipe encasement — validation",
    "rule_validate_retaining_wall":   "Retaining wall — validation",
    "rule_validate_seatwall":         "Seatwall — validation",
    "rule_validate_sog":              "Slab on grade — validation",
    "rule_validate_sound_wall":       "Sound wall — validation",
    # ── Junction Structure (D91A/D91B) ────────────────────────────────────
    "rule_junc_a_bars":         "Caltrans D91 — junction A-bars (slab transverse)",
    "rule_junc_b_bars":         "Caltrans D91 — junction B-bars (wall vertical)",
    "rule_junc_e_bars":         "Caltrans D91 — junction E-bars (wall horizontal)",
    "rule_junc_hoops":          "Caltrans D91 — junction hoops",
    "rule_junc_slab_longs":     "Caltrans D91 — junction slab longitudinal bars",
    "rule_junc_wall_horiz":     "Caltrans D91 — junction wall horizontal bars",
    "rule_junc_add_bars":       "Caltrans D91 — junction additional bars",
    # ── Headwall pipe bars ────────────────────────────────────────────────
    "rule_hw_pipe_hoops":       "Caltrans D89A — pipe collar hoops",
    "rule_hw_pipe_opening":     "Caltrans D89A — pipe opening reinforcement",
    # ── Sound Wall ───────────────────────────────────────────────────────
    "rule_sw_wall_horizontals": "Sound wall — horizontal bars EF",
    "rule_sw_wall_verticals":   "Sound wall — vertical bars",
    "rule_sw_footing_bars":     "Sound wall — footing bars",
    "rule_sw_footing_dowels":   "Sound wall — footing dowels",
    "rule_sw_pile_cage":        "Sound wall — pile cage",
    "rule_sw_pile_cap_bars":    "Sound wall — pile cap bars",
    "rule_swbd_top_long":       "Sound wall board — top longitudinal bars",
    "rule_swbd_top_short":      "Sound wall board — top transverse bars",
    # ── CT Retaining Wall ─────────────────────────────────────────────────
    "rule_ct_rw_stem_horiz":    "CT retaining wall — stem horizontal bars",
    "rule_ct_rw_stem_vert":     "CT retaining wall — stem vertical bars",
    "rule_ct_rw_toe_heel":      "CT retaining wall — toe/heel footing bars",
    "rule_ct_rw_dowels":        "CT retaining wall — stem-footing dowels",
    "rule_ct_rw_e_bars":        "CT retaining wall — e-bars",
    "rule_ct_rw_shear_key":     "CT retaining wall — shear key bars",
    # ── Retaining Wall ───────────────────────────────────────────────────
    "rule_stem_horiz":          "Retaining wall — stem horizontal bars EF",
    "rule_stem_vert":           "Retaining wall — stem vertical bars",
    "rule_toe_bars":            "Retaining wall — toe footing bars",
    "rule_heel_bars":           "Retaining wall — heel footing bars",
    "rule_stem_dowels":         "Retaining wall — stem-footing dowels",
    "rule_shear_key":           "Caltrans GS — shear key bars",
    # ── Flat Slab ────────────────────────────────────────────────────────
    "rule_slab_long_bars":      "Flat slab — longitudinal mat bars",
    "rule_slab_short_bars":     "Flat slab — transverse mat bars",
    # ── Circular Cage (upstream RebarGenerator, re-vendored 2026-10-08) ────
    "rule_cage_verticals":      "Circular cage — longitudinal bars",
    "rule_cage_hoops_standard": "Circular cage — rings",
    "rule_cage_rack_braces":    "Circular cage — rack braces",
    # ── Rectangular Cage (upstream RebarGenerator, vendored 2026-10-09) ──
    "rule_rect_cage_longs":            "Rect cage — longitudinal bars",
    "rule_rect_cage_ties":             "Rect cage — closed ties",
    "rule_rect_cage_braces":           "Rect cage — rack braces",
    # ── Concrete Pipe Collar ─────────────────────────────────────────────
    "rule_collar_long_bars":    "Pipe collar — longitudinal bars",
    "rule_collar_short_bars":   "Pipe collar — transverse bars",
    # ── Slab on Grade ────────────────────────────────────────────────────
    "rule_sog_long_bars":       "Slab on grade — longitudinal mat bars",
    "rule_sog_short_bars":      "Slab on grade — transverse mat bars",
    "rule_sog_edge_bars":       "Slab on grade — thickened edge bars",
    # ── Equipment / Concrete Pad ─────────────────────────────────────────────
    "rule_pad_bottom_long":     "Equipment pad — bottom mat longitudinal",
    "rule_pad_bottom_short":    "Equipment pad — bottom mat transverse",
    "rule_pad_top_long":        "Equipment pad — top mat longitudinal",
    "rule_pad_top_short":       "Equipment pad — top mat transverse",
    "rule_pad_vertical_dowels": "Equipment pad — vertical anchor dowels",
    # ── Seatwall ─────────────────────────────────────────────────────────────
    "rule_seatwall_top_long":    "Seatwall — top longitudinal bars",
    "rule_seatwall_bot_long":    "Seatwall — bottom longitudinal bars",
    "rule_seatwall_transverse":  "Seatwall — transverse bars",
    # ── Concrete Header ───────────────────────────────────────────────────────
    "rule_header_top_long":      "Concrete header — top longitudinal bars",
    "rule_header_bot_long":      "Concrete header — bottom longitudinal bars",
    "rule_header_transverse":    "Concrete header — transverse bars",
    # ── Pipe Encasement ───────────────────────────────────────────────────────
    "rule_encasement_hoops":        "Pipe encasement — hoops",
    "rule_encasement_longitudinals": "Pipe encasement — longitudinal bars",
    # ── Fuel Foundation ───────────────────────────────────────────────────────
    "rule_fuel_bottom_long":        "Fuel foundation — bottom mat longitudinal",
    "rule_fuel_bottom_short":       "Fuel foundation — bottom mat transverse",
    "rule_fuel_top_long":           "Fuel foundation — top mat longitudinal",
    "rule_fuel_top_short":          "Fuel foundation — top mat transverse",
    # ── Dual Slab ─────────────────────────────────────────────────────────────
    "rule_dual_slab_A_long":        "Dual slab A — longitudinal bars",
    "rule_dual_slab_A_short":       "Dual slab A — transverse bars",
    "rule_dual_slab_B_long":        "Dual slab B — longitudinal bars",
    "rule_dual_slab_B_short":       "Dual slab B — transverse bars",
    # ── G2 Inlet (standard) ───────────────────────────────────────────────────
    "rule_g2_geometry":             "Caltrans D73A — G2 inlet geometry",
    "rule_g2_bottom_mat":           "Caltrans D73A — G2 inlet bottom mat",
    "rule_g2_horizontals":          "Caltrans D73A — G2 inlet horizontal wall bars",
    "rule_g2_verticals":            "Caltrans D73A — G2 inlet vertical bars",
    "rule_g2_ab_bars":              "Caltrans D73A — G2 inlet A/B bars",
    "rule_g2_right_angle":          "Caltrans D73A — G2 inlet right-angle bars",
    "rule_g2_hoops":                "Caltrans D73A — G2 inlet hoops (S6)",
    # ── G2 Expanded Inlet ────────────────────────────────────────────────────
    "rule_g2exp_geometry":          "Caltrans D73A — G2 expanded inlet geometry",
    "rule_g2exp_verticals":         "Caltrans D73A — G2 expanded inlet vertical bars",
    "rule_g2exp_ab_bars":           "Caltrans D73A — G2 expanded inlet A/B bars",
    "rule_g2exp_hoops":             "Caltrans D73A — G2 expanded inlet hoops (S6/T14)",
    # ── G2 Expanded Inlet Top ─────────────────────────────────────────────────
    "rule_g2exptop_geometry":       "Caltrans D73A — G2 expanded inlet top geometry",
    "rule_g2exptop_verticals":      "Caltrans D73A — G2 expanded inlet top vertical bars",
    "rule_g2top_right_angle":       "Caltrans D73A — G2 expanded inlet top right-angle bars",
    # ── G2 Inlet Top / G2 Expanded Inlet Top ─────────────────────────────────
    "rule_inlet_top_long_bars":     "Caltrans G2 — inlet top slab long bars",
    "rule_inlet_top_short_bars":    "Caltrans G2 — inlet top slab short bars",
    "rule_validate_inlet_top":      "Caltrans G2 — inlet top slab validation",
    # ── L Headwall ───────────────────────────────────────────────────────────
    "rule_lhw_long_invert":         "Caltrans D89B — L headwall longitudinal footing bar",
    # ── Junction Structure ────────────────────────────────────────────────────
    "rule_validate_junction":         "Caltrans D91 — junction structure validation",
    # ── Unified Wingwall (Types A-E) ──────────────────────────────────────────
    "rule_ww_validate":          "Caltrans D84/D85 — wingwall validation",
    "rule_ww_geometry":          "Caltrans D84/D85 — wingwall geometry",
    "rule_ww_abc_footing_transverse": "Caltrans B3-1A/B/C — footing transverse mat (heel top/bot, toe)",
    "rule_ww_abc_verticals":     "Caltrans B3-1A/B/C — stem verticals (front #5 + c-bar Type 13)",
    "rule_ww_abc_footing_long":  "Caltrans B3-1A/B/C — footing longitudinal #5",
    "rule_ww_abc_distribution":  "Caltrans B3-1A/B/C — wall horizontal distribution (Zone 1/2)",
    "rule_ww_abc_standees":      "Caltrans B3-1A/B/C — footing standees (top-mat chairs)",
    "rule_ww_abc_spreaders":     "Caltrans B3-1A/B/C — wall spreaders (U-bars)",
    "rule_ww_abc_stirrups":      "Caltrans B3-1B/C — footing toe/heel shear stirrups",
    "rule_ww_type_d":            "Caltrans D85 — Type D straight wingwall bars",
    "rule_ww_type_e":            "Caltrans D85 — Type E stepped wingwall (k/L table)",
    "rule_ww_de_common":         "Caltrans D85 — Type D/E hoops, footing mat, cutoff",
}

# Catch stale _REF_MAP keys at import time so they can't silently reappear.
_stale = [k for k in _REF_MAP if k not in RULE_REGISTRY and not k.startswith("rule_validate")]
if _stale:
    raise RuntimeError(
        f"_REF_MAP contains keys missing from RULE_REGISTRY — remove them: {_stale}"
    )


def _apply_numeric_marks(bars: list[BarRow]) -> None:
    """
    Assign sequential numeric marks to all non-straight bars, in list order.

    Bar size drives the hundreds digit: #4 → 400-series, #5 → 500-series, etc.
    Within each size, bars are numbered 1, 2, 3… in the order they appear in
    the barlist (Vista Steel convention — the first #4 is 401, not 400).

    Straight bars (shape == "Str") carry no mark — they're identified by size
    and length on the barlist, per shop practice.

    Examples:
      First #4 bent bar  → mark="401"
      Second #4 bent bar → mark="402"
      First #5 bent bar  → mark="501"
      First #6 bent bar  → mark="601"
    """
    counters: dict[int, int] = {}
    for bar in bars:
        if bar.shape == "Str":
            bar.mark = ""   # straight bars and verticals — no mark shown
            continue
        try:
            size_num = int(bar.size.lstrip("#"))
        except (ValueError, AttributeError):
            continue   # unrecognised size — leave mark unchanged
        n = counters.get(size_num, 0) + 1
        bar.mark = str(size_num * 100 + n)
        counters[size_num] = n


def _apply_refs(bars: list[BarRow]) -> None:
    """
    Populate the ref field on each bar from the centralized _REF_MAP.
    Only sets ref if the bar doesn't already have one (rules may set their own).
    """
    for bar in bars:
        if not bar.ref and bar.source_rule:
            bar.ref = _REF_MAP.get(bar.source_rule, f"See {bar.source_rule}")


def _validate_bend_dims(bars: list[BarRow], log: ReasoningLogger) -> None:
    """
    Deterministic bend-dimension gate.

    For each bar that declares a bend type, verify that every populated leg
    column (A,B,C,D,E,F,G,J,K,O,R) is valid for that bend type per the gold
    chart in ``bend_types.py``.  A value in a column the shape does not have
    means a dimension was written to the wrong slot — exactly the
    "dimension in the wrong column" failure the bend chart exists to prevent.

    Behavior (conservative, per project guardrails):
    - On mismatch: append a review reason to ``bar.review_flag``.  We DO NOT
      clear the offending value — a flagged value an estimator can see beats a
      silently dropped one (a flagged row is better than a confident error).
    - Unknown / blank bend types are not flagged here (the gate only validates
      shapes it has a chart for).  Straight bars carry no bend type and are
      skipped.  Existing review flags are preserved (reasons are appended).
    """
    flagged = 0
    for bar in bars:
        if not str(bar.bend_type or "").strip():
            continue
        populated = {
            "leg_a_in": bar.leg_a_in,
            "leg_b_in": bar.leg_b_in,
            "leg_c_in": bar.leg_c_in,
            "leg_d_in": bar.leg_d_in,
            "leg_e_in": bar.leg_e_in,
            "leg_f_in": bar.leg_f_in,
            "leg_g_in": bar.leg_g_in,
            "leg_o_in": bar.leg_o_in,
            "leg_k_in": bar.leg_k_in,
            "leg_j_in": bar.leg_j_in,
            "leg_r_in": bar.leg_r_in,
        }
        warnings = validate_bar_row_dims(bar.bend_type, populated)
        if not warnings:
            continue
        reason = "bend-dim mismatch: " + "; ".join(warnings)
        bar.review_flag = (
            f"{bar.review_flag} | {reason}" if bar.review_flag else reason
        )
        flagged += 1

    if flagged:
        log.warn(
            f"Bend-dim gate flagged {flagged} bar(s) with column(s) "
            f"invalid for their bend type"
        )


def _merge_identical(bars: list[BarRow]) -> list[BarRow]:
    """
    Merge rows that are truly identical into one row, summing quantities.
    Preserves first-seen row order.

    Two rows are merged only when their mark, size, length, shape, bend type AND
    every displayed leg dimension (A, B, C, D, G, J, K, O) match. Including the
    bend geometry in the key prevents two differently-bent bars that happen to
    share mark/size/length/shape from being silently folded together (which would
    drop one bar's legs).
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
        )
        if key in seen:
            seen[key].qty += bar.qty
        else:
            seen[key] = bar
    return list(seen.values())


def barlist_to_rows(bars: list[BarRow]) -> list[list]:
    """
    Convert BarRow list to flat list-of-lists for writing to Excel.
    Header row is index 0.
    """
    header = ["Mark", "Size", "Qty", "Length", "Shape", "Bend #",
              "A", "B", "C", "D", "G", "J", "K", "O", "Notes", "Ref", "Review Flag"]
    rows = [header] + [b.to_row() for b in bars]
    return rows


def barlist_total_weight_lb(bars: list[BarRow]) -> float:
    """Compute total rebar weight in lbs for the generated bar list."""
    from vistadetail.engine.hooks import BAR_WEIGHT_LB_FT
    total = 0.0
    for b in bars:
        weight_per_ft = BAR_WEIGHT_LB_FT.get(b.size, 0.0)
        total += weight_per_ft * (b.length_in / 12.0) * b.qty
    return round(total, 1)
