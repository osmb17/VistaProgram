"""
TEMPLATE_REGISTRY — maps display names to template instances.

Add new templates here.
"""

from vistadetail.engine.templates.inlet_9in_wall import TEMPLATE as INLET_9IN_WALL
from vistadetail.engine.templates.spread_footing import TEMPLATE as SPREAD_FOOTING
from vistadetail.engine.templates.headwall import TEMPLATE as HEADWALL
from vistadetail.engine.templates.wing_wall import TEMPLATE as WING_WALL
from vistadetail.engine.templates.box_culvert import TEMPLATE as BOX_CULVERT
from vistadetail.engine.templates.retaining_wall import TEMPLATE as RETAINING_WALL

TEMPLATE_REGISTRY: dict = {
    INLET_9IN_WALL.name:  INLET_9IN_WALL,
    SPREAD_FOOTING.name:  SPREAD_FOOTING,
    HEADWALL.name:        HEADWALL,
    WING_WALL.name:       WING_WALL,
    BOX_CULVERT.name:     BOX_CULVERT,
    RETAINING_WALL.name:  RETAINING_WALL,
}

TEMPLATE_NAMES: list[str] = list(TEMPLATE_REGISTRY.keys())
