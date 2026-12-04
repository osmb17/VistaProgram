"""
Keep calculator-derived values honest after a human corrects a source field.

Track B7 made source fields (BarMark, BarSize, Quantity, Spacing, Location,
Description) human-editable and left everything the calculator derives from
them read-only. That was the safe call, but it left a gap: correcting a bar's
SIZE changed the inputs to the bend deduction without changing the deduction,
so the exported cut length could disagree with the bar it belongs to.

WHAT ACTUALLY DEPENDS ON WHAT
-----------------------------
Tracing src/rebar_calculator.py, a final row's derived values come from:

    cut_raw   = A (+ B, + G depending on shape)     <- dimensions only
    jip       = _bend_reduction_inches(bar_size, bend_chart_type)
    cut_final = cut_raw - jip

So of the six correctable fields, only **BarSize** reaches a derived value,
and only through the bend deduction. Quantity, BarMark, Location, Description
and Spacing change nothing downstream — quantity is a multiplier on the row,
not an input to its geometry.

That makes the honest scope of this module small and exact: recompute the bend
deduction and the fabricator cut length, using the SAME engine functions the
pipeline used, and leave every other value alone. Nothing here re-derives
geometry or re-runs extraction.

A straight bar (bend chart type 0) has a zero deduction at every bar size, so
correcting the size of a straight bar legitimately changes nothing.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from .cage_engine import (FAMILY_NOT_MODELLED_TOKEN, SHOP_DEFAULT_TOKEN, TRANSVERSE_UNRESOLVED_TOKEN,
                          UNMODELLED_SHAPE_TOKEN)
from .rebar_calculator import (
    MARKUP_TOKEN,
    _bend_reduction_inches,
    _estimate_stirrup_90_bend_count,
    _estimate_truss_bend_count,
    _format_inches_with_step,
    _length_text_to_inches,
)

# Derived columns this module may rewrite. Deliberately short: these are the
# only values a source-field correction can legitimately move.
RECALCULABLE_FIELDS = ("JipDeduction", "FabricatorCutLength", "CutLengthFinal")

# Correcting any other source field cannot change a derived value, so there is
# nothing to recompute and we must not touch the row.
FIELDS_THAT_AFFECT_DERIVED = ("BarSize",)


def _cell(row: Dict[str, Any], key: str) -> str:
    v = str(row.get(key, "") or "").strip()
    return "" if v.lower() == "nan" else v


def bend_deduction_inches(row: Dict[str, Any]) -> float:
    """
    The JIP bend deduction for a row, via the engine's own table.

    Mirrors the pipeline's treatment of the two multi-bend families: stirrup
    tables are per 90-degree bend and truss reductions are per repeated
    pattern, so both are multiplied by the same estimated counts the
    calculator uses.
    """
    bend_type = _cell(row, "BendChartType")
    if not bend_type or bend_type.upper() == "SPI":
        # Spiral cut length needs full turn geometry; the pipeline skips the
        # generic bend table there and so do we.
        return 0.0
    jip = _bend_reduction_inches(_cell(row, "BarSize"), bend_type)
    if jip <= 0:
        return 0.0
    if bend_type == "stirrup_per_90":
        jip *= _estimate_stirrup_90_bend_count(
            location=row.get("Location"), description=row.get("Description"))
    elif bend_type == "truss":
        jip *= _estimate_truss_bend_count(
            location=row.get("Location"), description=row.get("Description"))
    return jip


def recompute_derived(row: Dict[str, Any]) -> Dict[str, str]:
    """
    Derived values implied by this row's CURRENT source values.

    Returns only fields whose value actually changes, so a caller can tell
    "nothing moved" from "these three moved". Returns {} when the row lacks
    what the computation needs — a missing estimated cut length means we
    cannot subtract a deduction from anything, and inventing one would be
    worse than leaving the row as extracted.
    """
    # A deliberately withheld cut length is never derived, whoever calls this.
    # The guard sits here, at the computation, so no caller can bypass it, and
    # returns {} rather than blanks: blanks would be persisted as system-owned
    # overrides on an ordinary bar-size correction.
    if _cut_length_withheld(row):
        return {}

    raw_text = _cell(row, "EstimatedCutLength") or _cell(row, "CutLengthRaw")
    cut_raw_in = _length_text_to_inches(raw_text)
    if cut_raw_in is None or cut_raw_in <= 0:
        return {}

    jip_in = bend_deduction_inches(row)
    cut_final_in = max(0.0, cut_raw_in - jip_in)

    proposed = {
        "JipDeduction": _format_inches_with_step(jip_in, step_in=0.25) if jip_in > 0 else "0-0",
        "FabricatorCutLength": _format_inches_with_step(cut_final_in, step_in=0.25) if cut_final_in > 0 else "",
    }
    proposed["CutLengthFinal"] = proposed["FabricatorCutLength"]

    # Compare by measured length, not by formatting. The pipeline writes
    # "10ft 0in" while the formatter emits "10-0"; a string comparison would
    # call every row changed and rewrite cut lengths that never moved.
    changed: Dict[str, str] = {}
    for key, value in proposed.items():
        if not value:
            continue
        was, now = _length_text_to_inches(_cell(row, key)), _length_text_to_inches(value)
        if was is not None and now is not None:
            if abs(was - now) < 1e-6:
                continue
        elif _cell(row, key) == value:
            continue
        changed[key] = value
    return changed


def recalculate_after_correction(
    row: Dict[str, Any], corrected_fields: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    """
    Derived values to refresh after a human corrected `corrected_fields`.

    Returns {} unless a corrected field can actually reach a derived value.
    This guard is the point: a quantity fix must never quietly rewrite a cut
    length, because that would look like the engine second-guessing a
    correction it had no business touching.
    """
    if corrected_fields is not None:
        if not any(f in FIELDS_THAT_AFFECT_DERIVED for f in corrected_fields):
            return {}
    return recompute_derived(row)


# Longest stock bar: a single fabricated bar cannot be longer than a 60ft mill length.
MAX_BAR_LENGTH_IN = 720.0
REVISION_PENDING_TOKEN = "customer_revision_cut_length_pending"

_FT_IN_DASH = re.compile(r"(\d+)\s*-\s*(\d+(?:\.\d+)?)")
_FT_IN_WORDS = re.compile(r"(?:(\d+(?:\.\d+)?)\s*(?:ft|')\s*)?(?:(\d+(?:\.\d+)?)\s*(?:in|\"))?")


def parse_revised_length(text: Any) -> float:
    """
    Inches for a length a person typed, or ValueError saying why it is unusable.

    Stricter than the extraction parser on purpose: that one recovers what it can
    from drawing text; this one guards a value that replaces the drawing. A whole
    string must be a length ("4-0", "4ft 0in", "4' 0\"", "48in", "48"), inches
    beside feet must be under 12, and the bar must fit a 60ft stock length.
    """
    t = str(text or "").strip().lower()
    if not t:
        raise ValueError("length is empty")
    ft = inch = None
    m = _FT_IN_DASH.fullmatch(t)
    if m:
        ft, inch = float(m.group(1)), float(m.group(2))
    else:
        m = _FT_IN_WORDS.fullmatch(t)
        if m and (m.group(1) or m.group(2)):
            ft = float(m.group(1)) if m.group(1) else None
            inch = float(m.group(2)) if m.group(2) else 0.0
        else:
            try:
                inch = float(t)                       # bare number = inches
            except ValueError:
                raise ValueError(f"{text!r} is not a length (use 4-0, 4ft 0in or 48in)") from None
    if ft is not None and inch >= 12:
        raise ValueError(f"{text!r}: inches beside feet must be under 12")
    total = (ft or 0.0) * 12.0 + inch
    if not (total > 0):
        raise ValueError(f"{text!r}: a bar length must be greater than zero")
    if total > MAX_BAR_LENGTH_IN:
        raise ValueError(f"{text!r}: longer than a 60ft stock bar")
    return total


# Cut-length columns a revised bar length can move. A revision never touches the
# bend chart, dims or shape: those describe the drawn bar, and a different bend
# is a different bar that has to be detailed, not typed in.
CUT_LENGTH_FIELDS = ("CutLength", "CutLengthRaw", "CutLengthFinal",
                     "EstimatedCutLength", "FabricatorCutLength")


# The fields something could cut steel from. EstimatedCutLength is deliberately
# absent: on a restricted row it is the labelled estimate, never a cut length.
FABRICATION_FIELDS = ("CutLength", "CutLengthRaw", "CutLengthFinal", "FabricatorCutLength")
ESTIMATE_LABEL = "ESTIMATE / NOT FOR FABRICATION"


def _is_straight(row: Dict[str, Any]) -> bool:
    """No bends to deduct or develop: a straight bar's cut length is its length."""
    shape = _cell(row, "BarShape").lower()
    chart = _cell(row, "BendChartType").lower()
    return shape in ("", "straight") and chart in ("", "0", "straight")


