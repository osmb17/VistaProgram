"""
Archetype parameter schemas — the contract between perception and solver.

Each archetype gets ONE JSON schema describing the small set of values the
extraction layer must read off the drawings. The deterministic template
(vistadetail engine) consumes these parameters and computes the full barlist
— including shop-standard bars that are never drawn.

Design rules (see docs/ARCHITECTURE_TAKEOFF.md §3.1):

- Values are VERBATIM strings from the drawing ("13'-2\"",
  "#8 @ 10\" O.C. EACH SIDE, VERTICAL"). Normalization to inches is a
  deterministic downstream step; keeping the verbatim text makes every
  extracted value auditable against the sheet.
- Every reinforcement callout carries `verbatim` and `evidence_view` (the
  section/plan it was read from) so a reviewer can verify it in seconds and
  so cross-view CONFLICTS (e.g. #6 vs #8 wall horizontals in two different
  sections) are representable: extraction lists BOTH; the conflict gate
  flags them; nothing is silently picked.
- `additionalProperties: false` everywhere; no numeric range constraints
  (structured-outputs compatible).
- Missing means missing. The extractor must not fill defaults; absent
  required data flags review.

These schemas are used two ways:
  1. as `output_config.format` / tool schemas for the extraction call
  2. as the validated input shape for archetype solvers / templates
"""

from __future__ import annotations

from typing import Any, Dict, List

SCHEMA_VERSION = 1

# ── shared fragments ───────────────────────────────────────────────────────

# One reinforcement callout as read off a view, verbatim.
REBAR_CALLOUT = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "bar_size": {
            "type": "string",
            "description": "Bar size token exactly as drawn, e.g. \"#8\"",
        },
        "spacing": {
            "type": "string",
            "description": "Spacing exactly as drawn, e.g. \"10\\\" O.C.\"; empty if none",
        },
        "distribution": {
            "type": "string",
            "description": "e.g. \"each face\", \"top & bottom each way\", \"each side\"; empty if none",
        },
        "verbatim": {
            "type": "string",
            "description": "The full callout text exactly as written on the drawing",
        },
        "evidence_view": {
            "type": "string",
            "description": "View it was read from, e.g. \"SECTION B-B\", \"CATCH BASIN PLAN\"",
        },
    },
    "required": ["bar_size", "verbatim", "evidence_view"],
}

# A dimension read off the drawing, verbatim (e.g. "13'-2\"", "1'-6\"", "10\"").
DIM = {
    "type": "string",
    "description": "Dimension verbatim from the drawing in ft-in or in notation",
}

# A dimension that may also carry who set it (dimension authority, src/dimension_authority.py).
# Plain strings stay valid; the object form adds the source and its authority.
AUTHORITY_LEVELS = ["DESIGN", "MARKUP", "APPROVED_REVISION", "UNKNOWN"]
_AUTH_OBJ_PROPS = {
    "verbatim": {"type": "string", "description": "the dimension exactly as written"},
    "authority": {"type": "string", "enum": AUTHORITY_LEVELS,
                  "description": "DESIGN = printed engineering dimension on the issued drawing; "
                                 "MARKUP = handwritten / added estimator annotation; "
                                 "APPROVED_REVISION = revision annotation that cites an approval reference; "
                                 "UNKNOWN = cannot tell"},
    "source_ref": {"type": "string", "description": "where it is: sheet / view / how it appears, "
                                                    "e.g. \"ELEVATION, red handwritten arrow\""},
    "approval_ref": {"type": "string", "description": "approval reference exactly as written "
                                                      "(revision number, RFI, date); empty if none"},
}
AUTH_DIM_OBJECT = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        **_AUTH_OBJ_PROPS,
        "candidates": {"type": "array", "description": "other, different values for the SAME dimension",
                       "items": {"type": "object", "additionalProperties": False,
                                 "properties": dict(_AUTH_OBJ_PROPS), "required": ["verbatim", "authority"]}},
    },
    "required": ["verbatim", "authority"],
}


def AUTH_DIM(description: str) -> Dict[str, Any]:
    """Dimension field: a verbatim string, or the object form carrying its authority."""
    return {"anyOf": [{**DIM, "description": description}, AUTH_DIM_OBJECT], "description": description}


