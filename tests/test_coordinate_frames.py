"""Explicit frame invariants and real consumer composition; no model traffic."""
import json
import re

import pytest
from PIL import Image

from src.coordinate_frames import (
    Frame, Box, page_frame, bind_image, image_frame, crop_image, resize_image,
    save_frame, load_frame, words_in_frame, transform_payload,
)
from src import bar_takeoff as bt
from src.region_splitter import DrawingRegion, crop_region_to_file, translate_bar_bboxes
from src.schema import BarRecord
from tests.test_coordinate_contract_regressions import resized_extractor, structure_map


def test_identity_roundtrip_composition_and_source():
    page = page_frame(3, 2400, 1800, 800, 900)
    outer = Frame('outer', 1000, 900, 'OUTER_CROP_PIXELS', page, offset_x=80, offset_y=100)
    inner = Frame('inner', 500, 400, 'INNER_STRUCTURE_CROP_PIXELS', outer, offset_x=200, offset_y=150)
    encoded = Frame('encoded', 250, 100, 'API_ENCODED_PIXELS', inner, 2, 4)
    box = Box((10, 20, 60, 45), encoded, 'physical-source-A')
    expected = (300, 330, 400, 430)
    assert box.convert(encoded) == box
    assert box.to_parent().to_parent().to_parent().xyxy == expected
    assert box.to_page().xyxy == expected
    assert box.to_page().convert(encoded).xyxy == pytest.approx(box.xyxy, abs=1e-9)
    assert box.to_page().source_id == 'physical-source-A'
    assert Box.from_xywh((10, 20, 50, 25), encoded).xyxy == box.xyxy


def test_pdf_words_actual_nonuniform_dimensions_and_provenance():
    frame = page_frame(1, 2400, 1800, 800, 900)
    word = {'text': 'S101', 'source': 'pdf', 'confidence': .9, 'bbox': [10,20,30,40]}
    out = words_in_frame([word], frame)[0]
    assert out['bbox'] == [30,40,90,80]
    assert out['source'] == 'pdf' and out['confidence'] == .9
    assert out['bbox_source']['xyxy'] == [10,20,30,40]
    assert word['bbox'] == [10,20,30,40]
    assert words_in_frame([out], frame) == [out]


def test_unknown_pdf_placement_is_not_guessed():
    frame = page_frame(1, 1000, 1000, 200, 300, aligned=False)
    words = [{'text': 'PDF', 'source': 'pdf', 'bbox': [10,10,20,20]},
             {'text': 'OCR', 'source': 'ocr', 'bbox': [10,10,20,20]}]
    assert [w['text'] for w in words_in_frame(words, frame)] == ['OCR']
    assert frame.ancestor('PAGE_PDF_POINTS') is None


def test_padded_clamped_crop_origin_is_serialized(tmp_path):
    p = tmp_path / 'page.png'
    Image.new('RGB', (1000, 800)).save(p)
    region = DrawingRegion((10, 20, 400, 300))
    path = crop_region_to_file(p, region, tmp_path, 7, 2)
    frame = load_frame(path)
    assert (frame.offset_x, frame.offset_y, frame.width, frame.height) == (0,0,450,360)
    assert frame == region.frame
    assert Frame.from_dict(frame.to_dict()) == frame
    bar = BarRecord(job_id='J', page_number=7, bar_mark='A', evidence_text='source', bbox_xywh=(10,20,30,40))
    translate_bar_bboxes([bar], region)
    assert bar.bbox_xywh == (10,20,30,40)


@pytest.mark.parametrize('values', [(-.01,1,2,2),(99,1,2,2),(1,1,0,2),
                                     (1,1,-1,2),(float('nan'),1,2,2),(1,1,float('inf'),2)])
def test_invalid_model_boxes_rejected_with_source(values):
    frame = Frame('api',100,100)
    out = transform_payload({'row_bbox': list(values)}, frame, frame, strict=True)
    assert out['row_bbox'] is None
    assert out['_coordinate_provenance'][0]['unresolved']
    assert out['_coordinate_provenance'][0]['source_frame']['frame_id'] == 'api'