# PR #11 (cage ring-lap safety) withholds a ring's cut length under this token
# when no lap is stated or verified. It is listed here as a string so either
# merge order is safe: without it, a BarSize correction on that ring would
# recompute CutLengthFinal from the stored estimate.
RING_LAP_UNCONFIRMED_TOKEN = "ring_lap_unconfirmed"
# PR #18 (rectangular cages): a vertical or tie whose cut length is built on an
# unaccepted markup, a dimension deferred to a missing detail, or an otherwise
# UNRESOLVED dimension (src/rect_cage_engine.UNVERIFIED_DIMENSION_TOKEN). A new
# length does not verify those dimensions, so a revision must not release it.
UNVERIFIED_DIMENSION_TOKEN = "unverified_dimension"

# NeedsReviewReason tokens meaning the pipeline withheld the cut length on purpose.
# TRANSVERSE_UNRESOLVED_TOKEN (PR #17): a circular cage ring row emitted with no
# count or length because its tie note is unreadable; it is withheld steel too.
# FAMILY_NOT_MODELLED_TOKEN (cage family completeness): a second bar family the
# engine cannot build, or an engine row read from a mix of families. A revised
# length does not split the families, so it stays withheld.
# ENGINEERING_CONFLICT_TOKEN (src/cage_investigator.py): a sanity check found the row's
# geometry impossible or its evidence in conflict; acknowledging the question does not
# answer it, so the cut stays withheld.
ENGINEERING_CONFLICT_TOKEN = "engineering_conflict"
# Since 2026-11-11 the one list lives in src/fabrication_gate.py (cage AND generic
# withholding tokens); this name is kept for callers. Every constant above is in it
# (tests/test_fabrication_gate.py checks).
from .fabrication_gate import RESTRICTION_TOKENS as _GATE_TOKENS, restriction as _gate_restriction, tokens_of  # noqa: E402
WITHHELD_CUT_LENGTH_TOKENS = tuple(sorted(_GATE_TOKENS))


