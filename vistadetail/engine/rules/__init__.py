"""
RULE_REGISTRY — maps rule function name strings to callables.

Add every new rule function here. The calculator looks up rules by name
so templates stay decoupled from imports.
"""

from vistadetail.engine.rules.inlet_wall_rules import (
    rule_corner_L_bars,
    rule_horizontal_bars_EF,
    rule_validate_max_spacing_ACI,
    rule_validate_min_cover,
    rule_vertical_bars_EF,
)
from vistadetail.engine.rules.footing_rules import (
    rule_bottom_transverse,
    rule_bottom_longitudinal,
    rule_dowels,
    rule_validate_footing_cover,
)
from vistadetail.engine.rules.headwall_rules import (
    rule_front_face_horiz,
    rule_front_face_vert,
    rule_back_face_horiz,
    rule_top_bars,
    rule_connection_dowels,
    rule_validate_headwall_cover,
)
from vistadetail.engine.rules.wing_wall_rules import (
    rule_wing_horiz,
    rule_wing_vert,
    rule_wing_corner,
    rule_validate_wing,
)
from vistadetail.engine.rules.box_culvert_rules import (
    rule_top_slab_top,
    rule_top_slab_bottom,
    rule_wall_vertical,
    rule_bottom_slab_top,
    rule_bottom_slab_bottom,
    rule_haunch_bars,
    rule_validate_box_culvert,
)
from vistadetail.engine.rules.retaining_wall_rules import (
    rule_stem_horiz,
    rule_stem_vert,
    rule_toe_bars,
    rule_heel_bars,
    rule_stem_dowels,
    rule_shear_key,
    rule_validate_retaining_wall,
)

RULE_REGISTRY: dict = {
    # Inlet Wall
    "rule_horizontal_bars_EF":       rule_horizontal_bars_EF,
    "rule_vertical_bars_EF":         rule_vertical_bars_EF,
    "rule_corner_L_bars":            rule_corner_L_bars,
    "rule_validate_min_cover":       rule_validate_min_cover,
    "rule_validate_max_spacing_ACI": rule_validate_max_spacing_ACI,
    # Spread Footing
    "rule_bottom_transverse":        rule_bottom_transverse,
    "rule_bottom_longitudinal":      rule_bottom_longitudinal,
    "rule_dowels":                   rule_dowels,
    "rule_validate_footing_cover":   rule_validate_footing_cover,
    # Headwall
    "rule_front_face_horiz":         rule_front_face_horiz,
    "rule_front_face_vert":          rule_front_face_vert,
    "rule_back_face_horiz":          rule_back_face_horiz,
    "rule_top_bars":                 rule_top_bars,
    "rule_connection_dowels":        rule_connection_dowels,
    "rule_validate_headwall_cover":  rule_validate_headwall_cover,
    # Wing Wall
    "rule_wing_horiz":               rule_wing_horiz,
    "rule_wing_vert":                rule_wing_vert,
    "rule_wing_corner":              rule_wing_corner,
    "rule_validate_wing":            rule_validate_wing,
    # Box Culvert
    "rule_top_slab_top":             rule_top_slab_top,
    "rule_top_slab_bottom":          rule_top_slab_bottom,
    "rule_wall_vertical":            rule_wall_vertical,
    "rule_bottom_slab_top":          rule_bottom_slab_top,
    "rule_bottom_slab_bottom":       rule_bottom_slab_bottom,
    "rule_haunch_bars":              rule_haunch_bars,
    "rule_validate_box_culvert":     rule_validate_box_culvert,
    # Retaining Wall
    "rule_stem_horiz":               rule_stem_horiz,
    "rule_stem_vert":                rule_stem_vert,
    "rule_toe_bars":                 rule_toe_bars,
    "rule_heel_bars":                rule_heel_bars,
    "rule_stem_dowels":              rule_stem_dowels,
    "rule_shear_key":                rule_shear_key,
    "rule_validate_retaining_wall":  rule_validate_retaining_wall,
}
