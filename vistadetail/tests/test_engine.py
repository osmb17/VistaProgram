"""
Unit tests for the VistaDetail rebar engine.

Groups:
  1. Schema / BarRow
  2. Inlet 9in Wall rule functions
  3. Spread Footing rule functions
  4. Calculator / generate_barlist
  5. Cut optimizer
  6. Gold override I/O
  7. Correction store
"""

from __future__ import annotations

import math
import pathlib

import pytest

# ---------------------------------------------------------------------------
# Shared test fixture — a no-op ReasoningLogger (no Excel required)
# ---------------------------------------------------------------------------
from vistadetail.engine.reasoning_logger import ReasoningLogger


@pytest.fixture()
def log():
    return ReasoningLogger(sheet=None)


# ===========================================================================
# 1. Schema / BarRow tests
# ===========================================================================

from vistadetail.engine.schema import BarRow, InputField, fmt_inches


class TestFmtInches:
    def test_barrow_length_ft_in(self):
        """81.0 in → 6'-9"."""
        assert fmt_inches(81.0) == "6'-9\""

    def test_zero_feet(self):
        """Values < 12 in should show 0'-N"."""
        assert fmt_inches(6.0) == "0'-6\""

    def test_even_feet(self):
        """120.0 in → 10'-0"."""
        assert fmt_inches(120.0) == "10'-0\""

    def test_fractional_eighth(self):
        """81.125 in = 6 ft 9.125 in → 6'-9 1/8"."""
        result = fmt_inches(81.125)
        assert result.startswith("6'-9")


class TestBarRowToRow:
    def test_to_row_length(self):
        """to_row() must return exactly 11 elements."""
        bar = BarRow(mark="H1", size="#5", qty=12, length_in=81.0)
        row = bar.to_row()
        assert len(row) == 11

    def test_to_row_first_element(self):
        """First element of to_row() is the mark."""
        bar = BarRow(mark="H1", size="#5", qty=12, length_in=81.0)
        assert bar.to_row()[0] == "H1"

    def test_to_row_size(self):
        bar = BarRow(mark="V1", size="#4", qty=6, length_in=60.0)
        assert bar.to_row()[1] == "#4"

    def test_to_row_qty(self):
        bar = BarRow(mark="V1", size="#4", qty=6, length_in=60.0)
        assert bar.to_row()[2] == 6


class TestInputFieldValidate:
    def test_validate_choices_invalid(self):
        """Passing a value not in choices should raise ValueError."""
        field = InputField("bar_size", str, choices=["#4", "#5", "#6"])
        with pytest.raises(ValueError, match="not in"):
            field.validate("#99")

    def test_validate_choices_valid(self):
        field = InputField("bar_size", str, choices=["#4", "#5", "#6"])
        assert field.validate("#5") == "#5"

    def test_validate_range_below_min(self):
        """Value below min should raise ValueError."""
        field = InputField("spacing", float, min=6.0, max=18.0)
        with pytest.raises(ValueError, match="< min"):
            field.validate(3.0)

    def test_validate_range_above_max(self):
        """Value above max should raise ValueError."""
        field = InputField("spacing", float, min=6.0, max=18.0)
        with pytest.raises(ValueError, match="> max"):
            field.validate(24.0)

    def test_validate_range_at_boundary(self):
        """Boundary values (exactly min / max) should be accepted."""
        field = InputField("spacing", float, min=6.0, max=18.0)
        assert field.validate(6.0) == 6.0
        assert field.validate(18.0) == 18.0

    def test_validate_type_cast(self):
        """dtype coercion: string "12" → float 12.0."""
        field = InputField("spacing", float, min=6.0, max=18.0)
        assert field.validate("12") == 12.0


# ===========================================================================
# 2. Inlet 9in Wall rule tests
# ===========================================================================

