"""
bend_types.py — Gold reference for bar bend types and their dimension labels.

Source: Dane Rios (Vista Steel), hand-drawn charts 2026-05-19.
This is the authoritative mapping — never put a dimension in the wrong column.

BarRow column mapping:
  leg_a_in → A    leg_b_in → B    leg_c_in → C
  leg_d_in → D    leg_g_in → G
  (E, F, H, J, K, O, R stored in notes until BarRow gains those columns)

Usage example:
    from vistadetail.engine.bend_types import BEND_TYPE_DIMS
    dims = BEND_TYPE_DIMS["2"]   # → ["A", "B", "G"]

------------------------------------------------------------------------------
OFFICIAL CHART NOTES (Dane Rios, 2026-05-19)
------------------------------------------------------------------------------
 1. All dimensions are out-to-out of bar EXCEPT A and G on standard
    180° and 135° hooks.
 2. J dimensions on 180° hooks: show only where necessary to restrict hook
    size. Otherwise standard hooks apply.
 3. Where J is not shown, J ≤ H on truss bars. Where J can exceed H, show J.
 4. H dimensions of stirrups: show where necessary to fit within concrete.
 5. Where bars require closer fabrication than standard bending tolerances,
    mark the tight dimension with an asterisk (*).
 6. Figures in circles show the bend type number.
 7. For recommended bend diameter D of hooks etc., see ACI standard hooks table.
 8. Types S1–S12 and T1–T14 apply to bar sizes #3–#8 inclusive only.
 9. R (radius dimensions) are to the INSIDE of the bar (types 9, 10, 11, 13).
10. Type 33 does NOT take a bend deduction at slope dimension C.
11. Types 12, 14, 16, 19, 22, 23, 29, 30, 31 calculate bend deduction
    variably between ~46°–48° and 89° (exact angle per fabricator table).
------------------------------------------------------------------------------
"""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# VistaSteel bend type chart — types 1–14, 27 (2026-05-19)
# ---------------------------------------------------------------------------
BEND_TYPE_DIMS: dict[str, list[str]] = {
    # ── Types 1–6 (chart 1, 2026-05-19) ────────────────────────────────────
    "1":  ["A", "B", "G", "J"],
    "2":  ["A", "B", "G"],           # U-bar — most common
    "3":  ["A", "B", "C", "D", "E", "F", "G", "H", "J", "O"],
    "4":  ["A", "B", "C", "D", "E", "F", "G", "H", "O"],
    "5":  ["A", "B", "C", "D", "J", "H", "G", "O"],
    "6":  ["A", "B", "C", "D", "G", "H", "O"],

    # ── Types 7–10 (chart 2, 2026-05-19) ───────────────────────────────────
    "7":  ["A", "C", "D", "E", "H", "G", "K", "J", "O"],
    #       Complex multi-segment; two K dimensions (bar dia / hook radius)
    "8":  ["A", "B", "G"],           # Straight bar with angled end hooks
    "9":  ["B", "O", "R", "H"],      # Curved/arc bar: B=arc length, O=chord,
    #                                  R=radius, H=end tail
    "10": ["A", "B", "C", "R", "O"], # D-shape / half-circle hoop:
    #                                  A=left leg, B=arc top, C=right leg,
    #                                  R=radius, O=overall width

    # ── Additional types confirmed by Dane ──────────────────────────────────
    "11": ["A", "B", "C", "D", "R", "J", "O"],
    #       L/hook bar: O=top span, A=inner top hook, J=hook detail,
    #       B=vertical leg, R=bend radius at corner, C=small horiz at bottom,
    #       D=bottom horizontal span. NO G column.
    "12": ["A", "B", "C", "D", "E", "K", "H", "J"],
    #       Angled/tapered bar with hook end: B=left vert leg, J/A=hook detail,
    #       C=top horiz, D=right vert leg, H=shorter vert at right, K=horiz at base,
    #       E=bottom tail. NO G column.
    "13": ["B", "C", "K", "O", "R"],
    #       2-leg 90° L-bend with hook foot (Dane Rios, 2026-06-28 — adds C dim,
    #       supersedes the 2026-06-26 4-dim note and the earlier 8-dim guess).
    #       B=long sloped leg up the battered stem,
    #       C=90° hook foot into the footing = 1'-3" fixed (for R=9"),
    #       K=batter offset at the top of the bar (height-dependent; was wrongly
    #       fixed at 1'-0"), O=overall out-to-out cut length, R=9" inside bend radius.
    #       Used for Caltrans wingwall stem c-bars: long leg runs up the stem
    #       (battered front face), hook foot ties into the footing.
    "14": ["A", "B", "C", "D", "E", "H", "O"],
    #       Trapezoidal bar (wide flat U with angled sides): O=overall top width,
    #       A=left top leg, E=right top leg, B=left angled side, D=right angled side,
    #       C=bottom flat span, H=bottom tail (two H's, same dimension both ends).
    #
    #       ⚠ DO NOT CONFUSE with "T14" (Vista shop designation for the stepped
    #         notched hoop used on G2 expanded inlets). T14 is a shape name stored
    #         in BarRow.shape — it is NOT this bend type number.
    #         T14 notched hoop dims: A,B,C,D,E,F,G (B=4" D=8" F=6" G=5" fixed).
    "16": ["A", "B", "C", "D", "E", "K", "H"],
    #       Stepped angled bar: B=left vert leg, A=bottom hook/foot,
    #       C=top horiz, D=diagonal, H=right vert drop, E=bottom tail, K=horiz at base.
    #       NO G column.
    "17": ["B", "C", "D"],
    #       Simple U-channel / Z-bar: B=left vert, C=bottom horiz, D=right vert.
    #       NO G column.
    "18": ["A", "B", "C", "J"],
    #       Hook-end L-bar: A=hook height, J=hook detail, B=long horizontal body,
    #       C=short vertical drop at right end. NO G column.
    "19": ["B", "C", "D", "K", "O"],
    #       Double-stepped diagonal bar: O=overall width, B=left angled leg,
    #       C=middle horizontal span, D=right angled leg, K=horizontal step width
    #       (two K's — one each side). NO G column.
    "20": ["B", "C", "D"],
    #       Z/offset bar: B=top vertical leg, C=diagonal/angled body, D=bottom vertical drop.
    #       Similar to type 17 but body is angled rather than flat. NO G column.
    "21": ["A", "B", "C", "J"],
    #       Hook-end straight bar: A=hook loop height, J=hook detail/width,
    #       B=short horizontal at hook base, C=long horizontal body. NO G column.
    "22": ["A", "B", "C", "D", "E", "F", "G", "H", "J", "K"],
    #       Complex S-curve bar with hooks both ends: O=overall length,
    #       A=left hook depth, B=left hook height, J=hook detail,
    #       H=step height (mid-left), C=upper horizontal, D=lower horizontal,
    #       E=step (mid-right), F=right hook height, G=right hook tail,
    #       K=hook radius (labeled H₂ in chart — bar dia / hook radius).
    #       Has O overall dimension (in notes); two H-type dims (H and K=H₂).
    "23": ["A", "B", "C", "D", "E", "F", "G", "H", "K", "O"],
    #       S-curve bar one hook end: A=left tail, B=upper left horiz, H=left step height,
    #       C=upper right of step, D=lower horiz span, E=S-curve start,
    #       F=right upper horiz, K=S-curve height (labeled H₂), G=right vert leg,
    #       O=overall length. Similar to type 22 but hook only at left end.
    "24": ["A", "B", "G", "J"],
    #       Hook-both-ends straight bar: A=left loop/hook height, J=left hook detail,
    #       B=long horizontal body, G=right hook/curl. Similar to type 1 but
    #       hooks are rounded loops rather than 90° bends.
    "25": ["B", "C", "D", "E", "F"],
    #       3D trapezoidal/pyramidal bar (shown in isometric view): D=top width,
    #       C=left height, E=right height, B=body diagonal, F=bottom foot/extension.
    #       NO G column. NO A column.
    "26": ["B", "C", "D", "E", "F"],
    #       Standee (isometric view) — rectangular U-bar chair: B=left bottom foot,
    #       C=left vertical leg, D=top horizontal span, E=right vertical leg,
    #       F=right bottom foot. NO G column. NO A column.
    "S1": ["A", "B", "C", "D", "G", "H"],
    #       U-bar with angled/hooked ends (shop designation, not a numbered type):
    #       H=left hook height, A=left angled leg, B=left vert leg,
    #       C=bottom horiz span (rounded corners), D=right vert leg, G=right angled leg.
    "S2": ["A", "B", "C", "D", "G", "H"],
    #       U-bar with squared left corner and stepped right end (shop designation):
    #       H=left hook height, A=left diagonal/inner, B=left vert leg (90° corner),
    #       C=bottom horiz span (rounded), D=right vert with shoulder, G=right hook.
    #       Same dims as S1 but left side is squared, right side has a step.
    "S3": ["A", "B", "C", "D", "G", "H"],
    #       Closed rectangular hoop with angled hooks at both top corners (shop designation):
    #       H=hook height, A=left top angled hook, B=left vert leg,
    #       C=bottom horiz span, D=right vert leg, G=right top angled hook.
    #       Same dims as S1/S2 but fully closed rectangle with hooks both top corners.
    "S4": ["A", "B", "C", "D", "G"],
    #       U-bar with top legs turned outward 90° (shop designation):
    #       A=left top horiz leg (outward), B=left vert leg, C=bottom horiz span,
    #       D=right vert leg, G=right top horiz leg (outward). NO H. NO K.
    "S5": ["A", "B", "C", "D", "G"],
    #       U-bar with top legs turned inward 90° / bracket shape (shop designation):
    #       A=left top horiz leg (inward), B=left vert leg, C=bottom horiz span,
    #       D=right vert leg, G=right top horiz leg (inward).
    #       Same dims as S4 but legs fold inward instead of outward. NO H. NO K.
    "S6": ["A", "B", "C", "D", "G"],
    #       Closed rectangular hoop with open top ends (standard stirrup, shop designation):
    #       A=left top leg, B=left vert, C=bottom horiz span, D=right vert,
    #       G=right top leg. Ends meet at top but not welded/closed. NO H. NO K.
    "S7": ["A", "B", "C", "D", "G", "J"],
    #       U-bar with full rounded loop left end and small hook detail right (shop designation):
    #       A=left loop height, B=left vert leg, C=bottom horiz span,
    #       D=right vert leg, J=right hook width detail, G=right hook tail. NO H. NO K.
    "S8": ["A", "B", "C", "D", "G", "J"],
    #       U-bar with full rounded loops both ends (shop designation):
    #       A=left loop height, B=left vert leg, C=bottom horiz span,
    #       D=right vert leg, J=right hook width detail, G=right hook tail.
    #       Same dims as S7 but loop/hook on both ends. NO H. NO K.
    "S9": ["A", "B", "C", "D", "G"],
    #       U-bar with full rounded loops both top ends, no J hook detail (shop designation):
    #       A=left loop, B=left vert leg, C=bottom horiz span,
    #       D=right vert leg, G=right loop. NO H. NO J. NO K.
    "S10": ["A", "G", "H", "O"],
    #       U-bar with inner top width O and outward legs (shop designation):
    #       A=left top horiz leg, O=inner top width, G=right top horiz leg,
    #       H=overall height of U. Minimal 4-dim form.
    "S11": ["A", "G", "H", "O"],
    #       U-bar with inner top width O and flat outward top legs (shop designation):
    #       A=left top leg (flat/outward), O=inner top gap, G=right top leg (flat/outward),
    #       H=height. Same dims as S10, slightly different geometry at top.
    "S12": ["A", "B", "C", "D", "E", "F", "G"],
    #       Double rectangular figure-8 hoop / two connected hoops (shop designation):
    #       B=left top, C=left hook/tail, D=bottom overall span, E=right hook/tail,
    #       F=right top, A=left inner divider, G=right inner divider.
    "T1": ["A", "B", "C", "D", "E", "G"],
    #       Closed rect hoop with diagonal clipped corner top-right (shop designation):
    #       B=top, C=left, D=bottom, E=right, G=inner top width, A=diagonal cut length.
    "T2": ["A", "B", "C", "D", "E", "G"],
    #       Closed rect hoop with small hook/tab at top-right corner (shop designation):
    #       B=top, G=inner top (short), A=right hook tail, C=left, D=bottom, E=right.
    #       Same dims as T1 but hook detail instead of diagonal cut.
    "T3": ["A", "G", "K", "O"],
    #       Circular ring hoop with lap splice (shop designation):
    #       O=diameter/height of ring, G=inner hook, A=hook detail,
    #       K=lap length at splice point (labeled LAP on chart).
    "T4": ["A", "B", "C", "D", "E", "G", "H", "K"],
    #       Diamond/rhombus shaped hoop (max 135° bend angle): K=overall width,
    #       H=overall height, B=top-left side, C=top-right side, D=bottom-right side,
    #       E=bottom-left side, G=inner width of diamond, A=inner diagonal/height.
    "T5": ["A", "B", "G", "J"],
    #       Straight bar with loop left end and L-hook right end (shop designation):
    #       A=left loop height, J=left hook detail, B=long horizontal body,
    #       G=right L-hook drop. NO C. NO D.
    "T6": ["A", "B", "C", "D", "E", "G", "H"],
    #       Closed rect hoop with two top tabs and internal cross dims (shop designation):
    #       A=left top tab, E=right top tab, B=left side, D=right side, C=bottom,
    #       G=internal width, H=internal height. Diagonal cross-brace inside.
    "T7": ["A", "B", "C", "D", "E", "G", "K"],
    #       Trapezoidal hoop with diagonal cut and extension tab (shop designation):
    #       E=top short side, K=right extension tab width, G=left hook/tab,
    #       A=left upper area/inner, B=left side, C=bottom, D=right angled side.
    "T8": ["A", "B", "C", "D", "E", "G", "H", "K"],
    #       Trapezoidal hoop with diagonal cut, extension tab, and internal dims (shop designation):
    #       A=left top tab, E=top short side, K=right extension tab width,
    #       G=internal width, H=internal height, B=left side, C=bottom, D=right angled side.
    #       Like T7 but with internal cross-brace dims H and G (same pattern as T6).
    "T9": ["A", "B", "G"],
    #       Angled L-bar one diagonal end (shop designation): A=left diagonal/angled leg,
    #       B=long horizontal body, G=right vertical drop. NO C. NO D. NO H.
    "T11": ["A", "B", "G"],
    #       Shallow U/valley bar with angled legs both ends (shop designation):
    #       A=left angled leg (outward), B=bottom horizontal span, G=right angled leg (outward).
    #       Same dims as T9 but symmetric — both ends angled. NO C. NO D. NO H.
    "T12": ["A", "B", "G", "J"],
    #       Angled-left L-bar with rounded loop right end (shop designation):
    #       A=left diagonal/angled leg, B=long horizontal body,
    #       J=right hook width at loop entry, G=rounded loop at right end.
    "T13": ["A", "C", "G", "K"],
    #       Circular ring hoop with lap splice — C variant (shop designation):
    #       C=diameter/height of ring, K=lap width at splice (labeled LAP),
    #       G=inner hook, A=hook detail. Same shape as T3 but C instead of O for diameter.
    "SPI": ["A", "B", "C", "D", "E", "J"],
    #       Continuous spiral (Vista shop designation, hand chart 2026-07-14):
    #       A=spiral height, B=OD, C=pitch, D=no. of turns top (finishing),
    #       E=no. of turns bottom (finishing), J=total turns.
    "T14": ["A", "B", "C", "D", "E", "F", "G"],
    #       Notched stepped hoop — two nested rectangles (Vista shop designation):
    #       Outer rect: G=outer top-left horiz, F=outer left vert, E=outer bottom, D=outer right vert.
    #       Inner step: B=inner left vert (step width), C=inner top horiz, A=inner step height.
    #       Fixed dims (confirmed by Dane): B=4" D=8" F=6" G=5". A and C are variable.
    #       ⚠ This is the shape used for HP2 bar in G2 expanded inlets (shape="T14" in BarRow).
    #         NOT the same as Caltrans bend type 14 (trapezoidal bar in BEND_TYPE_DIMS["14"]).
    "T15": ["A", "G", "H", "O"],
    #       Hairpin / elongated oval bar (shop designation):
    #       O=overall length, A=left hook/curl outer, G=left hook inner width,
    #       H=right loop divider width. Bar forms a long horizontal loop/oval.
    "SP1": ["A", "B", "C", "D", "E", "J"],
    #       Spiral / coil bar (shop designation):
    #       A=total height of spiral, B=outer diameter/width, C=pitch (spacing per turn).
    #       D=no. of turns at top (tighter), E=no. of turns at bottom (tighter),
    #       J=total no. of turns. D/E/J are COUNTS not length dimensions.
    "T10": ["A", "B", "C", "D", "G"],
    #       Triangular hoop with two small top hooks (shop designation):
    #       G=left top hook, A=right top hook, B=left side of triangle,
    #       D=right side of triangle, C=bottom span. NO E. NO H. NO K.
    "27": ["B", "C", "D", "E", "F"],  # S-bar standee (4 bends, symmetric):
                                       #   B=F (outer legs), C=E (inner legs),
                                       #   D=body span
    "29": ["A", "B", "C", "D", "G", "H", "K", "O"],
    #       Stepped offset bar: O=overall width, A=left tail, B=upper horiz,
    #       H=step height (vertical drop), K=step width (horiz at step),
    #       C=diagonal/angled transition, D=lower horiz, G=right vert leg.
    "30": ["B", "C", "D", "H", "K", "O"],
    # Type 0 — custom detail with no Caltrans chart entry. The G-inlet curb
    # splice dowel carries A/B/C/D in the table, but only A is live on the
    # figure: the 2" cover, 2" offset and 6" diagonal are printed in the
    # artwork because the standard fixes them (Waldo, 2026-09-05).
    "0":  ["A", "B", "C", "D"],
    "0B": ["A", "B", "C", "D"],
    #       Double-angled offset bar: O=overall width, B=left angled leg,
    #       H=step height at center, C=lower-left diagonal, D=right angled section,
    #       K=bottom foot/tail. NO G column. NO A column.
    "31": ["B", "C", "D", "E", "F", "H", "K"],
    #       W-shape / double-valley bar: H=left vert leg, B=left upper short horiz,
    #       C=left diagonal down, D=bottom flat span, E=right diagonal up,
    #       F=right upper short horiz, K=right vert leg. NO G column. NO A column.
    "33": ["A", "B", "C", "D", "G", "H", "K", "O"],
    #       Stepped offset bar (upward step variant): O=overall width, A=left tail,
    #       B=left vert leg, H=step height, K=step horiz width, C=diagonal up,
    #       D=long horiz span, G=right vert drop.
    #       Same dims as type 29 but step direction is inverted (up vs down).
    "32": ["B", "C", "D", "K"],
    #       U-channel with angled legs and hooked tops: B=left angled leg,
    #       C=bottom horizontal span, D=right angled leg,
    #       K=horizontal hook/offset at top of each leg (two K's, same dim both sides).
    #       NO G column. NO A column.
                                       #   B=F (outer legs), C=E (inner legs),
                                       #   D=body span
}


