"""All drawing scope/visibility truth here is synthetic; no model invocation."""
import csv
import json
from pathlib import Path

import fitz
import pytest
from PIL import Image

from src import vision_baseline as b
from src import vlm_eval as v


def dump(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    b.write_json(path, obj)


def pdf(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with fitz.open() as document:
        document.new_page(width=200, height=200)
        document.save(path)


def review(basis="drawing_document"):
    return {"reviewed_by": "Synthetic Reviewer", "reviewed_at": "2026-09-07",
            "basis": basis, "evidence": "synthetic fixture, not real benchmark truth"}


def fixture(tmp_path, zero=False, lane="whole_page", verified=False):
    root = tmp_path / "repo"
    inputs = root / "data/gold/clean_examples"
    source = inputs / "case.pdf"
    expected = root / "data/gold/barlistexpected/case.pdf"
    pdf(source)
    pdf(expected)
    label = root / "data/gold/labeled20/case.gold.csv"
    label.parent.mkdir(parents=True)
    with label.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(v.FIELDS) + ["ambiguity", "review_status"])
        writer.writeheader()
        if not zero:
            writer.writerow(dict(BarSize="#5", Quantity="10", BarMark="A", Spacing="",
                                 ambiguity="original ambiguity; do not reinterpret",
                                 review_status="verified" if verified else "unverified_transcription"))
    selection = root / "selection.csv"
    with selection.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["input_pdf", "expected_pdf", "gold_csv"])
        writer.writeheader()
        writer.writerow(dict(input_pdf="case.pdf", expected_pdf="../barlistexpected/case.pdf",
                             gold_csv="data/gold/labeled20/case.gold.csv"))
    corpus = root / "corpus.jsonl"
    corpus.write_text(json.dumps({"source_id": "case.pdf", "untrusted_field": "never defines truth"}) + "\n")
    data = tmp_path / "benchmark"
    manifest = b.seed(selection, root, inputs, corpus, data)
    annotation = v.read_json(data / "annotations.json")
    a = annotation["cases"]["case"]
    a.update(scope_annotation_status="verified", scope_review=review())
    a["scopes"] = [dict(scope_id="detail-a", page=1, bbox_pdf_points=[0, 0, 100, 100], review=review())]
    for row in a["rows"]:
        row.update(scope_verified=True, review=review(),
                   relationships=[dict(scope_id="detail-a", relation="directly_visible_in_scope", evidence="fixture")])
        for field, entry in row["fields"].items():
            entry.update(state="not_present" if field == "Spacing" else "visible_direct",
                         should_vision_produce="no" if field == "Spacing" else "yes",
                         scope_ids=["detail-a"], evidence="fixture")
    a["negative_scope"] = dict(scope_verified=True, scope_ids=["detail-a"], review=review())
    a["evaluation_sets"] = [dict(id="set-a", scope_ids=["detail-a"], expected_rows=[] if zero else [0])]
    dump(data / "annotations.json", annotation)
    run = tmp_path / "run"
    case_dir = run / "case"
    call = case_dir / "debug/calls/primary"
    call.mkdir(parents=True)
    image = case_dir / "debug/images/source.png"
    image.parent.mkdir(parents=True)
    Image.new("RGB", (200, 200), "white").save(image)
    (call / "prompt.txt").write_text("synthetic prompt")
    contexts = {"whole_page": "bar_takeoff_page_1", "schedule": "schedule_crop_page_1", "parameters": "params:pad"}
    raw_row = dict(bar_size="#5", quantity=10, bar_marks=["A"])
    if lane == "schedule":
        raw_row = dict(bar_size="#5", quantity=10, bar_mark="A")
    payload = ({"schedule_rows": [] if zero else [raw_row]} if lane == "schedule" else
               {"width": 10} if lane == "parameters" else
               {"structures": [{"rebar_callouts": [] if zero else [raw_row]}]})
    for name in ("response_raw.txt", "response_parsed.json"):
        dump(call / name, payload)
    request = dict(context=contexts[lane], model="synthetic-model", temperature=0, max_tokens=100,
                   prompt_path="prompt.txt", prompt_sha256=v.digest(call / "prompt.txt"),
                   image_path="images/source.png", image_sha256=v.digest(image),
                   image_size={"w": 200, "h": 200}, image_media_type="image/png", exact_cache_enabled=False)
    dump(call / "request.json", request)
    dump(call / "source_image.json", dict(case_id="case", call_id="primary", page=1, lane=lane,
         pdf_sha256=v.digest(source), image_sha256=v.digest(image), bbox_pdf_points=[0, 0, 200, 200]))
    dump(call / "result.json", dict(cache_hit=False, stop_reason="end_turn", outcome="ok",
                                   usage={"input_tokens": 1, "output_tokens": 1}))
    dump(call / "usage.json", {"input_tokens": 1, "output_tokens": 1})
    config = dict(model="synthetic-model", provider="synthetic-provider", dpi=150, ocr=False,
                  prompt_profile="synthetic", region_split=False, two_pass=True,
                  exact_cache={"enabled": False}, git={"commit": "a" * 40, "dirty": False},
                  retrieval_corpus={"exists": False, "sha256": None}, retrieval_enabled=False)
    config_path = case_dir / "debug/run_config.json"
    dump(config_path, config)
    plan = v.read_json(data / "run_contract.json")
    p = plan["cases"]["case"]
    p.update(inventory_status="complete", inventory_review=review("pinned_configuration"),
             run_config_sha256=v.digest(config_path), retrieval={"mode": "off", "corpus_sha256": None})
    p["lane_plan"] = {name: dict(disposition="not_applicable", reason="synthetic pinned configuration", slots=[])
                      for name in b.LANES}
    p["lane_plan"][lane] = dict(disposition="expected", slots=[
        dict(slot_id="primary", call_id="primary", page=1, scope_ids=["detail-a"],
             request={"model": "synthetic-model", "provider": "synthetic-provider", "temperature": 0, "max_tokens": 100})])
    p["evaluation_sets"] = [dict(id="set-a", calls=[dict(slot_id="primary", role="primary")])]
    dump(data / "run_contract.json", plan)
    return dict(data=data, run=run, case_dir=case_dir, call=call, label=label, manifest=manifest,
                annotation=annotation, plan=plan, corpus=corpus)


