"""Synthetic truth only. No model calls and no annotations of real labels."""
import csv
import json
from pathlib import Path

import pytest

from src import vlm_eval as v


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def E(index=0, size="#5", qty="10", mark="A", spacing=None, verified=False, statuses=None):
    raw = dict(zip(v.FIELDS, (size, qty, mark, spacing)))
    fields = {k: {"status": "drawing_visible", "evidence": "synthetic source"}
              for k, value in raw.items() if value is not None}
    for name, status in (statuses or {}).items():
        fields[name] = {"status": status, "evidence": "synthetic source"}
    return v.Expected("case", index, raw, verified, fields)


def P(index=0, size="#5", qty=10, mark="A", spacing=None, call="primary", lane="whole_page"):
    raw = dict(bar_size=size, quantity=qty, spacing=spacing, evidence_text="same text")
    raw["bar_mark" if lane == "schedule" else "bar_marks"] = mark if lane == "schedule" else [mark] if mark else []
    return v.Prediction("case", 1, lane, call, "/rows/" + str(index), "synthetic", raw)


def metric(es=None, ps=None):
    return v.score(v.match_rows([E()] if es is None else es, [P()] if ps is None else ps))


@pytest.mark.parametrize("raw,want", [("#5", "#5"), ("F#5", "#5"), ("5", "#5"),
                                     ("#99", None), (None, None)])
def test_size_normalization(raw, want):
    assert v.norm_size(raw) == want


@pytest.mark.parametrize("raw,want", [(10.0, 10), ("10.00", 10), (10.2, None),
                                     (True, None), (-1, None), (None, None)])
def test_quantity_normalization(raw, want):
    assert v.norm_qty(raw) == want


def test_marks_and_spacing_normalization():
    assert v.norm_mark(["A", "B"]) == (None, True)
    assert v.norm_mark("AUTO") == (None, False)
    assert v.norm_spacing('12" O.C.') == v.norm_spacing("1ft")
    assert v.norm_spacing("12") is None
    assert v.norm_spacing("1/0in") is None


def test_perfect():
    m = metric()
    assert m["row_match_f1"] == m["complete_row_exact_rate"] == 1
    assert "row_f1" not in m


@pytest.mark.parametrize("kwargs,field", [({"qty": 11}, "Quantity"), ({"size": "#6"}, "BarSize"),
                                         ({"mark": "B"}, "BarMark"),
                                         ({"qty": 11, "mark": "B"}, "Quantity")])
def test_wrong_fields_not_false_perfect(kwargs, field):
    m = metric(ps=[P(**kwargs)])
    assert m["row_match_f1"] == 1
    assert m["complete_row_exact_rate"] == 0
    assert m["fields"][field]["f1"] == 0


def test_missing():
    m = metric(ps=[])
    assert m["missing_count"] == 1 and m["complete_row_f1"] == 0


def test_extra():
    m = metric(ps=[P(), P(1, mark="B")])
    assert m["extra_count"] == 1 and m["complete_row_precision"] == .5


def test_zero_clean_negative():
    m = metric([], [])
    assert m["complete_row_exact_rate"] == 1 and m["row_match_f1"] == 1
    assert m["fields"]["Quantity"]["f1"] is None


def test_collar_example_zero_extra():
    m = metric([], [P(i) for i in range(3)])
    assert m["extra_count"] == 3 and m["complete_row_exact_rate"] == 0


def test_duplicate_predictions_preserved_as_extra_and_ambiguity():
    m = metric(ps=[P(), P(1)])
    assert m["predicted_count"] == 2 and m["extra_count"] == 1
    assert m["ambiguous_count"] == 1 and m["complete_row_exact_count"] == 0


def test_global_ambiguity():
    m = metric([E(mark=None), E(1, mark=None)], [P(mark=None), P(1, mark=None)])
    assert m["ambiguous_count"] == 2


def test_missing_marks_supported():
    assert metric([E(mark=None)], [P(mark=None)])["complete_row_exact_rate"] == 1


def test_marks_anchor_before_similar_size_quantity():
    m = metric([E(mark="A"), E(1, size="#6", qty="20", mark="B")],
               [P(size="#6", qty=20, mark="A"), P(1, mark="B")])
    assert m["fields"]["BarMark"]["tp"] == 2
    assert m["fields"]["Quantity"]["tp"] == 0


