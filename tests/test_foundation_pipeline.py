"""Foundation read wiring: the VISTA_FOUNDATION_READ switch, the pre-pass, the page cage pass."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from PIL import Image

from src import foundation_read as fr
from src import pipeline
from src.ingest import PageArtifact
from src.page_cage_pass import run_page_cage_pass
from tests.test_foundation_cage import _pile
from tests.test_foundation_read import _support, _v, _words
from tests.test_pipeline_recovery import run_case  # noqa: F401  (fixture)


def test_flag_off_never_runs_the_prepass(run_case, monkeypatch):
    monkeypatch.delenv("VISTA_FOUNDATION_READ", raising=False)

    def boom(*a, **k):
        raise AssertionError("foundation pre-pass ran with the flag off")

    monkeypatch.setattr(pipeline, "_foundation_prepass", boom)
    run_case((4, 4, 4), region_count=1)


def test_flag_on_runs_the_prepass_once(run_case, monkeypatch):
    monkeypatch.setenv("VISTA_FOUNDATION_READ", "1")
    calls = []
    monkeypatch.setattr(pipeline, "_foundation_prepass", lambda *a, **k: calls.append(a) or [])
    run_case((4, 4, 4), region_count=1)
    assert len(calls) == 1


def _artifact(tmp_path, words):
    img = tmp_path / "page_001.png"
    Image.new("RGB", (1000, 800), "white").save(img)
    return PageArtifact(page_number=1, image_path=img, width=1000, height=800, words=words)


def test_prepass_uses_page_words_and_counts_tokens(tmp_path, monkeypatch):
    words = _words("PILE", "DATA", "CIDH") * 20          # >= AUTO_OCR_MIN_WORDS: no OCR
    monkeypatch.setattr(pipeline, "ocr_words_for_page", lambda p: (_ for _ in ()).throw(AssertionError("OCR")))
    seen = {}

    def fake_read(client, model, page_images, page_words, debug_dir, on_usage=None):
        seen["words"] = page_words[1]
        on_usage({"context": "foundation_read", "input_tokens": 900, "output_tokens": 100})
        return [{"location": "PIER 1"}]

    monkeypatch.setattr(fr, "read_foundation", fake_read)
    ex = SimpleNamespace(client=SimpleNamespace(messages=object()), model="claude-x",
                         _tokens_used=50, _token_budget=None, token_usage_log=[])
    out = pipeline._foundation_prepass([_artifact(tmp_path, words)], ex, tmp_path / "debug")
    assert out == [{"location": "PIER 1"}] and seen["words"] is words
    assert ex._tokens_used == 1050 and ex.token_usage_log[-1]["context"] == "foundation_read"


def test_prepass_ocrs_a_sparse_page_without_touching_its_words(tmp_path, monkeypatch):
    sparse = _words("CIDH")
    ocr = _words("PILE", "DATA")
    monkeypatch.setattr(pipeline, "ocr_words_for_page", lambda p: ocr)
    seen = {}
    monkeypatch.setattr(fr, "read_foundation",
                        lambda c, m, imgs, w, d, on_usage=None: seen.update(w=w[1]) or [])
    art = _artifact(tmp_path, sparse)
    ex = SimpleNamespace(client=SimpleNamespace(messages=object()), model="m", _tokens_used=0,
                         _token_budget=None, token_usage_log=[])
    pipeline._foundation_prepass([art], ex, None)
    assert seen["w"] is ocr and art.words is sparse


def test_prepass_skips_without_a_claude_client_or_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(fr, "read_foundation", lambda *a, **k: (_ for _ in ()).throw(AssertionError("called")))
    art = _artifact(tmp_path, _words("PILE", "DATA"))
    assert pipeline._foundation_prepass([art], SimpleNamespace(model="m"), None) == []
    spent = SimpleNamespace(client=SimpleNamespace(messages=object()), model="m", _tokens_used=100,
                            _token_budget=100, token_usage_log=[])
    assert pipeline._foundation_prepass([art], spent, None) == []


def test_prepass_failure_reads_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(fr, "read_foundation", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    art = _artifact(tmp_path, _words("PILE", "DATA"))
    ex = SimpleNamespace(client=SimpleNamespace(messages=object()), model="m", _tokens_used=0,
                         _token_budget=None, token_usage_log=[])
    assert pipeline._foundation_prepass([art], ex, None) == []


def _cage_read():
    s = _pile(cutoff=50.0, tip=20.0)
    s.pop("foundation")
    return [{"kind": "cage_params", "struct": s, "invocation": "inv-1"}]


def test_page_cage_pass_attaches_the_supports(monkeypatch):
    seen = {}
    import src.parametric_dispatcher as pd
    real = pd.apply_parametric_solvers

    def spy(extraction, *a, **k):
        seen["structs"] = extraction["structures"]
        return real(extraction, *a, **k)

    monkeypatch.setattr(pd, "apply_parametric_solvers", spy)
    sup = fr.classify_support(_support(location="PIER 1", pile_type='24" CIDH',
                                       pile_count={"value": 3, "verbatim": "3 PILES", "how": "printed_note"},
                                       cutoff_elev_ft=_v(50.0, "+50.0"), specified_tip_elev_ft=_v(20.0, "+20.0")))
    used = set()
    _, summary = run_page_cage_pass(_cage_read(), [], job_id="t", page_number=1, page_map=None,
                                    engine_review=[], foundation=[sup], foundation_used=used)
    assert seen["structs"][0]["foundation"]["count"]["value"] == 3
    assert summary["foundation"] == ["Drilled pier cage P1"] and used


def test_page_cage_pass_without_foundation_is_unchanged(monkeypatch):
    seen = {}
    import src.parametric_dispatcher as pd
    real = pd.apply_parametric_solvers
    monkeypatch.setattr(pd, "apply_parametric_solvers",
                        lambda ex, *a, **k: seen.update(s=ex["structures"]) or real(ex, *a, **k))
    _, summary = run_page_cage_pass(_cage_read(), [], job_id="t", page_number=1, page_map=None, engine_review=[])
    assert "foundation" not in seen["s"][0] and "foundation" not in summary


def test_a_cage_read_without_bars_does_not_take_the_supports(monkeypatch):
    """A pile data table can come back as a 'cage' named for the supports.
    It has no bars, so the engine cannot build it, and the real cage detail takes the supports."""
    table = _pile(cutoff=50.0, tip=20.0)
    table.pop("foundation")
    table["structure_label"], table["structure_ref"] = "Pile data table PIER 1", "TBL"
    table["cage_params"]["vertical_bars"], table["cage_params"]["rings"] = [], []
    entries = [{"kind": "cage_params", "struct": table, "invocation": "inv-0"}] + _cage_read()
    sup = fr.classify_support(_support(location="PIER 1", pile_type='24" CIDH',
                                       pile_count={"value": 3, "verbatim": "3 PILES", "how": "printed_note"},
                                       cutoff_elev_ft=_v(50.0, "+50.0"), specified_tip_elev_ft=_v(20.0, "+20.0")))
    _, summary = run_page_cage_pass(entries, [], job_id="t", page_number=1, page_map=None, engine_review=[],
                                    foundation=[sup], foundation_used=set())
    assert summary["foundation"] == ["Drilled pier cage P1"]



def test_prepass_scales_pdf_point_words_to_pixels(tmp_path, monkeypatch):
    pts = [{"text": w["text"], "bbox": [b / 2 for b in w["bbox"]], "source": "pdf"}
           for w in _words("PILE", "DATA", "CIDH") * 20]
    art = _artifact(tmp_path, pts)
    art.page_width_pt, art.page_height_pt = 500.0, 400.0          # image is 1000 x 800 px
    seen = {}
    monkeypatch.setattr(fr, "read_foundation", lambda c, m, imgs, w, d, on_usage=None: seen.update(w=w[1]) or [])
    ex = SimpleNamespace(client=SimpleNamespace(messages=object()), model="m", _tokens_used=0,
                         _token_budget=None, token_usage_log=[])
    pipeline._foundation_prepass([art], ex, None)
    assert seen["w"][0]["bbox"][0] == pytest.approx(500.0) and art.words is pts
