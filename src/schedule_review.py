"""Review-only schedule evidence transport; never creates fabrication bar rows."""
import copy
import csv
import json
from pathlib import Path

from .coordinate_frames import image_frame
from .rebar_calculator import parse_dimension

_SOURCES = {'pdfplumber_schedule', 'vision_crop_schedule'}


def _missing_structure_dimensions(dimensions):
    try:
        return all(parse_dimension(dimensions.get(k) or '0-0') <= 0 for k in ('length', 'width'))
    except (TypeError, ValueError):
        return True  # preserve unknown evidence for review; never infer dimensions


def capture_schedule_review(data, sink, *, job_id, page_number, page_image, image_path):
    """Snapshot unresolved evidence before engineering/conversion can omit it.

    IDs identify observations within this run, not physical structures. No
    deduplication, association, trust promotion or calculator-policy changes.
    """
    if sink is None:
        return
    status = data.get('_schedule_status') or {}
    entries = []
    for row in status.get('rows', []):
        if not row.get('complete'):
            entries.append({'kind': 'unresolved_table_row', 'row': row})
    for structure in data.get('structures', []):
        dimensions = structure.get('dimensions') or {}
        for callout in structure.get('rebar_callouts', []):
            schedule_source = callout.get('source_kind') in _SOURCES or any(
                e.get('source_kind') in _SOURCES for e in callout.get('source_evidence', [])
            )
            if not schedule_source:
                continue
            missing_dims = _missing_structure_dimensions(dimensions)
            if structure.get('_schedule_evidence_container') or callout.get('needs_review') or missing_dims:
                entries.append({
                    'kind': 'schedule_observation',
                    'structure_ref': structure.get('structure_ref'),
                    'structure_label': structure.get('structure_label'),
                    'structure_dimensions': dimensions,
                    'missing_structure_dimensions': missing_dims,
                    'callout': callout,
                })
    if not entries and status.get('evidence') and not status.get('complete'):
        entries.append({'kind': 'unresolved_schedule_scope'})
    if not entries:
        return
    sink.append(copy.deepcopy({
        'review_id': f'schedule-review-{len(sink)+1:06d}',
        'record_type': 'schedule_review_evidence',
        'job_id': job_id, 'page_number': page_number,
        'source_image': str(image_path), 'frame': image_frame(page_image).to_dict(),
        'eligible_for_fabrication': False,
        'reason': 'Review evidence only; no fabrication row or physical association is implied.',
        'schedule_status': status, 'entries': entries,
    }))


def export_schedule_review(records, out_dir):
    """Separate evidence CSV, without barlist quantities, totals or trust scores."""
    columns = ['ReviewID', 'JobID', 'PageNumber', 'SourceImage', 'FrameID',
               'EligibleForFabrication', 'Kind', 'EvidenceJSON']
    path = Path(out_dir) / 'schedule_review_evidence.csv'
    with path.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for record in records:
            for i, entry in enumerate(record['entries']):
                writer.writerow(dict(ReviewID=f"{record['review_id']}:{i}", JobID=record['job_id'],
                    PageNumber=record['page_number'], SourceImage=record['source_image'],
                    FrameID=record['frame']['frame_id'], EligibleForFabrication=False,
                    Kind=entry['kind'], EvidenceJSON=json.dumps(entry, ensure_ascii=False)))