def test_computed_quantity_and_spacing():
    e = E(spacing='12"', statuses={"Quantity": "computed_downstream"})
    m = metric([e], [P(qty=None, spacing="1ft")])
    assert m["complete_row_exact_rate"] == 1
    assert m["fields"]["Quantity"]["support"] == 0
    assert m["fields"]["Spacing"]["f1"] == 1


@pytest.mark.parametrize("status", ["computed_downstream", "not_represented", "ambiguous", "eligibility_unresolved"])
def test_unsupported_fields_not_scored(status):
    m = metric([E(statuses={"Quantity": status})], [P(qty=99)])
    assert m["fields"]["Quantity"]["f1"] is None
    assert m["complete_row_exact_rate"] == 1


def setup_case(tmp_path, rows=None, calls=None):
    case_dir = tmp_path / "run" / "case"
    label = tmp_path / "labels" / "case.gold.csv"
    label.parent.mkdir(parents=True)
    rows = [E()] if rows is None else rows
    with label.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(v.FIELDS) + ["review_status"])
        writer.writeheader()
        for e in rows:
            writer.writerow(dict(e.raw, review_status="verified" if e.verified else ""))
    calls = [("primary", "bar_takeoff_page_1", [P()])] if calls is None else calls
    for cid, context, predictions in calls:
        path = case_dir / "debug" / "calls" / cid
        path.mkdir(parents=True)
        lane, _ = v.classify_call(context)
        payload = ({v.FLAT[lane]: [p.raw for p in predictions]} if lane in v.FLAT else
                   {"structures": [{"rebar_callouts": [p.raw for p in predictions]}]})
        dump(path / "response_parsed.json", payload)
        dump(path / "response_raw.txt", payload)
        (path / "prompt.txt").write_text("synthetic prompt")
        image = case_dir / "debug" / "images" / "synthetic.png"
        image.parent.mkdir(exist_ok=True)
        image.write_bytes(b"synthetic image artifact")
        dump(path / "request.json", dict(context=context, prompt_path="prompt.txt", image_path="images/synthetic.png",
                                        prompt_sha256=v.digest(path / "prompt.txt"), image_sha256=v.digest(image),
                                        model="synthetic", temperature=0, max_tokens=100, exact_cache_enabled=False))
        dump(path / "result.json", dict(cache_hit=False, stop_reason="end_turn", outcome="ok"))
        dump(path / "usage.json", {"input_tokens": 1, "output_tokens": 1})
    dump(case_dir / "debug" / "run_config.json",
         dict(model="synthetic", provider="synthetic", dpi=150, ocr=False,
              retrieval_corpus={"exists": False}, prompt_profile="synthetic",
              region_split=False, two_pass=True, exact_cache={"enabled": False},
              git={"commit": "synthetic", "dirty": False}))
    return case_dir, label, rows


def contract_for(case_dir, label, rows, relationships=None):
    cid = "primary"
    relationships = relationships or [{"call_id": cid, "role": "primary"}]
    relationships = [dict(r, response_sha256=v.digest(case_dir / "debug" / "calls" / r["call_id"] / "response_raw.txt"))
                     for r in relationships]
    return dict(label_sha256=v.digest(label), sets=[dict(id="page-1", page=1,
                expected_rows=list(range(len(rows))), fields={str(i): e.annotations for i, e in enumerate(rows)},
                calls=relationships, scope_complete=True)])


def evaluate(tmp_path, rows=None, calls=None, relationships=None):
    directory, label, rows = setup_case(tmp_path, rows, calls)
    contract = contract_for(directory, label, rows, relationships)
    return v.evaluate_case(directory, label, "case", contract)


def test_complete_fixture_baseline_ready(tmp_path):
    assert evaluate(tmp_path)["baseline_ready"]


@pytest.mark.parametrize("payload", [None, [], {"structures": {}}, {"structures": [None]},
                                      {"structures": [{"rebar_callouts": {}}]},
                                      {"structures": [{"rebar_callouts": [None]}]}])
