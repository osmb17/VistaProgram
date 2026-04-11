from __future__ import annotations
from dataclasses import dataclass
from typing import List, Dict, Any

@dataclass
class FallbackDecision:
    run_whole_page: bool
    reason: str
    trigger_keywords_found: List[str]

STRONG_KEYWORDS = {
    "REBAR","REINFORCING","REINFORCEMENT","REINF","R/F",
    "DEFORMED BAR","STEEL BAR",
    "#3","#4","#5","#6","#7","#8","#9","#10","#11",
    "FOOTING","FOUNDATION","COLUMN","WALL","SLAB","BEAM",
    "BAR SCHEDULE","BENDING SCHEDULE","ASTM A615","ASTM A706",
    "GRADE 60","GRADE 75","EPOXY COATED"
}

def _page_text(words: List[Dict[str,Any]]) -> str:
    return " ".join(str(w.get("text","")).upper() for w in words)

def decide(page_is_scanned: bool, words: List[Dict[str,Any]], regions_count:int, region_results)-> FallbackDecision:
    #keep keyword scan only for logging/audit
    text = _page_text(words)
    found = [kw for kw in STRONG_KEYWORDS if kw in text]

    #No regions found -> whole-page
    if regions_count == 0:
        return FallbackDecision(True, "no_regions", found)
    
    #Regions found but extracted 0 structures -> whole_page
    if regions_count > 0 and len(region_results) == 0:
        return FallbackDecision(True, "regions_but_zero_structures", found)
    
    #Scanned page and OCR weak -> whole_page
    if page_is_scanned and (not words or len(words)<50):
        return FallbackDecision(True, "scanned_weak_ocr", found)
    
    return FallbackDecision(False, "region_ok", found)