from vistadetail.engine.schema import Params
from vistadetail.engine.rules.inlet_wall_rules import (
    rule_horizontal_bars_EF,
    rule_vertical_bars_EF,
    rule_corner_L_bars,
)


def _inlet_params(**overrides) -> Params:
    """Build a minimal valid Params for the inlet wall rules."""
    defaults = dict(
        wall_length_ft=10.0,
        wall_height_ft=8.0,
        wall_thick_in=9,
        cover_in=2.0,
        horiz_bar_size="#5",
        horiz_spacing_in=12.0,
        vert_bar_size="#5",
        vert_spacing_in=12.0,
        hook_type="std_90",
        corner_bars="yes",
        corner_bar_size="#4",
    )
    defaults.update(overrides)
    return Params(defaults)


class TestInletHorizQty:
    def test_horiz_qty_8ft_wall(self, log):
        """
        wall_height=8 ft, spacing=12 in, cover=2 in:
          usable = 96 - 4 = 92 in
          per_face = floor(92/12) + 1 = 7 + 1 = 8
          total = 8 * 2 = 16
        """
        p = _inlet_params(wall_height_ft=8.0, horiz_spacing_in=12.0, cover_in=2.0)
        bars = rule_horizontal_bars_EF(p, log)
        assert len(bars) == 1
        bar = bars[0]
        usable = 8 * 12 - 2 * 2   # 92
        expected_per_face = math.floor(usable / 12) + 1   # 8
        assert bar.qty == expected_per_face * 2

    def test_horiz_mark_is_H1(self, log):
        p = _inlet_params()
        bars = rule_horizontal_bars_EF(p, log)
        assert bars[0].mark == "H1"

    def test_horiz_source_rule(self, log):
        p = _inlet_params()
        bars = rule_horizontal_bars_EF(p, log)
        assert bars[0].source_rule == "rule_horizontal_bars_EF"


class TestInletVertQty:
    def test_vert_qty_10ft_length(self, log):
        """
        wall_length=10 ft, spacing=12 in, cover=2 in:
          usable = 120 - 4 = 116 in
          per_face = floor(116/12) + 1 = 9 + 1 = 10
          total = 10 * 2 = 20
        """
        p = _inlet_params(wall_length_ft=10.0, vert_spacing_in=12.0, cover_in=2.0)
        bars = rule_vertical_bars_EF(p, log)
        assert len(bars) == 1
        usable = 10 * 12 - 2 * 2   # 116
        expected_per_face = math.floor(usable / 12) + 1   # 10
        assert bars[0].qty == expected_per_face * 2

    def test_vert_mark_is_V1(self, log):
        p = _inlet_params()
        bars = rule_vertical_bars_EF(p, log)
        assert bars[0].mark == "V1"


class TestInletCorner:
    def test_corner_disabled_returns_empty(self, log):
        """corner_bars='no' must return an empty list."""
        p = _inlet_params(corner_bars="no")
        bars = rule_corner_L_bars(p, log)
        assert bars == []

    def test_corner_enabled_returns_4(self, log):
        """corner_bars='yes' must return qty=4."""
        p = _inlet_params(corner_bars="yes", wall_length_ft=10.0)
        bars = rule_corner_L_bars(p, log)
        assert len(bars) == 1
        assert bars[0].qty == 4

    def test_corner_shape_is_L(self, log):
        p = _inlet_params(corner_bars="yes")
        bars = rule_corner_L_bars(p, log)
        assert bars[0].shape == "L"

    def test_corner_mark_is_C1(self, log):
        p = _inlet_params(corner_bars="yes")
        bars = rule_corner_L_bars(p, log)
        assert bars[0].mark == "C1"


# ===========================================================================
# 3. Spread Footing rule tests
# ===========================================================================

from vistadetail.engine.rules.footing_rules import (
    rule_bottom_transverse,
    rule_bottom_longitudinal,
    rule_dowels,
)
from vistadetail.engine.hooks import development_length_tension