def check(f, out="result"):
    dump(f["data"] / "annotations.json", f["annotation"])
    dump(f["data"] / "run_contract.json", f["plan"])
    return b.check(f["data"] / "manifest.json", f["data"] / "annotations.json",
                   f["data"] / "run_contract.json", f["run"], f["data"] / out)


def row(f):
    return f["annotation"]["cases"]["case"]["rows"][0]


def test_direct_visible_complete_capture_ready(tmp_path):
    f = fixture(tmp_path)
    report = check(f)
    assert report["status"] == "READY"
    assert report["cases"][0]["capture"]["status"] == "capture_complete"
    assert report["eligibility_exported"]
    export = v.read_json(f["data"] / "result/eligibility.json")
    assert export["cases"]["case"]["sets"][0]["fields"]["0"]["Quantity"]["status"] == "drawing_visible"


def test_computed_quantity_not_raw_error(tmp_path):
    f = fixture(tmp_path)
    row(f)["fields"]["Quantity"].update(state="computed_downstream", should_vision_produce="no")
    for name in ("response_raw.txt", "response_parsed.json"):
        payload = v.read_json(f["call"] / name)
        payload["structures"][0]["rebar_callouts"][0]["quantity"] = None
        dump(f["call"] / name, payload)
    assert check(f)["status"] == "READY"
    export = v.read_json(f["data"] / "result/eligibility.json")
    result = v.evaluate_case(f["case_dir"], f["label"], "case", export["cases"]["case"])
    assert result["sets"][0]["metrics"]["fields"]["Quantity"]["support"] == 0


@pytest.mark.parametrize("state,intent,mapped", [("ambiguous", "no", "ambiguous"),
    ("visible_derived", "yes", "eligibility_unresolved"), ("not_present", "no", "not_represented")])
