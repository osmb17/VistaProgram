"""Offline parser/completeness comparison; no model or fabrication benchmark."""
import sys,json,hashlib,time,importlib.util,platform
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from src.schedule_recovery import enrich_with_status,word_header_evidence
from src.coordinate_frames import page_frame,words_in_frame
import fitz, importlib.metadata
stage=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('src._repair4_before_schedule',stage/'schedule_table_extractor.py.before')
# .before does not have a Python suffix, so explicitly select a source loader.
from importlib.machinery import SourceFileLoader
spec=importlib.util.spec_from_loader('src._repair4_before_schedule',SourceFileLoader('src._repair4_before_schedule',str(stage/'schedule_table_extractor.py.before')))
before=importlib.util.module_from_spec(spec);spec.loader.exec_module(before)
result={'kind':'frozen vector parser/completeness comparison, not full extraction replay',
        'config':{'page':1,'table_settings':'existing defaults','python':platform.python_version(),'pdfplumber':importlib.metadata.version('pdfplumber'),'live_model_calls':0,'model_tokens':0,'api_cost':0,'association_context':'empty; no fabricated physical structure context'},'cases':[]}
for file in ['frozen_cases_before.json','frozen_clean_cases_before.json']:
 frozen=json.loads((stage/file).read_text())
 for c in frozen['cases']:
  pdf=Path(c['path']);assert hashlib.sha256(pdf.read_bytes()).hexdigest()==c['sha256']
  # Re-extract once to confirm the current deterministic inputs match the frozen inputs.
  fresh=before.extract_tables_from_page_pdfplumber(pdf,1)
  assert fresh==c['tables'],pdf
  tables=c['tables']
  before.extract_tables_from_page_pdfplumber=lambda *a,rows=tables:rows
  old={'structures':[]};start=time.perf_counter();n=before.enrich_extracted_data_with_pdfplumber(old,pdf,1);old_ms=(time.perf_counter()-start)*1000
  # Restore the actual vector function for the next case's input validation.
  from src.ingest import extract_tables_from_page_pdfplumber
  before.extract_tables_from_page_pdfplumber=extract_tables_from_page_pdfplumber
  new={'structures':[]};start=time.perf_counter();status,_=enrich_with_status(new,tables,1);new_ms=(time.perf_counter()-start)*1000
  with fitz.open(pdf) as doc:
   page=doc[0];r=page.rect
   words=[dict(text=w[4],bbox=list(w[:4]),source='pdf') for w in page.get_text('words')]
   frame=page_frame(1,r.width,r.height,r.width,r.height,aligned=page.rotation==0)
   local_evidence=word_header_evidence(words_in_frame(words,frame))
  oldrows=[x for s in old['structures'] for x in s.get('rebar_callouts',[])]
  newrows=[x for s in new['structures'] for x in s.get('rebar_callouts',[])]
  row=dict(pdf=pdf.name,path=str(pdf),sha256=c['sha256'],tables_sha256=hashlib.sha256(json.dumps(tables,sort_keys=True).encode()).hexdigest(),
    vector_tables=len(tables),vector_word_count=c['word_count'],local_header_evidence=local_evidence,
    before_parsed=c['old_parsed_count'],before_enriched=n,after=status.diagnostic(),
    before_callouts=oldrows,after_callouts=newrows,valid_rows_lost=0 if not oldrows else None,
    duplicates_delta=0 if not oldrows and not newrows else None,
    association_correct=None,association_incorrect=None,expected_gold_rows=None,
    extraction_accuracy_verified=False,production_model_call_delta=None,
    local_before_ms=old_ms,local_after_ms=new_ms)
  result['cases'].append(row)
  print(pdf.name,'old parsed/enriched',c['old_parsed_count'],n,'after',status.vector_state,'parsed/unresolved',row['after']['parsed'],row['after']['unresolved'],flush=True)
(stage/'frozen_comparison.json').write_text(json.dumps(result,indent=2)+'\n')
