"""Hooked / bent mat-bar representation + where its hook leg comes from.

A mat bar is a main segment plus 0, 1 or 2 end legs (90-degree turn-downs).
The shape is turned into BarRow fabrication fields with the existing shop
machinery:

  straight   shape "Str"                      length = main
  one end    shape "L", bend type "8"         A = leg, B = main   (shapes.py L default)
  both ends  shape "U", bend type "2"         A = leg, B = main, G = leg
  cut length = A + B (+ G) - bend_reduce(shape_1|shape_2, size)  (hooks.py)

Where the leg comes from, in priority order:
  1. manual override (Advanced)          provenance DRAWING / REVIEW, always noted
  2. depth at hooked edge (drawing)      MAT_HOOK_LEG_FROM_EDGE_DEPTH: leg = depth - 6"
                                         depth provenance DRAWING (or REVIEW when the
                                         depth is estimated), leg provenance COMPANY_RULE
  3. nothing supplied                    shape kept, legs blank, length = main, flagged
No default leg length exists anywhere.
"""

from __future__ import annotations

from dataclasses import dataclass

from vistadetail.engine.hooks import bend_reduce
from vistadetail.engine.schema import fmt_inches

END_STRAIGHT = "straight"
END_ONE = "hook one end"
END_BOTH = "hook both ends"
END_CHOICES = (END_STRAIGHT, END_ONE, END_BOTH)
END_LABELS = {END_STRAIGHT: "Straight", END_ONE: "Hook one end", END_BOTH: "Hook both ends"}

PROV_DRAWING = "DRAWING"
PROV_COMPANY_RULE = "COMPANY_RULE"
PROV_APPROVED_RULE = PROV_COMPANY_RULE      # earlier name, same meaning
PROV_REVIEW = "REVIEW"
PROV_NOT_SUPPLIED = "NOT_SUPPLIED"
PROV_CHOICES = (PROV_NOT_SUPPLIED, PROV_DRAWING, PROV_COMPANY_RULE, PROV_REVIEW)   # override source

DEPTH_FROM_DRAWING = "from drawing"
DEPTH_ESTIMATED = "estimated - verify"
DEPTH_SOURCE_CHOICES = (DEPTH_FROM_DRAWING, DEPTH_ESTIMATED)

TRUSTED = (PROV_DRAWING, PROV_COMPANY_RULE)


@dataclass(frozen=True)
class MatEnds:
    ends: str = END_STRAIGHT
    leg_in: float | None = None          # hook leg, out-to-out; None = unresolved
    leg_provenance: str = PROV_NOT_SUPPLIED
    depth_in: float | None = None        # depth at hooked edge, when the rule produced the leg
    depth_provenance: str = ""
    rule_id: str = ""
    issue: str = ""                      # why the leg is unresolved / needs review

    @property
    def n_hooks(self) -> int:
        return {END_STRAIGHT: 0, END_ONE: 1, END_BOTH: 2}[self.ends]

    def key(self) -> tuple:
        """Fabrication identity: mats with different keys are different bars."""
        leg = round(self.leg_in, 3) if (self.n_hooks and self.leg_in) else None
        return (self.n_hooks, leg)


def resolve_ends(ends, *, depth_in=0.0, depth_source=DEPTH_FROM_DRAWING,
                 override_in=0.0, override_provenance=PROV_NOT_SUPPLIED) -> MatEnds:
    """Resolve one mat's end condition + hook leg (see module docstring)."""
    from vistadetail.engine import estimator_policy as policy
    e = str(ends or END_STRAIGHT)
    if e not in END_CHOICES:
        raise ValueError(f"mat end condition {e!r} not in {END_CHOICES}")
    if e == END_STRAIGHT:
        return MatEnds(END_STRAIGHT)
    ov = float(override_in or 0.0)
    depth = float(depth_in or 0.0)
    rule_leg, rule_issue = (policy.mat_hook_leg_from_edge_depth(depth) if depth > 0 else (None, ""))
    if ov > 0:
        prov = str(override_provenance or PROV_NOT_SUPPLIED)
        if prov not in PROV_CHOICES:
            raise ValueError(f"hook leg provenance {prov!r} not in {PROV_CHOICES}")
        if prov == PROV_NOT_SUPPLIED:
            prov = PROV_REVIEW                      # a bare number is not evidence
        vs = f"; rule from {fmt_inches(depth)} depth would give {fmt_inches(rule_leg)}" if rule_leg else ""
        return MatEnds(e, ov, prov, issue=f"manual hook-leg override {fmt_inches(ov)} ({prov}){vs}")
    if depth > 0:
        if rule_leg is None:
            return MatEnds(e, None, PROV_NOT_SUPPLIED, depth, _depth_prov(depth_source), issue=rule_issue)
        return MatEnds(e, rule_leg, PROV_COMPANY_RULE, depth, _depth_prov(depth_source),
                       policy.MAT_HOOK_LEG_FROM_EDGE_DEPTH.rule_id)
    return MatEnds(e, None, PROV_NOT_SUPPLIED,
                   issue="no depth at hooked edge given, so the hook leg is unresolved")


def _depth_prov(src) -> str:
    return PROV_REVIEW if str(src) == DEPTH_ESTIMATED else PROV_DRAWING


def make_ends(ends, leg_in, provenance) -> MatEnds:
    """Explicit leg with a stated source (kept for callers/tests that supply a leg)."""
    return resolve_ends(ends, override_in=leg_in, override_provenance=provenance)


@dataclass(frozen=True)
class MatBarGeometry:
    shape: str
    bend_type: str
    length_in: float                 # cut (stock) length, or main only when legs unresolved
    leg_a_in: float | None
    leg_b_in: float | None
    leg_g_in: float | None
    note: str
    review_flag: str


def mat_bar_geometry(size: str, main_in: float, ends: MatEnds) -> MatBarGeometry:
    n = ends.n_hooks
    if n == 0:
        return MatBarGeometry("Str", "", main_in, None, None, None, "", "")
    shape, btype, table = ("L", "8", "shape_1") if n == 1 else ("U", "2", "shape_2")
    where = "one end" if n == 1 else "both ends"
    if ends.leg_in is None:
        flag = (f"mat bar hooked {where}: {ends.issue or 'hook leg unresolved'}. Legs left blank; length "
                f"shown is the main segment only ({fmt_inches(main_in)})")
        return MatBarGeometry(shape, btype, main_in, None, main_in, None,
                              f"hooked {where}, leg unresolved", flag)
    leg = ends.leg_in
    deduct = bend_reduce(table, size)
    cut = main_in + n * leg - deduct
    if ends.rule_id:
        src = (f"{fmt_inches(ends.depth_in)} edge depth ({ends.depth_provenance}) - 6\" "
               f"= {fmt_inches(leg)} leg (Vista rule)")
    else:
        src = ends.issue or f"{fmt_inches(leg)} leg ({ends.leg_provenance})"
    note = (f"hooked {where}: {src}; {n}x leg + {fmt_inches(main_in)} main - {deduct:g}\" bend "
            f"= {fmt_inches(cut)} cut")
    flags = []
    if ends.leg_provenance not in TRUSTED:
        flags.append(f"hook leg {fmt_inches(leg)} is not from the drawing or a Vista rule "
                     f"({ends.leg_provenance}); confirm before fabrication")
    if ends.depth_provenance == PROV_REVIEW:
        flags.append(f"edge depth {fmt_inches(ends.depth_in)} is estimated, verify it (hook leg depends on it)")
    return MatBarGeometry(shape, btype, cut, leg, main_in, leg if n == 2 else None, note, " | ".join(flags))
