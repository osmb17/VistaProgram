"""Repair #5: evidence-only handoff, through the real calculator and export."""
import json
from unittest.mock import Mock

from src import pipeline,bar_takeoff as bt,schedule_table_extractor as st
from src.export import export_all
from tests.test_coordinate_contract_regressions import page_pipeline
from tests.test_schedule_completeness import COMPLETE


def test_unassigned_schedule_survives_calculation_and_export(page_pipeline,monkeypatch,tmp_path):
    monkeypatch.setattr(bt,'_TWO_PASS_ENABLED',True)
    monkeypatch.setattr(bt,'extract_page_map',lambda *a:{'page_type':'schedule'})
    monkeypatch.setattr(bt,'extract_rebar_data_with_vision',lambda *a,**k:{'structures':[]})
    monkeypatch.setattr(bt,'_augment_with_legend_rows',lambda **k:k['extracted_data'])
    monkeypatch.setattr(bt,'apply_parametric_solvers',lambda d,*a,**k:d)
    monkeypatch.setattr(st,'extract_tables_from_page_pdfplumber',lambda *a:[COMPLETE])
    calculator=Mock(wraps=bt.generate_full_barlist)
    monkeypatch.setattr(bt,'generate_full_barlist',calculator)
    monkeypatch.setattr(pipeline,'export_all',export_all)
    page_pipeline()
    assert calculator.call_count==1
    # This is the actual pre-existing calculator guard, not a fabricated result.
    assert calculator.call_args.args[0]['structures'][0]['dimensions']=={}
    audit=json.loads((tmp_path/'out/audit.json').read_text())
    review=audit.get('schedule_review_evidence',[])
    assert review, 'Schedule evidence disappeared when the real calculator emitted no bars'
    assert review[0]['eligible_for_fabrication'] is False
    observation=next(e for e in review[0]['entries'] if e['kind']=='schedule_observation')
    assert observation['callout']['bar_mark']=='101'
    assert observation['callout']['quantity']==12
    assert (tmp_path/'out/schedule_review_evidence.csv').exists()
    assert not (tmp_path/'out/barlist.csv').exists()


def test_collapsed_rows_survive_the_no_structures_early_return(page_pipeline,monkeypatch,tmp_path):
    # Same failure shape as SB3126: multiple physical lines in one vector row.
    table=[['MARK','QTY','SIZE','LENGTH'],['101\n102','12\n8','#5\n#4','6-3\n5-0']]
    monkeypatch.setattr(bt,'_TWO_PASS_ENABLED',True)
    monkeypatch.setattr(bt,'extract_page_map',lambda *a:{'page_type':'schedule'})
    monkeypatch.setattr(bt,'extract_rebar_data_with_vision',lambda *a,**k:{'structures':[]})
    monkeypatch.setattr(bt,'_augment_with_legend_rows',lambda **k:k['extracted_data'])
    monkeypatch.setattr(bt,'apply_parametric_solvers',lambda d,*a,**k:d)
    monkeypatch.setattr(st,'extract_tables_from_page_pdfplumber',lambda *a:[table])
    # No local table header in this pipeline's word fixture; no model recovery call.
    monkeypatch.setattr(pipeline,'export_all',export_all)
    page_pipeline()
    audit=json.loads((tmp_path/'out/audit.json').read_text())
    review=audit['schedule_review_evidence'][0]
    assert review['schedule_status']['unresolved']==1
    assert review['entries'][0]['row']['raw']==table[1]
    assert review['eligible_for_fabrication'] is False
    assert not (tmp_path/'out/barlist.csv').exists()


def test_capture_is_immutable_and_preserves_repeated_marks_and_frames():
    import copy
    from PIL import Image
    from src.coordinate_frames import page_frame,crop_image,bind_image
    from src.schedule_review import capture_schedule_review
    image=bind_image(Image.new('RGB',(1000,800)),page_frame(2,1000,800,250,200))
    crop=crop_image(image,(100,200,700,700),'outer','OUTER_CROP_PIXELS')
    row=dict(bar_mark='101',bar_size='#5',quantity=12,source_kind='pdfplumber_schedule',needs_review=True)
    data={'_schedule_status':{'evidence':['vector_header:0'],'complete':True},
          'structures':[dict(structure_ref=ref,dimensions={},rebar_callouts=[copy.deepcopy(row)]) for ref in ['SLAB A','SLAB B']]}
    original=copy.deepcopy(data);sink=[]
    for _ in range(2):
        capture_schedule_review(data,sink,job_id='J',page_number=2,page_image=crop,image_path='crop.png')
    assert data==original
    assert len(sink)==2 and len(sink[0]['entries'])==2
    assert sink[0]['review_id']!=sink[1]['review_id']
    assert [e['structure_ref'] for e in sink[0]['entries']]==['SLAB A','SLAB B']
    assert sink[0]['frame']['offset_x']==100 and sink[0]['frame']['offset_y']==200
    assert sink[0]['frame']['parent']['frame_id']=='page_2:raster'
    row['quantity']=99
    data['structures'][0]['rebar_callouts'][0]['quantity']=99
    assert sink[0]['entries'][0]['callout']['quantity']==12


def test_audit_evidence_never_becomes_a_bar_record_or_barlist_total(tmp_path):
    import csv
    from src.schema import BarRecord
    bar=BarRecord(job_id='J',page_number=1,bar_mark='TRUSTED',bar_size='#5',quantity='2',evidence_text='existing bar')
    review=[dict(review_id='review-1',job_id='J',page_number=1,source_image='page.png',
                 frame={'frame_id':'page_1:raster'},eligible_for_fabrication=False,
                 entries=[dict(kind='schedule_observation',callout={'bar_mark':'UNRESOLVED','quantity':999})])]
    export_all([],tmp_path,bar_records=[bar],schedule_review=review)
    rows=list(csv.DictReader((tmp_path/'barlist.csv').open()))
    assert len(rows)==1
    assert rows[0]['BarMark']=='TRUSTED'
    assert rows[0]['Quantity']=='2'
    audit=json.loads((tmp_path/'audit.json').read_text())
    assert audit['total_records']==0
    assert audit['schedule_review_evidence']==review
    assert 'UNRESOLVED' not in (tmp_path/'review_dashboard.csv').read_text()


def test_no_schedule_evidence_and_empty_rerun_do_not_leave_stale_review(tmp_path):
    from PIL import Image
    from src.schedule_review import capture_schedule_review
    sink=[]
    capture_schedule_review({'structures':[]},sink,job_id='J',page_number=1,
                            page_image=Image.new('RGB',(100,100)),image_path='page.png')
    assert sink==[]
    (tmp_path/'schedule_review_evidence.csv').write_text('stale unresolved record')
    export_all([],tmp_path,schedule_review=sink)
    assert len((tmp_path/'schedule_review_evidence.csv').read_text().splitlines())==1
    assert json.loads((tmp_path/'audit.json').read_text())['schedule_review_evidence']==[]
