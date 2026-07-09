"""
Golden-row tests for the Caltrans straight wingwall (Types A/B/C, Std Plan D84,
stem = Retaining Wall Type 1 on B3-1A). Derived from gold barlists supplied by
Dane Rios (Vista Steel) across four cases:

    A1  H=6'  LOL=10'  S=12"   A2  H=4'  LOL=10'  S=12"
    A3  H=8'  LOL=20'  S=12"   A4  H=12' LOL=20'  S=9"
    H10 H=10' LOL=20'  S=11"   (5th case, 2026-06-27 — all 11 rows match)

See WINGWALL_GOLD.md for the full derivation. SCOPE for A/B/C is the stem +
footing ONLY (no parapet / box ties / cutoff — those are a separate D84 layer).

These lock the deterministic engine output. The signatures below encode the
GOLD-CONFIRMED FORMULAS, which differ from the hand-written sheets in a few
known cells (documented inline). If a test fails, the chain regressed — do not
"fix" the expected values; investigate the rule.

Confirmed formulas (4 cases): O = H+F+7 ; along-qty = ceil(LOL/S)+panels ;
ftg transverse B-3-18 / C-3+18 / (W-3-18) ; standees (floor(W/30)+1)x(floor(LOL/4)+1).

KNOWN DEVIATIONS FROM THE HAND SHEETS (pending Dane's correction):
  * Toe bar uses the confirmed formula C-3+18 (=3'-9" at C=2'-6"); some sheets
    hand-rounded this to 3'-7". A3 (C=2'-4") matches the sheet exactly at 3'-7".
  * Distribution length uses LOL-6 (=footing-long); A1/A2 sheets wrote LOL-4
    (9'-8") — a 2" hand variance.
  * Row-1 "D-bar" = B-3+18 (heel top mat) — Dane's written formula on the H=10
    sheet (2026-06-27); matches A3/H10/A4 exactly. A1 (sheet 4'-9") and A2 (sheet
    6'-5") are the L=10 outliers and now diverge from the formula.
  * A4 distribution count uses H_ft+8 = 20; that sheet shows 32 (suspected
    input error — Dane re-verifying).
  * c-bar Type-13 interior bend legs are best-effort (Dane's detailer checking);
    the bar LENGTH (= O) is firm, so these tests assert length, not bend legs.

No API calls, no PDF rendering — pure deterministic, fast.
"""

from __future__ import annotations


def _generate(params: dict):
    from vistadetail.engine.calculator import generate_barlist
    from vistadetail.engine.templates import TEMPLATE_REGISTRY
    from src.archetype_eval import _NullLog

    template = TEMPLATE_REGISTRY["Wingwall"]
    return generate_barlist(template, dict(params), _NullLog(), call_ai=False)


def _sig(bars):
    """(qty, size, length, shape) per row, in solver output order."""
    return [(b.qty, b.size, b.length_ft_in, b.shape) for b in bars]


def _params(h_ft, lol_ft):
    return {
        "wingwall_type": "A", "load_case": 1,
        "wall_height_ft": h_ft, "wall_length_ft": lol_ft, "num_structures": 1,
    }


# ---------------------------------------------------------------------------
# Golden signatures (qty, size, length, shape)
# ---------------------------------------------------------------------------

GOLDEN_A1_H6_L10 = [
    (11, "#5", "5'-3\"",  "Str"),      # row-1 D-bar  B-3+18 (=48-3+18); A1 sheet ink 4'-9" diverges
    (11, "#5", "2'-3\"",  "Str"),      # bottom heel  B-3-18 (=48-21)
    (11, "#5", "3'-9\"",  "Str"),      # top toe      C-3+18 (=30+15); sheet ink "3'-7"
    (11, "#5", "7'-11\"", "Str"),      # front vert   O = H+F+7 = 72+16+7
    (11, "#6", "7'-11\"", "L13"),      # c-bar        O, Type 13 (RG stamps type into shape)
    (17, "#5", "9'-6\"",  "Str"),      # footing long round(W/5)+1
    (14, "#5", "9'-6\"",  "Str"),      # distribution H_ft+8 (sheet len 9'-8")
    (9,  "#4", "4'-9\"",  "S"),        # standees (RG shape token) 3x3
    (6,  "#4", "1'-6\"",  "U"),        # spreaders (gaps 6,7,8)
    (6,  "#4", "1'-7\"",  "U"),
    (6,  "#4", "1'-8\"",  "U"),
]