def _cut_length_withheld(row: Dict[str, Any]) -> bool:
    """True when the pipeline deliberately withheld this row's cut length.

    Such a row can LOOK straight (PR #3 writes an unmodelled J-hook vertical as
    a `Str` row with BarShape "straight"), so `_is_straight` alone would turn a
    revised length into its cut length and ship a straight bar with no hook.

    The withholding tokens live in NeedsReviewReason (cage_engine.
    UNMODELLED_SHAPE_TOKEN / SHOP_DEFAULT_TOKEN, rebar_calculator.MARKUP_TOKEN).
    NeedsReview itself is not a safe signal: "Accept flagged" clears it while
    the bend is still undetailed.
    """
    # All three stay withheld after a revision (engineering decision, 2026-11-05):
    # a new length does not detail an unmodelled bend, accept a shop default,
    # or turn handwritten markup into drawing evidence.
    return _gate_restriction(_cell(row, "NeedsReviewReason")) is not None


def fabrication_restricted(row: Dict[str, Any]) -> bool:
    """Fabrication approval state, separate from review state.

    True while the row carries a withholding token. "Accept flagged" clears
    NeedsReview (the uncertainty is acknowledged) but never the token, and a
    Revise can only change Length, never geometry or bend rules, so neither
    releases the row for cutting.
    """
    return _cut_length_withheld(row)


