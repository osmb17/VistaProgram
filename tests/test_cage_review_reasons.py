"""Review reasons reach the barlist record (dispatcher → calculator).

The dispatcher used to write extraction problems under ``review_reason`` while
the calculator carries only ``needs_review_reason`` onto the record, so rows
were flagged without saying why. These tests pin the explanation end to end
and prove that the fix changes review text only — never fabrication.
"""
from __future__ import annotations

import copy

from src.parametric_dispatcher import _with_review_reason
from tests.test_dimension_authority_extraction import CIRC
from tests.test_main_vision_authority import RECT, _main_vision, _vision_struct, _with
from tests.test_rect_cage_engine import G07_PARAMS

REJECTED = "reviewer decision in model output rejected"
FAB_FIELDS = ("bar_mark", "bar_size", "quantity", "spacing", "shape_type", "bar_shape", "bend_type",
              "bend_chart_type", "dim_a", "dim_b", "dim_c", "dim_g", "hook_left", "hook_right",
              "hoop_od_in", "lap_length_in", "estimated_cut_length", "fabricator_cut_length", "jip_deduction")


def _schema(params, problems=(), conflicts=()):
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    struct = {"structure_label": "Square pier" if "cage_length" in params else "DRILLED PIER FOOTING",
              "structure_ref": "P", "page_number": 1, "dimensions": {}, "rebar_callouts": []}
    stub = lambda _s, _a: {"params": copy.deepcopy(params), "problems": list(problems),
                           "conflicts": list(conflicts), "needs_review": bool(problems or conflicts)}
    out = apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None, param_extractor=stub)
    return {r.bar_mark: r for r in convert_barlist_to_records(
        copy.deepcopy(generate_full_barlist(copy.deepcopy(out))), "t", 1)}


def _fab(by):
    """Everything the shop fabricates from, per mark — review text excluded."""
    return {m: ({f: getattr(r, f, None) for f in FAB_FIELDS},
                r.classic_engine_row["row"], r.classic_engine_row["weight_lb"])
            for m, r in by.items()}


def _rejected_params():
    red = {"verbatim": "5'-3\"", "authority": "MARKUP", "source_ref": "red handwritten",
           "accepted_by": "Model", "approval_verified": True}
    p = _with(RECT, "cage_length", red)
    p["_accepted"] = {"cage_length_ft": {"value": 5.25, "accepted_by": "Model"}}
    p["_verified_approvals"] = {"cage_length_ft": {"approval_ref": "REV 9", "verified_by": "Model"}}
    return p


def test_rejected_model_reviewer_decisions_are_explained_on_every_record():
    by, struct, _ = _main_vision(_vision_struct(_rejected_params()))
    rejected = struct["cage_params_extraction"]["rejected_reviewer_keys"]
    assert len(rejected) == 4
    for r in by.values():
        assert r.needs_review is True
        assert "cage params from main Vision" in r.needs_review_reason
        assert r.needs_review_reason.count(REJECTED) == 4
        for key in rejected:
            assert key in r.needs_review_reason


def test_engine_review_reasons_are_kept_ahead_of_dispatcher_reason():
    # Same markup length on both sides: a MARKUP length now adds the engine's own
    # unverified_dimension withholding reason, which belongs to both runs.
    red = {"verbatim": "5'-3\"", "authority": "MARKUP", "source_ref": "red handwritten"}
    clean, _, _ = _main_vision(_vision_struct(_with(RECT, "cage_length", red)))
    flagged, _, _ = _main_vision(_vision_struct(_rejected_params()))
    # Drawing-evidence tokens (cage rows carry evidence since this change) are
    # appended after every other reason; the ordering under test is engine
    # reasons ahead of the dispatcher's, so they are set aside here.
    ev_tokens = ("engine_row_evidence_location_unavailable", "engine_row_evidence_unavailable",
                 "engine_row_evidence_ambiguous", "engine_row_evidence_page_mismatch")

    def _strip(reason):
        for t in ev_tokens:
            reason = reason.replace(t, "")
        return " ".join(reason.split())

    for m, r in flagged.items():
        engine = _strip(clean[m].needs_review_reason)
        assert engine and _strip(r.needs_review_reason).startswith(engine)


def test_clean_cage_params_add_no_dispatcher_reason():
    by, struct, _ = _main_vision(_vision_struct(RECT))
    assert struct["cage_params_extraction"]["needs_review"] is False
    assert not any("cage params from main Vision" in (r.needs_review_reason or "") for r in by.values())


def test_schema_path_problems_and_conflicts_reach_records_rect_and_circular():
    for params in (G07_PARAMS, CIRC):
        by = _schema(params, problems=["cage_length: plan vs elevation differ"],
                     conflicts=["ring_od: section vs note"])
        assert by
        for r in by.values():
            assert r.needs_review is True
            assert "dims from schema param extraction with 1 problem(s)/1 conflict(s)" in r.needs_review_reason
            assert "cage_length: plan vs elevation differ" in r.needs_review_reason
            assert "ring_od: section vs note" in r.needs_review_reason


def test_review_reasons_do_not_change_fabrication_rows():
    assert _fab(_main_vision(_vision_struct(RECT))[0]) == _fab(_main_vision(_vision_struct(_rejected_params()))[0])
    for params in (G07_PARAMS, CIRC):
        assert _fab(_schema(params)) == _fab(_schema(params, problems=["p"], conflicts=["c"]))


def test_with_review_reason_preserves_prior_flag_and_text():
    row = {"quantity": 4, "needs_review": True, "needs_review_reason": "engine: x"}
    out = _with_review_reason(row, "dims — verify: p")
    assert out["needs_review"] is True and out["needs_review_reason"] == "engine: x | dims — verify: p"
    assert _with_review_reason(out, "dims — verify: p")["needs_review_reason"] == out["needs_review_reason"]
    assert _with_review_reason({"quantity": 4}, "r") == {"quantity": 4, "needs_review": True, "needs_review_reason": "r"}
    assert row["needs_review_reason"] == "engine: x"  # input not mutated