GOLDEN_A2_H4_L10 = [
    (11, "#5", "5'-6\"",  "Str"),      # row-1 D-bar  B-3+18 (=51-3+18); A2 sheet 6'-5" outlier (fits neither formula)
    (11, "#5", "2'-6\"",  "Str"),      # bottom heel  B-3-18 (=51-21)
    (11, "#5", "3'-9\"",  "Str"),      # top toe      C-3+18
    (11, "#5", "5'-11\"", "Str"),      # front vert   O = 48+16+7
    (11, "#6", "5'-11\"", "L13"),      # c-bar
    (17, "#5", "9'-6\"",  "Str"),      # footing long
    (6,  "#4", "9'-6\"",  "Str"),      # distribution Zone 1 (#4@18) — split, H_ft+8=12
    (6,  "#5", "9'-6\"",  "Str"),      # distribution Zone 2 (#5@18)
    (9,  "#4", "4'-9\"",  "S"),
    (6,  "#4", "1'-6\"",  "U"),
    (6,  "#4", "1'-7\"",  "U"),
    (6,  "#4", "1'-8\"",  "U"),
]

GOLDEN_A3_H8_L20 = [
    (22, "#5", "5'-6\"",  "Str"),      # row-1 D-bar  B-3+18 (=51-3+18) — matches A3 sheet exactly
    (22, "#5", "2'-6\"",  "Str"),      # bottom heel
    (22, "#5", "3'-7\"",  "Str"),      # top toe C-3+18 (C=2'-4") — matches sheet exactly
    (22, "#5", "9'-11\"", "Str"),      # front vert O = 96+16+7
    (22, "#6", "9'-11\"", "L13"),      # c-bar
    (17, "#5", "19'-6\"", "Str"),      # footing long (W~79 -> 17)
    (16, "#5", "19'-6\"", "Str"),      # distribution H_ft+8 = 16
    (18, "#4", "4'-9\"",  "S"),        # standees (RG shape token) 3x6
    (12, "#4", "1'-6\"",  "U"),        # spreaders (gaps 6,8,10 — step 2)
    (12, "#4", "1'-8\"",  "U"),
    (12, "#4", "1'-10\"", "U"),
]

GOLDEN_A4_H12_L20_S9 = [
    (29, "#6", "7'-0\"",  "Str"),      # row-1 D-bar = table d (#6) B-3+18 (=69-3+18) — matches A4 sheet exactly
    (29, "#5", "4'-0\"",  "Str"),      # bottom heel  B-3-18 (=69-21)
    (29, "#5", "3'-9\"",  "Str"),      # top toe      C-3+18
    (22, "#5", "14'-1\"", "Str"),      # front vert @12" (qty 22, not 29) O = 144+18+7
    (29, "#6", "14'-1\"", "L13"),      # c-bar @9" (qty 29)
    (21, "#5", "19'-6\"", "Str"),      # footing long (W=99 -> 21)
    (20, "#5", "19'-6\"", "Str"),      # distribution H_ft+8 = 20 (sheet shows 32 — suspect)
    (24, "#4", "5'-1\"",  "S"),        # standees (RG shape token) 4x6 (W=99 -> 4 across)
    (12, "#4", "1'-6\"",  "U"),        # spreaders 4 rows (gaps 6,8,10,12)
    (12, "#4", "1'-8\"",  "U"),
    (12, "#4", "1'-10\"", "U"),
    (12, "#4", "2'-0\"",  "U"),
]