def test_visibility_states_preserved(tmp_path, state, intent, mapped):
    f = fixture(tmp_path)
    row(f)["fields"]["Quantity"].update(state=state, should_vision_produce=intent)
    assert check(f)["status"] == "READY"
    field = v.read_json(f["data"] / "result/eligibility.json")["cases"]["case"]["sets"][0]["fields"]["0"]["Quantity"]
    assert field["source_visibility_state"] == state and field["status"] == mapped


def test_unresolved_scope_not_ready(tmp_path):
    f = fixture(tmp_path)
    row(f)["scope_verified"] = False
    report = check(f)
    assert report["status"] == "NOT_READY"
    assert report["rows_requiring_human_scope_annotation"] == 1
    assert "row_scope_unresolved" in report["reason_counts"]
    assert not (f["data"] / "result/eligibility.json").exists()


def test_row_directly_visible_one_scope(tmp_path):
    f = fixture(tmp_path)
    scopes, rows = b.validate_annotations(f["manifest"]["cases"][0], f["annotation"]["cases"]["case"])
    assert set(scopes) == {"detail-a"}
    assert rows[0]["relationships"][0]["relation"] == "directly_visible_in_scope"


def test_row_requires_two_locations(tmp_path):
    f = fixture(tmp_path)
    a = f["annotation"]["cases"]["case"]
    a["scopes"].append(dict(scope_id="detail-b", page=1, bbox_pdf_points=[100, 100, 100, 100], review=review()))
    row(f)["relationships"].append(dict(scope_id="detail-b", relation="requires_other_scope", evidence="fixture"))
    row(f)["fields"]["Quantity"]["scope_ids"] = ["detail-a", "detail-b"]
    a["evaluation_sets"][0]["scope_ids"].append("detail-b")
    f["plan"]["cases"]["case"]["lane_plan"]["whole_page"]["slots"][0]["scope_ids"].append("detail-b")
    assert check(f)["status"] == "READY"


def test_required_second_scope_missing_blocks_export(tmp_path):
    f = fixture(tmp_path)
    row(f)["relationships"].append(dict(scope_id="other", relation="requires_other_scope", evidence="fixture"))
    assert check(f)["status"] == "NOT_READY"


def test_schedule_truth(tmp_path):
    assert check(fixture(tmp_path, lane="schedule"))["status"] == "READY"


def test_params_no_truth_not_forced_into_bar_score(tmp_path):
    f = fixture(tmp_path, lane="parameters")
    report = check(f)
    assert report["status"] == "NOT_READY"
    assert report["cases"][0]["lanes"]["parameters"] == dict(present=True, observed_call_count=1,
        benchmarkable=False, truth_status="parameter_truth_unavailable")
    assert "parameter_truth_unavailable" in report["reason_counts"]
    assert report["cases"][0]["capture"]["capture_complete"]


@pytest.mark.parametrize("name", ["response_raw.txt", "response_parsed.json", "source_image.json", "usage.json"])
def test_missing_required_artifact_excludes_case(tmp_path, name):
    f = fixture(tmp_path)
    (f["call"] / name).unlink()
    report = check(f)
    assert report["status"] == "NOT_READY" and report["capture_incomplete_cases"] == 1
    assert report["cases"][0]["excluded_from_metrics"]
    assert name in report["cases"][0]["capture"]["observed_calls"][0]["missing_artifacts"]
    assert not report["eligibility_exported"]


@pytest.mark.parametrize("raw", ["bad JSON", "null", "[]", '{"structures": {}}'])
def test_malformed_raw(tmp_path, raw):
    f = fixture(tmp_path)
    (f["call"] / "response_raw.txt").write_text(raw)
    call = check(f)["cases"][0]["capture"]["observed_calls"][0]
    assert call["status"] == "malformed_response"
    assert call["malformed_artifacts"]


def test_routing_skip_requires_captured_decision(tmp_path):
    f = fixture(tmp_path)
    plan = f["plan"]["cases"]["case"]
    decision = f["case_dir"] / "debug/decisions/schedule.json"
    dump(decision, dict(case_id="case", lane="schedule", state="skipped_by_routing", reason="synthetic route",
                        run_config_sha256=plan["run_config_sha256"]))
    plan["lane_plan"]["schedule"] = dict(disposition="skipped_by_routing", slots=[], reason="synthetic route",
        decision={"path": "debug/decisions/schedule.json", "sha256": v.digest(decision)})
    assert check(f)["status"] == "READY"
    decision.unlink()
    report = check(f, "missing-decision")
    assert report["status"] == "NOT_READY"
    assert "routing_decision_hash_mismatch" in report["reason_counts"]


