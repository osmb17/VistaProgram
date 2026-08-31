"""
Drawing provenance preservation (Track B5.5).

The plan workspace can only highlight a bar on the sheet when the final row
kept the pixel box the VLM returned for its callout. These tests lock that
carry-through in place, end to end, through the real functions:

    callout {row_bbox}
      -> callout normalization / merge      (bar_takeoff)
      -> deterministic bar rows             (rebar_calculator)
      -> BarRecord.bbox_xywh                (bar_takeoff)
      -> barlist.csv "BBox"                 (export)

They also pin the rules that must NOT change: a synthesized bar never gets a
box, and a merge with two different boxes never invents a third or silently
adopts the lower-priority one.

Context: a corpus audit found final-row bbox coverage fell from ~95% (Mar 6-21
runs) to ~30% (Mar 22 onward). The cause is upstream — the archetype prompt
asks for row_bbox in one soft line where the legacy prompt spent ten with
minimum sizes, and cached responses show the model answering `null` 625 times
against 401 real boxes. The path below is not where it is lost, and these
tests exist so it stays that way.
"""

from __future__ import annotations

import csv
import io
from typing import Any, Dict

import pytest

from src.bar_takeoff import (
    _ensure_callout_audit_fields,
    _merge_callout_with_candidate,
    _parse_row_bbox,
    convert_barlist_to_records,
)
from src.export import export_bar_takeoff


BOX = [110, 325, 700, 45]
OTHER_BOX = [900, 40, 120, 30]


def _entry(**bar_over: Any) -> Dict[str, Any]:
    """One calculator entry holding a single, otherwise-valid bar row."""
    bar: Dict[str, Any] = {
        "bar_mark": "500",
        "bar_size": "#5",
        "quantity": 6,
        "length": "8ft 0in",
        "spacing": "12in",
        "location": "top mat",
        "bar_shape": "straight",
        "bend_type": "straight",
        "evidence_text": '#5 @ 12" O.C. E.W.',
    }
    bar.update(bar_over)
    return {
        "structure_ref": "S3",
        "structure_label": "Concrete Pad",
        "structure_dimensions": "10ft 0in x 12ft 0in",
        "bars": [bar],
    }


def _records(entry: Dict[str, Any]):
    return convert_barlist_to_records([entry], job_id="J1", page_number=7)


# ── parsing ────────────────────────────────────────────────────────────────

class TestParse:
    def test_accepts_the_shapes_the_model_actually_returns(self):
        assert _parse_row_bbox([110, 325, 700, 45]) == (110, 325, 700, 45)
        assert _parse_row_bbox((110, 325, 700, 45)) == (110, 325, 700, 45)
        # Floats truncate toward zero rather than rounding. Pinned because a
        # box is a region, not a measurement — a 1px edge shift is harmless,
        # but silently changing the convention would shift every highlight.
        assert _parse_row_bbox([110.6, 325.2, 700.0, 45.0]) == (110, 325, 700, 45)

    @pytest.mark.parametrize("raw", [None, [], [1, 2, 3], "see plan", {"x": 1}])
    def test_refuses_to_invent_a_box(self, raw):
        assert _parse_row_bbox(raw) is None


# ── carry-through ──────────────────────────────────────────────────────────

class TestCarryThrough:
    def test_row_bbox_reaches_the_final_record(self):
        rec = _records(_entry(row_bbox=BOX))[0]
        assert rec.bbox_xywh == (110, 325, 700, 45)
        assert rec.page_number == 7

    def test_reaches_the_exported_csv_in_the_documented_format(self, tmp_path):
        export_bar_takeoff(_records(_entry(row_bbox=BOX)), tmp_path)
        row = next(csv.DictReader(io.StringIO((tmp_path / "barlist.csv").read_text())))
        assert row["BBox"] == "110,325,700,45"
        assert row["PageNumber"] == "7"

    def test_an_already_parsed_bbox_field_is_honoured_too(self):
        # Some upstream paths hand the calculator bbox_xywh rather than row_bbox.
        rec = _records(_entry(bbox_xywh=BOX))[0]
        assert rec.bbox_xywh == (110, 325, 700, 45)

    def test_a_row_without_a_box_is_still_a_valid_row(self):
        rec = _records(_entry())[0]
        assert rec.bbox_xywh is None
        # Everything an estimator needs is still there — the row is not
        # degraded, it just cannot be pointed at on the sheet.
        assert rec.page_number == 7
        assert rec.bar_size == "#5"
        assert rec.quantity == "6"
        assert rec.evidence_text

    def test_missing_box_exports_as_empty_not_as_a_string_none(self, tmp_path):
        export_bar_takeoff(_records(_entry()), tmp_path)
        row = next(csv.DictReader(io.StringIO((tmp_path / "barlist.csv").read_text())))
        assert row["BBox"] in ("", None)


class TestBboxDoesNotDisturbTheBar:
    """The only observable difference a box makes is the box."""

    SEMANTIC = (
        "bar_mark", "bar_size", "quantity", "length", "spacing", "location",
        "bar_shape", "bend_type", "dim_a", "dim_b", "dim_c", "dim_g",
        "cut_length", "cut_length_raw", "cut_length_final",
        "estimated_cut_length", "fabricator_cut_length", "jip_deduction",
        "needs_review", "needs_review_reason", "confidence",
    )

    def test_every_semantic_field_is_identical_with_and_without_a_box(self):
        with_box = _records(_entry(row_bbox=BOX))
        without = _records(_entry())
        assert len(with_box) == len(without) == 1
        for field in self.SEMANTIC:
            assert getattr(with_box[0], field) == getattr(without[0], field), field


