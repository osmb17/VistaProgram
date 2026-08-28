from __future__ import annotations
from typing import Optional, Literal, Tuple, List
from pydantic import BaseModel, Field, ConfigDict, field_validator

# ── Step 1 element types ─────────────────────────────────────────────────────
# Expanded to cover all RC items an estimator/detailer would flag.
ElementType = Literal[
    # Foundations
    "footing","pile_cap","mat_foundation","grade_beam",
    # Walls
    "wall","retaining_wall","shear_wall","stem_wall",
    "headwall","wingwall","cutoff_wall","barrier_wall","parapet",
    # Frame
    "column","pier","pedestal","drilled_pier_cage",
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


EvidenceSourceKind = Literal[
    "primary_extraction",
    "legend_row_recovery",
    "upstream_structure",
    "legend_crop_vision",
    "full_page_vision",
    "expected_barlist",
    "manual_strategy",
    "unknown",
]

ConflictField = Literal[
    "quantity",
    "spacing",
    "bar_marks",
    "dim_b",
    "cut_length_raw",
    "cut_length_final",
    "unknown",
]


class SourceEvidence(BaseModel):
    """
    One raw evidence snippet contributing to a resolved callout or bar row.
    """
    model_config = ConfigDict(extra="forbid")

    source_kind: EvidenceSourceKind = "unknown"
    source_name: Optional[str] = None
    text: Optional[str] = None
    bbox_xywh: Optional[Tuple[int, int, int, int]] = None
    chosen: bool = False


class FieldConflict(BaseModel):
    """
    One explicit disagreement preserved instead of silently overwritten.
    """
    model_config = ConfigDict(extra="forbid")

    field: ConflictField = "unknown"
    existing_value: Optional[str] = None
    candidate_value: Optional[str] = None
    chosen_value: Optional[str] = None
    chosen_source: Optional[str] = None
    reason: Optional[str] = None


# ── Bar shape routing key ────────────────────────────────────────────────────
# The eight canonical shape_type values already documented on BarRecord and
# emitted by the extraction prompt (see prompts_bar_takeoff_archetypes.py).
# Seven of them route directly to a cut-length calculator branch via
# rebar_calculator._SHAPE_TO_BEND_CHART; "unknown" is the explicit
# I-could-not-tell value that falls through to legacy keyword inference.
ShapeType = Literal[
    "straight",
    "l_bar",
    "bent_type_2",
    "bent_type_11",
    "bent_type_27",
    "circular_hoop",
    "rectangular_hoop",
    "unknown",
]

# Legacy in-repo aliases -> canonical value.
#
# These are NOT new values: they are the shape_type strings the parametric
# standard-plan solvers and older prompt examples already emit today
# (caltrans_headwall.py, caltrans_d89b_headwall.py, prompts_bar_takeoff_*).
# They are folded onto their canonical equivalents so that tightening the
# type does not reject rows the pipeline legitimately produces.
#
# Note this mapping runs at BarRecord construction, which is strictly
# DOWNSTREAM of generate_full_barlist(); the calculator never sees it and its
# routing is unaffected.
_SHAPE_TYPE_ALIASES: dict[str, str] = {
    "c_bar":     "bent_type_11",   # C-bar / J-bar, type 11
    "j_bar":     "bent_type_11",
    "u_bar":     "bent_type_2",    # U-bar / spreader, type 2
    "s_standee": "bent_type_27",   # standee, type 27
    "standee":   "bent_type_27",
}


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

    # ── Shape classification (first-class calculator routing key) ────────────
    # shape_type drives the cut-length calculator branch BEFORE any keyword
    # fallback.  The extraction prompt instructs the model to emit this field
    # directly from the drawing rather than relying on the calculator to infer
    # it from notes/location text.
    #
    # Canonical values → calculator branch:
    #   "straight"         → straight_bar_length()
    #   "l_bar"            → straight + one 90° hook deduction
    #   "bent_type_2"      → U-bar/spreader: 2×leg + web + 2× type-2 deductions
    #   "bent_type_11"     → C-bar (J-bar): O + C + B − type-11 deductions
    #   "bent_type_27"     → Standee: D+B+F+C+E − 4× bend deductions
    #   "circular_hoop"    → π × OD + lap_in
    #   "rectangular_hoop" → 2(A+B) + lap_in − 4× stirrup_per_90 deductions
    #   None / "unknown"   → legacy keyword inference (existing path)
    shape_type: Optional[ShapeType] = None   # First-class shape routing key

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

    # ── Hoop-specific geometry ────────────────────────────────────────────────
    # Required when shape_type == "circular_hoop" or "rectangular_hoop".
    # Explicit numeric fields so the calculator never re-parses from free text.
    hoop_od_in: Optional[float] = None        # Outer diameter in inches (circular hoops only)
    lap_length_in: Optional[float] = None     # Lap/splice addition in inches (all closed hoops)

    # ── Source traceability / deduplication ──────────────────────────────────
    # family_source lets the dedup step drop table-derived entries when an
    # authoritative section callout for the same family already exists.
    #
    # Values (in decreasing authority order):
    #   "section_callout"  — explicit counted callout on the section figure
    #   "legend_row"       — recovered from a keyed legend row
    #   "table_family"     — spacing/size derived from the parametric table only
    #   "computed"         — geometrically derived with no direct callout
    family_source: Optional[str] = None       # Source authority for dedup logic
    table_family: Optional[str] = None        # Table family letter if applicable ("c", "d", …)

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
    resolved_from_source: Optional[EvidenceSourceKind] = None
    source_evidence_count: int = 0
    conflict_count: int = 0
    conflict_summary: Optional[str] = None
    source_evidence_json: Optional[str] = None
    field_conflicts_json: Optional[str] = None

    @field_validator("shape_type", mode="before")
    @classmethod
    def _canonicalize_shape_type(cls, v: object) -> object:
        """
        Normalize shape_type before Literal validation.

        Accepts the casing/whitespace variants and the legacy in-repo aliases
        (see _SHAPE_TYPE_ALIASES) that the parametric solvers already emit,
        and treats blank/whitespace-only as "not stated" (None) exactly as
        before. Anything else — a typo like "circluar_hoop" — now raises a
        ValidationError instead of silently falling through to legacy
        keyword inference.
        """
        if v is None:
            return None
        if not isinstance(v, str):
            return v  # let pydantic report the type error
        key = v.strip().lower()
        if not key:
            return None
        return _SHAPE_TYPE_ALIASES.get(key, key)