PENETRATION = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "size": DIM,
        "member": {
            "type": "string",
            "enum": ["wall", "floor", "roof", "unknown"],
            "description": "Which concrete member the opening passes through",
        },
        "kind": {
            "type": "string",
            "description": "sleeve / pipe / conduit / opening — as labeled",
        },
        "verbatim": {"type": "string"},
        "evidence_view": {"type": "string"},
    },
    "required": ["size", "member", "verbatim"],
}


def _schema(name: str, description: str, properties: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {
        "$schema_version": SCHEMA_VERSION,
        "name": name,
        "description": description,
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": required,
    }


# ── rect_vault (catch basin / utility vault) ───────────────────────────────
# Modeled directly on the Yara Port Hueneme case (data/gold/yara/).

RECT_VAULT = _schema(
    "rect_vault",
    "Rectangular cast-in-place utility vault / catch basin: floor slab, four "
    "walls, optional roof slab, penetrations, optional sump. The solver "
    "computes mats, wall curtains, corner bars, penetration trim, and shop-"
    "standard extras (standees, spreaders) from these parameters.",
    {
        "structure_label": {"type": "string", "description": "e.g. \"CATCH BASIN\""},
        "outside_length": DIM,
        "outside_width": DIM,
        "wall_thickness": DIM,
        "floor_thickness": DIM,
        "roof_thickness": {**DIM, "description": DIM["description"] + "; empty if no roof slab"},
        "top_elevation": {**DIM, "description": "e.g. \"EL. 0'-1\\\"\"; empty if not given"},
        "bottom_elevation": {**DIM, "description": "e.g. \"EL. -4'-8\\\"\"; empty if not given"},
        "overall_height": {**DIM, "description": "overall structure height if dimensioned directly; empty otherwise"},
        "wall_vertical": {"type": "array", "items": REBAR_CALLOUT,
                          "description": "ALL wall-vertical callouts found (conflicts included)"},
        "wall_horizontal": {"type": "array", "items": REBAR_CALLOUT,
                            "description": "ALL wall-horizontal callouts found (conflicts included)"},
        "floor_mat": {"type": "array", "items": REBAR_CALLOUT},
        "roof_mat": {"type": "array", "items": REBAR_CALLOUT},
        "special_bars": {"type": "array", "items": REBAR_CALLOUT,
                         "description": "explicit one-off bars, e.g. \"#6 BAR @ 6'-0\\\" LONG IN TOP OF FLOOR SLAB AT SUMP CORNERS\""},
        "cover_notes": {"type": "array", "items": {"type": "string"},
                        "description": "verbatim cover callouts/notes, e.g. \"3\\\" CLR. (TYP.)\""},
        "penetrations": {"type": "array", "items": PENETRATION},
        "sump": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "present": {"type": "boolean"},
                "depth": DIM,
                "plan_size": {**DIM, "description": "sump plan dimensions if given"},
                "verbatim": {"type": "string"},
            },
            "required": ["present"],
        },
        "keyway_waterstop": {"type": "boolean",
                             "description": "true if keyway and/or waterstop called out at joints"},
        "epoxy_coated": {"type": "boolean",
                         "description": "true if bars are specified epoxy-coated"},
        "notes": {"type": "array", "items": {"type": "string"},
                  "description": "other takeoff-relevant notes verbatim (laps, hooks, submittal rules)"},
    },
    [
        "structure_label", "outside_length", "outside_width", "wall_thickness",
        "floor_thickness", "wall_vertical", "wall_horizontal", "floor_mat",
        "penetrations", "sump",
    ],
)


# ── drilled_shaft_cage ─────────────────────────────────────────────────────
# Mirrors vistadetail CageTemplate inputs, with verbatim evidence added.

