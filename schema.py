from __future__ import annotations
from typing import Optional, Literal, Tuple
from pydantic import BaseModel, Field, ConfigDict

ElementType = Literal[
    "footing","pile_cap","mat_foundation","grade_beam",
    "wall","retaining_wall","shear_wall","stem_wall",
    "column","pier","pedestal",
    "slab","slab_on_grade","suspended_slab",
    "beam","girder",
    "general_rebar","unknown"
]

class StructureRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str
    sheet_number: Optional[str] = None
    page_number: int

    element_type: Optional[ElementType] = None
    element_label: Optional[str] = None
    location_ref: Optional[str] = None

    evidence_text: Optional[str] = None
    bbox_xywh: Optional[Tuple[int,int,int,int]] = None  # page pixel bbox

    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    needs_review: bool = False
    needs_review_reason: Optional[str] = None

    extraction_source: Literal["region","whole_page"] = "region"
    region_id: Optional[str] = None