def test_malformed_containers(tmp_path, payload):
    directory, label, rows = setup_case(tmp_path)
    dump(directory / "debug/calls/primary/response_raw.txt", payload)
    contract = contract_for(directory, label, rows)
    result = v.evaluate_case(directory, label, "case", contract)
    assert result["malformed_count"] > 0
    assert result["sets"][0]["metrics"] is None
    assert result["expected_count"] == 1


def test_invalid_raw_not_replaced_by_valid_parsed(tmp_path):
    directory, label, rows = setup_case(tmp_path)
    (directory / "debug/calls/primary/response_raw.txt").write_text("not JSON")
    result = v.evaluate_case(directory, label, "case", contract_for(directory, label, rows))
    assert result["raw_predicted_count"] == 0 and result["malformed_count"] == 1


def test_schedule_mark(tmp_path):
    result = evaluate(tmp_path, calls=[("primary", "schedule_crop_page_1", [P(mark="WRONG", lane="schedule")])])
    assert result["sets"][0]["metrics"]["fields"]["BarMark"]["f1"] == 0


def test_competing_lanes_not_pooled(tmp_path):
    result = evaluate(tmp_path, calls=[("primary", "bar_takeoff_page_1", [P()]),
                                       ("crop", "bar_takeoff_crop_p1_s1", [P(call="crop")])])
    assert result["raw_predicted_count"] == 2 and result["scored_predicted_count"] == 1
    assert result["calls"][0]["reason"] == "explicit_alternative_not_selected"


def test_no_contract_multiple_calls_unresolved(tmp_path):
    directory, label, _ = setup_case(tmp_path, calls=[("primary", "bar_takeoff_page_1", [P()]),
                                                      ("retry", "bar_takeoff_page_1", [P(call="retry")])])
    result = v.evaluate_case(directory, label, "case")
    assert result["scored_predicted_count"] == 0 and result["raw_predicted_count"] == 2


@pytest.mark.parametrize("role,predicted", [("replace", 1), ("supplement", 2)])
def test_remediation_semantics(tmp_path, role, predicted):
    result = evaluate(tmp_path, calls=[("primary", "bar_takeoff_page_1", [P()]),
                                       ("remedy", "bar_takeoff_remediation_p1", [P(call="remedy")])],
                      relationships=[{"call_id": "primary", "role": "primary"},
                                     {"call_id": "remedy", "role": role, "replaces": ["primary"]}])
    assert result["scored_predicted_count"] == predicted
    assert result["raw_predicted_count"] == 2


def test_explicit_cross_call_alias(tmp_path):
    directory, label, rows = setup_case(tmp_path, calls=[("primary", "bar_takeoff_page_1", [P()]),
                                                         ("remedy", "bar_takeoff_remediation_p1", [P(call="remedy")])])
    contract = contract_for(directory, label, rows, [{"call_id": "primary", "role": "primary"},
                                                    {"call_id": "remedy", "role": "supplement"}])
    contract["sets"][0]["row_aliases"] = {"remedy:/structures/0/rebar_callouts/0": "primary:/structures/0/rebar_callouts/0"}
    result = v.evaluate_case(directory, label, "case", contract)
    assert result["scored_predicted_count"] == 1 and result["sets"][0]["deduplicated_count"] == 1


def test_params_and_unknown_visible(tmp_path):
    result = evaluate(tmp_path, calls=[("primary", "bar_takeoff_page_1", [P()]),
                                       ("params", "params:footing", []), ("future", "new_lane:1", [])])
    assert result["raw_call_count"] == 3
    assert next(c for c in result["calls"] if c["lane"] == "parameters")["reason"] == "parameter_truth_unavailable"
    assert "unknown_lane" in result["reasons"]


def test_missing_artifacts_case_retained(tmp_path):
    directory, label, _ = setup_case(tmp_path, calls=[])
    result = v.evaluate_case(directory, label, "case")
    assert result["expected_count"] == 1 and result["raw_call_count"] == 0
    assert not result["baseline_ready"]