# Type 0 is a custom detail, so its fixed dimensions live with the type rather
# than as literals in whichever rule emits it. Only A (the vertical leg) is
# live; these three are printed on the detail because the sheet fixes them.
#
# NOTE (2026-09-05): the drawing dimensions the offset as 2", while the value
# carried here is 1 1/2" -- the number the barlist has always used. Left as it
# is pending confirmation, since changing it moves the stock length.
BEND_TYPE_0_FIXED_IN: dict[str, float] = {
    "B": 6.0,     # top run out to the curb face
    "C": 1.5,     # offset / crank        (detail draws 2")
    "D": 6.0,     # diagonal return leg
}


# Human-readable descriptions
BEND_TYPE_DESC: dict[str, str] = {
    "1":  "Straight bar with hooks both ends (A, B, G, J)",
    "2":  "U-bar open top (A, B, G)",
    "3":  "Complex stirrup 10-dim (A–H, J, O)",
    "4":  "Complex stirrup 9-dim (A–H, O)",
    "5":  "Complex shape (A, B, C, D, J, H, G, O)",
    "6":  "Complex shape (A, B, C, D, G, H, O)",
    "7":  "Complex multi-segment (A, C, D, E, H, G, two K, J, O)",
    "8":  "Straight bar angled end hooks (A, B, G)",
    "9":  "Curved/arc bar (B, O, R, H)",
    "10": "D-shape half-circle hoop (A, B, C, R, O)",
    "11": "L/hook bar (A, B, C, D, R, J, O) — NO G column",
    "12": "Angled/tapered bar with hook end (A, B, C, D, E, K, H, J) — NO G column",
    "13": "2-leg 90° L-bend with hook foot (B, C, K, O, R) — B=long sloped leg up battered stem, C=90° hook foot into footing (1'-3\" fixed for R=9\"), K=batter offset at top of bar (height-dependent), O=overall out-to-out cut length, R=9\" inside bend radius",
    "0":  "Custom detail (G-inlet curb splice dowel) — A is the live vertical "
          "leg; the 2\" cover, 2\" offset and 6\" diagonal are fixed on the sheet",
    "0B": "Custom detail (G-inlet curb splice dowel, curved curb face) — same "
          "bar as type 0 against the other curb profile",
    "14": "Trapezoidal bar angled sides (A, B, C, D, E, O, two H) — O=overall, C=bottom, B/D=diagonals, A/E=top legs, H=bottom tails",
    "16": "Stepped angled bar with foot (A, B, C, D, E, K, H) — NO G column",
    "17": "Simple U-channel / Z-bar (B, C, D) — NO G column",
    "18": "Hook-end L-bar (A, B, C, J) — A=hook height, J=hook detail, B=body, C=drop — NO G column",
    "19": "Double-stepped diagonal bar (B, C, D, two K, O) — O=overall, B/D=angled legs, C=middle horiz, K=step width each side — NO G column",
    "20": "Z/offset bar with angled body (B, C, D) — B=top vert, C=diagonal body, D=bottom drop — NO G column",
    "21": "Hook-end straight bar (A, B, C, J) — A=hook loop, J=hook detail, B=short horiz at base, C=long body — NO G column",
    "22": "Complex S-curve bar hooks both ends (A, B, C, D, E, F, G, H, J, K) — K=H₂ hook radius; O=overall in notes",
    "23": "S-curve bar one hook end (A, B, C, D, E, F, G, H, K, O) — K=H₂ S-curve height; O=overall",
    "24": "Hook-both-ends straight bar rounded loops (A, B, G, J) — A=left loop, J=left detail, B=body, G=right hook",
    "25": "3D trapezoidal/pyramidal bar isometric (B, C, D, E, F) — D=top width, C/E=heights, B=diagonal, F=foot — NO G column",
    "26": "Standee U-bar chair isometric (B, C, D, E, F) — B=left foot, C=left leg, D=top, E=right leg, F=right foot — NO G column",
    "S1": "U-bar with angled hooked ends (A, B, C, D, G, H) — H=left hook height, A=left angled leg, B=left vert, C=bottom span, D=right vert, G=right angled leg",
    "S2": "U-bar squared left corner stepped right end (A, B, C, D, G, H) — H=hook height, A=left inner diag, B=left vert 90°, C=bottom span, D=right vert w/shoulder, G=right hook",
    "S3": "Closed rect hoop angled hooks both top corners (A, B, C, D, G, H) — H=hook height, A=left top angled hook, B=left vert, C=bottom span, D=right vert, G=right top angled hook",
    "S4": "U-bar top legs turned outward 90° (A, B, C, D, G) — A=left top horiz outward, B=left vert, C=bottom span, D=right vert, G=right top horiz outward — NO H",
    "S5": "U-bar top legs turned inward 90° bracket shape (A, B, C, D, G) — A=left top horiz inward, B=left vert, C=bottom span, D=right vert, G=right top horiz inward — NO H",
    "S6": "Closed rect hoop open top ends stirrup (A, B, C, D, G) — A=left top leg, B=left vert, C=bottom span, D=right vert, G=right top leg — NO H",
    "S7": "U-bar loop left end small hook right (A, B, C, D, G, J) — A=left loop, B=left vert, C=bottom span, D=right vert, J=right hook width, G=right hook tail — NO H",
    "S8": "U-bar full loops both ends (A, B, C, D, G, J) — A=left loop, B=left vert, C=bottom span, D=right vert, J=right hook width, G=right hook tail — NO H",
    "S9": "U-bar full rounded loops both top ends no J (A, B, C, D, G) — A=left loop, B=left vert, C=bottom span, D=right vert, G=right loop — NO H NO J",
    "S10": "U-bar inner top O dimension with outward legs (A, O, G, H) — A=left top leg, O=inner top width, G=right top leg, H=height — minimal dims",
    "S11": "U-bar inner top O dimension with flat outward legs (A, O, G, H) — A=left top leg outward, O=inner top gap, G=right top leg outward, H=height — similar to S10 flatter top",
    "S12": "Double rectangular figure-8 hoop two connected hoops (A, B, C, D, E, F, G) — B=left top, C=left hook, D=bottom span, E=right hook, F=right top, A/G=inner dividers",
    "T1": "Closed rect hoop diagonal clipped corner (A, B, C, D, E, G) — B=top, C=left, D=bottom, E=right, G=inner top width, A=diagonal cut length",
    "T2": "Closed rect hoop small hook tab top-right (A, B, C, D, E, G) — B=top, G=inner top short, A=right hook tail, C=left, D=bottom, E=right",
    "SPI": "Continuous spiral (A, B, C, D, E, J) — A=height, B=OD, C=pitch, D=turns top, E=turns bottom, J=total turns",
    "T3": "Circular ring hoop with lap splice (A, G, K, O) — O=diameter, G=inner hook, A=hook detail, K=lap length",
    "T4": "Diamond/rhombus hoop 135° max bend (A, B, C, D, E, G, H, K) — K=overall width, H=overall height, B/C/D/E=sides, G=inner width, A=inner diagonal",
    "T5": "Straight bar loop left L-hook right (A, B, G, J) — A=left loop height, J=left hook detail, B=long horiz body, G=right L-hook drop",
    "T6": "Closed rect hoop two top tabs internal cross dims (A, B, C, D, E, G, H) — A=left top tab, E=right top tab, B=left, D=right, C=bottom, G=internal width, H=internal height",
    "T7": "Trapezoidal hoop diagonal cut with extension tab (A, B, C, D, E, G, K) — E=top short, K=right tab, G=left hook, A=left upper, B=left, C=bottom, D=right angled",
    "T8": "Trapezoidal hoop diagonal cut extension tab and internal dims (A, B, C, D, E, G, H, K) — like T7 plus G=internal width, H=internal height",
    "27": "S-bar standee 4-bend symmetric (B, C, D, E, F) — B=F outer legs, C=E inner legs, D=body span — NO G column",
    "29": "Stepped offset bar (A, B, C, D, G, H, K, O) — O=overall, A=left tail, B=upper horiz, H=step height, K=step width, C=transition, D=lower horiz, G=right leg",
    "30": "Double-angled offset bar (B, C, D, H, K, O) — O=overall, B=left leg, H=center step, C=lower-left diag, D=right section, K=bottom tail — NO G column",
    "31": "W-shape double-valley bar (B, C, D, E, F, H, K) — H/K=vert legs, B/F=upper horiz, C/E=diagonals, D=bottom span — NO G column",
    "32": "U-channel angled legs with hooked tops (B, C, D, two K) — B/D=angled legs, C=bottom span, K=hook offset each side — NO G column",
    "33": "Stepped offset bar upward step (A, B, C, D, G, H, K, O) — same dims as type 29, step goes up; O=overall, A=left tail, B=vert, H/K=step, C=diag, D=horiz, G=right drop",
}


