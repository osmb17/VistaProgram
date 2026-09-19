import copy
import pytest
from src import schedule_recovery as sr, schedule_table_extractor as st
from tests.test_schedule_completeness import branch, callout, structure, HEADER, COMPLETE, PARTIAL


@pytest.mark.parametrize('label,tables,headers,calls,state',[
 ('detail_drawing',[],[],0,'not_eligible'),
 ('schedule',COMPLETE,None,0,'not_needed'),
 ('schedule',PARTIAL,None,1,'returned_rows'),
 ('schedule',[],None,1,'returned_rows'),
 ('schedule',[],[],0,'no_local_crop'),
 ('schedule',[HEADER],None,0,'not_needed'),
])
def test_branch_call_bound_and_status(branch,label,tables,headers,calls,state):
    r=branch(page_type=label,tables=tables,page_words=headers)
    assert r.model.call_count==calls
    d=r.data['_schedule_status']
    assert d['recovery_attempts']==calls
    assert d['recovery_state']==state
    if tables==PARTIAL:
        assert d['parsed']==1 and d['unresolved']==1 and d['failed_rows']==1


def test_partial_valid_vector_fields_outweigh_recovered_disagreement(branch):
    r=branch(tables=[HEADER,['101','12','#5','']],
             initial={'structures':[]},
             response={'schedule_rows':[dict(bar_mark='101',quantity=99,bar_size='#5',cut_length='6-3')]})
    rows=[c for s in r.data['structures'] for c in s['rebar_callouts'] if c.get('bar_mark')=='101']
    assert len(rows)==1 and rows[0]['quantity']==12
    assert rows[0]['cut_length_final']=='6-3'
    assert rows[0]['needs_review'] and rows[0]['conflicts']


@pytest.mark.parametrize('response,state',[({'schedule_rows':[]},'returned_zero_rows'),
                                         ({'schedule_rows':'bad'},'malformed_response'),
                                         ({'wrong_key':[]},'malformed_response')])
def test_zero_rows_are_not_malformed_or_skipped(branch,response,state):
    r=branch(tables=[],response=response)
    assert r.model.call_count==1
    assert r.data['_schedule_status']['recovery_state']==state


def test_empty_missing_malformed_and_unparsed_tables_differ():
    assert sr.inspect_tables([]).vector_state=='missing_table'
    assert sr.inspect_tables([[HEADER]]).vector_state=='empty_schedule'
    assert sr.inspect_tables([[HEADER]]).complete
    assert sr.inspect_tables(['bad']).vector_state=='malformed_table'
    assert sr.inspect_tables([[HEADER,['101','12','?','']]]).diagnostic()['failed_rows']==1
    assert sr.inspect_tables([[['FOOTING','HEIGHT'],['A','12']]]).vector_state=='no_schedule_table'


def test_header_roles_must_be_distinct_and_local():
    assert sr.strong_header(HEADER)
    assert not sr.strong_header(['mark qty size'])
    assert not sr.strong_header(['SIZE','LENGTH'])
    w=[dict(text=t,bbox=[i*100,i*100,i*100+50,i*100+10]) for i,t in enumerate(HEADER)]
    assert not sr.word_header_evidence(w)


def test_repair3_pdf_word_and_crop_transform_unchanged(branch):
    from src.coordinate_frames import image_frame
    r=branch(tables=PARTIAL)
    img=r.model.call_args.args[1]
    f=image_frame(img)
    assert f.ancestor('PAGE_RASTER_PIXELS').width==800
    assert f.ancestor('PAGE_PDF_POINTS').width==200
    assert f.parent.offset_x==64 and f.parent.offset_y==64
    assert f.scale_x==.5 and f.scale_y==.5


def test_multiple_table_marks_do_not_merge_by_table_order():
    d={'structures':[]}
    rows=[dict(callout('101',source='pdfplumber_schedule'),_schedule_table=i) for i in [0,1]]
    sr.reconcile_rows(d,rows,1)
    assert len(d['structures'][0]['rebar_callouts'])==2
    status=sr.ScheduleStatus()
    sr.reconcile_rows(d,[callout('101',length='9-0',source='vision_crop_schedule')],1,status)
    assert status.ambiguous==1
    assert [r['cut_length_final'] for r in d['structures'][0]['rebar_callouts'][:2]]==['6-3','6-3']


def test_unparsed_size_does_not_discard_valid_vector_quantity(branch):
    r=branch(tables=[HEADER,['102','8','?','5-0']],initial={'structures':[]},
             response={'schedule_rows':[dict(bar_mark='102',quantity=99,bar_size='#4',cut_length='5-0')]})
    rows=[c for s in r.data['structures'] for c in s['rebar_callouts']]
    assert len(rows)==1
    assert rows[0]['quantity']==8
    assert rows[0]['conflicts'] and rows[0]['needs_review']
