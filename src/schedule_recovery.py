"""Bounded schedule eligibility, completeness and conservative reconciliation.

No physical identity inference. Existing parsers, crop geometry and prompts own
those contracts; this module decides whether their results are complete enough.
"""
from dataclasses import dataclass, field, asdict
import copy
from collections import Counter
import re

from . import schedule_table_extractor as tables
from .coordinate_frames import words_in_frame, image_frame


@dataclass
class ScheduleStatus:
    evidence: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    failed: list = field(default_factory=list)
    vector_state: str = 'not_available'
    matched: int = 0
    unresolved_associations: int = 0
    ambiguous: int = 0
    preserved: int = 0
    recovery_attempts: int = 0
    recovery_state: str = 'not_eligible'
    conflicts: int = 0

    @property
    def unresolved(self):
        return [r for r in self.rows if not r['complete']]

    @property
    def complete(self):
        return self.vector_state in {'parsed', 'empty_schedule'} and not self.unresolved and not self.failed

    def diagnostic(self):
        return dict(asdict(self), detected=len(self.rows), parsed=sum(bool(r['parsed']) for r in self.rows),
                    unresolved=len(self.unresolved), failed_rows=sum(r.get('parse_failed', False) for r in self.rows),
                    complete=self.complete,
                    count_basis='vector row units; multiline cells are unresolved, not counted as individual bars')


def strong_header(row):
    cols = tables._detect_columns(row)
    required = ('mark', 'qty', 'size')
    return all(k in cols for k in required) and len({cols[k] for k in required}) == 3


def word_header_evidence(words):
    """Three distinct header roles in one local text line; no page-label change."""
    bands = []
    for w in sorted(words, key=lambda w: w['bbox'][1]):
        x0,y0,x1,y1 = w['bbox']
        band = next((b for b in bands if abs(b[0]-y0) <= max(8, y1-y0)), None)
        if band is None:
            band = [y0, []]; bands.append(band)
        band[1].append(w)
    return any(strong_header([w['text'] for w in sorted(b[1],key=lambda w:w['bbox'][0])]) for b in bands)


def inspect_tables(raw_tables):
    status = ScheduleStatus(vector_state='missing_table' if not raw_tables else 'no_schedule_table')
    if not isinstance(raw_tables, (list, tuple)):
        status.vector_state='malformed_table'; status.failed.append('invalid table collection'); return status
    for ti, table in enumerate(raw_tables or []):
        if not isinstance(table, (list, tuple)) or any(not isinstance(r, (list, tuple)) for r in table):
            status.failed.append(f'malformed_table:{ti}'); continue
        header = next(((i,r) for i,r in enumerate(table[:6]) if strong_header(r)), None)
        if header is None:
            continue
        status.evidence.append(f'vector_header:{ti}')
        hi, cells = header
        cols = tables._detect_columns(cells)
        for ri, raw in enumerate(table[hi+1:], hi+1):
            if not any(str(c or '').strip() for c in raw) or strong_header(raw):
                continue
            parsed = tables._parse_table([cells, raw])
            row = parsed[0] if parsed else None
            missing = []
            if row is None:
                missing.append('unparsed')
            else:
                for key in ('bar_mark','bar_size','quantity'):
                    if not row.get(key): missing.append(key)
                if ('length' in cols or 'dim_b' in cols) and not row.get('cut_length_final'):
                    missing.append('length')
            # A collapsed column is not a confident single bar row.
            for key in ('mark','qty','size','length','dim_b'):
                value = tables._cell(raw, cols.get(key))
                if '\n' in value:
                    missing.append(f'multiline_{key}')
            fields = {}
            if not any(m.startswith('multiline_') for m in missing):
                mark = tables._cell(raw, cols.get('mark')).upper()
                qty = tables._cell(raw, cols.get('qty'))
                size = tables._cell(raw, cols.get('size'))
                if tables._MARK_RE.fullmatch(mark): fields['bar_mark'] = mark
                if re.fullmatch(r'\d+', qty) and int(qty)>0: fields['quantity'] = int(qty)
                if re.fullmatch(r'#?\s*\d{1,2}', size) and tables._normalize_bar_size(size):
                    fields['bar_size'] = tables._normalize_bar_size(size)
            status.rows.append(dict(table=ti,row=ri,raw=raw,parsed=row,trusted_fields=fields,
                                    complete=not missing,missing=missing,parse_failed=row is None))
    if status.evidence:
        status.vector_state = 'partial' if status.unresolved else ('parsed' if status.rows else 'empty_schedule')
    if status.failed: status.vector_state='malformed_table'
    return status


def _mark(row):
    marks = row.get('bar_marks') or []
    m = str(row.get('bar_mark') or (marks[0] if len(marks)==1 else '')).strip().upper()
    return m if tables._MARK_RE.fullmatch(m) else ''


def _review(row, reason):
    row['needs_review'] = True
    row['needs_review_reason'] = (str(row.get('needs_review_reason') or '')+' '+reason).strip()