def dims_for(bend_type: str) -> list[str]:
    """Return the list of valid dimension letters for a bend type."""
    return BEND_TYPE_DIMS.get(str(bend_type), [])


def validate_bar_dims(bend_type: str, **leg_kwargs) -> list[str]:
    """
    Check that only valid dimension columns are non-None for a given bend type.
    Returns list of warning strings (empty = OK).

    leg_kwargs: a=val, b=val, c=val, d=val, g=val
    """
    letter_map = {"a": "A", "b": "B", "c": "C", "d": "D", "g": "G"}
    valid = set(dims_for(bend_type))
    warnings = []
    for key, val in leg_kwargs.items():
        letter = letter_map.get(key.lower(), key.upper())
        if val is not None and letter not in valid:
            warnings.append(
                f"Type {bend_type}: column {letter}={val} not in valid dims {sorted(valid)}"
            )
    return warnings


# ---------------------------------------------------------------------------
# Bend-dimension gate (lives upstream in RebarGenerator; vendored copies inherit it)
# ---------------------------------------------------------------------------
# Full BarRow leg attribute → bend-chart letter mapping.
# BarRow stores A,B,C,D,E,F,G,J,K,O,R as explicit columns; H is not a BarRow
# column (per the module docstring, H lives in notes until BarRow gains it),
# so H is never column-validated here.
BARROW_LEG_LETTERS: dict[str, str] = {
    "leg_a_in": "A",
    "leg_b_in": "B",
    "leg_c_in": "C",
    "leg_d_in": "D",
    "leg_e_in": "E",
    "leg_f_in": "F",
    "leg_g_in": "G",
    "leg_o_in": "O",
    "leg_k_in": "K",
    "leg_j_in": "J",
    "leg_r_in": "R",
}


