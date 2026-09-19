"""Offline benchmark annotation and complete-capture gate; never invokes Vision.

No drawing interpretation occurs here. Seed reads PDF metadata, existing CSV
transcriptions, and corpus source IDs only. Observed calls never seed truth.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
from collections import Counter
from pathlib import Path

from . import vlm_eval as evaluator

VERSION = 1
FIELDS = evaluator.FIELDS
LANES = tuple(sorted(evaluator.ROW_LANES)) + ("parameters", "routing")
VISIBILITY = {
    "visible_direct": "The exact value is printed or depicted in the available image.",
    "visible_derived": "A human could derive it from visible information; the exact value is not printed.",
    "computed_downstream": "The intended pipeline contract deliberately reserves it for deterministic calculation.",
    "not_present": "The information is unavailable in the identified Vision scope.",
    "ambiguous": "A human cannot confidently determine a single value from the scope.",
    "unresolved": "Human visibility annotation has not been completed.",
}
RELATIONSHIPS = {
    "directly_visible_in_scope": "This scope directly depicts the expected row.",
    "supported_by_scope": "This scope contributes independent evidence for the row, not necessarily all fields.",
    "requires_other_scope": "This referenced scope is additionally required to interpret the row.",
    "computed_downstream": "The row is a downstream result, not a direct row-transcription target.",
    "scope_unresolved": "Human row-to-scope annotation has not been completed.",
}
TO_EVALUATOR = {
    "visible_direct": "drawing_visible", "visible_derived": "eligibility_unresolved",
    "computed_downstream": "computed_downstream", "not_present": "not_represented",
    "ambiguous": "ambiguous", "unresolved": "eligibility_unresolved",
}
REQUIRED_ARTIFACTS = ("request.json", "prompt.txt", "source_image.json",
                      "response_raw.txt", "response_parsed.json", "result.json", "usage.json")


class ContractError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise ContractError(reason)


def object_json(path):
    value = evaluator.read_json(path)
    require(isinstance(value, dict), "object_required")
    return value


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")


def reference(path):
    return {"path": str(path.resolve()), "sha256": evaluator.digest(path) if path.is_file() else None}


def review_template():
    return {"reviewed_by": "", "reviewed_at": "", "basis": "drawing_document", "evidence": ""}


def reviewed(review, basis="drawing_document"):
    return (isinstance(review, dict) and review.get("basis") == basis
            and all(isinstance(review.get(k), str) and review[k].strip()
                    for k in ("reviewed_by", "reviewed_at", "evidence")))


def corpus_index(path):
    """Exact source IDs only: never use retrieved dimensions, marks, or outputs."""
    entries = []
    if not path.is_file():
        return [], False
    import hashlib
    try:
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            row = json.loads(line)
            require(isinstance(row, dict) and isinstance(row.get("source_id"), str), "corpus_source_id_missing")
            entries.append({"line_number": line_number, "source_id": row["source_id"],
                            "entry_sha256": hashlib.sha256(line.encode("utf-8")).hexdigest()})
    except (OSError, ValueError):
        return [], False
    return entries, True


def overlap(pdf, entries, complete):
    matches = [entry for entry in entries if Path(entry["source_id"]).name == pdf.name]
    return {"retrieval_overlap": bool(matches) if complete else "unresolved", "matching_entries": matches,
            "match_policy": "exact_source_id_basename", "invalidates_benchmark": False}


def seed(selection, repo, input_root, corpus, out):
    evaluator.protect_output(out, [selection, input_root, corpus, repo / "data/gold/labeled20"])
    import fitz
    with selection.open(newline="", encoding="utf-8") as stream:
        records = list(csv.DictReader(stream))
    entries, corpus_complete = corpus_index(corpus)
    cases, annotation_cases, plan_cases = [], {}, {}
    for record in records:
        pdf = (input_root / record["input_pdf"]).resolve()
        label = (repo / record["gold_csv"]).resolve()
        expected_pdf = (input_root / record["expected_pdf"]).resolve()
        case_id = pdf.stem
        require(case_id not in annotation_cases, "duplicate_case_id")
        labels = evaluator.load_expected(label, case_id)
        pages = []
        if pdf.is_file():
            with fitz.open(pdf) as document:
                pages = [{"page": i + 1, "width_pt": page.rect.width, "height_pt": page.rect.height}
                         for i, page in enumerate(document)]
        rows = [{"row_index": e.row_index, "transcription": e.raw,
                 "transcription_verified": e.verified} for e in labels]
        cases.append({"case_id": case_id, "pdf": reference(pdf), "expected_barlist": reference(label),
                      "expected_barlist_pdf": reference(expected_pdf), "pages": pages,
                      "verification_status": "verified" if labels and all(e.verified for e in labels) else "unverified",
                      "scope_annotation_status": "unresolved", "notes": record.get("why_selected", ""),
                      "coverage_axes": record.get("axes", ""), "rows": rows,
                      "retrieval": overlap(pdf, entries, corpus_complete)})
        annotation_cases[case_id] = {
            "scope_annotation_status": "unresolved", "scope_review": review_template(), "scopes": [],
            "rows": [{"row_index": e.row_index, "scope_verified": False,
                      "review": review_template(), "relationships": [],
                      "fields": {name: {"state": "unresolved", "scope_ids": [],
                                        "should_vision_produce": "unresolved", "evidence": ""}
                                 for name in FIELDS}} for e in labels],
            "negative_scope": {"scope_verified": False, "scope_ids": [], "review": review_template()},
            "evaluation_sets": [],
        }
        plan_cases[case_id] = {
            "inventory_status": "unresolved",
            "inventory_review": dict(review_template(), basis="pinned_configuration"),
            "run_config_sha256": None, "retrieval": {"mode": "unresolved", "corpus_sha256": None},
            "lane_plan": {lane: {"disposition": "unresolved", "reason": "", "slots": []} for lane in LANES},
            "evaluation_sets": [],
        }
    manifest = {"version": VERSION, "benchmark_id": "baseline20", "selection": reference(selection),
                "corpus": dict(reference(corpus), entry_count=len(entries), index_complete=corpus_complete),
                "cases": cases}
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    write_json(manifest_path, manifest)
    annotations = {"version": VERSION, "benchmark_sha256": evaluator.digest(manifest_path), "cases": annotation_cases}
    plan = {"version": VERSION, "benchmark_sha256": evaluator.digest(manifest_path), "cases": plan_cases}
    write_json(out / "annotations.json", annotations)
    write_json(out / "run_contract.json", plan)
    export_review(manifest, annotations, out / "review.csv")
    return manifest


REVIEW_COLUMNS = ("case_id", "row_index", "field", "expected_value", "original_ambiguity",
                  "transcription_verified", "state", "should_vision_produce", "field_scope_ids",
                  "field_evidence", "relationships_json", "scope_verified", "reviewed_by",
                  "reviewed_at", "review_evidence")


def export_review(manifest, annotations, path):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=REVIEW_COLUMNS)
        writer.writeheader()
        for case in manifest["cases"]:
            ann = {r["row_index"]: r for r in annotations["cases"][case["case_id"]]["rows"]}
            for row in case["rows"]:
                a = ann[row["row_index"]]
                for name in FIELDS:
                    f = a["fields"][name]
                    writer.writerow(dict(case_id=case["case_id"], row_index=row["row_index"], field=name,
                        expected_value=row["transcription"].get(name) or "",
                        original_ambiguity=row["transcription"].get("ambiguity") or "",
                        transcription_verified=str(row["transcription_verified"]).lower(),
                        state=f["state"], should_vision_produce=f["should_vision_produce"],
                        field_scope_ids=json.dumps(f["scope_ids"]), field_evidence=f["evidence"],
                        relationships_json=json.dumps(a["relationships"]), scope_verified=str(a["scope_verified"]).lower(),
                        reviewed_by=a["review"]["reviewed_by"], reviewed_at=a["review"]["reviewed_at"],
                        review_evidence=a["review"]["evidence"]))


def import_review(manifest, annotations, path):
    """Only editable annotation cells may change; conflicting repeated row cells fail."""
    result = json.loads(json.dumps(annotations))
    truth = {(c["case_id"], r["row_index"]): r for c in manifest["cases"] for r in c["rows"]}
    targets = {(cid, r["row_index"]): r for cid, c in result["cases"].items() for r in c["rows"]}
    seen, row_updates = set(), {}
    with path.open(newline="", encoding="utf-8") as stream:
        for cell in csv.DictReader(stream):
            key = (cell["case_id"], int(cell["row_index"]))
            name = cell["field"]
            require(key in truth and name in FIELDS and (*key, name) not in seen, "invalid_review_row")
            source = truth[key]
            require(cell["expected_value"] == (source["transcription"].get(name) or "")
                    and cell["original_ambiguity"] == (source["transcription"].get("ambiguity") or "")
                    and cell["transcription_verified"] == str(source["transcription_verified"]).lower(),
                    "read_only_transcription_changed")
            require(cell["state"] in VISIBILITY and cell["should_vision_produce"] in ("yes", "no", "unresolved"),
                    "invalid_field_annotation")
            require(cell["scope_verified"] in ("true", "false"), "invalid_scope_verification")
            scopes, relationships = json.loads(cell["field_scope_ids"]), json.loads(cell["relationships_json"])
            require(isinstance(scopes, list) and all(isinstance(s, str) for s in scopes)
                    and isinstance(relationships, list), "invalid_scope_list")
            update = {"scope_verified": cell["scope_verified"] == "true", "relationships": relationships,
                      "review": {"basis": "drawing_document", "reviewed_by": cell["reviewed_by"],
                                 "reviewed_at": cell["reviewed_at"], "evidence": cell["review_evidence"]}}
            require(key not in row_updates or row_updates[key] == update, "conflicting_row_review_cells")
            row_updates[key] = update
            targets[key].update(update)
            targets[key]["fields"][name] = {"state": cell["state"], "scope_ids": scopes,
                                            "should_vision_produce": cell["should_vision_produce"],
                                            "evidence": cell["field_evidence"]}
            seen.add((*key, name))
    require(len(seen) == len(truth) * len(FIELDS), "review_rows_missing")
    return result


def rectangle(value):
    return (isinstance(value, list) and len(value) == 4
            and all(type(x) in (int, float) and math.isfinite(x) for x in value)
            and value[0] >= 0 and value[1] >= 0 and value[2] > 0 and value[3] > 0)


def contains(outer, inner):
    x, y, w, h = outer
    a, b, c, d = inner
    return x <= a and y <= b and a + c <= x + w + 1e-6 and b + d <= y + h + 1e-6


def validate_annotations(case, annotation):
    """Validate human declarations without interpreting drawings or predictions."""
    require(annotation.get("scope_annotation_status") == "verified"
            and reviewed(annotation.get("scope_review")), "scope_annotation_unresolved")
    pages = {p["page"]: p for p in case["pages"]}
    scopes = {}
    for scope in annotation["scopes"]:
        sid = scope.get("scope_id")
        require(isinstance(sid, str) and sid and sid not in scopes, "invalid_scope_id")
        require(type(scope.get("page")) is int and scope["page"] in pages
                and reviewed(scope.get("review")), "unverified_source_scope")
        require(rectangle(scope.get("bbox_pdf_points")), "source_scope_rectangle_required")
        page = pages[scope["page"]]
        require(contains([0, 0, page["width_pt"], page["height_pt"]], scope["bbox_pdf_points"]),
                "scope_outside_document_page")
        scopes[sid] = scope
    require(bool(scopes), "source_scopes_unresolved")
    truth = {r["row_index"]: r for r in case["rows"]}
    rows = {}
    for row in annotation["rows"]:
        index = row["row_index"]
        require(type(index) is int and index in truth and index not in rows, "invalid_annotation_row")
        require(row.get("scope_verified") is True and reviewed(row.get("review")), "row_scope_unresolved")
        related = set()
        for relation in row["relationships"]:
            require(relation.get("relation") in RELATIONSHIPS
                    and relation["relation"] != "scope_unresolved", "row_relationship_unresolved")
            sid = relation.get("scope_id")
            require(sid in scopes and isinstance(relation.get("evidence"), str) and relation["evidence"].strip(),
                    "row_scope_evidence_missing")
            related.add(sid)
        require(bool(related), "row_relationship_unresolved")
        require(set(row["fields"]) == set(FIELDS), "field_annotations_incomplete")
        for name, field in row["fields"].items():
            require(field.get("state") in VISIBILITY and field["state"] != "unresolved", "field_visibility_unresolved")
            require(field.get("should_vision_produce") in ("yes", "no"), "vision_intent_unresolved")
            require(isinstance(field.get("scope_ids"), list) and field["scope_ids"]
                    and all(sid in related for sid in field["scope_ids"]), "field_scope_unresolved")
            require(isinstance(field.get("evidence"), str) and field["evidence"].strip(), "field_evidence_missing")
            if field["state"] in ("computed_downstream", "not_present", "ambiguous"):
                require(field["should_vision_produce"] == "no", "visibility_intent_contradiction")
        rows[index] = row
    require(set(rows) == set(truth), "annotation_rows_missing")
    if not truth:
        negative = annotation["negative_scope"]
        require(negative.get("scope_verified") is True and reviewed(negative.get("review"))
                and negative.get("scope_ids") and all(s in scopes for s in negative["scope_ids"]),
                "negative_scope_unresolved")
    seen_rows, seen_scopes, seen_ids = set(), set(), set()
    require(annotation.get("evaluation_sets"), "evaluation_scopes_unresolved")
    for scope_set in annotation["evaluation_sets"]:
        require(isinstance(scope_set.get("id"), str) and scope_set["id"] not in seen_ids, "duplicate_evaluation_set")
        ids, indices = scope_set["scope_ids"], scope_set["expected_rows"]
        require(isinstance(ids, list) and ids and all(s in scopes for s in ids), "invalid_evaluation_scopes")
        require(not seen_scopes.intersection(ids), "overlapping_evaluation_scopes")
        require(isinstance(indices, list) and all(type(i) is int and i in rows for i in indices)
                and len(set(indices)) == len(indices) and not seen_rows.intersection(indices), "overlapping_row_scopes")
        require(len({scopes[s]["page"] for s in ids}) == 1, "multi_page_evaluator_scope_unsupported")
        for index in indices:
            require(all(r["scope_id"] in ids for r in rows[index]["relationships"]), "row_requires_other_evaluation_scope")
        seen_rows.update(indices)
        seen_scopes.update(ids)
        seen_ids.add(scope_set["id"])
    require(seen_rows == set(rows), "expected_rows_not_scoped")
    if not truth:
        require(set(annotation["negative_scope"]["scope_ids"]) <= seen_scopes, "negative_scope_not_evaluated")
    return scopes, rows


def effective(value):
    return value.get("effective") if isinstance(value, dict) else value


def audit_call(case_dir, case, call_id, config):
    path = case_dir / "debug/calls" / call_id
    missing = [name for name in REQUIRED_ARTIFACTS if not (path / name).is_file()]
    malformed, reasons, objects = [], [], {}
    for name in ("request.json", "source_image.json", "response_raw.txt", "response_parsed.json",
                 "result.json", "usage.json"):
        if name in missing:
            continue
        try:
            objects[name] = object_json(path / name)
        except (OSError, ValueError) as exc:
            malformed.append({"artifact": str(path / name), "reason": str(exc)})
    request, identity = objects.get("request.json", {}), objects.get("source_image.json", {})
    context = str(request.get("context") or call_id)
    lane, context_page = evaluator.classify_call(context)
    raw, parsed = objects.get("response_raw.txt"), objects.get("response_parsed.json")
    if raw is not None:
        _, errors = evaluator.response_rows(raw, lane)
        malformed.extend({"artifact": str(path / "response_raw.txt"), "reason": error} for error in errors)
    if raw is not None and parsed is not None and raw != parsed:
        reasons.append("raw_parsed_disagreement")
    for kind, root in (("prompt", path), ("image", case_dir / "debug")):
        relative = request.get(kind + "_path")
        if not isinstance(relative, str) or not relative:
            missing.append(kind + "_path")
            continue
        file = root / relative
        if root.resolve() not in file.resolve().parents:
            reasons.append(kind + "_path_outside_capture")
        elif not file.is_file():
            missing.append(str(file))
        elif evaluator.digest(file) != request.get(kind + "_sha256"):
            reasons.append(kind + "_hash_mismatch")
        elif kind == "image":
            try:
                from PIL import Image
                with Image.open(file) as image:
                    require(request.get("image_size") == {"w": image.width, "h": image.height},
                            "encoded_image_size_mismatch")
                    require(request.get("image_media_type") == Image.MIME.get(image.format),
                            "encoded_image_type_mismatch")
                    image.verify()
            except (OSError, ValueError) as exc:
                malformed.append({"artifact": str(file), "reason": str(exc)})
    page = identity.get("page")
    pages = {p["page"]: p for p in case["pages"]}
    if (identity.get("case_id") != case["case_id"] or identity.get("call_id") != call_id
            or identity.get("lane") != lane or type(page) is not int or page not in pages
            or identity.get("pdf_sha256") != case["pdf"]["sha256"]
            or identity.get("image_sha256") != request.get("image_sha256")
            or (context_page is not None and context_page != page)):
        reasons.append("source_image_identity_unresolved")
    bbox = identity.get("bbox_pdf_points")
    if not rectangle(bbox) or (page in pages and not contains(
            [0, 0, pages[page]["width_pt"], pages[page]["height_pt"]], bbox)):
        reasons.append("source_image_geometry_unresolved")
    if not request.get("model") or request.get("model") != config.get("model"):
        reasons.append("model_identity_unresolved")
    if (type(request.get("temperature")) not in (int, float)
            or not math.isfinite(request["temperature"]) or type(request.get("max_tokens")) is not int
            or request["max_tokens"] <= 0):
        reasons.append("request_parameters_missing")
    result, usage = objects.get("result.json", {}), objects.get("usage.json", {})
    if request.get("exact_cache_enabled") is not False or result.get("cache_hit") is not False:
        reasons.append("uncached_capture_unproven")
    if result.get("outcome") != "ok" or result.get("stop_reason") not in ("end_turn", "stop", "stop_sequence"):
        reasons.append("completion_not_successful")
    for name in ("input_tokens", "output_tokens"):
        if type(usage.get(name)) is not int or usage[name] < 0:
            reasons.append("usage_incomplete")
        if not isinstance(result.get("usage"), dict) or result["usage"].get(name) != usage.get(name):
            reasons.append("usage_result_mismatch")
    if lane == "unknown":
        reasons.append("unknown_active_lane")
    status = ("malformed_response" if any("response_" in m["artifact"] for m in malformed)
              else "missing_artifact" if missing else "capture_incomplete" if malformed or reasons else "completed_call")
    return {"call_id": call_id, "page": page or context_page, "lane": lane, "context": context,
            "artifact_path": str(path), "status": status, "required_artifacts": list(REQUIRED_ARTIFACTS),
            "missing_artifacts": missing, "malformed_artifacts": malformed, "reasons": sorted(set(reasons)),
            "capture_complete": not (missing or malformed or reasons),
            "artifact_sha256": {name: evaluator.digest(path / name) for name in REQUIRED_ARTIFACTS
                                if (path / name).is_file()},
            "source_image": identity, "request": {k: request.get(k) for k in
                ("model", "temperature", "max_tokens", "image_sha256", "prompt_sha256", "exact_cache_enabled")},
            "response_sha256": evaluator.digest(path / "response_raw.txt") if (path / "response_raw.txt").is_file() else None}


def routing_decision(case_dir, entry, lane, config_sha, case_id, slot_id=None):
    """A skip is an explicit captured event, never inferred from absent files."""
    proof = entry.get("decision", {})
    require(isinstance(proof, dict) and isinstance(proof.get("path"), str), "routing_decision_missing")
    path = case_dir / proof["path"]
    require(case_dir.resolve() in path.resolve().parents, "routing_decision_outside_case")
    require(path.is_file() and evaluator.digest(path) == proof.get("sha256"), "routing_decision_hash_mismatch")
    event = object_json(path)
    require(event.get("case_id") == case_id and event.get("lane") == lane
            and event.get("slot_id") == slot_id and event.get("state") == "skipped_by_routing"
            and event.get("run_config_sha256") == config_sha and event.get("reason"), "invalid_routing_decision")
    if slot_id is not None:
        require(event.get("page") == entry.get("page"), "routing_decision_page_mismatch")


def validate_plan(case_dir, case, plan, calls, config, config_sha):
    require(plan.get("inventory_status") == "complete"
            and reviewed(plan.get("inventory_review"), "pinned_configuration"), "expected_inventory_unresolved")
    require(config_sha and plan.get("run_config_sha256") == config_sha, "run_config_not_pinned")
    require(set(plan["lane_plan"]) == set(LANES), "lane_inventory_incomplete")
    retrieval = plan["retrieval"]
    require(retrieval.get("mode") in ("on", "off"), "retrieval_mode_unresolved")
    corpus = config.get("retrieval_corpus")
    require(isinstance(corpus, dict), "retrieval_capture_missing")
    if retrieval["mode"] == "on":
        require(config.get("retrieval_enabled") is True, "retrieval_on_unproven")
        require(isinstance(corpus.get("path"), str) and corpus.get("exists") is True, "retrieval_corpus_missing")
        path = Path(corpus["path"])
        # Relative capture paths are explicitly repo-relative, not cwd-dependent.
        path = path if path.is_absolute() else Path(plan.get("run_repository", "")) / path
        require(path.is_file() and evaluator.digest(path) == corpus.get("sha256")
                == retrieval.get("corpus_sha256"), "retrieval_corpus_hash_mismatch")
    else:
        require(retrieval.get("corpus_sha256") is None, "disabled_retrieval_hash_must_be_null")
        # An off experiment needs an explicit effective state, not merely an empty corpus.
        require(config.get("retrieval_enabled") is False, "retrieval_off_unproven")
    slots, assigned, dispositions = {}, set(), []
    by_call = {call["call_id"]: call for call in calls}
    for lane, lane_plan in plan["lane_plan"].items():
        state = lane_plan.get("disposition")
        require(state in ("expected", "skipped_by_routing", "not_applicable"), "lane_applicability_unresolved")
        require(isinstance(lane_plan.get("slots"), list), "slot_list_required")
        if state != "expected":
            require(not lane_plan["slots"] and lane_plan.get("reason"), "inactive_lane_reason_required")
            if state == "skipped_by_routing":
                routing_decision(case_dir, lane_plan, lane, config_sha, case["case_id"])
            dispositions.append({"lane": lane, "status": state, "reason": lane_plan["reason"]})
            continue
        require(lane_plan["slots"], "expected_call_slots_missing")
        for slot in lane_plan["slots"]:
            sid, cid = slot.get("slot_id"), slot.get("call_id")
            require(isinstance(sid, str) and sid and sid not in slots, "duplicate_or_missing_slot")
            require(type(slot.get("page")) is int and slot["page"] in {p["page"] for p in case["pages"]},
                    "call_slot_page_invalid")
            slot_state = slot.get("disposition", "expected")
            require(slot_state in ("expected", "skipped_by_routing", "not_applicable"), "slot_applicability_unresolved")
            if slot_state != "expected":
                require(cid is None and slot.get("reason"), "inactive_slot_has_call_or_missing_reason")
                if slot_state == "skipped_by_routing":
                    routing_decision(case_dir, slot, lane, config_sha, case["case_id"], sid)
                slots[sid] = dict(slot, lane=lane)
                dispositions.append({"slot_id": sid, "lane": lane, "status": slot_state, "reason": slot["reason"]})
                continue
            require(isinstance(cid, str) and cid and cid not in assigned, "duplicate_or_missing_call_binding")
            require(cid in by_call, "expected_call_missing")
            call = by_call[cid]
            require(call["lane"] == lane and call["page"] == slot.get("page"), "call_slot_identity_mismatch")
            pinned = slot["request"]
            for name in ("model", "temperature", "max_tokens"):
                require(name in pinned and pinned[name] == call["request"][name], "call_parameters_not_pinned")
            require(pinned.get("provider") == effective(config.get("provider")) and pinned.get("provider"),
                    "provider_not_pinned")
            require(isinstance(slot.get("scope_ids"), list), "slot_scope_ids_required")
            slots[sid] = dict(slot, lane=lane)
            assigned.add(cid)
            dispositions.append({"slot_id": sid, "call_id": cid, "lane": lane,
                                 "status": "expected_call", "observed_status": call["status"]})
    require(assigned == set(by_call), "observed_calls_not_in_expected_inventory")
    require(bool(assigned), "no_required_vision_calls")
    return slots, dispositions


def capture_case(case_dir, case, plan):
    config_path = case_dir / "debug/run_config.json"
    config, reasons, config_sha = {}, [], None
    try:
        config = object_json(config_path)
        config_sha = evaluator.digest(config_path)
        require(all(config.get(k) is not None for k in
                    ("model", "provider", "git", "dpi", "ocr", "prompt_profile", "region_split",
                     "two_pass", "retrieval_corpus", "exact_cache")), "run_config_incomplete")
        require(effective(config["provider"]), "provider_missing")
        require(isinstance(config["git"].get("commit"), str)
                and re.fullmatch("[0-9a-f]{40}", config["git"]["commit"])
                and config["git"].get("dirty") is False, "run_git_identity_unresolved")
        require(config["exact_cache"].get("enabled") is False, "run_cache_not_disabled")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        reasons.append(str(exc) if isinstance(exc, ContractError) else "run_config_unavailable_or_malformed")
    directory = case_dir / "debug/calls"
    calls = []
    if directory.is_dir():
        for path in sorted(directory.iterdir()):
            if path.is_dir():
                try:
                    calls.append(audit_call(case_dir, case, path.name, config))
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    calls.append({"call_id": path.name, "lane": "unknown", "status": "capture_incomplete",
                                  "capture_complete": False, "reasons": [str(exc)],
                                  "missing_artifacts": [], "malformed_artifacts": [],
                                  "required_artifacts": list(REQUIRED_ARTIFACTS)})
    else:
        reasons.append("calls_directory_missing")
    slots, dispositions = {}, []
    try:
        slots, dispositions = validate_plan(case_dir, case, plan, calls, config, config_sha)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        reasons.append(str(exc) if isinstance(exc, ContractError) else "invalid_run_contract")
        # Preserve declared expectations even when one missing call invalidates the plan.
        lane_plan = plan.get("lane_plan", {})
        if isinstance(lane_plan, dict):
            observed = {c["call_id"]: c for c in calls}
            for lane, entry in lane_plan.items():
                if not isinstance(entry, dict):
                    continue
                dispositions.append({"lane": lane, "status": entry.get("disposition", "unresolved")})
                for slot in entry.get("slots", []) if isinstance(entry.get("slots"), list) else []:
                    if isinstance(slot, dict):
                        cid = slot.get("call_id")
                        call = observed.get(cid) if isinstance(cid, str) else None
                        dispositions.append({"slot_id": slot.get("slot_id"), "call_id": cid, "lane": lane,
                                             "status": "expected_call",
                                             "observed_status": call["status"] if call else "missing_artifact"})
    if any(not call["capture_complete"] for call in calls):
        reasons.append("required_call_capture_incomplete")
    return {"status": "capture_incomplete" if reasons else "capture_complete",
            "capture_complete": not reasons, "reasons": sorted(set(reasons)), "observed_calls": calls,
            "expected_inventory_status": plan.get("inventory_status", "unresolved"),
            "expected_calls": dispositions, "slots": slots,
            "run_config_path": str(config_path), "run_config_sha256": config_sha}


def compile_eligibility(case, annotation, plan, capture, scopes, rows):
    """Bridge resolved direct-transcription truth to v2, preserving richer states."""
    slots = capture["slots"]
    calls = {c["call_id"]: c for c in capture["observed_calls"]}
    bindings = {s["id"]: s for s in plan["evaluation_sets"]}
    require(len(bindings) == len(plan["evaluation_sets"]), "duplicate_evaluation_binding")
    require(set(bindings) == {s["id"] for s in annotation["evaluation_sets"]}, "evaluation_binding_missing")
    sets = []
    for scope_set in annotation["evaluation_sets"]:
        selection, active_slots = [], {}
        page = scopes[scope_set["scope_ids"][0]]["page"]
        for binding in bindings[scope_set["id"]]["calls"]:
            slot = slots[binding["slot_id"]]
            require(slot.get("disposition", "expected") == "expected", "evaluation_selected_inactive_call")
            require(slot["lane"] in evaluator.ROW_LANES, "parameter_truth_unavailable")
            require(slot["page"] == page, "multi_page_evaluator_scope_unsupported")
            for sid in slot["scope_ids"]:
                require(sid in scope_set["scope_ids"], "call_scope_outside_expected_set")
                require(contains(calls[slot["call_id"]]["source_image"]["bbox_pdf_points"],
                                 scopes[sid]["bbox_pdf_points"]), "scope_not_available_in_source_image")
            selected = {"call_id": slot["call_id"], "role": binding["role"],
                        "response_sha256": calls[slot["call_id"]]["response_sha256"]}
            if binding["role"] == "replace":
                selected["replaces"] = [slots[s]["call_id"] for s in binding["replaces"]]
                for replaced in binding["replaces"]:
                    active_slots.pop(replaced, None)
            selection.append(selected)
            active_slots[slot["slot_id"]] = slot
        used_scopes = {sid for slot in active_slots.values() for sid in slot["scope_ids"]}
        require(used_scopes == set(scope_set["scope_ids"]), "required_scope_not_captured")
        for slot in active_slots.values():
            image_box = calls[slot["call_id"]]["source_image"]["bbox_pdf_points"]
            require(all(contains(image_box, scopes[sid]["bbox_pdf_points"]) for sid in scope_set["scope_ids"]),
                    "selected_call_visibility_not_equivalent")
        fields = {}
        for index in scope_set["expected_rows"]:
            require(any(r["relation"] != "computed_downstream" for r in rows[index]["relationships"]),
                    "downstream_only_row_not_raw_target")
            fields[str(index)] = {}
            for name, f in rows[index]["fields"].items():
                status = TO_EVALUATOR[f["state"]]
                if f["should_vision_produce"] != "yes" and status == "drawing_visible":
                    status = "eligibility_unresolved"
                fields[str(index)][name] = {
                    "status": status, "evidence": f["evidence"], "source_visibility_state": f["state"],
                    "source_scope_ids": f["scope_ids"], "should_vision_produce": f["should_vision_produce"]}
        sets.append({"id": scope_set["id"], "page": page, "expected_rows": scope_set["expected_rows"],
                     "scope_complete": True, "calls": selection, "fields": fields})
    return {"label_sha256": case["expected_barlist"]["sha256"], "sets": sets}


def annotation_work(case, annotation):
    annotated = annotation.get("rows", [])
    by_index = {r.get("row_index"): r for r in annotated if isinstance(r, dict)
                and type(r.get("row_index")) is int} if isinstance(annotated, list) else {}
    remaining_rows, unresolved_fields = 0, 0
    for row in case["rows"]:
        a = by_index.get(row["row_index"], {})
        fields = a.get("fields", {}) if isinstance(a.get("fields", {}), dict) else {}
        unresolved_fields += sum(not isinstance(fields.get(k), dict)
                                 or fields[k].get("state") not in VISIBILITY
                                 or fields[k].get("state") == "unresolved"
                                 or fields[k].get("should_vision_produce") not in ("yes", "no") for k in FIELDS)
        relations = a.get("relationships")
        if (a.get("scope_verified") is not True or not reviewed(a.get("review"))
                or not isinstance(relations, list) or not relations
                or any(not isinstance(r, dict) or r.get("relation") in (None, "scope_unresolved") for r in relations)):
            remaining_rows += 1
    return {"rows_requiring_human_scope_annotation": remaining_rows,
            "unresolved_field_annotations": unresolved_fields,
            "total_field_annotations": len(case["rows"]) * len(FIELDS)}


def verify_manifest_case(case):
    """Bind mechanical facts to unchanged sources; annotations cannot verify labels."""
    for name in ("pdf", "expected_barlist", "expected_barlist_pdf"):
        ref = case[name]
        path = Path(ref["path"])
        require(path.is_file() and evaluator.digest(path) == ref.get("sha256"), name + "_source_changed_or_missing")
    labels = evaluator.load_expected(Path(case["expected_barlist"]["path"]), case["case_id"])
    current = [{"row_index": e.row_index, "transcription": e.raw, "transcription_verified": e.verified} for e in labels]
    require(current == case["rows"], "manifest_transcription_snapshot_changed")
    import fitz
    with fitz.open(case["pdf"]["path"]) as pdf:
        pages = [{"page": i + 1, "width_pt": page.rect.width, "height_pt": page.rect.height}
                 for i, page in enumerate(pdf)]
    require(pages == case["pages"], "document_page_metadata_changed")


def check(manifest_path, annotation_path, plan_path, run_dir, out):
    manifest, annotations, contract = (object_json(p) for p in (manifest_path, annotation_path, plan_path))
    sources = [manifest_path, annotation_path, plan_path, run_dir, Path(manifest["corpus"]["path"])]
    sources += [Path(c[k]["path"]) for c in manifest["cases"] for k in ("pdf", "expected_barlist", "expected_barlist_pdf")]
    evaluator.protect_output(out, sources)
    require(manifest.get("version") == VERSION and annotations.get("version") == VERSION
            and contract.get("version") == VERSION, "unsupported_contract_version")
    ids = [c["case_id"] for c in manifest["cases"]]
    require(ids and len(ids) == len(set(ids)), "empty_or_duplicate_manifest_cases")
    require(set(annotations["cases"]) == set(ids) == set(contract["cases"]), "case_sets_do_not_match")
    manifest_sha = evaluator.digest(manifest_path)
    global_reasons = []
    if any(obj.get("benchmark_sha256") != manifest_sha for obj in (annotations, contract)):
        global_reasons.append("stale_benchmark_binding")
    corpus_path = Path(manifest["corpus"]["path"])
    entries, corpus_complete = corpus_index(corpus_path)
    if not corpus_complete or evaluator.digest(corpus_path) != manifest["corpus"].get("sha256"):
        global_reasons.append("retrieval_overlap_snapshot_stale")
    cases, eligible = [], {}
    for case in manifest["cases"]:
        cid = case["case_id"]
        require(Path(cid).name == cid and cid not in (".", ".."), "unsafe_case_id")
        annotation, plan = annotations["cases"][cid], contract["cases"][cid]
        require(isinstance(annotation, dict) and isinstance(plan, dict), "case_contract_object_required")
        case_dir = run_dir / cid
        reasons = list(global_reasons)
        try:
            verify_manifest_case(case)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            reasons.append(str(exc) if isinstance(exc, ContractError) else "manifest_source_invalid")
        capture = capture_case(case_dir, case, plan)
        reasons.extend(capture["reasons"])
        scopes, rows = {}, {}
        annotation_valid = False
        try:
            scopes, rows = validate_annotations(case, annotation)
            annotation_valid = True
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            reasons.append(str(exc) if isinstance(exc, ContractError) else "invalid_annotation_contract")
        compiled, evaluator_reasons, scored_field_support = None, [], None
        if annotation_valid and capture["capture_complete"] and not reasons:
            try:
                compiled = compile_eligibility(case, annotation, plan, capture, scopes, rows)
                result = evaluator.evaluate_case(case_dir, Path(case["expected_barlist"]["path"]), cid, compiled)
                evaluator_reasons = result["reasons"]
                scored_field_support = {name: sum(s["metrics"]["fields"][name]["support"]
                                                   for s in result["sets"] if s["metrics"] is not None)
                                        for name in FIELDS}
                require(result["baseline_ready"], "evaluator_eligibility_unresolved")
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                reasons.append(str(exc) if isinstance(exc, ContractError) else "evaluator_bridge_invalid")
                reasons.extend("evaluator:" + reason for reason in evaluator_reasons)
        if not reasons and compiled is not None:
            eligible[cid] = compiled
        lane_counts = Counter(c["lane"] for c in capture["observed_calls"])
        lane_report = {lane: {"present": bool(lane_counts[lane]), "observed_call_count": lane_counts[lane],
                              "benchmarkable": False if lane in ("parameters", "routing") else
                                               "unresolved" if not annotation_valid else bool(lane_counts[lane]),
                              "truth_status": "parameter_truth_unavailable" if lane == "parameters" else
                                              "not_bar_row_truth" if lane == "routing" else
                                              "scope_annotated" if annotation_valid else "truth_unresolved"}
                       for lane in sorted(set(LANES) | set(lane_counts))}
        cases.append({"case_id": cid, "status": "READY" if not reasons else "NOT_READY",
                      "excluded_from_metrics": bool(reasons), "reasons": sorted(set(reasons)),
                      "transcription_verified_rows": sum(r["transcription_verified"] for r in case["rows"]),
                      "expected_rows": len(case["rows"]),
                      "original_ambiguity_flags": sum(bool(r["transcription"].get("ambiguity")) for r in case["rows"]),
                      "scope_annotation_status": annotation.get("scope_annotation_status", "unresolved"),
                      "scope_annotation_valid": annotation_valid, **annotation_work(case, annotation),
                      "field_visibility_annotations_complete": annotation_work(case, annotation)["unresolved_field_annotations"] == 0,
                      "field_eligibility_complete": annotation_valid and compiled is not None and not reasons,
                      "scored_field_support": scored_field_support,
                      "expected_field_value_counts": {
                          name: sum(evaluator.values(*(r["transcription"].get(k) for k in FIELDS))[name] is not None
                                    for r in case["rows"]) for name in FIELDS},
                      "retrieval": overlap(Path(case["pdf"]["path"]), entries, corpus_complete),
                      "lanes": lane_report, "capture": capture})
    ready = bool(cases) and all(c["status"] == "READY" for c in cases)
    observed = [call for c in cases for call in c["capture"]["observed_calls"]]
    report = {"version": VERSION, "status": "READY" if ready else "NOT_READY",
              "benchmark_sha256": manifest_sha, "annotations_sha256": evaluator.digest(annotation_path),
              "run_contract_sha256": evaluator.digest(plan_path), "run_dir": str(run_dir.resolve()),
              "reason_counts": dict(Counter(r for c in cases for r in c["reasons"])),
              "case_count": len(cases), "ready_cases": sum(c["status"] == "READY" for c in cases),
              "capture_incomplete_cases": sum(not c["capture"]["capture_complete"] for c in cases),
              "rows_requiring_human_scope_annotation": sum(c["rows_requiring_human_scope_annotation"] for c in cases),
              "unresolved_field_annotations": sum(c["unresolved_field_annotations"] for c in cases),
              "verified_transcription_rows": sum(c["transcription_verified_rows"] for c in cases),
              "original_ambiguity_flags": sum(c["original_ambiguity_flags"] for c in cases),
              "retrieval_overlap_cases": sum(c["retrieval"]["retrieval_overlap"] is True for c in cases),
              "observed_call_count": len(observed),
              "missing_raw_response_calls": sum("response_raw.txt" in c["missing_artifacts"] for c in observed),
              "missing_raw_response_by_lane": dict(Counter(c["lane"] for c in observed
                                                         if "response_raw.txt" in c["missing_artifacts"])),
              "malformed_raw_response_calls": sum(any(m["artifact"].endswith("response_raw.txt")
                                                       for m in c["malformed_artifacts"]) for c in observed),
              "negative_cases_requiring_scope_review": sum(not c["expected_rows"] and not c["scope_annotation_valid"]
                                                           for c in cases),
              "eligibility_exported": ready, "cases": cases}
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "readiness.json", report)
    if ready:
        write_json(out / "eligibility.json", {"version": 2, "cases": eligible,
                                             "capture_gate": {"benchmark_sha256": manifest_sha,
                                                              "readiness_sha256": evaluator.digest(out / "readiness.json")}})
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("seed", help="Mechanically seed unresolved human annotation data.")
    create.add_argument("--selection", type=Path, default=Path("tools/goldlabel/baseline20.csv"))
    create.add_argument("--repo", type=Path, default=Path.cwd())
    create.add_argument("--input-root", type=Path, default=Path("data/gold/clean_examples"))
    create.add_argument("--corpus", type=Path, default=Path("out/retrieval/structure_archetype_corpus.jsonl"))
    create.add_argument("--out", type=Path, required=True)
    gate = sub.add_parser("check", help="Require full-case capture before exporting eligibility.")
    merge = sub.add_parser("import-review", help="Import human-edited CSV; never edits transcriptions.")
    for command in (gate, merge):
        command.add_argument("--manifest", type=Path, required=True)
        command.add_argument("--annotations", type=Path, required=True)
        command.add_argument("--out", type=Path, required=True)
    gate.add_argument("--run-contract", type=Path, required=True)
    gate.add_argument("--run-dir", type=Path, required=True)
    merge.add_argument("--review-csv", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "seed":
            manifest = seed(args.selection, args.repo, args.input_root, args.corpus, args.out)
            print(json.dumps({"cases": len(manifest["cases"]), "output": str(args.out)}))
            return 0
        if args.command == "import-review":
            evaluator.protect_output(args.out, [args.manifest, args.annotations, args.review_csv])
            manifest, annotations = object_json(args.manifest), object_json(args.annotations)
            require(annotations.get("benchmark_sha256") == evaluator.digest(args.manifest), "stale_benchmark_binding")
            merged = import_review(manifest, annotations, args.review_csv)
            args.out.mkdir(parents=True, exist_ok=True)
            write_json(args.out / "annotations.json", merged)
            print(json.dumps({"output": str(args.out), "transcription_modified": False}))
            return 0
        report = check(args.manifest, args.annotations, args.run_contract, args.run_dir, args.out)
        print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))
        return 0 if report["status"] == "READY" else 2
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
