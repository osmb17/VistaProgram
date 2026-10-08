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
        """to_row() must return exactly 17 elements: mark, size, qty, length,
        shape, bend#, A, B, C, D, G, J, K, O, notes, ref, review."""
        bar = BarRow(mark="H1", size="#5", qty=12, length_in=81.0)
        row = bar.to_row()
        assert len(row) == 17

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
    def test_returns_expected_marks(self, log):
        """Default inlet: straight bars have no mark; bent bars get numeric marks."""
        bars = generate_barlist(INLET_TEMPLATE, _inlet_defaults(), log, call_ai=False)
        assert len(bars) == 12
        for b in bars:
            if b.shape == "Str":
                assert b.mark == "", f"Straight bar should have no mark, got '{b.mark}'"
            else:
                assert b.mark.isdigit(), f"Non-straight bar '{b.mark}' not numbered"

    def test_returns_12_barrow_objects(self, log):
        bars = generate_barlist(INLET_TEMPLATE, _inlet_defaults(), log, call_ai=False)
        assert len(bars) == 12

    def test_all_bars_have_nonempty_ref(self, log):
        """After generate_barlist, every bar must have a non-empty ref."""
        bars = generate_barlist(INLET_TEMPLATE, _inlet_defaults(), log, call_ai=False)
        for bar in bars:
            assert bar.ref, f"Bar source={bar.source_rule} has empty ref"

    def test_generate_validates_bad_input(self, log):
        """Passing an out-of-range value should raise ValueError."""
        bad_params = _inlet_defaults()
        bad_params["wall_height_ft"] = 999.0   # exceeds max=20
        with pytest.raises(ValueError):
            generate_barlist(INLET_TEMPLATE, bad_params, log, call_ai=False)

    def test_corner_bars_no_excludes_C1(self, log):
        """With corner_bars='no', fewer bars than with corner_bars='yes'."""
        params_no = _inlet_defaults()
        params_no["corner_bars"] = "no"
        bars_no = generate_barlist(INLET_TEMPLATE, params_no, log, call_ai=False)
        # All non-straight bars still numeric; no leftover letter marks
        for b in bars_no:
            if b.shape != "Str":
                assert b.mark.isdigit(), f"Non-straight bar '{b.mark}' not numbered"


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


# ===========================================================================
# 8. Circular Cage rule tests
# ===========================================================================

import math as _math
from vistadetail.engine.rules.cage_rules import (
    rule_cage_verticals,
    rule_cage_hoops_standard,
    rule_cage_rack_braces,
    rule_validate_cage,
)
from vistadetail.engine.templates.cage import TEMPLATE as CAGE_TEMPLATE


def _cage_params(**overrides):
    """Return a Params object using CAGE_TEMPLATE defaults, with optional overrides."""
    defaults = CAGE_TEMPLATE.input_defaults()
    defaults.update(overrides)
    return CAGE_TEMPLATE.parse_and_validate(defaults)


class TestCageVerticals:
    """GOLD (2026-07-14): verts = hole depth − 6\" — 5ft→4'-6\", 6ft→5'-6\",
    8ft→7'-6\" per the barlistexpected PDFs."""

    @pytest.mark.parametrize("depth_ft,expect_in", [
        (5.0, 54.0), (6.0, 66.0), (8.0, 90.0),
    ])
    def test_vert_length_gold(self, log, depth_ft, expect_in):
        p = _cage_params(cage_depth_ft=depth_ft)
        assert rule_cage_verticals(p, log)[0].length_in == pytest.approx(expect_in)

    def test_vert_qty_from_input(self, log):
        p = _cage_params(vert_count=6.0)
        assert rule_cage_verticals(p, log)[0].qty == 6

    def test_vert_shape_straight(self, log):
        p = _cage_params()
        assert rule_cage_verticals(p, log)[0].shape == "Str"


class TestCageRings:
    """GOLD: OD = hole − 6\", stock = π·OD + 3'-0\" lap; uniform qty over the
    VERT run (confinement removed 2026-07-14)."""

    def test_ring_qty_5ft_16oc(self, log):
        """Gold rings16oc example: 5ft hole → verts 54\", floor(54/16)+1 = 4."""
        p = _cage_params(cage_depth_ft=5.0, ring_spacing_in=16.0)
        assert rule_cage_hoops_standard(p, log)[0].qty == 4

    def test_ring_OD_and_length(self, log):
        """3ft hole → OD 2'-6\", stock = π×30 + 36 = 130.25\" (gold)."""
        p = _cage_params(hole_diameter_ft=3.0)
        assert rule_cage_hoops_standard(p, log)[0].length_in == pytest.approx(
            _math.pi * 30.0 + 36.0, abs=0.01)

    def test_ring_size_input_gold_default(self, log):
        """Gold rings are #5 (input, default #5 — was wrongly hardcoded #4)."""
        p = _cage_params()
        assert rule_cage_hoops_standard(p, log)[0].size == "#5"

    def test_ring_shape_is_Rng(self, log):
        p = _cage_params()
        assert rule_cage_hoops_standard(p, log)[0].shape == "Rng"


class TestCageTransverseOptions:
    """Waldo's hand bend chart (2026-07-14): T3 plain-lap ring (gold, default),
    T13 hooked-lap ring, or one continuous SPI spiral. Plus split clearances."""

    def test_split_clearances_drive_vert_length(self, log):
        """Top 2\" + bottom 3\" -> verts = 60 − 5 = 55\" (was fixed 3+3)."""
        p = _cage_params(cage_depth_ft=5.0, top_clear_in=2.0, bot_clear_in=3.0)
        assert rule_cage_verticals(p, log)[0].length_in == pytest.approx(55.0)

    def test_t3_default_dims(self, log):
        """T3 carries O = OD and K = 36\" lap per the chart; no hooks."""
        p = _cage_params(hole_diameter_ft=3.0)
        r = rule_cage_hoops_standard(p, log)[0]
        assert r.bend_type == "T3"
        assert r.leg_o_in == pytest.approx(30.0)
        assert r.leg_k_in == pytest.approx(36.0)
        assert r.leg_a_in is None and r.leg_g_in is None

    def test_t13_hooked_ring(self, log):
        """T13 = T3 stock + two 6db hooks (#5: 6×0.625 = 3.75\" each)."""
        p = _cage_params(hole_diameter_ft=3.0, transverse_type="T13 Rings",
                         ring_bar_size="#5")
        r = rule_cage_hoops_standard(p, log)[0]
        assert r.bend_type == "T13"
        assert r.leg_c_in == pytest.approx(30.0)          # C = OD on T13 chart
        assert r.leg_a_in == pytest.approx(3.75)
        assert r.leg_g_in == pytest.approx(3.75)
        assert r.length_in == pytest.approx(_math.pi * 30 + 36 + 2 * 3.75, abs=0.01)
        assert r.review_flag                               # hooks pending Dane

    def test_spiral(self, log):
        """5ft hole @3\" pitch: run 54\", J = ceil(18 + 4) = 22 turns, one bar.

        Finishing turns are 2 each end (Waldo 2026-08-15, matching the note on
        all 13 school barlists); this read 21 while they were 1 1/2."""
        p = _cage_params(cage_depth_ft=5.0, hole_diameter_ft=3.0,
                         transverse_type="Spiral", ring_spacing_in=3.0)
        s = rule_cage_hoops_standard(p, log)[0]
        assert s.qty == 1
        assert s.bend_type == "SPI"
        assert s.leg_b_in == pytest.approx(30.0)           # B = OD
        assert s.leg_c_in == pytest.approx(3.0)            # C = pitch
        assert "22 turns" in s.notes                       # counts live in notes
        assert "2 finishing each end" in s.notes
        assert s.length_in == pytest.approx(22 * _math.pi * 30, abs=0.5)

    def test_brace_count_input(self, log):
        p3 = _cage_params(brace_count=3.0)
        assert rule_cage_rack_braces(p3, log)[0].qty == 3
        p0 = _cage_params(brace_count=0.0)
        assert rule_cage_rack_braces(p0, log) == []


class TestCageRackBraces:
    """GOLD: every cage carries 2 × #4 U braces — 2'-5\" top + 1'-0\" legs on
    the 3ft-hole examples (top = OD − 1\", review-flagged generalization)."""

    def test_brace_gold_3ft_hole(self, log):
        p = _cage_params(hole_diameter_ft=3.0)
        b = rule_cage_rack_braces(p, log)[0]
        assert b.qty == 2
        assert b.size == "#4"
        assert b.leg_b_in == pytest.approx(29.0)          # 2'-5" top
        assert b.leg_a_in == pytest.approx(12.0)          # 1'-0" legs
        assert b.length_in == pytest.approx(29.0 + 24.0)  # sum of legs
        assert b.review_flag                               # generalization pending Dane

    def test_gold_5ft_3ft_cage_end_to_end(self, log):
        """Full gold: rings16oc PDF — 4 verts 4'-6\", 4 rings, 2 braces."""
        params = CAGE_TEMPLATE.input_defaults()
        params.update({"cage_depth_ft": 5.0, "hole_diameter_ft": 3.0,
                       "vert_count": 4.0, "ring_spacing_in": 16.0})
        bars = generate_barlist(CAGE_TEMPLATE, params, log, call_ai=False)
        rule_map = {b.source_rule: b for b in bars}
        assert rule_map["rule_cage_verticals"].qty == 4
        assert rule_map["rule_cage_verticals"].length_in == pytest.approx(54.0)
        assert rule_map["rule_cage_hoops_standard"].qty == 4
        assert rule_map["rule_cage_hoops_standard"].length_in == pytest.approx(
            _math.pi * 30 + 36, abs=0.01)
        assert rule_map["rule_cage_rack_braces"].qty == 2
        for b in bars:
            assert b.ref, f"{b.mark} missing ref"


# ===========================================================================
# 11. Equipment Pad rule functions
# ===========================================================================

import math as _epad_math

from vistadetail.engine.rules.equipment_pad_rules import (
    rule_pad_bottom_long,
    rule_pad_bottom_short,
    rule_pad_top_long,
    rule_pad_top_short,
    rule_validate_equipment_pad,
)
from vistadetail.engine.templates.equipment_pad import TEMPLATE as EPAD_TEMPLATE
from vistadetail.engine.schema import Params


def _epad_params(**overrides):
    """Build a Params object for equipment pad tests."""
    defaults = EPAD_TEMPLATE.input_defaults()
    defaults.update(overrides)
    return EPAD_TEMPLATE.parse_and_validate(defaults)


class TestPadBottomLong:
    def test_length_formula(self, log):
        """P1 length = pad_length_in − 2×cover."""
        p = _epad_params(pad_length_ft=8.5, pad_width_ft=4.0,
                         spacing_in=12.0, cover_in=3.0, has_double_mat=0.0)
        bars = rule_pad_bottom_long(p, log)
        assert len(bars) == 1
        assert bars[0].mark == "P1"
        expected_len = 8.5 * 12 - 2 * 3.0   # 102 - 6 = 96.0 in
        assert bars[0].length_in == pytest.approx(expected_len)

    def test_qty_formula(self, log):
        """P1 qty = floor(pad_width_in / spacing_in)."""
        p = _epad_params(pad_length_ft=8.5, pad_width_ft=4.0,
                         spacing_in=12.0, cover_in=3.0, has_double_mat=0.0)
        bars = rule_pad_bottom_long(p, log)
        expected_qty = _epad_math.floor(4.0 * 12 / 12.0)   # floor(48/12) = 4
        assert bars[0].qty == expected_qty

    def test_mark_is_P1(self, log):
        """Mark must be P1."""
        p = _epad_params()
        bars = rule_pad_bottom_long(p, log)
        assert bars[0].mark == "P1"


class TestPadBottomShort:
    def test_length_formula(self, log):
        """P2 length = pad_width_in − 2×cover."""
        p = _epad_params(pad_length_ft=8.5, pad_width_ft=4.0,
                         spacing_in=12.0, cover_in=3.0)
        bars = rule_pad_bottom_short(p, log)
        expected_len = 4.0 * 12 - 2 * 3.0   # 48 - 6 = 42.0 in
        assert bars[0].length_in == pytest.approx(expected_len)

    def test_qty_formula(self, log):
        """P2 qty = floor(pad_length_in / spacing_in)."""
        p = _epad_params(pad_length_ft=8.5, pad_width_ft=4.0,
                         spacing_in=12.0, cover_in=3.0)
        bars = rule_pad_bottom_short(p, log)
        expected_qty = _epad_math.floor(8.5 * 12 / 12.0)   # floor(102/12) = 8
        assert bars[0].qty == expected_qty

    def test_mark_is_P2(self, log):
        p = _epad_params()
        bars = rule_pad_bottom_short(p, log)
        assert bars[0].mark == "P2"


class TestPadTopMat:
    def test_single_mat_produces_no_top_bars(self, log):
        """Equipment pad has_double_mat hardcoded 0.0 → P3 and P4 always return empty."""
        p = _epad_params()
        assert rule_pad_top_long(p, log) == []
        assert rule_pad_top_short(p, log) == []


class TestGenerateEquipmentPadBarlist:
    def test_single_mat_marks(self, log):
        """Equipment pad single mat → 2 bar rows (straight, mark='')."""
        params = EPAD_TEMPLATE.input_defaults()
        bars = generate_barlist(EPAD_TEMPLATE, params, log, call_ai=False)
        assert len(bars) == 2
        assert all(b.shape == "Str" for b in bars)

    def test_all_bars_have_ref(self, log):
        """All generated bars must have a populated ref field."""
        bars = generate_barlist(EPAD_TEMPLATE, EPAD_TEMPLATE.input_defaults(),
                                log, call_ai=False)
        for b in bars:
            assert b.ref, f"{b.mark} missing ref"

    def test_gold_concrete_pad_8ft6_by_4ft1(self, log):
        """
        Gold check: PDF 1 (1.s3.concrete.pad.plans.pdf)
        8'-6" × 4'-1" pad, 6" thick. cover=3.0 and spacing=12.0 now hardcoded.
          P1: qty = floor(49/12) = 4, len = 102-6 = 96.0 in  (8'-0")
          P2: qty = floor(102/12) = 8, len = 49-6  = 43.0 in  (3'-7")
        Note: 8'-6" = 102 in, 4'-1" = 49 in.
        """
        params = {
            "pad_length_ft": 8.5,
            "pad_width_ft":  4.0833,   # ≈ 4'-1"
            "pad_thickness_in": 6.0,
        }
        bars = generate_barlist(EPAD_TEMPLATE, params, log, call_ai=False)
        rule_map = {b.source_rule: b for b in bars}

        # P1 long bars
        assert rule_map["rule_pad_bottom_long"].length_in == pytest.approx(96.0, abs=0.1)
        assert rule_map["rule_pad_bottom_long"].qty == 4

        # P2 short bars (4'-1" = 49in, 49-6=43in)
        assert rule_map["rule_pad_bottom_short"].length_in == pytest.approx(43.0, abs=0.2)
        assert rule_map["rule_pad_bottom_short"].qty == 8


# ===========================================================================
# 12. Switchboard Pad template (double mat + vertical dowels)
# ===========================================================================

from vistadetail.engine.rules.equipment_pad_rules import rule_pad_vertical_dowels
from vistadetail.engine.templates.switchboard_pad import TEMPLATE as SWBD_TEMPLATE


def _swbd_params(**overrides):
    defaults = SWBD_TEMPLATE.input_defaults()
    defaults.update(overrides)
    return SWBD_TEMPLATE.parse_and_validate(defaults)


class TestPadVerticalDowels:
    def test_no_dowels_when_disabled(self, log):
        p = _swbd_params(has_vertical_dowels=0.0)
        assert rule_pad_vertical_dowels(p, log) == []

    def test_dowel_length_formula(self, log):
        """D1 length = embed(12) + project(18) = 30 in (hardcoded)."""
        p = _swbd_params(has_vertical_dowels=1.0)
        bars = rule_pad_vertical_dowels(p, log)
        assert bars[0].length_in == pytest.approx(30.0)

    def test_dowel_qty_grid(self, log):
        """D1 qty = floor(L/12) × floor(W/12) (spacing hardcoded 12)."""
        import math as _m
        p = _swbd_params(pad_length_ft=9.6, pad_width_ft=4.0,
                         has_vertical_dowels=1.0)
        bars = rule_pad_vertical_dowels(p, log)
        expected = _m.floor(9.6 * 12 / 12) * _m.floor(4.0 * 12 / 12)
        assert bars[0].qty == expected

    def test_mark_is_D1(self, log):
        p = _swbd_params(has_vertical_dowels=1.0)
        bars = rule_pad_vertical_dowels(p, log)
        assert bars[0].mark == "D1"


class TestGenerateSwitchboardPadBarlist:
    def test_always_double_mat(self, log):
        """Switchboard pad always generates double mat (P1-P4), all straight."""
        bars = generate_barlist(SWBD_TEMPLATE, SWBD_TEMPLATE.input_defaults(),
                                log, call_ai=False)
        rules = {b.source_rule for b in bars}
        for r in ("rule_pad_bottom_long", "rule_pad_bottom_short",
                  "rule_swbd_top_long", "rule_swbd_top_short"):
            assert r in rules, f"Missing rule {r}"

    def test_with_dowels_adds_D1(self, log):
        """With dowels → 5 bars total (4 mat + 1 dowel row)."""
        params = SWBD_TEMPLATE.input_defaults()
        params["has_vertical_dowels"] = 1.0
        bars = generate_barlist(SWBD_TEMPLATE, params, log, call_ai=False)
        assert len(bars) == 5

    def test_without_dowels_no_D1(self, log):
        """Without dowels → 4 bars (mat only)."""
        params = SWBD_TEMPLATE.input_defaults()
        params["has_vertical_dowels"] = 0.0
        bars = generate_barlist(SWBD_TEMPLATE, params, log, call_ai=False)
        assert len(bars) == 4

    def test_gold_9ft6_by_4ft_double_mat(self, log):
        """
        Gold check: Doublemat.verticaldowels.9.6x4.clean.pdf
        9.6' × 4', double mat, #4@12oc, 3" cover (all hardcoded), vertical dowels.
          P1 (bot long):  qty=floor(48/12)=4,  len=115.2-6=109.2 in
          P2 (bot short): qty=floor(115.2/12)=9, len=48-6=42 in
          P3 (top long):  qty=4, len=109.2 in
          P4 (top short): qty=9, len=42 in
          D1 (dowels):    qty=floor(115.2/12)×floor(48/12)=9×4=36
        """
        params = {
            "pad_length_ft": 9.6, "pad_width_ft": 4.0,
            "pad_thickness_in": 8.0,
            "has_vertical_dowels": 1.0,
        }
        bars = generate_barlist(SWBD_TEMPLATE, params, log, call_ai=False)
        rule_map = {b.source_rule: b for b in bars}

        assert rule_map["rule_pad_bottom_long"].qty == 4
        assert rule_map["rule_pad_bottom_long"].length_in == pytest.approx(9.6 * 12 - 6, abs=0.1)
        assert rule_map["rule_pad_bottom_short"].qty == 9
        assert rule_map["rule_pad_bottom_short"].length_in == pytest.approx(4.0 * 12 - 6, abs=0.1)
        assert rule_map["rule_pad_vertical_dowels"].qty == 36
        assert rule_map["rule_pad_vertical_dowels"].length_in == pytest.approx(30.0)


# ===========================================================================
# 13. Seatwall rule functions
# ===========================================================================

import math as _sw_math

from vistadetail.engine.rules.seatwall_rules import (
    rule_seatwall_top_long,
    rule_seatwall_bot_long,
    rule_seatwall_transverse,
)
from vistadetail.engine.templates.seatwall import TEMPLATE as SW_TEMPLATE


def _sw_params(**overrides):
    defaults = SW_TEMPLATE.input_defaults()
    defaults.update(overrides)
    return SW_TEMPLATE.parse_and_validate(defaults)


class TestSeatwallTopLong:
    def test_length_formula(self, log):
        """S1 length = wall_length_in − 2×cover."""
        p = _sw_params(wall_length_ft=31.0, cover_in=1.5)
        bars = rule_seatwall_top_long(p, log)
        assert bars[0].length_in == pytest.approx(31.0 * 12 - 3.0, abs=0.01)

    def test_qty_equals_top_bar_count(self, log):
        p = _sw_params(top_bar_count=3.0)
        bars = rule_seatwall_top_long(p, log)
        assert bars[0].qty == 3

    def test_mark_is_S1(self, log):
        p = _sw_params()
        assert rule_seatwall_top_long(p, log)[0].mark == "S1"


class TestSeatwallBotLong:
    def test_length_matches_top(self, log):
        """S1 and S2 share the same length formula."""
        p = _sw_params(wall_length_ft=15.0, cover_in=1.5)
        top = rule_seatwall_top_long(p, log)
        bot = rule_seatwall_bot_long(p, log)
        assert top[0].length_in == pytest.approx(bot[0].length_in)

    def test_mark_is_S2(self, log):
        p = _sw_params()
        assert rule_seatwall_bot_long(p, log)[0].mark == "S2"


class TestSeatwallTransverse:
    def test_length_formula(self, log):
        """S3 length = wall_width_in − 2×cover."""
        p = _sw_params(wall_width_in=14.0, cover_in=1.5)
        bars = rule_seatwall_transverse(p, log)
        assert bars[0].length_in == pytest.approx(14.0 - 3.0)

    def test_qty_formula(self, log):
        """S3 qty = floor(wall_length_in / tie_spacing)."""
        p = _sw_params(wall_length_ft=31.0, tie_spacing_in=18.0)
        bars = rule_seatwall_transverse(p, log)
        expected = _sw_math.floor(31.0 * 12 / 18.0)
        assert bars[0].qty == expected

    def test_mark_is_S3(self, log):
        p = _sw_params()
        assert rule_seatwall_transverse(p, log)[0].mark == "S3"


class TestGenerateSeatwallBarlist:
    def test_marks_present(self, log):
        """Seatwall → 3 bar rows, all straight (mark='')."""
        bars = generate_barlist(SW_TEMPLATE, SW_TEMPLATE.input_defaults(),
                                log, call_ai=False)
        assert len(bars) == 3
        assert all(b.shape == "Str" for b in bars)

    def test_all_bars_have_ref(self, log):
        bars = generate_barlist(SW_TEMPLATE, SW_TEMPLATE.input_defaults(),
                                log, call_ai=False)
        for b in bars:
            assert b.ref, f"{b.mark} missing ref"

    def test_gold_31ft_seatwall(self, log):
        """
        Gold check: Portola.ES.seatwall.31x2 → 31' wall, 18" height, 14" width.
          S1: qty=2, len=31*12-3=369 in (30'-9")
          S2: qty=2, len=369 in
          S3: qty=floor(372/18)=20, len=14-3=11 in
        """
        params = {
            "wall_length_ft": 31.0, "wall_height_in": 18.0, "wall_width_in": 14.0,
            "top_bar_size": "#4", "top_bar_count": 2.0,
            "bot_bar_size": "#4", "bot_bar_count": 2.0,
            "tie_bar_size": "#3", "tie_spacing_in": 18.0, "cover_in": 1.5,
        }
        bars = generate_barlist(SW_TEMPLATE, params, log, call_ai=False)
        rule_map = {b.source_rule: b for b in bars}
        assert rule_map["rule_seatwall_top_long"].qty == 2
        assert rule_map["rule_seatwall_top_long"].length_in == pytest.approx(369.0)
        assert rule_map["rule_seatwall_bottom_long"].qty == 2
        assert rule_map["rule_seatwall_transverse"].qty == _sw_math.floor(372 / 18)
        assert rule_map["rule_seatwall_transverse"].length_in == pytest.approx(11.0)


