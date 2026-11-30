"""Dane's 2026-10-23 bend-type labels (type 17), from Classic.

Verbatim copy of upstream vistadetail/engine/bend_types.py lines 462-end at the commit in
vistadetail/UPSTREAM_INLET.json. It lives in its own module because Takeoff's bend_types.py
is pinned byte-identical by UPSTREAM_CAGE.json at an older commit and must not change.
Only labels and leg letters move; length, quantity, shape and weight never do.
"""
from __future__ import annotations

from typing import Any


# ---------------------------------------------------------------------------
# Type 17 relabel (Dane Rios, 2026-10-23)
# ---------------------------------------------------------------------------
# Rules still build right-angle bars as type 1 (A, B) and U-bars as type 2
# (A, B, G). Dane's barlists call them differently:
#   * L / right-angle bar          -> type 17, C = long leg, B = short leg,
#                                     D blank   (G Inlet 302: B 1'-0", C 7'-3")
#   * U-bar, tails >= 1'-0"        -> type 17, B and D = tails, C = body
#                                     (G Inlet 400: B 1'-0", C 2'-6", D 1'-0")
#   * U-bar, tails <  1'-0"        -> stays type 2 (A, B, G)
# Out of scope on purpose: L-bars typed 8 (hooked mat bars, junction
# right-angle bars, and the G2 family, whose blank type prints as 8). Dane's
# note moves type 1, so those wait on his call rather than a guess here.
# Only the labels move. The bends are the same 90-degree bends, so the cut
# length, the bend deduction and the weight do not change.

TYPE17_MIN_TAIL_IN = 12.0
_EPS = 1e-6


def _is_l_type1(bar) -> bool:
    """A two-leg right-angle bar still labelled the old way.

    Shape "L" with exactly the A and B legs. Type 1 is what the rules write;
    one draft rule writes its L as type 2, which is the same bar. A hooked bar
    (J or G populated, e.g. box culvert a-bars, the "Hook" e-bar) is a real
    type 1 and is left alone.

    An L written with no bend type is the same right angle (owner 2026-11-20:
    it printed blank, and the app's chart default for it was Type 8, which
    Dane ruled out on 2026-11-10). It relabels to 17 like the rest. An L
    written as Type 8 on purpose (the box culvert field-bent b-bar) is not.
    """
    return (
        (bar.shape or "").strip() == "L"
        and str(bar.bend_type or "").strip() in ("", "1", "2")
        and bar.leg_a_in is not None and bar.leg_b_in is not None
        and bar.leg_c_in is None and bar.leg_d_in is None
        and bar.leg_g_in is None and bar.leg_j_in is None
    )


def _is_long_tail_u(bar) -> bool:
    """A type 2 U-bar whose two tails (A and G) are both 1'-0" or longer.

    A U with no bend type prints as type 2 (the shape default), so it counts.
    """
    bt = str(bar.bend_type or "").strip()
    return (
        (bt == "2" or (not bt and (bar.shape or "").strip() == "U"))
        and bar.leg_a_in is not None and bar.leg_b_in is not None
        and bar.leg_g_in is not None
        and bar.leg_c_in is None and bar.leg_d_in is None and bar.leg_j_in is None
        and min(bar.leg_a_in, bar.leg_g_in) >= TYPE17_MIN_TAIL_IN - _EPS
    )


# Rules whose bars keep their bend type even when the shape would otherwise
# be relabelled to 17 (decisions recorded 2026-10-30):
#   rule_cage_rack_braces  -- the circular-cage (G06) rack brace stays type 2.
#   rule_rect_cage_braces  -- the rectangular-cage rack brace is the same
#                             shop item; kept on type 2 (production behaviour)
#                             until Dane says otherwise.
KEEP_BEND_TYPE_RULES = frozenset({"rule_cage_rack_braces", "rule_rect_cage_braces"})


TYPE17_FORM_UNKNOWN = "bend type 17 form unknown"


