"""src/bench_inspect.py: what PRO produced for each provider, offline.

* the stage trace sees every call into the PRO stages and restores them;
* the cage definition is read from the pipeline's own outputs;
* the engine, re-run on a run's SAVED inputs, gives the saved rows (and a
  tampered row is caught);
* the failure split puts engine refusals for missing facts on the extraction
  side, replay gaps on the harness, real exceptions / leaks on calculation;
* provisional gold never yields a confirmed error;
* private gate: the real pipeline on the production pole-base job, answered
  from its recording, runs every PRO stage through the benchmark harness.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from src import bench_inspect as BI

_BASE = dict(cage_depth_ft=5.0, hole_diameter_ft=2.0, vert_bar_size="#6", vert_count=4, top_clear_in=2.0,
             bot_clear_in=4.0, cover_in=3.0, ring_bar_size="#3", ring_spacing_in=12.0, ring_lap_in=12.0)


def _run_dir(tmp_path: Path, dims=None) -> Path:
    """A run folder holding a real classic_barlist.json from the circular engine."""
    from src.cage_engine import solve_circular_cage
    dims = dict(dims or _BASE)
    dims.setdefault("_provenance", {k: "OBSERVED" for k in _BASE})
    callouts = solve_circular_cage(dims)
    payloads = [c["classic_engine_row"] for c in callouts]
    p0 = payloads[0]
    struct = {"page_number": 1, "structure_ref": "Detail B", "structure_label": "Pole base",
              "engine": p0["engine"], "contract_version": p0["contract_version"], "inputs": p0["inputs"],
              "provenance": p0["provenance"], "engine_warnings": p0["engine_warnings"],
              "dimension_authority": p0.get("dimension_authority"),
              "bars": [{**{k: v for k, v in p.items() if k not in ("engine", "inputs", "provenance")},
                        "length": p["fmt"]["length"], "legs": p["fmt"]["legs"]} for p in payloads]}
    rd = tmp_path / "run"
    rd.mkdir()
    (rd / "classic_barlist.json").write_text(json.dumps({"format": "classic_barlist.v1", "structures": [struct]}))
    with (rd / "barlist.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["StructureRef", "BarMark", "BarSize", "Quantity", "BarShape",
                                          "CutLengthFinal", "EvidenceText", "BBox"])
        w.writeheader()
        for p in payloads:
            r = p["row"]
            w.writerow({"StructureRef": "Detail B", "BarMark": r["mark"], "BarSize": r["size"], "Quantity": r["qty"],
                        "BarShape": r["shape"], "CutLengthFinal": "" if p["fabrication_withheld"] else p["fmt"]["length"],
                        "EvidenceText": "4-NO.6 BARS", "BBox": "[1,2,3,4]"})
    return rd


def test_stage_trace_counts_calls_records_errors_and_restores():
    import src.cage_engine as CE
    import src.engine_review as ER
    before = (CE.solve_circular_cage, ER.reconcile_withheld_cages)
    t = BI.StageTrace()
    with t.installed():
        assert CE.solve_circular_cage is not before[0]
        CE.solve_circular_cage(dict(_BASE, _provenance={k: "OBSERVED" for k in _BASE}))
        with pytest.raises(ValueError):
            CE.solve_circular_cage({})                      # required facts missing
        ER.reconcile_withheld_cages([], [])
    assert (CE.solve_circular_cage, ER.reconcile_withheld_cages) == before
    tr = t.to_json()
    assert tr["cage_engine"]["calls"] == 2 and len(tr["cage_engine"]["errors"]) == 1
    assert tr["withheld_reconciliation"]["calls"] == 1 and tr["investigator"]["calls"] == 0


def test_cage_definition_reads_families_spacing_withholding_and_evidence(tmp_path):
    d = BI.cage_definition(_run_dir(tmp_path))
    (cage,) = d["cages"]
    roles = {f["role"]: f for f in cage["families"]}
    assert roles["vertical"]["size"] == "#6" and roles["vertical"]["qty"] == 4
    assert roles["transverse"]["spacing"].get("ring_spacing_in") == 12.0
    assert roles["brace"]["withheld"] == "shop_default_not_on_drawing" and not roles["brace"]["fabrication_ready"]
    assert cage["inputs"]["vert_count"]["class"] == "OBSERVED"
    assert d["barlist"]["with_evidence_text"] == d["barlist"]["rows"] == len(cage["families"])


def test_engine_rerun_on_saved_inputs_reproduces_rows_and_catches_a_tampered_row(tmp_path):
    rd = _run_dir(tmp_path)
    assert all(r["reproduced"] for r in BI.reproduce(rd))
    cb = json.loads((rd / "classic_barlist.json").read_text())
    cb["structures"][0]["bars"][0]["row"]["qty"] += 1
    (rd / "classic_barlist.json").write_text(json.dumps(cb))
    (r,) = BI.reproduce(rd)
    assert not r["reproduced"] and r["not_reproduced"]


def _trace(**errors):
    tr = {s: {"calls": 1, "seconds": 0.0, "errors": []} for s in BI.STAGES}
    for stage, msgs in errors.items():
        tr[stage]["errors"] = [{"entry": "x", "error": m, "where": ""} for m in msgs]
    return tr


def test_engine_refusing_a_read_without_required_facts_is_extraction_not_calculation(tmp_path):
    refusal = "ValueError: cage contract: required facts missing: ['hole_diameter_ft']"
    solved = BI.cage_definition(_run_dir(tmp_path))
    split = BI.failure_split({"status": "ok"}, _trace(cage_engine=[refusal]), solved, [], None)
    assert split["calculation"] == [] and split["notes"][0]["kind"] == "read_lacked_required_facts"
    split = BI.failure_split({"status": "ok"}, _trace(cage_engine=[refusal]), {"cages": []}, [], None)
    assert split["extraction"][0]["kind"] == "read_lacked_required_facts"
    conflict = ("ValueError: dimension authority: cage_depth_ft is in CONFLICT (3 different design dimension "
                "values: [10.0, 11.0, 2.0833]); no value chosen")
    split = BI.failure_split({"status": "ok"}, _trace(cage_engine=[conflict]), {"cages": []}, [], None)
    assert split["calculation"] == [] and split["extraction"][0]["kind"] == "read_facts_in_conflict"


def test_real_exceptions_irreproducible_rows_and_leaks_are_calculation_failures():
    split = BI.failure_split({"status": "ok", "unverified_cut_released": 1},
                             _trace(investigator=["KeyError: 'rows'"]), {"cages": []},
                             [{"ref": "A", "reproduced": False, "error": None, "not_reproduced": [[1]]}], None)
    assert {e["kind"] for e in split["calculation"]} == {"stage_exception", "engine_not_reproducible",
                                                         "withholding_gate_leak"}
    assert split["extraction"] == []


def test_a_replay_gap_is_the_harness_not_the_provider():
    split = BI.failure_split({"status": "run_failed", "replay_misses": 1, "call_errors": 1,
                              "error": "src.llm_providers.ReplayMiss: no parsed response"},
                             _trace(), {"cages": []}, [], None)
    assert split["harness"] and not split["extraction"] and not split["calculation"]


def test_provisional_gold_never_gives_a_confirmed_error(tmp_path):
    rd = _run_dir(tmp_path)
    gold = {"case_id": "T", "quality": "C_PROVISIONAL", "families": [
        {"family_id": "F01", "label": "5 #6 verticals", "mark": "", "size": "#6", "qty": 5, "length": None,
         "shape": "Str", "legs": {}, "spacing": None, "mat": None, "direction": None, "row_scoring": "SCORABLE",
         "scoring": {"family": "SCORABLE", "size": "SCORABLE", "qty": "SCORABLE", "shape": "SCORABLE"}}]}
    (tmp_path / "gold.json").write_text(json.dumps(gold))
    case = {"case_id": "T", "gold": "gold.json", "gold_quality": "C_PROVISIONAL"}
    g = BI.gold_diff(rd, case, tmp_path)
    (f,) = g["families"]
    assert g["gold_provisional"] and f["wrong"] == ["qty"] and f["confirmed_wrong"] == []
    g = BI.gold_diff(rd, {**case, "gold_quality": "B_RULES_CONFIRMED"}, tmp_path)
    assert g["families"][0]["confirmed_wrong"] == ["qty"]


def test_same_facts_wrong_everywhere_is_rule_or_gold_and_a_right_run_with_other_facts_is_extraction():
    def run(label, vert_count, wrong):
        cage = {"ref": "A", "inputs": {"vert_count": {"value": vert_count, "class": "OBSERVED"}},
                "families": [{"role": "vertical", "size": "#6"}]}
        fam = {"family_id": "F01", "label": "verts", "primary": True, "found": True, "expected": {"size": "#6"},
               "wrong": ["qty"] if wrong else [], "confirmed_wrong": []}
        return {"label": label, "model": label, "case": "c", "repeat": 1, "row": {"status": "ok"},
                "definition": {"cages": [cage]}, "gold": {"gold_quality": "C_PROVISIONAL", "families": [fam]}}
    a = BI.attribute_across_runs([run("a", 4, True), run("b", 4, True)])
    assert {x["verdict"] for x in a} == {"rule_or_gold"}
    a = BI.attribute_across_runs([run("a", 4, True), run("b", 5, False)])
    assert [x["verdict"] for x in a] == ["extraction"]


_JOB = Path("/Users/osmb/VistaSteel/_private_benchmark/p0_ucsb_2026-11-08/job/"
            "CN_20261108_200834_14_Foot_Pole_Base_Detail_-_Ground_Box_Detail_1")


def test_private_benchmark_runs_every_pro_stage_on_the_real_pole_base(tmp_path):
    if not (_JOB / "debug" / "calls").is_dir():
        pytest.skip("private production job not present")
    import shutil
    import src.model_benchmark as MB
    pdf = tmp_path / "in" / "pole_base.pdf"
    pdf.parent.mkdir()
    shutil.copy(next(_JOB.glob("*.pdf")), pdf)              # never write beside the private job
    case = MB.Case("pole", str(pdf), source="job")
    res = MB.run_offline([("recorded", case, 1, f"replay:{_JOB / 'debug' / 'calls'}")], tmp_path / "out")
    (row,) = res["rows"]
    assert row["status"] == "ok" and row["replay_misses"] == 0
    tr = json.loads(Path(row["run_dir"], "stage_trace.json").read_text())
    assert all(tr[s]["calls"] > 0 for s in BI.STAGES), BI.stage_summary(tr)
    assert row["cages"] >= 1 and row["engine_reproducible"] is True and row["calculation_failures"] == 0
    d = json.loads(Path(row["run_dir"], "cage_definition.json").read_text())
    assert {f["role"] for c in d["cages"] for f in c["families"]} >= {"vertical", "transverse"}
    assert (tmp_path / "out" / "side_by_side" / "pole.md").exists()


# Written before the rack-brace practice was confirmed (2026-11-18): these pin the brace row as a withheld
# shop default. The verified rule is covered in tests/test_cage_verified_brace_rule.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("unconfirmed_brace_rule")
