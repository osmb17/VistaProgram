"""
Shop rules for a cage's SHAPE: what the shop builds when the drawing does not
say whether a member is round or rectangular.

Same model as the ring-lap registry (src/ring_lap.py): a rule is not a drawing
fact, it never overrides a printed value, and it records who stated it, when,
and where that statement lives. One difference: a rule here also records
whether the statement has been confirmed in writing by the estimator. Until it
has, every row built under the rule is shown with its estimate and WITHHELD
(``cage_engine.SHOP_RULE_UNCONFIRMED_TOKEN``); the rule turns a whole-cage
refusal into rows a detailer can review, it does not release a cut.

The registered rule: a member the drawing itself labels a pole base, drawn as
an elevation only (one printed width, no plan or section, nothing stating the
section), is built as a round cage. It does not apply when the drawing states
or shows the section.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROUND = "round"
SHAPE_FIELD = "cage_shape"
RING_COUNT_FIELD = "ring_count"


@dataclass(frozen=True)
class ShopShapeRule:
    """One stated shop practice for the shape of a cage the drawing leaves open."""
    rule_id: str
    stated_by: str
    stated_on: str                 # ISO date
    source: str                    # where the statement lives
    shape: str
    label_pattern: str             # what the drawing's own label must say
    cover_each_side_in: float      # ring OD = printed width less this, each side, when no cover is printed
    confirmed_in_writing: bool = False
    confirmed_by: str = ""
    open_questions: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not (self.rule_id and self.stated_by and self.stated_on and self.source):
            raise ValueError("a shop shape rule needs rule_id, stated_by, stated_on and source")
        if self.confirmed_in_writing and not self.confirmed_by:
            raise ValueError("a confirmed shop shape rule names who confirmed it")

    def label(self) -> str:
        status = (f"confirmed by {self.confirmed_by}" if self.confirmed_in_writing
                  else "not yet confirmed in writing by the estimator")
        return f"shop rule {self.rule_id} (stated by {self.stated_by}, {self.stated_on}; {status})"

    def record(self) -> Dict[str, Any]:
        """What travels with the cage: enough to show where the shape came from."""
        return {"rule_id": self.rule_id, "shape": self.shape, "stated_by": self.stated_by,
                "stated_on": self.stated_on, "source": self.source, "confirmed": self.confirmed_in_writing,
                "confirmed_by": self.confirmed_by or None, "cover_each_side_in": self.cover_each_side_in,
                "label": self.label(), "open_questions": list(self.open_questions)}


# Stated 2026-11-20 by the shop owner, relaying the estimator: "a pole base is
# always round"; ring OD is the printed width less 3" cover each side; "the
# first ring goes to 0 and then start counting from there". Not yet in writing
# from the estimator, so confirmed_in_writing stays False.
SHOP_SHAPE_RULES: Tuple[ShopShapeRule, ...] = (
    ShopShapeRule(
        rule_id="VISTA-POLE-BASE-ROUND-001",
        stated_by="Vista Steel owner, relaying the estimator",
        stated_on="2026-11-20",
        source="owner's answers of 2026-11-20 on an elevation-only pole base example (private review notes)",
        shape=ROUND,
        label_pattern=r"\bpole\s+bases?\b",
        cover_each_side_in=3.0,
        open_questions=(
            "is a pole base always a round cage when the drawing shows only an elevation?",
            "is the ring OD the printed width less 3\" each side when no cover is printed?",
            "do ties printed as a count near the top of the footing add to the spaced rings, "
            "or do they include the ring at 0?",
        ),
    ),
)

# Text that states the section. Read from the label and the drawing notes; a
# width x depth pair is read only from the label and the width reading itself
# (a note such as an anchor-bolt size also has an "x").
_RECT_WORD_RE = re.compile(r"\b(?:square|rectangular|rectangle|rect\.?|sq\.?)(?![\w.]*\s*(?:ft|feet|in|inch))(?!\w)", re.I)
_ROUND_WORD_RE = re.compile(r"\b(?:round|circular|cylindrical)\b", re.I)
_W_X_D_RE = re.compile(r"\d\s*(?:\"|''|'|in\.?|ft\.?)?\s*(?:-\s*\d+\s*\"?)?\s*[x×]\s*\d", re.I)
_SECTION_VIEW_RE = re.compile(r"\b(?:plan|section|sect\.?)\b", re.I)


def _text(v: Any) -> str:
    if isinstance(v, dict):
        return str(v.get("verbatim") or v.get("value") or "").strip()
    return str(v or "").strip()


def _has_reading(v: Any) -> bool:
    """A dimension slot the reader filled, or for which it kept candidates."""
    if isinstance(v, dict):
        return bool(_text(v) or [c for c in v.get("candidates") or [] if c])
    return bool(_text(v))


def _views(params: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for key in ("section_width", "section_depth", "cage_length"):
        v = params.get(key)
        if isinstance(v, dict):
            out += [str(v.get("evidence_view") or ""), str(v.get("source_ref") or "")]
    for key in ("height_chain", "longitudinal_bars", "ties"):
        out += [str(e.get("evidence_view") or "") for e in params.get(key) or [] if isinstance(e, dict)]
    return [t for t in out if t.strip()]


def pole_base_round_rule(params: Dict[str, Any],
                         rules: Optional[Iterable[ShopShapeRule]] = None) -> Tuple[Optional[ShopShapeRule], str]:
    """(rule, "") when a rectangular-cage read is an elevation-only pole base the
    shop rule covers; otherwise (None, why).

    Applies only when ALL hold, each read from the drawing's own text:
      * the member's label says what the rule is about ("POLE BASE");
      * one width is printed and no depth: the section is not dimensioned;
      * no text states the section (square / rectangular / a W x D size), and
        none states it round (then the shape is a drawing fact, not a rule);
      * no reading comes from a plan or section view.
    """
    label = str(params.get("structure_label") or "")
    rule = next((r for r in (SHOP_SHAPE_RULES if rules is None else rules)
                 if re.search(r.label_pattern, label, re.I)), None)
    if rule is None:
        return None, "the drawing does not label the member a pole base"
    if not _has_reading(params.get("section_width")):
        return None, "no width is printed for the member"
    if _has_reading(params.get("section_depth")):
        return None, f"the drawing prints a section depth ({_text(params.get('section_depth')) or 'candidates'})"
    notes = [str(n) for n in (params.get("notes") or []) + (params.get("cover_notes") or []) if n]
    width = params.get("section_width")
    width_texts = [_text(width)] + ([str(width.get("source_ref") or "")] if isinstance(width, dict) else [])
    for t in [label] + notes + width_texts:
        m = _RECT_WORD_RE.search(t)
        if m:
            return None, f"the drawing states a rectangular section (\"{t.strip()}\")"
        if _ROUND_WORD_RE.search(t):
            return None, f"the drawing states the shape itself (\"{t.strip()}\")"
    for t in [label] + width_texts:
        if _W_X_D_RE.search(t):
            return None, f"the drawing states a rectangular section (\"{t.strip()}\")"
    for t in _views(params):
        if _SECTION_VIEW_RE.search(t):
            return None, f"a plan or section view was read (\"{t.strip()}\")"
    return rule, ""


_BAND_WORD_RE = re.compile(r"\b(?:within|top|bottom|bot\.?|first|last)\b", re.I)
_SPACED_RE = re.compile(r"@|\bO\.?\s*C\b|\bon\s+cent", re.I)


def counted_tie_bands(ties: Any) -> Tuple[int, List[str]]:
    """Ties the drawing prints as a COUNT in a band, with no spacing of their own
    ("(3) #3 TIES WITHIN 6\" OF TOP OF FOOTING"): (total count, the notes).

    The count is the printed number; where in the band the ties sit is not read."""
    from .param_solver_bridge import _stated_count
    total, notes = 0, []
    for e in ties or []:
        if not isinstance(e, dict):
            continue
        text = str(e.get("verbatim") or "").strip()
        if not text or _SPACED_RE.search(text) or not _BAND_WORD_RE.search(text):
            continue
        n = _stated_count({"verbatim": text})      # the printed note only, never the paraphrase
        if n:
            total += int(n)
            notes.append(text)
    return total, notes


def round_cage_dims(params: Dict[str, Any], rect_dims: Dict[str, Any], rule: ShopShapeRule) -> Dict[str, Any]:
    """Circular-cage solver dims for a rectangular-cage read the rule covers.

    Nothing is re-read by a model: the same printed readings are passed to the
    circular bridge. The printed width is the diameter of the concrete; the
    bar and tie callouts are the verticals and the rings. The depth is the
    printed cage length, or the run the engine's own pedestal -> footing link
    derives from the printed height parts (UNRESOLVED: a derived extent never
    releases a cut). The cover is passed only when the drawing prints one (the
    rectangular bridge's component-scoped reading); otherwise the contract
    labels the rule's cover (cage_engine.apply_shape_rule).
    """
    from .param_solver_bridge import params_to_solver_dims
    circ: Dict[str, Any] = {
        "structure_label": params.get("structure_label") or "",
        "hole_diameter": params.get("section_width"),
        "cage_depth": params.get("cage_length") or "",
        "vertical_bars": params.get("longitudinal_bars") or [],
        "rings": params.get("ties") or [],
    }
    for key in ("top_clear", "bottom_clear", "notes", "_markup_notes"):
        if params.get(key) not in (None, "", []):
            circ[key] = params[key]
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", circ)
    prov = dims.setdefault("_provenance", {})
    ev = dims.setdefault("_evidence", {})
    rprov = rect_dims.get("_provenance") or {}
    rev = rect_dims.get("_evidence") or {}

    if "vert_count" not in dims and rect_dims.get("long_count") not in (None, ""):
        dims["vert_count"], prov["vert_count"] = rect_dims["long_count"], rprov.get("long_count", "OBSERVED")
    if rprov.get("cover_in"):
        prov["cover_in"] = rprov["cover_in"]
        if "cover_in" in rect_dims:
            dims["cover_in"] = rect_dims["cover_in"]
        if rev.get("cover_in"):
            ev["cover_in"] = rev["cover_in"]
        auth = (rect_dims.get("_authority") or {}).get("cover_in")
        if auth:
            dims.setdefault("_authority", {})["cover_in"] = auth

    if "cage_depth_ft" not in dims:
        derived = _derived_depth(rect_dims)
        if derived:
            dims["cage_depth_ft"], prov["cage_depth_ft"] = round(derived[0] / 12.0, 4), "UNRESOLVED"
            ev["cage_depth_ft"] = derived[1]

    banded, band_notes = counted_tie_bands(params.get("ties"))
    record = rule.record()
    if banded:
        record["counted_tie_bands"] = {"count": banded, "notes": band_notes}
    dims["_shop_shape_rule"] = record
    return dims


def _derived_depth(rect_dims: Dict[str, Any]) -> Optional[Tuple[float, str]]:
    """(overall height in inches, how it was derived) from the printed height
    parts, through the engine's own pedestal -> footing link; None when the
    parts are missing, are not exact, or two routes disagree."""
    if str(rect_dims.get("supporting_footing") or "") != "footing below":
        return None
    prov = rect_dims.get("_provenance") or {}
    parts = ("pedestal_top_above_grade_in", "footing_bottom_below_grade_in", "footing_top_below_grade_in",
             "footing_thickness_in")
    if any(prov.get(p) == "UNRESOLVED" for p in parts if p in rect_dims or p in prov):
        return None
    from vistadetail.engine import pedestal_link as pl
    ref = pl.make_refs(link=pl.LINK_FOOTING, source=pl.SRC_DRAWING,
                       top_above_grade_in=rect_dims.get("pedestal_top_above_grade_in", 0.0),
                       footing_bottom_below_grade_in=rect_dims.get("footing_bottom_below_grade_in", 0.0),
                       footing_top_below_grade_in=rect_dims.get("footing_top_below_grade_in", 0.0),
                       footing_thickness_in=rect_dims.get("footing_thickness_in", 0.0),
                       bottom_basis=rect_dims.get("footing_bottom_basis", pl.BASIS_NOT_SELECTED))
    run = pl.derive_vertical_run(ref) if ref is not None else None
    if run is None or run.conflict or not run.overall_in:
        return None
    chain = "; ".join(f"{c.get('verbatim')} ({str(c.get('field') or '').removesuffix('_in').replace('_', ' ')})"
                      for c in rect_dims.get("_height_chain") or [] if isinstance(c, dict))
    return float(run.overall_in), (f"no single cage height is printed; {run.overall_in:g}\" overall is derived "
                                   f"from the printed parts: {chain or run.explain()}")