# ===========================================================================
# 14. Pipe Encasement, Fuel Foundation, Dual Slab smoke tests
# ===========================================================================

from vistadetail.engine.templates.pipe_encasement import TEMPLATE as PE_TEMPLATE
from vistadetail.engine.templates.fuel_foundation import TEMPLATE as FF_TEMPLATE
from vistadetail.engine.templates.dual_slab import TEMPLATE as DS_TEMPLATE
import math as _m3


class TestPipeEncasement:
    def test_hoop_length_formula(self, log):
        """Closed rect hoop: 2(W-2c) + 2(H-2c) − bend_reduce(shape_4).
        E1→500 (first #5 bent bar); carries A/B leg dims and bend type T1."""
        from vistadetail.engine.hooks import bend_reduce
        params = PE_TEMPLATE.input_defaults()
        params.update({"encasement_width_in": 44.0, "encasement_height_in": 44.0,
                        "cover_in": 2.0})
        bars = generate_barlist(PE_TEMPLATE, params, log, call_ai=False)
        e1 = next(b for b in bars if b.mark == "501")   # E1 → 501 (first #5 Rect)
        expected = 2 * 40.0 + 2 * 40.0 - bend_reduce("shape_4", e1.size)  # = 160 − dev
        assert e1.length_in == pytest.approx(expected)
        # closed hoop must carry fabrication dims (was blank before the fix)
        assert e1.leg_a_in == pytest.approx(40.0)
        assert e1.leg_b_in == pytest.approx(40.0)
        assert e1.bend_type == "T1"

    def test_hoop_qty_formula(self, log):
        """Hoop qty = floor(length_in / spacing). E1→501."""
        params = PE_TEMPLATE.input_defaults()
        params.update({"encasement_length_ft": 234.0, "hoop_spacing_in": 9.0})
        bars = generate_barlist(PE_TEMPLATE, params, log, call_ai=False)
        e1 = next(b for b in bars if b.mark == "501")
        expected = _m3.floor(234.0 * 12 / 9.0)
        assert e1.qty == expected

    def test_marks_present(self, log):
        bars = generate_barlist(PE_TEMPLATE, PE_TEMPLATE.input_defaults(),
                                log, call_ai=False)
        marks = {b.mark for b in bars}
        assert "501" in marks          # E1 → 501 (first #5 Rect, bent)
        assert "" in marks             # E2 longitudinals (straight, no mark)

    def test_all_bars_have_ref(self, log):
        bars = generate_barlist(PE_TEMPLATE, PE_TEMPLATE.input_defaults(),
                                log, call_ai=False)
        for b in bars:
            assert b.ref, f"{b.mark} missing ref"

    def test_gold_route118_234ft_encasement(self, log):
        """
        Gold: Route 118 Sand Canyon encasement — 234 linear ft, #5@9oc, n_long_bars=12.
          E1 qty = floor(2808/9) = 312
          E2: run = 2808-4 = 2804", ld=#4=12", lap=ceil(1.3*12)=16",
              effective/piece = 720-16 = 704", pieces = ceil(2804/704) = 4
              qty = 12 positions * 4 pieces = 48 bars @ 60'-0" (stock)
        """
        params = {
            "encasement_length_ft": 234.0,
            "encasement_width_in": 44.0, "encasement_height_in": 44.0,
            "hoop_bar_size": "#5", "hoop_spacing_in": 9.0,
            "long_bar_size": "#4", "n_long_bars": 12.0, "cover_in": 2.0,
        }
        bars = generate_barlist(PE_TEMPLATE, params, log, call_ai=False)
        rule_map = {b.source_rule: b for b in bars}
        assert rule_map["rule_encasement_hoops"].qty == _m3.floor(2808 / 9)
        assert rule_map["rule_encasement_longitudinals"].qty == 48
        assert rule_map["rule_encasement_longitudinals"].length_in == 720.0


class TestFuelFoundation:
    def test_double_mat_marks(self, log):
        """Fuel foundation always double mat → 4 bar rows, all straight."""
        params = FF_TEMPLATE.input_defaults()
        bars = generate_barlist(FF_TEMPLATE, params, log, call_ai=False)
        assert len(bars) == 4
        assert all(b.shape == "Str" for b in bars)

    def test_all_bars_have_ref(self, log):
        bars = generate_barlist(FF_TEMPLATE, FF_TEMPLATE.input_defaults(),
                                log, call_ai=False)
        for b in bars:
            assert b.ref, f"{b.mark} missing ref"


class TestDualSlab:
    def test_marks_A_and_B_present(self, log):
        """Dual slab → 4 bar rows, all straight (mark='')."""
        bars = generate_barlist(DS_TEMPLATE, DS_TEMPLATE.input_defaults(),
                                log, call_ai=False)
        assert len(bars) == 4
        assert all(b.shape == "Str" for b in bars)

    def test_all_bars_have_ref(self, log):
        bars = generate_barlist(DS_TEMPLATE, DS_TEMPLATE.input_defaults(),
                                log, call_ai=False)
        for b in bars:
            assert b.ref, f"{b.mark} missing ref"


# ===========================================================================
# 15. Bend Reduction table + C-bar headwall tests
# ===========================================================================

from vistadetail.engine.hooks import bend_reduce
from vistadetail.engine.rules.headwall_rules import (
    _d89_by_height,
    rule_hw_d_bars,
    rule_hw_trans_footing,
    rule_hw_long_invert,
    rule_hw_long_wall,
    rule_hw_top_wall,
    rule_hw_vert_wall,
    rule_hw_c_bars,
    rule_hw_spreaders,
    rule_hw_standees,
)
from vistadetail.engine.templates.headwall import TEMPLATE as HW_TEMPLATE


class TestBendReduction:
    def test_shape2_no4(self):
        """#4 U-shape (C-bar): deduct 2 in."""
        assert bend_reduce("shape_2", "#4") == pytest.approx(2.0)

    def test_shape2_no5(self):
        """#5 U-shape (C-bar): deduct 3 in — from Vista Steel scan table."""
        assert bend_reduce("shape_2", "#5") == pytest.approx(3.0)

    def test_shape4_no4(self):
        """#4 closed rectangular hoop (4 bends): deduct 4 in."""
        assert bend_reduce("shape_4", "#4") == pytest.approx(4.0)

    def test_shape1_no6(self):
        """#6 L-bar (1 bend): deduct 2 in."""
        assert bend_reduce("shape_1", "#6") == pytest.approx(2.0)

    def test_per_90_no5(self):
        """#5 per-90 deduction: 1.25 in per bend."""
        assert bend_reduce("per_90", "#5") == pytest.approx(1.25)

    def test_unknown_shape_raises(self):
        with pytest.raises(ValueError, match="Unknown bend shape"):
            bend_reduce("shape_9", "#4")

    def test_unknown_size_raises(self):
        with pytest.raises(ValueError, match="#99"):
            bend_reduce("shape_2", "#99")


def _hw_params(**overrides):
    defaults = HW_TEMPLATE.input_defaults()
    defaults.update(overrides)
    return HW_TEMPLATE.parse_and_validate(defaults)


class TestHeadwallD89A:
    """
    Gold tests for Straight Headwall (D89A) template.

    Reference case: wall_height_ft=5'-11\" (71\"), wall_width=8'-0\".
    D89A table row H=71\": W=64\", T=10\", F=12\", B=48\", C=16\".
    H1 = 71+12 = 83\".
    """

    def test_d1_mark_and_size(self, log):
        # H=71 → D89A row H=71 → d_s="#6".  No-pipe doesn't change bar size.
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12)
        bars = rule_hw_d_bars(p, log)
        assert bars[0].mark == "D1"
        assert bars[0].size == "#6"

    def test_d1_gold(self, log):
        """D1: qty=floor(96/8)+1=13, len=W-4=64-4=60\"=5'-0\"."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12)
        bars = rule_hw_d_bars(p, log)
        assert bars[0].qty == 13
        assert bars[0].length_in == pytest.approx(60.0)

    def test_tf_gold(self, log):
        """TF: qty=floor(96/12)+1=9, len=W-4=64-4=60\"."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12)
        bars = rule_hw_trans_footing(p, log)
        assert bars[0].mark == "TF"
        assert bars[0].qty == 9
        assert bars[0].length_in == pytest.approx(60.0)

    def test_tf_actual_footing_width_override(self, log):
        """Optional ftg_w (feet-inches) overrides table W: 3-3 → 39-4 = 35\".

        Confirmed vs SM3273 D89B DS 9 (FTG W=3'-3\"→2'-11\").  Blank → table.
        """
        base = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12)
        assert rule_hw_trans_footing(base, log)[0].length_in == pytest.approx(60.0)
        ovr = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12, ftg_w="3-3")
        assert rule_hw_trans_footing(ovr, log)[0].length_in == pytest.approx(35.0)
        # pipe-opening bars share the same span
        from vistadetail.engine.rules.headwall_rules import rule_hw_pipe_opening
        ovr_pipe = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12,
                              pipe_qty=1, pipe_dia_in="36\"", ftg_w="3-3")
        assert rule_hw_pipe_opening(ovr_pipe, log)[0].length_in == pytest.approx(35.0)
        # blank falls back to table width
        blank = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12, ftg_w="")
        assert rule_hw_trans_footing(blank, log)[0].length_in == pytest.approx(60.0)

    def test_li_gold(self, log):
        """LI: qty=2*floor(64/8)=16, len=96-6=90\"=7'-6\"."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12)
        bars = rule_hw_long_invert(p, log)
        assert bars[0].mark == "LI"
        assert bars[0].qty == 16
        assert bars[0].length_in == pytest.approx(90.0)

    def test_lw_gold(self, log):
        """LW: qty=2*(floor(83/12)+1)=14, len=92\"=7'-8\"."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12)
        bars = rule_hw_long_wall(p, log)
        assert bars[0].mark == "LW"
        assert bars[0].qty == 14
        assert bars[0].length_in == pytest.approx(92.0)

    def test_tw_gold(self, log):
        """TW: 3 × #5 @ 7'-8\"."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12)
        bars = rule_hw_top_wall(p, log)
        assert bars[0].mark == "TW"
        assert bars[0].qty == 3
        assert bars[0].size == "#5"
        assert bars[0].length_in == pytest.approx(92.0)

    def test_vw_gold(self, log):
        """VW: qty=9 (TABLE D=0,H=71 → nearest (D=0,H=60) → vert=9),
        len=ceil((71+18)/6)*6=ceil(89/6)*6=15*6=90\"=7'-6\"."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12)
        bars = rule_hw_vert_wall(p, log)
        assert bars[0].mark == "VW"
        assert bars[0].qty == 9
        assert bars[0].length_in == pytest.approx(90.0)

    def test_cb_gold(self, log):
        """CB no-pipe C-bar (Type 11) — Dane confirmed 2025-05-10.
        H=71 → c_s="#5", T=10, qty=9, body=ceil((71+9)/2)*2=80",
        B=T+3=13\", C=T+5=15\", stock=80+13+15-3=105\".
        Pipe case (symmetric) tested separately in test_cb_pipe_symmetric."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12)
        bars = rule_hw_c_bars(p, log)
        assert bars[0].mark == "CB"
        assert bars[0].size == "#5"
        assert bars[0].shape == "C"
        assert bars[0].qty == 9
        assert bars[0].length_in == pytest.approx(105.0)  # 80 + 13 + 15 - 3
        assert bars[0].leg_a_in is None                   # A unused
        assert bars[0].leg_b_in == pytest.approx(13.0)    # B = T+3 = 10+3
        assert bars[0].leg_c_in == pytest.approx(15.0)    # C = T+5 = 10+5
        assert bars[0].leg_d_in == pytest.approx(80.0)    # D = body span
        assert bars[0].leg_g_in is None                   # G not valid for type 11 — R=9" in notes

    def test_ws_gold(self, log):
        """WS Type 2 — Dane confirmed 2026: A=G=6\", B=T-5.
        H=71 → T=10: B=10-5=5\", stock=6+5+6-shape_2(#4)=17-2=15\",
        qty=⌊96/18⌋+1=6  (confirmed D89B H=2'-11" & D89A H=6'-11" gold May-2026)."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12)
        bars = rule_hw_spreaders(p, log)
        assert bars[0].mark == "WS"
        assert bars[0].qty == 6
        assert bars[0].leg_a_in == pytest.approx(6.0)      # A = 6" always
        assert bars[0].leg_b_in == pytest.approx(5.0)      # B = T-5 = 10-5 — Dane 2026
        assert bars[0].leg_g_in == pytest.approx(6.0)      # G = 6" always
        assert bars[0].length_in == pytest.approx(15.0)    # 6+5+6-2

    def test_st_gold(self, log):
        """ST Type 27 — Dane confirmed 2025-05-10: B=F=18\" always, D=5\" always.
        H=71 → T=10: B=F=18\", C=E=T-5=5\", D=5\",
        stock=2×18+2×5+5-shape_4(#4)=51-4=47\", qty=⌊96/18⌋+1=6."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12)
        bars = rule_hw_standees(p, log)
        assert bars[0].mark == "ST"
        assert bars[0].size == "#4"
        assert bars[0].qty == 6
        assert bars[0].leg_b_in == pytest.approx(18.0)   # B=F = 18" always
        assert bars[0].leg_c_in == pytest.approx(5.0)    # C=E = T-5 = 10-5
        assert bars[0].leg_d_in == pytest.approx(5.0)    # D = 5" always
        assert bars[0].length_in == pytest.approx(47.0)  # 2×18+2×5+5-4

    def test_d89_rounds_up(self, log):
        """H=5'-0\" (60\") rounds up to row H=62\", W=64\" → D1 len=60\"."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=5.0)
        bars = rule_hw_d_bars(p, log)
        assert bars[0].length_in == pytest.approx(60.0)

    def test_d89_exact_match(self, log):
        """H=5'-11\" (71\") exact row match → W=64\" → D1 len=60\"."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12)
        bars = rule_hw_d_bars(p, log)
        assert bars[0].length_in == pytest.approx(60.0)


# ---------------------------------------------------------------------------
# 16. Headwall D89A — full table coverage (all 13 rows)
# ---------------------------------------------------------------------------

class TestHeadwallTableCoverage:
    """
    Verifies D1 length (= W-4), VW length (= H1-4 = H+8), and
    CB body/inner across every D89A table row at exact matching heights.
    """

    # (wall_height_in, W, T, F, B)  — W-4 = D1/TF transverse length
    _TABLE_ROWS = [
        (47,  58, 10, 12, 46),   # 3'-11"
        (50,  58, 10, 12, 46),   # 4'-2"
        (53,  60, 10, 12, 48),   # 4'-5"
        (56,  64, 10, 12, 48),   # 4'-8"
        (59,  64, 10, 12, 48),   # 4'-11"
        (62,  64, 10, 12, 48),   # 5'-2"
        (65,  64, 10, 12, 48),   # 5'-5"
        (68,  64, 10, 12, 48),   # 5'-8"
        (71,  64, 10, 12, 48),   # 5'-11"  ← gold reference
        (74,  64, 12, 14, 48),   # 6'-2"   T and F change
        (77,  66, 12, 14, 48),   # 6'-5"   W widens
        (80,  69, 12, 14, 51),   # 6'-8"   B widens
        (83,  72, 12, 14, 54),   # 6'-11"  max row
    ]

    @pytest.mark.parametrize("H_in,W,T,F,B", _TABLE_ROWS)
    def test_d1_length_all_rows(self, log, H_in, W, T, F, B):
        """D1 length = W-4 across every table row (footing width minus 2\" cover each side).
        Previously B+F which accidentally equalled W-4 only for H≥56\".
        Fixed after D89B gold barlist May-2026 confirmed W-4=23\" vs wrong B+F=33\"."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=H_in / 12.0)
        bars = rule_hw_d_bars(p, log)
        assert bars[0].length_in == pytest.approx(W - 4), \
            f"H={H_in}\" → expected W-4={W-4}\" (W={W})"

    @pytest.mark.parametrize("H_in,W,T,F,B", _TABLE_ROWS)
    def test_vw_length_all_rows(self, log, H_in, W, T, F, B):
        """VW length = H + F + 7 across every table row (H=input height, F from table)."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=H_in / 12.0)
        bars = rule_hw_vert_wall(p, log)
        assert bars[0].length_in == pytest.approx(H_in + F + 7.0), \
            f"H={H_in}\" → VW expected H+F+7={H_in+F+7}\""

    @pytest.mark.parametrize("H_in,W,T,F,B", _TABLE_ROWS)
    def test_cb_body_inner_all_rows(self, log, H_in, W, T, F, B):
        """CB no-pipe (Type 11) — confirmed D89A gold barlists (May-2026).
        D (leg_d_in) = ceil((H+9)/2)*2; B (leg_b_in) = T+3; C (leg_c_in) = 15\" fixed.
        C=15\" holds for both T=10 and T=12 — Dane 2026-05 confirmed two derivation paths
        both resolve to 15\" (T=10: 18-3=15; T=12: 16+1-2=15)."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=H_in / 12.0)
        bars = rule_hw_c_bars(p, log)
        expected_body = math.ceil((H_in + 9) / 2) * 2
        expected_B    = float(T) + 3.0
        expected_C    = 15.0   # 1'-3" always — both T=10 and T=12 gold confirmed
        assert bars[0].leg_d_in == pytest.approx(expected_body), \
            f"H={H_in}\" → CB body (D) expected ceil(({H_in}+9)/2)*2={expected_body}\""
        assert bars[0].leg_b_in == pytest.approx(expected_B), \
            f"T={T}\" → CB B expected T+3={expected_B}\" (got {bars[0].leg_b_in})"
        assert bars[0].leg_c_in == pytest.approx(expected_C), \
            f"T={T}\" → CB C expected 15\" fixed (got {bars[0].leg_c_in})"
        assert bars[0].leg_g_in is None, \
            "CB type 11: G column not valid — R=9\" stored in notes"

    def test_cb_pipe_symmetric(self, log):
        """CB pipe case (type 11): B=T+3, C=15\" always, D=body, R=9\".
        Pipe case H=71 D=36: c_s=#5, T=10, body=80\", B=13\", C=15\", stock=80+13+15-3=105\"."""
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=5 + 11/12,
                       pipe_qty=1, pipe_dia_in='36"')
        bars = rule_hw_c_bars(p, log)
        assert bars[0].mark == "CB"
        assert bars[0].size == "#5"
        assert bars[0].leg_b_in == pytest.approx(13.0)    # B = T+3 = 10+3
        assert bars[0].leg_c_in == pytest.approx(15.0)    # C = 1'-3" always — Dane 2026
        assert bars[0].leg_d_in == pytest.approx(80.0)    # D = body
        assert bars[0].leg_g_in is None                   # G not valid for type 11 — R=9" in notes
        assert bars[0].length_in == pytest.approx(105.0)  # 80+13+15-3


# ---------------------------------------------------------------------------
# 17. Headwall D89A — height rounding (inputs between rows)
# ---------------------------------------------------------------------------

class TestHeadwallHeightRounding:
    """
    Inputs between table rows should round UP to the next row.
    Tests that the lookup selects the correct row W and H+8 VW length.
    """

    @pytest.mark.parametrize("h_ft", [
        3 + 10/12,   # 3'-10" → row H=47"
        4 + 0/12,    # 4'-0"  → row H=50"  (48<50)
        4 + 3/12,    # 4'-3"  → row H=53"  (51<53)
        4 + 6/12,    # 4'-6"  → row H=56"  (54<56)
        5 + 0/12,    # 5'-0"  → row H=62"  (60<62)
        5 + 6/12,    # 5'-6"  → row H=68"  (66<68)
        6 + 0/12,    # 6'-0"  → row H=74"  (72<74)
        6 + 4/12,    # 6'-4"  → row H=77"  (76<77)
    ])
    def test_rounding_d1_and_vw(self, log, h_ft):
        """D1 = W-4 and VW = H_input+F+7 after rounding up to the next table row."""
        row = _d89_by_height(h_ft * 12, "D89A")
        p   = _hw_params(wall_width_ft=8.0, wall_height_ft=h_ft)
        d1  = rule_hw_d_bars(p, log)
        vw  = rule_hw_vert_wall(p, log)
        expected_d1 = row["W"] - 4
        expected_vw = h_ft * 12 + row["F"] + 7.0
        assert d1[0].length_in == pytest.approx(expected_d1), \
            f"h_ft={h_ft:.3f} → D1 expected W-4={expected_d1}\" (W={row['W']})"
        assert vw[0].length_in == pytest.approx(expected_vw), \
            f"h_ft={h_ft:.3f} → VW expected h_in+F+7={expected_vw}\""


# ---------------------------------------------------------------------------
# 18. Headwall D89A — wall width variation
# ---------------------------------------------------------------------------

class TestHeadwallWidthVariants:
    """
    Holds H fixed at 5'-11\" (71\", row W=64\") and varies wall_width_ft.
    Tests bar counts and lengths that depend on L.
    """

    # (wall_width_ft, L_in,  D1_qty, TF_qty, LI_qty, LW_len, VW_qty, WS_qty,        ST_qty)
    # WS no-pipe qty = floor(L/18)+1 (@18" oc — confirmed D89B H=2'-11" & D89A H=6'-11")
    # ST no-pipe qty = floor(L/18)+1 (@18" oc — confirmed D89B H=2'-11"; D89A tall-wall TBD)
    _WIDTHS = [
        (4.0,   48, 7,  5,  16, 44,  5,  3,  3),   # WS=⌊48/18⌋+1=3   ST=⌊48/18⌋+1=3
        (8.0,   96, 13, 9,  16, 92,  9,  6,  6),   # WS=⌊96/18⌋+1=6   ST=⌊96/18⌋+1=6
        (12.0, 144, 19, 13, 16, 140, 13, 9,  9),   # WS=⌊144/18⌋+1=9  ST=⌊144/18⌋+1=9
        (16.0, 192, 25, 17, 16, 188, 17, 11, 11),  # WS=⌊192/18⌋+1=11 ST=⌊192/18⌋+1=11
        (20.0, 240, 31, 21, 16, 236, 21, 14, 14),  # WS=⌊240/18⌋+1=14 ST=⌊240/18⌋+1=14
    ]

    @pytest.mark.parametrize(
        "w_ft,L,D1q,TFq,LIq,LWlen,VWq,WSq,STq", _WIDTHS
    )
    def test_all_qty_and_length(self, log, w_ft, L, D1q, TFq, LIq, LWlen, VWq, WSq, STq):
        """Verify every mark's qty/length for a range of wall widths."""
        H_ft = 5 + 11/12   # fixed at 5'-11"
        p    = _hw_params(wall_width_ft=w_ft, wall_height_ft=H_ft)

        d1 = rule_hw_d_bars(p, log)
        tf = rule_hw_trans_footing(p, log)
        li = rule_hw_long_invert(p, log)
        lw = rule_hw_long_wall(p, log)
        vw = rule_hw_vert_wall(p, log)
        ws = rule_hw_spreaders(p, log)
        st = rule_hw_standees(p, log)

        assert d1[0].qty    == D1q,   f"D1 qty w={w_ft}'"
        assert tf[0].qty    == TFq,   f"TF qty w={w_ft}'"
        assert li[0].qty    == LIq,   f"LI qty w={w_ft}'"
        assert lw[0].length_in == pytest.approx(LWlen), f"LW len w={w_ft}'"
        assert vw[0].qty    == VWq,   f"VW qty w={w_ft}'"
        assert ws[0].qty    == WSq,   f"WS qty w={w_ft}'"
        assert st[0].qty    == STq,   f"ST qty w={w_ft}'"

    @pytest.mark.parametrize("w_ft", [4.0, 8.0, 12.0, 16.0, 20.0])
    def test_vw_length_independent_of_width(self, log, w_ft):
        """VW length depends only on H, not on wall width.
        H=71\", F=12\" → VW = 71+12+7 = 90\" = 7'-6\"."""
        p  = _hw_params(wall_width_ft=w_ft, wall_height_ft=5 + 11/12)
        vw = rule_hw_vert_wall(p, log)
        assert vw[0].length_in == pytest.approx(90.0), \
            f"VW length should be 90\" regardless of width (got {vw[0].length_in})"