def _footing_params(**overrides) -> Params:
    """Build a minimal valid Params for the footing rules."""
    defaults = dict(
        footing_length_ft=10.0,
        footing_width_ft=8.0,
        footing_depth_in=18.0,
        cover_in=3.0,
        bot_bar_size="#5",
        bot_spacing_in=12.0,
        dowel_qty=4,
        dowel_bar_size="#5",
    )
    defaults.update(overrides)
    return Params(defaults)


class TestFootingTransverseQty:
    def test_transverse_qty_10ft_length(self, log):
        """
        footing_length=10 ft, spacing=12 in, cover=3 in:
          usable = 120 - 6 = 114 in
          qty = floor(114/12) + 1 = 9 + 1 = 10
        """
        p = _footing_params(footing_length_ft=10.0, bot_spacing_in=12.0, cover_in=3.0)
        bars = rule_bottom_transverse(p, log)
        assert len(bars) == 1
        usable = 10 * 12 - 2 * 3   # 114
        expected = math.floor(usable / 12) + 1   # 10
        assert bars[0].qty == expected

    def test_transverse_mark_is_BT1(self, log):
        p = _footing_params()
        bars = rule_bottom_transverse(p, log)
        assert bars[0].mark == "BT1"

    def test_transverse_bar_length_is_width_minus_cover(self, log):
        """Bar length = footing_width - 2*cover (in inches)."""
        p = _footing_params(footing_width_ft=8.0, cover_in=3.0)
        bars = rule_bottom_transverse(p, log)
        expected_len = 8 * 12 - 2 * 3   # 90 in
        assert bars[0].length_in == pytest.approx(expected_len)


class TestFootingDowelLength:
    def test_dowel_length_formula(self, log):
        """
        DW1 length = (depth - cover) + ld + lap
        where ld = development_length_tension('#5', cover_in=3)
              lap = max(ld, 18)
        """
        depth_in = 18.0
        cover_in = 3.0
        bar_size = "#5"
        ld = development_length_tension(bar_size, cover_in=cover_in)
        lap = max(ld, 18.0)
        expected_len = (depth_in - cover_in) + ld + lap

        p = _footing_params(footing_depth_in=depth_in, cover_in=cover_in,
                            dowel_bar_size=bar_size, dowel_qty=4)
        bars = rule_dowels(p, log)
        assert len(bars) == 1
        assert bars[0].length_in == pytest.approx(expected_len, abs=0.01)

    def test_dowel_qty_zero_returns_empty(self, log):
        """dowel_qty=0 must return empty list."""
        p = _footing_params(dowel_qty=0)
        bars = rule_dowels(p, log)
        assert bars == []

    def test_dowel_mark_is_DW1(self, log):
        p = _footing_params(dowel_qty=4)
        bars = rule_dowels(p, log)
        assert bars[0].mark == "DW1"


# ===========================================================================
# 4. Calculator / generate_barlist tests
# ===========================================================================

from vistadetail.engine.calculator import generate_barlist
from vistadetail.engine.templates.inlet_9in_wall import TEMPLATE as INLET_TEMPLATE
from vistadetail.engine.templates import TEMPLATE_REGISTRY


def _inlet_defaults() -> dict:
    return INLET_TEMPLATE.input_defaults()


