"""
Fabrication eligibility: ONE final check for every PRO-generated row, cage or generic.

PRO has two calculation paths. The Classic cage engine (src/cage_engine.py,
src/rect_cage_engine.py) withholds a cut length through ``fabrication_withheld``;
the generic calculator (src/rebar_calculator.py) withholds through
``_open_length`` / review tokens. Each path enforced its own list, and the API's
approval state (src/derived_recalc.fabrication_restricted) knew only the cage
list. When the cage engine refused a cage, the generic calculator could handle
the same extraction and release a cut length its own review tokens said was
unsupported (multi-provider pilot 2026-11-11, UCSB pole base: a #3 tie with no
drawn shape released as a straight 9'-0"; a printed 66" vertical released while a
PDF comment on the sheet disputes it with 48").

The rules, by reason token in NeedsReviewReason. A row carrying any of them is
fabrication-RESTRICTED: no field a shop could cut from (CutLength, CutLengthRaw,
CutLengthFinal, FabricatorCutLength, and DimB on a straight row, where it restates
the length) may hold a value. The drawn ``Length``, the labelled
``EstimatedCutLength``, quantity, size, shape, legs, evidence and questions are
kept: a restricted row is partial, not deleted.

  1. Engineering conflict / disputed dimension — the value has competing
     authority and nobody has resolved it. An annotation never overrides a
     printed dimension, and a printed dimension it disputes is not cut-ready.
  2. Uncertain shape — the bar's shape, bend or legs are not established, so no
     length describes the bar that would be bent.
  3. Missing or unsupported geometry — the dimension the length is built from is
     unverified, a shop default, a placeholder, or not on the drawing.

``REVISION_PENDING`` is not a restriction by itself: it marks a customer revision
on a row that is already restricted, or on a bent row whose cut was blanked.

Nothing here computes a length; it only decides whether an existing one may be
used for fabrication. Release needs the restriction resolved at its source
(a re-read, a detailed bend, or an engineering decision), never Accept.
"""
from __future__ import annotations

import re
from typing import Any, Dict, FrozenSet, Iterable, List, Optional

# 1. Engineering conflict / disputed dimension
CONFLICT_TOKENS: Dict[str, str] = {
    "engineering_conflict": "Engineering Investigator found the row's facts in conflict",
    "pdf_comment_pending": "a PDF comment disputes this row's printed length; the printed value stands "
                           "but is not cut-ready until its authority is resolved",
    "markup_not_drawing_evidence": "the length comes from handwritten/markup text, not the drawing",
    "unverified_dimension": "a dimension the cut is built from is unverified, conflicting or deferred",
    "possible_cage_duplicate": "the row may be a second read of bars a partly withheld cage already lists; "
                               "it is not cut-ready until a reviewer confirms it is separate steel",
}
# 2. Uncertain shape
SHAPE_TOKENS: Dict[str, str] = {
    "transverse_shape_not_drawn": "a tie/hoop/stirrup/ring/spiral with no drawn shape",
    "printed_bend_not_modelled": "the drawing prints a bend the engine does not build",
    "bend_leg_not_dimensioned": "a bent bar with a leg not dimensioned",
    "bend_legs_not_dimensioned": "a bent bar with no leg dimensioned",
    "printed_hook_not_dimensioned": "a printed hook with no hook dimension",
    "tie_end_hooks_not_detailed": "the tie's end hooks are not detailed",
    "tie_end_treatment_in_note": "the tie's ends are governed by a note that was not applied",
    "transverse_unresolved": "the cage's tie note is unreadable or contradictory",
    "family_not_modelled": "a second bar family the engine does not split",
    # The read could not tell the shape (shape_type "unknown") and no leg is drawn: the
    # straight cut is the calculator's assumption (structure dimension - clearance), not a
    # bar on the drawing (owner ruling 2026-12-03, standard-plan curb bars released at 2'-5").
    "shape_and_length_not_drawn": "the read could not tell the bar's shape and no bar dimension is drawn; "
                                  "the straight length is an assumption",
    "shape_not_drawn_straight_assumed": "the read could not tell the bar's shape and no leg is drawn; "
                                        "straight is an assumption",
}
# 3. Missing or unsupported geometry
GEOMETRY_TOKENS: Dict[str, str] = {
    "shop_default_not_on_drawing": "the row exists only because of a shop default",
    "engine_refused": "the engine refused the structure: the row lists what was read, never a cut",
    "ring_lap_unconfirmed": "the ring lap is a placeholder, not on the drawing",
    "shop_rule_unconfirmed": "the row is built under a shop rule the estimator has not confirmed in writing",
    "tie_length_inconsistent_with_section": "the tie length does not fit the section it wraps",
    "symbolic_length_unresolved": "the length is a symbol that was not resolved",
    "run_length_not_on_view": "the dimension the bar runs along is not on this view",
    "quantity_not_on_view": "no quantity is printed for the row on this view; a cut list needs a count",
    "spacing_not_printed": "the count comes from a spacing that is not printed for this bar "
                           "(a default, or a bare inch value in a note)",
    "geometry_edited_not_recalculated": "a reviewer changed a leg or the bend type; the cut length was "
                                        "calculated for the old geometry and is not recalculated from the edit",
    "length_referent_unsupported": "the calculated length comes from a dimension that does not measure this bar "
                                   "(e.g. a plan width for a vertical, an embedment requirement as a length)",
}