# H=10' L=20' S=11" — 5th gold case (Dane Rios, 2026-06-27). W=7'-4", B=5'-0",
# C=2'-3"; D-bars/c-bars #6 @11". Matches the engine on ALL 11 rows, and was the
# sheet that supplied the explicit row-1 formula B-3+18 (=60-3+18=6'-3").
GOLDEN_H10_L20_S11 = [
    (24, "#6", "6'-3\"",   "Str"),     # row-1 D-bar  B-3+18 (=60-3+18) — sheet-written formula
    (24, "#5", "3'-3\"",   "Str"),     # bottom heel  B-3-18 (=60-21)
    (24, "#5", "3'-7\"",   "Str"),     # top toe      C-3+18
    (22, "#5", "11'-11\"", "Str"),     # front vert @12" (qty 22)  O = 120+16+7
    (24, "#6", "11'-11\"", "L13"),     # c-bar @11" (qty 24)
    (19, "#5", "19'-6\"",  "Str"),     # footing long (W=88 -> round(88/5)+1 = 19)
    (18, "#5", "19'-6\"",  "Str"),     # distribution H_ft+8 = 18
    (18, "#4", "4'-9\"",   "S"),       # standees (RG shape token) 3x6
    (12, "#4", "1'-6\"",   "U"),       # spreaders 3 rows (gaps 6,8,10)
    (12, "#4", "1'-8\"",   "U"),
    (12, "#4", "1'-10\"",  "U"),
]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_wingwall_a1_h6_l10() -> None:
    assert _sig(_generate(_params(6.0, 10.0))) == GOLDEN_A1_H6_L10


def test_wingwall_a2_h4_l10() -> None:
    assert _sig(_generate(_params(4.0, 10.0))) == GOLDEN_A2_H4_L10


def test_wingwall_a3_h8_l20() -> None:
    assert _sig(_generate(_params(8.0, 20.0))) == GOLDEN_A3_H8_L20


def test_wingwall_a4_h12_l20_s9() -> None:
    assert _sig(_generate(_params(12.0, 20.0))) == GOLDEN_A4_H12_L20_S9


def test_wingwall_h10_l20_s11() -> None:
    assert _sig(_generate(_params(10.0, 20.0))) == GOLDEN_H10_L20_S11


def test_wingwall_abc_scope_excludes_parapet_and_ties() -> None:
    """A/B/C scope is stem + footing only — no parapet (#8 Tot 7), no box ties,
    no cutoff wall. Guard against the old D84 layer creeping back in."""
    bars = _generate(_params(8.0, 20.0))
    notes = " ".join(b.notes.lower() for b in bars)
    assert "parapet" not in notes
    assert "cutoff" not in notes
    assert "box wall connection" not in notes
    # No #8 bars at all in the stem+footing scope.
    assert not any(b.size == "#8" for b in bars)


def _generate_type(t, h_ft, lol_ft, load_case=1):
    return _generate({
        "wingwall_type": t, "load_case": load_case,
        "wall_height_ft": h_ft, "wall_length_ft": lol_ft, "num_structures": 1,
    })


def _cbar_size(bars):
    return next(b.size for b in bars if b.bend_type == "13")


def test_wingwall_load_case_drives_b3_1_steel() -> None:
    """RG semantics (RebarGenerator = source of truth, re-vendored 2026-07):
    the B3-1 case is selected by the load_case INPUT; the wingwall letter is
    geometry only. RG's template text: 'stem steel is driven by the Load Case
    below, not the letter.' Spot-check via c-bar size at H=18:
    Case1 c=#7, Case2 c=#9, Case3 c=#8 (B3-1A/B/C tables, idx7).

    NOTE: this SUPERSEDES the June branch semantics where Type A/B/C implied
    Case 1/2/3 — RG deliberately decoupled them."""
    for case, size in ((1, "#7"), (2, "#9"), (3, "#8")):
        for letter in ("A", "B", "C"):
            assert _cbar_size(_generate_type(letter, 18.0, 20.0, load_case=case)) == size, (
                f"type {letter} case {case}: expected c-bar {size}"
            )


def test_wingwall_load_case_is_honored_over_letter() -> None:
    """Inversion lock for the RG redesign: the legacy behavior (letter
    overrides load_case) must NOT come back. A+case3 gets case-3 steel;
    B+case1 gets case-1 steel."""
    assert _cbar_size(_generate_type("A", 18.0, 20.0, load_case=3)) == "#8"
    assert _cbar_size(_generate_type("B", 18.0, 20.0, load_case=1)) == "#7"


