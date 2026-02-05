from __future__ import annotations
from typing import List, Tuple
from .schema import StructureRecord

def _iou_xywh(a: Tuple[int,int,int,int], b: Tuple[int,int,int,int]) -> float:
    ax,ay,aw,ah = a
    bx,by,bw,bh = b
    ax0,ay0,ax1,ay1 = ax,ay,ax+aw,ay+ah
    bx0,by0,bx1,by1 = bx,by,bx+bw,by+bh
    ix0,iy0 = max(ax0,bx0), max(ay0,by0)
    ix1,iy1 = min(ax1,bx1), min(ay1,by1)
    if ix1<=ix0 or iy1<=iy0:
        return 0.0
    inter = (ix1-ix0)*(iy1-iy0)
    area_a = aw*ah
    area_b = bw*bh
    return inter / float(area_a + area_b - inter)

def is_dup(a: StructureRecord, b: StructureRecord, iou_thr: float = 0.5) -> bool:
    """
    Conservative deduplication for Milestone 1:
    - If both have bboxes: use IoU (spatial overlap)
    - If no bbox: require matching element_type + location_ref + evidence_text
    - Better to keep duplicates than lose distinct structures
    """
    if a.page_number != b.page_number:
        return False

    # If both have bboxes, use IoU (most reliable)
    if a.bbox_xywh and b.bbox_xywh:
        return _iou_xywh(a.bbox_xywh, b.bbox_xywh) >= iou_thr

    # No bbox: use strict fingerprint to avoid collapsing distinct structures
    at = (a.element_type or "").strip().lower()
    bt = (b.element_type or "").strip().lower()
    if at != bt:
        return False

    aloc = (a.location_ref or "").strip().upper()
    bloc = (b.location_ref or "").strip().upper()
    if aloc and bloc and aloc != bloc:
        return False

    aev = (a.evidence_text or "").strip().upper()
    bev = (b.evidence_text or "").strip().upper()

    # If both have evidence, require exact match to call it a duplicate
    if aev and bev:
        return aev == bev

    # If evidence missing, be conservative: do NOT treat as duplicate
    return False

def merge_region_and_page(region_records: List[StructureRecord], page_records: List[StructureRecord]) -> List[StructureRecord]:
    """
    Merge region-based and whole-page records, deduplicating conservatively.
    Preference: keep region records when duplicates exist.
    """
    # Handle empty cases explicitly
    if not region_records:
        return list(page_records)
    if not page_records:
        return list(region_records)

    # Start with all region records (they have priority)
    merged = list(region_records)

    # Add page records that don't duplicate region records
    for pr in page_records:
        if any(is_dup(pr, rr) for rr in merged):
            continue
        merged.append(pr)

    # Final deduplication pass (in case region records had internal duplicates)
    final = []
    for r in merged:
        if any(is_dup(r, f) for f in final):
            continue
        final.append(r)
    return final