def withheld_override_fields(row: Dict[str, Any], overrides: Optional[Dict[str, Any]] = None) -> frozenset:
    """Derived fields whose STORED overrides must not be served for this row.

    `row` is the pipeline's own row (barlist.csv). Before PR #9 a Revise of a
    withheld row stored the revised length in every cut-length column; those
    override rows outlive any code change. Every output that merges overrides
    drops these fields so a stale value is never fabricated from. Nothing in
    the database is changed.

    NeedsReviewReason when the row's stored reason override (``overrides``: that
    row's {field: new value}) drops a restriction token the pipeline wrote. The
    gate reads the reason. Before the row editor refused the field (PATCH /rows),
    an override could set it to "" and a held row's stored cut was served as
    cut-ready; those override rows outlive the code change. A reason edit that
    keeps every restriction (a customer revision appends its pending token) is
    served as before.

    The cut-length fields are in the API's DERIVED_FIELDS, which the row editor
    refuses too, so no human resolution is hidden by this.

    DimB only on a straight row, where it is the bar length restated. On a bent
    row DimB is a drawn leg and is served as usual.
    """
    always = set()
    if overrides and "NeedsReviewReason" in overrides:
        kept = set(tokens_of(overrides.get("NeedsReviewReason")))
        pipeline_restrictions = set(tokens_of(_cell(row, "NeedsReviewReason"))) & _GATE_TOKENS
        if not pipeline_restrictions <= kept:
            always.add("NeedsReviewReason")
    if not _cut_length_withheld(row):
        if any(tok in _cell(row, "NeedsReviewReason") for tok in ("clearance_approved", "value_approved")):
            # Released by a reviewer approval (src/clearance_approval.py: an end clearance,
            # spiral finishing turns or rack-brace legs):
            # every length on the row is the engine's recalculation. A derived override
            # stored while the row was withheld must not replace it.
            return frozenset(set(CUT_LENGTH_FIELDS) | {"DimB"} | always)
        return frozenset(always)
    fields = set(FABRICATION_FIELDS) | always   # the estimate is still served
    if _is_straight(row):
        fields.add("DimB")
    return frozenset(fields)


# Inputs the cut length is calculated from that the row editor can change and
# nothing recalculates (BarSize is recalculated: recalculate_after_correction).
GEOMETRY_EDIT_FIELDS = ("DimA", "DimB", "DimC", "DimG", "BendChartType")
GEOMETRY_EDITED_TOKEN = "geometry_edited_not_recalculated"


_STRAIGHT_CHART = {"", "0", "0.0", "str", "straight"}


def _same_value(field: str, a: Any, b: Any) -> bool:
    """Same geometry, however it is written: a leg compares by length ("10ft 0in" =
    "10-0"), the bend type by number, with every straight spelling equal."""
    sa, sb = _cell({"v": a}, "v").lower(), _cell({"v": b}, "v").lower()
    if sa == sb:
        return True
    if field == "BendChartType":
        if sa in _STRAIGHT_CHART and sb in _STRAIGHT_CHART:
            return True
    elif field.startswith("Dim"):
        ia, ib = _length_text_to_inches(sa), _length_text_to_inches(sb)
        if ia is not None and ib is not None:
            return abs(ia - ib) < 1e-6
    try:
        return float(sa) == float(sb)          # "2" vs "2.0" from a CSV round trip
    except ValueError:
        return False


def _approved(row: Dict[str, Any]) -> bool:
    return any(tok in _cell(row, "NeedsReviewReason") for tok in ("clearance_approved", "value_approved"))


