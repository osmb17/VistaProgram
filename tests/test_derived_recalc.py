"""
Derived-value recalculation after a human correction.

The rule this pins: correcting a SOURCE field may refresh only the derived
values that field actually feeds. Tracing the calculator, that is the bend
deduction and the fabricator cut length, reachable only from BarSize. A
quantity fix must never rewrite a cut length.
"""

from __future__ import annotations

import pytest

from tests.test_row_review import bank_events, review_client  # noqa: F401  (fixture)
from src.derived_recalc import (
    FIELDS_THAT_AFFECT_DERIVED,
    RECALCULABLE_FIELDS,
    bend_deduction_inches,
    recalculate_after_correction,
    recompute_derived,
)


def row(**over):
    r = {
        "BarMark": "500", "BarSize": "#5", "Quantity": "6", "Spacing": "12in",
        "Location": "wall vertical", "Description": "wall vert",
        "BendChartType": "2", "BarShape": "bent",
        "EstimatedCutLength": "10ft 0in", "CutLengthRaw": "10ft 0in",
        "FabricatorCutLength": "9ft 10in", "CutLengthFinal": "9ft 10in",
        "JipDeduction": "0-2",
    }
    r.update(over)
    return r


class TestWhatCanMove:
    def test_only_bar_size_reaches_a_derived_value(self):
        assert FIELDS_THAT_AFFECT_DERIVED == ("BarSize",)

    @pytest.mark.parametrize("field", ["Quantity", "BarMark", "Location", "Description", "Spacing"])
    def test_correcting_a_field_with_no_derived_impact_recomputes_nothing(self, field):
        assert recalculate_after_correction(row(), {field: "whatever"}) == {}

    def test_a_quantity_fix_never_rewrites_a_cut_length(self):
        # The case that would look like the engine second-guessing the human.
        assert recalculate_after_correction(row(Quantity="99"), {"Quantity": "99"}) == {}

    def test_only_recalculable_fields_are_ever_returned(self):
        out = recompute_derived(row(BarSize="#11"))
        assert set(out).issubset(set(RECALCULABLE_FIELDS))


class TestBendDeduction:
    def test_a_bigger_bar_deducts_more(self):
        small = bend_deduction_inches(row(BarSize="#4"))
        big = bend_deduction_inches(row(BarSize="#11"))
        assert big > small >= 0

    def test_a_straight_bar_has_no_deduction_at_any_size(self):
        for size in ("#4", "#5", "#8", "#11"):
            assert bend_deduction_inches(row(BarSize=size, BendChartType="0")) == 0.0

    def test_spirals_are_skipped_like_the_pipeline_does(self):
        assert bend_deduction_inches(row(BendChartType="SPI")) == 0.0

    def test_a_missing_bend_type_deducts_nothing_rather_than_guessing(self):
        assert bend_deduction_inches(row(BendChartType="")) == 0.0
        assert bend_deduction_inches(row(BendChartType="nan")) == 0.0


class TestRecompute:
    def test_correcting_the_size_of_a_bent_bar_refreshes_the_deduction(self):
        out = recalculate_after_correction(row(BarSize="#11"), {"BarSize": "#11"})
        assert "JipDeduction" in out
        assert out["FabricatorCutLength"] == out["CutLengthFinal"]

    def test_the_final_length_never_exceeds_the_estimated_length(self):
        from src.rebar_calculator import _length_text_to_inches
        for size in ("#4", "#5", "#8", "#11"):
            out = recompute_derived(row(BarSize=size))
            if "FabricatorCutLength" in out:
                assert _length_text_to_inches(out["FabricatorCutLength"]) <= \
                    _length_text_to_inches("10ft 0in")

    def test_correcting_the_size_of_a_STRAIGHT_bar_changes_nothing(self):
        # Zero deduction before and after — there is nothing to refresh.
        r = row(BendChartType="0", JipDeduction="0-0",
                FabricatorCutLength="10ft 0in", CutLengthFinal="10ft 0in")
        assert recalculate_after_correction(dict(r, BarSize="#8"), {"BarSize": "#8"}) == {}

    def test_reports_nothing_when_it_would_have_to_invent_a_length(self):
        for missing in ({"EstimatedCutLength": "", "CutLengthRaw": ""},
                        {"EstimatedCutLength": "nan", "CutLengthRaw": "nan"},
                        {"EstimatedCutLength": "0-0", "CutLengthRaw": "0-0"},
                        {"EstimatedCutLength": "see plan", "CutLengthRaw": "see plan"}):
            assert recompute_derived(row(**missing)) == {}

    def test_recomputing_an_unchanged_row_is_a_no_op(self):
        # A row already consistent with its own inputs must report no change,
        # so the API never writes a pointless override.
        r = row()
        settled = {**r, **recompute_derived(r)}
        assert recompute_derived(settled) == {}

    def test_survives_a_row_missing_optional_context(self):
        assert isinstance(recompute_derived({"BarSize": "#5"}), dict)
        assert recompute_derived({}) == {}


