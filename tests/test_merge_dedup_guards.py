from __future__ import annotations

from types import SimpleNamespace

from src.merge import is_dup
from src.pipeline import _bar_records_quality_score, _deduplicate_bars
from src.schema import StructureRecord


def test_structure_merge_requires_semantic_compatibility() -> None:
    a = StructureRecord(
        job_id="J",
        page_number=1,
        element_type="wall",
        element_label="Headwall A",
        location_ref="1/S1",
        evidence_text="HEADWALL A",
        bbox_xywh=(0, 0, 100, 100),
    )
    b = StructureRecord(
        job_id="J",
        page_number=1,
        element_type="wall",
        element_label="Headwall B",
        location_ref="2/S1",
        evidence_text="HEADWALL B",
        bbox_xywh=(10, 10, 100, 100),
    )

    assert is_dup(a, b) is False


def test_structure_merge_allows_same_structure_with_overlap() -> None:
    a = StructureRecord(
        job_id="J",
        page_number=1,
        element_type="headwall",
        element_label="Headwall",
        location_ref="1/S1",
        evidence_text="HEADWALL 1/S1",
        bbox_xywh=(0, 0, 100, 100),
    )
    b = StructureRecord(
        job_id="J",
        page_number=1,
        element_type="headwall",
        element_label="Headwall",
        location_ref="1/S1",
        evidence_text="HEADWALL 1/S1",
        bbox_xywh=(5, 5, 100, 100),
    )

    assert is_dup(a, b) is True


def test_bar_dedup_keeps_distinct_marks() -> None:
    bars = [
        SimpleNamespace(
            structure_label="Pad",
            structure_ref="1/S1",
            plan_view_ref=None,
            governing_detail_ref=None,
            section_ref=None,
            bar_mark="400",
            bar_size="#5",
            quantity="10",
            cut_length="8-0",
            spacing="12in",
            location="top mat",
            description="top mat @12in",
            needs_review=False,
            confidence=0.9,
            bbox_xywh=(0, 0, 10, 10),
        ),
        SimpleNamespace(
            structure_label="Pad",
            structure_ref="1/S1",
            plan_view_ref=None,
            governing_detail_ref=None,
            section_ref=None,
            bar_mark="401",
            bar_size="#5",
            quantity="10",
            cut_length="8-0",
            spacing="12in",
            location="top mat",
            description="top mat @12in",
            needs_review=False,
            confidence=0.8,
            bbox_xywh=(0, 0, 10, 10),
        ),
    ]

    deduped = _deduplicate_bars(bars)
    assert len(deduped) == 2


def test_bar_dedup_collapses_exact_duplicates() -> None:
    bars = [
        SimpleNamespace(
            structure_label="Pad",
            structure_ref="1/S1",
            plan_view_ref=None,
            governing_detail_ref=None,
            section_ref=None,
            bar_mark="400",
            bar_size="#5",
            quantity="10",
            cut_length="8-0",
            spacing="12in",
            location="top mat",
            description="top mat @12in",
            needs_review=True,
            confidence=0.4,
            bbox_xywh=None,
        ),
        SimpleNamespace(
            structure_label="Pad",
            structure_ref="1/S1",
            plan_view_ref=None,
            governing_detail_ref=None,
            section_ref=None,
            bar_mark="400",
            bar_size="#5",
            quantity="10",
            cut_length="8-0",
            spacing="12in",
            location="top mat",
            description="top mat @12in",
            needs_review=False,
            confidence=0.9,
            bbox_xywh=(0, 0, 10, 10),
        ),
    ]

    deduped = _deduplicate_bars(bars)
    assert len(deduped) == 1
    assert deduped[0].confidence == 0.9


def test_quality_score_prefers_cleaner_larger_result() -> None:
    region = [
        SimpleNamespace(bar_mark="auto", needs_review=False),
        SimpleNamespace(bar_mark="auto", needs_review=False),
        SimpleNamespace(bar_mark="auto", needs_review=False),
        SimpleNamespace(bar_mark="auto", needs_review=False),
        SimpleNamespace(bar_mark="auto", needs_review=False),
    ]
    whole = [
        SimpleNamespace(bar_mark="400", needs_review=False),
        SimpleNamespace(bar_mark="401", needs_review=False),
        SimpleNamespace(bar_mark="402", needs_review=False),
        SimpleNamespace(bar_mark="403", needs_review=False),
    ]

    assert _bar_records_quality_score(region) > _bar_records_quality_score(whole)
