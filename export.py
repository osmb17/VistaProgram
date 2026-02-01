from __future__ import annotations
from pathlib import Path
from typing import List
import pandas as pd
import json
from .schema import StructureRecord

COLUMNS = [
  "JobID","SheetNumber","PageNumber","ElementType","ElementLabel","LocationRef",
  "EvidenceText","BBox","Confidence","NeedsReview","NeedsReviewReason","ExtractionSource","RegionID"
]

def export_all(records: List[StructureRecord], out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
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
    with open(out_dir/"audit.json","w") as f:
        json.dump([r.model_dump() for r in records], f, indent=2)
