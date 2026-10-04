"""
Deterministic topology derivation over RTL records.

What lives here:
- Pure topology: which fabricated outcomes a family must produce, given the
  region's path and the faces it applies to (e.g. kinks × faces).
- Mapping of scheduled pieces onto those outcomes, with explicit reporting of
  gaps and collisions.
- Consistency checks that COMPARE sources and REPORT findings. They never
  modify data and never encode an engineering rule.
- Human-readable rendering and provenance tracing.

Nothing here derives bar lengths or leg dimensions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .model import Bend, Evidence, EvidenceKind, Piece, Structure, TopologyError, provenance


# ── Slots: the fabricated outcomes a family's topology requires ──────────────

@dataclass(frozen=True)
class TopologySlot:
    """One place where a path-following family must be fabricated as a bent
    piece: (family, kink, face). Identity is physical, not a mark."""
    family_id: str
    region_id: str
    kink_id: str
    face: str
    turn_deg: Optional[float]
    turn: Optional[str]
    face_side: Optional[str]
    outside_of_bend: Optional[bool]   # pure geometry: face on the side opposite the turn

    @property
    def slot_id(self) -> str:
        return f"{self.family_id}@{self.kink_id}/{self.face}"


def derive_kink_slots(structure: Structure, family_id: str) -> List[TopologySlot]:
    """Every kink on the host region's path × every face the family applies to.
    Requires family.follows_path and a region path. Ordered by path, then by the
    family's face order."""
    fam = structure.family(family_id)
    if not fam.follows_path:
        raise TopologyError(f"family {family_id} does not follow its region path")
    reg = structure.region(fam.region_id)
    if reg.path is None:
        raise TopologyError(f"region {reg.region_id} has no path")
    faces = {f.name: f for f in reg.faces}
    slots: List[TopologySlot] = []
    for k in reg.path.kinks:
        for fname in fam.faces:
            side = faces[fname].side
            outside = None
            if k.turn is not None and side is not None:
                outside = side != k.turn          # turning left puts the right side outside
            slots.append(TopologySlot(fam.family_id, reg.region_id, k.kink_id, fname,
                                      k.turn_deg, k.turn, side, outside))
    return slots


# ── Mapping fabricated pieces onto slots ─────────────────────────────────────

@dataclass
class SlotMapping:
    assignments: Dict[str, Piece] = field(default_factory=dict)  # slot_id → piece
    empty_slots: List[str] = field(default_factory=list)
    unplaced_pieces: List[str] = field(default_factory=list)      # piece ids
    collisions: Dict[str, List[str]] = field(default_factory=dict)  # slot_id → piece ids

    @property
    def is_one_to_one(self) -> bool:
        return not (self.empty_slots or self.unplaced_pieces or self.collisions)


def _path_bends(piece: Piece, plane: str) -> List[Bend]:
    return [b for b in piece.bends if b.at_kink is not None and b.plane == plane]


def map_pieces_to_slots(structure: Structure, family_id: str) -> SlotMapping:
    """A piece occupies slot (kink, face) when it has exactly one bend located at
    that kink in the path's plane and is assigned to that face."""
    fam = structure.family(family_id)
    reg = structure.region(fam.region_id)
    plane = reg.path.plane if reg.path else "unknown"
    slots = {s.slot_id: s for s in derive_kink_slots(structure, family_id)}
    hits: Dict[str, List[Piece]] = {sid: [] for sid in slots}
    out = SlotMapping()
    for p in structure.pieces_of(family_id):
        bends = _path_bends(p, plane)
        if len(bends) != 1 or p.face is None:
            out.unplaced_pieces.append(p.piece_id)
            continue
        sid = f"{family_id}@{bends[0].at_kink}/{p.face}"
        if sid not in hits:
            out.unplaced_pieces.append(p.piece_id)
            continue
        hits[sid].append(p)
    for sid, ps in hits.items():
        if not ps:
            out.empty_slots.append(sid)
        elif len(ps) > 1:
            out.collisions[sid] = [p.piece_id for p in ps]
        else:
            out.assignments[sid] = ps[0]
    return out


# ── Consistency checks (report, never rewrite) ───────────────────────────────

def implied_bend_angle_deg(piece: Piece, bend: Bend) -> Optional[float]:
    """Angle implied by the bend diagram's (rise, run) offset dimensions."""
    if not bend.offset_letters:
        return None
    rise, run = (piece.leg_in(L) for L in bend.offset_letters)
    if rise is None or run is None or run == 0:
        return None
    return math.degrees(math.atan2(rise, run))