@pytest.mark.parametrize("count", [0, 3])
def test_zero_case_retained_without_annotations(tmp_path, count):
    directory, label, _ = setup_case(tmp_path, rows=[], calls=[("primary", "bar_takeoff_page_1", [P(i) for i in range(count)])])
    result = v.evaluate_case(directory, label, "case")
    assert result["sets"][0]["extra_count"] == count
    assert not result["baseline_ready"]


def test_verified_and_draft_split(tmp_path):
    case = evaluate(tmp_path, rows=[E(verified=True)])
    assert v.build_report("gold", [case])["micro"]["expected_count"] == 1
    assert v.build_report("draft", [case])["micro"] is None


def test_partial_verification_no_precision_contamination(tmp_path):
    case = evaluate(tmp_path, rows=[E(verified=True), E(1, mark="B")])
    for bucket in ("gold", "draft"):
        report = v.build_report(bucket, [case])
        assert report["micro"] is None
        assert report["per_case"][0]["verification_scope_unresolved"] == ["page-1"]


def test_disjoint_verified_draft_scopes(tmp_path):
    directory, label, rows = setup_case(tmp_path, rows=[E(verified=True), E(1, mark="B")],
        calls=[("primary", "bar_takeoff_page_1", [P()]), ("second", "bar_takeoff_page_2", [P(mark="B")])])
    contract = contract_for(directory, label, rows)
    first = contract["sets"][0]
    first.update(expected_rows=[0], fields={"0": rows[0].annotations})
    contract["sets"].append(dict(id="page-2", page=2, expected_rows=[1],
        fields={"1": rows[1].annotations}, scope_complete=True,
        calls=[dict(call_id="second", role="primary",
                    response_sha256=v.digest(directory / "debug/calls/second/response_raw.txt"))]))
    case = v.evaluate_case(directory, label, "case", contract)
    assert case["baseline_ready"]
    for bucket in ("gold", "draft"):
        assert v.build_report(bucket, [case])["micro"]["predicted_count"] == 1


def test_no_verified_gold_no_fallback(tmp_path):
    case = evaluate(tmp_path)
    report = v.build_report("gold", [case])
    assert report["status"] == "insufficient_verified_gold" and report["micro"] is None


def lineage(kind="links", final=0):
    entry = dict(evidence="synthetic explicit trace")
    if kind in {"links", "dropped"}:
        entry["prediction_id"] = P().row_id
    if kind != "dropped":
        entry["final_row"] = final
    if kind == "synthesized":
        entry["source_rule"] = "synthetic calculator trace"
    return {kind: [entry]}


@pytest.mark.parametrize("mark,status", [("A", "vlm_correct_downstream_preserved"),
                                        ("B", "vlm_correct_downstream_changed")])
def test_downstream_preserved_changed_marks(mark, status):
    result = v.attribute(v.match_rows([E()], [P()]), [E(mark=mark).raw], lineage())
    assert result["rows"][0]["status"] == status
    assert result["attribution_coverage"] == 1


def test_downstream_dropped_requires_explicit_event():
    result = v.attribute(v.match_rows([E()], [P()]), [], lineage("dropped"))
    assert result["rows"][0]["status"] == "vlm_correct_downstream_dropped"


@pytest.mark.parametrize("kind", ["added", "synthesized"])
def test_downstream_added_synthesized(kind):
    result = v.attribute([], [E().raw], lineage(kind))
    assert result["counts"]["downstream_" + kind] == 1


def test_attribution_unresolved_no_text_linking():
    result = v.attribute(v.match_rows([E()], [P()]), [dict(E().raw, EvidenceText="same text")])
    assert result["attribution_coverage"] == 0
    assert result["rows"][0]["status"] == "attribution_unresolved"
    assert "downstream_added" not in result["counts"]


def test_wrong_read_not_downstream_added():
    prediction = P(qty=11)
    result = v.attribute(v.match_rows([E()], [prediction]), [E(qty="11").raw], lineage())
    assert result["rows"][0]["status"] == "vlm_wrong"
    assert result["final_rows"][0]["status"] == "linked"
    assert "downstream_added" not in result["counts"]


def test_invalid_lineage_rejected_as_unit():
    provenance = lineage()
    provenance.update(lineage("added"))
    result = v.attribute(v.match_rows([E()], [P()]), [E().raw], provenance)
    assert result["attribution_coverage"] == 0 and result["reasons"]