def type17_missing_letters(shape: str | None, populated: dict[str, Any]) -> list[str]:
    """Required-letter check for Dane's type 17 (2026-10-23 convention).

    Type 17 carries two layouts and only the bar shape tells them apart:
    an L uses B = short leg, C = long leg with D intentionally blank; a U uses
    B / D = tails and C = body. So D is required only on a U-shaped 17, and
    B and C on either; an L-shaped 17 must also leave D blank (owner
    convention 2026-11-06). Any other shape (blank, "Str", "Hook", a gold row
    with no Shape) names neither form: it is flagged ``TYPE17_FORM_UNKNOWN`` for
    review (owner 2026-11-06), and the form is never inferred from whether D is
    filled. B and C, required by both forms, are still checked; D is not judged.
    Returns warnings (flag only).
    """
    sh = (shape or "").strip()
    out: list[str] = []
    if sh == "L":
        required = ("B", "C")
    elif sh == "U":
        required = ("B", "C", "D")
    else:
        required = ("B", "C")
        out.append(f"{TYPE17_FORM_UNKNOWN}: shape {sh or '(blank)'!r} is neither L nor U; "
                   "review which form this bar is")
    # Callers key legs by BarRow attribute ("leg_b_in") or by letter ("B"); read both.
    legs = {BARROW_LEG_LETTERS.get(a, a): v for a, v in populated.items()
            if v is not None and (a in BARROW_LEG_LETTERS or a in BARROW_LEG_LETTERS.values())}
    missing = [L for L in required if L not in legs]
    if missing:
        who = f"{sh}-bar" if sh in ("L", "U") else "bar"
        return out + [f"bend type 17 {who} missing required col {','.join(missing)}"]
    if sh == "L":
        # An L has two legs: D stays blank (owner convention 2026-11-06). A D on
        # an L-shaped 17 is flagged, never dropped or moved.
        if "D" in legs:
            out.append(f"bend type 17 L-bar must leave D blank (D={legs['D']})")
        # B = short leg, C = long leg (Dane 2026-10-23): a swapped pair is flagged,
        # never corrected. A U has no confirmed ordering (a body may be shorter).
        try:
            if float(legs["B"]) > float(legs["C"]):
                out.append(f"bend type 17 L-bar: B={legs['B']} (short leg) exceeds C={legs['C']} (long leg)")
        except (TypeError, ValueError):
            out.append(f"bend type 17 L-bar: B={legs['B']} / C={legs['C']} not numeric")
    return out


def to_dane_bend_type(bar) -> bool:
    """Relabel *bar* in place to Dane's 2026-10-23 bend types.

    Returns True when the bar was relabelled. Idempotent: a bar already on
    type 17, or one that matches neither pattern, is left exactly as it is.
    Length, quantity and shape are never touched. Bars from
    KEEP_BEND_TYPE_RULES are never relabelled.
    """
    if (getattr(bar, "source_rule", "") or "") in KEEP_BEND_TYPE_RULES:
        return False
    if _is_l_type1(bar):
        a, b = float(bar.leg_a_in), float(bar.leg_b_in)
        # Type 17 orders the legs by length (B short, C long), which loses which
        # leg the rule meant as the foot, the deck leg or the return. Drawings
        # need that, so the rule's order is kept on the bar for them. It is a
        # plain attribute, not a dataclass field: barlists, exports and the
        # approval digests (dataclasses.asdict) never see it.
        bar._l_as_written = (a, b)
        bar.bend_type = "17"
        bar.leg_a_in = None
        bar.leg_b_in = min(a, b)      # short leg
        bar.leg_c_in = max(a, b)      # long leg
        return True
    if _is_long_tail_u(bar):
        a, b, g = float(bar.leg_a_in), float(bar.leg_b_in), float(bar.leg_g_in)
        bar.bend_type = "17"
        bar.leg_a_in = None
        bar.leg_g_in = None
        bar.leg_b_in = a              # first tail
        bar.leg_c_in = b              # body
        bar.leg_d_in = g              # second tail
        return True
    return False


