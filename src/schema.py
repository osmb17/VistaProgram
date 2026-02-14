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


# Milestone 2: Detail/callout linking schema
DetailKind = Literal[
    "detail_bubble",   # Detail 3, Detail A, etc.
    "section_ref",     # Section B, Sect. A, etc.
    "note_ref",        # Note 7, See Note 3, etc.
    "sheet_ref",       # 3/S-501, 2/A-3, etc.
    "bar_mark_ref",    # A004, A401 (when near structure, not BBS)
    "unknown"
]

class DetailLink(BaseModel):
    """
    Milestone 2: Links a structure to detail callouts, notes, sections, etc.
    One link record per reference found near a structure.
    """
    model_config = ConfigDict(extra="forbid")

    job_id: str
    page_number: int
    structure_key: str  # Unique key like "page_1:struct_0" or region_id

    # Copy from parent structure for context
    element_type: Optional[str] = None
    element_label: Optional[str] = None
    location_ref: Optional[str] = None

    # Link-specific fields
    detail_kind: DetailKind
    detail_ref: str  # The detected reference text (e.g., "Detail 3", "A004")
    detail_sheet: Optional[str] = None  # Sheet number if extracted (e.g., "S-501")
    evidence_text: str  # Short snippet proving the ref exists
    bbox_xywh: Optional[Tuple[int,int,int,int]] = None  # Ref location in page pixels

    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    needs_review: bool = False
    needs_review_reason: Optional[str] = None


# Milestone 3: Bar takeoff schema
class BarRecord(BaseModel):
    """
    Milestone 3: Represents a single rebar item extracted from a bar schedule or drawing.
    Each record represents one bar mark with its quantity, length, and location.
    """
    model_config = ConfigDict(extra="forbid")

    job_id: str
    page_number: int
    structure_key: Optional[str] = None  # Link to parent structure if known

    # Structure context (copied from parent structure)
    structure_ref: Optional[str] = None  # e.g., "1/S3", "Detail 1/S3"
    structure_label: Optional[str] = None  # e.g., "Concrete pad"
    structure_dimensions: Optional[str] = None  # e.g., "8ft 6in x 4ft 1in"

    # Bar-specific fields
    bar_mark: str  # e.g., "400", "401", "A004", "mk 400"
    bar_size: Optional[str] = None  # e.g., "#4", "#5", "6mm"
    quantity: Optional[str] = None  # e.g., "8-0", "3-7" (can be pieces or length)
    length: Optional[str] = None  # e.g., "0-10", "2-0" (feet-inches or metric)
    spacing: Optional[str] = None  # e.g., "@12oc", "@12\" O.C.", "@300mm"
    hook_left: Optional[str] = None  # e.g., "0-10", "2-0", "none"
    hook_right: Optional[str] = None  # e.g., "0-10", "2-0", "none"
    location: Optional[str] = None  # e.g., "mat and footing", "top mat", "walls"
    description: Optional[str] = None  # Full bar description

    evidence_text: str  # Short snippet proving this bar exists
    bbox_xywh: Optional[Tuple[int,int,int,int]] = None  # Bar location in page pixels

    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    needs_review: bool = False
    needs_review_reason: Optional[str] = None
