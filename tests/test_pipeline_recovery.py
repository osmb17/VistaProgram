"""Exercise whole-page recovery through pipeline.run(), without model calls."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from src import correction_capture, pipeline, run_config
from src.ingest import PageArtifact
from src.region_splitter import DrawingRegion
from src.schema import BarRecord


def _bars(score, prefix):
    clean, total, marked = score
    rows = [
        BarRecord(
            job_id="RECOVERY",
            page_number=1,
            structure_key="page_1",
            structure_label="Slab",
            structure_ref="1/S1",
            bar_mark=f"{prefix}{i}" if i < marked else "auto",
            bar_size="#5",
            quantity="10",
            description=f"{prefix} observation {i}",
            evidence_text=f"{prefix} observation {i}",
            needs_review=i >= clean,
            needs_review_reason="missing dimension" if i >= clean else None,
        )
        for i in range(total)
    ]
    assert pipeline._bar_records_quality_score(rows) == score
    return rows


@pytest.fixture
def run_case(monkeypatch, tmp_path):
    """Stub external stages; leave recovery, score, dedup and selection real."""
    out = tmp_path / "out"
    pages = out / "pages"
    pages.mkdir(parents=True)
    page_image = pages / "page_001.png"
    Image.new("RGB", (1000, 1000), "white").save(page_image)
    pdf = tmp_path / "input.pdf"
    words = [
        {"text": "SLAB", "bbox": [10, 10, 20, 20], "source": "pdf"}
        for _ in range(40)
    ]
    artifact = PageArtifact(
        page_number=1, image_path=page_image, width=1000, height=1000,
        words=words, page_width_pt=240, page_height_pt=240,
    )
    extractor = SimpleNamespace(
        extract_page=Mock(return_value={"structures": [{
            "element_type": "slab", "element_label": "Slab",
            "location_ref": "1/S1", "evidence_text": "SLAB REINFORCING",
            "confidence": 0.9,
        }]}),
        _tokens_used=0, _call_counter=0, _token_budget=None, token_usage_log=[],
    )
    monkeypatch.setenv("VISTA_ENABLE_REGION_SPLIT", "1")
    monkeypatch.setattr(run_config, "collect_run_config", lambda **kwargs: {})
    monkeypatch.setattr(pipeline, "render_pdf_to_pages", lambda *a, **k: [artifact])
    monkeypatch.setattr(pipeline, "make_extractor", lambda **kwargs: extractor)
    monkeypatch.setattr(pipeline, "route_page_for_rebar", lambda *a, **k: {
        "action": "process", "reason": "test rebar sheet",
        "word_count": 40, "rebar_hits_count": 8, "ignore_hits_count": 0,
    })
    monkeypatch.setattr(pipeline, "propose_regions", lambda *a, **k: [])
    monkeypatch.setattr(pipeline, "extract_detail_links", lambda **kwargs: [])
    capture = Mock()
    capture.record_predictions.return_value = 0
    monkeypatch.setattr(correction_capture, "TakeoffCaptureStore", lambda: capture)

    def execute(region_score, whole_score=(4, 4, 4), region_count=2):
        regional = _bars(region_score, "regional")
        whole = _bars(whole_score, "whole")
        regions = [
            DrawingRegion(bbox=(i * 500, 0, 500, 1000), source="test", label=str(i))
            for i in range(region_count)
        ]
        monkeypatch.setattr(pipeline, "split_page_into_regions", lambda *a, **k: regions)
        calls = []
        regional_calls = []
        exported = []

        def takeoff(**kwargs):
            calls.append(kwargs)
            if kwargs["page_img_path"] == page_image:
                return whole, None
            # Each real outer crop is processed once. Distinct descriptions
            # keep the unmarked observations distinct in the real dedup pass.
            idx = len(regional_calls)
            regional_calls.append(kwargs)
            return regional[idx::2], None

        monkeypatch.setattr(pipeline, "extract_bar_takeoff", takeoff)
        monkeypatch.setattr(pipeline, "export_all", lambda *a, **k: exported.extend(k["bar_records"]))

        pipeline.run(pdf=pdf, out_dir=out, job_id="RECOVERY")

        full_calls = [c for c in calls if c["page_img_path"] == page_image]
        assert len(regional_calls) == (region_count if region_count > 1 else 0)
        for call in full_calls:
            assert call["pdf_path"] == pdf
            assert (call["page_width"], call["page_height"]) == (1000, 1000)
            assert call["words"] is words
        assert pipeline._bar_records_quality_score(regional) == region_score
        return SimpleNamespace(
            full_calls=full_calls, calls=calls, exported=exported,
            regional=regional, whole=whole,
        )

    return execute


def test_majority_review_split_invokes_whole_page_recovery(run_case):
    result = run_case((1, 4, 4))
    assert len(result.full_calls) == 1, (
        "Expected whole-page recovery for regional score (1, 4, 4): "
        "three of four regional rows require review"
    )


@pytest.mark.parametrize("score,recover", [
    ((0, 0, 0), True),
    ((0, 4, 4), True),
    ((1, 4, 4), True),
    ((2, 5, 0), True),
    ((2, 4, 4), False),
    ((4, 4, 4), False),
])
def test_recovery_policy_boundaries(run_case, score, recover):
    result = run_case(score)
    assert len(result.full_calls) == int(recover)


@pytest.mark.parametrize("marked", range(5))
@pytest.mark.parametrize("clean,recover", [(0, True), (1, True), (2, False), (3, False), (4, False)])
def test_recovery_trigger_is_independent_of_marked(run_case, marked, clean, recover):
    result = run_case((clean, 4, marked))
    assert len(result.full_calls) == int(recover)


@pytest.mark.parametrize("whole_score,adopt", [
    ((2, 4, 4), True),
    ((0, 4, 4), False),
    ((1, 4, 4), False),
])
def test_recovery_preserves_existing_score_comparison(run_case, whole_score, adopt):
    result = run_case((1, 4, 4), whole_score)
    assert len(result.full_calls) == 1
    expected = result.whole if adopt else result.regional[::2] + result.regional[1::2]
    assert len(result.exported) == len(expected)
    assert all(actual is original for actual, original in zip(result.exported, expected))


@pytest.mark.parametrize("region_count", [0, 1])
def test_unsplit_page_has_only_its_primary_whole_page_call(run_case, region_count):
    result = run_case((1, 4, 4), region_count=region_count)
    assert len(result.calls) == 1
    assert result.exported == result.whole
