"""Schedule repair branch tests. Model traffic and downstream engineering isolated."""
import copy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image
from src import bar_takeoff as bt, schedule_table_extractor as st
from src.coordinate_frames import page_frame, save_frame

HEADER = ['MARK', 'QTY', 'SIZE', 'LENGTH']
COMPLETE = [HEADER, ['101','12','#5','6-3']]
PARTIAL = COMPLETE + [['102','8','?','5-0']]


def callout(mark='', size='#5', qty=12, length='6-3', source='primary_extraction'):
    return dict(bar_mark=mark,bar_marks=[mark] if mark else [],bar_size=size,quantity=qty,
                dim_b=length,cut_length_final=length,source_kind=source,bar_type='fixed_qty',evidence_text='fixture')


def structure(name, rows):
    return dict(structure_ref=name,structure_label=name,element_type='slab',dimensions={},rebar_callouts=rows)


def words():
    # PDF points; actual page scale is x4,y4.
    return [dict(text=t,bbox=[20+i*30,20,40+i*30,25],source='pdf')
            for i,t in enumerate(HEADER)] + [dict(text='101 12 #5 6-3',bbox=[20,30,130,35],source='pdf')]


@pytest.fixture
def branch(monkeypatch,tmp_path):
    image=tmp_path/'page.png'; Image.new('RGB',(800,800)).save(image)
    save_frame(image,page_frame(1,800,800,200,200))
    monkeypatch.setattr(bt,'_TWO_PASS_ENABLED',True)
    monkeypatch.setattr(bt,'_augment_with_legend_rows',lambda **kw: kw['extracted_data'])
    monkeypatch.setattr(bt,'_remediate_missing_structures',lambda img,ex,p,pm,d,*a,**kw:d)
    monkeypatch.setattr(bt,'_filter_structures_for_bar_takeoff',lambda d,*a:d)
    monkeypatch.setattr(bt,'apply_parametric_solvers',lambda d,*a,**kw:d)
    monkeypatch.setattr(bt,'generate_full_barlist',lambda d:[])
    monkeypatch.setattr(bt,'convert_barlist_to_records',lambda *a:[])
    from src import text_oracle
    monkeypatch.setattr(text_oracle,'apply_text_oracle',lambda *a:0)
    def run(page_type='schedule',tables=None,initial=None,response=None,page_words=None):
        captured={}
        monkeypatch.setattr(bt,'apply_parametric_solvers',lambda d,*a,**kw: (captured.update(data=d) or d))
        data=copy.deepcopy(initial or {'structures':[structure('Slab A',[callout()])]})
        monkeypatch.setattr(bt,'extract_page_map',lambda *a:{'page_type':page_type})
        monkeypatch.setattr(bt,'extract_rebar_data_with_vision',lambda *a,**kw:data)
        vector=Mock(return_value=copy.deepcopy([tables if tables is not None else COMPLETE] if tables != [] else []))
        monkeypatch.setattr(st,'extract_tables_from_page_pdfplumber',vector)
        model=Mock(return_value=response or {'schedule_rows':[dict(bar_mark='102',bar_size='#4',quantity=8,cut_length='5-0')]})
        ex=SimpleNamespace(_call=model)
        bt.extract_bar_takeoff([],1,words() if page_words is None else page_words,800,800,image,'J',ex,pdf_path=tmp_path/'source.pdf')
        return SimpleNamespace(data=captured['data'],model=model,vector=vector)
    return run


def test_non_schedule_label_does_not_hide_vector_schedule(branch):
    r=branch(page_type='detail_drawing')
    assert r.vector.call_count == 1
    assert any(c.get('bar_mark')=='101' for s in r.data['structures'] for c in s['rebar_callouts'])


def test_partial_vector_success_does_not_suppress_recovery(branch):
    r=branch(tables=PARTIAL)
    assert r.model.call_count == 1
    assert any(c.get('bar_mark')=='102' for s in r.data['structures'] for c in s['rebar_callouts'])


def test_repeated_size_quantity_does_not_assign_first(monkeypatch):
    data={'structures':[structure('A',[callout()]),structure('B',[callout()])]}
    monkeypatch.setattr(st,'extract_tables_from_page_pdfplumber',lambda *a:[COMPLETE])
    st.enrich_extracted_data_with_pdfplumber(data,'fixture.pdf',1)
    assert data['structures'][0]['rebar_callouts'][0]['bar_marks']==[]
    assert data['structures'][1]['rebar_callouts'][0]['bar_marks']==[]
    assert any(c.get('bar_mark')=='101' for s in data['structures'][2:] for c in s['rebar_callouts'])


@pytest.mark.parametrize('length',['6-3','9-0'])
def test_crop_reconciles_resolved_vector_row(branch,length):
    from src.coordinate_frames import bind_image
    initial={'structures':[structure('Bar Schedule',[callout('101',source='pdfplumber_schedule')])]}
    r=branch(tables=[],initial=initial,response={'schedule_rows':[dict(bar_mark='101',bar_size='#5',quantity=12,cut_length=length)]})
    rows=[c for s in r.data['structures'] for c in s['rebar_callouts'] if c.get('bar_mark')=='101']
    assert len(rows)==1
    assert rows[0]['cut_length_final']=='6-3'
    if length!='6-3':
        assert rows[0].get('needs_review')
