"""G01 slab-on-grade diagnostic — offline regression tests ($0, no model calls).

Two kinds of test, kept apart on purpose:

* KNOWN CURRENT FAILURE tests pin today's wrong behaviour exactly, so a change in it is
  noticed. They PASS while the defect exists.
* EXPECTED CORRECT BEHAVIOUR tests assert the verified answer. Where PRO is wrong today
  they are `xfail(strict=True)`: they fail now, and turn into an error (XPASS) the moment
  the defect is fixed, so the known-failure pin and this marker get updated together.

Gold values are read from the existing references and never adjusted here.
Engineering code is imported and called unchanged.
"""
from __future__ import annotations

import pytest

pytest.importorskip("fitz", reason="PRO pipeline deps not installed")

from benchmark.gauntlet import g01_diagnostic as G  # noqa: E402

STRICT = dict(strict=True)


@pytest.fixture(scope="module")
def res():
    """One offline run of the whole diagnostic (Classic is exercised separately)."""
    return G.run(with_classic=False)


def _stage(res, field, stage):
    return next(s for s in res["ledger"]["fields"][field]["stages"] if s["stage"] == stage)


def _final_rows(res):
    from benchmark.gauntlet.score import _show
    return sorted((r["size"], r["qty"], r["length"], r["spacing"])
                  for r in (_show(p) for p in G._preds("final_barlist", res["pipeline"]["records"])))


# ── references and inputs ─────────────────────────────────────────────────────

def test_gold_is_the_verified_g01_barlist():
    """Guards the reference itself: 22 #4 @18 x 20'-4", 14 #4 @18 x 31'-2"."""
    T = G.truth()
    fams = sorted((f["qty"], f["cut_length_in"], f["spacing_in"], f["size"]) for f in T["families"])
    assert fams == [(14, 374.0, 18.0, "#4"), (22, 244.0, 18.0, "#4")]
    assert (T["length_in"], T["width_in"], T["thickness_in"], T["mat_count"]) == (379.5, 250.0, 6.0, 1)


def test_fixture_is_the_cached_ai_run_and_no_model_is_called(res):
    fx = G.load_fixture()
    assert fx["source"]["run"] == G.SOURCE_RUN and fx["params"]["archetype"] == "equipment_pad"
    assert res["model_calls"] == 0
    assert res["pipeline"]["param_extraction_calls"] == ["equipment_pad"]   # answered by the cached stub

def test_replay_differs_from_the_cached_run_only_by_the_two_fixes(res):
    """The 2026-10-04 run reached the old template with 31'-2" and no reinforcement
    inputs. Since the fractional-length fix and the Classic slab bridge (2026-10-19)
    the replay differs exactly by the fixed length and the inputs the bridge now
    carries from the drawing; width keeps its value (now unrounded)."""
    then = G.load_fixture()["cached_downstream"]["engine_generation"]["inputs"]
    now = res["pipeline"]["engine"]["inputs"]
    assert set(then) == {"slab_length_ft", "slab_width_ft", "slab_thickness_in"}
    assert set(now) - set(then) == {"structure_family", "bar_size", "spacing_in"}
    assert (then["slab_length_ft"], now["slab_length_ft"]) == (pytest.approx(31.1667, abs=1e-4), 31.625)
    assert now["slab_width_ft"] == 250 / 12 and then["slab_width_ft"] == pytest.approx(250 / 12, abs=1e-4)
    assert now["slab_thickness_in"] == then["slab_thickness_in"] == 6.0
    assert res["cached_replay_check"]["engine_inputs_changed"] == [
        "bar_size", "slab_length_ft", "spacing_in", "structure_family"]


# ── EXPECTED CORRECT: the AI extraction (passes today) ────────────────────────

@pytest.mark.parametrize("stage", ["ai_extraction", "param_extraction"])
def test_ai_reads_the_drawing_correctly(res, stage):
    for f in ("length_in", "width_in", "thickness_in", "bar_size", "spacing_in", "mat_count", "evidence"):
        assert _stage(res, f, stage)["status"] == "SURVIVED", (f, stage)
    # cover is not on the drawing: the model must leave it unresolved, not invent it
    assert _stage(res, "cover_in", stage)["status"] == "UNRESOLVED_OK"