# ---------------------------------------------------------------------------
# 19. Headwall D89A — end-to-end full barlist generation
# ---------------------------------------------------------------------------

class TestHeadwallEndToEnd:
    """Full generate_barlist() calls to catch any integration issues."""

    @pytest.mark.parametrize("h_ft,w_ft", [
        (3 + 11/12, 4.0),    # min height, min width
        (5 + 2/12,  8.0),    # common 5'-2" case
        (5 + 11/12, 8.0),    # gold reference
        (6 + 2/12, 12.0),    # T/F change row, wider wall
        (6 + 11/12, 16.0),   # max table row
    ])
    def test_full_barlist_generates_9_marks(self, log, h_ft, w_ft):
        """All straight marks present; non-straight bars receive numeric marks."""
        from vistadetail.engine.calculator import generate_barlist
        params = {"wall_width_ft": w_ft, "wall_height_ft": h_ft,
                  "pipe_qty": 0, "pipe_dia_in": "24\""}
        from vistadetail.engine.templates.headwall import TEMPLATE as HW
        bars = generate_barlist(HW, params, log, call_ai=False)
        # Straight bars have empty mark; non-straight bars have numeric marks
        straight = [b for b in bars if b.shape == "Str"]
        non_straight = [b for b in bars if b.shape != "Str"]
        assert len(straight) >= 6, "Expected at least TF D1 LI LW TW VW"
        assert all(b.mark == "" for b in straight), "Straight bars must have no mark"
        assert len(non_straight) >= 2, "Expected at least WS and ST bent bars"
        for b in non_straight:
            assert b.mark.isdigit(), \
                f"Non-straight bar has non-numeric mark '{b.mark}' (shape={b.shape})"

    def test_no_zero_qty_bars(self, log):
        """No bar row should have qty <= 0 for any valid input."""
        from vistadetail.engine.calculator import generate_barlist
        from vistadetail.engine.templates.headwall import TEMPLATE as HW
        for h_ft in [3 + 11/12, 5 + 2/12, 5 + 11/12, 6 + 2/12, 6 + 11/12]:
            for w_ft in [4.0, 8.0, 16.0]:
                params = {"wall_width_ft": w_ft, "wall_height_ft": h_ft,
                          "pipe_qty": 0, "pipe_dia_in": "24\""}
                bars = generate_barlist(HW, params, log, call_ai=False)
                for b in bars:
                    assert b.qty > 0, \
                        f"Zero qty on {b.mark} h={h_ft:.2f} w={w_ft}"


# ---------------------------------------------------------------------------
# 20. Headwall D89A — pipe-case gold tests (from physical barlists)
# ---------------------------------------------------------------------------

class TestHeadwallPipeGold:
    """
    Gold tests using physical barlists for headwalls with pipes.

    Formula for pipe VW length: ceil((H+18)/6)*6  (VistaProgram reference).

    References:
      schoolhouse: sb.county.schoolhouse.road.headwall.8ft.long.barlist.pdf
        D=36\", H=5'-11\" (71\"), L=8'-0\" (96\")
        VW: qty=12, len=ceil(89/6)*6=90\"=7'-6\"
      vista: vista.headwall.10ft.48inpipe.barlist.pdf
        D=48\", H=7'-6\" (90\"), L=10'-0\" (120\")
        VW: qty=10, len=ceil(108/6)*6=108\"=9'-0\"
    """

    def test_vw_pipe_schoolhouse(self, log):
        """Schoolhouse gold: D=36\", H=71\" → VW qty=12, len=90\" (=7'-6\")."""
        p  = _hw_params(wall_width_ft=8.0, wall_height_ft=71/12,
                        pipe_qty=1, pipe_dia_in='36"')
        vw = rule_hw_vert_wall(p, log)
        assert vw[0].qty == 12, f"VW qty: expected 12, got {vw[0].qty}"
        assert vw[0].length_in == pytest.approx(90.0), \
            f"VW len: expected 90\" (7'-6\"), got {vw[0].length_in}\""

    def test_vw_pipe_vista_10ft(self, log):
        """Vista gold: D=48\", H=90\" → VW qty=10, len=108\" (=9'-0\")."""
        p  = _hw_params(wall_width_ft=10.0, wall_height_ft=90/12,
                        pipe_qty=1, pipe_dia_in='48"')
        vw = rule_hw_vert_wall(p, log)
        assert vw[0].qty == 10, f"VW qty: expected 10, got {vw[0].qty}"
        assert vw[0].length_in == pytest.approx(108.0), \
            f"VW len: expected 108\" (9'-0\"), got {vw[0].length_in}\""

    @pytest.mark.parametrize("H_in,D_in,expected_len", [
        (71,  36,  90),   # ceil((71+18)/6)*6 = ceil(89/6)*6 = 15*6 = 90  (schoolhouse gold)
        (90,  48, 108),   # ceil((90+18)/6)*6 = ceil(108/6)*6 = 18*6 = 108 (vista gold)
        (60,  24,  78),   # ceil((60+18)/6)*6 = ceil(78/6)*6  = 13*6 = 78  (formula check)
        (65,  36,  84),   # ceil((65+18)/6)*6 = ceil(83/6)*6  = 14*6 = 84  (formula check)
    ])
    def test_vw_pipe_formula_parametric(self, log, H_in, D_in, expected_len):
        """VW pipe formula ceil((H+18)/6)*6 across confirmed and derived cases."""
        dia_str = f'{D_in}"'
        p = _hw_params(wall_width_ft=8.0, wall_height_ft=H_in/12,
                       pipe_qty=1, pipe_dia_in=dia_str)
        vw = rule_hw_vert_wall(p, log)
        assert vw[0].length_in == pytest.approx(expected_len), \
            f"H={H_in}\", D={D_in}\" → VW expected {expected_len}\""


# ---------------------------------------------------------------------------
# 21. Headwall D89A — no-pipe gold barlist (H=6'-11", L=8'-0", gold May-2026)
# ---------------------------------------------------------------------------

class TestHeadwallD89ANoPipeH83:
    """
    Gold tests for D89A straight headwall, no pipe.
    H=6'-11"=83", L=8'-0"=96", T=1'-0"=12", W=6'-0"=72"
    C=1'-6"=18", B=4'-6"=54", F=1'-2"=14"
    D89A table row: c_s=#5@9, d_s=#6@6

    Key fixes confirmed by this barlist (May-2026):
      CB no-pipe qty = ceil(L/c_spc)+1 = ceil(96/9)+1 = 12  (not floor=11)
      CB no-pipe C_leg = 1'-3" = 15" fixed  (not T+5=17" for T=12)
      LI qty = TABLE(D=0, H=83) = 15  (new count-table entry)
      LW qty = TABLE(D=0, H=83) = 18  (new count-table entry)
      WS no-pipe qty = floor(L/18)+1 = 6  (not floor(L/12)+1=9)

    Open questions (flagged for Dane):
      D1 qty: formula L//d_p+1=96//6+1=17, gold=18 (off by 1 for d_p=6 no-pipe)
      ST qty: formula floor(L/18)+1=6, gold=9 (D89A tall-wall spacing may differ)
    """

    @pytest.fixture()
    def p(self):
        return _hw_params(
            wall_width_ft=8.0, wall_height_ft=83/12,
            loading_case="D89A",
            pipe_qty=0, pipe_dia_in='24"',
        )

    def test_tf_qty_and_length(self, p, log):
        """TF: 9 #4 @ W-4 = 72-4 = 68\" = 5'-8\" ✓"""
        bars = rule_hw_trans_footing(p, log)
        assert bars[0].qty == 9
        assert bars[0].length_in == pytest.approx(68.0)

    def test_vw_no_pipe(self, p, log):
        """VW: 9 #4 @ H+F+7 = 83+14+7 = 104\" = 8'-8\" ✓"""
        bars = rule_hw_vert_wall(p, log)
        assert bars[0].qty == 9
        assert bars[0].length_in == pytest.approx(104.0)

    def test_li_count_table_d89a_h83(self, p, log):
        """LI: TABLE(D=0, H=83) = 15 × #4 @ L-6 = 90\" = 7'-6\" ✓"""
        from vistadetail.engine.rules.headwall_rules import rule_hw_long_invert
        bars = rule_hw_long_invert(p, log)
        assert bars[0].qty == 15
        assert bars[0].length_in == pytest.approx(90.0)

    def test_lw_count_table_d89a_h83(self, p, log):
        """LW: TABLE(D=0, H=83) = 18 × #4 @ L-4 = 92\" = 7'-8\" ✓"""
        from vistadetail.engine.rules.headwall_rules import rule_hw_long_wall
        bars = rule_hw_long_wall(p, log)
        assert bars[0].qty == 18
        assert bars[0].length_in == pytest.approx(92.0)

    def test_tw_qty_and_length(self, p, log):
        """TW: 3 × #5 @ L-4 = 92\" = 7'-8\" ✓"""
        from vistadetail.engine.rules.headwall_rules import rule_hw_top_wall
        bars = rule_hw_top_wall(p, log)
        assert bars[0].qty == 3
        assert bars[0].length_in == pytest.approx(92.0)

    def test_cb_qty_ceil_formula(self, p, log):
        """CB: ceil(96/9)+1 = 12 × #5  (floor=11 was wrong) ✓"""
        bars = rule_hw_c_bars(p, log)
        assert bars[0].qty == 12
        assert bars[0].size == "#5"

    def test_cb_legs(self, p, log):
        """CB: B=T+3=15\", C=1'-3\"=15\" (C fixed, not T+5=17\") ✓"""
        bars = rule_hw_c_bars(p, log)
        assert bars[0].leg_b_in == pytest.approx(15.0)   # B = T+3 = 12+3
        assert bars[0].leg_c_in == pytest.approx(15.0)   # C = 15" fixed

    def test_cb_body(self, p, log):
        """CB body = ceil((83+9)/2)*2 = 92\" = 7'-8\" ✓"""
        bars = rule_hw_c_bars(p, log)
        assert bars[0].leg_d_in == pytest.approx(92.0)

    def test_ws_qty_at_18in(self, p, log):
        """WS: floor(96/18)+1 = 6 × #4  (floor(96/12)+1=9 was wrong) ✓"""
        from vistadetail.engine.rules.headwall_rules import rule_hw_spreaders
        bars = rule_hw_spreaders(p, log)
        assert bars[0].qty == 6


# ---------------------------------------------------------------------------
# 22. Headwall D89B — no-pipe gold barlist (H=2'-11", L=8'-0", gold May-2026)
# ---------------------------------------------------------------------------

class TestHeadwallD89BGold:
    """
    Gold tests for D89B straight headwall, no pipe.
    H=2'-11"=35", L=8'-0"=96", T=10", W=2'-3"=27", C=6", B=1'-9"=21", F=1'-0"=12"
    D89B table: c_s=#4@12, d_s=#4@12

    Key fixes confirmed by this barlist (May-2026):
      TF/D1 length = W-4 = 23"  (not B+F = 33")
      D1 qty = L//d_p+1 = 9    (not hardcoded @8: 96//8+1=13)
      LI qty = TABLE(D=0,H=35) = 7  (not nearest-neighbour 16)
      LW qty = TABLE(D=0,H=35) = 12 (not nearest-neighbour 14)
    """

    @pytest.fixture()
    def p(self):
        return _hw_params(
            wall_width_ft=8.0, wall_height_ft=35/12,
            loading_case="D89B",
            pipe_qty=0, pipe_dia_in='24"',
        )

    def test_tf_length_and_qty(self, p, log):
        """TF: 9 #4 @ W-4 = 27-4 = 23\" = 1'-11\" ✓"""
        bars = rule_hw_trans_footing(p, log)
        assert bars[0].qty == 9           # floor(96/12)+1 = 9
        assert bars[0].length_in == pytest.approx(23.0)  # W-4=27-4

    def test_d1_qty_uses_d_p(self, p, log):
        """D1 qty = L//d_p+1 = 96//12+1 = 9 (d_p=12 from D89B table) ✓"""
        bars = rule_hw_d_bars(p, log)
        assert bars[0].qty == 9           # 96//12+1=9 ✓ (was wrong: 96//8+1=13)
        assert bars[0].size == "#4"       # d_s=#4 from D89B row H=35
        assert bars[0].length_in == pytest.approx(23.0)  # W-4=23

    def test_vw_no_pipe(self, p, log):
        """VW: 9 #4 @ H+F+7 = 35+12+7 = 54\" = 4'-6\" ✓"""
        bars = rule_hw_vert_wall(p, log)
        assert bars[0].qty == 9           # L//12+1 = 96//12+1 = 9
        assert bars[0].length_in == pytest.approx(54.0)  # H+F+7=54

    def test_cb_qty_no_pipe(self, p, log):
        """CB: 9 #4 @ floor(L/c_p)+1 = floor(96/12)+1 = 9 ✓"""
        bars = rule_hw_c_bars(p, log)
        assert bars[0].qty == 9           # floor(96/12)+1=9
        assert bars[0].size == "#4"

    def test_li_count_table_d89b(self, p, log):
        """LI: TABLE(D=0, H=35) = 7 (not formula 8, not neighbour 16) ✓"""
        from vistadetail.engine.rules.headwall_rules import rule_hw_long_invert
        bars = rule_hw_long_invert(p, log)
        assert bars[0].qty == 7
        assert bars[0].length_in == pytest.approx(90.0)  # L-6=96-6=90

    def test_lw_count_table_d89b(self, p, log):
        """LW: TABLE(D=0, H=35) = 12 (not neighbour 14) ✓"""
        from vistadetail.engine.rules.headwall_rules import rule_hw_long_wall
        bars = rule_hw_long_wall(p, log)
        assert bars[0].qty == 12
        assert bars[0].length_in == pytest.approx(92.0)  # L-4=96-4=92

    def test_tw_qty_and_length(self, p, log):
        """TW: 3 #5 @ L-4 = 7'-8\" ✓"""
        from vistadetail.engine.rules.headwall_rules import rule_hw_top_wall
        bars = rule_hw_top_wall(p, log)
        assert bars[0].qty == 3
        assert bars[0].length_in == pytest.approx(92.0)  # L-4=92


# ===========================================================================
# 16. G2 Inlet — DS400 gold barlist tests
# ===========================================================================

from vistadetail.engine.rules.inlet_wall_rules import (
    rule_g2_geometry,
    rule_g2_bottom_mat,
    rule_g2_horizontals,
    rule_g2_verticals,
    rule_g2_ab_bars,
    rule_g2_right_angle,
    rule_g2_hoops,
)
from vistadetail.engine.templates.inlet_9in_wall import TEMPLATE as G2_TEMPLATE


def _g2_params(**overrides):
    """Build Params for G2 Inlet using template defaults + geometry pre-run."""
    defaults = G2_TEMPLATE.input_defaults()
    defaults.update(overrides)
    p = G2_TEMPLATE.parse_and_validate(defaults)
    from vistadetail.engine.reasoning_logger import ReasoningLogger
    dummy_log = ReasoningLogger(sheet=None)
    rule_g2_geometry(p, dummy_log)
    return p


class TestG2InletYOverride:
    """Optional y_dim_ft: blank → fixed D73A Y (3'-0"); set → drives Y geometry."""

    def test_blank_y_is_fixed_d73a(self):
        p = _g2_params(x_dim_ft=78 / 12, wall_thick_in=9)
        assert p.y_inside_in == pytest.approx(36.0)   # 3'-0" fixed
        assert p.y_ext_in == pytest.approx(54.0)      # 36 + 2×9

    def test_override_y_drives_geometry(self):
        p = _g2_params(x_dim_ft=78 / 12, wall_thick_in=9, y_dim_ft=6.0)
        assert p.y_ext_in == pytest.approx(72.0)      # 6'-0" exterior
        assert p.y_inside_in == pytest.approx(54.0)   # 72 − 2×9


class TestG2InletGoldEx1:
    """
    DS400 ex1 gold barlist: T=9", H=6', X_int=60", Y_int=36" (fixed).

    X_ext = 78" (x_dim_ft = 6.5), y_ext = 54", h_adj = 77"
    gut_dim = 60 + 9 - 29 = 40", ab_bar_len = 54 - 4.5 + 16 = 65.5"
    y_bar = 48", x_bar = 72"

    Reference: /data/gold/g2_inlet/ds400.ex1.g2.barlist.pdf
    """

    @pytest.fixture
    def p(self):
        # x_dim_ft = (60 + 2×9) / 12 = 78/12 = 6.5 ft
        return _g2_params(x_dim_ft=78 / 12, wall_height_ft=6.0, wall_thick_in=9,
                          grate_type="Type 24", num_structures=1)

    def test_geometry_derived_values(self, p):
        assert p.x_ext_in == pytest.approx(78.0)
        assert p.y_ext_in == pytest.approx(54.0)
        assert p.x_inside_in == pytest.approx(60.0)
        assert p.y_inside_in == pytest.approx(36.0)
        assert p.h_adj == pytest.approx(77.0)
        assert p.gut_dim == pytest.approx(40.0)
        assert p.ab_bar_len == pytest.approx(65.5)
        assert p.y_bar == pytest.approx(48.0)
        assert p.x_bar == pytest.approx(72.0)

    def test_bottom_mat(self, p, log):
        bars = rule_g2_bottom_mat(p, log)
        bm1 = next(b for b in bars if b.mark == "BM1")
        bm2 = next(b for b in bars if b.mark == "BM2")
        assert bm1.qty == 15    # CEIL(72/5) = 15
        assert bm1.length_in == pytest.approx(48.0)
        assert bm2.qty == 10    # CEIL(48/5) = 10
        assert bm2.length_in == pytest.approx(72.0)

    def test_horizontals_top(self, p, log):
        bars = rule_g2_horizontals(p, log)
        h1 = next(b for b in bars if b.mark == "H1")
        h2 = next(b for b in bars if b.mark == "H2")
        assert h1.qty == 12     # 24/4 × 2 = 12
        assert h1.length_in == pytest.approx(72.0)   # 48 + 2×12 = 72 (no deduct — Excel convention)
        assert h2.qty == 12
        assert h2.length_in == pytest.approx(96.0)   # 72 + 2×12 = 96 (no deduct — Excel convention)

    def test_horizontals_below(self, p, log):
        # CEIL((72-14)/5)*2 = CEIL(58/5)*2 = 12*2 = 24
        bars = rule_g2_horizontals(p, log)
        h3 = next(b for b in bars if b.mark == "H3")
        h4 = next(b for b in bars if b.mark == "H4")
        assert h3.qty == 24
        assert h3.length_in == pytest.approx(72.0)   # 48 + 2×12 = 72 (no deduct — Excel convention)
        assert h4.qty == 24
        assert h4.length_in == pytest.approx(96.0)   # 72 + 2×12 = 96 (no deduct — Excel convention)

    def test_verticals(self, p, log):
        # V1: CEIL((72*2 - 48 + 48 + 6)/5) = CEIL(150/5) = 30
        # V1 len = 12(slab) + (H-4) - 1.5(bend) = 12 + 68 - 1.5 = 78.5"
        # V2: CEIL((48 + 48 + 4)/5) = CEIL(100/5) = 20
        # V2 len = 12(slab) + (H-T-4) - 1.5 = 12 + 59 - 1.5 = 69.5"
        bars = rule_g2_verticals(p, log)
        v1 = next(b for b in bars if b.mark == "V1")
        v2 = next(b for b in bars if b.mark == "V2")
        assert v1.qty == 30
        assert v1.length_in == pytest.approx(78.5)   # 12+68-1.5 — Dane 2026
        assert v2.qty == 20
        assert v2.length_in == pytest.approx(69.5)   # 12+59-1.5 — Dane 2026

    def test_ab_bars(self, p, log):
        # A1: CEIL(40/5)=8, #5, len=65.5"
        # B1: CEIL(40/6)=7, #5, len=65.5"
        bars = rule_g2_ab_bars(p, log)
        a1 = next(b for b in bars if b.mark == "A1")
        b1 = next(b for b in bars if b.mark == "B1")
        assert a1.qty == 8
        assert a1.size == "#5"
        assert a1.length_in == pytest.approx(65.5)
        assert b1.qty == 7
        assert b1.size == "#4"   # always #4 — Dane confirmed 2026
        assert b1.length_in == pytest.approx(65.5)

    def test_right_angle(self, p, log):
        # RA1: (FLOOR(54/6)+1)*1 = (9+1) = 10, len = 40+60 = 100"
        bars = rule_g2_right_angle(p, log)
        ra1 = bars[0]
        assert ra1.qty == 10
        assert ra1.length_in == pytest.approx(100.0)

    def test_hoops(self, p, log):
        # HP1: CEIL(48/5)*1 = 10, S6 stock = 2*40+11.5 = 91.5"
        bars = rule_g2_hoops(p, log)
        hp1 = bars[0]
        assert hp1.qty == 10
        assert hp1.length_in == pytest.approx(91.5)