@dataclass
class ConsistencyFinding:
    check: str
    subject: str            # e.g. "mark 524 @ k_lower"
    expected: Optional[float]
    observed: Optional[float]
    delta: Optional[float]
    tolerance: float
    status: str             # "agree" | "discrepancy" | "unknown"
    open_questions: List[str]
    note: str = ""


def _open_questions(*emaps_props: Tuple[object, str]) -> List[str]:
    qs: List[str] = []
    for obj, prop in emaps_props:
        for e in provenance(obj, prop):
            if e.open_question and e.open_question not in qs:
                qs.append(e.open_question)
    return qs


def check_bend_angle_vs_kink(structure: Structure, family_id: str,
                             tol_deg: float = 0.5) -> List[ConsistencyFinding]:
    """Compare each placed piece's bend angle (as implied by its scheduled offset
    dimensions) with the plan turn angle of the kink it sits at. Findings are
    reported with any linked open questions; data is left untouched."""
    fam = structure.family(family_id)
    reg = structure.region(fam.region_id)
    kinks = {k.kink_id: k for k in (reg.path.kinks if reg.path else [])}
    findings: List[ConsistencyFinding] = []
    mapping = map_pieces_to_slots(structure, family_id)
    for sid, p in mapping.assignments.items():
        b = _path_bends(p, reg.path.plane)[0]
        k = kinks[b.at_kink]
        implied = implied_bend_angle_deg(p, b)
        subject = f"mark {p.mark} @ {k.kink_id}"
        if implied is None or k.turn_deg is None:
            status, delta = "unknown", None
        else:
            delta = implied - k.turn_deg
            status = "agree" if abs(delta) <= tol_deg else "discrepancy"
        findings.append(ConsistencyFinding(
            check="bend_angle_vs_kink_turn", subject=subject,
            expected=k.turn_deg, observed=None if implied is None else round(implied, 3),
            delta=None if delta is None else round(delta, 3), tolerance=tol_deg,
            status=status,
            open_questions=_open_questions((k, "turn_deg"), (p, "legs"), (b, "angle")),
            note=(f"plan kink {k.turn_deg}° vs atan({b.offset_letters[0]}/{b.offset_letters[1]}) "
                  f"= {implied:.3f}°") if implied is not None else "",
        ))
    return findings


# ── Provenance tracing / rendering ───────────────────────────────────────────

def trace(structure: Structure, record: object, prop: str) -> List[str]:
    """'Where did this come from?' — one line per evidence item."""
    lines = []
    for e in provenance(record, prop):
        src = ""
        if e.view_id:
            v = structure.view(e.view_id)
            src = f"{v.sheet} {v.label} [{v.kind}, {v.stage}]"
        q = f" (open: {e.open_question})" if e.open_question else ""
        lines.append(f"{e.kind}: {src}{' — ' if src and e.note else ''}{e.note}{q}")
    return lines


def render_tree(structure: Structure, family_id: str) -> str:
    fam = structure.family(family_id)
    reg = structure.region(fam.region_id)
    mapping = map_pieces_to_slots(structure, family_id)
    out = [structure.label,
           f"└─ {reg.label or reg.region_id} ({reg.kind})",
           f"   └─ family {fam.family_id}: {fam.direction} {fam.bar_size} @ {fam.spacing_in:g}\" "
           f"faces={','.join(fam.faces)} follows_path={fam.follows_path}"]
    slots = derive_kink_slots(structure, family_id)
    for kid in [k.kink_id for k in reg.path.kinks]:
        k = next(x for x in reg.path.kinks if x.kink_id == kid)
        out.append(f"      └─ {k.label or kid}: turn {k.turn_deg}° {k.turn}")
        for s in [s for s in slots if s.kink_id == kid]:
            p = mapping.assignments.get(s.slot_id)
            where = "outside" if s.outside_of_bend else "inside" if s.outside_of_bend is not None else "?"
            mk = (f"mark {p.mark}: {p.qty} × {p.bar_size} "
                  + " ".join(f"{L}={v}" for L, v in p.legs.items()) + f" len={p.length}") if p else "— EMPTY —"
            out.append(f"         └─ {s.face} face ({where} of bend) → {mk}")
    return "\n".join(out)