DRILLED_SHAFT_CAGE = _schema(
    "drilled_shaft_cage",
    "Circular rebar cage for a drilled pier/caisson: vertical bars plus "
    "rings/hoops. The solver computes ring OD from hole diameter and cover, "
    "ring length from OD and lap, hoop count from spacing, and shop extras "
    "(e.g. rack brace).",
    {
        "structure_label": {"type": "string"},
        "cage_depth": AUTH_DIM("depth/height of cage or hole, e.g. \"5ft\""),
        "hole_diameter": AUTH_DIM("drilled hole diameter, e.g. \"3ft\""),
        "vertical_bars": {"type": "array", "items": REBAR_CALLOUT,
                          "description": "callouts like \"4 #5 Verts\""},
        "rings": {"type": "array", "items": REBAR_CALLOUT,
                  "description": "callouts like \"4 #5 Rings at 16in OC\""},
        "ring_od": {**DIM, "description": "ring outside diameter if stated, e.g. \"OD: 2ft-6in\""},
        "lap": {**DIM, "description": "ring lap if stated, e.g. \"Lap: 3ft\""},
        "top_clear": AUTH_DIM("clear distance from top of hole/pier (or the stated "
                      "reference level) down to the top of the cage, only if dimensioned, e.g. 2\" CLEAR; "
                      "leave empty if not shown"),
        "bottom_clear": AUTH_DIM("clear distance from bottom of hole up to the bottom of the "
                         "cage, only if dimensioned, e.g. 3\" MIN; leave empty if not shown"),
        "side_cover": AUTH_DIM("clear cover from the hole side to the rings/spiral, only if "
                       "dimensioned, e.g. 3\" CLR; leave empty if not shown"),
        "cover_notes": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "array", "items": {"type": "string"}},
    },
    ["cage_depth", "hole_diameter", "vertical_bars", "rings"],
)


# ── rectangular_cage ───────────────────────────────────────────────────────
# Mirrors vistadetail RectangularCageTemplate inputs (square/rect pier, column,
# pedestal cage), with verbatim evidence. The engine's T1/T2 tie chart is not a
# drawing label, so it is deliberately not asked for.

# One printed part of a member's height. A pedestal on a footing is often
# dimensioned in parts (top above grade; footing bottom below grade, directly
# or as footing top + thickness) and often as minimums. Each part is read as
# printed: what it measures, on which component, exact or minimum, and where.
# Nothing is summed here; a part that is not printed is left out.
HEIGHT_SEGMENT = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "verbatim": {"type": "string", "description": "the dimension exactly as printed, e.g. \"24\\\" Min.\""},
        "measures": {"type": "string",
                     "enum": ["pedestal_top_above_grade", "footing_bottom_below_grade", "footing_top_below_grade",
                              "footing_thickness", "overall_height", "other"],
                     "description": "what the dimension line spans"},
        "component": {"type": "string", "description": "the member it belongs to: pedestal / pier / footing / pad"},
        "qualifier": {"type": "string", "enum": ["exact", "min", "max", "unknown"],
                      "description": "min when printed MIN / MINIMUM, max when printed MAX, exact when a plain dimension"},
        "evidence_view": {"type": "string", "description": "the view or detail the dimension is printed in"},
    },
    "required": ["verbatim", "measures", "qualifier"],
}

RECTANGULAR_CAGE = _schema(
    "rectangular_cage",
    "Rectangular or square cage for a pier, column or pedestal: longitudinal "
    "bars plus closed ties/stirrups. The solver computes tie legs from the "
    "section and cover, tie count from spacing over the cage, and shop extras.",
    {
        "structure_label": {"type": "string"},
        "section_width": AUTH_DIM("section width, e.g. \"2'-6\\\"\""),
        "section_depth": AUTH_DIM("section depth, e.g. \"2'-6\\\"\""),
        "cage_length": AUTH_DIM("cage / pier length if dimensioned; leave empty if not shown"),
        "height_chain": {"type": "array", "items": HEIGHT_SEGMENT,
                         "description": "when no single cage / pier length is printed: every printed vertical "
                                        "dimension that locates the member's top and bottom, one entry each, "
                                        "verbatim, including every alternative route the drawing prints. "
                                        "Do not add them up. Leave empty when cage_length is printed."},
        "longitudinal_bars": {"type": "array", "items": REBAR_CALLOUT,
                              "description": "callouts like \"(12) #6 VERT\""},
        "ties": {"type": "array", "items": REBAR_CALLOUT,
                 "description": "tie/stirrup callouts, verbatim, e.g. \"#4 CLOSED STIRRUPS @ 12\\\" O.C.\""},
        "top_clear": AUTH_DIM("clear from top of pier to the ends of the longitudinal bars, only if dimensioned"),
        "bottom_clear": AUTH_DIM("clear from bottom of pier to the ends of the longitudinal bars, only if dimensioned"),
        "side_cover": AUTH_DIM("clear cover to the ties, only if dimensioned"),
        "tie_ear": AUTH_DIM("tie hook / ear length, only if dimensioned"),
        "cover_notes": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "array", "items": {"type": "string"}},
    },
    ["section_width", "section_depth", "longitudinal_bars", "ties"],
)


