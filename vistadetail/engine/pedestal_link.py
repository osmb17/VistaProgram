"""
pedestal_link.py -- pedestal -> supporting footing: vertical geometry only.

GEOMETRY PLUMBING, not an estimator rule. A pedestal cast on a footing has
verticals that run from under the pedestal top down to the footing's bottom
cover, so their run depends on BOTH members. Given the connected concrete
geometry, this derives

    overall  = pedestal_top_elev - footing_bottom_elev
    run      = overall - top cover - footing bottom cover

and hands `run` to the existing cage long-bar / hook / bend path. Nothing here
chooses a cover, a tie section, ears or braces.

Elevations are relative to grade (up = +): pedestal top = +top_above_grade,
footing bottom = -(its depth below grade). The footing bottom can be given
two ways, and drawings often give both:

    direct    grade -> footing bottom                      (e.g. 24" MIN)
    indirect  grade -> footing top  +  footing thickness   (e.g. 6" MIN + 12" MIN)

If both are present and disagree, the conflict is recorded and the run is
derived ONLY when the input names the controlling one (`bottom_basis`);
otherwise the run is unresolved and flagged. Nothing is ever defaulted:
a missing footing bottom leaves the run unresolved.

Sources: DRAWING | ESTIMATOR_OVERRIDE | REVIEW_REQUIRED for supplied values;
ENGINE_ASSUMPTION for the existing 3" cage end clear when no cover is given.
A derived value is labelled DERIVED with its parts, never simply DRAWING.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from vistadetail.engine.schema import fmt_inches

SRC_DRAWING = "DRAWING"
SRC_ESTIMATOR_OVERRIDE = "ESTIMATOR_OVERRIDE"
SRC_REVIEW_REQUIRED = "REVIEW_REQUIRED"
SRC_ENGINE_ASSUMPTION = "ENGINE_ASSUMPTION"
SOURCES = (SRC_REVIEW_REQUIRED, SRC_DRAWING, SRC_ESTIMATOR_OVERRIDE)
TRUSTED = (SRC_DRAWING, SRC_ESTIMATOR_OVERRIDE)

LINK_NONE = "none"
LINK_FOOTING = "footing below"
LINK_CHOICES = (LINK_NONE, LINK_FOOTING)

BASIS_NOT_SELECTED = "not selected"
BASIS_DIRECT = "direct: grade to footing bottom"
BASIS_INDIRECT = "indirect: grade to footing top + thickness"
BASIS_CHOICES = (BASIS_NOT_SELECTED, BASIS_DIRECT, BASIS_INDIRECT)

END_CLEAR_IN = 3.0       # the existing cage end clear (6" total = 3" each end)
_TOL = 1e-6


@dataclass(frozen=True)
class FootingRef:
    """What the pedestal needs from its supporting footing. 0 / None = not given."""
    bottom_below_grade_in: float | None = None     # direct chain
    top_below_grade_in: float | None = None        # indirect chain, part 1
    thickness_in: float | None = None              # indirect chain, part 2
    bottom_cover_in: float | None = None
    bottom_basis: str = BASIS_NOT_SELECTED
    source: str = SRC_REVIEW_REQUIRED


@dataclass(frozen=True)
class PedestalRef:
    top_above_grade_in: float | None
    top_cover_in: float | None = None
    supporting_footing: FootingRef | None = None
    source: str = SRC_REVIEW_REQUIRED


@dataclass
class VerticalRun:
    run_in: float | None                 # None = unresolved (never fabricated)
    overall_in: float | None
    evidence: list[str] = field(default_factory=list)
    conflict: str = ""
    issues: list[str] = field(default_factory=list)

    @property
    def resolved(self) -> bool:
        return self.run_in is not None

    def review_flag(self) -> str:
        return " | ".join(x for x in ([self.conflict] if self.conflict else []) + self.issues if x)

    def explain(self) -> str:
        return "; ".join(self.evidence)


def _pos(x) -> float | None:
    try:
        v = float(x or 0.0)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def make_refs(*, link: str, top_above_grade_in=0.0, footing_bottom_below_grade_in=0.0,
              footing_top_below_grade_in=0.0, footing_thickness_in=0.0, footing_bottom_cover_in=0.0,
              top_cover_in=0.0, bottom_basis=BASIS_NOT_SELECTED, source=SRC_REVIEW_REQUIRED) -> PedestalRef | None:
    """Raw template inputs -> refs; None when the pedestal is not linked (standalone cage)."""
    if str(link or LINK_NONE) != LINK_FOOTING:
        return None
    if source not in SOURCES:
        raise ValueError(f"pedestal link source {source!r} not in {SOURCES}")
    if bottom_basis not in BASIS_CHOICES:
        raise ValueError(f"footing bottom basis {bottom_basis!r} not in {BASIS_CHOICES}")
    ftg = FootingRef(_pos(footing_bottom_below_grade_in), _pos(footing_top_below_grade_in),
                     _pos(footing_thickness_in), _pos(footing_bottom_cover_in), bottom_basis, source)
    return PedestalRef(_pos(top_above_grade_in), _pos(top_cover_in), ftg, source)


def derive_vertical_run(ped: PedestalRef) -> VerticalRun:
    ftg = ped.supporting_footing
    src = ped.source
    ev: list[str] = []
    issues: list[str] = []
    if ftg is None:
        return VerticalRun(None, None, ["pedestal has no supporting footing"], "", ["no supporting footing"])

    # footing bottom elevation: collect every chain, never hide a disagreement
    direct = ftg.bottom_below_grade_in
    indirect = (ftg.top_below_grade_in + ftg.thickness_in
                if ftg.top_below_grade_in is not None and ftg.thickness_in is not None else None)
    if direct is not None:
        ev.append(f"footing bottom {fmt_inches(direct)} below grade, direct ({ftg.source})")
    if indirect is not None:
        ev.append(f"footing top {fmt_inches(ftg.top_below_grade_in)} below grade + thickness "
                  f"{fmt_inches(ftg.thickness_in)} = {fmt_inches(indirect)}, indirect ({ftg.source})")
    conflict = ""
    if direct is not None and indirect is not None and abs(direct - indirect) > _TOL:
        conflict = (f"footing bottom chains disagree: direct {fmt_inches(direct)} vs indirect "
                    f"{fmt_inches(indirect)} below grade")
    bottom = None
    if conflict:
        if ftg.bottom_basis == BASIS_DIRECT:
            bottom = direct
            ev.append(f"controlling chain selected by input: direct ({fmt_inches(direct)})")
        elif ftg.bottom_basis == BASIS_INDIRECT:
            bottom = indirect
            ev.append(f"controlling chain selected by input: indirect ({fmt_inches(indirect)})")
        else:
            issues.append("select which footing-bottom chain controls; vertical run not derived")
    else:
        if ftg.bottom_basis == BASIS_DIRECT:
            bottom = direct
        elif ftg.bottom_basis == BASIS_INDIRECT:
            bottom = indirect
        else:
            bottom = direct if direct is not None else indirect
        if bottom is None:
            issues.append("footing bottom below grade not given; vertical run not derived")

    if ped.top_above_grade_in is None:
        issues.append("pedestal top above grade not given; vertical run not derived")
    else:
        ev.append(f"pedestal top {fmt_inches(ped.top_above_grade_in)} above grade ({src})")

    if bottom is None or ped.top_above_grade_in is None:
        return VerticalRun(None, None, ev, conflict, issues)

    overall = ped.top_above_grade_in + bottom
    top_c, top_src = ((ped.top_cover_in, src) if ped.top_cover_in is not None
                      else (END_CLEAR_IN, f"{SRC_ENGINE_ASSUMPTION}: existing 3\" cage end clear"))
    bot_c, bot_src = ((ftg.bottom_cover_in, ftg.source) if ftg.bottom_cover_in is not None
                      else (END_CLEAR_IN, f"{SRC_ENGINE_ASSUMPTION}: existing 3\" cage end clear"))
    run = overall - top_c - bot_c
    ev.append(f"overall {fmt_inches(ped.top_above_grade_in)} + {fmt_inches(bottom)} = {fmt_inches(overall)} (DERIVED)")
    ev.append(f"vertical run {fmt_inches(overall)} - top cover {fmt_inches(top_c)} ({top_src}) "
              f"- footing bottom cover {fmt_inches(bot_c)} ({bot_src}) = {fmt_inches(run)} (DERIVED)")
    if src not in TRUSTED:
        issues.append(f"pedestal/footing dimensions are {src}: confirm before fabrication")
    if run <= 0:
        issues.append(f"derived vertical run {fmt_inches(run)} is not positive; check the geometry")
        return VerticalRun(None, overall, ev, conflict, issues)
    return VerticalRun(run, overall, ev, conflict, issues)
