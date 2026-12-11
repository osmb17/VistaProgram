"""Inlet read wiring: the VISTA_INLET_READ switch, the pre-pass, rows into the job (synthetic)."""
from __future__ import annotations

from types import SimpleNamespace

from PIL import Image

from src import inlet_read as ir
from src import pipeline
from src.ingest import PageArtifact
from tests.test_inlet_read import _inlet, _words
from tests.test_pipeline_recovery import run_case  # noqa: F401  (fixture)


def _read(n=2):
    cs = [ir.classify_inlet(_inlet(mark=f"DI-{i + 1}")) for i in range(n)]
    cs.append(ir.classify_inlet(_inlet(mark="DI-9", inlet_type={"value": "GT1", "verbatim": "TYPE GT1"})))
    return {"structures": ir.inlet_structures(cs, page=1), "notes": ir.unsolved_notes(cs), "page": 1}


def test_flag_off_never_runs_the_inlet_prepass(run_case, monkeypatch):
    monkeypatch.delenv("VISTA_INLET_READ", raising=False)
    monkeypatch.setattr(pipeline, "_inlet_prepass", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran")))
    result = run_case((4, 4, 4), region_count=1)
    assert all("inlet" not in (b.structure_label or "").lower() for b in result.exported)


def test_flag_on_adds_the_inlet_rows_to_the_job(run_case, monkeypatch):
    monkeypatch.setenv("VISTA_INLET_READ", "1")
    calls = []
    monkeypatch.setattr(pipeline, "_inlet_prepass", lambda *a, **k: calls.append(1) or _read())
    result = run_case((4, 4, 4), region_count=1)
    inlet = [b for b in result.exported if (b.structure_label or "") == "Type G1 inlet"]
    assert len(calls) == 1 and len(inlet) == 7
    assert all(b.job_id == "RECOVERY" and b.page_number == 1 and b.cut_length_final for b in inlet)
    assert any((b.bend_chart_type, b.dim_d) == ("17", "1-0") for b in inlet)


def test_inlet_bars_and_review_items():
    bars, items = pipeline._inlet_bars(_read(), "J1")
    assert len(bars) == 7 and all(b.job_id == "J1" for b in bars)
    assert len(items) == 1 and items[0]["status"] == "INLET_NOT_SOLVED" and "GT1" in items[0]["reason"]
    assert items[0]["job_id"] == "J1" and items[0]["fabrication_rows"] == 0


def test_inlet_bars_of_an_empty_read():
    assert pipeline._inlet_bars({"structures": [], "notes": [], "page": None}, "J1") == ([], [])


def _artifact(tmp_path, words):
    img = tmp_path / "page_001.png"
    Image.new("RGB", (1000, 800), "white").save(img)
    return PageArtifact(page_number=1, image_path=img, width=1000, height=800, words=words)


def _extractor(**kw):
    base = dict(client=SimpleNamespace(messages=object()), model="m", _tokens_used=0, _token_budget=None, token_usage_log=[])
    base.update(kw)
    return SimpleNamespace(**base)


def test_prepass_calls_the_read_once_and_counts_tokens(tmp_path, monkeypatch):
    words = _words("TYPE", "G1", "INLET") * 20
    def fake(client, model, imgs, w, debug_dir, on_usage=None, can_read=None):
        on_usage({"context": "inlet_read", "input_tokens": 700, "output_tokens": 50})
        return {"structures": [], "notes": ["x"], "page": 1}
    monkeypatch.setattr(ir, "read_inlets", fake)
    ex = _extractor()
    out = pipeline._inlet_prepass([_artifact(tmp_path, words)], ex, None)
    assert out["notes"] == ["x"] and ex._tokens_used == 750 and ex.token_usage_log[-1]["context"] == "inlet_read"


def test_prepass_skips_without_a_client_or_budget_and_survives_errors(tmp_path, monkeypatch):
    empty = {"structures": [], "notes": [], "note_pages": [], "pages": [], "page": None}
    art = _artifact(tmp_path, _words("TYPE", "G1", "INLET") * 20)
    monkeypatch.setattr(ir, "read_inlets", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    assert pipeline._inlet_prepass([art], SimpleNamespace(model="m"), None) == empty
    assert pipeline._inlet_prepass([art], _extractor(_tokens_used=10, _token_budget=10), None) == empty
    assert pipeline._inlet_prepass([art], _extractor(), None) == empty


def test_a_failure_while_solving_inlets_never_loses_the_job(run_case, monkeypatch):
    monkeypatch.setenv("VISTA_INLET_READ", "1")
    monkeypatch.setattr(pipeline, "_inlet_prepass", lambda *a, **k: _read())
    monkeypatch.setattr(pipeline, "_inlet_bars", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    result = run_case((4, 4, 4), region_count=1)
    assert len(result.exported) == 4


def test_an_inlet_the_calculator_refuses_becomes_a_review_item(monkeypatch):
    read = _read(1)
    read["structures"][0]["caltrans_params"]["H_ft"] = 40.0          # past the calculator's range
    bars, items = pipeline._inlet_bars(read, "J1")
    assert bars == [] and any("DI-1" in str(i.get("structure_ref")) and i["fabrication_rows"] == 0 for i in items)