# ── equipment_pad ──────────────────────────────────────────────────────────

# One mat layer of a pad, as the section draws it (structured double mats,
# 2026-10-24). Every field is read, never inferred: "unknown" when the drawing
# does not say.
PAD_MAT_LAYER = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "layer": {"type": "string", "enum": ["top", "bottom", "single", "unknown"],
                  "description": "which mat this callout leader points to"},
        "direction": {"type": "string", "enum": ["each_way", "long_direction", "short_direction", "unknown"],
                      "description": "each_way for \"EW\" / \"each way\"; unknown if not stated"},
        "bar_size": {"type": "string", "description": "bar size exactly as drawn, e.g. \"#5\""},
        "spacing": {"type": "string", "description": "spacing exactly as drawn, e.g. \"12\"; empty if none"},
        "end_condition": {
            "type": "string",
            "enum": ["straight", "turned_both_ends", "turned_one_end", "unknown"],
            "description": "what the section DRAWS at the bar ends: turned (bent down or up) at "
                           "both pad faces, at one face, or straight; unknown if not drawn",
        },
        "turn_direction": {"type": "string", "enum": ["down", "up", "not_applicable", "unknown"],
                           "description": "down for a top mat bent down, up for a bottom mat bent up"},
        "end_leg": {**DIM, "description": "turned leg length only if dimensioned; empty otherwise"},
        "verbatim": {"type": "string", "description": "the callout text exactly as written"},
        "evidence_view": {"type": "string", "description": "view it was read from, e.g. \"SECTION A\""},
    },
    "required": ["layer", "direction", "bar_size", "end_condition", "verbatim", "evidence_view"],
}

# Clear cover as stated per face. Empty when that face's clear is not written.
PAD_CLEAR_COVER = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "top": {**DIM, "description": "clear cover to the top mat, e.g. \"2\\\"\"; empty if not stated"},
        "bottom": {**DIM, "description": "clear cover to the bottom mat; empty if not stated"},
        "sides": {**DIM, "description": "clear cover at the pad sides/ends (e.g. from \"3\\\" CLR TYP\"); "
                                        "empty if not stated"},
        "verbatim": {"type": "array", "items": {"type": "string"},
                     "description": "each clear-cover note exactly as written"},
    },
    "required": ["top", "bottom", "sides", "verbatim"],
}
# One dimension of a continuous dimension string drawn at the turned-down
# edge (2026-10-24). The bridge sums the string to the total edge depth only
# when it runs unbroken from the top of the pad to the bottom of the edge.
PAD_EDGE_DEPTH_SEGMENT = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "dimension": {**DIM, "description": "one dimension exactly as drawn, e.g. \"6\\\"\" or \"1'-6\\\" MIN\""},
        "from_ref": {"type": "string", "enum": ["top_of_pad", "grade", "slab_underside", "other", "unknown"],
                     "description": "the line this dimension starts at (upper end)"},
        "to_ref": {"type": "string", "enum": ["grade", "slab_underside", "bottom_of_edge", "other", "unknown"],
                   "description": "the line this dimension ends at (lower end)"},
    },
    "required": ["dimension", "from_ref", "to_ref"],
}

# Mirrors vistadetail EquipmentPadTemplate inputs, with verbatim evidence.

