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
    if a.page_number != b.page_number:
        return False
    if a.element_type and b.element_type and a.element_type != b.element_type:
        if a.element_type not in ("unknown","general_rebar") and b.element_type not in ("unknown","general_rebar"):
            return False
    if a.bbox_xywh and b.bbox_xywh:
        return _iou_xywh(a.bbox_xywh, b.bbox_xywh) >= iou_thr
    if a.element_label and b.element_label and a.element_label.upper() == b.element_label.upper():
        return True
    if a.location_ref and b.location_ref and a.location_ref.upper() == b.location_ref.upper() and (a.element_type == b.element_type):
        return True
    return False

def merge_region_and_page(region_records: List[StructureRecord], page_records: List[StructureRecord]) -> List[StructureRecord]:
    merged = list(region_records)
    for pr in page_records:
        if any(is_dup(pr, rr) for rr in merged):
            continue
        merged.append(pr)
    final=[]
    for r in merged:
        if any(is_dup(r, f) for f in final):
            continue
        final.append(r)
    return final
