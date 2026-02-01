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

def decide(page_is_scanned: bool, words: List[Dict[str,Any]], regions_count: int, region_results) -> FallbackDecision:
    text = _page_text(words)
    found = [kw for kw in STRONG_KEYWORDS if kw in text]

    if regions_count == 0 and len(found) > 0:
        return FallbackDecision(True, "No regions proposed but rebar keywords detected", found)

    if regions_count > 0 and len(region_results) == 0:
        return FallbackDecision(True, "Regions proposed but no structures extracted", found)

    if region_results:
        avg_conf = sum(r.confidence for r in region_results) / len(region_results)
        if avg_conf < 0.5:
            return FallbackDecision(True, f"Low average confidence ({avg_conf:.2f})", found)

    if page_is_scanned and len(found) > 5 and len(region_results) < 3:
        return FallbackDecision(True, "Scanned page with many keywords but sparse extraction", found)

    return FallbackDecision(False, "Region extraction appears complete", found)
