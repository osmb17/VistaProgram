from __future__ import annotations
from typing import List, Tuple
from .schema import StructureRecord


def _norm_text(v: object) -> str:
    return str(v or "").strip().upper()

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

    at = _norm_text(a.element_type)
    bt = _norm_text(b.element_type)
    aloc = _norm_text(a.location_ref)
    bloc = _norm_text(b.location_ref)
    alabel = _norm_text(a.element_label)
    blabel = _norm_text(b.element_label)
    aev = _norm_text(a.evidence_text)
    bev = _norm_text(b.evidence_text)

    # Hard semantic conflicts: do not merge even if boxes overlap.
    if at and bt and at != bt:
        return False
    if aloc and bloc and aloc != bloc:
        return False
    if alabel and blabel and alabel != blabel:
        # Labels can differ between region/page passes, but if BOTH labels differ
        # and evidence also differs, treat them as distinct structures.
        if not (aev and bev and aev == bev):
            return False

    # If both have bboxes, use IoU plus semantic compatibility.
    if a.bbox_xywh and b.bbox_xywh:
        iou = _iou_xywh(a.bbox_xywh, b.bbox_xywh)
        if iou < iou_thr:
            return False

        positive_agreement = any([
            at and bt and at == bt,
            aloc and bloc and aloc == bloc,
            alabel and blabel and alabel == blabel,
            aev and bev and aev == bev,
        ])

        # If overlap is strong but semantics are entirely blank, only collapse
        # near-identical boxes. This avoids losing adjacent structures that happen
        # to overlap spatially on crowded details.
        if not positive_agreement:
            return iou >= 0.85

        return True

    # No bbox: use strict fingerprint to avoid collapsing distinct structures
    if aev and bev:
        return aev == bev
    if alabel and blabel:
        return alabel == blabel

    # If evidence/labels are missing, be conservative: do NOT treat as duplicate.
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
