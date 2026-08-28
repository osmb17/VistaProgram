"""
Tests for the VLM-boundary evaluator (src/vlm_eval.py).

The evaluator has to be trustworthy before it can be used to judge Vision, so
these lean hardest on the matcher: the failure that matters most is a scorer
that credits the model for a match that never happened.

No network. Everything is built from synthetic artifacts on disk.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src import vlm_eval as V


# ── helpers ──────────────────────────────────────────────────────────────────

def E(size="#5", qty="10", mark="", verified=False, idx=0):
    return V.Expected.build(
        case="c", row_index=idx, raw_size=size, raw_quantity=qty, raw_mark=mark,
        review_status=("verified" if verified else "unverified_transcription"))


def P(size="#5", qty=10, marks=None, lane=V.LANE_WHOLE_PAGE, evidence="", slug="s"):
    return V.Prediction.build(
        case="c", page=1, lane=lane, call_slug=slug, artifact_path="a.json",
        raw_size=size, raw_quantity=qty, raw_marks=(marks if marks is not None else []),
        raw_evidence=evidence)


def statuses(res):
    return sorted(r.status for r in res)


def _write_call(calls: Path, slug: str, context: str, payload=None, raw_text=None):
    d = calls / slug
    d.mkdir(parents=True)
    (d / "request.json").write_text(json.dumps({"context": context}))
    if payload is not None:
        (d / "response_parsed.json").write_text(json.dumps(payload))
    if raw_text is not None:
        (d / "response_raw.txt").write_text(raw_text)


def _structs(callouts, name="Pad"):
    return {"structures": [{"structure_label": name, "rebar_callouts": callouts}]}


def _labels(tmp: Path, rows, name="c.gold.csv"):
    p = tmp / name
    hdr = "Quantity,BarSize,BarMark,Length,Description,SourceLine,Page,Layout,ambiguity,review_status,reviewed_by,reviewed_on"
    lines = ["# draft", hdr]
    for q, s, m, st in rows:
        lines.append(f"{q},{s},{m},,,,1,flat_barlist,,{st},,")
    p.write_text("\n".join(lines) + "\n")
    return p


# ── normalization: eval-only, never flattering ───────────────────────────────

@pytest.mark.parametrize("raw,exp", [
    ("#5", "#5"), ("5", "#5"), ("F#5", "#5"), (" f#5 ", "#5"),
    ("#2", None), ("#99", None), ("", None), (None, None), ("abc", None),
])
def test_norm_size(raw, exp):
    assert V.norm_size(raw) == exp


@pytest.mark.parametrize("raw,exp", [
    (14, 14), ("14", 14), (14.0, 14), ("14.0", 14),
    (13.7, None), ("13.7", None), ("", None), (None, None), (-3, None), (True, None),
])
def test_norm_qty_never_rounds_a_wrong_number_right(raw, exp):
    assert V.norm_qty(raw) == exp


def test_multi_mark_is_not_credited():
    """A row claiming three marks must not be credited because one is right."""
    mark, multi = V.norm_mark(["400", "401", "402"])
    assert mark is None and multi is True


def test_single_and_empty_marks():
    assert V.norm_mark(["401"]) == ("401", False)
    assert V.norm_mark([]) == (None, False)
    assert V.norm_mark("AUTO") == (None, False)


# ── the trap this evaluator exists to avoid ──────────────────────────────────

def test_fields_are_not_credited_across_different_rows():
    """
    Gold  (#5 x 22) and (#5 x 44); predictions (#5 x 44) and (#5 x 17).

    A naive field-level scorer sees size #5 everywhere and quantity 44 present,
    and reports near-perfect. Correct behaviour: 44 matches ONE gold row, 17
    matches neither, so exactly one quantity is right.
    """
    exp = [E(qty="22", idx=0), E(qty="44", idx=1)]
    preds = [P(qty=44), P(qty=17)]
    s = V.score(V.match_rows(exp, preds))
    assert s["fields"]["Quantity"]["exact"] == 1
    assert s["fields"]["Quantity"]["incorrect"] == 1
    assert s["complete_row_exact_matches"] == 1


def test_one_to_one_is_enforced():
    """Two identical gold rows and one prediction: only one can match."""
    exp = [E(qty="10", idx=0), E(qty="10", idx=1)]
    res = V.match_rows(exp, [P(qty=10)])
    assert statuses(res) == [V.STATUS_MATCHED, V.STATUS_MISSING]


def test_duplicate_bars_match_pairwise():
    exp = [E(qty="10", idx=0), E(qty="10", idx=1)]
    res = V.match_rows(exp, [P(qty=10), P(qty=10)])
    assert statuses(res) == [V.STATUS_MATCHED, V.STATUS_MATCHED]


# ── the required case matrix ─────────────────────────────────────────────────

def test_perfect_match():
    s = V.score(V.match_rows([E(qty="10", mark="401")], [P(qty=10, marks=["401"])]))
    assert s["matched_rows"] == 1 and s["complete_row_exact_matches"] == 1
    assert s["row_f1"] == 1.0
    for f in V.SCORED_FIELDS:
        assert s["fields"][f]["exact"] == 1


def test_correct_mark_wrong_quantity():
    s = V.score(V.match_rows([E(qty="10", mark="401")], [P(qty=99, marks=["401"])]))
    assert s["matched_rows"] == 1
    assert s["fields"]["BarMark"]["exact"] == 1
    assert s["fields"]["Quantity"]["incorrect"] == 1
    assert s["complete_row_exact_matches"] == 0


def test_correct_quantity_wrong_size():
    s = V.score(V.match_rows([E(size="#5", qty="10")], [P(size="#6", qty=10)]))
    assert s["matched_rows"] == 1
    assert s["fields"]["Quantity"]["exact"] == 1
    assert s["fields"]["BarSize"]["incorrect"] == 1


def test_wrong_mark():
    s = V.score(V.match_rows([E(qty="10", mark="401")], [P(qty=10, marks=["999"])]))
    assert s["fields"]["BarMark"]["incorrect"] == 1
    assert s["fields"]["Quantity"]["exact"] == 1


def test_missing_prediction():
    res = V.match_rows([E()], [])
    assert statuses(res) == [V.STATUS_MISSING]
    s = V.score(res)
    assert s["missing_rows"] == 1 and s["row_recall"] == 0.0


def test_extra_prediction():
    res = V.match_rows([], [P()])
    assert statuses(res) == [V.STATUS_EXTRA]
    s = V.score(res)
    assert s["extra_rows"] == 1 and s["row_precision"] == 0.0


def test_unrelated_rows_do_not_match():
    """No shared field => missing + extra, not a manufactured pairing."""
    res = V.match_rows([E(size="#5", qty="10")], [P(size="#8", qty=77)])
    assert statuses(res) == [V.STATUS_EXTRA, V.STATUS_MISSING]


def test_missing_marks_on_both_sides_still_match_on_size_and_qty():
    res = V.match_rows([E(qty="10", mark="")], [P(qty=10, marks=[])])
    assert statuses(res) == [V.STATUS_MATCHED]
    s = V.score(res)
    # Gold states no mark, so mark contributes nothing rather than counting wrong.
    assert s["fields"]["BarMark"]["exact"] == 0
    assert s["fields"]["BarMark"]["incorrect"] == 0
    assert s["complete_row_exact_matches"] == 1


def test_ambiguous_match_is_exposed_not_silently_chosen():
    """Two equally-good but DIFFERENT candidates must be flagged."""
    exp = [E(size="#5", qty="10", mark="")]
    preds = [P(size="#5", qty=88), P(size="#5", qty=99)]
    res = V.match_rows(exp, preds)
    matched = [r for r in res if r.expected is not None]
    assert matched[0].status == V.STATUS_AMBIGUOUS
    assert "tied with" in matched[0].ambiguity_note
    s = V.score(res)
    # An ambiguous pairing is never credited.
    assert s["matched_rows"] == 0 and s["ambiguous_rows"] == 1
    assert s["fields"]["Quantity"]["exact"] == 0


# ── artifact collection ──────────────────────────────────────────────────────

def test_boundary_lane_classification():
    assert V.classify_call("bar_takeoff_page_3") == (V.LANE_WHOLE_PAGE, 3)
    assert V.classify_call("bar_takeoff_crop_p2_s5") == (V.LANE_STRUCTURE_CROP, 2)
    assert V.classify_call("bar_takeoff_remediation_p7") == (V.LANE_REMEDIATION, 7)
    assert V.classify_call("legend_rows_page_1") == (V.LANE_LEGEND, 1)
    assert V.classify_call("legend_rows_crop_footing_page_4_0") == (V.LANE_LEGEND_CROP, 4)
    assert V.classify_call("schedule_crop_page_9") == (V.LANE_SCHEDULE, 9)


def test_page_map_and_step1_calls_are_not_the_boundary():
    """page_map steers extraction; region/page calls are forbidden from emitting bars."""
    assert V.classify_call("page_map_page_1") is None
    assert V.classify_call("region_page_1_region_2") is None
    assert V.classify_call("page_1") is None


def test_multiple_lanes_on_one_page_are_all_collected(tmp_path):
    calls = tmp_path / "debug" / "calls"
    _write_call(calls, "t_0001_bar_takeoff_page_1", "bar_takeoff_page_1",
                _structs([{"bar_size": "#5", "quantity": 10, "bar_marks": ["401"]}]))
    _write_call(calls, "t_0002_bar_takeoff_remediation_p1", "bar_takeoff_remediation_p1",
                _structs([{"bar_size": "#6", "quantity": 4, "bar_marks": []}]))
    _write_call(calls, "t_0003_legend_rows_page_1", "legend_rows_page_1",
                {"legend_rows": [{"bar_size": "#4", "quantity": 7, "bar_marks": ["500"]}]})
    _write_call(calls, "t_0004_page_map_page_1", "page_map_page_1", {"page_type": "detail"})

    preds, stats = V.collect_predictions(tmp_path, "c")
    assert len(preds) == 3
    assert {p.lane for p in preds} == {V.LANE_WHOLE_PAGE, V.LANE_REMEDIATION, V.LANE_LEGEND}
    assert stats["boundary_calls"] == 3  # page_map excluded


def test_malformed_response_is_not_collapsed_into_no_bars(tmp_path):
    calls = tmp_path / "debug" / "calls"
    _write_call(calls, "t_0001_bar_takeoff_page_1", "bar_takeoff_page_1",
                payload=None, raw_text="{not json at all")
    preds, stats = V.collect_predictions(tmp_path, "c")
    assert preds == []
    assert stats["malformed_calls"] == 1
    assert stats["empty_calls"] == 0, "malformed must be distinct from empty"


def test_empty_response_is_counted_separately(tmp_path):
    calls = tmp_path / "debug" / "calls"
    _write_call(calls, "t_0001_bar_takeoff_page_1", "bar_takeoff_page_1", {"structures": []})
    preds, stats = V.collect_predictions(tmp_path, "c")
    assert preds == [] and stats["empty_calls"] == 1 and stats["malformed_calls"] == 0


def test_missing_calls_dir_is_actionable(tmp_path):
    with pytest.raises(V.MissingArtifact, match="no debug/calls"):
        V.collect_predictions(tmp_path, "c")


def test_raw_evidence_is_never_mutated_by_normalization(tmp_path):
    calls = tmp_path / "debug" / "calls"
    payload = _structs([{"bar_size": "f#5", "quantity": "14.0", "bar_marks": ["401"]}])
    _write_call(calls, "t_0001_bar_takeoff_page_1", "bar_takeoff_page_1", payload)
    before = (calls / "t_0001_bar_takeoff_page_1" / "response_parsed.json").read_text()

    preds, _ = V.collect_predictions(tmp_path, "c")
    p = preds[0]
    # normalized differs from raw, and BOTH remain visible
    assert p.raw_size == "f#5" and p.norm_size == "#5"
    assert p.raw_quantity == "14.0" and p.norm_quantity == 14
    # artifact on disk untouched
    assert (calls / "t_0001_bar_takeoff_page_1" / "response_parsed.json").read_text() == before

    row = V._row_dict(V.MatchResult(E(qty="14"), p, V.STATUS_MATCHED), {"per_row": []})
    assert row["raw_pred_size"] == "f#5" and row["norm_pred_size"] == "#5"


# ── verified vs unverified separation ────────────────────────────────────────

def test_unverified_rows_are_excluded_from_gold(tmp_path):
    labels = _labels(tmp_path, [("10", "#5", "401", "unverified_transcription")])
    calls = tmp_path / "case" / "debug" / "calls"
    _write_call(calls, "t_0001_bar_takeoff_page_1", "bar_takeoff_page_1",
                _structs([{"bar_size": "#5", "quantity": 10, "bar_marks": ["401"]}]))
    b = V.evaluate_case(tmp_path / "case", labels, "case")
    assert b["draft"]["metrics"]["expected_rows"] == 1
    assert b["gold"]["metrics"]["expected_rows"] == 0


def test_zero_verified_rows_produces_explicit_empty_gold_report():
    rep = V.build_report("gold", [], [], [])
    assert rep["verified_rows"] == 0
    assert rep["status"] == "insufficient_verified_gold"
    assert "macro" not in rep, "must not emit metrics with no verified rows"
    assert "sign-off" in rep["message"]


def test_draft_report_is_labelled_provisional():
    per = [{"case": "c", "metrics": V.score(V.match_rows([E(qty="10")], [P(qty=10)])),
            "attribution": {}, "call_stats": {}}]
    rep = V.build_report("draft", per, [], [])
    assert "UNVERIFIED" in rep["label_verification"]
    assert "NOT gold" in rep["label_verification"]
    assert rep["status"] == "scored"


def test_verified_rows_are_scored_into_gold(tmp_path):
    labels = _labels(tmp_path, [("10", "#5", "401", "verified")])
    calls = tmp_path / "case" / "debug" / "calls"
    _write_call(calls, "t_0001_bar_takeoff_page_1", "bar_takeoff_page_1",
                _structs([{"bar_size": "#5", "quantity": 10, "bar_marks": ["401"]}]))
    b = V.evaluate_case(tmp_path / "case", labels, "case")
    assert b["gold"]["metrics"]["expected_rows"] == 1
    assert b["gold"]["metrics"]["complete_row_exact_matches"] == 1
    assert b["draft"]["metrics"]["expected_rows"] == 0


# ── downstream attribution ───────────────────────────────────────────────────

def _final(rows):
    return [{"BarMark": m, "BarSize": s, "Quantity": q, "EvidenceText": e}
            for q, s, m, e in rows]


def test_downstream_preserved():
    res = V.match_rows([E(qty="10")], [P(qty=10, evidence="10 #5 mat")])
    a = V.attribute(res, _final([("10", "#5", "401", "10 #5 mat")]))
    assert a["counts"][V.ATTR_PRESERVED] == 1
    assert a["attributable"] == 1


def test_downstream_changed():
    res = V.match_rows([E(qty="10")], [P(qty=10, evidence="10 #5 mat")])
    a = V.attribute(res, _final([("12", "#5", "401", "10 #5 mat")]))
    assert a["counts"][V.ATTR_CHANGED] == 1


def test_downstream_dropped():
    res = V.match_rows([E(qty="10")], [P(qty=10, evidence="10 #5 mat")])
    a = V.attribute(res, _final([("99", "#9", "9", "unrelated evidence")]))
    assert a["counts"][V.ATTR_DROPPED] == 1


def test_downstream_added_is_counted():
    res = V.match_rows([E(qty="10")], [P(qty=10, evidence="10 #5 mat")])
    a = V.attribute(res, _final([("10", "#5", "401", "10 #5 mat"),
                                 ("4", "#4", "500", "solver synthesized brace")]))
    assert a["counts"][V.ATTR_ADDED] == 1
    assert any("family_source" in l for l in a["limitations"])


def test_vlm_wrong_is_attributed_before_downstream():
    res = V.match_rows([E(qty="10")], [P(qty=77, evidence="77 #5 mat")])
    a = V.attribute(res, _final([("77", "#5", "401", "77 #5 mat")]))
    assert a["counts"][V.ATTR_VLM_WRONG] == 1


def test_ambiguous_evidence_is_unresolved_not_guessed():
    res = V.match_rows([E(qty="10")], [P(qty=10, evidence="dup")])
    a = V.attribute(res, _final([("10", "#5", "1", "dup"), ("10", "#5", "2", "dup")]))
    assert a["counts"][V.ATTR_UNRESOLVED] == 1
    assert "not a unique identifier" in a["per_row"][0]["reason"]


def test_no_evidence_text_is_unresolved():
    res = V.match_rows([E(qty="10")], [P(qty=10, evidence="")])
    a = V.attribute(res, _final([("10", "#5", "401", "something")]))
    assert a["counts"][V.ATTR_UNRESOLVED] == 1


def test_missing_barlist_reports_limitation_not_crash():
    res = V.match_rows([E(qty="10")], [P(qty=10)])
    a = V.attribute(res, None)
    assert a["available"] is False
    assert a["unresolved"] == 1
    assert any("barlist.csv not found" in l for l in a["limitations"])


def test_attribution_coverage_is_reported():
    res = V.match_rows([E(qty="10", idx=0), E(qty="20", idx=1)],
                       [P(qty=10, evidence="a")])
    a = V.attribute(res, _final([("10", "#5", "401", "a")]))
    assert a["total_expected"] == 2
    assert a["attributable"] + a["unresolved"] == 2


# ── end to end, offline ──────────────────────────────────────────────────────

def test_full_run_writes_four_artifacts_and_makes_no_api_calls(tmp_path, monkeypatch):
    import src.llm_claude as llm

    def _boom(*a, **k):
        raise AssertionError("evaluator must never construct an extractor")
    monkeypatch.setattr(llm, "make_extractor", _boom, raising=False)

    run_dir = tmp_path / "out"
    case_dir = run_dir / "mycase"
    calls = case_dir / "debug" / "calls"
    _write_call(calls, "t_0001_bar_takeoff_page_1", "bar_takeoff_page_1",
                _structs([{"bar_size": "#5", "quantity": 10, "bar_marks": ["401"],
                           "evidence_text": "10 #5 mat"}]))
    (case_dir / "barlist.csv").write_text(
        "BarMark,BarSize,Quantity,EvidenceText\n401,#5,10,10 #5 mat\n")

    labels_dir = tmp_path / "labels"
    labels_dir.mkdir()
    _labels(labels_dir, [("10", "#5", "401", "unverified_transcription")], name="mycase.gold.csv")

    manifest = tmp_path / "m.csv"
    manifest.write_text("input_pdf,expected_pdf,gold_csv\nmycase.pdf,e.pdf,mycase.gold.csv\n")

    out = tmp_path / "eval"
    assert V.run(run_dir, manifest, labels_dir, out) == 0

    for name in ("vlm_eval_draft.csv", "vlm_eval_draft_summary.json",
                 "vlm_eval_gold.csv", "vlm_eval_gold_summary.json"):
        assert (out / name).is_file(), f"{name} not written"

    draft = json.loads((out / "vlm_eval_draft_summary.json").read_text())
    gold = json.loads((out / "vlm_eval_gold_summary.json").read_text())
    assert draft["status"] == "scored" and draft["scored_label_rows"] == 1
    assert gold["status"] == "insufficient_verified_gold" and gold["verified_rows"] == 0
    assert any("Spacing is NOT scored" in n for n in draft["notes"])


def test_missing_case_dir_is_skipped_with_a_message_not_a_rerun(tmp_path, capsys):
    labels_dir = tmp_path / "labels"; labels_dir.mkdir()
    _labels(labels_dir, [("10", "#5", "401", "unverified_transcription")], name="gone.gold.csv")
    manifest = tmp_path / "m.csv"
    manifest.write_text("input_pdf,expected_pdf,gold_csv\ngone.pdf,e.pdf,gone.gold.csv\n")
    out = tmp_path / "eval"
    assert V.run(tmp_path / "out", manifest, labels_dir, out) == 0
    rep = json.loads((out / "vlm_eval_draft_summary.json").read_text())
    assert any("skipped" in n for n in rep["notes"])


# ── a field gold never states is unscored, not failed ────────────────────────

def test_field_gold_never_states_is_null_not_zero():
    """
    swbd2a's real barlist prints no marks. Reporting BarMark F1 = 0.0 would
    read as 'every mark wrong' and would drag the macro average down with a
    case that had nothing to get wrong.
    """
    s = V.score(V.match_rows([E(qty="10", mark="")], [P(qty=10, marks=[])]))
    bm = s["fields"]["BarMark"]
    assert bm["scored"] is False
    assert bm["f1"] is None and bm["precision"] is None
    assert bm["scored_gold_values"] == 0
    assert s["fields"]["Quantity"]["scored"] is True and s["fields"]["Quantity"]["f1"] == 1.0


def test_macro_excludes_unscored_fields():
    with_mark = {"case": "a", "metrics": V.score(V.match_rows(
        [E(qty="10", mark="401")], [P(qty=10, marks=["401"])])), "attribution": {}, "call_stats": {}}
    no_mark = {"case": "b", "metrics": V.score(V.match_rows(
        [E(qty="10", mark="")], [P(qty=10, marks=[])])), "attribution": {}, "call_stats": {}}
    mm = V._macro_micro([with_mark, no_mark])
    # Only case "a" states a mark, so the macro is its 1.0 — not (1.0+0.0)/2.
    assert mm["macro"]["macro_BarMark_f1"] == 1.0
    assert mm["macro"]["macro_BarMark_cases_scored"] == 1


def test_macro_mark_is_null_when_no_case_states_marks():
    c = {"case": "b", "metrics": V.score(V.match_rows(
        [E(qty="10", mark="")], [P(qty=10, marks=[])])), "attribution": {}, "call_stats": {}}
    mm = V._macro_micro([c])
    assert mm["macro"]["macro_BarMark_f1"] is None
    assert mm["micro"]["micro_BarMark"]["f1"] is None
