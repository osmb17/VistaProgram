"""Reinforcement Topology Layer (RTL) — generic, additive, pipeline-independent.

Nothing in the production pipeline imports this package, and this package
imports nothing from the production pipeline. See model.py for design rules.
"""

from .model import (  # noqa: F401
    SCHEMA_VERSION, Bend, Evidence, EvidenceKind, Face, Family, Kink, OpenQuestion,
    PackageStage, PathSegment, Piece, Region, RegionPath, Structure, TopologyError,
    ViewRef, ft_in_to_inches, provenance,
)
from .derive import (  # noqa: F401
    ConsistencyFinding, SlotMapping, TopologySlot, check_bend_angle_vs_kink,
    derive_kink_slots, implied_bend_angle_deg, map_pieces_to_slots, render_tree, trace,
)
