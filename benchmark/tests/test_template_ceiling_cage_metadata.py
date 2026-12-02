"""Template ceiling, direct lane: cage contract provenance metadata (2026-11-06). Offline, $0, synthetic.

The cage engines' contracts read provenance metadata from their dims: `_authority`
(who set a dimension: DESIGN / MARKUP / ...), `_governing` (a fact deferred to a
referenced detail that is not in hand), `_provenance`, `_evidence`, `_candidates`,
`_ambiguities`. The production bridge fills them from the model read. The direct
lane refused every one of them as an unknown input, so a curated fixture could not
say "this length is an estimator markup" or "cover is governed by a missing detail":
the engine ran those values as unattributed legacy inputs (authority UNKNOWN,
RESOLVED) and the lane reported nothing about it.

Now the metadata reaches the engine and the lane reports the engine's own verdict
(approval gate, provisional dimensions, missing governing details) next to the score.
Reviewer decisions (`_accepted`, `_verified_approvals`) grant governance, are stripped
by the dispatcher from solver dims, and stay refused. All values below are synthetic.
"""
from __future__ import annotations

import pytest

pytest.importorskip("fitz", reason="PRO pipeline deps not installed")

from benchmark.gauntlet import template_ceiling as TC  # noqa: E402
from benchmark.gauntlet.common import CAGE_CONTRACT_METADATA, CAGE_REVIEWER_KEYS, INPUT_MISSING  # noqa: E402

# Synthetic 2'-0" x 2'-0" pier, 6'-0" cage: 8 #5 longs, #3 ties @ 10".
RECT = {"section_width_in": 24.0, "section_depth_in": 24.0, "cage_length_ft": 6.0, "long_bar_size": "#5",
        "long_count": 8, "tie_bar_size": "#3", "tie_spacing_in": 10.0, "has_confinement_zone": 0}
NOTE = "FOR COVER AND HOOKS, SEE (2/S5.0)"
META = {
    "_authority": {"cage_length_ft": {"authority": "MARKUP", "source_ref": "synthetic red markup", "verbatim": "6ft"},
                   "section_width_in": {"authority": "DESIGN", "source_ref": "synthetic section", "verbatim": "2'-0\""}},
    "_governing": {"cover_in": {"ref": "2/S5.0", "note": NOTE}, "tie_ear_in": {"ref": "2/S5.0", "note": NOTE}},
    "_provenance": {"cage_length_ft": "OBSERVED"},
    "_evidence": {"cage_length_ft": "synthetic markup text"},
}


def _spec(inputs, plan="CAGE_RECTANGULAR", dims=None):
    return {"plan_code": plan, "label": "Square pier cage", "direct_inputs": dict(inputs),
            "direct_dims": dict(dims or {"length": "2ft 0in", "width": "2ft 0in"})}


def _rows(r):
    return sorted((p["mark"], p["size"], p["qty"], p["shape"], p["length"], tuple(sorted((p["legs"] or {}).items())))
                  for p in r["preds"])


def test_contract_metadata_is_accepted_not_refused_as_unknown():
    r = TC._direct_preds(_spec({**RECT, **META}))
    assert r.get("status") != INPUT_MISSING, r.get("unknown_inputs")
    assert r["preds"]


def test_metadata_never_changes_a_row():
    """Metadata never changes a value the engine computes. Since the rectangular
    unverified-dimension rule (PR #18) it may WITHHOLD a published length that
    rests on a MARKUP or a missing detail: then the length (and a straight row's
    leg B, which restates it) is blank, never a different number."""
    plain = TC._direct_preds(_spec(RECT))
    tagged = TC._direct_preds(_spec({**RECT, **META}))
    ident = lambda p: (p["mark"], p["size"], p["qty"], p["shape"])
    assert sorted(map(ident, plain["preds"])) == sorted(map(ident, tagged["preds"]))
    by_mark = {p["mark"]: p for p in tagged["preds"]}
    for p in plain["preds"]:
        t = by_mark[p["mark"]]
        if t["length"] is None and p["length"] is not None:              # withheld, not changed
            legs = {k: v for k, v in (p["legs"] or {}).items() if not (p["shape"] == "str" and k == "B")}
            assert (t["legs"] or {}) == legs, p["mark"]
        else:
            assert (t["length"], t["legs"]) == (p["length"], p["legs"]), p["mark"]