def u_bar_legs(bar) -> tuple[float | None, float | None, float | None]:
    """(tail, body, tail) of a U-bar, whichever way it is labelled.

    Type 17 carries them as B, C, D; type 2 (and the older shapes) as A, B, G.
    For drawing code, so a relabel cannot move a leg on a diagram.
    """
    if str(bar.bend_type or "").strip() == "17":
        return bar.leg_b_in, bar.leg_c_in, bar.leg_d_in
    return bar.leg_a_in, bar.leg_b_in, bar.leg_g_in


def l_legs_as_written(bar) -> tuple[float | None, float | None]:
    """(A, B) of a right-angle bar in the order its rule wrote them.

    For drawing code that needs a leg's role (foot and body, deck leg and wall
    leg, main leg and return) rather than which is longer. A bar relabelled to
    type 17 carries its rule's order; any other L reads A and B as written.
    """
    kept = getattr(bar, "_l_as_written", None)
    if kept is not None:
        return kept
    return bar.leg_a_in, bar.leg_b_in


def l_bar_legs(bar) -> tuple[float | None, float | None]:
    """(long leg, short leg) of a right-angle bar, whichever way it is labelled.

    Type 17 carries them as C (long) and B (short); the older type 1 / type 2
    L carried them as A and B in whatever order the rule wrote them.
    """
    if str(bar.bend_type or "").strip() == "17":
        return bar.leg_c_in, bar.leg_b_in
    a, b = bar.leg_a_in, bar.leg_b_in
    if a is None or b is None:
        return a, b
    return max(a, b), min(a, b)


# ---------------------------------------------------------------------------
# Review flags for U-bars the type 17 relabel deliberately leaves alone
# (2026-10-24). Flags only: no bend type, letter, length or quantity moves.
# ---------------------------------------------------------------------------

MIXED_TAIL_REVIEW = (
    "U-bar tails straddle 1'-0\" (one under, one at or over): kept as bend "
    "type 2 -- type 17 needs both tails 1'-0\" or longer; confirm the bend type")

_ABC_U_REVIEW = (
    "U-bar second tail is written in column C (type 2 charts A, B, G), so the "
    "type 17 relabel does not apply{length_note} -- confirm the representation "
    "before it is relabelled")


def _u_type(bar) -> bool:
    bt = str(bar.bend_type or "").strip()
    return bt == "2" or (not bt and (bar.shape or "").strip() == "U")


def dane_bend_type_review(bar) -> str | None:
    """The review reason for a U-bar the type 17 relabel leaves alone, or None.

    * Mixed tails: a type 2 U (A, B, G) with one tail under 1'-0" and the other
      at or over it. Dane's 10-23 note covers both-long (17) and both-short (2)
      only, so this stays type 2 and is flagged rather than guessed.
    * A/B/C U: a U whose second tail sits in C instead of G (the G Inlet G4/G6
      wall horizontals). Same bar shape as the relabelled G1/G3/G5 bars, but
      the representation -- and, where it applies, the cut length convention --
      differs, so it is flagged rather than relabelled.
    """
    if not _u_type(bar):
        return None
    a, b, c, g = bar.leg_a_in, bar.leg_b_in, bar.leg_c_in, bar.leg_g_in
    if bar.leg_d_in is not None or bar.leg_j_in is not None:
        return None
    if a is not None and b is not None and g is not None and c is None:
        lo, hi = min(a, g), max(a, g)
        if lo < TYPE17_MIN_TAIL_IN - _EPS <= hi:
            return MIXED_TAIL_REVIEW
        return None
    if a is not None and b is not None and c is not None and g is None:
        note = ""
        if bar.length_in is not None and abs(float(bar.length_in) - (a + b + c)) < 0.01:
            note = ("; its cut length is the out-to-out leg sum with no bend "
                    "deduction, unlike the deducted type 17 U-bars")
        return _ABC_U_REVIEW.format(length_note=note)
    return None