def _evidence(row):
    return dict(source_kind=row.get('source_kind','unknown'), source_name=None,
                text=row.get('evidence_text'),bbox_xywh=None,chosen=False)


def _physical_ref(value):
    # Same conservative instance forms as Repair #2, without importing or
    # changing its nested dedup policy. Observation IDs are explicitly excluded.
    ref = str(value or '').strip().lower()
    if not re.fullmatch(r'(?:[a-z][a-z _-]*[ _-](?:[a-z]|\d+[a-z]?)|[a-z]{2,}-?\d+[a-z]?)', ref):
        return None
    if re.search(r'\b(?:detail|section|view|plan|standard|typical|typ|type|case|page|crop|region|schedule)\b', ref.replace('_',' ')):
        return None
    if re.fullmatch(r'[bd]-?\d+[a-z]?', ref):
        return None
    return ref


def _table_holder(struct):
    return bool(struct.get('_schedule_evidence_container')) or (
        str(struct.get('structure_label') or '').strip().lower() in {'bar schedule','schedule','barlist','bar list'}
        and all(c.get('source_kind') in {'pdfplumber_schedule','vision_crop_schedule'}
                for c in struct.get('rebar_callouts', [])))


def reconcile_rows(data, incoming, page_number, status=None):
    """Physical association requires explicit instance reference AND mark.
    Unassigned table observations reconcile only within a unique table scope.

    Vector fields win over crop vision. Equal-source disagreement is flagged,
    not resolved by arrival order. Unassigned rows live in a review container.
    """
    status = status if status is not None else ScheduleStatus()
    structures = data.setdefault('structures', [])
    added = 0
    repeats = Counter((_physical_ref(r.get('structure_ref')), r.get('_schedule_table'), _mark(r)) for r in incoming)
    for original in incoming:
        row = copy.deepcopy(original)
        mark = _mark(row)
        all_rows = [c for s in structures for c in s.get('rebar_callouts', [])]
        pairs = [(s,c) for s in structures for c in s.get('rebar_callouts', []) if mark and _mark(c)==mark]
        physical = _physical_ref(row.get('structure_ref'))
        scope = row.get('_schedule_table')
        repeated = not physical and repeats[(physical, scope, mark)] > 1
        if physical:
            same_mark = [c for s,c in pairs if _physical_ref(s.get('structure_ref'))==physical
                         and (not row.get('structure_label') or
                              str(row['structure_label']).strip().lower()==str(s.get('structure_label') or '').strip().lower())]
        elif row.get('structure_ref'):
            same_mark = []  # A supplied but untrusted identity cannot be replaced by a mark.
        else:
            # A table index is evidence scope, never physical instance identity.
            same_mark = [c for s,c in pairs if _table_holder(s) and not c.get('structure_ref')
                         and (scope is None or c.get('_schedule_table')==scope)]
        known_tables = {c.get('_schedule_table') for s in structures for c in s.get('rebar_callouts', [])
                        if c.get('_schedule_table') is not None}
        if repeated or (not physical and scope is None and len(known_tables)>1):
            same_mark = []
        # Repeated marks in tables or physical structures stay ambiguous.
        if len(same_mark)==1:
            target = same_mark[0]
            vector = row.get('source_kind')=='pdfplumber_schedule'
            target_vector = target.get('source_kind')=='pdfplumber_schedule'
            target.setdefault('source_evidence', []).append(_evidence(row))
            for key in ('bar_size','quantity','dim_b','cut_length_final','dim_a','dim_g','bend_type'):
                new, old = row.get(key), target.get(key)
                if new is None or new=='': continue
                new_vector = vector or key in row.get('_schedule_vector_fields', [])
                old_vector = target_vector or key in target.get('_schedule_vector_fields', [])
                if old is not None and old!='' and old != new:
                    chosen = new if new_vector and not old_vector else old
                    target.setdefault('conflicts', []).append(dict(field=key,existing_value=str(old),
                        candidate_value=str(new),chosen_value=str(chosen),
                        chosen_source='pdfplumber_schedule' if new_vector or old_vector else target.get('source_kind'),
                        reason='schedule_evidence_conflict'))
                    _review(target,'schedule_evidence_conflict'); status.conflicts += 1
                if old is None or old=='' or (new_vector and not old_vector):
                    target[key] = new
            if vector and not target_vector:
                target['source_kind']='pdfplumber_schedule'
                target['resolved_from_source']='pdfplumber_schedule'
            if scope is not None: target['_schedule_table']=scope
            status.matched += 1
            continue
        # Similar sizes/counts identify ambiguity, never an association.
        similar = [c for c in all_rows if tables._make_mark_key(c.get('bar_size'),c.get('quantity')) ==
                   tables._make_mark_key(row.get('bar_size'),row.get('quantity'))]
        if repeated or pairs or similar:
            _review(row,'schedule_association_ambiguous')
            status.ambiguous += 1
        else:
            _review(row,'schedule_association_unresolved')
            status.unresolved_associations += 1
        # A dedicated schedule container is evidence, not a physical instance ID.
        holder = next((s for s in structures if s.get('_schedule_evidence_container')), None)
        if holder is None:
            holder = dict(structure_ref=f'SCHEDULE_P{page_number}',structure_label='Bar Schedule (unassigned evidence)',
                          dimensions={},rebar_callouts=[],_schedule_evidence_container=True)
            structures.append(holder)
        row.setdefault('source_evidence', []).append(_evidence(row))
        holder['rebar_callouts'].append(row)
        status.preserved += 1; added += 1
    return added