def test_scorecard_attributes_failures_downstream_of_the_ai(res):
    sc = res["scorecard"]
    b = sc["B_reinforcement_extraction"]
    assert b["ai_extraction"]["ok"] == b["ai_extraction"]["n"]
    assert b["param_extraction"]["ok"] == b["param_extraction"]["n"]
    firsts = {k: v["first_error_stage"] for k, v in res["ledger"]["fields"].items() if v["first_error_stage"]}
    assert not any(s in ("ai_extraction", "param_extraction") for s in firsts.values()), firsts


# ── EXPECTED CORRECT: engines on identical verified inputs ────────────────────

def test_pro_general_calculator_on_verified_inputs_matches_gold():
    e = G.compare_engines(G.truth(), with_classic=False)["pro_general_calculator"]
    assert e["status"] == "PASS"


def test_classic_on_verified_inputs_matches_gold():
    try:
        cr = G.classic_rows()
    except Exception as exc:     # RebarGenerator or its deps not present here
        pytest.skip(f"CNStruct Classic unavailable: {str(exc)[-160:]}")
    from benchmark.gauntlet.template_ceiling import _score
    assert _score(G.case_entry(), G._classic_preds(cr["rows"]))["status"] == "PASS"


def test_pro_slab_template_on_verified_inputs_matches_gold():
    """Fixed 2026-10-19: PRO runs the pinned Classic Slab on Grade v2.5 engine."""
    e = G.compare_engines(G.truth(), with_classic=False)["pro_slab_template"]
    assert e["status"] == "PASS"


# ── solver bridge ─────────────────────────────────────────────────────────────

def test_bridge_preserves_fractional_length(res):
    """Fixed 2026-10-19 (was 31'-2" = 374 in: the fraction's denominator was read as inches)."""
    assert res["pipeline"]["bridge"]["L_ft"] * 12 == pytest.approx(379.5, abs=0.01)
    assert res["pipeline"]["engine"]["inputs"]["slab_length_ft"] == pytest.approx(31.625)
    assert res["ledger"]["fields"]["length_in"]["first_error_stage"] is None


def test_bridge_carries_bar_size_spacing_and_structure_type(res):
    """Fixed 2026-10-19 (the bridge used to carry L/W/T only)."""
    b = res["pipeline"]["bridge"]
    assert (b["bar_size"], b["spacing_in"], b["structure_family"]) == ("#4", 18.0, "slab_on_grade")
    for f in ("bar_size", "spacing_in"):
        assert _stage(res, f, "solver_bridge")["status"] == "SURVIVED", f
    assert b["_provenance"]["cover_in"] == "COMPANY_STANDARD"      # 3" Classic default, not on the drawing
    assert "cover_in" not in b


def test_known_gap_mat_count_is_not_stated_so_bridge_leaves_it_unresolved(res):
    """Rule D: the params say nothing about single/double, so the bridge does not
    set it. Classic's default single mat is used and the rows are flagged."""
    b = res["pipeline"]["bridge"]
    assert "mats" not in b and b["_provenance"]["mats"] == "UNRESOLVED"
    assert _stage(res, "mat_count", "solver_bridge")["status"] == "DISAPPEARED"
    assert any("mat count not stated" in r for r in b["_review"])
    assert all(r.get("needs_review") for r in res["pipeline"]["records"])


def test_template_uses_drawing_spacing_and_company_cover(res):
    sp, cv = _stage(res, "spacing_in", "deterministic_engine"), _stage(res, "cover_in", "deterministic_engine")
    assert (sp["value"], sp["status"]) == (18.0, "SURVIVED")
    assert (cv["value"], cv["status"]) == (3.0, "SURVIVED")
    assert res["pipeline"]["engine"]["template"] == "SlabOnGradeTemplate"


def test_final_barlist_matches_gold(res):
    """Fixed 2026-10-19."""
    assert _final_rows(res) == [("#4", 14, "31'-2\"", 18.0), ("#4", 22, "20'-4\"", 18.0)]
    assert res["scorecard"]["E_final_barlist"]["status"] == "PASS"


def test_review_reason_survives_record_conversion(res):
    """The bridge's review reason reaches the calculator rows AND the BarRecords
    (fixed 2026-10-23: engine rows carry parametric_plan through the calculator)."""
    assert all(b.get("needs_review_reason") for b in res["pipeline"]["calculator"])
    assert all(r.get("needs_review") and "mat count not stated on the drawing" in (r.get("needs_review_reason") or "")
               for r in res["pipeline"]["records"])


