"""Physical identity guards for the real table-family reconciliation helper."""
from types import SimpleNamespace

import pytest

from src.pipeline import _dedup_table_family_rows
from src.schema import BarRecord


def row(source, ref="HEADWALL A", label="Headwall A", **changes):
    values = dict(job_id="J", page_number=1, structure_key="page_1",
                  structure_ref=ref, structure_label=label, bar_mark="500",
                  bar_size="#5", quantity="12", table_family="C",
                  family_source=source, evidence_text=f"{source} evidence")
    values.update(changes)
    return BarRecord(**values)


def assert_survive(rows):
    actual = _dedup_table_family_rows(rows)
    assert len(actual) == len(rows)
    assert all(a is b for a, b in zip(actual, rows))


def test_same_page_different_structures_both_survive():
    table = row("table_family")
    section = row("section_callout", ref="HEADWALL B", label="Headwall B")
    actual = _dedup_table_family_rows([table, section])
    assert len(actual) == 2, "Headwall A's table row must not be suppressed by Headwall B's section row"
    assert actual[0] is table and actual[1] is section


@pytest.mark.parametrize("reverse", [False, True])
def test_same_structure_reconciles_regardless_of_order(reverse):
    table, section = row("table_family"), row("section_callout")
    rows = [table, section][::-1] if reverse else [table, section]
    before = section.model_dump()
    actual = _dedup_table_family_rows(rows)
    assert len(actual) == 1 and actual[0] is section
    assert section.model_dump() == before


@pytest.mark.parametrize("changes", [{"table_family": "D"}, {"bar_size": "#6"}])
def test_different_family_or_size_survives(changes):
    assert_survive([row("table_family"), row("section_callout", **changes)])


@pytest.mark.parametrize("ref", [None, "", "unknown", "auto", "none", "nan", "N/A",
                                      "Cage", "TYPICAL SECTION", "Plan View", "Detail 1/S3",
                                      "1/S3", "SECTION A", "CASE 1", "D89A",
                                      "Headwall D89a Cal Trans Standard 2025"])
def test_ambiguous_reference_is_preserved_even_with_matching_labels(ref):
    assert_survive([row("table_family", ref=ref), row("section_callout", ref=ref)])


@pytest.mark.parametrize("source", ["table_family", "section_callout"])
def test_one_missing_reference_is_preserved(source):
    rows = [row("table_family"), row("section_callout")]
    for r in rows:
        if r.family_source == source:
            r.structure_ref = None
    assert_survive(rows)


def test_same_reference_with_conflicting_labels_is_preserved():
    assert_survive([row("table_family"), row("section_callout", label="Headwall B")])


def test_shared_standard_plan_does_not_merge_distinct_structures():
    assert_survive([
        row("table_family", governing_detail_ref="D89A", source_details="standard plan D89A"),
        row("section_callout", ref="HEADWALL B", label="Headwall B",
            governing_detail_ref="D89A", source_details="standard plan D89A"),
    ])


def test_same_structure_different_observation_sources_still_reconciles():
    # Region/crop attributes are fixture-only observation metadata; BarRecord
    # itself does not have these fields. They must not become physical keys.
    table = SimpleNamespace(**row("table_family").model_dump(), region_id="left", crop_id="crop1")
    section = SimpleNamespace(**row("section_callout").model_dump(), region_id="right", crop_id="crop2")
    assert _dedup_table_family_rows([table, section]) == [section]


@pytest.mark.parametrize("changes", [{"page_number": 2}, {"job_id": "OTHER"}])
def test_document_scope_is_not_crossed(changes):
    assert_survive([row("table_family"), row("section_callout", **changes)])


def test_normalizes_case_and_surrounding_whitespace_only():
    table = row("table_family", ref=" HEADWALL A ", label=" headwall a ",
                bar_size=" #5 ", table_family=" c ")
    section = row("section_callout")
    assert _dedup_table_family_rows([table, section]) == [section]


def test_does_not_broaden_bar_size_equivalence():
    assert_survive([row("table_family", bar_size="# 5"), row("section_callout")])


@pytest.mark.parametrize("ref", ["HEADWALL A", "VAULT 2", "AHU-3", "SWBD2A"])
def test_explicit_instance_reference_without_label_can_reconcile(ref):
    table, section = row("table_family", ref=ref, label=None), row("section_callout", ref=ref, label=None)
    assert _dedup_table_family_rows([table, section]) == [section]


def test_missing_label_does_not_bridge_conflicting_identity():
    assert_survive([row("table_family", label=None), row("section_callout")])


@pytest.mark.parametrize("changes", [{"table_family": None}, {"bar_size": None}])
def test_missing_family_or_size_cannot_establish_duplicate(changes):
    assert_survive([row("table_family", **changes), row("section_callout", **changes)])


def test_two_table_observations_do_not_suppress_each_other():
    assert_survive([row("table_family"), row("table_family")])