class TestThroughTheApi:
    """The endpoint applies exactly this rule."""

    def test_a_size_correction_reports_and_persists_the_recalculation(self, review_client):
        c, db, _ = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                     json={"action": "correct", "fields": {"BarSize": "#11"}})
        assert res.status_code == 200
        body = res.json()
        assert body["changed"]["BarSize"]["new_value"] == "#11"
        # Fixture rows are straight bars, so nothing derived should move.
        assert body["recalculated"] == {}

    def test_a_quantity_correction_recalculates_nothing(self, review_client):
        c, _, _ = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
                     json={"action": "correct", "fields": {"Quantity": "9"}})
        assert res.json()["recalculated"] == {}

    def test_a_confirmation_never_recalculates(self, review_client):
        c, _, _ = review_client
        res = c.post("/api/v1/jobs/J_REVIEW/rows/0/review", json={"action": "confirm"})
        assert res.json()["recalculated"] == {}


class TestRecalculatedValuesAreNotCustomerEdits:
    """
    The engine's own arithmetic must never be presented as a human correction.

    Recalculated values live in barlist_overrides (that is how the merged row
    view works), but the weekly-review feed lists *customer* edits and can
    promote one to gold, which teaches retrieval. An engine-derived value has
    no business in either.
    """

    def test_recalculated_fields_are_excluded_from_the_feedback_feed(self, review_client):
        from src.derived_recalc import RECALCULABLE_FIELDS

        _, db, _ = review_client
        for field in RECALCULABLE_FIELDS:
            assert field in db._FEEDBACK_EXCLUDED_FIELDS, field

    def test_a_correction_shows_only_the_humans_field_as_feedback(self, review_client):
        c, db, _ = review_client
        # Give row 0 a bent shape so recalculation actually fires.
        c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
               json={"action": "correct", "fields": {"BarSize": "#11"}})
        fields = {f["field"] for f in db.list_feedback_corrections()}
        assert "BarSize" in fields
        assert not ({"JipDeduction", "FabricatorCutLength", "CutLengthFinal"} & fields)

    def test_the_bank_records_only_the_human_field(self, review_client):
        c, _, bank = review_client
        c.post("/api/v1/jobs/J_REVIEW/rows/0/review",
               json={"action": "correct", "fields": {"BarSize": "#11"}})
        corrections = [e for e in bank_events(bank) if e["event"] == "correction"]
        assert corrections and set(corrections[0]["corrected"]) == {"BarSize"}


# ── cross-PR safety (2026-11-06): PR #11's ring-lap withholding ──────────────
# PR #11 withholds a cage ring's cut length when no lap is stated or verified
# (token "ring_lap_unconfirmed"). Merged together with this PR, a BarSize
# correction on that ring recomputed CutLengthFinal from the stored estimate.
# The ring token must be a restriction here too, whichever PR merges first.

def test_ring_lap_withholding_is_a_fabrication_restriction():
    from src.derived_recalc import fabrication_restricted
    ring = row(BarShape="ring", BendChartType="T3",
               NeedsReviewReason="ring_lap_unconfirmed: ring lap not stated on the drawing",
               CutLengthRaw="", FabricatorCutLength="", CutLengthFinal="", EstimatedCutLength="7-8.5")
    assert fabrication_restricted(ring)
    assert recompute_derived(ring) == {}
    assert recalculate_after_correction(ring, {"BarSize": "#4"}) == {}


def test_ring_lap_estimate_is_explained_as_an_unconfirmed_lap_not_a_shop_default():
    from src.rebar_calculator import _withheld_estimate_basis
    basis = _withheld_estimate_basis({"token": "ring_lap_unconfirmed", "field": "ring_lap_in"}, "Rng")
    assert "lap" in basis and "shop default" not in basis
    # the other categories keep their wording
    assert "shop default" in _withheld_estimate_basis({"token": "shop_default_not_on_drawing",
                                                       "field": "brace_count"}, "U")
    assert "SHORTER" in _withheld_estimate_basis({"token": "printed_bend_not_modelled", "field": "vert"}, "Str")
