from __future__ import annotations
from dataclasses import dataclass
from typing import List, Dict, Any, Tuple
import math
from .keywords import token_is_keyword, normalize_token

@dataclass
class Region:
    region_id: str
    page_number: int
    bbox_xywh: Tuple[int,int,int,int]
    triggers: List[str]

def _expand_xyxy(x0,y0,x1,y1, ex, ey, W, H):
    nx0 = max(0, int(math.floor(x0 - ex)))
    ny0 = max(0, int(math.floor(y0 - ey)))
    nx1 = min(W-1, int(math.ceil(x1 + ex)))
    ny1 = min(H-1, int(math.ceil(y1 + ey)))
    return nx0,ny0,nx1,ny1

def _iou(a,b):
    ax0,ay0,ax1,ay1 = a
    bx0,by0,bx1,by1 = b
    ix0,iy0 = max(ax0,bx0), max(ay0,by0)
    ix1,iy1 = min(ax1,bx1), min(ay1,by1)
    if ix1<=ix0 or iy1<=iy0:
        return 0.0
    inter = (ix1-ix0)*(iy1-iy0)
    area_a = (ax1-ax0)*(ay1-ay0)
    area_b = (bx1-bx0)*(by1-by0)
    return inter / float(area_a + area_b - inter)

def propose_regions(words: List[Dict[str,Any]], W:int, H:int, page_number:int,
                    x_scale: float = 10.0, y_scale: float = 4.0,
                    merge_iou: float = 0.25) -> List[Region]:
    hits=[]
    for w in words:
        t = w.get("text","")
        if not t:
            continue
        if token_is_keyword(t):
            x0,y0,x1,y1 = w["bbox"]
            h = max(1.0, float(y1-y0))
            bb = _expand_xyxy(x0,y0,x1,y1, x_scale*h, y_scale*h, W, H)
            hits.append((bb, normalize_token(t)))

    merged=[]
    for bb,trig in hits:
        placed=False
        for m in merged:
            if _iou(bb, m["bb"]) >= merge_iou:
                ax0,ay0,ax1,ay1 = m["bb"]
                bx0,by0,bx1,by1 = bb
                m["bb"] = (min(ax0,bx0), min(ay0,by0), max(ax1,bx1), max(ay1,by1))
                m["trigs"].add(trig)
                placed=True
                break
        if not placed:
            merged.append({"bb":bb, "trigs":{trig}})

    out=[]
    for idx,m in enumerate(merged):
        x0,y0,x1,y1 = m["bb"]
        out.append(Region(
            region_id=f"page_{page_number}_region_{idx+1}",
            page_number=page_number,
            bbox_xywh=(x0,y0,x1-x0,y1-y0),
            triggers=sorted(m["trigs"])
        ))
    return out
