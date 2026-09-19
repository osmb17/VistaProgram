"""Coordinate regressions through existing production entry points; no API calls."""
import base64
import copy
import json
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from src import bar_takeoff as bt, pipeline, llm_claude, correction_capture, run_config
from src.ingest import PageArtifact
from src.llm_claude import ClaudeExtractor
from tests.test_pipeline_recovery import run_case


@pytest.fixture
def resized_extractor(monkeypatch, tmp_path):
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    monkeypatch.setenv('VISTA_LLM_CACHE_DIR', str(tmp_path / 'cache'))
    monkeypatch.setenv('VISTA_LLM_EXACT_CACHE', '1')
    ex = ClaudeExtractor(debug_dir=tmp_path / 'debug')
    def encode(img):
        buf = BytesIO()
        img.resize((img.width // 2, img.height // 2)).save(buf, format='PNG')
        raw = buf.getvalue()
        return 'image/png', base64.b64encode(raw).decode(), len(raw)
    monkeypatch.setattr(llm_claude, '_encode_image_for_api', encode)
    def response(payload):
        invoke = Mock(return_value=dict(text=json.dumps(payload), input_tokens=1,
                                       output_tokens=1, stop_reason='end_turn'))
        monkeypatch.setattr(ex, '_invoke_model', invoke)
        return invoke
    return ex, response


def test_api_inverse_resize(resized_extractor):
    ex, respond = resized_extractor
    respond({'structures': [{'rebar_callouts': [{'row_bbox': [100, 200, 200, 200]}]}]})
    out = ex._call('fixture', Image.new('RGB', (2400, 1800)), 100, 'bar_takeoff_page_1')
    assert out['structures'][0]['rebar_callouts'][0]['row_bbox'] == [200, 400, 400, 400]


def test_page_map_normalized_before_crop_consumers(resized_extractor):
    ex, respond = resized_extractor
    respond({'page_type': 'detail', 'structures': [{'name': 'Slab', 'bbox': [100, 200, 200, 200]}]})
    out = bt.extract_page_map(Image.new('RGB', (2400, 1800)), ex, 1)
    assert out['structures'][0]['bbox'] == [200, 400, 400, 400]


def test_actual_padded_outer_crop_dimensions_reach_takeoff(run_case):
    result = run_case((4, 4, 4))
    for call in result.calls:
        with Image.open(call['page_img_path']) as img:
            assert (call['page_width'], call['page_height']) == img.size


def test_outer_crop_words_are_local_and_disjoint_words_excluded(run_case):
    result = run_case((4, 4, 4))
    first, second = result.calls
    assert first['words'][0]['bbox'] == pytest.approx([1000/24, 1000/24, 1000/12, 1000/12])
    assert second['words'] == []


def structure_map():
    return {'page_type': 'detail', 'structures': [
        {'name': f'Slab {i}', 'bbox': [640, 340, 400, 300]}
        for i in range(3)
    ]}


def test_inner_crop_boxes_return_to_parent():
    ex = SimpleNamespace(_call=lambda *a, **k: {'structures': [
        {'structure_ref': 'SLAB A', 'rebar_callouts': [{'row_bbox': [20, 40, 100, 50]}]}
    ]})
    out = bt._extract_per_structure_crops(Image.new('RGB', (2000, 1500)), ex, 1, structure_map())
    assert out['structures'][0]['rebar_callouts'][0]['row_bbox'] == [620, 340, 100, 50]


def test_inner_crop_and_api_resize_compose(resized_extractor):
    ex, respond = resized_extractor
    respond({'structures': [{'structure_ref': 'SLAB A', 'rebar_callouts': [
        {'row_bbox': [10, 20, 50, 25]}]}]})
    out = bt._extract_per_structure_crops(Image.new('RGB', (2000, 1500)), ex, 1, structure_map())
    assert out['structures'][0]['rebar_callouts'][0]['row_bbox'] == [620, 340, 100, 50]


def test_inner_page_map_context_is_crop_local(monkeypatch):
    maps = []
    original = bt._build_takeoff_prompt
    def build(**kwargs):
        maps.append(copy.deepcopy(kwargs['page_map']))
        return original(**kwargs)
    monkeypatch.setattr(bt, '_build_takeoff_prompt', build)
    ex = SimpleNamespace(_call=lambda *a, **k: {'structures': []})
    bt._extract_per_structure_crops(Image.new('RGB', (2000, 1500)), ex, 1, structure_map())
    assert maps[0]['structures'][0]['bbox'] == [40, 40, 400, 300]


def test_legend_focus_inverse_resize_before_translation(resized_extractor, monkeypatch):
    ex, respond = resized_extractor
    respond({'legend_rows': [{'row_bbox': [10, 10, 20, 20]}]})
    monkeypatch.setattr(bt, '_build_legend_focus_boxes', lambda *a: [('fixture', (100, 200, 500, 600))])
    monkeypatch.setattr(bt, '_ocr_words_for_crop', lambda *a: [])
    out = bt._extract_legend_rows_from_focus_crops(
        Image.new('RGB', (1000, 1000)), ex, 1, None, {'structures': []}, [], {}, [])
    assert out[0]['row_bbox'] == [120, 220, 40, 40]


@pytest.fixture
def page_pipeline(monkeypatch, tmp_path):
    out = tmp_path / 'out'; (out / 'pages').mkdir(parents=True)
    image = out / 'pages/page_001.png'
    Image.new('RGB', (2000, 1500), 'white').save(image)
    words = [{'text': '3/S101', 'bbox': [250, 200, 275, 210], 'source': 'pdf'}]
    words += [{'text': 'SLAB', 'bbox': [10, 10, 20, 20], 'source': 'pdf'} for _ in range(40)]
    art = PageArtifact(1, image, 2000, 1500, words, page_width_pt=500, page_height_pt=375)
    ex = SimpleNamespace(extract_page=lambda *a, **k: {'structures': [{
        'element_type': 'slab', 'element_label': 'Slab', 'evidence_text': 'Slab',
        'bbox': {'x': 1000, 'y': 800, 'w': 100, 'h': 100}, 'confidence': 0.9}]},
        _tokens_used=0, _call_counter=0, _token_budget=None, token_usage_log=[])
    monkeypatch.setattr(pipeline, 'render_pdf_to_pages', lambda *a, **k: [art])
    monkeypatch.setattr(pipeline, 'make_extractor', lambda **k: ex)
    monkeypatch.setattr(pipeline, 'route_page_for_rebar', lambda *a, **k: {'action': 'process'})
    monkeypatch.setattr(pipeline, 'propose_regions', lambda *a, **k: [])
    monkeypatch.setattr(run_config, 'collect_run_config', lambda **k: {})
    monkeypatch.setattr(correction_capture, 'TakeoffCaptureStore', lambda: Mock())
    monkeypatch.setenv('VISTA_ENABLE_REGION_SPLIT', '0')
    exports = {}
    monkeypatch.setattr(pipeline, 'export_all', lambda *a, **k: exports.update(k))
    def run():
        pipeline.run(tmp_path / 'fixture.pdf', out, 'J')
        return exports
    return run


def test_detail_reference_pdf_words_meet_pixel_window(page_pipeline, monkeypatch):
    monkeypatch.setattr(pipeline, 'extract_bar_takeoff', lambda **k: ([], None))
    out = page_pipeline()
    assert any(link.detail_sheet == 'S101' for link in out['detail_links'])


def test_schedule_finder_receives_pixel_words(page_pipeline, monkeypatch):
    monkeypatch.setattr(bt, '_TWO_PASS_ENABLED', True)
    monkeypatch.setattr(bt, 'extract_page_map', lambda *a: {'page_type': 'schedule'})
    monkeypatch.setattr(bt, 'extract_rebar_data_with_vision', lambda *a, **k: {'structures': []})
    monkeypatch.setattr(bt, 'enrich_extracted_data_with_pdfplumber', lambda *a: 0)
    seen = []
    def finder(words, *args):
        seen.extend(words)
        return None
    monkeypatch.setattr(bt, 'find_schedule_table_bbox', finder)
    page_pipeline()
    assert seen[0]['bbox'] == [1000, 800, 1100, 840]


def test_outer_crop_translates_nested_source_evidence(tmp_path):
    from src.region_splitter import DrawingRegion, crop_region_to_file, translate_bar_bboxes
    from src.schema import BarRecord
    p = tmp_path / 'page.png'
    Image.new('RGB', (1000, 1000)).save(p)
    region = DrawingRegion((100, 100, 400, 300))
    crop_region_to_file(p, region, tmp_path, 1, 0)
    bar = BarRecord(job_id='J', page_number=1, bar_mark='1', evidence_text='source',
                    bbox_xywh=(10, 20, 30, 40),
                    source_evidence_json=json.dumps([{'text': 'source', 'bbox_xywh': [10, 20, 30, 40]}]))
    translate_bar_bboxes([bar], region)
    assert json.loads(bar.source_evidence_json)[0]['bbox_xywh'] == [70, 80, 30, 40]


def test_invalid_model_box_is_not_replaced_with_region_box(resized_extractor):
    from src.validate import attach
    ex, respond = resized_extractor
    respond({'structures': [{'element_type': 'slab', 'evidence_text': 'source',
                              'bbox': {'x': -10, 'y': 10, 'w': 50, 'h': 50}}]})
    data = ex.extract_region(Image.new('RGB', (400, 400)), 'region_1')
    record = attach('J', None, 1, 'r', (100, 100, 400, 400), data['structures'][0], 'region')
    assert record.bbox_xywh is None
    assert record.needs_review


def test_region_map_thumbnail_uses_actual_axes():
    from src.region_splitter import _claude_map_pass
    ex = SimpleNamespace(_call=lambda *a, **k: {'regions': [
        {'bbox': [100, 100, 500, 499], 'label': 'detail'}]})
    # Actual thumbnail is 1200 x 599; the y scale differs after rounding.
    out = _claude_map_pass(Image.new('RGB', (2401, 1200)), ex, 1, 2401, 1200)
    assert out[0].bbox == (200, 200, 1000, 999)
