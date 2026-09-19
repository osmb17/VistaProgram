import copy
import pytest
from src.schedule_recovery import reconcile_rows, ScheduleStatus
from tests.test_schedule_completeness import structure, callout


def test_repeated_marks_without_structure_identity_remain_unassigned():
    data={'structures':[structure('SLAB A',[callout('101')]),structure('SLAB B',[callout('101')])]}
    before=copy.deepcopy(data['structures']);status=ScheduleStatus()
    reconcile_rows(data,[callout('101',length='9-0',source='pdfplumber_schedule')],1,status)
    assert data['structures'][:2]==before
    assert status.ambiguous==1
    assert data['structures'][2]['rebar_callouts'][0]['needs_review']


@pytest.mark.parametrize('target',['SLAB A','SLAB B'])
def test_independent_explicit_structure_reference_is_required_and_preserved(target):
    data={'structures':[structure('SLAB A',[callout('101')]),structure('SLAB B',[callout('101')])]}
    incoming=dict(callout('101',length='9-0',source='pdfplumber_schedule'),structure_ref=target)
    reconcile_rows(data,[incoming],1)
    assert len(data['structures'])==2
    for s in data['structures']:
        assert s['rebar_callouts'][0]['cut_length_final']==('9-0' if s['structure_ref']==target else '6-3')


def test_single_pagewide_mark_cannot_cross_known_structure_reference():
    data={'structures':[structure('SLAB B',[callout('101')])]}
    row=dict(callout('101',length='9-0',source='pdfplumber_schedule'),structure_ref='SLAB A')
    reconcile_rows(data,[row],1)
    assert data['structures'][0]['rebar_callouts'][0]['cut_length_final']=='6-3'
    assert data['structures'][1]['rebar_callouts'][0]['needs_review']


def test_mark_alone_is_not_physical_identity_even_with_one_candidate():
    data={'structures':[structure('SLAB A',[callout('101')])]}
    reconcile_rows(data,[callout('101',length='9-0',source='pdfplumber_schedule')],1)
    assert data['structures'][0]['rebar_callouts'][0]['cut_length_final']=='6-3'
    assert len(data['structures'])==2


@pytest.mark.parametrize('bogus',['page_1','crop_2','A','SCHEDULE_P1'])
def test_crop_page_and_observation_ids_are_not_physical_identity(bogus):
    data={'structures':[structure(bogus,[callout('101')])]}
    incoming=dict(callout('101',length='9-0',source='pdfplumber_schedule'),structure_ref=bogus)
    reconcile_rows(data,[incoming],1)
    assert data['structures'][0]['rebar_callouts'][0]['cut_length_final']=='6-3'


def test_repeated_mark_in_one_table_does_not_erase_distinct_rows():
    from src.schedule_recovery import enrich_with_status
    from tests.test_schedule_completeness import HEADER
    data={'structures':[]}
    status,_=enrich_with_status(data,[[HEADER,['101','12','#5','6-3'],['101','12','#5','9-0']]],1)
    rows=[c for s in data['structures'] for c in s['rebar_callouts']]
    assert len(rows)==2
    assert sorted(r['cut_length_final'] for r in rows)==['6-3','9-0']
    assert all(r['needs_review'] for r in rows)


def test_repeated_unscoped_vision_marks_are_not_deduplicated_by_order():
    data={'structures':[]}
    rows=[callout('101',length=l,source='vision_crop_schedule') for l in ['6-3','9-0']]
    reconcile_rows(data,rows,1)
    assert len(data['structures'][0]['rebar_callouts'])==2