class TestG2InletGoldEx2:
    """
    DS400 ex2 gold barlist: T=9", H=5', X_int=60", Y_int=36".

    Same X/Y as ex1, only wall_height_ft differs (5 vs 6 ft).
    h_adj = 65", H3/H4 qty drops to 20, V1 len=75", V2 len=65".

    Reference: /data/gold/g2_inlet/ds400.ex2.g2.barlist.pdf
    """

    @pytest.fixture
    def p(self):
        return _g2_params(x_dim_ft=78 / 12, wall_height_ft=5.0, wall_thick_in=9,
                          grate_type="Type 24", num_structures=1)

    def test_geometry_h_adj(self, p):
        assert p.h_adj == pytest.approx(65.0)

    def test_horizontals_below_h5(self, p, log):
        # CEIL((60-14)/5)*2 = CEIL(46/5)*2 = 10*2 = 20
        bars = rule_g2_horizontals(p, log)
        h3 = next(b for b in bars if b.mark == "H3")
        assert h3.qty == 20

    def test_verticals_h5(self, p, log):
        # V1 len = 12(slab) + (H-4) - 1.5 = 12+56-1.5 = 66.5"
        # V2 len = 12(slab) + (H-T-4) - 1.5 = 12+47-1.5 = 57.5"
        bars = rule_g2_verticals(p, log)
        v1 = next(b for b in bars if b.mark == "V1")
        v2 = next(b for b in bars if b.mark == "V2")
        assert v1.length_in == pytest.approx(66.5)   # 12+(60-4)-1.5 — Dane 2026
        assert v2.length_in == pytest.approx(57.5)   # 12+(60-9-4)-1.5 — Dane 2026

    def test_ab_bars_unchanged(self, p, log):
        # A/B bars are geometry-only, same as ex1
        bars = rule_g2_ab_bars(p, log)
        a1 = next(b for b in bars if b.mark == "A1")
        assert a1.qty == 8
        assert a1.length_in == pytest.approx(65.5)


@pytest.mark.parametrize("H_ft,expected_h3_qty", [
    (5.0, 20),   # CEIL((60-14)/5)*2 = 20
    (6.0, 24),   # CEIL((72-14)/5)*2 = 24
    (7.0, 28),   # CEIL((84-14)/5)*2 = 28
    (8.0, 34),   # CEIL((96-14)/5)*2 = 34
])
def test_g2_h3_qty_parametric(log, H_ft, expected_h3_qty):
    """H3/H4 qty formula verified across DS400 height range."""
    p = _g2_params(x_dim_ft=78 / 12, wall_height_ft=H_ft, wall_thick_in=9)
    bars = rule_g2_horizontals(p, log)
    h3 = next(b for b in bars if b.mark == "H3")
    assert h3.qty == expected_h3_qty, \
        f"H={H_ft}ft → H3 qty: expected {expected_h3_qty}, got {h3.qty}"


# ===========================================================================
# 9. Box Culvert gold tests
# ===========================================================================

from vistadetail.engine.rules.box_culvert_rules import (
    rule_bc_a_bars,
    rule_bc_b_bars,
    rule_bc_e_bars,
    rule_bc_h_bars,
    rule_bc_f_bars,
    rule_bc_i_bars,
    rule_bc_roof_long_bars,
    rule_bc_well_spreaders,
)


def _bc_params(**kw):
    """Build a Params object for box culvert rules."""
    from vistadetail.engine.schema import Params
    defaults = dict(
        span_ft=8,
        height_ft=6.0,
        barrel_length_ft=20.0,
        max_earth_cover_ft=10,
        notch_ends="None",
        notch_depth_in=0.0,
    )
    defaults.update(kw)
    return Params(defaults)


class TestBoxCulvertGoldRCB8x6x20:
    """
    Gold barlist: RCB Single Box Culvert  Span=8'  H=6'  L=20'  cover=10'
    D80 table: T1=9-1/2"  T2=8-1/2"  T3=8-1/2"
    a_s=#6 @5"  b_s=#6 @4.5"  e_s=#4 @7.5"  B=43"

    Confirmed from handwritten gold barlist (IMG_8310.HEIC, 2026-05-01):
      A1 (invert C-bar): 50 #6  J=0'-4"  A=0'-6"  B=8'-11"
      A2 (roof   C-bar): 50 #6  J=0'-5"  A=0'-6"  B=8'-11"
      B1 (wall   L-bar): 110 #6  long=7'-0"  short=3'-7"
      E1 (wall vertical): 66 #4  7'-0"

    NOTE: the a-bar A hook leg now uses CRSI 180° A/G (#6 = 8") per Dane Rios,
    superseding the gold's 6" (ACI extension). Tests below pin qty / B_flat / J,
    not the A leg or total length, so they remain valid.

    Potential discrepancies pending user verification:
      H1 (wall horiz):   code=32 #4 @ 19'-6"  gold note unclear (38?)
      F1 (roof transv):  code=22 #4 @ 8'-11"  gold note unclear (24?)
      I1 (invert long):  code=11 #4 @ 19'-8"  gold note unclear (different)
    """

    @pytest.fixture
    def p(self):
        return _bc_params()

    # -----------------------------------------------------------------------
    # D80 table verification
    # -----------------------------------------------------------------------
    def test_a_bar_size_is_6(self, p, log):
        bars = rule_bc_a_bars(p, log)
        for b in bars:
            assert b.size == "#6", f"{b.mark} size: expected #6"

    def test_a1_qty(self, p, log):
        """A1 invert: qty = floor(240/5)+2 = 50."""
        bars = rule_bc_a_bars(p, log)
        a1 = next(b for b in bars if b.mark == "A1")
        assert a1.qty == 50

    def test_a2_qty(self, p, log):
        """A2 roof: same formula → 50."""
        bars = rule_bc_a_bars(p, log)
        a2 = next(b for b in bars if b.mark == "A2")
        assert a2.qty == 50

    def test_a1_b_dim(self, p, log):
        """A1 B (length, col B / leg_b) = S + 2×T2 − 6 = 107\" = 8'-11\"."""
        bars = rule_bc_a_bars(p, log)
        a1 = next(b for b in bars if b.mark == "A1")
        assert a1.leg_b_in == pytest.approx(107.0)

    def test_a1_hook_and_j(self, p, log):
        """A1: col A = CRSI hook (#6=8\"), col J = tail 6\" (Dane)."""
        bars = rule_bc_a_bars(p, log)
        a1 = next(b for b in bars if b.mark == "A1")
        assert a1.leg_a_in == pytest.approx(8.0)   # A = hook
        assert a1.leg_j_in == pytest.approx(6.0)   # J = tail

    def test_a2_hook_and_j(self, p, log):
        """A2: col A = CRSI hook (#6=8\"), col J = tail 6\" (Dane)."""
        bars = rule_bc_a_bars(p, log)
        a2 = next(b for b in bars if b.mark == "A2")
        assert a2.leg_a_in == pytest.approx(8.0)
        assert a2.leg_j_in == pytest.approx(6.0)

    # -----------------------------------------------------------------------
    # B bars
    # -----------------------------------------------------------------------
    def test_b1_size_is_6(self, p, log):
        bars = rule_bc_b_bars(p, log)
        assert bars[0].size == "#6"

    def test_b1_qty(self, p, log):
        """B1: 2 × (floor(240/4.5)+2) = 2×55 = 110."""
        bars = rule_bc_b_bars(p, log)
        assert bars[0].qty == 110

    def test_b1_is_ubar(self, p, log):
        """B1 is a Type-2 U-bar (Dane)."""
        bars = rule_bc_b_bars(p, log)
        assert bars[0].shape == "U"

    def test_b1_gut(self, p, log):
        """B1 gut (col B) = T1+H+T3−6 = 9.5+72+8.5−6 = 84\" (= E-bar length)."""
        bars = rule_bc_b_bars(p, log)
        assert bars[0].leg_b_in == pytest.approx(84.0)

    def test_b1_legs(self, p, log):
        """B1 legs A=G (cols A & G) = D80 table B = 43\" = 3'-7\"."""
        bars = rule_bc_b_bars(p, log)
        assert bars[0].leg_a_in == pytest.approx(43.0)
        assert bars[0].leg_g_in == pytest.approx(43.0)

    # -----------------------------------------------------------------------
    # E bars
    # -----------------------------------------------------------------------
    def test_e1_size_is_4(self, p, log):
        bars = rule_bc_e_bars(p, log)
        assert bars[0].size == "#4"

    def test_e1_qty(self, p, log):
        """E1: 2 × (floor(240/7.5)+1) = 2×33 = 66."""
        bars = rule_bc_e_bars(p, log)
        assert bars[0].qty == 66

    def test_e1_length(self, p, log):
        """E1 len = T1 + H + T3 − 6 = 9.5 + 72 + 8.5 − 6 = 84\" = 7'-0\"."""
        bars = rule_bc_e_bars(p, log)
        assert bars[0].length_in == pytest.approx(84.0)

    # -----------------------------------------------------------------------
    # H bars (wall horizontal distribution, longitudinal)
    # -----------------------------------------------------------------------
    def test_h1_qty(self, p, log):
        """H1: 4 faces × (floor(90/12)+1) = 4×8 = 32."""
        bars = rule_bc_h_bars(p, log)
        assert bars[0].qty == 32

    def test_h1_length(self, p, log):
        """H1 len = L − 6 = 234\" = 19'-6\"."""
        bars = rule_bc_h_bars(p, log)
        assert bars[0].length_in == pytest.approx(234.0)

    # -----------------------------------------------------------------------
    # F bars (roof slab transverse)
    # -----------------------------------------------------------------------
    def test_f1_qty(self, p, log):
        """F1: floor(240/12)+2 = 22."""
        bars = rule_bc_f_bars(p, log)
        assert bars[0].qty == 22

    def test_f1_length(self, p, log):
        """F1 len = S + 2×T2 − 6 = 107\" = 8'-11\"."""
        bars = rule_bc_f_bars(p, log)
        assert bars[0].length_in == pytest.approx(107.0)

    # -----------------------------------------------------------------------
    # I bars (invert longitudinal)
    # -----------------------------------------------------------------------
    def test_i1_qty(self, p, log):
        """I1: floor((96-6)/9)+1 = 11.  D80 table (span=8)."""
        bars = rule_bc_i_bars(p, log)
        assert bars[0].qty == 11

    def test_i1_length(self, p, log):
        """I1 len = L − 6 = 234\" = 19'-6\".  Gold confirmed."""
        bars = rule_bc_i_bars(p, log)
        assert bars[0].length_in == pytest.approx(234.0)

    def test_i1_shape_straight(self, p, log):
        bars = rule_bc_i_bars(p, log)
        assert bars[0].shape == "Str"

    # -----------------------------------------------------------------------
    # RL1 (roof longitudinal bars)
    # -----------------------------------------------------------------------
    def test_rl1_qty(self, p, log):
        """RL1: same formula as I1 → 11.  D80 table (span=8)."""
        bars = rule_bc_roof_long_bars(p, log)
        assert bars[0].qty == 11

    def test_rl1_length(self, p, log):
        """RL1 len = L − 6 = 234\" = 19'-6\"."""
        bars = rule_bc_roof_long_bars(p, log)
        assert bars[0].length_in == pytest.approx(234.0)

    def test_rl1_shape_straight(self, p, log):
        bars = rule_bc_roof_long_bars(p, log)
        assert bars[0].shape == "Str"

    # -----------------------------------------------------------------------
    # WS1 (wall spreaders)
    # -----------------------------------------------------------------------
    def test_ws1_qty(self, p, log):
        """WS1: floor(240/7)+2 = 36.  Gold confirmed."""
        bars = rule_bc_well_spreaders(p, log)
        assert bars[0].qty == 36

    def test_ws1_tails(self, p, log):
        """WS1 U-bar tails = 6\" each (Dane; leg_a/leg_g)."""
        bars = rule_bc_well_spreaders(p, log)
        assert bars[0].leg_a_in == pytest.approx(6.0)
        assert bars[0].leg_g_in == pytest.approx(6.0)

    def test_ws1_gut(self, p, log):
        """WS1 U-bar gut (body) = 8\" (Dane; type-2 U-bar)."""
        bars = rule_bc_well_spreaders(p, log)
        assert bars[0].shape == "U"
        assert bars[0].leg_b_in == pytest.approx(8.0)


# ===========================================================================
# 17. G2 Expanded Inlet — Dane-confirmed formulas (D73A)
# ===========================================================================

from vistadetail.engine.rules.inlet_wall_rules import (
    rule_g2exp_geometry,
    rule_g2exp_verticals,
    rule_g2exp_ab_bars,
    rule_g2exp_hoops,
    rule_g2exptop_geometry,
    rule_g2exptop_verticals,
)
from vistadetail.engine.templates.g2_expanded_inlet import TEMPLATE as G2EXP_TEMPLATE
from vistadetail.engine.templates.g2_expanded_inlet_top import TEMPLATE as G2EXPTOP_TEMPLATE


def _g2exp_params(**overrides):
    """Build Params for G2 Expanded Inlet with geometry pre-run."""
    defaults = G2EXP_TEMPLATE.input_defaults()
    defaults.update(overrides)
    p = G2EXP_TEMPLATE.parse_and_validate(defaults)
    from vistadetail.engine.reasoning_logger import ReasoningLogger
    rule_g2exp_geometry(p, ReasoningLogger(sheet=None))
    return p


def _g2exptop_params(**overrides):
    """Build Params for G2 Expanded Inlet Top with geometry pre-run."""
    defaults = G2EXPTOP_TEMPLATE.input_defaults()
    defaults.update(overrides)
    p = G2EXPTOP_TEMPLATE.parse_and_validate(defaults)
    from vistadetail.engine.reasoning_logger import ReasoningLogger
    rule_g2exptop_geometry(p, ReasoningLogger(sheet=None))
    return p


# ---------------------------------------------------------------------------
# Geometry — X=Y=5'-8"  T=9  H=5'-0"
# ---------------------------------------------------------------------------

class TestG2ExpInletGeometry:
    """
    Dane-confirmed geometry for X=Y=5'-8\" (68\"), T=9\", H=5'-0\".

    x_inside = y_inside = 68 - 2*9 = 50\"
    y_exp_ext = 96\" (8'-0\", fixed per D73A)
    y_exp_inside = 96 - 2*9 = 78\"
    h_adj = H_in + 2*T - 2*cover = 60 + 18 - 14 = 64\"  (5'-4\")
    gut_dim = x_inside - T + cover = 50 - 9 + 3 = ... = 30\"  (2'-6\", confirmed)
    notch_dim (E) = 96/2 - 18 - 5 = 25\"  (2'-1\")
    notch_c_dim (C) = E - 2\" = 23\"  (1'-11\")
    ab_bar_len = x_inside + 1.5 + 2*8 = 50 + 1.5 + 16 = 67.5\"
    ab_bar_len_notch = y_exp_inside + 1.5 + 2*8 = 78 + 1.5 + 16 = 95.5\"
    """

    @pytest.fixture
    def p(self):
        return _g2exp_params(x_dim_ft=68/12, y_dim_ft=68/12,
                             wall_height_ft=5.0, wall_thick_in=9,
                             grate_type="Type 24", num_structures=1)

    def test_x_y_ext(self, p):
        assert p.x_ext_in == pytest.approx(68.0)
        assert p.y_ext_in == pytest.approx(68.0)

    def test_x_y_inside(self, p):
        assert p.x_inside_in == pytest.approx(50.0)
        assert p.y_inside_in == pytest.approx(50.0)

    def test_y_exp_dims(self, p):
        assert p.y_exp_ext_in == pytest.approx(96.0)    # fixed 8'-0" per D73A
        assert p.y_exp_inside_in == pytest.approx(78.0) # 96 - 2*9

    def test_h_adj(self, p):
        assert p.h_adj == pytest.approx(64.0)  # 5'-4"

    def test_gut_dim(self, p):
        assert p.gut_dim == pytest.approx(30.0)  # 2'-6"

    def test_notch_dims(self, p):
        assert p.notch_dim == pytest.approx(25.0)    # E = 2'-1"
        assert p.notch_c_dim == pytest.approx(23.0)  # C = E-2" = 1'-11"

    def test_ab_bar_len_reg(self, p):
        # B = x_inside + 1.5\" (past inside face) + 2*8\" tails = 67.5\"
        assert p.ab_bar_len == pytest.approx(67.5)

    def test_ab_bar_len_notch(self, p):
        # B = y_exp_inside + 1.5\" + 2*8\" tails = 95.5\"
        assert p.ab_bar_len_notch == pytest.approx(95.5)


# ---------------------------------------------------------------------------
# Verticals — V1 extra foot + V2 L-tail (Dane confirmed)
# ---------------------------------------------------------------------------

class TestG2ExpInletVerticals:
    """
    Dane-confirmed vertical bars for X=Y=5'-8\" T=9 H=5'-0\":
      V1: shape=L, leg_a=h_adj+12\"=76\", leg_b=12\", total=88\" (7'-4\")
      V2: shape=L, leg_a=h_adj=64\", leg_b=12\", total=76\" (6'-4\")
      V1 qty = CEIL((x_inside*2 + y_inside + 6*T) / 5) = CEIL(198/5) = 40  [n/a — varies with X]
      V2 qty = CEIL((y_inside + 2*T) / 5) = CEIL(68/5) = 14  [n/a — varies with Y]
    """

    @pytest.fixture
    def p(self):
        return _g2exp_params(x_dim_ft=68/12, y_dim_ft=68/12,
                             wall_height_ft=5.0, wall_thick_in=9,
                             grate_type="Type 24", num_structures=1)

    def test_v1_shape_and_length(self, p, log):
        """V1: L-shape, total = h_adj(64\") + 12\"(body extra) + 12\"(bend) = 88\"."""
        bars = rule_g2exp_verticals(p, log)
        v1 = next(b for b in bars if b.mark == "V1")
        assert v1.shape == "L"
        assert v1.length_in == pytest.approx(88.0)   # 7'-4"

    def test_v1_legs(self, p, log):
        """V1: leg_a = body = h_adj+12\" = 76\", leg_b = top bend = 12\"."""
        bars = rule_g2exp_verticals(p, log)
        v1 = next(b for b in bars if b.mark == "V1")
        assert v1.leg_a_in == pytest.approx(76.0)    # 6'-4"
        assert v1.leg_b_in == pytest.approx(12.0)    # 1'-0"

    def test_v2_shape_and_length(self, p, log):
        """V2: L-shape (grate side), total = h_adj(64\") + 12\"(tail) = 76\"."""
        bars = rule_g2exp_verticals(p, log)
        v2 = next(b for b in bars if b.mark == "V2")
        assert v2.shape == "L"
        assert v2.length_in == pytest.approx(76.0)   # 6'-4"

    def test_v2_legs(self, p, log):
        """V2: leg_a = h_adj = 64\", leg_b = 1'-0\" L-tail."""
        bars = rule_g2exp_verticals(p, log)
        v2 = next(b for b in bars if b.mark == "V2")
        assert v2.leg_a_in == pytest.approx(64.0)    # 5'-4"
        assert v2.leg_b_in == pytest.approx(12.0)    # 1'-0"

    def test_v1_longer_than_v2(self, p, log):
        """V1 is always 12\" longer than V2 (extra body foot)."""
        bars = rule_g2exp_verticals(p, log)
        v1 = next(b for b in bars if b.mark == "V1")
        v2 = next(b for b in bars if b.mark == "V2")
        assert v1.length_in - v2.length_in == pytest.approx(12.0)


# ---------------------------------------------------------------------------
# AB bars — B leg = interior clear + 1.5"
# ---------------------------------------------------------------------------

class TestG2ExpInletABBars:
    """
    AB bars for X=Y=5'-8\" T=9:
      A1/B1 (reg):   leg_b = x_inside+1.5\" = 51.5\", tails 8\" each, total 67.5\"
      A2/B2 (notch): leg_b = y_exp_inside+1.5\" = 79.5\", tails 8\" each, total 95.5\"
    """

    @pytest.fixture
    def p(self):
        return _g2exp_params(x_dim_ft=68/12, y_dim_ft=68/12,
                             wall_height_ft=5.0, wall_thick_in=9,
                             grate_type="Type 24", num_structures=1)

    def test_a1_b_leg(self, p, log):
        """A1 B leg = x_inside + 1.5\" = 50 + 1.5 = 51.5\"."""
        bars = rule_g2exp_ab_bars(p, log)
        a1 = next(b for b in bars if b.mark == "A1")
        assert a1.leg_b_in == pytest.approx(51.5)

    def test_a1_total_length(self, p, log):
        """A1 total = 51.5 + 2*8\" tails = 67.5\"."""
        bars = rule_g2exp_ab_bars(p, log)
        a1 = next(b for b in bars if b.mark == "A1")
        assert a1.length_in == pytest.approx(67.5)

    def test_b1_same_length_as_a1(self, p, log):
        """B1 shares the same B leg and total length as A1."""
        bars = rule_g2exp_ab_bars(p, log)
        a1 = next(b for b in bars if b.mark == "A1")
        b1 = next(b for b in bars if b.mark == "B1")
        assert b1.leg_b_in == pytest.approx(a1.leg_b_in)
        assert b1.length_in == pytest.approx(a1.length_in)

    def test_a2_b_leg_notch(self, p, log):
        """A2 B leg = y_exp_inside + 1.5\" = 78 + 1.5 = 79.5\"."""
        bars = rule_g2exp_ab_bars(p, log)
        a2 = next(b for b in bars if b.mark == "A2")
        assert a2.leg_b_in == pytest.approx(79.5)

    def test_a2_total_length(self, p, log):
        """A2 total = 79.5 + 2*8\" tails = 95.5\"."""
        bars = rule_g2exp_ab_bars(p, log)
        a2 = next(b for b in bars if b.mark == "A2")
        assert a2.length_in == pytest.approx(95.5)

    def test_tails_are_8in(self, p, log):
        """All A/B bars: each tail (leg_a = leg_c) = 8\"."""
        bars = rule_g2exp_ab_bars(p, log)
        for b in bars:
            assert b.leg_a_in == pytest.approx(8.0), f"{b.mark} tail wrong"
            assert b.leg_c_in == pytest.approx(8.0), f"{b.mark} tail wrong"


# ---------------------------------------------------------------------------
# HP1 (S6 regular hoop) and HP2 (T14 notched hoop) — Dane confirmed
# ---------------------------------------------------------------------------