# ── merge rules ────────────────────────────────────────────────────────────

class TestMergeRules:
    def _callout(self, **over: Any) -> Dict[str, Any]:
        base = {
            "bar_size": "#5",
            "quantity": 6,
            "spacing": "12in",
            "location": "top mat",
            "evidence_text": '#5 @ 12" O.C.',
            "resolved_from_source": "primary_extraction",
        }
        base.update(over)
        return _ensure_callout_audit_fields(base)

    def test_case_a_one_side_has_a_box_so_the_merge_keeps_it(self):
        merged, _, _ = _merge_callout_with_candidate(
            self._callout(), self._callout(row_bbox=BOX, resolved_from_source="legend_row_recovery"),
        )
        assert merged["row_bbox"] == BOX

    def test_case_b_identical_boxes_merge_to_the_one_box(self):
        merged, _, _ = _merge_callout_with_candidate(
            self._callout(row_bbox=BOX), self._callout(row_bbox=list(BOX)),
        )
        assert merged["row_bbox"] == BOX

    def test_case_c_conflicting_boxes_never_produce_an_invented_third(self):
        merged, _, _ = _merge_callout_with_candidate(
            self._callout(row_bbox=BOX),
            self._callout(row_bbox=OTHER_BOX, resolved_from_source="legend_row_recovery"),
        )
        # It must be one of the two real observations — never an average, a
        # union, or a box from somewhere else.
        assert merged["row_bbox"] in (BOX, OTHER_BOX)

    def test_case_c_the_established_row_keeps_its_own_location(self):
        # The merge has a defined primary; the box follows it rather than
        # being reassigned by arrival order.
        merged, _, _ = _merge_callout_with_candidate(
            self._callout(row_bbox=BOX),
            self._callout(row_bbox=OTHER_BOX, resolved_from_source="legend_row_recovery"),
        )
        assert merged["row_bbox"] == BOX

    def test_both_observations_survive_as_source_evidence(self):
        # Multiple evidence regions are already representable: each entry in
        # source_evidence carries its own bbox_xywh. This is what a future
        # multi-region UI would read.
        merged, _, _ = _merge_callout_with_candidate(
            self._callout(row_bbox=BOX),
            self._callout(row_bbox=OTHER_BOX, resolved_from_source="legend_row_recovery"),
        )
        boxes = [
            list(e["bbox_xywh"]) for e in merged["source_evidence"] if e.get("bbox_xywh")
        ]
        assert BOX in boxes and OTHER_BOX in boxes

    def test_merging_two_boxless_callouts_stays_boxless(self):
        merged, _, _ = _merge_callout_with_candidate(self._callout(), self._callout())
        assert not merged.get("row_bbox")


class TestSynthesizedRows:
    def test_a_synthesized_bar_is_never_given_a_box(self):
        """
        Deterministic shop extras (standees, keyed families) appear on no
        drawing. They may carry page and evidence context, but a box would
        claim a drawing location that does not exist.
        """
        from src.bar_takeoff import _synthesize_family_rows

        rows = _synthesize_family_rows(
            'MK 401 "A" BARS, 12 #4 VERTICAL',
            "Pier", "S4",
            [{"quantity": 12, "bar_size": "#4", "dim_b": "4ft 0in"}],
            {"A": {"bar_size": "#4", "spacing": "12in", "bar_marks": ["401"]}},
        )
        for row in rows:
            assert row.get("row_bbox") is None

    def test_a_synthesized_row_reaching_the_record_has_no_box(self):
        rec = _records(_entry(row_bbox=None, family_source="synthesized"))[0]
        assert rec.bbox_xywh is None


class TestPromptStillAsksForABox:
    """
    The measured weak point. Coverage is set almost entirely by whether the
    model answers row_bbox, so the instruction asking for it is load-bearing
    infrastructure for the plan workspace, not prose. These tests do not
    change the prompts; they stop the request from quietly disappearing.
    """

    def _bbox_section(self) -> str:
        from src.prompts_bar_takeoff_archetypes import BASE_BAR_TAKEOFF_PROMPT

        assert "=== BOUNDING BOX (row_bbox) ===" in BASE_BAR_TAKEOFF_PROMPT
        return BASE_BAR_TAKEOFF_PROMPT.split("=== BOUNDING BOX (row_bbox) ===")[1]

    def test_the_archetype_prompt_asks_for_a_row_bbox(self):
        from src.prompts_bar_takeoff_archetypes import BASE_BAR_TAKEOFF_PROMPT

        assert '"row_bbox"' in BASE_BAR_TAKEOFF_PROMPT
        assert "row_bbox" in self._bbox_section()

    def test_it_states_the_coordinate_contract_the_pipeline_consumes(self):
        # Boxes are pixels of the image actually sent, which may be a region
        # crop; region_splitter.translate_bar_bboxes shifts them to full-page
        # afterwards. A prompt saying "the page" would corrupt every crop.
        section = self._bbox_section()
        assert "[x, y, w, h]" in section
        assert "THIS image" in section
        assert "top-left" in section

    def test_it_still_permits_null_rather_than_a_guessed_box(self):
        # A model that cannot see the callout must say so. Forcing a box would
        # trade missing highlights for wrong ones, which is worse.
        assert "null" in self._bbox_section()

    def test_it_forbids_falling_back_to_the_whole_detail(self):
        # The failure mode that would make coverage look good and be useless.
        section = self._bbox_section().lower()
        assert "whole detail" in section or "whole structure" in section
