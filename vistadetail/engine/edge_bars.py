"""Continuous edge / perimeter reinforcement: design intent vs fabricated pieces.

Design intent (EdgeRequirement) is what the drawing establishes: bar size, bars
per side, the perimeter it runs along, and whether corner continuity is required.
The fabrication form is how the estimator satisfies it:

  FORM_STRAIGHT      straight runs (side - 2 x cover), no corner pieces
  FORM_U             one U per bar per side: run + a return at both ends
  FORM_LAPPED_L      one L per bar per side: run + a return at one end; the
                     returns alternate so every corner is lapped
  FORM_CORNER_L      straight runs + separate corner L bars (return x return),
                     one per bar per corner
  FORM_UNRESOLVED    the drawing requires corner continuity but the form is not
                     known: the straight runs are kept, no corner pieces are
                     invented, and every row is flagged

Nothing here chooses a form. Which form an estimator uses is not established
(1/S3 U, AT&T lapped L, Cambria corner L, GMZ straight), so the form is an input.
The return (lap) length is also an input with provenance; 48 x db is only a
CANDIDATE (EDGE_BAR_CORNER_RETURN) and is never applied automatically.

Bend geometry, shape codes and cut lengths reuse mat_hooks.mat_bar_geometry (the
same L / U / bend-deduction path as hooked mat bars).
"""

from __future__ import annotations

from dataclasses import dataclass

from vistadetail.engine import mat_hooks as mh
from vistadetail.engine.schema import fmt_inches

FORM_STRAIGHT = "straight"
FORM_U = "U per side"
FORM_LAPPED_L = "lapped L pair"
FORM_CORNER_L = "straight + corner L"
FORM_UNRESOLVED = "unresolved"
FORMS = (FORM_STRAIGHT, FORM_U, FORM_LAPPED_L, FORM_CORNER_L, FORM_UNRESOLVED)
FORM_LABELS = {FORM_STRAIGHT: "Straight", FORM_U: "U per side (returns both ends)",
               FORM_LAPPED_L: "Lapped L's (one return each)", FORM_CORNER_L: "Straight + corner L bars",
               FORM_UNRESOLVED: "Not known yet"}

CONT_NOT_SPECIFIED = "not specified"
CONT_NOT_REQUIRED = "not required"
CONT_REQUIRED = "required"
CONTINUITY = (CONT_NOT_SPECIFIED, CONT_NOT_REQUIRED, CONT_REQUIRED)

RET_NOT_SUPPLIED = "NOT_SUPPLIED"
RET_DRAWING = "DRAWING"
RET_COMPANY_RULE = "COMPANY_RULE"
RET_ESTIMATOR_OVERRIDE = "ESTIMATOR_OVERRIDE"
RET_REVIEW_REQUIRED = "REVIEW_REQUIRED"
RETURN_PROVENANCE = (RET_NOT_SUPPLIED, RET_DRAWING, RET_COMPANY_RULE, RET_ESTIMATOR_OVERRIDE, RET_REVIEW_REQUIRED)
_TRUSTED = (RET_DRAWING, RET_COMPANY_RULE, RET_ESTIMATOR_OVERRIDE)


@dataclass(frozen=True)
class EdgeRequirement:
    """What the drawing asks for (design intent), independent of pieces."""
    size: str
    per_side: int
    long_run_in: float        # long side minus 2 x cover
    short_run_in: float       # short side minus 2 x cover
    continuity: str = CONT_NOT_SPECIFIED
    return_in: float | None = None
    return_provenance: str = RET_NOT_SUPPLIED

    def describe(self) -> str:
        cont = {CONT_REQUIRED: "corner continuity required", CONT_NOT_REQUIRED: "no corner continuity",
                CONT_NOT_SPECIFIED: "corner continuity not specified"}[self.continuity]
        ret = (f"; return {fmt_inches(self.return_in)} ({self.return_provenance})" if self.return_in else "")
        return f"continuous edge: {self.per_side}/side {self.size}, {cont}{ret}"


@dataclass(frozen=True)
class EdgePiece:
    """One fabricated row of the resolved requirement."""
    role: str                 # "long run" | "short run" | "corner"
    qty: int
    shape: str
    bend_type: str
    length_in: float
    leg_a_in: float | None
    leg_b_in: float | None
    leg_g_in: float | None
    note: str
    review_flag: str


