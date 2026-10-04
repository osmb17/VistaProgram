"""
Reinforcement Topology Layer (RTL) — generic records.

Sits BETWEEN drawing interpretation and deterministic fabrication math. It
preserves what a detailer knows about physical reinforcement — which structure
and region a bar family lives in, which face, what path it follows, where that
path turns — and keeps that design intent SEPARATE from the fabricated pieces
it produces.

Design rules (see claude/vista_topology_build_proposal.md):
- Plain dataclasses, JSON round-trip, stdlib only.
- Independent of the production pipeline: imports nothing from `src.*`, and no
  production module imports this package.
- Topology first, geometry second. Only scalar dimensions, ordered path
  segments and turn angles are stored. There is no XYZ.
- Every important property can carry its own provenance (`Evidence`), so
  different properties can come from different views or package stages.
- Unknown stays unknown: a value may be None, with an UNRESOLVED evidence entry
  pointing at an open question. Nothing is defaulted.
- Engineering rules are NOT encoded here. Consistency checks live in derive.py
  and report findings; they never rewrite data.

Units: lengths in inches (float); angles in degrees. Bar-schedule dimensions are
kept exactly as written (e.g. "4-8"); `ft_in_to_inches` parses them on demand.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

SCHEMA_VERSION = "rtl-0.1"

# ── Vocabularies (validated strings; kept open-ended where the domain is) ─────

class EvidenceKind:
    OBSERVED = "OBSERVED"                      # shown/stated directly in one source
    CROSS_VIEW = "CROSS_VIEW"                  # reconstructed by combining sources
    RULE = "RULE"                              # deterministic calc / code / standard
    COMPANY_STANDARD = "COMPANY_STANDARD"      # shop or estimator convention
    DETAILER_JUDGMENT = "DETAILER_JUDGMENT"    # human interpretation of ambiguity
    SUBMITTAL_REVISION = "SUBMITTAL_REVISION"  # introduced during review/resubmittal
    UNRESOLVED = "UNRESOLVED"                  # not enough information to decide
    ALL = (OBSERVED, CROSS_VIEW, RULE, COMPANY_STANDARD, DETAILER_JUDGMENT,
           SUBMITTAL_REVISION, UNRESOLVED)


class PackageStage:
    """Which stage of the package a source belongs to (NOT a revision system)."""
    CONTRACT = "contract"            # original contract drawings
    ESTIMATE = "estimate"
    DETAILING = "detailing"          # initial detailing / submittal package
    RESUBMITTAL = "resubmittal"      # revised package issued during review
    UNKNOWN = "unknown"
    ALL = (CONTRACT, ESTIMATE, DETAILING, RESUBMITTAL, UNKNOWN)


VIEW_KINDS = ("plan", "section", "elevation", "detail", "schedule", "notes",
              "barlist", "bend_diagram", "other")
DIRECTIONS = ("horizontal", "vertical", "longitudinal", "transverse",
              "radial", "circumferential", "diagonal", "other")
BEND_PLANES = ("plan", "elevation", "section", "unknown")
SIDES = ("left", "right")            # relative to the path's traversal direction
TURNS = ("left", "right")


class TopologyError(ValueError):
    """Raised when records are structurally inconsistent (bad reference, bad enum)."""


def _check(value: Optional[str], allowed: tuple, what: str) -> None:
    if value is not None and value not in allowed:
        raise TopologyError(f"{what}: {value!r} not in {allowed}")


_FT_IN = re.compile(r"^\s*(\d+)\s*-\s*(\d+)(?:\s*(\d+)/(\d+)|\s*([¼½¾]))?\s*$")
_UNICODE_FRAC = {"¼": 0.25, "½": 0.5, "¾": 0.75}


def ft_in_to_inches(text: str) -> float:
    """Parse barlist feet-inches notation ('4-8', '9-1¼', '0-10') to inches."""
    m = _FT_IN.match(str(text))
    if not m:
        raise TopologyError(f"not a feet-inches dimension: {text!r}")
    ft, inch = int(m.group(1)), float(m.group(2))
    if m.group(3):
        inch += int(m.group(3)) / int(m.group(4))
    elif m.group(5):
        inch += _UNICODE_FRAC[m.group(5)]
    return ft * 12 + inch


# ── Provenance ───────────────────────────────────────────────────────────────

@dataclass
class ViewRef:
    """A source a property can be traced to: a drawing view, schedule, note, or
    barlist. `view_id` is unique within the structure; `label` is scoped to
    `sheet` (a section letter means nothing without its sheet)."""
    view_id: str
    sheet: str
    label: str
    kind: str
    stage: str = PackageStage.UNKNOWN
    document: Optional[str] = None     # file / package the view came from
    note: Optional[str] = None

    def __post_init__(self) -> None:
        _check(self.kind, VIEW_KINDS, "ViewRef.kind")
        _check(self.stage, PackageStage.ALL, "ViewRef.stage")


@dataclass
class Evidence:
    """Why one property has the value it has."""
    kind: str
    view_id: Optional[str] = None      # → ViewRef.view_id; None for pure RULE
    note: str = ""
    open_question: Optional[str] = None  # → OpenQuestion.qid (required for UNRESOLVED)

    def __post_init__(self) -> None:
        _check(self.kind, EvidenceKind.ALL, "Evidence.kind")
        if self.kind == EvidenceKind.UNRESOLVED and not self.open_question:
            raise TopologyError("UNRESOLVED evidence must reference an open question")


EvidenceMap = Dict[str, List[Evidence]]   # property name → evidence list


@dataclass
class OpenQuestion:
    """An explicitly unresolved item. Never answered by inference."""
    qid: str
    text: str
    status: str = "open"


# ── Structure geometry ───────────────────────────────────────────────────────

@dataclass
class PathSegment:
    seg_id: str
    label: str = ""
    length_in: Optional[float] = None  # None = not established
    evidence: EvidenceMap = field(default_factory=dict)


@dataclass
class Kink:
    """A change of direction between two consecutive path segments.
    turn_deg = deflection from the incoming segment's direction.
    turn = which way the path turns, seen along the traversal direction."""
    kink_id: str
    from_seg: str
    to_seg: str
    turn_deg: Optional[float] = None
    turn: Optional[str] = None
    label: str = ""
    evidence: EvidenceMap = field(default_factory=dict)

    def __post_init__(self) -> None:
        _check(self.turn, TURNS, "Kink.turn")


@dataclass
class RegionPath:
    """Ordered centerline path of a linear region (e.g. a wall in plan).
    `traversal` documents which end is the start, so left/right are defined."""
    plane: str
    traversal: str
    segments: List[PathSegment] = field(default_factory=list)
    kinks: List[Kink] = field(default_factory=list)

    def __post_init__(self) -> None:
        _check(self.plane, BEND_PLANES, "RegionPath.plane")


@dataclass
class Face:
    """A named physical face of a region. For path regions, `side` locates it
    left/right of the traversal direction."""
    name: str
    side: Optional[str] = None
    evidence: EvidenceMap = field(default_factory=dict)

    def __post_init__(self) -> None:
        _check(self.side, SIDES, "Face.side")


@dataclass
class Region:
    region_id: str
    kind: str                           # free vocabulary: wall, footing, slab, cutoff…
    label: str = ""
    thickness_in: Optional[float] = None
    faces: List[Face] = field(default_factory=list)
    path: Optional[RegionPath] = None
    evidence: EvidenceMap = field(default_factory=dict)


# ── Reinforcement: design intent vs fabrication ──────────────────────────────

@dataclass
class Family:
    """DESIGN INTENT: one physical reinforcement system in a region —
    e.g. 'horizontal #5 @ 12 each face, following the wall'. Not a mark."""
    family_id: str
    region_id: str
    role: str                           # free text, e.g. "wall horizontal bars"
    direction: str
    faces: List[str] = field(default_factory=list)   # → Face.name
    bar_size: Optional[str] = None
    spacing_in: Optional[float] = None
    follows_path: bool = False          # runs along the region path through its kinks
    evidence: EvidenceMap = field(default_factory=dict)

    def __post_init__(self) -> None:
        _check(self.direction, DIRECTIONS, "Family.direction")


@dataclass
class Bend:
    """One bend of a fabricated piece, located against the structure.
    `offset_letters` names the bend-diagram dimensions that encode the bend's
    geometry as (rise, run) — e.g. ("H", "K") — read from the bend diagram.
    `angle_deg` is stored only when a source states it; derived angles are
    computed in derive.py, never written back."""
    at_kink: Optional[str] = None       # → Kink.kink_id
    plane: str = "unknown"
    angle_deg: Optional[float] = None
    offset_letters: Optional[List[str]] = None
    evidence: EvidenceMap = field(default_factory=dict)

    def __post_init__(self) -> None:
        _check(self.plane, BEND_PLANES, "Bend.plane")
        if self.offset_letters is not None and len(self.offset_letters) != 2:
            raise TopologyError("Bend.offset_letters must be [rise, run]")


@dataclass
class Piece:
    """FABRICATION: one fabricated bar (a mark) produced by a family.
    `legs` is an open letter map kept exactly as scheduled ("4-8"); any bend-chart
    letter is accepted, including H (which engine BarRow has no column for)."""
    piece_id: str
    family_id: str
    mark: str
    bar_size: Optional[str] = None
    qty: Optional[int] = None
    length: Optional[str] = None
    legs: Dict[str, str] = field(default_factory=dict)
    shape_code: Optional[str] = None    # bend type / shop shape when stated; else None
    bends: List[Bend] = field(default_factory=list)
    face: Optional[str] = None          # → Face.name
    evidence: EvidenceMap = field(default_factory=dict)

    def leg_in(self, letter: str) -> Optional[float]:
        t = self.legs.get(letter)
        return ft_in_to_inches(t) if t else None

    def length_in(self) -> Optional[float]:
        return ft_in_to_inches(self.length) if self.length else None


@dataclass
class Structure:
    structure_id: str
    label: str
    project: str = ""
    views: List[ViewRef] = field(default_factory=list)
    regions: List[Region] = field(default_factory=list)
    families: List[Family] = field(default_factory=list)
    pieces: List[Piece] = field(default_factory=list)
    open_questions: List[OpenQuestion] = field(default_factory=list)
    schema_version: str = SCHEMA_VERSION

    # ── lookups ──
    def region(self, rid: str) -> Region:
        return _one(self.regions, "region_id", rid)

    def family(self, fid: str) -> Family:
        return _one(self.families, "family_id", fid)

    def view(self, vid: str) -> ViewRef:
        return _one(self.views, "view_id", vid)

    def pieces_of(self, fid: str) -> List[Piece]:
        return [p for p in self.pieces if p.family_id == fid]

    def validate(self) -> None:
        """Referential integrity only. No engineering judgement."""
        vids = {v.view_id for v in self.views}
        qids = {q.qid for q in self.open_questions}
        rids = {r.region_id for r in self.regions}

        def _ev(emap: EvidenceMap, where: str) -> None:
            for prop, evs in emap.items():
                for e in evs:
                    if e.view_id and e.view_id not in vids:
                        raise TopologyError(f"{where}.{prop}: unknown view {e.view_id}")
                    if e.open_question and e.open_question not in qids:
                        raise TopologyError(f"{where}.{prop}: unknown question {e.open_question}")

        for r in self.regions:
            _ev(r.evidence, r.region_id)
            for f in r.faces:
                _ev(f.evidence, f"{r.region_id}.face:{f.name}")
            if r.path:
                sids = {s.seg_id for s in r.path.segments}
                for s in r.path.segments:
                    _ev(s.evidence, f"{r.region_id}.{s.seg_id}")
                for k in r.path.kinks:
                    if k.from_seg not in sids or k.to_seg not in sids:
                        raise TopologyError(f"kink {k.kink_id}: unknown segment")
                    _ev(k.evidence, f"{r.region_id}.{k.kink_id}")
        for fam in self.families:
            if fam.region_id not in rids:
                raise TopologyError(f"family {fam.family_id}: unknown region")
            names = {f.name for f in self.region(fam.region_id).faces}
            for fn in fam.faces:
                if fn not in names:
                    raise TopologyError(f"family {fam.family_id}: unknown face {fn}")
            _ev(fam.evidence, fam.family_id)
        fids = {f.family_id for f in self.families}
        for p in self.pieces:
            if p.family_id not in fids:
                raise TopologyError(f"piece {p.piece_id}: unknown family")
            fam = self.family(p.family_id)
            if p.face is not None and p.face not in fam.faces:
                raise TopologyError(f"piece {p.piece_id}: face {p.face} not in family")
            reg = self.region(fam.region_id)
            kids = {k.kink_id for k in reg.path.kinks} if reg.path else set()
            for b in p.bends:
                if b.at_kink is not None and b.at_kink not in kids:
                    raise TopologyError(f"piece {p.piece_id}: unknown kink {b.at_kink}")
                for L in b.offset_letters or []:
                    if L not in p.legs:
                        raise TopologyError(f"piece {p.piece_id}: offset letter {L} not in legs")
                _ev(b.evidence, f"{p.piece_id}.bend")
            _ev(p.evidence, p.piece_id)

    # ── serialization ──
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Structure":
        s = cls(
            structure_id=d["structure_id"], label=d["label"], project=d.get("project", ""),
            views=[ViewRef(**v) for v in d.get("views", [])],
            regions=[_region(r) for r in d.get("regions", [])],
            families=[Family(**{**f, "evidence": _emap(f.get("evidence"))}) for f in d.get("families", [])],
            pieces=[_piece(p) for p in d.get("pieces", [])],
            open_questions=[OpenQuestion(**q) for q in d.get("open_questions", [])],
            schema_version=d.get("schema_version", SCHEMA_VERSION),
        )
        s.validate()
        return s


# ── helpers ──────────────────────────────────────────────────────────────────

def _one(items: list, attr: str, key: str):
    for it in items:
        if getattr(it, attr) == key:
            return it
    raise TopologyError(f"no item with {attr}={key!r}")


def _emap(d: Optional[Dict[str, Any]]) -> EvidenceMap:
    return {k: [Evidence(**e) for e in v] for k, v in (d or {}).items()}


def _region(r: Dict[str, Any]) -> Region:
    path = r.get("path")
    rp = None
    if path:
        rp = RegionPath(
            plane=path["plane"], traversal=path["traversal"],
            segments=[PathSegment(**{**s, "evidence": _emap(s.get("evidence"))}) for s in path.get("segments", [])],
            kinks=[Kink(**{**k, "evidence": _emap(k.get("evidence"))}) for k in path.get("kinks", [])],
        )
    return Region(
        region_id=r["region_id"], kind=r["kind"], label=r.get("label", ""),
        thickness_in=r.get("thickness_in"),
        faces=[Face(**{**f, "evidence": _emap(f.get("evidence"))}) for f in r.get("faces", [])],
        path=rp, evidence=_emap(r.get("evidence")),
    )


def _piece(p: Dict[str, Any]) -> Piece:
    return Piece(**{**p,
                    "bends": [Bend(**{**b, "evidence": _emap(b.get("evidence"))}) for b in p.get("bends", [])],
                    "evidence": _emap(p.get("evidence"))})


def provenance(obj: Any, prop: str) -> List[Evidence]:
    """Evidence recorded for one property of any RTL record ([] if none)."""
    emap = getattr(obj, "evidence", None) or {}
    return list(emap.get(prop, []))