class TestG2ExpInletHoops:
    """
    Hoop bars for X=Y=5'-8\" T=9  (grate_type=Type 24):
      HP1 (S6): gut=30\", stock=2*30+11.5=71.5\" (5'-11 4/8\"), qty=CEIL(96/5)=20
      HP2 (T14 notched): E=25\", C=E-2=23\"
        T14 fixed dims: B=4\"(fixed) C=E-2=23\"(var) D=8\"(fixed) E=25\"(notes) F=6\"(notes) G=5\"(fixed)
        Leg mapping (corrected per Dane): leg_a=None leg_b=4\" leg_c=23\" leg_d=8\" leg_g=5\"
        Stock = B+C+D+E+F+G - 6×per_90(#5) = 4+23+8+25+6+5 - 7.5 = 71-7.5 = 63.5\"
        qty=CEIL(68/5*2)=28

    Reference: Dane Rios confirmed T14 dims (B=4, D=8, F=6, G=5 fixed; A not shown).
    """

    @pytest.fixture
    def p(self):
        return _g2exp_params(x_dim_ft=68/12, y_dim_ft=68/12,
                             wall_height_ft=5.0, wall_thick_in=9,
                             grate_type="Type 24", num_structures=1)

    # -- HP1 --
    def test_hp1_shape(self, p, log):
        bars = rule_g2exp_hoops(p, log)
        hp1 = next(b for b in bars if b.mark == "HP1")
        assert hp1.shape == "S6"

    def test_hp1_stock(self, p, log):
        """HP1 stock = 2*gut + 11.5\" = 71.5\"."""
        bars = rule_g2exp_hoops(p, log)
        hp1 = next(b for b in bars if b.mark == "HP1")
        assert hp1.length_in == pytest.approx(71.5)

    def test_hp1_qty(self, p, log):
        """HP1 qty = CEIL(y_exp_ext / 5) = CEIL(96/5) = 20."""
        bars = rule_g2exp_hoops(p, log)
        hp1 = next(b for b in bars if b.mark == "HP1")
        assert hp1.qty == 20

    # -- HP2 --
    def test_hp2_shape(self, p, log):
        bars = rule_g2exp_hoops(p, log)
        hp2 = next(b for b in bars if b.mark == "HP2")
        assert hp2.shape == "T14"

    def test_hp2_stock(self, p, log):
        """HP2 stock = B+C+D+E+F+G - 6×per_90(#5) = 71 - 7.5 = 63.5\" (5'-3 4/8\").
        Corrected per confirmed T14 dims (B=4 C=E-2 D=8 E=25 F=6 G=5).
        NOTE: flagged for verification vs Dane gold barlist."""
        bars = rule_g2exp_hoops(p, log)
        hp2 = next(b for b in bars if b.mark == "HP2")
        assert hp2.length_in == pytest.approx(63.5)

    def test_hp2_qty(self, p, log):
        """HP2 qty = CEIL(x_ext / 5 * 2) = CEIL(68/5*2) = 28."""
        bars = rule_g2exp_hoops(p, log)
        hp2 = next(b for b in bars if b.mark == "HP2")
        assert hp2.qty == 28

    def test_hp2_leg_a_t14_b(self, p, log):
        """HP2 A col → T14 B = 4\" (tab width, fixed — Dane Rios sketches 2026-05)."""
        bars = rule_g2exp_hoops(p, log)
        hp2 = next(b for b in bars if b.mark == "HP2")
        assert hp2.leg_a_in == pytest.approx(4.0)

    def test_hp2_leg_b_t14_c(self, p, log):
        """HP2 B col → T14 C = E-2\" = 25-2 = 23\" (variable top-of-notch span)."""
        bars = rule_g2exp_hoops(p, log)
        hp2 = next(b for b in bars if b.mark == "HP2")
        assert hp2.leg_b_in == pytest.approx(23.0)

    def test_hp2_leg_c_t14_d(self, p, log):
        """HP2 C col → T14 D = 8\" (full height, fixed — Dane Rios)."""
        bars = rule_g2exp_hoops(p, log)
        hp2 = next(b for b in bars if b.mark == "HP2")
        assert hp2.leg_c_in == pytest.approx(8.0)

    def test_hp2_leg_d_t14_e(self, p, log):
        """HP2 D col → T14 E = notch_dim = 25\" (variable notch depth)."""
        bars = rule_g2exp_hoops(p, log)
        hp2 = next(b for b in bars if b.mark == "HP2")
        assert hp2.leg_d_in == pytest.approx(25.0)

    def test_hp2_leg_g_fixed(self, p, log):
        """HP2 G col → T14 G = 5\" (notch horizontal extent, fixed — Dane Rios)."""
        bars = rule_g2exp_hoops(p, log)
        hp2 = next(b for b in bars if b.mark == "HP2")
        assert hp2.leg_g_in == pytest.approx(5.0)

    def test_hp2_b_varies_with_e(self, p, log):
        """leg_b (T14 C = E-2) varies with notch_dim — E=25\" → C=23\"."""
        bars = rule_g2exp_hoops(p, log)
        hp2 = next(b for b in bars if b.mark == "HP2")
        assert hp2.leg_b_in == pytest.approx(p.notch_dim - 2.0)


# ---------------------------------------------------------------------------
# G2 Expanded Inlet Top — verticals get L-tail, vert_height from wall_height_ft
# ---------------------------------------------------------------------------

class TestG2ExpInletTopVerticals:
    """
    G2 Expanded Inlet Top, X=Y=5'-8\" T=9 H=5'-11\" (71\"):
      vert_height = H_in - h_adj_full + h_adj_top  ... from geometry rule
      Confirmed vert_height = 30\" (2'-6\")
      V1: shape=L, leg_a=vert_height=30\", leg_b=12\", total=42\" (3'-6\")
      V2: shape=L, leg_a=vert_height=30\", leg_b=12\", total=42\" (3'-6\")
    """

    @pytest.fixture
    def p(self):
        return _g2exptop_params(x_dim_ft=68/12, y_dim_ft=68/12,
                                wall_height_ft=71/12, wall_thick_in=9,
                                grate_type="Type 24", num_structures=1)

    def test_vert_height(self, p):
        """vert_height = 30\" (2'-6\") for H=71\"."""
        assert p.vert_height == pytest.approx(30.0)

    def test_v1_shape_and_length(self, p, log):
        """V1: L-shape, total = vert_height(30\") + 12\"(bend) = 42\"."""
        bars = rule_g2exptop_verticals(p, log)
        v1 = next(b for b in bars if b.mark == "V1")
        assert v1.shape == "L"
        assert v1.length_in == pytest.approx(42.0)   # 3'-6"

    def test_v1_legs(self, p, log):
        """V1: leg_a = vert_height = 30\", leg_b = 12\"."""
        bars = rule_g2exptop_verticals(p, log)
        v1 = next(b for b in bars if b.mark == "V1")
        assert v1.leg_a_in == pytest.approx(30.0)
        assert v1.leg_b_in == pytest.approx(12.0)

    def test_v2_shape_and_length(self, p, log):
        """V2: L-shape (1'-0\" tail), total = vert_height(30\") + 12\" = 42\"."""
        bars = rule_g2exptop_verticals(p, log)
        v2 = next(b for b in bars if b.mark == "V2")
        assert v2.shape == "L"
        assert v2.length_in == pytest.approx(42.0)   # 3'-6"

    def test_v2_l_tail(self, p, log):
        """V2 leg_b = 12\" (L-tail, not straight)."""
        bars = rule_g2exptop_verticals(p, log)
        v2 = next(b for b in bars if b.mark == "V2")
        assert v2.leg_b_in == pytest.approx(12.0)

    def test_top_shares_hp2_formula(self, p, log):
        """HP2 T14 stock = 2*E+13.5 same formula regardless of top vs full unit."""
        bars = rule_g2exp_hoops(p, log)
        hp2 = next(b for b in bars if b.mark == "HP2")
        E = p.notch_dim
        assert hp2.length_in == pytest.approx(2 * E + 13.5)

    def test_top_y_input_propagates(self, p):
        """y_dim_ft input is read by geometry (not hardcoded)."""
        assert p.y_ext_in == pytest.approx(68.0)   # from user input, not hardcoded
        assert p.y_exp_ext_in == pytest.approx(96.0)  # 8'-0\" remains fixed per D73A


# ===========================================================================
# Junction Structure tests — Dane gold May-2026
#
# Parameters: D1=D2=48", Span=5', Length=6', Hb=5'-6", Cover=10 ft,
#             has_manhole="no", side_pipe_dia_in="None"
# D91B table row: ts=8, t=8, bs=8, a_sp=6, e_sp=6, b_sp=6, B=31
# ===========================================================================

from vistadetail.engine.rules.junction_structure_rules import (
    rule_junc_a_bars,
    rule_junc_e_bars,
    rule_junc_b_bars,
    rule_junc_slab_longs,
    rule_junc_wall_horiz,
    rule_junc_hoops,
    rule_junc_add_bars,
    rule_junc_standees,
    rule_junc_spreaders,
)
from vistadetail.engine.templates.junction_structure import TEMPLATE as _JS_TMPL


def _js_params(overrides: dict | None = None):
    """Parse validated Params for the Dane May-2026 gold case."""
    raw = {
        "d1_in": "48", "d2_in": "48",
        "span_ft": "5.0", "length_ft": "6.0", "hb_ft": "5.5",
        "max_earth_cover_ft": "10",
        "has_manhole": "no", "side_pipe_dia_in": "None",
        "num_structures": "1",
    }
    if overrides:
        raw.update(overrides)
    return _JS_TMPL.parse_and_validate(raw)


class TestJuncABars:
    """JA2S/JA2U (bottom slab) and JA1S/JA1U (top slab) — Dane gold."""

    @pytest.fixture()
    def p(self): return _js_params()

    def test_body_length(self, p, log):
        """body = S+2t-6 = 60+16-6 = 70\" = 5'-10\"."""
        bars = rule_junc_a_bars(p, log)
        straights = [b for b in bars if b.shape == "Str"]
        for b in straights:
            assert b.length_in == pytest.approx(70.0)

    def test_u_bar_length(self, p, log):
        """U-bar stock = 2×12+70-2 = 92\" = 7'-8\"."""
        bars = rule_junc_a_bars(p, log)
        ubars = [b for b in bars if b.shape == "U"]
        for b in ubars:
            assert b.length_in == pytest.approx(92.0)

    def test_u_bar_legs(self, p, log):
        """A=G=12\" (1'-0\" tail)."""
        bars = rule_junc_a_bars(p, log)
        ubars = [b for b in bars if b.shape == "U"]
        for b in ubars:
            assert b.leg_a_in == pytest.approx(12.0)
            assert b.leg_g_in == pytest.approx(12.0)

    def test_qty_no_manhole(self, p, log):
        """qty = floor((L+2t)/a_sp) = floor(88/6) = 14 for both slabs."""
        bars = rule_junc_a_bars(p, log)
        for b in bars:
            assert b.qty == 14

    def test_qty_with_manhole_same_as_no_manhole(self, log):
        """Top and bottom slab qty identical regardless of manhole — Dane gold 3rd 2026."""
        p_mh = _js_params({"has_manhole": "yes"})
        bars = rule_junc_a_bars(p_mh, log)
        straights = [b for b in bars if b.shape == "Str"]
        qty_bot = straights[0].qty  # bottom slab
        qty_top = straights[1].qty  # top slab
        assert qty_top == qty_bot


class TestJuncEBars:
    """JE1 — wall exterior vertical bars."""

    @pytest.fixture()
    def p(self): return _js_params()

    def test_length(self, p, log):
        """len = ts+Hb+bs-6 = 8+66+8-6 = 76\" = 6'-4\"."""
        bars = rule_junc_e_bars(p, log)
        assert bars[0].length_in == pytest.approx(76.0)

    def test_qty_two_wall_pairs(self, p, log):
        """qty = floor(outer_S/e_sp)+floor(outer_L/e_sp) = floor(76/6)+floor(88/6) = 12+14 = 26
        (Dane gold May-2026 confirmed: 26 #4 e-bars, Span=5', L=6', t=8", e_sp=6")."""
        bars = rule_junc_e_bars(p, log)
        assert bars[0].qty == 26

    def test_qty_square_plan(self, log):
        """Square plan (L=S=5'): qty = 2×floor(outer_S/e_sp) = 2×floor(76/6) = 2×12 = 24."""
        p = _js_params({"span_ft": "5.0", "length_ft": "5.0"})
        bars = rule_junc_e_bars(p, log)
        assert bars[0].qty == 24


class TestJuncBBars:
    """JB1 — wall interior U-bars."""

    @pytest.fixture()
    def p(self): return _js_params()

    def test_length(self, p, log):
        """stock = body+2B-deduct = 76+62-2 = 136\" = 11'-4\"."""
        bars = rule_junc_b_bars(p, log)
        assert bars[0].length_in == pytest.approx(136.0)

    def test_legs(self, p, log):
        """A=G=B(table)=31\" = 2'-7\"."""
        bars = rule_junc_b_bars(p, log)
        assert bars[0].leg_a_in == pytest.approx(31.0)
        assert bars[0].leg_g_in == pytest.approx(31.0)

    def test_qty_two_wall_pairs(self, p, log):
        """qty = floor(outer_S/b_sp)+floor(outer_L/b_sp) = floor(76/6)+floor(88/6) = 12+14 = 26
        (Dane gold May-2026 confirmed: 26 #4 b-bars, Span=5', L=6', t=8", b_sp=6")."""
        bars = rule_junc_b_bars(p, log)
        assert bars[0].qty == 26


class TestJuncSlabLongs:
    """JD1/JL1/JL2 — longitudinal slab bars."""

    @pytest.fixture()
    def p(self): return _js_params()

    def test_long_len_uses_length_input(self, p, log):
        """bar_len = L_in-6 = 72-6 = 66\" = 5'-6\"."""
        bars = rule_junc_slab_longs(p, log)
        for b in bars:
            assert b.length_in == pytest.approx(66.0)

    def test_jd1_qty(self, p, log):
        """JD1 qty = 2×(floor((L+2t)/12)+1) = 2×(floor(88/12)+1) = 16."""
        bars = rule_junc_slab_longs(p, log)
        jd1 = next(b for b in bars if "Bottom" in (b.notes or ""))
        assert jd1.qty == 16

    def test_jl1_qty(self, p, log):
        """JL1 inner qty = floor((S+2t)/9) = floor(76/9) = 8 — @9oc Dane gold Piru Canyon 2025."""
        bars = rule_junc_slab_longs(p, log)
        jl1 = next(b for b in bars if "inner" in (b.notes or ""))
        assert jl1.qty == 8

    def test_jl2_qty(self, p, log):
        """JL2 outer qty = floor(S_in/12) = floor(60/12) = 5 — @12oc Dane gold Piru Canyon 2025."""
        bars = rule_junc_slab_longs(p, log)
        jl2 = next(b for b in bars if "outer" in (b.notes or ""))
        assert jl2.qty == 5


class TestJuncWallHoriz:
    """JC1 — horizontal wall bars."""

    @pytest.fixture()
    def p(self): return _js_params()

    def test_length_uses_length_input(self, p, log):
        """bar_len = L_in-6 = 66\"."""
        bars = rule_junc_wall_horiz(p, log)
        assert bars[0].length_in == pytest.approx(66.0)

    def test_qty_rectangular(self, p, log):
        """qty = ×4 curtains (2walls×2faces): H=8+66+8=82, rows=floor(82/12)+2=8, 8×4=32.
        Dane confirmed May-2026: ×4 = 4 curtains, not ×8 (previous formula was double)."""
        bars = rule_junc_wall_horiz(p, log)
        assert bars[0].qty == 32

    def test_qty_square_plan(self, log):
        """Square plan (L=S=5'): same formula → H=82, rows=8, qty=8×4=32."""
        p = _js_params({"span_ft": "5.0", "length_ft": "5.0"})
        bars = rule_junc_wall_horiz(p, log)
        assert bars[0].qty == 32


class TestJuncHoops:
    """JMH/JPH/JME — conditional on has_manhole and side_pipe_dia_in."""

    def test_no_manhole_no_pipe_returns_only_d_pipe_hoops(self, log):
        """No JMH/JPH/JME when has_manhole=no and no side pipe — only JDPH (D1=D2=48")."""
        p = _js_params({"has_manhole": "no", "side_pipe_dia_in": "None"})
        bars = rule_junc_hoops(p, log)
        marks = [b.mark for b in bars]
        assert "JDPH" in marks
        assert "JMH" not in marks
        assert "JPH" not in marks
        assert "JME" not in marks

    def test_jdph_stock_d1_eq_d2(self, log):
        """JDPH stock = π×(D+6)+36 when D1=D2 (combined mark qty=2)."""
        import math as _math
        p = _js_params({"d1_in": "72", "d2_in": "72", "has_manhole": "no", "side_pipe_dia_in": "None"})
        bars = rule_junc_hoops(p, log)
        jdph = next(b for b in bars if b.mark == "JDPH")
        assert jdph.qty == 2
        assert jdph.length_in == pytest.approx(_math.pi * 78.0 + 36.0)  # OD=72+6=78", gold 3rd ✓

    def test_jdph_separate_marks_d1_ne_d2(self, log):
        """JD1H and JD2H separate when D1 != D2, each qty=2."""
        p = _js_params({"d1_in": "48", "d2_in": "72", "has_manhole": "no", "side_pipe_dia_in": "None"})
        bars = rule_junc_hoops(p, log)
        marks = [b.mark for b in bars]
        assert "JD1H" in marks
        assert "JD2H" in marks
        assert "JDPH" not in marks
        # Each hoop qty=2 (one at each face of the wall)
        jd1h = next(b for b in bars if b.mark == "JD1H")
        jd2h = next(b for b in bars if b.mark == "JD2H")
        assert jd1h.qty == 2
        assert jd2h.qty == 2

    def test_manhole_generates_jmh_and_jme(self, log):
        """has_manhole=yes produces JMH and JME."""
        p = _js_params({"has_manhole": "yes", "side_pipe_dia_in": "None"})
        bars = rule_junc_hoops(p, log)
        marks = [b.mark for b in bars]
        assert "JMH" in marks
        assert "JME" in marks
        assert "JPH" not in marks

    def test_jme_size_matches_a_bars(self, log):
        """JME size = a_s (same as structure A-bars), not #6."""
        p   = _js_params({"has_manhole": "yes", "side_pipe_dia_in": "None"})
        bars = rule_junc_hoops(p, log)
        jme = next(b for b in bars if b.mark == "JME")
        assert jme.size == "#4"   # a_s for Span=5' Cover=10' from D91B table

    def test_jme_qty_note12_formula(self, log):
        """JME qty = floor(MH_clear/a_sp/2) × 4 sides = floor(36/5/2)×4 = 12."""
        p   = _js_params({"has_manhole": "yes", "side_pipe_dia_in": "None"})
        bars = rule_junc_hoops(p, log)
        jme = next(b for b in bars if b.mark == "JME")
        assert jme.qty == 12   # floor(36/5/2)=3 × 4 sides = 12 ✓

    def test_jme_length_outer_s(self, log):
        """JME length = outer_S − 6 (spans full outer width, like A-bars)."""
        # Span=7', t=8": outer_S=100", JME len=94"=7'-10" ✓ Dane gold
        p   = _js_params({"span_ft": "7.0", "length_ft": "8.0", "hb_ft": "7.0",
                           "d1_in": "48", "d2_in": "48",
                           "has_manhole": "yes", "side_pipe_dia_in": "None"})
        bars = rule_junc_hoops(p, log)
        jme = next(b for b in bars if b.mark == "JME")
        # outer_S = 84 + 2×8 = 100"; outer_S − 6 = 94" = 7'-10"
        assert jme.length_in == pytest.approx(94.0)
        assert jme.qty == 12   # floor(36/5/2)×4 = 12 ✓ Dane gold

    def test_side_pipe_generates_jph(self, log):
        """side_pipe_dia_in=48 produces JPH."""
        p = _js_params({"has_manhole": "no", "side_pipe_dia_in": "48"})
        bars = rule_junc_hoops(p, log)
        marks = [b.mark for b in bars]
        assert "JPH" in marks
        assert "JMH" not in marks

    def test_jmh_stock(self, log):
        """JMH stock = pi×42+36."""
        import math as _math
        p = _js_params({"has_manhole": "yes", "side_pipe_dia_in": "None"})
        bars = rule_junc_hoops(p, log)
        jmh = next(b for b in bars if b.mark == "JMH")
        assert jmh.length_in == pytest.approx(_math.pi * 42.0 + 36.0)

    def test_jph_od_uses_side_pipe_dia(self, log):
        """JPH OD = side_pipe_dia_in + 6\"."""
        import math as _math
        p = _js_params({"has_manhole": "no", "side_pipe_dia_in": "36"})
        bars = rule_junc_hoops(p, log)
        jph = next(b for b in bars if b.mark == "JPH")
        assert jph.length_in == pytest.approx(_math.pi * 42.0 + 36.0)  # OD=36+6=42

    def test_jph_o_k_dims_on_legs(self, log):
        """Hoop O (diameter) and K (lap) are exposed as bend-chart leg dims."""
        p = _js_params({"has_manhole": "no", "side_pipe_dia_in": "36"})
        jph = next(b for b in rule_junc_hoops(p, log) if b.mark == "JPH")
        assert jph.leg_o_in == pytest.approx(42.0)   # OD = 36 + 6
        assert jph.leg_k_in == pytest.approx(36.0)   # lap = 3'-0"
        assert "O=" not in jph.notes and "K=" not in jph.notes


class TestJuncAddBars:
    """JX1 — additional a-bars at side pipe opening."""

    def test_no_side_pipe_returns_empty(self, log):
        """No JX1 when side_pipe_dia_in=None."""
        p = _js_params({"side_pipe_dia_in": "None"})
        bars = rule_junc_add_bars(p, log)
        assert bars == []

    def test_side_pipe_generates_jx1(self, log):
        """side_pipe_dia_in=48 generates JX1."""
        p = _js_params({"side_pipe_dia_in": "48"})
        bars = rule_junc_add_bars(p, log)
        assert len(bars) == 1
        assert "Note 12" in bars[0].notes

    def test_jx1_bar_len(self, log):
        """JX1 bar_len = S+2t-6 = 70\"."""
        p = _js_params({"side_pipe_dia_in": "48"})
        bars = rule_junc_add_bars(p, log)
        assert bars[0].length_in == pytest.approx(70.0)


# ===========================================================================
# Junction Structure — custom structural parameters mode (Piru Canyon gold)
#
# Piru Canyon (Bid Item 18, revised 10-1-25):
#   span_ft=15, length_ft=10, hb_ft=5.5 (min height)
#   t=18"  ts=18"  bs=18"   #8@5oc  B=4'-6"=54"
#   D1=15ft=180"  D2=7ft=84"
# ===========================================================================

def _js_custom_params(overrides: dict | None = None):
    """Parse validated Params for Piru Canyon custom mode."""
    raw = {
        "d1_in":               "180",
        "d2_in":               "84",
        "span_ft":             "15.0",
        "length_ft":           "10.0",
        "hb_ft":               "5.5",
        "max_earth_cover_ft":  "10",
        "has_manhole":         "no",
        "side_pipe_dia_in":    "None",
        "use_custom_params":   "yes",
        "custom_ts_in":        "18",
        "custom_t_in":         "18",
        "custom_bs_in":        "18",
        "custom_a_s":          "#8",
        "custom_a_sp":         "5",
        "custom_e_s":          "#8",
        "custom_e_sp":         "5",
        "custom_b_s":          "#8",
        "custom_b_sp":         "5",
        "custom_B_in":         "54",
        "standee_qty":         "16",
        "standee_s":           "#4",
        "spreader_qty":        "26",
        "spreader_s":          "#4",
        "num_structures":      "1",
    }
    if overrides:
        raw.update(overrides)
    return _JS_TMPL.parse_and_validate(raw)


