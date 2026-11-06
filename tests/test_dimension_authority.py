"""Dimension authority slice 1: DESIGN / MARKUP / APPROVED_REVISION / UNKNOWN, kept apart
from provenance (OBSERVED...) and resolution (RESOLVED / CONFLICT / UNRESOLVED)."""
from __future__ import annotations

import copy
import json

import pytest

from src.dimension_authority import (
    APPROVED_REVISION, CONFLICT, DESIGN, MARKUP, RESOLVED, UNKNOWN, UNRESOLVED,
    _candidate, apply_authority, resolve_field,
)
from tests.test_rect_cage_engine import G07_INPUTS, G07_PARAMS, _final, _routed

MARKUP_5_3 = {"verbatim": "5ft 3in", "authority": MARKUP,
              "source_ref": "red markup arrow, elevation (estimator annotation)"}


def _r(*cands, accepted=None):
    return resolve_field("cage_length_ft", [_candidate(v, m, "t") for v, m in cands], accepted)


# ── resolution rules ───────────────────────────────────────────────────────

def test_design_dimension_governs():
    r = _r((5.0, {"authority": DESIGN, "source_ref": "S2.1 elevation"}))
    assert (r["resolution"], r["governing"], r["authority"], r["value"]) == (RESOLVED, True, DESIGN, 5.0)


def test_markup_alone_is_provisional_not_governing():
    r = _r((5.25, MARKUP_5_3))
    assert (r["resolution"], r["governing"], r["provisional"], r["value"]) == (UNRESOLVED, False, True, 5.25)


def test_markup_never_overrides_design():
    r = _r((5.25, MARKUP_5_3), (5.0, {"authority": DESIGN, "source_ref": "S2.1"}))
    assert (r["resolution"], r["value"], r["authority"]) == (RESOLVED, 5.0, DESIGN)
    assert "differing candidates kept" in r["why"] and len(r["candidates"]) == 2


def test_approved_revision_governs_over_design_only_when_verified():
    rev = {"authority": APPROVED_REVISION, "approval_ref": "RFI-012 response 2026-09-30"}
    # A cited approval_ref alone is a claim (slice 2): design still governs.
    r = _r((5.0, {"authority": DESIGN}), (5.25, rev))
    assert (r["value"], r["authority"]) == (5.0, DESIGN)
    # Verified by an authorized reviewer → the revision governs.
    out, rep = apply_authority({"cage_length_ft": 5.0, "_authority": {"cage_length_ft": {"authority": DESIGN}},
                                "_candidates": {"cage_length_ft": [{"value": 5.25, **rev}]},
                                "_verified_approvals": {"cage_length_ft": {"approval_ref": "RFI-012 response 2026-09-30",
                                                                           "verified_by": "PM J.D."}}},
                               ["cage_length_ft"], [])
    r = rep["cage_length_ft"]
    assert (r["resolution"], r["value"], r["approval_ref"]) == (RESOLVED, 5.25, "RFI-012 response 2026-09-30")


def test_claimed_revision_without_approval_is_provisional():
    r = _r((5.25, {"authority": APPROVED_REVISION, "source_ref": "revision cloud"}))
    assert (r["resolution"], r["governing"], r["provisional"]) == (UNRESOLVED, False, True)
    assert "without a cited approval" in r["candidates"][0]["note"]
    # ...and it cannot beat a design value either
    r = _r((5.0, {"authority": DESIGN}), (5.25, {"authority": APPROVED_REVISION}))
    assert (r["value"], r["authority"]) == (5.0, DESIGN)


def test_conflicting_values_pick_nothing():
    r = _r((5.25, MARKUP_5_3), (4.5, {"authority": MARKUP, "source_ref": "second markup"}))
    assert (r["resolution"], r["value"]) == (CONFLICT, None) and len(r["candidates"]) == 2
    r = _r((5.0, {"authority": DESIGN}), (6.0, {"authority": DESIGN}))
    assert r["resolution"] == CONFLICT


def test_missing_metadata_is_unknown_and_never_promoted():
    r = _r((5.25, None))
    assert (r["authority"], r["resolution"], r["governing"]) == (UNKNOWN, RESOLVED, True)


def test_explicit_acceptance_resolves_a_markup_without_promoting_it():
    r = _r((5.25, MARKUP_5_3), accepted={"value": 5.25, "accepted_by": "detailer W.M.", "note": "per Dane call"})
    assert (r["resolution"], r["authority"], r["accepted_by"]) == (RESOLVED, MARKUP, "detailer W.M.")
    r = _r((5.25, MARKUP_5_3), accepted={"value": 5.25})          # no named acceptor → not accepted
    assert r["resolution"] == UNRESOLVED


def test_required_conflict_refuses_and_optional_conflict_is_dropped():
    dims = {"cage_length_ft": 5.25, "_authority": {"cage_length_ft": MARKUP_5_3},
            "_candidates": {"cage_length_ft": [{"value": 4.5, "authority": MARKUP}]}}
    with pytest.raises(ValueError, match="CONFLICT"):
        apply_authority(dims, ["cage_length_ft"], ["cage_length_ft"])
    out, rep = apply_authority(dict(dims), ["cage_length_ft"], [])
    assert "cage_length_ft" not in out and rep["cage_length_ft"]["resolution"] == CONFLICT