def validate_bar_row_dims(bend_type: str, populated: dict[str, Any]) -> list[str]:
    """
    Validate that only dimension columns valid for ``bend_type`` carry a value.

    This is the full-column counterpart to ``validate_bar_dims``: it accepts a
    dict keyed by BarRow leg attribute names (``leg_a_in`` … ``leg_r_in``) and
    flags any column that holds a value but is NOT in this bend type's chart.
    A value in an invalid column means a dimension was written to the wrong slot
    for the shape — a silent, high-cost error for the shop.

    Args:
        bend_type: Caltrans/CRSI bend type number or shop designation
                   (e.g. "2", "11", "S1", "T14"). Matched case-insensitively.
        populated: mapping of BarRow leg attribute name → value (None = empty).

    Returns:
        List of human-readable warning strings (empty list = clean).

    Guardrails:
    - Unknown / blank bend type (no chart entry) → returns ``[]``. The gate only
      validates shapes it has a chart for; whether a blank type itself warrants
      review is the caller's decision.
    - H is never flagged (BarRow has no leg_h_in column).
    """
    bt = str(bend_type or "").strip()
    if not bt:
        return []
    # Match digit types as-is; letter-prefixed shop types case-insensitively.
    valid = set(dims_for(bt)) or set(dims_for(bt.upper()))
    if not valid:
        return []  # unknown type — cannot validate columns, do not block
    warnings: list[str] = []
    for attr, val in populated.items():
        letter = BARROW_LEG_LETTERS.get(attr)
        if letter is None or val is None:
            continue
        if letter not in valid:
            warnings.append(
                f"col {letter}={val} invalid for bend type {bt} "
                f"(valid: {','.join(sorted(valid))})"
            )
    return warnings