def test_unresolved_visibility_no_inferred_truth(tmp_path):
    directory, label, rows = setup_case(tmp_path)
    contract = contract_for(directory, label, rows)
    contract["sets"][0]["fields"] = {}
    result = v.evaluate_case(directory, label, "case", contract)
    assert result["sets"][0]["metrics"] is None


@pytest.mark.parametrize("mutation", ["hash", "page", "reuse", "bad_fields", "bad_alias"])
def test_invalid_contract_conservatively_unscored(tmp_path, mutation):
    directory, label, rows = setup_case(tmp_path)
    contract = contract_for(directory, label, rows)
    spec = contract["sets"][0]
    if mutation == "hash":
        contract["label_sha256"] = "wrong"
    elif mutation == "page":
        spec["page"] = 2
    elif mutation == "reuse":
        contract["sets"].append(dict(spec, id="duplicate"))
    elif mutation == "bad_fields":
        spec["fields"] = []
    else:
        spec["row_aliases"] = {"not-present": []}
    result = v.evaluate_case(directory, label, "case", contract)
    assert result["scored_predicted_count"] == 0 and not result["baseline_ready"]


def test_raw_artifact_immutability_and_output_contract(tmp_path):
    directory, label, rows = setup_case(tmp_path)
    manifest = tmp_path / "manifest.csv"
    manifest.write_text("input_pdf,gold_csv\ncase.pdf,case.gold.csv\n")
    eligibility = tmp_path / "eligibility.json"
    dump(eligibility, {"version": 2, "cases": {"case": contract_for(directory, label, rows)}})
    inputs = [p for p in tmp_path.rglob("*") if p.is_file()]
    before = {str(p): (v.digest(p), p.stat().st_mtime_ns) for p in inputs}
    out = tmp_path / "evaluation"
    assert v.run(directory.parent, manifest, label.parent, out, eligibility) == 0
    assert before == {str(p): (v.digest(p), p.stat().st_mtime_ns) for p in inputs}
    for bucket in ("draft", "gold"):
        assert (out / ("vlm_eval_" + bucket + ".csv")).is_file()
        assert (out / ("vlm_eval_" + bucket + "_summary.json")).is_file()
    with pytest.raises(ValueError, match="overlap"):
        v.run(directory.parent, manifest, label.parent, directory / "overwrite", eligibility)
    with pytest.raises(ValueError, match="new or empty"):
        v.run(directory.parent, manifest, label.parent, out, eligibility)


def test_macro_includes_clean_and_extra_negatives(tmp_path):
    clean = evaluate(tmp_path / "clean", rows=[], calls=[("primary", "bar_takeoff_page_1", [])])
    extra = evaluate(tmp_path / "extra", rows=[], calls=[("primary", "bar_takeoff_page_1", [P()])])
    report = v.build_report("draft", [clean, extra])
    assert report["scored_case_count"] == 2
    assert report["macro"]["complete_row_exact_rate"] == .5


def test_schedule_spacing_key_does_not_create_eligibility(tmp_path):
    case = evaluate(tmp_path, rows=[E(spacing='12"')],
                    calls=[("primary", "schedule_crop_page_1", [P(spacing='6"', lane="schedule")])])
    metrics = case["sets"][0]["metrics"]
    assert metrics["fields"]["Spacing"]["support"] == 0
    assert metrics["complete_row_exact_rate"] == 1
    assert case["sets"][0]["unscored_fields"]["lane_field_not_supported"] == 1


@pytest.mark.parametrize("context,lane", [
    ("bar_takeoff_page_1", "whole_page"), ("bar_takeoff_crop_p2_s3", "structure_crop"),
    ("bar_takeoff_remediation_p3", "remediation"), ("legend_rows_page_1", "legend"),
    ("legend_rows_crop_left_page_2_0", "legend_crop"), ("schedule_crop_page_1", "schedule"),
    ("params:headwall", "parameters"), ("page_map_page_1", "routing"),
    ("region:a", "routing"), ("page:1", "routing"), ("future", "unknown")])
def test_lane_inventory(context, lane):
    assert v.classify_call(context)[0] == lane


