from __future__ import annotations
from typing import Optional, Literal, Tuple
from pydantic import BaseModel, Field, ConfigDict

# ── Step 1 element types ─────────────────────────────────────────────────────
# Expanded to cover all RC items an estimator/detailer would flag.
ElementType = Literal[
    # Foundations
    "footing","pile_cap","mat_foundation","grade_beam",
    # Walls
    "wall","retaining_wall","shear_wall","stem_wall",
    "headwall","wingwall","cutoff_wall","barrier_wall","parapet",
    # Frame
    "column","pier","pedestal",
    "beam","girder",
    # Slabs
    "slab","slab_on_grade","suspended_slab",
    "equipment_pad","concrete_pad",
    # Culverts / drainage
    "box_culvert","rcb","drainage_inlet","junction_box","manhole","vault",
    # Misc concrete
    "curb","stairs","concrete_base",
    # Generic fallbacks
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


# ── Milestone 2: Detail/callout linking schema ────────────────────────────────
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


# ── Milestone 3: Bar takeoff schema ──────────────────────────────────────────
class BarRecord(BaseModel):
    """
    Milestone 3: One bar mark entry in the barlist.

    Traceability chain:
      plan_view_ref → governing_detail_ref → section_ref → rebar_interpretation → barlist

    Bend chart type conventions (Vista Steel):
      bend_chart_type = "2" for ALL 90° bends (U-bar AND right-angle).
        - U-bar: dim_a + dim_b + dim_g (two legs)
        - Right-angle: dim_a + dim_b (one leg; dim_g=null)
      bend_chart_type = "0" for straight bars (no bends).

    Cut length fields:
      estimated_cut_length  = sum of leg dims before JIP deduction (dim_a + dim_b [+ dim_g])
      fabricator_cut_length = estimated_cut_length - jip_deduction (what the shop actually cuts)
      cut_length_raw / cut_length_final kept for backward compatibility.
    """
    model_config = ConfigDict(extra="forbid")

    job_id: str
    page_number: int
    structure_key: Optional[str] = None  # Link to parent structure if known

    # ── Structure context ────────────────────────────────────────────────────
    structure_ref: Optional[str] = None        # e.g., "1/S3", "Detail 1/S3"
    structure_label: Optional[str] = None      # e.g., "Concrete pad"
    structure_dimensions: Optional[str] = None # e.g., "8ft 6in x 4ft 1in"

    # ── Traceability: plan view → detail → section (Step 3/9) ───────────────
    plan_view_ref: Optional[str] = None        # Sheet/view where plan was read, e.g., "C-301 Plan"
    governing_detail_ref: Optional[str] = None # Governing detail callout, e.g., "1/S301"
    section_ref: Optional[str] = None          # Section/elevation ref, e.g., "SECTION A-A"
    source_details: Optional[str] = None       # Freeform list of all source refs used

    # ── Bar identity ─────────────────────────────────────────────────────────
    bar_mark: str                              # e.g., "400", "401", "A004", "mk 400"
    bar_size: Optional[str] = None            # e.g., "#4", "#5"
    description: Optional[str] = None         # Full bar description for barlist

    # ── Quantity / spacing ───────────────────────────────────────────────────
    quantity: Optional[str] = None            # Number of pieces (integer as string)
    spacing: Optional[str] = None             # e.g., "@12oc", "@12\" O.C."
    location: Optional[str] = None            # e.g., "top mat", "mat and footing", "walls"

    # ── Bend chart (Step 6) ──────────────────────────────────────────────────
    bar_shape: Optional[str] = None           # "straight", "u_bar", "right_angle"
    bend_type: Optional[str] = None           # Internal shape label (u_bar / right_angle / straight)
    bend_chart_type: Optional[str] = None     # "0","2","stirrup_per_90","truss" per bend chart
    dim_a: Optional[str] = None               # Main span / gut length
    dim_b: Optional[str] = None               # First leg / hook (both U-bar and right-angle)
    dim_c: Optional[str] = None               # Second leg for type 3/4 bars
    dim_g: Optional[str] = None               # Second leg for U-bar ONLY (null for right-angle)
    hook_left: Optional[str] = None           # e.g., "0-10", "2-0", "none"
    hook_right: Optional[str] = None          # e.g., "0-10", "2-0", "none"

    # ── Cut lengths (Step 7) ─────────────────────────────────────────────────
    # Estimated = geometric sum of legs before deductions
    estimated_cut_length: Optional[str] = None   # = cut_length_raw (primary name)
    # Fabricator = estimated minus JIP bend deduction
    fabricator_cut_length: Optional[str] = None  # = cut_length_final (primary name)
    jip_deduction: Optional[str] = None           # Bend deduction from chart (inches)

    # Backward-compat aliases (kept so existing export/scoring code doesn't break)
    length: Optional[str] = None               # Main bar leg A (bar gut length)
    cut_length: Optional[str] = None           # Legacy: same as fabricator_cut_length
    cut_length_raw: Optional[str] = None       # Alias for estimated_cut_length
    cut_length_final: Optional[str] = None     # Alias for fabricator_cut_length

    evidence_text: str                          # Short snippet proving this bar exists
    bbox_xywh: Optional[Tuple[int,int,int,int]] = None  # Bar location in page pixels

    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    needs_review: bool = False
    needs_review_reason: Optional[str] = None