class TestGenerateInletBarlist:
    def test_returns_3_marks(self, log):
        """Default inlet params should produce exactly 3 mark types: H1, V1, C1."""
        bars = generate_barlist(INLET_TEMPLATE, _inlet_defaults(), log, call_ai=False)
        marks = {b.mark for b in bars}
        assert marks == {"H1", "V1", "C1"}

    def test_returns_3_barrow_objects(self, log):
        bars = generate_barlist(INLET_TEMPLATE, _inlet_defaults(), log, call_ai=False)
        assert len(bars) == 3

    def test_all_bars_have_nonempty_ref(self, log):
        """After generate_barlist, every bar must have a non-empty ref."""
        bars = generate_barlist(INLET_TEMPLATE, _inlet_defaults(), log, call_ai=False)
        for bar in bars:
            assert bar.ref, f"Bar {bar.mark} has empty ref"

    def test_generate_validates_bad_input(self, log):
        """Passing an out-of-range value should raise ValueError."""
        bad_params = _inlet_defaults()
        bad_params["wall_height_ft"] = 999.0   # exceeds max=20
        with pytest.raises(ValueError):
            generate_barlist(INLET_TEMPLATE, bad_params, log, call_ai=False)

    def test_corner_bars_no_gives_2_marks(self, log):
        """With corner_bars='no', only H1 and V1 should be produced."""
        params = _inlet_defaults()
        params["corner_bars"] = "no"
        bars = generate_barlist(INLET_TEMPLATE, params, log, call_ai=False)
        marks = {b.mark for b in bars}
        assert "C1" not in marks
        assert "H1" in marks
        assert "V1" in marks


class TestRefMapCoverage:
    def test_all_templates_produce_nonempty_refs(self, log):
        """
        Every bar produced by every template using defaults must have a
        non-empty ref field after generation.
        """
        for name, template in TEMPLATE_REGISTRY.items():
            defaults = template.input_defaults()
            bars = generate_barlist(template, defaults, log, call_ai=False)
            for bar in bars:
                assert bar.ref, (
                    f"Template '{name}', mark '{bar.mark}' "
                    f"(source_rule='{bar.source_rule}') has empty ref"
                )


# ===========================================================================
# 5. Cut optimizer tests
# ===========================================================================

from vistadetail.engine.cut_optimizer import CutRequest, optimize_cuts


class TestCutOptimizer:
    def test_cut_simple_uses_multiple_stock_bars(self):
        """
        72-in pieces from 240-in stock: each stock bar holds floor(240/72)=3 cuts
        (with kerf: floor((240 - 0.125*n) / 72) ≈ 3).
        12 pieces should require ceil(12/3)=4 stock bars.
        """
        reqs = [CutRequest("#5", 72.0, 12)]
        plan = optimize_cuts(reqs, stock_lengths_ft=[20])   # 240 in
        bars = plan.by_size["#5"]
        assert len(bars) > 0
        # Total cuts must equal 12
        total_cuts = sum(len(b.cuts) for b in bars)
        assert total_cuts == 12

    def test_cut_waste_pct_reasonable(self):
        """Waste should be >= 0% and <= 100%."""
        reqs = [CutRequest("#5", 72.0, 6)]
        plan = optimize_cuts(reqs, stock_lengths_ft=[20])
        wp = plan.waste_pct().get("#5", 0.0)
        assert 0.0 <= wp <= 100.0

    def test_cut_all_fit_zero_waste(self):
        """One piece exactly equal to stock length → 0 waste."""
        reqs = [CutRequest("#4", 120.0, 1)]   # 10 ft piece, 10 ft stock
        plan = optimize_cuts(reqs, stock_lengths_ft=[10])
        bars = plan.by_size["#4"]
        assert len(bars) == 1
        # Waste = remaining after cuts
        assert bars[0].waste_in == pytest.approx(0.0, abs=0.2)

    def test_cut_total_bars_used_is_dict(self):
        reqs = [CutRequest("#5", 60.0, 3), CutRequest("#4", 48.0, 2)]
        plan = optimize_cuts(reqs, stock_lengths_ft=[20])
        totals = plan.total_bars_used()
        assert "#5" in totals
        assert "#4" in totals

    def test_cut_to_rows_has_header(self):
        reqs = [CutRequest("#5", 60.0, 2)]
        plan = optimize_cuts(reqs, stock_lengths_ft=[20])
        rows = plan.to_rows()
        assert rows[0][0] == "Size"

    @pytest.mark.parametrize("length_in,qty,stock_ft", [
        (60.0, 1, 5),
        (120.0, 2, 20),
        (180.0, 3, 20),
    ])
    def test_cut_parametric_cases(self, length_in, qty, stock_ft):
        """All pieces must be accounted for in cuts."""
        reqs = [CutRequest("#5", length_in, qty)]
        plan = optimize_cuts(reqs, stock_lengths_ft=[stock_ft])
        total_cuts = sum(len(b.cuts) for b in plan.by_size["#5"])
        assert total_cuts == qty