def test_missing_entire_expected_call_visible(tmp_path):
    f = fixture(tmp_path)
    slots = f["plan"]["cases"]["case"]["lane_plan"]["whole_page"]["slots"]
    slots.append(dict(slots[0], slot_id="second", call_id="absent"))
    report = check(f)
    assert "expected_call_missing" in report["reason_counts"]
    assert any(c.get("call_id") == "absent" and c.get("observed_status") == "missing_artifact"
               for c in report["cases"][0]["capture"]["expected_calls"])


def test_unknown_inventory_not_inferred_from_complete_files(tmp_path):
    f = fixture(tmp_path)
    f["plan"]["cases"]["case"]["inventory_status"] = "unresolved"
    report = check(f)
    assert report["status"] == "NOT_READY"
    assert report["cases"][0]["capture"]["observed_calls"][0]["status"] == "completed_call"
    assert "expected_inventory_unresolved" in report["reason_counts"]


@pytest.mark.parametrize("verified", [False, True])
def test_transcription_independent_of_scope(tmp_path, verified):
    f = fixture(tmp_path, verified=verified)
    ready = check(f)
    assert ready["status"] == "READY" and ready["verified_transcription_rows"] == int(verified)
    row(f)["scope_verified"] = False
    unresolved = check(f, "scope-unresolved")
    assert unresolved["status"] == "NOT_READY"
    assert unresolved["verified_transcription_rows"] == int(verified)


def test_retrieval_overlap_flag_not_automatic_invalidation(tmp_path):
    f = fixture(tmp_path)
    report = check(f)
    assert report["status"] == "READY" and report["retrieval_overlap_cases"] == 1
    overlap = report["cases"][0]["retrieval"]
    assert overlap["matching_entries"][0]["source_id"] == "case.pdf"
    assert overlap["invalidates_benchmark"] is False
    assert b.overlap(Path("other.pdf"), [], True)["retrieval_overlap"] is False
    assert b.overlap(Path("other.pdf"), [], False)["retrieval_overlap"] == "unresolved"


def test_zero_row_false_positive_scope(tmp_path):
    f = fixture(tmp_path, zero=True)
    for name in ("response_raw.txt", "response_parsed.json"):
        dump(f["call"] / name, {"structures": [{"rebar_callouts": [{"bar_size": "#5", "quantity": 3}]}]})
    assert check(f)["status"] == "READY"
    export = v.read_json(f["data"] / "result/eligibility.json")
    result = v.evaluate_case(f["case_dir"], f["label"], "case", export["cases"]["case"])
    assert result["sets"][0]["extra_count"] == 1


def test_zero_row_without_negative_signoff_not_ready(tmp_path):
    f = fixture(tmp_path, zero=True)
    f["annotation"]["cases"]["case"]["negative_scope"]["scope_verified"] = False
    assert "negative_scope_unresolved" in check(f)["reason_counts"]


def test_no_truth_from_model_outputs_in_seed(tmp_path):
    f = fixture(tmp_path)
    seeded = b.seed(Path(f["manifest"]["selection"]["path"]),
                    f["label"].parents[3], f["label"].parents[1] / "clean_examples",
                    f["corpus"], tmp_path / "seed-again")
    annotation = v.read_json(tmp_path / "seed-again/annotations.json")["cases"]["case"]
    assert annotation["scopes"] == [] and annotation["scope_annotation_status"] == "unresolved"
    assert all(field["state"] == "unresolved" for field in annotation["rows"][0]["fields"].values())
    assert seeded["cases"][0]["rows"][0]["transcription"]["ambiguity"] == "original ambiguity; do not reinterpret"
    assert seeded == f["manifest"]