@pytest.mark.parametrize("key,value,reason", [
    ("cache_hit", True, "uncached_capture_unproven"),
    ("stop_reason", "max_tokens", "truncated_response"),
    ("stop_reason", [], "completion_unproven"),
    ("outcome", "error", "call_outcome_not_ok")])
def test_capture_outcomes_block_readiness(tmp_path, key, value, reason):
    directory, label, rows = setup_case(tmp_path)
    path = directory / "debug/calls/primary/result.json"
    result = v.read_json(path)
    result[key] = value
    dump(path, result)
    case = v.evaluate_case(directory, label, "case", contract_for(directory, label, rows))
    assert not case["baseline_ready"] and reason in case["reasons"]


def test_missing_response_not_malformed(tmp_path):
    directory, label, _ = setup_case(tmp_path)
    (directory / "debug/calls/primary/response_raw.txt").unlink()
    (directory / "debug/calls/primary/response_parsed.json").unlink()
    case = v.evaluate_case(directory, label, "case")
    assert case["missing_response_count"] == 1 and case["malformed_count"] == 0
    assert case["sets"][0]["extra_count"] is None


def test_parsed_only_inventory_is_not_raw_score(tmp_path):
    directory, label, rows = setup_case(tmp_path)
    contract = contract_for(directory, label, rows)
    (directory / "debug/calls/primary/response_raw.txt").unlink()
    case = v.evaluate_case(directory, label, "case", contract)
    assert case["raw_predicted_count"] == 1 and case["scored_predicted_count"] == 0
    assert "missing_raw_response" in case["sets"][0]["reasons"]


def test_capture_hash_mismatch_blocks_readiness(tmp_path):
    directory, label, rows = setup_case(tmp_path)
    (directory / "debug/images/synthetic.png").write_bytes(b"changed")
    case = v.evaluate_case(directory, label, "case", contract_for(directory, label, rows))
    assert not case["baseline_ready"]
    assert any(reason.startswith("image_capture_invalid") for reason in case["reasons"])


def test_hash_bound_lineage_integration(tmp_path):
    directory, label, rows = setup_case(tmp_path)
    final = directory / "barlist.csv"
    with final.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(v.FIELDS))
        writer.writeheader()
        writer.writerow(E().raw)
    contract = contract_for(directory, label, rows)
    contract["lineage"] = dict(final_sha256=v.digest(final),
        source_sha256={"primary": v.digest(directory / "debug/calls/primary/response_raw.txt")},
        links=[dict(prediction_id="primary:/structures/0/rebar_callouts/0",
                    final_row=0, evidence="synthetic durable trace")])
    case = v.evaluate_case(directory, label, "case", contract)
    assert case["attribution"]["attribution_coverage"] == 1
    contract["lineage"]["final_sha256"] = "stale"
    case = v.evaluate_case(directory, label, "case", contract)
    assert case["attribution"]["attribution_coverage"] == 0
    assert case["attribution"]["reasons"] == ["lineage artifact hash mismatch"]


def test_mixed_predictions_never_written_to_both_buckets(tmp_path):
    directory, label, rows = setup_case(tmp_path, rows=[E(verified=True), E(1, mark="B")])
    manifest = tmp_path / "manifest.csv"
    manifest.write_text("input_pdf,gold_csv\ncase.pdf,case.gold.csv\n")
    eligibility = tmp_path / "eligibility.json"
    dump(eligibility, {"version": 2, "cases": {"case": contract_for(directory, label, rows)}})
    out = tmp_path / "report"
    assert v.run(directory.parent, manifest, label.parent, out, eligibility) == 2
    for bucket in ("gold", "draft"):
        with (out / ("vlm_eval_" + bucket + ".csv")).open() as stream:
            assert list(csv.DictReader(stream)) == []
    assert v.read_json(out / "vlm_eval_cases.json")["cases"][0]["raw_predicted_count"] == 1


def test_missing_labels_not_a_clean_negative(tmp_path):
    directory, label, _ = setup_case(tmp_path, rows=[])
    label.unlink()
    case = v.evaluate_case(directory, label, "case")
    assert case["expected_count"] is None
    assert case["sets"][0]["metrics"] is None and not case["baseline_ready"]