EQUIPMENT_PAD = _schema(
    "equipment_pad",
    "Rectangular concrete equipment/utility pad, single or double mat, "
    "optionally thickened edge/footing. Solver computes bar counts from "
    "spacing over plan dims and lengths from dims minus cover (plus hooks "
    "when the section shows bent mat bars).",
    {
        "structure_label": {"type": "string"},
        "pad_length": DIM,
        "pad_width": DIM,
        "pad_thickness": DIM,
        "mats": {"type": "array", "items": REBAR_CALLOUT,
                 "description": "mat callouts, e.g. \"#4 REINFORCING BAR @ 12\\\" O.C. EACH WAY\""},
        "edge_condition": {
            "type": "string",
            "enum": ["flat", "thickened_edge", "footing", "unknown"],
            "description": "what the section shows at the pad edge — drives straight vs hooked mat bars",
        },
        "footing_depth": {**DIM, "description": "thickened edge / footing depth if shown; empty otherwise"},
        "dowels": {"type": "array", "items": REBAR_CALLOUT,
                   "description": "vertical dowels/anchor-bar callouts that are REBAR (never anchor rods)"},
        "cover_notes": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "array", "items": {"type": "string"}},
        # ── Structured double-mat facts (2026-10-24, optional) ─────────────
        # Read as stated; any value the drawing does not state is "unknown" or
        # empty. The solver runs a switchboard pad only when every one of
        # these is explicit (src/parametric_dispatcher.switchboard_pad_gate).
        "mat_layers": {
            "type": "array", "items": PAD_MAT_LAYER,
            "description": "one entry per mat layer the section shows (top and bottom of a "
                           "double mat are two entries); empty if the layers cannot be told apart",
        },
        "clear_cover": PAD_CLEAR_COVER,
        "edge_depth_total": {
            **DIM,
            "description": "TOTAL concrete depth at the pad edge where the mat bars turn, only "
                           "when dimensioned as the full depth there; empty otherwise (a depth "
                           "below the slab is NOT the total depth)",
        },
        "edge_depth_chain": {
            "type": "array", "items": PAD_EDGE_DEPTH_SEGMENT,
            "description": "when the depth at the turned-down edge is drawn as a STRING of stacked "
                           "vertical dimensions (e.g. 6\" from the top of the pad to grade, then "
                           "1'-6\" MIN from grade to the bottom of the edge), each dimension of that one "
                           "string in order from the top down, with the lines it runs between; empty "
                           "if the edge depth is a single dimension or not drawn. Never mix in widths, "
                           "the slab thickness from another place, or covers",
        },
    },
    ["pad_length", "pad_width", "pad_thickness", "mats", "edge_condition"],
)


# ── registry ───────────────────────────────────────────────────────────────

ARCHETYPE_PARAM_SCHEMAS: Dict[str, Dict[str, Any]] = {
    "rect_vault": RECT_VAULT,
    "drilled_shaft_cage": DRILLED_SHAFT_CAGE,
    "rectangular_cage": RECTANGULAR_CAGE,
    "equipment_pad": EQUIPMENT_PAD,
}


def get_schema(archetype: str) -> Dict[str, Any]:
    """Return the parameter schema for an archetype (KeyError if unknown)."""
    return ARCHETYPE_PARAM_SCHEMAS[archetype]


def list_archetypes() -> List[str]:
    return sorted(ARCHETYPE_PARAM_SCHEMAS.keys())


def validate_schema_shape(schema: Dict[str, Any]) -> List[str]:
    """
    Lightweight structural lint used by tests: every schema must be a closed
    object whose required fields exist in properties, recursively.
    Returns a list of problems (empty = clean).
    """
    problems: List[str] = []

    def _walk(node: Any, path: str) -> None:
        if not isinstance(node, dict):
            return
        if node.get("type") == "object":
            if node.get("additionalProperties") is not False:
                problems.append(f"{path}: object without additionalProperties:false")
            props = node.get("properties", {})
            for req in node.get("required", []):
                if req not in props:
                    problems.append(f"{path}: required field '{req}' missing from properties")
            for name, child in props.items():
                _walk(child, f"{path}.{name}")
        if node.get("type") == "array":
            _walk(node.get("items", {}), f"{path}[]")

    _walk(schema, schema.get("name", "?"))
    return problems