# ===========================================================================
# 6. Gold override tests
# ===========================================================================

from vistadetail.engine.gold_overrides import (
    _slug,
    delete_gold_override,
    load_gold_override,
    override_path,
    save_gold_override,
)
import vistadetail.engine.gold_overrides as _gold_mod


@pytest.fixture()
def gold_tmp(tmp_path, monkeypatch):
    """Redirect the gold overrides directory to a tmp_path for isolation."""
    monkeypatch.setattr(_gold_mod, "_OVERRIDES_DIR", tmp_path)
    return tmp_path


class TestGoldSlug:
    def test_slug_inlet(self):
        """'Inlet – 9in Wall' should become 'Inlet_9in_Wall'."""
        assert _slug("Inlet – 9in Wall") == "Inlet_9in_Wall"

    def test_slug_box_culvert(self):
        assert _slug("Box Culvert") == "Box_Culvert"

    def test_slug_no_special_chars(self):
        s = _slug("Spread Footing")
        assert " " not in s
        assert "–" not in s


class TestGoldSaveLoad:
    def test_save_load_roundtrip(self, log, gold_tmp):
        """Save 3 bars, load back, verify mark / qty / size."""
        bars = [
            BarRow(mark="H1", size="#5", qty=18, length_in=165.0),
            BarRow(mark="V1", size="#5", qty=20, length_in=110.0),
            BarRow(mark="C1", size="#4", qty=4,  length_in=36.0, shape="L",
                   leg_a_in=18.0, leg_b_in=18.0),
        ]
        save_gold_override("Test Template", bars)
        loaded = load_gold_override("Test Template", log)
        assert loaded is not None
        assert len(loaded) == 3
        by_mark = {b.mark: b for b in loaded}
        assert by_mark["H1"].qty == 18
        assert by_mark["H1"].size == "#5"
        assert by_mark["V1"].qty == 20
        assert by_mark["C1"].qty == 4

    def test_gold_delete(self, log, gold_tmp):
        """Save then delete — load should return None."""
        bars = [BarRow(mark="X1", size="#4", qty=2, length_in=48.0)]
        save_gold_override("Temp Template", bars)
        assert load_gold_override("Temp Template", log) is not None
        delete_gold_override("Temp Template")
        assert load_gold_override("Temp Template", log) is None

    def test_gold_no_override(self, log, gold_tmp):
        """load_gold_override returns None when no file exists."""
        result = load_gold_override("Nonexistent Template", log)
        assert result is None

    def test_gold_roundtrip_length(self, log, gold_tmp):
        """Length is preserved through save→load within 0.5 in rounding."""
        bars = [BarRow(mark="H1", size="#5", qty=6, length_in=81.0)]
        save_gold_override("Length Test", bars)
        loaded = load_gold_override("Length Test", log)
        assert loaded is not None
        assert loaded[0].length_in == pytest.approx(81.0, abs=0.5)


# ===========================================================================
# 7. Correction store tests
# ===========================================================================

from vistadetail.engine.correction_store import CorrectionStore


@pytest.fixture()
def store(tmp_path):
    """Create an in-tmp_path CorrectionStore for each test."""
    db = str(tmp_path / "test_corrections.db")
    return CorrectionStore(db_path=db)


def _make_bar(mark: str, qty: int, size: str = "#5", length_in: float = 100.0) -> BarRow:
    return BarRow(mark=mark, size=size, qty=qty, length_in=length_in)