# ── adapter / evidence / calculator (downstream, unchanged by engine parity) ──

def test_known_failure_adapter_truncates_fractional_lengths():
    """Latent since G01 now gets whole-inch Classic lengths: the adapter still writes
    a fractional engine length down to the whole inch (376.5 -> 31-4)."""
    from types import SimpleNamespace
    from src.vista_engine_adapter import _bar_row_to_callout
    row = SimpleNamespace(qty=1, size="#4", mark="X", shape="Str", length_in=376.5)
    assert _bar_row_to_callout(row, "VISTA_SLAB_ON_GRADE")["dim_b"] == "31-4"


def test_adapter_keeps_g01_engine_lengths(res):
    from benchmark.gauntlet.common import parse_len
    caps = sorted(c["length_in"] for c in res["pipeline"]["engine"]["captures"])
    adap = sorted(parse_len(c["dim_b"]) for c in res["pipeline"]["adapter"])
    assert caps == [244.0, 374.0] and adap == caps


def test_final_evidence_is_not_engine_text(res):
    """Was a known failure until 2026-10-23: the records quoted the engine's own
    description ("22 #4 @18oc ew") as evidence. The description stays separate."""
    for r in res["pipeline"]["records"]:
        assert "@18oc" not in (r.get("evidence_text") or "")
        assert "@18oc" in (r.get("description") or "")


def test_expected_final_evidence_quotes_the_drawing(res):
    note = G.truth()["evidence"]
    assert all(note in (r.get("evidence_text") or "") for r in res["pipeline"]["records"])


def test_calculator_on_cached_ai_respects_negated_mat_note(res):
    """Fixed 2026-11-06 (was a known failure: the calculator read the AI's note
    'no T&B stated' as T&B and doubled both quantities to 28/42)."""
    dp = res["diagnostic_paths"]["pro_calculator_on_cached_ai"]
    assert "no T&B stated" in dp["ai_callout_notes"]
    assert sorted((r["qty"], r["length"]) for r in dp["rows"]) == [(14, "31'-2\""), (22, "20'-4\"")]


def test_expected_calculator_on_cached_ai_matches_gold(res):
    assert res["diagnostic_paths"]["pro_calculator_on_cached_ai"]["status"] == "PASS"


# ── double-mat signal vs. negation (unit level) ───────────────────────────────

_DM_STRONG = r'\b(?:double\s*mat|each\s+mat|EM|EN)\b'
_DM_WEAK = r'T\s*(?:OP)?\s*[&/]\s*B(?:OT(?:TOM)?)?|\bT\s+AND\s+B\b'


@pytest.mark.parametrize("text", [
    "Note gives EA WAY spacing only; no T&B stated, so single mat assumed.",  # G01 cached AI
    "single mat, not T&B",
    "without T&B",
    "NOT DOUBLE MAT",
    "no double mat",
])
def test_negated_double_mat_phrasing_is_not_a_signal(text):
    from src.rebar_calculator import _has_unnegated_signal
    assert not _has_unnegated_signal(_DM_STRONG, text)
    assert not _has_unnegated_signal(_DM_WEAK, text)


@pytest.mark.parametrize("text, pattern", [
    ("#5 @ 12 T&B EW", _DM_WEAK),
    ("#4 @ 18 TOP & BOT", _DM_WEAK),
    ("#5 @ 12 EM", _DM_STRONG),
    ("double mat EW", _DM_STRONG),
    ("No laps shown. #5 @ 12 T&B", _DM_WEAK),   # negation in an earlier sentence does not leak
])
def test_genuine_double_mat_callout_is_still_a_signal(text, pattern):
    from src.rebar_calculator import _has_unnegated_signal
    assert _has_unnegated_signal(pattern, text)


def test_genuine_t_and_b_note_still_doubles_g01_through_the_calculator():
    """Same cached G01 structure, but the note now really says T&B: the calculator
    must still apply the double-mat recount (the pre-fix 28/42 doubling)."""
    import copy
    fx = copy.deepcopy(G.load_fixture())
    callout = fx["vision_structure"]["rebar_callouts"][0]
    callout["notes"] = "#4 @ 18 EA WAY T&B."
    dp = G.calculator_on_cached_ai(fx)
    assert sorted((r["qty"], r["length"]) for r in dp["rows"]) == [(28, "31'-2\""), (42, "20'-4\"")]