RULES: Dict[str, Dict[str, str]] = {
    "engineering_conflict_or_disputed_dimension": CONFLICT_TOKENS,
    "uncertain_shape": SHAPE_TOKENS,
    "missing_or_unsupported_geometry": GEOMETRY_TOKENS,
}
RESTRICTION_TOKENS: FrozenSet[str] = frozenset(t for r in RULES.values() for t in r)
_WHY: Dict[str, str] = {t: why for r in RULES.values() for t, why in r.items()}

# Fields a shop could cut steel from (CSV column names / BarRecord attributes).
FABRICATION_COLUMNS = ("CutLength", "CutLengthRaw", "CutLengthFinal", "FabricatorCutLength")
FABRICATION_ATTRS = ("cut_length", "cut_length_raw", "cut_length_final", "fabricator_cut_length")


_TOKEN_RE = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+")


def tokens_of(reason: Any) -> List[str]:
    """snake_case tokens in a NeedsReviewReason string. Cage rows write
    "printed_bend_not_modelled: the drawing ..." and join reasons with " | "."""
    return _TOKEN_RE.findall(str(reason or ""))


def restriction(reason: Any) -> Optional[Dict[str, Any]]:
    """The rules a NeedsReviewReason string triggers, or None if the row may be cut."""
    toks = set(tokens_of(reason))
    hit = {rule: sorted(toks & set(tokens)) for rule, tokens in RULES.items() if toks & set(tokens)}
    if not hit:
        return None
    return {"rules": sorted(hit), "tokens": sorted(t for ts in hit.values() for t in ts)}


def _straight(shape: Any) -> bool:
    return str(shape or "").strip().lower() in ("", "straight", "str")


def gate_record(bar: Any) -> Optional[Dict[str, Any]]:
    """Apply the gate to one BarRecord (or dict) in place. Returns what was
    withheld ({"rules", "tokens", "withheld": {field: old value}}) or None."""
    g = (lambda k: bar.get(k)) if isinstance(bar, dict) else (lambda k: getattr(bar, k, None))

    def s(k, v):
        if isinstance(bar, dict):
            bar[k] = v
        else:
            setattr(bar, k, v)
    hit = restriction(g("needs_review_reason"))
    if not hit:
        return None
    withheld: Dict[str, Any] = {}
    for f in FABRICATION_ATTRS:
        v = g(f)
        if v not in (None, ""):
            withheld[f] = v
    if withheld and not str(g("estimated_cut_length") or "").strip():
        # keep the number as the labelled estimate, never as a cut length
        s("estimated_cut_length", withheld.get("cut_length_raw") or withheld.get("cut_length_final")
          or withheld.get("fabricator_cut_length") or withheld.get("cut_length"))
    for f in withheld:
        s(f, None)
    if _straight(g("bar_shape")) and str(g("dim_b") or "").strip() and withheld:
        withheld["dim_b"] = g("dim_b")
        s("dim_b", None)
    payload = g("classic_engine_row")
    if isinstance(payload, dict):
        # A cage row: its Length IS the engine's cut length (a generic row's Length is the
        # printed value and stays). Keep it as the labelled estimate, and record the
        # restriction on the engine payload so classic_barlist.json agrees with barlist.csv.
        if str(g("length") or "").strip():
            withheld["length"] = g("length")
            if not str(g("estimated_cut_length") or "").strip():
                s("estimated_cut_length", g("length"))
            s("length", None)
        if not payload.get("fabrication_withheld"):
            payload["fabrication_withheld"] = {
                "token": hit["tokens"][0], "fields": hit["tokens"], "source": "fabrication_gate",
                "why": "; ".join(f"{t}: {_WHY.get(t, '')}" for t in hit["tokens"])}
            payload["needs_review"] = True
            withheld.setdefault("classic_engine_row", "fabrication_withheld set")
    s("needs_review", True)
    return {**hit, "withheld": withheld}


def gate_records(bars: Iterable[Any]) -> List[Dict[str, Any]]:
    """Apply the gate to every row; return one entry per row whose cut was withheld here
    (rows the calculation paths had already withheld are not listed)."""
    out = []
    for i, bar in enumerate(bars):
        res = gate_record(bar)
        if res and res["withheld"]:
            g = (lambda k: bar.get(k)) if isinstance(bar, dict) else (lambda k: getattr(bar, k, None))
            out.append({"row": i, "structure_ref": g("structure_ref"), "bar_mark": g("bar_mark"),
                        "bar_size": g("bar_size"), "quantity": g("quantity"), **res})
    return out


def gate_csv_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """The fabrication view of one barlist.csv row (column names): restricted rows
    lose every cut-length column (and DimB on a straight row). Never mutates ``row``."""
    if not restriction(row.get("NeedsReviewReason")):
        return row
    out = dict(row)
    for c in FABRICATION_COLUMNS:
        if c in out:
            out[c] = ""
    if _straight(out.get("BarShape")) and "DimB" in out:
        out["DimB"] = ""
    return out