def make_requirement(size, per_side, long_run_in, short_run_in, continuity=CONT_NOT_SPECIFIED,
                     return_in=0.0, return_provenance=RET_NOT_SUPPLIED) -> EdgeRequirement:
    cont = str(continuity or CONT_NOT_SPECIFIED)
    if cont not in CONTINUITY:
        raise ValueError(f"edge corner continuity {cont!r} not in {CONTINUITY}")
    prov = str(return_provenance or RET_NOT_SUPPLIED)
    if prov not in RETURN_PROVENANCE:
        raise ValueError(f"return provenance {prov!r} not in {RETURN_PROVENANCE}")
    r = float(return_in or 0.0)
    if r <= 0:
        r, prov = None, RET_NOT_SUPPLIED
    elif prov == RET_NOT_SUPPLIED:
        prov = RET_REVIEW_REQUIRED                     # a bare number is not evidence
    return EdgeRequirement(str(size), int(per_side), float(long_run_in), float(short_run_in), cont, r, prov)


def _return_flag(req: EdgeRequirement) -> str:
    if req.return_in is None:
        return "corner return / lap length not supplied: returns left blank, length shown is the run only"
    if req.return_provenance not in _TRUSTED:
        return (f"corner return {fmt_inches(req.return_in)} is not from the drawing or a Vista rule "
                f"({req.return_provenance}); confirm before fabrication")
    return ""


def _bent(size, main_in, n_returns, req: EdgeRequirement):
    ends = mh.MatEnds(mh.END_ONE if n_returns == 1 else mh.END_BOTH, req.return_in,
                      mh.PROV_DRAWING if req.return_in else mh.PROV_NOT_SUPPLIED)
    return mh.mat_bar_geometry(size, main_in, ends)


def fabricate(req: EdgeRequirement, form: str) -> list[EdgePiece]:
    """Resolve the requirement into rows for the given form. Never picks a form."""
    form = str(form or FORM_STRAIGHT)
    if form not in FORMS:
        raise ValueError(f"edge fabrication form {form!r} not in {FORMS}")
    n2 = 2 * req.per_side
    intent = req.describe()
    runs = (("long run", req.long_run_in), ("short run", req.short_run_in))

    if form in (FORM_STRAIGHT, FORM_UNRESOLVED, FORM_CORNER_L):
        flag = ""
        if form == FORM_UNRESOLVED or (form == FORM_STRAIGHT and req.continuity == CONT_REQUIRED):
            flag = ("edge fabrication form not known: drawing requires corner continuity but U / lapped L / "
                    "corner bars were not chosen; runs shown straight, corner pieces NOT generated")
        pieces = [EdgePiece(role, n2, "Str", "", run, None, None, None,
                            f"{intent}; {'form unresolved' if flag else form}", flag)
                  for role, run in runs]
        if form == FORM_CORNER_L:
            r = req.return_in
            if r is None:
                pieces.append(EdgePiece("corner", 4 * req.per_side, "L", "8", 0.0, None, None, None,
                                        f"{intent}; corner L bars, legs unresolved", _return_flag(req)))
            else:
                geo = _bent(req.size, r, 1, req)
                pieces.append(EdgePiece("corner", 4 * req.per_side, geo.shape, geo.bend_type, geo.length_in,
                                        geo.leg_a_in, geo.leg_b_in, None,
                                        f"{intent}; corner L {fmt_inches(r)} x {fmt_inches(r)}, "
                                        f"one per bar per corner", _return_flag(req)))
        return pieces

    n_ret = 2 if form == FORM_U else 1
    out = []
    for role, run in runs:
        geo = _bent(req.size, run, n_ret, req)
        how = ("returns both ends" if n_ret == 2 else "one return, alternating ends so each corner laps")
        cut = f"; cut {fmt_inches(geo.length_in)}" if req.return_in else ""
        out.append(EdgePiece(role, n2, geo.shape, geo.bend_type, geo.length_in, geo.leg_a_in, geo.leg_b_in,
                             geo.leg_g_in, f"{intent}; {form}: {how}{cut}", _return_flag(req)))
    return out