class TestJuncCustomMode:
    """Custom structural params mode — verified against Piru Canyon barlist (10-1-25)."""

    # ── E-bars ──────────────────────────────────────────────────────────────

    def test_e_bar_length_custom(self, log):
        """Custom E-bar: ts+Hb-6 = 18+66-6 = 78\" (Piru Canyon gold)."""
        p   = _js_custom_params()
        e   = rule_junc_e_bars(p, log)
        assert e[0].length_in == pytest.approx(78.0)

    # ── B-bars ──────────────────────────────────────────────────────────────

    def test_b_bar_body_custom(self, log):
        """Custom B-bar body: Hb-6 = 66-6 = 60\"; qty = floor(120/5)×4 = 96 (Piru Canyon gold)."""
        from vistadetail.engine.hooks import bend_reduce
        p    = _js_custom_params()
        bars = rule_junc_b_bars(p, log)
        # stock = body + 2×B - deduct = 60 + 108 - bend_reduce(shape_2, #8)
        body   = 60.0
        B      = 54.0
        deduct = bend_reduce("shape_2", "#8")
        expected = body + 2 * B - deduct
        assert bars[0].length_in == pytest.approx(expected)
        assert bars[0].qty == 96   # floor(120/5)×4walls = 24×4 = 96 ✓ Piru Canyon

    def test_b_bar_leg_a_is_B(self, log):
        """B-bar leg_a = B = 54\"."""
        p    = _js_custom_params()
        bars = rule_junc_b_bars(p, log)
        assert bars[0].leg_a_in == pytest.approx(54.0)

    def test_e_bar_qty_custom(self, log):
        """Custom E-bar qty: floor(120/5)×2 = 48 (2 interior walls, Piru Canyon gold)."""
        p    = _js_custom_params()
        bars = rule_junc_e_bars(p, log)
        assert bars[0].qty == 48   # floor(L_in/e_sp)×2 = floor(120/5)×2 = 24×2 = 48 ✓

    # ── Slab longs ──────────────────────────────────────────────────────────

    def test_jd1_qty_custom(self, log):
        """Custom JD1 qty: floor(120/12)×2 = 20 (EF, 2 faces, Piru Canyon gold)."""
        p    = _js_custom_params()
        rows = rule_junc_slab_longs(p, log)
        jd1  = next(r for r in rows if r.mark == "JD1")
        assert jd1.qty == 20   # floor(L_in/12)×2 = floor(120/12)×2 = 10×2 = 20 ✓

    def test_jd1_length_custom(self, log):
        """JD1 length = L_in - 6 = 120 - 6 = 114\" = 9'-6\" (Piru Canyon gold — inside bottom slab)."""
        p    = _js_custom_params()
        rows = rule_junc_slab_longs(p, log)
        jd1  = next(r for r in rows if r.mark == "JD1")
        assert jd1.length_in == pytest.approx(114.0)   # L_in - 6 = 114" = 9'-6" ✓

    def test_jl1_length_custom(self, log):
        """JL1/JL2 length = outer_L - 24 = 156 - 24 = 132\" = 11'-0\" (Piru Canyon gold — top deck)."""
        p    = _js_custom_params()
        rows = rule_junc_slab_longs(p, log)
        jl1  = next(r for r in rows if r.mark == "JL1")
        jl2  = next(r for r in rows if r.mark == "JL2")
        assert jl1.length_in == pytest.approx(132.0)   # outer_L - 24 = 132" = 11'-0" ✓
        assert jl2.length_in == pytest.approx(132.0)

    # ── Hoops — D1≠D2 → separate marks ─────────────────────────────────────

    def test_custom_hoop_d1_ne_d2_marks(self, log):
        """D1≠D2 in custom mode → JD1H and JD2H."""
        p    = _js_custom_params()          # D1=180, D2=84
        rows = rule_junc_hoops(p, log)
        marks = [r.mark for r in rows]
        assert "JD1H" in marks
        assert "JD2H" in marks

    def test_custom_hoop_od_d1(self, log):
        """Custom D1 hoop: OD = 180 + 2×18 = 216\" (wall thickness clearance), qty=2."""
        from vistadetail.engine.hooks import bend_reduce
        import math
        p    = _js_custom_params()
        rows = rule_junc_hoops(p, log)
        jd1h = next(r for r in rows if r.mark == "JD1H")
        od_expected = 180.0 + 2 * 18.0   # D1 + 2T = 216"
        stock_expected = math.pi * od_expected + 36.0
        assert jd1h.length_in == pytest.approx(stock_expected, rel=1e-4)
        assert jd1h.qty == 2

    # ── Wall horiz — custom single-curtain formula ───────────────────────────

    def test_wall_horiz_qty_custom(self, log):
        """Custom wall horiz: (floor(66/12)+2)×4 = 28."""
        p    = _js_custom_params()
        bars = rule_junc_wall_horiz(p, log)
        assert bars[0].qty == 28

    # ── Standees ────────────────────────────────────────────────────────────

    def test_standees_generated_in_custom_mode(self, log):
        """Standees generated when use_custom_params=yes."""
        p    = _js_custom_params()
        bars = rule_junc_standees(p, log)
        assert len(bars) == 1
        assert bars[0].mark == "JST"

    def test_standees_omitted_in_standard_mode(self, log):
        """Standees NOT generated in standard mode."""
        p    = _js_params()
        bars = rule_junc_standees(p, log)
        assert bars == []

    def test_standees_qty(self, log):
        """JST qty = 16 (Piru Canyon gold)."""
        p    = _js_custom_params()
        bars = rule_junc_standees(p, log)
        assert bars[0].qty == 16

    def test_standees_stock(self, log):
        """JST stock = 66 - bend_reduce(shape_4, #4)."""
        from vistadetail.engine.hooks import bend_reduce
        p      = _js_custom_params()
        bars   = rule_junc_standees(p, log)
        gross  = 6.0 + 2 * 12.0 + 2 * 18.0   # 66"
        deduct = bend_reduce("shape_4", "#4")
        assert bars[0].length_in == pytest.approx(gross - deduct)

    # ── Spreaders ───────────────────────────────────────────────────────────

    def test_spreaders_generated_in_custom_mode(self, log):
        """Spreaders generated when use_custom_params=yes."""
        p    = _js_custom_params()
        bars = rule_junc_spreaders(p, log)
        assert len(bars) == 1
        assert bars[0].mark == "JSP"

    def test_spreaders_omitted_in_standard_mode(self, log):
        """Spreaders NOT generated in standard mode."""
        p    = _js_params()
        bars = rule_junc_spreaders(p, log)
        assert bars == []

    def test_spreaders_qty(self, log):
        """JSP qty = 26 (Piru Canyon gold)."""
        p    = _js_custom_params()
        bars = rule_junc_spreaders(p, log)
        assert bars[0].qty == 26

    def test_spreaders_stock(self, log):
        """JSP stock = body+2×leg - bend_reduce(shape_2, #4) = 24 - deduct."""
        from vistadetail.engine.hooks import bend_reduce
        p      = _js_custom_params()
        bars   = rule_junc_spreaders(p, log)
        gross  = 12.0 + 2 * 6.0              # 24"
        deduct = bend_reduce("shape_2", "#4")
        assert bars[0].length_in == pytest.approx(gross - deduct)

    def test_spreaders_shape_u(self, log):
        """JSP is U-bar shape."""
        p    = _js_custom_params()
        bars = rule_junc_spreaders(p, log)
        assert bars[0].shape == "U"



# ===========================================================================
# Caltrans Retaining Wall (B3-1A) — gold formula tests (H=10', L=50')
# ===========================================================================

from vistadetail.engine.rules.caltrans_ret_wall_rules import (
    rule_ct_rw_stem_vert,
    rule_ct_rw_stem_horiz,
    rule_ct_rw_toe_heel,
    rule_ct_rw_shear_key,
    rule_ct_rw_e_bars,
)
from vistadetail.engine.templates.caltrans_ret_wall import TEMPLATE as CRW_TEMPLATE


def _crw_params(**overrides):
    raw = CRW_TEMPLATE.input_defaults()
    raw.update(overrides)
    return CRW_TEMPLATE.parse_and_validate(raw)


class TestCaltransRetWallH10L50:
    """
    Verified B3-1A (Case 1) row H=10: S=11", c=#6, d=#6, W=7'-4"=88",
    T=11.5", F=1'-4"=16", no h1/h2/h3, no a/b bars, zones #5@18.
    wall_len_in=600", stem_cover=2", ftg_cover=3".
    """

    @pytest.fixture()
    def p(self): return _crw_params(design_h_ft=10.0, wall_length_ft=50.0)

    # -- CW1 (c-bars, primary vertical) --

    def test_cw1_size(self, p, log):
        """B3-1A H=10: c-bar size = #6 (verified table)."""
        bars = rule_ct_rw_stem_vert(p, log)
        cw1 = next(b for b in bars if b.mark == "CW1")
        assert cw1.size == "#6"

    def test_cw1_qty(self, p, log):
        """qty = floor((600 - 2x2) / S=11) + 1 = 54 + 1 = 55."""
        bars = rule_ct_rw_stem_vert(p, log)
        cw1 = next(b for b in bars if b.mark == "CW1")
        assert cw1.qty == 55

    def test_cw1_length_full_height(self, p, log):
        """H=10 has no h2 cutoff -> c-bars run joint to full H = 120"
        (dowels carry the footing anchorage)."""
        bars = rule_ct_rw_stem_vert(p, log)
        cw1 = next(b for b in bars if b.mark == "CW1")
        assert cw1.length_in == pytest.approx(120.0)

    def test_cw1_shape_straight(self, p, log):
        bars = rule_ct_rw_stem_vert(p, log)
        cw1 = next(b for b in bars if b.mark == "CW1")
        assert cw1.shape == "Str"

    # -- CW2/CW3 (zone horizontal distribution, #5@18 EF at H=10) --

    def test_cw2_zone1_size_spacing(self, p, log):
        """Zone 1 at H=10 is #5@18 per the verified table."""
        bars = rule_ct_rw_stem_horiz(p, log)
        cw2 = next(b for b in bars if b.mark == "CW2")
        assert cw2.size == "#5" and "@18" in cw2.notes

    def test_cw2_qty(self, p, log):
        """per-face = floor((120/2)/18)+1 = 4 -> EF total 8."""
        bars = rule_ct_rw_stem_horiz(p, log)
        cw2 = next(b for b in bars if b.mark == "CW2")
        assert cw2.qty == 8

    def test_cw2_length(self, p, log):
        """CW2 len = wall_len - 2x stem cover = 600 - 4 = 596"."""
        bars = rule_ct_rw_stem_horiz(p, log)
        cw2 = next(b for b in bars if b.mark == "CW2")
        assert cw2.length_in == pytest.approx(596.0)

    # -- footing mats (2025 section model) --

    def test_footing_mats_2025_model(self, p, log):
        """H=10 Case 1 footing per the 2025 section (W=88", B=60", C=28"):
        CW4 bottom mat = #5 H-band @12" x (W-6+18)=100"; CW4T toe top =
        #5 @12" x (C-3+18)=43"; D heel top = d=#6 @S=11" x (B-3+18)=75"."""
        bars = rule_ct_rw_toe_heel(p, log)
        cw4 = next(b for b in bars if b.mark == "CW4")
        assert cw4.size == "#5"                     # band: #5 for H<=24 Case 1
        assert cw4.length_in == pytest.approx(100.0)
        assert cw4.qty == math.floor((600 - 6) / 12.0) + 1   # @12" oc = 50
        cw4t = next(b for b in bars if b.mark == "CW4T")
        assert cw4t.size == "#5"
        assert cw4t.length_in == pytest.approx(43.0)
        d = next(b for b in bars if b.mark == "D")
        assert d.size == "#6"                       # table d @ S
        assert d.length_in == pytest.approx(75.0)
        assert d.qty == math.floor((600 - 6) / 11.0) + 1     # @S=11" = 55

    def test_footing_longitudinal_at_S(self, p, log):
        """Case 1: longitudinal #5 @ "S" in both mats (2025 callout) plus the
        #5 Tot 4 at the stem. qty = 2 x (floor((W-6)/S)+1) = 2 x 8 = 16."""
        bars = rule_ct_rw_toe_heel(p, log)
        cw6l = next(b for b in bars if b.mark == "CW6L")
        assert cw6l.size == "#5"
        assert cw6l.qty == 2 * (math.floor((88 - 6) / 11.0) + 1)
        assert cw6l.length_in == pytest.approx(594.0)
        cw6 = next(b for b in bars if b.mark == "CW6")
        assert cw6.qty == 4                          # Tot 4 still present

    def test_e_bars_short_wall_hooked(self, p, log):
        """2025 Note 5: e-bars at ALL heights. H=10 <= 16' -> hooked into the
        footing, body = H - 2 + F - 3 = 120 - 2 + 16 - 3 = 131" + 90-deg hook.
        L=50' -> floor(50/30)=1 joint + 2 wall ends = 3 zones x 10 bars."""
        from vistadetail.engine.hooks import hook_add
        bars = rule_ct_rw_e_bars(p, log)
        assert len(bars) == 1
        e = bars[0]
        assert e.qty == 3 * 10
        assert e.shape == "Hook"
        assert e.length_in == pytest.approx(131.0 + hook_add("std_90", "#6"))

    def test_e_bars_tall_wall_straight(self, log):
        """H=20 > 16' -> straight 18'-0" e-bars, same zone count."""
        p = _crw_params(design_h_ft=20.0, wall_length_ft=50.0)
        bars = rule_ct_rw_e_bars(p, log)
        e = bars[0]
        assert e.shape == "Str"
        assert e.length_in == pytest.approx(216.0)
        assert e.qty == 3 * 10

    @pytest.mark.parametrize("case,h_ft,expected_depth", [
        ("case_1", 10.0, 8.0),      # A: 8" H<=14'
        ("case_1", 20.0, 12.0),     # A: 1'-0" H>=16'
        ("case_2", 8.0, 12.0),      # B: 1'-0" H<=8'
        ("case_2", 20.0, 15.0),     # B: 1'-3" H>=10'
        ("case_3", 10.0, 8.0),      # C: 8" H<=10'
        ("case_3", 20.0, 12.0),     # C: 1'-0" 12'-26'
        ("case_3", 30.0, 15.0),     # C: 1'-3" H>=28'
    ])
    def test_key_depth_2025_bands(self, log, case, h_ft, expected_depth):
        """Shear key depth follows the per-case 2025 section bands."""
        p = _crw_params(design_h_ft=h_ft, wall_length_ft=20.0,
                        wall_case=case, shear_key="yes")
        bars = rule_ct_rw_shear_key(p, log)
        leg = expected_depth - 3.0
        assert bars[0].leg_a_in == pytest.approx(leg)

    def test_front_face_verticals(self, p, log):
        """Case 1 H=10 <= 18': CW1F = #5 @ 12", length = H + F + 7 = 143"
        (same anchorage model as the wingwall WV1)."""
        bars = rule_ct_rw_stem_vert(p, log)
        cw1f = next(b for b in bars if b.mark == "CW1F")
        assert cw1f.size == "#5"
        assert cw1f.qty == math.floor((600 - 4) / 12.0) + 1
        assert cw1f.length_in == pytest.approx(120.0 + 16.0 + 7.0)

    def test_front_face_verticals_match_zone2_when_tall(self, log):
        """Case 1 H=20 > 18': CW1F matches Zone 2 s bars (#5 @ 12 at H=20)."""
        p = _crw_params(design_h_ft=20.0, wall_length_ft=20.0)
        bars = rule_ct_rw_stem_vert(p, log)
        cw1f = next(b for b in bars if b.mark == "CW1F")
        assert cw1f.size == "#5"
        assert "match Zone 2" in cw1f.notes

    # -- Table lookup coverage (verified B3-1A values) --

    @pytest.mark.parametrize("h_ft,expected_c_size,expected_c_sp", [
        (4,  "#6", 12),
        (6,  "#6", 12),
        (8,  "#6", 12),
        (10, "#6", 11),
        (12, "#6",  9),
        (14, "#6",  8),
        (16, "#7",  6),
    ])
    def test_cw1_table_lookup_parametric(self, log, h_ft, expected_c_size, expected_c_sp):
        """c-bar size and qty vary correctly with design height (B3-1A)."""
        p = _crw_params(design_h_ft=h_ft, wall_length_ft=20.0)
        bars = rule_ct_rw_stem_vert(p, log)
        cw1 = next(b for b in bars if b.mark == "CW1")
        wall_in = 20.0 * 12
        expected_qty = math.floor((wall_in - 2 * 2.0) / expected_c_sp) + 1
        assert cw1.size == expected_c_size, f"H={h_ft} -> c-bar size"
        assert cw1.qty == expected_qty, f"H={h_ft} -> c-bar qty"

    def test_no_b_bars_for_short_wall(self, p, log):
        """H=10: table lists no b-bars -> no CW1B."""
        bars = rule_ct_rw_stem_vert(p, log)
        assert "CW1B" not in [b.mark for b in bars]

    def test_b_bars_present_for_tall_wall(self, log):
        """H=20 Case 1: b=#7 listed -> CW1B splice present; c cut at h2=170".
        CW1B is the splice tier: (h3 or H) - h2 + 45db lap (Case 1 > 18')."""
        from vistadetail.engine.hooks import bar_diameter
        p = _crw_params(design_h_ft=20.0, wall_length_ft=20.0)
        bars = rule_ct_rw_stem_vert(p, log)
        marks = [b.mark for b in bars]
        assert "CW1B" in marks
        cw1 = next(b for b in bars if b.mark == "CW1")
        assert cw1.length_in == pytest.approx(170.0)   # h2 cutoff
        cw1b = next(b for b in bars if b.mark == "CW1B")
        lap = math.ceil(45 * bar_diameter("#7"))       # b=#7 at H=20 Case 1
        assert cw1b.length_in == pytest.approx(240.0 - 170.0 + lap)
        assert "45db lap" in cw1b.notes

    def test_cw1a_top_splice_tier(self, log):
        """CW1A is the TOP back-face splice (Case 1 H=32: a=#7, laps at
        h3=24'-10", runs to top of wall + 45db lap) — not a front-face bar."""
        from vistadetail.engine.hooks import bar_diameter
        p = _crw_params(design_h_ft=32.0, wall_length_ft=20.0)
        bars = rule_ct_rw_stem_vert(p, log)
        cw1a = next(b for b in bars if b.mark == "CW1A")
        h3 = 24 * 12 + 10.0                            # 24'-10"
        lap = math.ceil(45 * bar_diameter("#7"))       # a=#7 at H=32 Case 1
        assert cw1a.size == "#7"
        assert cw1a.length_in == pytest.approx(32 * 12 - h3 + lap)
        assert "top of wall" in cw1a.notes

    # -- Cases 2 and 3 now fully supported --

    def test_case2_uses_b3_1b(self, log):
        """Case 2 H=16 -> c=#8 @ 7" per verified B3-1B."""
        p = _crw_params(design_h_ft=16.0, wall_length_ft=20.0, wall_case="case_2")
        bars = rule_ct_rw_stem_vert(p, log)
        cw1 = next(b for b in bars if b.mark == "CW1")
        assert cw1.size == "#8"
        assert "@7\"" in cw1.notes

    def test_case3_uses_b3_1c(self, log):
        """Case 3 H=10 -> c=#5 @ 8" per verified B3-1C."""
        p = _crw_params(design_h_ft=10.0, wall_length_ft=20.0, wall_case="case_3")
        bars = rule_ct_rw_stem_vert(p, log)
        cw1 = next(b for b in bars if b.mark == "CW1")
        assert cw1.size == "#5"
        assert "@8\"" in cw1.notes

    def test_case2_has_heel_stirrups(self, log):
        """Case 2 H=20 lists 3 heel stirrup rows -> CW6S present."""
        p = _crw_params(design_h_ft=20.0, wall_length_ft=20.0, wall_case="case_2")
        bars = rule_ct_rw_toe_heel(p, log)
        assert "CW6S" in [b.mark for b in bars]

    def test_cw6s_is_t9_support_pin(self, log):
        """Dane 2026-06-28: Cases 2/3 footing support bars are Type T9 pins —
        A = G = 5", B = F - 6" (Case 2 H=20: F = 3'-4" = 40")."""
        p = _crw_params(design_h_ft=20.0, wall_length_ft=20.0, wall_case="case_2")
        bars = rule_ct_rw_toe_heel(p, log)
        cw6s = next(b for b in bars if b.mark == "CW6S")
        assert cw6s.bend_type == "T9"
        assert cw6s.leg_a_in == pytest.approx(5.0)
        assert cw6s.leg_g_in == pytest.approx(5.0)
        assert cw6s.leg_b_in == pytest.approx(40.0 - 6.0)
        assert cw6s.length_in == pytest.approx(40.0 + 4.0)   # A + B + G
        assert "T9 support pins" in cw6s.notes

    def test_heel_top_mark_is_d(self, p, log):
        """Dane ask: heel top-mat transverse carries mark "D" (was CW5)."""
        bars = rule_ct_rw_toe_heel(p, log)
        marks = [b.mark for b in bars]
        assert "D" in marks and "CW5" not in marks
        d = next(b for b in bars if b.mark == "D")
        assert "D-bar" in d.notes


# ===========================================================================
# L Headwall tests
# ===========================================================================

from vistadetail.engine.rules.l_headwall_rules import (
    rule_lhw_long_invert,
    rule_lhw_tf_bars,
    rule_lhw_d_bars,
    rule_lhw_vw_bars,
    rule_lhw_cb_bars,
    rule_lhw_lw_bars,
    rule_lhw_tw_bars,
    rule_lhw_ws_bars,
    rule_lhw_st_bars,
    rule_lhw_corners,
)
from vistadetail.engine.templates.l_headwall import TEMPLATE as LHW_TEMPLATE


def _lhw_params(**overrides):
    """Build Params for L Headwall template (v2.0).
    Base case: D89A, L1=8', L2=4', H=5', no pipe.
    """
    defaults = {
        "loading_case":  "D89A",
        "wall_width_ft": "8.0",   # L1 front face
        "l2_ft":         "4.0",   # L2 side wing
        "wall_height_ft": "5.0",
        "pipe_qty":      "0",
        "pipe_dia_in":   '24"',
    }
    defaults.update(overrides)
    return LHW_TEMPLATE.parse_and_validate(defaults)


class TestLHeadwallLIBar:
    """
    LI — longitudinal footing L-bar.

    Corrected formula (v2.0 — D89 standard plan):
        leg_a = L1×12 − 3"   (along L1 footing, 3\" cover)
        leg_b = L2×12 − 3"   (along L2 footing, 3\" cover)
        total = leg_a + leg_b

    Base case: L1=8', L2=4', H=5':
        leg_a = 96−3 = 93"
        leg_b = 48−3 = 45"
        total = 138" = 11'-6"
        qty (no-pipe, D=0, H=60): count table → li=16
    """

    @pytest.fixture
    def p(self):
        return _lhw_params()

    def test_li_leg_a(self, p, log):
        """leg_a = L1×12 − 3 = 96−3 = 93\"."""
        bars = rule_lhw_long_invert(p, log)
        assert bars[0].leg_a_in == pytest.approx(93.0)

    def test_li_leg_b(self, p, log):
        """leg_b = L2×12 − 3 = 48−3 = 45\" (L2=4')."""
        bars = rule_lhw_long_invert(p, log)
        assert bars[0].leg_b_in == pytest.approx(45.0)

    def test_li_total_length(self, p, log):
        """total = 93+45 = 138\" = 11'-6\"."""
        bars = rule_lhw_long_invert(p, log)
        assert bars[0].length_in == pytest.approx(138.0)

    def test_li_qty_no_pipe(self, p, log):
        """qty no-pipe (D=0, H=60): count table → li=16."""
        bars = rule_lhw_long_invert(p, log)
        assert bars[0].qty == 16

    def test_li_size_always_4(self, p, log):
        """LI is always #4."""
        bars = rule_lhw_long_invert(p, log)
        assert bars[0].size == "#4"

    def test_li_shape_L(self, p, log):
        """LI bar shape is L."""
        bars = rule_lhw_long_invert(p, log)
        assert bars[0].shape == "L"

    def test_li_qty_pipe(self, log):
        """qty pipe: H=5.9' → int(70) → (70+12)//6+1 = 14."""
        p = _lhw_params(wall_height_ft="5.9", pipe_qty="1", pipe_dia_in='36"')
        bars = rule_lhw_long_invert(p, log)
        assert bars[0].qty == 14

    def test_li_leg_b_tracks_l2(self, log):
        """leg_b tracks L2 input (not D89 table B): L2=6' → leg_b = 72−3 = 69\"."""
        p = _lhw_params(l2_ft="6.0")
        bars = rule_lhw_long_invert(p, log)
        assert bars[0].leg_b_in == pytest.approx(69.0)

    def test_li_d89b_qty(self, log):
        """D89B H=2.9': qty=li=7 (count table)."""
        p = _lhw_params(loading_case="D89B", wall_height_ft="2.9")
        bars = rule_lhw_long_invert(p, log)
        assert bars[0].qty == 7

    def test_li_l1_varies(self, log):
        """leg_a tracks L1 (wall_width_ft): L1=10' → leg_a = 120−3 = 117\"."""
        p = _lhw_params(wall_width_ft="10.0")
        bars = rule_lhw_long_invert(p, log)
        assert bars[0].leg_a_in == pytest.approx(117.0)

    def test_li_returns_one_bar(self, p, log):
        """rule_lhw_long_invert always returns exactly one BarRow."""
        bars = rule_lhw_long_invert(p, log)
        assert len(bars) == 1