class TestCorrectionStore:
    def test_log_run_returns_int(self, store):
        """log_run must return an integer run_id."""
        bars = [_make_bar("H1", 18)]
        run_id = store.log_run("Inlet – 9in Wall", "2.1", {"wall_height_ft": 8.0}, bars)
        assert isinstance(run_id, int)
        assert run_id > 0

    def test_acceptance_starts_at_100_pct(self, store):
        """A fresh template with one run and no corrections = 100% acceptance."""
        bars = [_make_bar("H1", 18)]
        store.log_run("Inlet – 9in Wall", "2.1", {}, bars)
        conf = store.get_confidence("Inlet – 9in Wall")
        assert conf.uses == 1
        assert conf.corrections == 0
        assert conf.acceptance_pct == pytest.approx(100.0)

    def test_corrections_diff_returns_count(self, store):
        """
        Two bar lists differing in qty for H1 should produce exactly 1 correction.
        """
        generated = [_make_bar("H1", 18), _make_bar("V1", 20)]
        final = [_make_bar("H1", 20), _make_bar("V1", 20)]   # H1 qty changed
        run_id = store.log_run("Inlet – 9in Wall", "2.1", {}, generated)
        count = store.log_corrections_from_diff(run_id, generated, final)
        assert count == 1

    def test_get_adjustments_below_min_returns_empty(self, store):
        """With only 2 corrections, get_adjustments(min_count=3) returns []."""
        generated = [_make_bar("H1", 18)]
        final = [_make_bar("H1", 20)]
        for _ in range(2):
            run_id = store.log_run("MyTemplate", "1.0", {}, generated)
            store.log_corrections_from_diff(run_id, generated, final)
        adjustments = store.get_adjustments("MyTemplate", min_count=3)
        assert adjustments == []

    def test_get_adjustments_triggers_on_3_consistent(self, store):
        """
        Three consistent +1 qty corrections on H1 should produce an adjustment
        with field='qty' and delta=+1.
        """
        generated = [_make_bar("H1", 18)]
        final = [_make_bar("H1", 19)]   # always +1
        for _ in range(3):
            run_id = store.log_run("MyTemplate", "1.0", {}, generated)
            store.log_corrections_from_diff(run_id, generated, final)

        adjustments = store.get_adjustments("MyTemplate", min_count=3)
        assert len(adjustments) == 1
        adj = adjustments[0]
        assert adj["mark"] == "H1"
        assert adj["field"] == "qty"
        assert adj["delta"] == 1
        assert adj["count"] == 3

    def test_get_adjustments_mixed_direction_suppressed(self, store):
        """
        Mixed +1 / -1 corrections should NOT produce an adjustment
        (inconsistent direction → no learned signal).
        """
        bars_orig = [_make_bar("H1", 18)]
        for i in range(4):
            run_id = store.log_run("MixedTemplate", "1.0", {}, bars_orig)
            # Alternate +1 and -1 each run
            delta = 1 if i % 2 == 0 else -1
            final = [_make_bar("H1", 18 + delta)]
            store.log_corrections_from_diff(run_id, bars_orig, final)

        adjustments = store.get_adjustments("MixedTemplate", min_count=3)
        assert adjustments == []

    def test_get_all_confidence_returns_list(self, store):
        """get_all_confidence returns a list (possibly empty, possibly populated)."""
        result = store.get_all_confidence()
        assert isinstance(result, list)

    def test_multiple_templates_tracked_separately(self, store):
        """Confidence stats must be isolated per template name."""
        bars = [_make_bar("H1", 10)]
        store.log_run("Template A", "1.0", {}, bars)
        store.log_run("Template A", "1.0", {}, bars)
        store.log_run("Template B", "1.0", {}, bars)

        conf_a = store.get_confidence("Template A")
        conf_b = store.get_confidence("Template B")
        assert conf_a.uses == 2
        assert conf_b.uses == 1