# ── through PRO (rectangular G07) ──────────────────────────────────────────

def _g07_with_length(meta):
    p = copy.deepcopy(G07_PARAMS)
    p["cage_length"] = meta
    return _routed(p)


def test_g07_red_markup_is_observed_markup_unresolved_and_not_approval_ready():
    by = _g07_with_length(MARKUP_5_3)
    v = by["S600"]
    pv = v.classic_engine_row["provenance"]["cage_length_ft"]
    assert (pv["class"], pv["authority"], pv["resolution"], pv["provisional"]) == ("OBSERVED", MARKUP, UNRESOLVED, True)
    assert pv["candidates"][0]["verbatim"] == "5ft 3in"                 # still visible to the detailer
    da = v.classic_engine_row["dimension_authority"]
    assert da["approval_ready"] is False and "cage_length_ft" in da["blocking"]
    for r in by.values():                                               # every row flagged, math unchanged
        assert r.needs_review and "unresolved: cage_length_ft" in r.needs_review_reason
    # The engine's numbers stay in the payload; the markup length (and the clears
    # deferred to 1/S3.1) are not offered as a cut length (2026-11-06).
    assert v.classic_engine_row["row"]["length_in"] == 57.0 and by["400"].quantity == "7"
    assert v.cut_length_final is None and v.classic_engine_row["fabrication_withheld"]["token"] == "unverified_dimension"


def test_g07_design_value_beats_the_markup():
    by = _g07_with_length({"verbatim": "5'-0\"", "authority": DESIGN, "source_ref": "S2.1 elevation",
                           "candidates": [MARKUP_5_3]})
    pv = by["S600"].classic_engine_row["provenance"]["cage_length_ft"]
    assert (pv["authority"], pv["value"], len(pv["candidates"])) == (DESIGN, 5.0, 2)
    v = by["S600"]
    assert v.classic_engine_row["row"]["length_in"] == 54.0              # 60 - 3 - 3
    # The design length governs, but G07's end clears are deferred to the missing
    # 1/S3.1, so the verticals still carry no cut length (2026-11-06).
    w = v.classic_engine_row["fabrication_withheld"]
    assert v.cut_length_final is None and w["field"] == "top_clear_in" and "cage_length_ft" not in w["fields"]


def test_g07_conflicting_lengths_produce_no_fabrication_rows():
    by = _g07_with_length({"verbatim": "5ft 3in", "authority": MARKUP, "source_ref": "red markup",
                           "candidates": [{"verbatim": "4'-6\"", "authority": MARKUP, "source_ref": "pencil note"}]})
    assert not any(r.classic_engine_row for r in by.values())           # refused: nothing chosen


@pytest.mark.skipif(not G07_INPUTS.exists(), reason="G07 blind package not present")
def test_g07_locked_fixture_maps_its_markup_evidence_to_markup_authority():
    g = json.loads(G07_INPUTS.read_text())
    f = g["scenarios"][0]["fields"]
    dims = {k: v["value"] for k, v in f.items() if v["class"] != "ENGINE_DEFAULT" and v["value"] is not None}
    cmap = {"DRAWING_OBSERVED": "OBSERVED", "DRAWING_INFERRED": "INFERRED", "UNRESOLVED": "UNRESOLVED"}
    dims["_provenance"] = {k: cmap.get(f[k]["class"], "OBSERVED") for k in dims}
    # Fixture evidence that names a markup becomes MARKUP; nothing is promoted to DESIGN.
    dims["_authority"] = {k: {"authority": MARKUP, "source_ref": f[k]["evidence"][:120]}
                          for k in dims if k != "_provenance" and "markup" in f[k]["evidence"].lower()}
    assert list(dims["_authority"]) == ["cage_length_ft"]
    by = _final({"structure_label": "Square pier cage", "structure_ref": "P", "page_number": 1,
                 "caltrans_params": {"plan_code": "CAGE_RECTANGULAR", **dims}, "dimensions": {}, "rebar_callouts": []})
    v = by["S600"]
    pv = v.classic_engine_row["provenance"]["cage_length_ft"]
    assert (pv["class"], pv["authority"], pv["resolution"]) == ("OBSERVED", MARKUP, UNRESOLVED)
    assert v.classic_engine_row["row"]["length_in"] == 57.0 and by["400"].classic_engine_row["row"]["length_in"] == 102.0
    assert v.cut_length_final is None                                   # markup length: withheld (2026-11-06)
    assert v.classic_engine_row["dimension_authority"]["approval_ready"] is False


def test_legacy_inputs_still_run_but_are_not_approval_ready():
    from src.cage_engine import solve_circular_cage
    rows = solve_circular_cage(dict(cage_depth_ft=10, hole_diameter_ft=2.5, vert_bar_size="#4", vert_count=18,
                                    top_clear_in=2, bot_clear_in=3, cover_in=3, transverse_type="Spiral",
                                    ring_bar_size="#4", ring_spacing_in=3, spiral_end_turns=1.5))
    v = rows[0]["classic_engine_row"]
    assert v["row"]["length_in"] == 115.0 and not rows[0].get("needs_review")   # behaviour unchanged
    da = v["dimension_authority"]
    assert da["approval_ready"] is False and "cage_depth_ft" in da["unknown_authority"] and not da["blocking"]