def test_wingwall_stirrups_keyed_to_load_case() -> None:
    """Footing toe/heel shear stirrups exist only for Cases 2/3 and only where
    the table calls for them; Case 1 never has stirrups. Case-keyed (letter
    plays no role) per the RG decoupling.

    NOTE for Dane: RG emits #5 stirrups at H=18 where the June branch rules
    emitted #4 for H<=24 — stirrup size rule changed upstream
    (docs/DANE_QUESTIONS.md D20)."""
    def stirrups(bars):
        return [b for b in bars if b.source_rule == "rule_ww_abc_stirrups"]

    # Case 1: never (any letter).
    assert stirrups(_generate_type("A", 18.0, 20.0, load_case=1)) == []
    # Case 2, short wall (H=4, heel/toe rows = 0): none.
    assert stirrups(_generate_type("A", 4.0, 20.0, load_case=2)) == []
    # Case 2, tall wall: present (#5 per current RG rule).
    stir2 = stirrups(_generate_type("A", 18.0, 20.0, load_case=2))
    assert stir2 and all(b.size == "#5" for b in stir2)
    # Case 3, tall wall: present too.
    assert stirrups(_generate_type("C", 18.0, 20.0, load_case=3))
    # Taller wall stays #5.
    assert all(b.size == "#5" for b in stirrups(_generate_type("A", 28.0, 20.0, load_case=2)))


def test_dispatcher_handles_string_caltrans_params_without_crashing() -> None:
    """Regression: the dispatcher coerced ALL caltrans_params to float, which
    crashed on a non-numeric enum like wingwall_type='A'. It must now route the
    structure to the wingwall solver and produce the engine's counted callouts.
    (Asserts the solver wiring at the callout layer — wingwall is UI-only; the
    full rebar_calculator path re-derives bent-bar lengths, see WINGWALL_GOLD.md.)"""
    from src.parametric_dispatcher import apply_parametric_solvers

    extracted = {"structures": [{
        "structure_ref": "WW", "structure_label": "D84 Type A straight wingwall",
        "element_type": "wingwall",
        "caltrans_params": {"plan_code": "WINGWALL", "wingwall_type": "A",
                            "load_case": 1, "wall_height_ft": 6.0,
                            "wall_length_ft": 10.0, "num_structures": 1},
        "dimensions": {}, "rebar_callouts": [],
    }]}
    out = apply_parametric_solvers(extracted, None)
    s = out["structures"][0]
    assert s.get("parametric_plan") == "VISTA_WINGWALL"
    callouts = s.get("rebar_callouts") or []
    assert len(callouts) == 11                         # engine's 11 mark types
    assert all(c.get("bar_type") == "fixed_qty" for c in callouts)


def test_wingwall_num_structures_multiplies_every_bar() -> None:
    """The template's num_structures input must scale the whole barlist (n
    identical walls). Was a no-op before — guard the multiplier."""
    one = _generate(_params(6.0, 10.0))
    three = _generate({**_params(6.0, 10.0), "num_structures": 3})
    assert len(one) == len(three)                      # same mark types
    assert sum(b.qty for b in three) == 3 * sum(b.qty for b in one)
    # row-for-row, qty triples
    for a, b in zip(one, three):
        assert (a.size, a.length_ft_in) == (b.size, b.length_ft_in)
        assert b.qty == 3 * a.qty


def test_wingwall_cbar_is_bent_type13_with_O_length() -> None:
    """The back-face c-bar must be a Type-13 bent bar whose length = O = H+F+7,
    not a straight bar, and must carry no separate dowel row."""
    bars = _generate(_params(12.0, 20.0))
    cbars = [b for b in bars if b.bend_type == "13"]
    assert len(cbars) == 1
    c = cbars[0]
    assert c.size == "#6"
    assert c.leg_o_in == 144.0 + 18.0 + 7.0   # O = H + F + 7
    assert c.length_in == c.leg_o_in
    # No separate dowel rule/row (Type-13 bend is itself the footing anchorage).
    assert not any("dowel" in (b.source_rule or "").lower() for b in bars)