def enrich_with_status(data, raw_tables, page_number):
    status = inspect_tables(raw_tables)
    rows = []
    for item in status.rows:
        # Preserve valid single-row vector fields even when another cell is
        # missing. Collapsed multiline rows have no defensible row alignment.
        if item['parsed'] and not any(m.startswith('multiline_') for m in item['missing']):
            row = dict(item['parsed'], _schedule_table=item['table'], _schedule_row=item['row'])
            if not item['complete']:
                _review(row, 'schedule_parse_incomplete')
            rows.append(row)
    n = reconcile_rows(data, rows, page_number, status)
    data['_schedule_status'] = status.diagnostic()
    return status, n + status.matched


def protect_partial_fields(data, recovered):
    """A failed size cell must not erase an independently valid vector quantity.

    Only a unique row mark in a single known table can link these observations.
    This does not assign either observation to a physical structure.
    """
    diag = data.get('_schedule_status', {})
    rows = diag.get('rows', [])
    if len({r['table'] for r in rows}) != 1:
        return
    counts = Counter(_mark(r) for r in recovered)
    for row in recovered:
        mark = _mark(row)
        matches = [r for r in rows if r.get('trusted_fields', {}).get('bar_mark') == mark]
        if not mark or counts[mark] != 1 or len(matches) != 1 or matches[0]['parsed']:
            continue
        observation = matches[0]
        row['_schedule_table'] = observation['table']
        row['_schedule_vector_fields'] = list(observation['trusted_fields'])
        for key,value in observation['trusted_fields'].items():
            old = row.get(key)
            if old is not None and old != value:
                row.setdefault('conflicts', []).append(dict(field=key, existing_value=str(value),
                    candidate_value=str(old), chosen_value=str(value),chosen_source='pdfplumber_schedule',
                    reason='schedule_partial_vector_conflict'))
                _review(row,'schedule_partial_vector_conflict')
                diag['conflicts'] = diag.get('conflicts',0)+1
            row[key] = value
        row.setdefault('source_evidence', []).append(dict(source_kind='pdfplumber_schedule',source_name=None,
            text=' | '.join(str(c or '') for c in observation['raw']),bbox_xywh=None,chosen=True))


def recover_schedule(data, page_map, page_img, page_words, pdf_path, page_number, extractor, recover):
    frame = image_frame(page_img)
    local_words = words_in_frame(page_words, frame)
    status = ScheduleStatus()
    # Vector table API returns full-page rows without table boxes. Never inject
    # those into an outer crop whose local physical scope is not established.
    is_page = frame.space == 'PAGE_RASTER_PIXELS'
    if pdf_path and is_page:
        try:
            status, _ = enrich_with_status(data, tables.extract_tables_from_page_pdfplumber(pdf_path,page_number),page_number)
        except Exception as exc:
            status.failed.append(str(exc)); status.vector_state='failed'
    elif pdf_path:
        status.failed.append('vector_table_scope_unavailable_for_crop')
    kind = str((page_map or {}).get('page_type') or '').lower()
    if 'schedule' in kind or 'barlist' in kind:
        status.evidence.append('model_schedule_label')
    if word_header_evidence(local_words):
        status.evidence.append('local_mark_qty_size_header')
    # Association ambiguity cannot be resolved by this schedule-only prompt.
    # Only unread/unknown table scope justifies another model attempt.
    if status.evidence and not status.complete and extractor:
        status.recovery_state = 'pending'
        data['_schedule_status'] = status.diagnostic()
        try:
            data = recover(data,page_img,page_words,extractor,page_number)
        except Exception as exc:
            data['_schedule_status']['recovery_state']='failed'
            data['_schedule_status']['failed'].append(str(exc))
    else:
        status.recovery_state = 'not_needed' if status.complete else ('no_extractor' if status.evidence else 'not_eligible')
        data['_schedule_status'] = status.diagnostic()
    data['_schedule_status']['image_frame'] = frame.to_dict()
    if hasattr(extractor, '_write_debug_file'):
        import json, hashlib
        frame_key = hashlib.sha256(json.dumps(frame.to_dict(),sort_keys=True).encode()).hexdigest()[:12]
        extractor._write_debug_file(f'schedule/page_{page_number}_{frame_key}.json',
                                    json.dumps(data['_schedule_status'],indent=2))
    return data