@pytest.mark.parametrize('dims', [(0,100),(-1,100),(100,float('nan'))])
def test_invalid_frame_dimensions_rejected(dims):
    with pytest.raises(ValueError):
        Frame('invalid',*dims)


def test_clipping_is_explicit_and_only_at_target_boundary():
    page = page_frame(1,1000,1000)
    child = Frame('crop',100,100,'OUTER_CROP_PIXELS',page,offset_x=200,offset_y=200)
    box = Box((190,210,230,240),page)
    assert box.convert(child).xyxy == (-10,10,30,40)
    assert box.convert(child).clipped().xyxy == (0,10,30,40)
    out = transform_payload({'bbox': box.xywh()},page,child)
    assert out['bbox'] == [0,10,30,30]
    with pytest.raises(ValueError):
        box.convert(Frame('unrelated',1000,1000))
    with pytest.raises(ValueError):
        bind_image(Image.new('RGB',(10,10)),page)


def test_cache_retains_encoded_boxes_and_normalizes_once(resized_extractor, tmp_path):
    ex, respond = resized_extractor
    invoke = respond({'structures':[{'row_bbox':[10,20,30,40]}]})
    img = Image.new('RGB',(400,400))
    first = ex._call('same',img,100,'first')
    second = ex._call('same',img,100,'second')
    assert first['structures'][0]['row_bbox'] == second['structures'][0]['row_bbox'] == [20,40,60,80]
    assert invoke.call_count == 1
    cached = [json.loads(p.read_text()) for p in (tmp_path/'cache').rglob('*.json')]
    assert cached and cached[0]['data']['structures'][0]['row_bbox'] == [10,20,30,40]
    traces = [json.loads(p.read_text()) for p in (tmp_path/'debug').rglob('coordinate_boxes.json')]
    assert len(traces) == 2
    assert traces[1]['boxes'][0]['input'] == [10,20,30,40]


def test_nested_outer_inner_api_to_page_and_viewer(resized_extractor, tmp_path):
    from src.export_html_barlist import export_html_barlist
    ex, respond = resized_extractor
    respond({'structures':[{'structure_ref':'SLAB A','rebar_callouts':[{'row_bbox':[10,20,50,25]}]}]})
    page = bind_image(Image.new('RGB',(2400,1800)),page_frame(1,2400,1800))
    outer = crop_image(page,(80,80,2080,1580),'outer','OUTER_CROP_PIXELS')
    out = bt._extract_per_structure_crops(outer,ex,1,structure_map())
    struct = out['structures'][0]
    assert struct['structure_ref'] == 'SLAB A'
    row = struct['rebar_callouts'][0]
    assert row['row_bbox'] == [620,340,100,50]
    region = DrawingRegion((120,120,1920,1420),frame=image_frame(outer))
    bar = BarRecord(job_id='J',page_number=1,bar_mark='1',evidence_text='source',bbox_xywh=tuple(row['row_bbox']))
    translate_bar_bboxes([bar],region)
    assert bar.bbox_xywh == (700,420,100,50)
    (tmp_path/'pages').mkdir()
    page.save(tmp_path/'pages/page_001.png')
    html = export_html_barlist([bar],tmp_path).read_text()
    payload = json.loads(re.search(r'const BARS  = (.*);',html).group(1))[0]
    # Existing viewer padding is intentionally preserved (36 x 27 pixels).
    assert (payload['xmin'],payload['ymin'],payload['xmax'],payload['ymax']) == (27.67,21.83,34.83,27.61)
    traces = [json.loads(p.read_text()) for p in (tmp_path/'debug').rglob('coordinate_boxes.json')]
    assert traces[0]['boxes'][0]['page_xyxy'] == [700,420,800,470]


def test_schedule_upscale_has_inverse_parent_transform():
    from src.schedule_table_extractor import crop_and_upscale
    page = bind_image(Image.new('RGB',(1000,800)),page_frame(1,1000,800))
    crop = crop_and_upscale(page,(100,200,500,600),2)
    assert crop.size == (800,800)
    assert Box((20,40,100,120),image_frame(crop)).to_page().xyxy == (110,220,150,260)