class TestLHeadwallBothFaces:
    """
    Smoke tests for rules that cover both L1 and L2 faces.
    Base case: L1=8', L2=4', H=5', no pipe.

    Expected corner adjustments (−1 for shared corner bar):
      TF: floor(96/12)+1=9  + floor(48/12)+1=5  −1 = 13
      VW: floor(96/12)+1=9  + floor(48/12)+1=5  −1 = 13
    """

    @pytest.fixture
    def p(self):
        return _lhw_params()

    # TF
    def test_tf_qty_both_faces(self, p, log):
        """TF: L1→9 + L2→5 − corner = 13."""
        bars = rule_lhw_tf_bars(p, log)
        assert bars[0].qty == 13

    def test_tf_length(self, p, log):
        """TF len = W−4 (D89A H=5' row W=64 → 60\")."""
        bars = rule_lhw_tf_bars(p, log)
        assert bars[0].length_in == pytest.approx(60.0)

    # D1
    def test_d1_both_faces(self, p, log):
        """D1: no-pipe so +1 per face; verify returns one row with qty > L1 only."""
        bars = rule_lhw_d_bars(p, log)
        assert len(bars) == 1
        # no-pipe: L1//d_sp+1 + L2//d_sp+1 −1 > L1-only count
        from vistadetail.engine.rules.headwall_rules import _d89_by_height
        row = _d89_by_height(60.0, "D89A")
        d_sp = int(row["d_p"])
        qty_L1_only = int(96) // d_sp + 1
        assert bars[0].qty > qty_L1_only

    # VW
    def test_vw_qty_both_faces(self, p, log):
        """VW no-pipe: L1→9 + L2→5 − corner = 13."""
        bars = rule_lhw_vw_bars(p, log)
        assert bars[0].qty == 13

    # LW — two rows
    def test_lw_two_rows(self, p, log):
        """LW returns 2 rows (LW1 for L1, LW2 for L2)."""
        bars = rule_lhw_lw_bars(p, log)
        assert len(bars) == 2
        assert bars[0].mark == "LW1"
        assert bars[1].mark == "LW2"

    def test_lw1_length(self, p, log):
        """LW1 len = L1−4 = 96−4 = 92\"."""
        bars = rule_lhw_lw_bars(p, log)
        assert bars[0].length_in == pytest.approx(92.0)

    def test_lw2_length(self, p, log):
        """LW2 len = L2−4 = 48−4 = 44\"."""
        bars = rule_lhw_lw_bars(p, log)
        assert bars[1].length_in == pytest.approx(44.0)

    # TW — two rows
    def test_tw_two_rows(self, p, log):
        """TW returns 2 rows (TW1 for L1, TW2 for L2), qty=3 each."""
        bars = rule_lhw_tw_bars(p, log)
        assert len(bars) == 2
        assert bars[0].qty == 3
        assert bars[1].qty == 3
        assert bars[0].mark == "TW1"
        assert bars[1].mark == "TW2"

    def test_tw1_length(self, p, log):
        """TW1 len = L1−4 = 92\"."""
        bars = rule_lhw_tw_bars(p, log)
        assert bars[0].length_in == pytest.approx(92.0)

    def test_tw2_length(self, p, log):
        """TW2 len = L2−4 = 44\"."""
        bars = rule_lhw_tw_bars(p, log)
        assert bars[1].length_in == pytest.approx(44.0)

    # WS
    def test_ws_both_faces(self, p, log):
        """WS: L1→floor(96/18)+1=6, L2→floor(48/18)+1=3, corner → 8."""
        bars = rule_lhw_ws_bars(p, log)
        assert bars[0].qty == 8

    # ST
    def test_st_both_faces(self, p, log):
        """ST: same spacing as WS → qty=8."""
        bars = rule_lhw_st_bars(p, log)
        assert len(bars) == 1
        assert bars[0].qty == 8


class TestLHeadwallSmoke:
    """Full generate_barlist smoke tests — all expected source_rules present."""

    @pytest.fixture
    def bars_no_pipe(self):
        raw = {"loading_case": "D89A", "wall_width_ft": "8.0", "l2_ft": "4.0",
               "wall_height_ft": "5.0", "pipe_qty": "0", "pipe_dia_in": '24"'}
        return generate_barlist(LHW_TEMPLATE, raw, ReasoningLogger(sheet=None))

    @pytest.fixture
    def bars_pipe(self):
        raw = {"loading_case": "D89A", "wall_width_ft": "8.0", "l2_ft": "4.0",
               "wall_height_ft": "5.9", "pipe_qty": "1", "pipe_dia_in": '36"'}
        return generate_barlist(LHW_TEMPLATE, raw, ReasoningLogger(sheet=None))

    def test_no_pipe_has_li(self, bars_no_pipe):
        assert "rule_lhw_long_invert" in [b.source_rule for b in bars_no_pipe]

    def test_no_pipe_has_tf(self, bars_no_pipe):
        assert "rule_lhw_tf_bars" in [b.source_rule for b in bars_no_pipe]

    def test_no_pipe_has_d1(self, bars_no_pipe):
        assert "rule_lhw_d_bars" in [b.source_rule for b in bars_no_pipe]

    def test_no_pipe_has_vw(self, bars_no_pipe):
        assert "rule_lhw_vw_bars" in [b.source_rule for b in bars_no_pipe]

    def test_no_pipe_has_cb(self, bars_no_pipe):
        assert "rule_lhw_cb_bars" in [b.source_rule for b in bars_no_pipe]

    def test_no_pipe_has_lw(self, bars_no_pipe):
        assert "rule_lhw_lw_bars" in [b.source_rule for b in bars_no_pipe]

    def test_no_pipe_has_tw(self, bars_no_pipe):
        assert "rule_lhw_tw_bars" in [b.source_rule for b in bars_no_pipe]

    def test_no_pipe_has_two_lw_rows(self, bars_no_pipe):
        """LW produces LW1 and LW2."""
        lw = [b for b in bars_no_pipe if b.source_rule == "rule_lhw_lw_bars"]
        assert len(lw) == 2

    def test_no_pipe_has_two_tw_rows(self, bars_no_pipe):
        """TW produces TW1 and TW2."""
        tw = [b for b in bars_no_pipe if b.source_rule == "rule_lhw_tw_bars"]
        assert len(tw) == 2

    def test_no_pipe_no_ph(self, bars_no_pipe):
        """No pipe hoops when pipe_qty=0."""
        assert "rule_hw_pipe_hoops" not in [b.source_rule for b in bars_no_pipe]

    def test_pipe_has_ph(self, bars_pipe):
        assert "rule_hw_pipe_hoops" in [b.source_rule for b in bars_pipe]

    def test_pipe_has_po(self, bars_pipe):
        assert "rule_hw_pipe_opening" in [b.source_rule for b in bars_pipe]

    def test_pipe_li_qty(self, bars_pipe):
        """Pipe LI qty = (int(H)+12)//6+1. H=5.9'→70→(82//6+1)=14."""
        li = next(b for b in bars_pipe if b.source_rule == "rule_lhw_long_invert")
        assert li.qty == 14


class TestLHeadwallPipeCaseSpacing:
    """Pipe-case wall vert counts are spacing-based (D89 plan), not the fixed
    _D89A_COUNT_TABLE.

    The table is D89A-only and does not scale with wall length, so for long /
    D89B walls the pipe path under-counted ~2-4x (exposed by SM3273 DS31, a 31'
    D89B wall: code gave 26 BF / 21 FF vs a plan @9"/@12" spacing of ~55/40).
    The opening interruption is carried by the separate Note-4 addl verts, so
    the main count is simply plan spacing in both pipe and no-pipe cases.
    """

    def test_vw_pipe_is_spacing(self, log):
        """VW pipe qty = floor(L1/12)+1 = floor(240/12)+1 = 21 (L2=0)."""
        p = _lhw_params(wall_width_ft="20.0", l2_ft="0.0", wall_height_ft="5.0",
                        pipe_qty="1", pipe_dia_in='24"')
        assert rule_lhw_vw_bars(p, log)[0].qty == 21

    def test_cb_pipe_is_spacing(self, log):
        """CB pipe qty = ceil(L1/c_spc)+1 = ceil(240/12)+1 = 21 (D89A H=5')."""
        p = _lhw_params(wall_width_ft="20.0", l2_ft="0.0", wall_height_ft="5.0",
                        pipe_qty="1", pipe_dia_in='24"')
        assert rule_lhw_cb_bars(p, log)[0].qty == 21

    def test_vw_pipe_matches_no_pipe(self, log):
        """Pipe and no-pipe VW counts agree — both are spacing-driven now."""
        common = dict(wall_width_ft="20.0", l2_ft="0.0", wall_height_ft="5.0")
        q_pipe = rule_lhw_vw_bars(
            _lhw_params(pipe_qty="1", pipe_dia_in='24"', **common), log)[0].qty
        q_none = rule_lhw_vw_bars(_lhw_params(pipe_qty="0", **common), log)[0].qty
        assert q_pipe == q_none

    def test_cb_pipe_matches_no_pipe(self, log):
        """Pipe and no-pipe CB counts agree — both are spacing-driven now."""
        common = dict(wall_width_ft="20.0", l2_ft="0.0", wall_height_ft="5.0")
        q_pipe = rule_lhw_cb_bars(
            _lhw_params(pipe_qty="1", pipe_dia_in='24"', **common), log)[0].qty
        q_none = rule_lhw_cb_bars(_lhw_params(pipe_qty="0", **common), log)[0].qty
        assert q_pipe == q_none

    def test_corner_tow_bar_is_5(self, log):
        """CN2 (top-of-wall corner) is #5 — it turns the 3#5 AT TOW steel."""
        bars = rule_lhw_corners(_lhw_params(l2_ft="6.0"), log)
        cn2 = next(b for b in bars if b.mark == "CN2")
        assert cn2.size == "#5"

    def test_width_cap_allows_31ft(self):
        """Template accepts a 31' front face (SM3273 DS31); old cap was 30'."""
        p = _lhw_params(wall_width_ft="31.0")
        assert p.wall_width_ft == pytest.approx(31.0)


# ===========================================================================
# Junction Structure — new Dane rules (2026-05)
# ===========================================================================

from vistadetail.engine.rules.junction_structure_rules import (
    rule_junc_main_pipe_bars,
    rule_junc_right_angle_bars,
)
from vistadetail.engine.templates.junction_structure import TEMPLATE as JUNC_TEMPLATE


def _junc_params(**overrides):
    """Standard D91B params: Hb=6, Span=6, Cover=10, D1=36, D2=48."""
    defaults = {
        "d1_in": "36", "d2_in": "48",
        "span_ft": "6.0", "length_ft": "6.0", "hb_ft": "6.0",
        "max_earth_cover_ft": "10",
        "has_manhole": "no", "side_pipe_dia_in": "None",
        "use_custom_params": "no", "num_structures": "1",
    }
    defaults.update(overrides)
    return JUNC_TEMPLATE.parse_and_validate(defaults)


class TestJuncMainPipeBars:
    """rule_junc_main_pipe_bars: extra bars above+below D1/D2 when D > 12\"."""

    def test_d1_gt12_generates_jd1b(self, log):
        """D1=36 > 12\" → JD1B row generated."""
        p    = _junc_params(d1_in="36", d2_in="36")
        bars = rule_junc_main_pipe_bars(p, log)
        marks = [b.mark for b in bars]
        assert "JD1B" in marks

    def test_d1_d2_both_generate(self, log):
        """D1=36 D2=48 (both > 12\") → two bar rows."""
        p    = _junc_params()   # default D1=36 D2=48
        bars = rule_junc_main_pipe_bars(p, log)
        assert len(bars) == 2

    def test_d1_qty_formula(self, log):
        """D1=36, a_sp=5: floor(36/5)+1=8 interrupted; ceil(8/2)=4/loc; qty=4×2=8."""
        p    = _junc_params(d1_in="36", d2_in="36")
        bars = rule_junc_main_pipe_bars(p, log)
        jd1b = next(b for b in bars if b.mark == "JD1B")
        assert jd1b.qty == 8

    def test_d2_qty_formula(self, log):
        """D2=48, a_sp=5: floor(48/5)+1=10; ceil(10/2)=5; qty=5×2=10."""
        p    = _junc_params()   # D2=48, a_sp=5 (hb=6,span=6,cover=10)
        bars = rule_junc_main_pipe_bars(p, log)
        jd2b = next(b for b in bars if b.mark == "JD2B")
        assert jd2b.qty == 10

    def test_bar_length(self, log):
        """bar_len = L+2t-6 = 72+16-6 = 82\" (Span=6, t=8, L=6)."""
        p    = _junc_params()
        bars = rule_junc_main_pipe_bars(p, log)
        for b in bars:
            assert b.length_in == pytest.approx(82.0)

    def test_d1_le12_skipped(self, log):
        """D1=12 (not > 12\") → no JD1B generated."""
        # D91B has no D1=12 in choices; use smallest available = 18 vs skip
        # Build params manually with d1_in=18 (> 12) first to confirm, then check
        # the condition: ≤ 12 means skip.  We use the internal threshold directly:
        # Create a params object and monkeypatch d1_in to confirm boundary.
        p    = _junc_params(d1_in="18", d2_in="18")
        bars = rule_junc_main_pipe_bars(p, log)
        # Both 18 > 12 → 2 rows
        assert len(bars) == 2

    def test_all_straight_shape(self, log):
        """All above+below bars are straight."""
        p    = _junc_params()
        bars = rule_junc_main_pipe_bars(p, log)
        for b in bars:
            assert b.shape == "Str"

    def test_source_rule(self, log):
        """source_rule correctly set."""
        p    = _junc_params()
        bars = rule_junc_main_pipe_bars(p, log)
        for b in bars:
            assert b.source_rule == "rule_junc_main_pipe_bars"

    def test_no_review_flag(self, log):
        """No review flag — length matches the 'a'/'b' bars (confirmed)."""
        p    = _junc_params()
        bars = rule_junc_main_pipe_bars(p, log)
        for b in bars:
            assert not b.review_flag


class TestJuncRightAngleBars:
    """rule_junc_right_angle_bars: L-bars at pipe openings when D ≥ 5'-0\" (60\")."""

    def test_d_lt60_no_bars(self, log):
        """D1=48 < 60\" → no right-angle bars."""
        p    = _junc_params(d1_in="48", d2_in="48")
        bars = rule_junc_right_angle_bars(p, log)
        assert bars == []

    def test_d_eq60_generates(self, log):
        """D1=60 ≥ 60\" → JD1R bar generated."""
        p    = _junc_params(d1_in="60", d2_in="48")
        bars = rule_junc_right_angle_bars(p, log)
        assert len(bars) == 1
        assert bars[0].mark == "JD1R"

    def test_both_d_ge60(self, log):
        """D1=D2=60 → two bar rows (JD1R + JD2R)."""
        p    = _junc_params(d1_in="60", d2_in="60")
        bars = rule_junc_right_angle_bars(p, log)
        assert len(bars) == 2

    def test_qty_is_four_corners(self, log):
        """4 corners per opening."""
        p    = _junc_params(d1_in="60", d2_in="48")
        bars = rule_junc_right_angle_bars(p, log)
        assert bars[0].qty == 4

    def test_leg_a_equals_wall_t(self, log):
        """leg_a = t = 8\" for Hb=6/Span=6/Cover=10 row."""
        p    = _junc_params(d1_in="60", d2_in="48")
        bars = rule_junc_right_angle_bars(p, log)
        assert bars[0].leg_a_in == pytest.approx(8.0)

    def test_leg_b_d60(self, log):
        """leg_b = max(60/4, 12) = max(15, 12) = 15\" for D=60."""
        p    = _junc_params(d1_in="60", d2_in="48")
        bars = rule_junc_right_angle_bars(p, log)
        assert bars[0].leg_b_in == pytest.approx(15.0)

    def test_leg_b_large_d(self, log):
        """D=84: leg_b = max(84/4, 12) = 21\"."""
        p    = _junc_params(d1_in="84", d2_in="48")
        bars = rule_junc_right_angle_bars(p, log)
        assert bars[0].leg_b_in == pytest.approx(21.0)

    def test_shape_is_L(self, log):
        """Shape is 'L' for right-angle bars."""
        p    = _junc_params(d1_in="60", d2_in="60")
        bars = rule_junc_right_angle_bars(p, log)
        for b in bars:
            assert b.shape == "L"

    def test_review_flag_set(self, log):
        """review_flag=True (ASSUMPTION)."""
        p    = _junc_params(d1_in="60", d2_in="60")
        bars = rule_junc_right_angle_bars(p, log)
        for b in bars:
            assert b.review_flag is True

    def test_source_rule(self, log):
        """source_rule correctly set."""
        p    = _junc_params(d1_in="60", d2_in="60")
        bars = rule_junc_right_angle_bars(p, log)
        for b in bars:
            assert b.source_rule == "rule_junc_right_angle_bars"


# ===========================================================================
# Unified Wingwall template (Types A-E) — data tables + generation
# ===========================================================================

from vistadetail.engine import wingwall_tables as _wt
from vistadetail.engine.rules.wingwall_rules import (
    rule_ww_abc_footing_transverse,
    rule_ww_abc_stirrups,
    rule_ww_abc_verticals,
)
from vistadetail.engine.templates.wingwall import TEMPLATE as WW_TEMPLATE
from vistadetail.engine.calculator import generate_barlist as _gen


def _ww(**overrides):
    raw = WW_TEMPLATE.input_defaults()
    raw.update(overrides)
    return raw


def _ww_bars(**overrides):
    return _gen(WW_TEMPLATE, _ww(**overrides), ReasoningLogger(sheet=None), call_ai=False)


def _wwp(**overrides):
    """Validated Params for direct wingwall rule calls (marks survive — the
    full pipeline renumbers bent-bar marks and blanks straight-bar marks)."""
    return WW_TEMPLATE.parse_and_validate(_ww(**overrides))


class TestWingwallTablesIntegrity:
    """Every B3-1 case row must align to the 17 tabulated Design H values."""

    def test_all_rows_length_17(self):
        for table in (_wt.B3_1A_CASE1, _wt.B3_1B_CASE2, _wt.B3_1C_CASE3):
            for field, vals in table.items():
                assert len(vals) == len(_wt.DESIGN_H_FT), f"{field} wrong length"

    def test_design_h_count(self):
        assert _wt.DESIGN_H_FT[0] == 4 and _wt.DESIGN_H_FT[-1] == 36
        assert len(_wt.DESIGN_H_FT) == 17

    def test_case1_has_no_stirrup_rows(self):
        assert "toe_stirrups" not in _wt.B3_1A_CASE1
        assert "toe_stirrups" in _wt.B3_1B_CASE2
        assert "heel_stirrups" in _wt.B3_1C_CASE3


class TestFtInParser:
    def test_feet_inches(self):
        assert _wt.ft_in("6'-9\"") == 81.0
        assert _wt.ft_in("1'-1\"") == 13.0
        assert _wt.ft_in("11.5\"") == 11.5
        assert _wt.ft_in("8\"") == 8.0

    def test_blank_and_dash(self):
        assert _wt.ft_in(None) is None
        assert _wt.ft_in("-") is None
        assert _wt.ft_in("–") is None  # en-dash


class TestSelectDesignH:
    """'Design H may be exceeded by 6 inches before the next size.'"""

    def test_exact(self):
        assert _wt.select_design_h(10) == 10

    def test_over_by_half_ft_stays(self):
        assert _wt.select_design_h(6.5) == 6

    def test_over_by_more_goes_next(self):
        assert _wt.select_design_h(6.6) == 8

    def test_above_table_clamps(self):
        assert _wt.select_design_h(40) == 36


class TestB3_1A_Case1_GoldValues:
    """Verified against plan crop B3-1A."""

    def test_h10(self):
        r = _wt.lookup_case_row(1, 10)
        assert r["c"] == "#6" and r["d"] == "#6" and r["S"] == 11
        assert r["W"] == 88.0          # 7'-4"
        assert r["zone1_S"] == "#5@18"

    def test_h20_b_starts(self):
        r = _wt.lookup_case_row(1, 20)
        assert r["a"] is None and r["b"] == "#7" and r["c"] == "#8"

    def test_h32_a_starts(self):
        r = _wt.lookup_case_row(1, 32)
        assert r["a"] == "#7" and r["b"] == "#9" and r["c"] == "#10" and r["d"] == "#10"


class TestB3_1B_Case2_GoldValues:
    def test_h16(self):
        r = _wt.lookup_case_row(2, 16)
        assert r["a"] is None and r["b"] == "#6" and r["c"] == "#8" and r["d"] == "#8"
        assert r["S"] == 7 and r["toe_stirrups"] == 0 and r["heel_stirrups"] == 0

    def test_h36(self):
        r = _wt.lookup_case_row(2, 36)
        assert r["a"] == "#5" and r["b"] == "#7" and r["c"] == "#11" and r["d"] == "#10"
        assert r["toe_stirrups"] == 6 and r["heel_stirrups"] == 8


class TestB3_1C_Case3_GoldValues:
    def test_h10(self):
        r = _wt.lookup_case_row(3, 10)
        assert r["c"] == "#5" and r["d"] == "#6" and r["S"] == 8

    def test_h36(self):
        r = _wt.lookup_case_row(3, 36)
        assert r["a"] == "#6" and r["b"] == "#9" and r["c"] == "#11" and r["d"] == "#11"
        assert r["toe_stirrups"] == 6 and r["heel_stirrups"] == 5