def geometry_edited(row: Dict[str, Any], overrides: Optional[Dict[str, Any]]) -> bool:
    """True when a stored override changes a leg or the bend type of the pipeline's
    row (``row``), or the size of an approved row (whose lengths are the engine's
    recalculation for the approved size; a derived override is never served there).
    The row's cut was calculated for the old geometry, so it must not be served as a
    fabrication cut: the caller adds GEOMETRY_EDITED_TOKEN to the served reason and
    the gate withholds the cut (the estimate stays)."""
    ovs = overrides or {}
    fields = GEOMETRY_EDIT_FIELDS + (("BarSize",) if _approved(row) else ())
    for f in fields:
        if f not in ovs or _same_value(f, ovs[f], row.get(f, "")):
            continue
        if f == "DimB" and _is_straight({**row, **ovs}):
            # On a straight bar DimB restates the length. Blank, or equal to the cut
            # served with it (a revision writes the pair), it describes the same bar.
            cut = ovs.get("CutLengthFinal", row.get("CutLengthFinal", ""))
            if not _cell(ovs, "DimB") or _same_value("DimB", ovs["DimB"], cut):
                continue
        return True
    return False


def with_geometry_edit_token(reason: Any) -> str:
    text = _cell({"v": reason}, "v")
    return text if GEOMETRY_EDITED_TOKEN in text else f"{text} {GEOMETRY_EDITED_TOKEN}".strip()


def derived_after_revision(
    row: Dict[str, Any], revised_fields: Dict[str, Any],
) -> Dict[str, str]:
    """
    Derived values after a CUSTOMER REVISION changed the bar length.

    `row` already carries the revised values (row["Length"] is the new length);
    `revised_fields` maps each revised field to {"old_value", "new_value"}, so
    revised_fields["Length"]["old_value"] is the length the drawing produced.

    Returns {field: new_value} for every derived column that must change. Each
    returned value is stored as a system-derived override (never a human edit)
    and appears on the export's Changes sheet beside the generated value.

    The contract that matters: after a revision, no cut length on this row may
    still describe the OLD bar. Either it describes the revised bar exactly, or
    it is blanked (and NeedsReview set) so nobody cuts from a stale number.
    """
    if "Length" not in revised_fields:
        return {}
    new_len_in = parse_revised_length(_cell(row, "Length"))    # the API validated it first
    present = [f for f in CUT_LENGTH_FIELDS if f in row]

    if _cut_length_withheld(row):
        # A restricted row: the customer's length becomes the best ESTIMATE, but a
        # length alone does not detail a bend, accept a shop default or verify
        # markup, so every fabrication field stays blank and the token stays.
        out = {f: "" for f in present if f in FABRICATION_FIELDS and _cell(row, f)}
        if _is_straight(row) and _cell(row, "DimB"):
            out["DimB"] = ""                    # on a straight row DimB is the length restated
        estimate = _format_inches_with_step(new_len_in, step_in=0.25)
        if _length_text_to_inches(_cell(row, "EstimatedCutLength")) != new_len_in:
            out["EstimatedCutLength"] = estimate
        reason = _cell(row, "NeedsReviewReason")
        if REVISION_PENDING_TOKEN not in reason:
            out["NeedsReviewReason"] = f"{reason} {REVISION_PENDING_TOKEN}".strip()
        out["NeedsReview"] = "True"
        return out

    if not _is_straight(row):
        # Hooks, bends and legs were detailed for the drawn bar; a new length
        # does not say how they change. Blank every stale cut length and send
        # the row to engineering rather than guess a development length.
        out = {f: "" for f in present if _cell(row, f)}
        reason = _cell(row, "NeedsReviewReason")
        if REVISION_PENDING_TOKEN not in reason:
            out["NeedsReviewReason"] = f"{reason} {REVISION_PENDING_TOKEN}".strip()
        out["NeedsReview"] = "True"
        return out

    # Straight bar: no bends to deduct, so the cut length IS the revised length.
    cut = _format_inches_with_step(new_len_in, step_in=0.25)
    out = {f: cut for f in present if _length_text_to_inches(_cell(row, f)) != new_len_in}
    # A straight engine row also shows its length as bend-chart leg B; leave a
    # B that described the drawn bar and it would contradict the revision.
    old_in = _length_text_to_inches(str((revised_fields["Length"] or {}).get("old_value") or ""))
    if "DimB" in row and old_in is not None and _length_text_to_inches(_cell(row, "DimB")) == old_in:
        out["DimB"] = cut
    return out