def test_markup_length_is_reported_provisional_and_blocks_approval():
    ec = TC._direct_preds(_spec({**RECT, **META}))["engine_contract"]
    assert ec["approval_ready"] is False
    assert "cage_length_ft" in ec["blocking"]
    assert ec["provisional"]["cage_length_ft"]["authority"] == "MARKUP"
    assert ec["provisional"]["cage_length_ft"]["resolution"] == "UNRESOLVED"


def test_missing_governing_detail_is_named_with_its_reference():
    ec = TC._direct_preds(_spec({**RECT, **META}))["engine_contract"]
    refs = {d["field"]: d["governing_ref"] for d in ec["missing_governing_details"]}
    assert refs == {"cover_in": "2/S5.0", "tie_ear_in": "2/S5.0"}
    assert {"cover_in", "tie_ear_in"} <= set(ec["unresolved_fields"])


def test_without_metadata_the_length_is_unattributed_not_markup():
    ec = TC._direct_preds(_spec(RECT))["engine_contract"]
    assert ec["provisional"] == {}
    assert "cage_length_ft" in ec["unknown_authority"]       # runs, but never claimed as DESIGN
    assert ec["missing_governing_details"] == []


@pytest.mark.parametrize("key", CAGE_REVIEWER_KEYS)
def test_reviewer_decisions_are_refused(key):
    bad = {**RECT, **META, key: {"cage_length_ft": {"value": 6.0, "accepted_by": "fixture"}}}
    r = TC._direct_preds(_spec(bad))
    assert r["status"] == INPUT_MISSING and r["preds"] == []
    assert r["unknown_inputs"] == [key]


def test_other_underscore_keys_are_still_unknown():
    r = TC._direct_preds(_spec({**RECT, "_autority": META["_authority"]}))   # misspelt
    assert r["status"] == INPUT_MISSING and r["unknown_inputs"] == ["_autority"]


def test_reviewer_keys_track_production():
    from src.dimension_authority import REVIEWER_KEYS
    assert set(CAGE_REVIEWER_KEYS) == set(REVIEWER_KEYS)
    assert not set(CAGE_REVIEWER_KEYS) & set(CAGE_CONTRACT_METADATA)


def test_circular_contract_accepts_the_same_metadata():
    pier = {"cage_depth_ft": 12.0, "hole_diameter_ft": 3.0, "vert_count": 12, "vert_bar_size": "#6",
            "ring_bar_size": "#4", "ring_spacing_in": 6.0, "transverse_type": "Spiral", "spiral_end_turns": 1.5,
            "top_clear_in": 3.0, "bot_clear_in": 3.0, "cover_in": 3.0, "has_confinement_zone": False,
            "_authority": {"cage_depth_ft": {"authority": "MARKUP", "source_ref": "synthetic", "verbatim": "12ft"}}}
    r = TC._direct_preds(_spec(pier, plan="CAGE_DRILLED_PIER", dims={"diameter": "3ft 0in", "depth": "12ft 0in"}))
    assert r.get("status") != INPUT_MISSING
    assert r["engine_contract"]["provisional"]["cage_depth_ft"]["authority"] == "MARKUP"


def test_direct_aggregate_surfaces_the_engine_contract():
    case = {"case_id": "SYNTH_RECT", "gold": "does/not/exist.json"}
    d = TC._direct(case, _spec({**RECT, **META}))
    assert d["engine_contract"]["approval_ready"] is False
    assert d["status"] == "NOT_SCORED"                          # no gold: the verdict never becomes a score
