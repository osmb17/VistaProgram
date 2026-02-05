from __future__ import annotations
from pathlib import Path
from typing import List, Optional
import pandas as pd
import json
from .schema import StructureRecord, DetailLink

COLUMNS = [
  "JobID","SheetNumber","PageNumber","ElementType","ElementLabel","LocationRef",
  "EvidenceText","BBox","Confidence","NeedsReview","NeedsReviewReason","ExtractionSource","RegionID"
]

def export_all(records: List[StructureRecord], out_dir: Path, trial_tag: str = None, detail_links: Optional[List[DetailLink]] = None):
    out_dir.mkdir(parents=True, exist_ok=True)

    # Sort records for stable output ordering
    records = sorted(records, key=lambda r: (
        r.page_number,
        r.element_type or "",
        r.location_ref or "",
        r.element_label or "",
        r.evidence_text or ""
    ))

    rows=[]
    for r in records:
        rows.append({
            "JobID": r.job_id,
            "SheetNumber": r.sheet_number,
            "PageNumber": r.page_number,
            "ElementType": r.element_type,
            "ElementLabel": r.element_label,
            "LocationRef": r.location_ref,
            "EvidenceText": r.evidence_text,
            "BBox": None if r.bbox_xywh is None else ",".join(map(str, r.bbox_xywh)),
            "Confidence": r.confidence,
            "NeedsReview": r.needs_review,
            "NeedsReviewReason": r.needs_review_reason,
            "ExtractionSource": r.extraction_source,
            "RegionID": r.region_id
        })
    df = pd.DataFrame(rows, columns=COLUMNS)
    df.to_csv(out_dir/"structures.csv", index=False)
    df[df["NeedsReview"]==True].to_csv(out_dir/"review_queue.csv", index=False)

    # Write audit.json with optional trial_tag metadata
    audit_data = {
        "trial_tag": trial_tag,
        "total_records": len(records),
        "records": [r.model_dump() for r in records]
    }
    with open(out_dir/"audit.json","w") as f:
        json.dump(audit_data, f, indent=2)

    # Milestone 2: Export detail links if provided
    if detail_links:
        export_detail_links(detail_links, out_dir)


# Milestone 2: Detail links export
LINK_COLUMNS = [
    "JobID", "PageNumber", "StructureKey", "ElementType", "ElementLabel", "LocationRef",
    "DetailKind", "DetailRef", "DetailSheet", "EvidenceText", "BBox",
    "Confidence", "NeedsReview", "NeedsReviewReason"
]

def export_detail_links(links: List[DetailLink], out_dir: Path):
    """Export Milestone 2 detail/callout links to structure_links.csv"""
    # Sort for stable output
    links = sorted(links, key=lambda l: (
        l.page_number,
        l.structure_key,
        l.detail_kind,
        l.detail_ref
    ))

    rows = []
    for link in links:
        rows.append({
            "JobID": link.job_id,
            "PageNumber": link.page_number,
            "StructureKey": link.structure_key,
            "ElementType": link.element_type,
            "ElementLabel": link.element_label,
            "LocationRef": link.location_ref,
            "DetailKind": link.detail_kind,
            "DetailRef": link.detail_ref,
            "DetailSheet": link.detail_sheet,
            "EvidenceText": link.evidence_text,
            "BBox": None if link.bbox_xywh is None else ",".join(map(str, link.bbox_xywh)),
            "Confidence": link.confidence,
            "NeedsReview": link.needs_review,
            "NeedsReviewReason": link.needs_review_reason
        })

    df = pd.DataFrame(rows, columns=LINK_COLUMNS)
    df.to_csv(out_dir/"structure_links.csv", index=False)
