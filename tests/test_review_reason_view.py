"""
GET /rows `_review_reason`: one summary line plus the whole note, split for display.

The PRO review panel shows `NeedsReviewReason` as one paragraph, which on a withheld cage
row runs 800-3,800 characters (withholding audit, 2026-11-14). The API now also serves the
same note split into clauses with a kind each, and a one-line summary, so the panel can
show one line and put the rest under "Details". Nothing is dropped: every clause of the
column is in `details`, verbatim and in order, and the column itself is served unchanged.

The notes below are written by hand in the shapes the pipeline writes (cage engine,
generic calculator, investigator). No job's values are used.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.review_reason_view import review_reason_view

# A withheld cage row as main writes it today: validator words, the rule's clause, the
# estimate note, engine notes, one `unresolved:` line per input, an investigator question.
G07_STYLE_TIE = " | ".join([
    "missing_or_bad_cut_length zero_length unverified_dimension: cover_in deferred to detail 9/S9, "
    "not in hand; tie_ear_in deferred to detail 9/S9, not in hand — cut length withheld until "
    "these dimensions are verified; count, size, spacing, shape and legs stay for review",
    "ESTIMATE / NOT FOR FABRICATION: 7-1 is the engine length built on unverified dimensions "
    "(cover_in, tie_ear_in); it may change once they are verified",
    "engine: closed tie emitted as T1/T2; per-leg chart mapping pending the bend chart",
    "unresolved: cover_in — governed by detail 9/S9, which is not in hand; company standard 3.0 "
    "used provisionally, not a verified design value",
    "company_standard: brace_leg_in — rack brace legs are a shop default",
    "investigation (conflict): Is the tie ear length set by detail 9/S9?",
])

# The same rule's clause as PR #56 writes it: `<token>: <plain sentence> — <the rule's why>`.
PLAIN_SENTENCE_TIE = (
    "unverified_dimension: Tie length on hold until the cover and tie ear length are verified"
    " — cover_in deferred to detail 9/S9, not in hand; tie_ear_in deferred to detail 9/S9, "
    "not in hand — cut length withheld until these dimensions are verified"
    " | ESTIMATE / NOT FOR FABRICATION: 7-1 is the engine length built on unverified dimensions"
)

# A generic-calculator row: space-separated tokens only, sorted.
GENERIC_TIE = ("geometry_basis_missing missing_or_bad_cut_length missing_or_bad_structure_dims "
               "placeholder_bar_mark run_length_not_on_view transverse_shape_not_drawn zero_length")


def _row(reason: str, **cols: str) -> dict:
    return {"NeedsReview": True, "NeedsReviewReason": reason, **cols}


# ── no note ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("reason", ["", "   ", "nan", None])
def test_a_row_with_no_note_has_no_view(reason):
    assert review_reason_view({"NeedsReview": False, "NeedsReviewReason": reason}) is None


# ── details: the whole note, clause by clause ────────────────────────────────

def test_details_keep_every_clause_verbatim_and_in_order():
    view = review_reason_view(_row(G07_STYLE_TIE))
    assert [d["text"] for d in view["details"]] == [
        "missing_or_bad_cut_length zero_length unverified_dimension: cover_in deferred to detail 9/S9, "
        "not in hand; tie_ear_in deferred to detail 9/S9, not in hand — cut length withheld until "
        "these dimensions are verified; count, size, spacing, shape and legs stay for review",
        "ESTIMATE / NOT FOR FABRICATION: 7-1 is the engine length built on unverified dimensions "
        "(cover_in, tie_ear_in); it may change once they are verified",
        "engine: closed tie emitted as T1/T2; per-leg chart mapping pending the bend chart",
        "unresolved: cover_in — governed by detail 9/S9, which is not in hand; company standard 3.0 "
        "used provisionally, not a verified design value",
        "company_standard: brace_leg_in — rack brace legs are a shop default",
        "investigation (conflict): Is the tie ear length set by detail 9/S9?",
    ]


@pytest.mark.parametrize("clause, kind", [
    ("missing_or_bad_cut_length zero_length printed_bend_not_modelled: spiral_end_hook: the drawing "
     "prints a bend", "withholding"),
    ("engineering_conflict: the tie does not fit the section", "withholding"),
    (GENERIC_TIE, "withholding"),
    ("ESTIMATE / NOT FOR FABRICATION: 3-11 is the developed length", "estimate"),
    ("unresolved: ring_lap_in — ring lap not on the drawing", "open_input"),
    ("company_standard: brace_count — rack braces are a shop default", "company_standard"),
    ("investigation (impossible): The 24\" hole cannot hold the cage", "question"),
    ("engine: spiral length = J x pi x OD pending the drawn chart", "engine"),
    ("engine review: structure type not set: 6 bars per mat used", "engine"),
    ("engine_row_evidence_ambiguous", "evidence"),
    ("spiral finishing turns: 1.5 each end (OBSERVED) engine_row_evidence_ambiguous", "evidence"),
    ("coordinate frame unresolved: page 3", "evidence"),
    ("clearance_approved: top clearance 3\" is not on the drawing; approved by u_1", "approval"),
    ("geometry_basis_missing missing_or_bad_cut_length placeholder_bar_mark zero_length", "checks"),
    ("263'-10 3/4\" exceeds the 60'-0\" mill stock length — needs a lap splice", "note"),
])
def test_each_clause_gets_a_kind(clause, kind):
    view = review_reason_view(_row(f"placeholder_bar_mark Bar read off the drawing | {clause}"))
    assert view["details"][1]["kind"] == kind


# ── summary: one line ────────────────────────────────────────────────────────

def test_summary_is_the_rule_and_its_reason_up_to_the_first_dash():
    view = review_reason_view(_row(G07_STYLE_TIE))
    assert view["summary"] == ("unverified_dimension: cover_in deferred to detail 9/S9, not in hand; "
                               "tie_ear_in deferred to detail 9/S9, not in hand")


def test_summary_is_the_plain_sentence_when_the_note_opens_with_one():
    view = review_reason_view(_row(PLAIN_SENTENCE_TIE))
    assert view["summary"] == ("unverified_dimension: Tie length on hold until the cover and tie ear "
                               "length are verified")


def test_summary_of_a_token_only_note_says_what_the_restriction_means():
    view = review_reason_view(_row("missing_structure_ref placeholder_bar_mark run_length_not_on_view"))
    assert view["summary"] == "run_length_not_on_view: the dimension the bar runs along is not on this view"


def test_summary_names_every_other_restriction_on_the_row():
    view = review_reason_view(_row(GENERIC_TIE))
    assert view["summary"] == ("run_length_not_on_view: the dimension the bar runs along is not on this view"
                               " (also: transverse_shape_not_drawn)")


def test_summary_names_a_restriction_from_a_later_clause():
    reason = ("missing_or_bad_cut_length zero_length ring_lap_unconfirmed: ring lap not confirmed"
              " | engineering_conflict: the 24\" hole is smaller than the cage")
    assert review_reason_view(_row(reason))["summary"] == (
        "ring_lap_unconfirmed: ring lap not confirmed (also: engineering_conflict)")


@pytest.mark.parametrize("reason, summary", [
    ("engine_row_evidence_ambiguous", "engine_row_evidence_ambiguous"),
    ("placeholder_bar_mark Switchboard pad: no PRO solver for its hooked double mat | engine: x",
     "placeholder_bar_mark Switchboard pad: no PRO solver for its hooked double mat"),
])
def test_summary_of_a_row_nothing_withholds_is_its_first_clause(reason, summary):
    assert review_reason_view(_row(reason))["summary"] == summary


# ── facts the panel never showed: ConflictSummary, FieldProvenanceJson why ──

def test_conflict_summary_and_provenance_reasons_join_the_details_without_values():
    prov = {"length": {"source": "withheld", "unused_calculation": "9-0",
                       "why": "the callout names 'TIES', but no shape was drawn or read"},
            "quantity": {"source": "printed", "value": 3, "evidence": "(3) #3 TIES"}}
    view = review_reason_view(_row(
        "missing_structure_ref placeholder_bar_mark pdf_comment_pending",
        ConflictSummary='PDF comment (reviewer, 20220816) not applied: "Make the bars 48 long"',
        FieldProvenanceJson=json.dumps(prov)))
    assert view["details"][1:] == [
        {"kind": "conflict", "text": 'PDF comment (reviewer, 20220816) not applied: "Make the bars 48 long"'},
        {"kind": "field", "text": "length: the callout names 'TIES', but no shape was drawn or read"},
    ]
    assert "9-0" not in json.dumps(view)            # an unused calculation is never shown as a value


@pytest.mark.parametrize("prov", ["{not json", "[1, 2]", '{"length": "drawn"}', "nan", "[" * 100_000],
                         ids=["not-json", "list", "entry-not-object", "nan", "too-deep"])
def test_unreadable_provenance_is_ignored(prov):
    # Any column can be overridden through PATCH /rows/{i}; /rows must still answer.
    view = review_reason_view(_row("pdf_comment_pending", FieldProvenanceJson=prov))
    assert [d["kind"] for d in view["details"]] == ["withholding"]


# ── GET /rows ────────────────────────────────────────────────────────────────

def _seed_job(tmp_out: Path, tmp_db: Path, job_id: str, rows: list) -> None:
    import csv

    from src.cnstruct_store import JobStore
    job_dir = tmp_out / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    with (job_dir / "barlist.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    store = JobStore(tmp_db)
    store.create_job(job_id=job_id, filename="seed.pdf", pdf_path=str(job_dir / "seed.pdf"),
                     out_dir=str(job_dir), model="claude-opus-5-5", ocr=False)
    store.update_job_status(job_id, "completed", message="seeded")


def test_rows_serve_the_review_reason_view_and_the_column_unchanged(client, tmp_out, tmp_db):
    base = {"PageNumber": 1, "BarMark": "", "BarSize": "#4", "Quantity": 6, "BarShape": "Tie",
            "CutLength": "", "CutLengthFinal": ""}
    _seed_job(tmp_out, tmp_db, "CN_TEST_review_view", [
        {**base, "BarMark": "400", "NeedsReview": True, "NeedsReviewReason": G07_STYLE_TIE},
        {**base, "BarMark": "401", "NeedsReview": False, "NeedsReviewReason": ""},
    ])
    rows = client.get("/api/v1/jobs/CN_TEST_review_view/rows").json()["rows"]
    assert rows[0]["NeedsReviewReason"] == G07_STYLE_TIE
    assert rows[0]["_review_reason"]["summary"] == (
        "unverified_dimension: cover_in deferred to detail 9/S9, not in hand; "
        "tie_ear_in deferred to detail 9/S9, not in hand")
    assert len(rows[0]["_review_reason"]["details"]) == 6
    assert rows[1]["_review_reason"] is None