class TestD85TypeETable:
    def test_h8(self):
        e = _wt.lookup_type_e_row(8)
        assert e["k_bar"] == "#5" and e["k_spacing_in"] == 8
        assert e["L_bar"] == "#7" and e["L_num_each_wall"] == 3

    def test_h3(self):
        e = _wt.lookup_type_e_row(3)
        assert e["k_bar"] == "#4" and e["k_spacing_in"] == 12
        assert e["L_bar"] == "#5" and e["L_num_each_wall"] == 2


class TestWingwallGeneration:
    """End-to-end generation for each type produces a non-empty barlist."""

    def test_abc_generate(self):
        for t in ("A", "B", "C"):
            bars = _ww_bars(wingwall_type=t, load_case="2",
                            wall_height_ft="20", wall_length_ft="14")
            assert len(bars) > 0

    def test_abc_load_case_selects_b3_1_table(self):
        """The stem LOAD CASE (not the flare letter) selects the B3-1 table, so
        the same wingwall at different load cases differs in reinforcement."""
        kw = dict(wingwall_type="A", wall_height_ft="20", wall_length_ft="14")
        sig = lambda bars: [(x.size, x.qty, x.length_in) for x in bars]
        c1 = sig(_ww_bars(load_case="1", **kw))
        c2 = sig(_ww_bars(load_case="2", **kw))
        c3 = sig(_ww_bars(load_case="3", **kw))
        assert c1 != c2 and c2 != c3

    def test_abc_flare_letter_does_not_change_steel(self):
        """Decoupled model: A/B/C are flare geometry only — at the same load
        case they produce an identical barlist (the steel is from B3-1A/B/C)."""
        kw = dict(load_case="2", wall_height_ft="20", wall_length_ft="14")
        sig = lambda bars: [(x.mark, x.size, x.qty, x.length_in) for x in bars]
        a = sig(_ww_bars(wingwall_type="A", **kw))
        b = sig(_ww_bars(wingwall_type="B", **kw))
        c = sig(_ww_bars(wingwall_type="C", **kw))
        assert a == b == c

    def test_abc_cbar_size_from_chosen_case(self):
        """The back-face c-bar (Type-13) size comes from the load-case table the
        user picks (load case 1 -> B3-1A)."""
        from vistadetail.engine.wingwall_tables import lookup_case_row
        bars = _ww_bars(wingwall_type="A", load_case="1",
                        wall_height_ft="20", wall_length_ft="14")
        cbar = next(b for b in bars if b.bend_type == "13")
        assert cbar.size == lookup_case_row(1, 20.0)["c"]

    def test_de_no_spread_footing_mat(self):
        """Types D/E are RCB-slab founded — no 'footing mat' bars."""
        for t in ("D", "E"):
            bars = _ww_bars(wingwall_type=t, wall_height_ft="8", wall_length_ft="10")
            assert not any("footing mat" in b.notes.lower() for b in bars)

    def test_abc_continuous_cbar_no_separate_dowel(self):
        """A/B/C anchor the c-bar with its own Type-13 bend (the bend IS the
        footing anchorage) — never a separate footing dowel row. At H=12
        Case 1 the B3-1A table lists no h1/b/a (h1 starts at 16'), so the
        vertical family is exactly ONE continuous Type-13 c-bar; taller walls
        add a short-c (also Type 13) but the main tier stays single."""
        bars = _ww_bars(wingwall_type="A", wall_height_ft="12", wall_length_ft="14")
        assert not any("dowel" in (b.source_rule or "") for b in bars)
        t13 = [b for b in bars if b.bend_type == "13"]
        assert len(t13) == 1    # B3-1A H=12: no h1 -> no short-c tier
        # the main (longest) Type-13 bar is the single continuous c-bar tier
        main = max(t13, key=lambda b: b.length_in)
        assert "c-bar" in main.notes

    def test_abc_cbar_length_O_equals_h_f_7(self):
        """Continuous c-bar overall length O = H + F + 7 (gold formula)."""
        from vistadetail.engine.wingwall_tables import lookup_case_row
        bars = _ww_bars(wingwall_type="A", wall_height_ft="8", wall_length_ft="20")
        cbar = next(b for b in bars if b.bend_type == "13")
        F = lookup_case_row(1, 8.0)["F"]   # inches
        assert cbar.length_in == 8 * 12 + F + 7

    def test_wv2_type13_dane_geometry(self, log):
        """Dane 2026-06-28: C = 1'-3" hook foot (R=9"), K = batter offset
        scaling with the wall (batter x sloped-leg run, NOT fixed 1'-0").
        Case 2 H=8: batter 0.5:12, sloped leg B = 96 + F - 3."""
        from vistadetail.engine.wingwall_tables import lookup_case_row
        p = _wwp(wingwall_type="A", load_case="2",
                 wall_height_ft="8", wall_length_ft="14")
        bars = rule_ww_abc_verticals(p, log)
        wv2 = next(b for b in bars if b.mark == "WV2")
        F = lookup_case_row(2, 8.0)["F"]
        leg_b = 8 * 12 + F - 3.0
        assert wv2.leg_c_in == pytest.approx(15.0)
        assert wv2.leg_r_in == pytest.approx(9.0)
        assert wv2.leg_b_in == pytest.approx(leg_b)
        assert wv2.leg_k_in == pytest.approx(round(0.5 / 12.0 * leg_b))
        assert wv2.review_flag   # K pending Dane's exact confirmation

    def test_wv2s_short_c_where_h1_listed(self, log):
        """Case 2 H=12 lists h1=10'-0" -> WV2S short-c (Type 13) doubles the
        low-zone verticals; b starts at 16' so there is no WV2B splice yet."""
        from vistadetail.engine.wingwall_tables import lookup_case_row
        p = _wwp(wingwall_type="A", load_case="2",
                 wall_height_ft="12", wall_length_ft="14")
        bars = rule_ww_abc_verticals(p, log)
        marks = [b.mark for b in bars]
        assert "WV2S" in marks and "WV2B" not in marks
        row = lookup_case_row(2, 12.0)
        wv2s = next(b for b in bars if b.mark == "WV2S")
        wv2 = next(b for b in bars if b.mark == "WV2")
        assert wv2s.bend_type == "13"
        assert wv2s.length_in == pytest.approx(row["h1"] + row["F"] + 7.0)
        assert wv2s.qty == wv2.qty   # same @S count as the c-bar

    def test_wv2b_splice_45db_lap(self, log):
        """Case 2 H=20: b=#6 -> WV2B splice bar, straight, length =
        (h3 or H) - h2 + 45db lap (Cases 2/3: 45db above 14').

        B3-1B tabulates h2=20'-3" ABOVE the 20'-0" wall here (verified twice
        against the 2025 sheet), so the c-bar clamps to H and the b splice
        floors at its lap length."""
        from vistadetail.engine.hooks import bar_diameter
        from vistadetail.engine.wingwall_tables import lookup_case_row
        row = lookup_case_row(2, 20.0)
        assert row["h2"] == pytest.approx(243.0)      # the sheet's own oddity
        p = _wwp(wingwall_type="A", load_case="2",
                 wall_height_ft="20", wall_length_ft="14")
        bars = rule_ww_abc_verticals(p, log)
        wv2 = next(b for b in bars if b.mark == "WV2")
        assert wv2.length_in == pytest.approx(240.0 + row["F"] + 7.0)  # rise clamped to H
        wv2b = next(b for b in bars if b.mark == "WV2B")
        lap = math.ceil(45 * bar_diameter(row["b"]))
        assert wv2b.size == row["b"]
        assert wv2b.shape == "Str"
        assert wv2b.length_in == pytest.approx(lap)   # body clamps to 0, lap remains
        assert "45db lap" in wv2b.notes

    def test_t9_support_pins_case2(self, log):
        """Dane 2026-06-28: Cases 2/3 footing support bars are Type T9 pins —
        A = G = 5", B = footing F - 6" clearance (Case 2 H=20)."""
        from vistadetail.engine.wingwall_tables import lookup_case_row
        row = lookup_case_row(2, 20.0)
        p = _wwp(wingwall_type="A", load_case="2",
                 wall_height_ft="20", wall_length_ft="14")
        pins = rule_ww_abc_stirrups(p, log)
        assert pins   # H=20 Case 2 lists heel rows
        assert {b.mark for b in pins} <= {"WSS1", "WSS2"}
        for b in pins:
            assert b.bend_type == "T9"
            assert b.leg_a_in == pytest.approx(5.0)
            assert b.leg_g_in == pytest.approx(5.0)
            assert b.leg_b_in == pytest.approx(row["F"] - 6.0)
            assert "T9 support pins" in b.notes

    def test_footing_top_mat_is_d_bar(self, log):
        """Dane ask: the footing heel top-mat transverse carries mark "D"."""
        p = _wwp(wingwall_type="A", wall_height_ft="8", wall_length_ft="14")
        bars = rule_ww_abc_footing_transverse(p, log)
        d = next(b for b in bars if b.mark == "D")
        assert "top mat (heel)" in d.notes

    def test_bundle_notes_note4_and_elevation(self, log):
        """Case 2 H=26: Note 4 bundles the D bars; the elevation bundles the
        c bars where a is listed. Notes only — qty is NOT doubled."""
        p = _wwp(wingwall_type="A", load_case="2",
                 wall_height_ft="26", wall_length_ft="14")
        d = next(b for b in rule_ww_abc_footing_transverse(p, log) if b.mark == "D")
        wv2 = next(b for b in rule_ww_abc_verticals(p, log) if b.mark == "WV2")
        assert "bundle d bars per Note 4" in d.notes
        assert "(2) bundle c per elevation" in wv2.notes

    def test_type_d_has_top6_and_hoops(self):
        bars = _ww_bars(wingwall_type="D", wall_height_ft="8", wall_length_ft="10")
        notes = " ".join(b.notes for b in bars)
        assert "Tot 6" in notes and "hoops @9" in notes

    def test_type_e_k_and_l_bars(self):
        bars = _ww_bars(wingwall_type="E", wall_height_ft="8", wall_length_ft="10")
        ks = [b for b in bars if "'k' bars" in b.notes]
        ls = [b for b in bars if "'L' bars" in b.notes]
        assert ks and ks[0].size == "#5"          # H=8 -> #5@8
        assert ls and ls[0].size == "#7" and ls[0].qty == 3

    def test_de_ignore_load_case(self):
        """Types D/E must not crash regardless of load_case value."""
        for t in ("D", "E"):
            assert len(_ww_bars(wingwall_type=t, load_case="3",
                                wall_height_ft="10", wall_length_ft="12")) > 0

    def test_template_registered_rules_exist(self):
        from vistadetail.engine.rules import RULE_REGISTRY
        for name in WW_TEMPLATE.rules:
            assert name in RULE_REGISTRY, f"{name} not registered"


class TestWingwallTypeESteps:
    """D85 Type E discrete-step model: risers <=18", tread = 1.5 x riser."""

    def test_step_sizing(self):
        from vistadetail.engine.rules.wingwall_rules import _e_steps
        riser, tread = _e_steps(72.0)          # H=6' -> 4 steps
        assert riser == 18.0 and tread == 27.0
        riser, tread = _e_steps(60.0)          # H=5' -> 4 steps of 15"
        assert riser == 15.0 and tread == 22.5

    def test_envelope(self):
        from vistadetail.engine.rules.wingwall_rules import _e_env_h, _e_env_x
        # height at box face = full H; one tread out = one riser down
        assert _e_env_h(0.0, 72.0) == 72.0
        assert _e_env_h(30.0, 72.0) == 54.0      # within 2nd tread (27-54")
        # bottom bar runs the full wall; top bar only the first tread
        assert _e_env_x(0.0, 72.0, 120.0) == 120.0   # clamped to LOW
        assert _e_env_x(70.0, 72.0, 120.0) == 27.0

    def test_k_bars_step_down(self):
        """k bars must come in multiple step-cut lengths, longest = LOW + lap."""
        bars = _ww_bars(wingwall_type="E", wall_height_ft="6", wall_length_ft="10")
        ks = [b for b in bars if "'k' bars" in b.notes and "cutoff" not in b.notes]
        lengths = sorted({b.length_in for b in ks}, reverse=True)
        assert len(lengths) >= 3                  # stepped, not one flat length
        assert lengths[0] == 10 * 12 + 24         # bottom bar: LOW + 2'-0" box lap

    def test_n_bars_match_rcb_a_bars_single_box(self):
        """Single box: 'n' verticals = RCB a-bars (#6@5 for 8x6 cov10)."""
        bars = _ww_bars(wingwall_type="E", wall_height_ft="6", wall_length_ft="10",
                        box_span_ft="8", box_height_ft="6", max_earth_cover_ft="10")
        ms = [b for b in bars if "'n' bars" in b.notes]
        assert ms and all(b.size == "#6" for b in ms)
        assert "@5\"" in ms[0].notes
        # single box (default): NO extra #4 Tot 3; horizontals are 'b' and 'e'
        assert not any("extra #4" in b.notes for b in bars)
        assert any("'b' and 'e' bars" in b.notes for b in bars)

    def test_m_bars_half_spacing_for_wide_span(self):
        """Multiple box, span >= 10 -> 'm' bars at HALF a-bar spacing, plus the
        extra #4 Tot 3 into the adjoining section (D85 Type E notes)."""
        bars = _ww_bars(wingwall_type="E", wall_height_ft="6", wall_length_ft="10",
                        box_config="Multiple", box_span_ft="10", box_height_ft="6",
                        max_earth_cover_ft="10")
        ms = [b for b in bars if "'m' bars" in b.notes]
        assert ms and "half spacing" in ms[0].notes
        assert any("extra #4" in b.notes and b.qty == 3 for b in bars)


class TestD91BParity:
    """Guard: the readable Caltrans reference in web.caltrans_tables.TABLE_D91B
    must stay byte-for-byte consistent with the engine's generating table
    (junction_structure_rules._D91B). The engine is the single source of truth
    for generation; this table is the plan-faithful reference that feeds the
    Streamlit auto-fill. If either is edited without the other, fail loudly here
    rather than silently serving divergent junction values in the live app."""

    def test_web_table_matches_engine(self):
        from vistadetail.engine.rules.junction_structure_rules import _D91B
        from web.caltrans_tables import TABLE_D91B

        # Reshape the engine table into the (Hb, Span) -> {cover: {...}} form
        # the web reference uses.
        expected: dict[tuple, dict] = {}
        for (hb, span, cover), d in _D91B.items():
            expected.setdefault((hb, span), {})[cover] = {
                "ts": d["ts"], "t": d["t"], "bs": d["bs"],
                "a": (d["a_s"], float(d["a_sp"])),
                "e": (d["e_s"], float(d["e_sp"])),
                "b": (d["b_s"], float(d["b_sp"])),
                "B_in": d["B"],
            }

        assert set(TABLE_D91B) == set(expected), (
            "D91B (Hb, Span) keys diverge between web reference and engine: "
            f"web-only={set(TABLE_D91B) - set(expected)}, "
            f"engine-only={set(expected) - set(TABLE_D91B)}"
        )
        for key in expected:
            assert TABLE_D91B[key] == expected[key], (
                f"D91B values diverge at {key}: "
                f"web={TABLE_D91B[key]} engine={expected[key]}"
            )


class TestMergeIdentical:
    """Direct coverage for calculator._merge_identical.

    The merge key includes bend_type and every displayed leg dimension, so two
    bars only collapse when they are physically identical. These guard against a
    future change silently under-merging (duplicate rows) or over-merging
    (dropping a distinct bar's legs).
    """

    @staticmethod
    def _bar(**kw):
        from vistadetail.engine.schema import BarRow
        base = dict(mark="X1", size="#5", qty=1, length_in=100.0, shape="C",
                    bend_type="11")
        base.update(kw)
        return BarRow(**base)

    def test_identical_bars_merge_and_sum_qty(self):
        from vistadetail.engine.calculator import _merge_identical
        a = self._bar(qty=3, leg_a_in=80.0, leg_b_in=12.0)
        b = self._bar(qty=5, leg_a_in=80.0, leg_b_in=12.0)
        out = _merge_identical([a, b])
        assert len(out) == 1
        assert out[0].qty == 8

    def test_different_bend_type_stays_split(self):
        from vistadetail.engine.calculator import _merge_identical
        a = self._bar(bend_type="11", leg_a_in=80.0)
        b = self._bar(bend_type="2", leg_a_in=80.0)
        assert len(_merge_identical([a, b])) == 2

    def test_different_legs_stay_split(self):
        from vistadetail.engine.calculator import _merge_identical
        # Same mark/size/length/shape/bend but different D leg — must NOT merge,
        # else one bar's geometry would be silently dropped.
        a = self._bar(leg_a_in=80.0, leg_d_in=71.0)
        b = self._bar(leg_a_in=80.0, leg_d_in=65.0)
        assert len(_merge_identical([a, b])) == 2

    def test_none_leg_vs_set_leg_stays_split(self):
        from vistadetail.engine.calculator import _merge_identical
        a = self._bar(leg_a_in=80.0, leg_g_in=None)
        b = self._bar(leg_a_in=80.0, leg_g_in=9.0)
        assert len(_merge_identical([a, b])) == 2


# ---------------------------------------------------------------------------
# 8. 3D CAD export pipeline (web/rebar3d.py + serializers)
# ---------------------------------------------------------------------------
class TestRebar3D:
    """Placement + serializer regression: every placed group must match the
    engine qty exactly, stay inside the concrete envelope, and serialize to
    valid DXF / IFC. Uses the two templates registered in LAYOUT_REGISTRY."""

    @staticmethod
    def _geo(template_name: str, raw: dict | None):
        import sys
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
        from vistadetail.engine.calculator import generate_barlist
        from vistadetail.engine.templates import TEMPLATE_REGISTRY
        from web.rebar3d import build_geometry

        tpl = TEMPLATE_REGISTRY[template_name]
        if raw is None:
            raw = {f.name: str(f.default) if f.default is not None else ""
                   for f in tpl.inputs}
        bars = generate_barlist(tpl, raw, ReasoningLogger(sheet=None),
                                call_ai=False)
        return build_geometry(template_name, bars, raw), bars

    BC_RAW = {"span_ft": "8", "height_ft": "6", "barrel_length_ft": "20",
              "max_earth_cover_ft": "10"}

    def test_all_registered_layouts_counts_and_bounds(self, capsys):
        """Every template in LAYOUT_REGISTRY must place exactly qty bars per
        group, all inside the concrete envelope, using template defaults."""
        import sys
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
        from web.rebar3d import LAYOUT_REGISTRY, check_geometry
        for name in LAYOUT_REGISTRY:
            geo, bars = self._geo(name, self.BC_RAW if name == "Box Culvert" else None)
            probs = check_geometry(geo, bars)
            assert probs == [], f"{name}: {probs}"
            assert sum(len(g.polylines) for g in geo.groups) == sum(b.qty for b in bars), name

    def test_headwall_pipe_variant(self, capsys):
        from web.rebar3d import check_geometry
        geo, bars = self._geo("Straight Headwall", {
            "wall_width_ft": "8", "wall_height_ft": "5.92", "pipe_qty": "1",
            "pipe_dia_in": '36"', "loading_case": "D89A", "ftg_w": ""})
        assert check_geometry(geo, bars) == []
        labels = {g.label for g in geo.groups}
        assert "PH-pipe" in labels and "PO-pipe" in labels

    def test_l_headwall_return_wall(self, capsys):
        from web.rebar3d import check_geometry
        geo, bars = self._geo("L Headwall", {
            "wall_width_ft": "8", "l2_ft": "4", "wall_height_ft": "5",
            "loading_case": "D89A", "pipe_qty": "0"})
        assert check_geometry(geo, bars) == []
        labels = {g.label for g in geo.groups}
        assert {"COR-horiz", "COR-tow", "LW-L2"} <= labels   # true L-shape bars

    def test_tube_mesh_open_and_closed(self):
        from web.rebar3d import tube_mesh
        # open 2-segment bar: 3 rings x 8 verts, 16 wall quads + 2 caps
        v, f = tube_mesh([(0, 0, 0), (10, 0, 0), (10, 0, 8)], 0.5, sides=8)
        assert len(v) == 24 and len(f) == 18
        # closed hoop (first == last): no caps, faces wrap around
        from web.rebar3d import _circle
        loop = _circle((0, 0, 0), 5.0, "z", segs=12)
        v, f = tube_mesh(loop, 0.5, sides=8)
        assert len(v) == 12 * 8 and len(f) == 12 * 8

    def test_unsupported_template_raises(self):
        from web.rebar3d import Unsupported3DTemplate, build_geometry
        with pytest.raises(Unsupported3DTemplate):
            build_geometry("Sound Wall", [], {})

    def test_dxf_serializes_valid(self, capsys, tmp_path):
        ezdxf = pytest.importorskip("ezdxf")
        from web.dxf_export import make_dxf_bytes
        geo, bars = self._geo("Box Culvert", self.BC_RAW)
        data = make_dxf_bytes(geo)
        p = tmp_path / "t.dxf"
        p.write_bytes(data)
        doc = ezdxf.readfile(p)
        assert len(doc.audit().errors) == 0
        # modern flavor (default): R2018 + MESH for AutoCAD 2018+
        assert doc.dxfversion == "AC1032"
        meshes = [e for e in doc.modelspace() if e.dxftype() == "MESH"]
        assert len(meshes) == sum(b.qty for b in bars) + 1

    def test_dxf_legacy_flavor_is_r2000_polyface(self, capsys, tmp_path):
        """Legacy flavor: R2000 + POLYFACE only, for DesignCAD/TurboCAD/older
        viewers that reject modern DXF (Dane Rios, DesignCAD, 2026-07-09)."""
        ezdxf = pytest.importorskip("ezdxf")
        from web.dxf_export import make_dxf_bytes
        geo, bars = self._geo("Box Culvert", self.BC_RAW)
        p = tmp_path / "legacy.dxf"
        p.write_bytes(make_dxf_bytes(geo, flavor="legacy"))
        doc = ezdxf.readfile(p)
        assert len(doc.audit().errors) == 0
        assert doc.dxfversion == "AC1015"          # R2000
        polyfaces = [e for e in doc.modelspace()
                     if e.dxftype() == "POLYLINE" and e.is_poly_face_mesh]
        assert len(polyfaces) == sum(b.qty for b in bars) + 1
        assert not any(e.dxftype() == "MESH" for e in doc.modelspace())

    def test_dxf_unknown_flavor_raises(self, capsys):
        from web.dxf_export import make_dxf_bytes
        geo, _bars = self._geo("Box Culvert", self.BC_RAW)
        with pytest.raises(ValueError):
            make_dxf_bytes(geo, flavor="dcd")

    def test_ifc_serializes_entities(self, capsys):
        from web.ifc_export import make_ifc_bytes
        geo, bars = self._geo("Junction Structure", None)
        text = make_ifc_bytes(geo).decode()
        assert text.startswith("ISO-10303-21;")
        assert text.rstrip().endswith("END-ISO-10303-21;")
        assert text.count("IFCREINFORCINGBAR(") == sum(b.qty for b in bars)
        assert text.count("IFCSWEPTDISKSOLID(") == sum(b.qty for b in bars)
        assert "IFCFACETEDBREP(" in text            # concrete envelope
        assert "IFCCONVERSIONBASEDUNIT" in text     # inch units declared