def test_review_roundtrip_and_readonly_truth(tmp_path):
    f = fixture(tmp_path)
    sheet = tmp_path / "review.csv"
    b.export_review(f["manifest"], f["annotation"], sheet)
    merged = b.import_review(f["manifest"], f["annotation"], sheet)
    assert merged == f["annotation"]
    with sheet.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    rows[0]["transcription_verified"] = "true"
    with sheet.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=b.REVIEW_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(b.ContractError, match="read_only_transcription_changed"):
        b.import_review(f["manifest"], f["annotation"], sheet)


def test_all_sources_immutable(tmp_path):
    f = fixture(tmp_path)
    paths = [p for p in tmp_path.rglob("*") if p.is_file()]
    before = {str(p): (v.digest(p), p.stat().st_mtime_ns) for p in paths}
    # Call directly so fixture helper does not rewrite annotation input files.
    report = b.check(f["data"] / "manifest.json", f["data"] / "annotations.json",
                     f["data"] / "run_contract.json", f["run"], tmp_path / "report")
    assert report["status"] == "READY"
    assert before == {str(p): (v.digest(p), p.stat().st_mtime_ns) for p in paths}


def test_incomplete_call_excludes_other_complete_calls(tmp_path):
    f = fixture(tmp_path)
    import shutil
    second = f["call"].parent / "second"
    shutil.copytree(f["call"], second)
    (second / "response_raw.txt").unlink()
    slot = f["plan"]["cases"]["case"]["lane_plan"]["whole_page"]["slots"][0]
    f["plan"]["cases"]["case"]["lane_plan"]["whole_page"]["slots"].append(dict(slot, slot_id="second", call_id="second"))
    report = check(f)
    assert not report["eligibility_exported"]
    assert report["cases"][0]["excluded_from_metrics"]


def test_stale_binding_blocks_ready(tmp_path):
    f = fixture(tmp_path)
    f["annotation"]["benchmark_sha256"] = "wrong"
    assert "stale_benchmark_binding" in check(f)["reason_counts"]


def test_source_geometry_must_cover_independent_scope(tmp_path):
    f = fixture(tmp_path)
    source = v.read_json(f["call"] / "source_image.json")
    source["bbox_pdf_points"] = [0, 0, 10, 10]
    dump(f["call"] / "source_image.json", source)
    report = check(f)
    assert "scope_not_available_in_source_image" in report["reason_counts"]


def test_raw_parsed_disagreement_blocks_ready(tmp_path):
    f = fixture(tmp_path)
    dump(f["call"] / "response_parsed.json", {"structures": []})
    report = check(f)
    assert not report["eligibility_exported"]
    assert "raw_parsed_disagreement" in report["cases"][0]["capture"]["observed_calls"][0]["reasons"]


def test_expected_lane_can_have_a_routing_skipped_slot(tmp_path):
    f = fixture(tmp_path)
    plan = f["plan"]["cases"]["case"]
    event = f["case_dir"] / "debug/decisions/second.json"
    dump(event, dict(case_id="case", lane="whole_page", slot_id="second", page=1,
                     state="skipped_by_routing", reason="synthetic branch",
                     run_config_sha256=plan["run_config_sha256"]))
    plan["lane_plan"]["whole_page"]["slots"].append(dict(slot_id="second", call_id=None, page=1,
         disposition="skipped_by_routing", reason="synthetic branch",
         decision={"path": "debug/decisions/second.json", "sha256": v.digest(event)}))
    report = check(f)
    assert report["status"] == "READY"
    assert any(c.get("slot_id") == "second" and c["status"] == "skipped_by_routing"
               for c in report["cases"][0]["capture"]["expected_calls"])


def test_complete_params_capture_may_be_unscored_beside_bar_lane(tmp_path):
    import shutil
    f = fixture(tmp_path)
    call = f["call"].parent / "params"
    shutil.copytree(f["call"], call)
    request = v.read_json(call / "request.json")
    request["context"] = "params:pad"
    dump(call / "request.json", request)
    identity = v.read_json(call / "source_image.json")
    identity.update(call_id="params", lane="parameters")
    dump(call / "source_image.json", identity)
    for name in ("response_raw.txt", "response_parsed.json"):
        dump(call / name, {"length": 10})
    slots = f["plan"]["cases"]["case"]["lane_plan"]
    slots["parameters"] = dict(disposition="expected",
        slots=[dict(slots["whole_page"]["slots"][0], call_id="params", slot_id="params")])
    report = check(f)
    assert report["status"] == "READY"
    assert not report["cases"][0]["lanes"]["parameters"]["benchmarkable"]
    assert report["observed_call_count"] == 2


def test_required_non_scored_lane_capture_still_blocks_case(tmp_path):
    f = fixture(tmp_path)
    slots = f["plan"]["cases"]["case"]["lane_plan"]
    slots["parameters"] = dict(disposition="expected",
        slots=[dict(slots["whole_page"]["slots"][0], call_id="params-missing", slot_id="params")])
    assert check(f)["capture_incomplete_cases"] == 1


def test_retrieval_on_requires_pinned_corpus_and_effective_state(tmp_path):
    f = fixture(tmp_path)
    path = f["case_dir"] / "debug/run_config.json"
    config = v.read_json(path)
    config.update(retrieval_enabled=True,
                  retrieval_corpus=dict(path=str(f["corpus"]), exists=True, sha256=v.digest(f["corpus"])))
    dump(path, config)
    plan = f["plan"]["cases"]["case"]
    plan.update(run_config_sha256=v.digest(path), retrieval=dict(mode="on", corpus_sha256=v.digest(f["corpus"])))
    assert check(f)["status"] == "READY"
    plan["retrieval"]["corpus_sha256"] = "incorrect"
    assert "retrieval_corpus_hash_mismatch" in check(f, "stale-corpus")["reason_counts"]


def test_downstream_only_row_not_forced_into_raw_target(tmp_path):
    f = fixture(tmp_path)
    row(f)["relationships"][0]["relation"] = "computed_downstream"
    assert "downstream_only_row_not_raw_target" in check(f)["reason_counts"]


def test_annotation_cannot_override_verification_or_ambiguity(tmp_path):
    f = fixture(tmp_path)
    row(f)["transcription_verified"] = True
    row(f)["ambiguity"] = ""
    report = check(f)
    assert report["verified_transcription_rows"] == 0 and report["original_ambiguity_flags"] == 1


@pytest.mark.parametrize("value", [True, 0, 2, "1"])
def test_invalid_scope_page(tmp_path, value):
    f = fixture(tmp_path)
    f["annotation"]["cases"]["case"]["scopes"][0]["page"] = value
    assert check(f)["status"] == "NOT_READY"


def test_invalid_image_not_accepted_by_forged_matching_hash(tmp_path):
    f = fixture(tmp_path)
    image = f["case_dir"] / "debug/images/source.png"
    image.write_bytes(b"not an image")
    for name in ("request.json", "source_image.json"):
        obj = v.read_json(f["call"] / name)
        obj["image_sha256"] = v.digest(image)
        dump(f["call"] / name, obj)
    report = check(f)
    assert report["status"] == "NOT_READY"
    assert report["cases"][0]["capture"]["observed_calls"][0]["malformed_artifacts"]


def test_case_partial_artifact_export_gate(tmp_path):
    f = fixture(tmp_path)
    out = f["data"] / "result"
    with pytest.raises(ValueError, match="overlap"):
        b.check(f["data"] / "manifest.json", f["data"] / "annotations.json",
                f["data"] / "run_contract.json", f["run"], f["run"] / "report")
    check(f)
    with pytest.raises(ValueError, match="new or empty"):
        b.check(f["data"] / "manifest.json", f["data"] / "annotations.json",
                f["data"] / "run_contract.json", f["run"], out)


def test_visible_field_without_expected_value_is_unscored_not_invented(tmp_path):
    f = fixture(tmp_path)
    row(f)["fields"]["Spacing"].update(state="visible_direct", should_vision_produce="yes")
    report = check(f)
    assert report["status"] == "READY"
    assert report["cases"][0]["expected_field_value_counts"]["Spacing"] == 0
    assert report["cases"][0]["scored_field_support"]["Spacing"] == 0
    assert row(f)["fields"]["Spacing"]["state"] == "visible_direct"
