"""The drawn section, not the label's wording, decides which cage engine reads a cage.

43 recorded replays (2026-11-14, main 4fac311), drawing G07: a 2'-6" SQUARE pier,
"#4 CLOSED STIRRUPS @ 12" O.C. & (2) WITHIN TOP 5" OF PIER", "#6 VERT, TYP OF (12)".
Dane's sheet: 7 #4 closed stirrups 2-0 x 2-0 with 4" ears, 12 #6 verticals 4-9.

  * GPT-5.1 r3 / Sonnet 4.6 r3 read it as "Concrete pier with cage reinforcement" with no
    cage_params. The label router scored "cage" 0.40 for the CIRCULAR engine and 0.30 for the
    rectangular one (no "square" in the label), so the circular schema was asked: GPT filed
    the closed stirrups under "rings" and the 2'-6" plan side as a hole diameter, and the
    circular engine produced 5 #4 circular RINGS and circular rack braces. Sonnet was refused.
  * Gemini 3.1 r2 / r3 read it perfectly ("Pier", "A", 12 #6 + closed stirrups) but the label
    matched no cage keyword at all, so no cage engine ran: generic rows, no tie count.

The same models, asked the rectangular schema for the same drawing (r1/r2), produced the
right families. The printed transverse callout says which cage it is.
"""
from __future__ import annotations

import copy
import glob
import json
from pathlib import Path

import pytest

from src.cage_section_shape import cage_schema_route, section_shape
from src.page_cage_pass import defer_cage_reads, run_page_cage_pass
from src.parametric_dispatcher import apply_parametric_solvers, prefetch_cage_params

STIRRUPS = "#4 CLOSED STIRRUPS @ 12\" O.C. & (2) WITHIN TOP 5\" OF PIER"
VERTS = "#6 VERT, TYP OF (12) EQUALLY SPACED AROUND PIER"


def _callout(text, size, qty=None, shape="straight", spacing=None):
    return {"bar_size": size, "quantity": qty, "spacing": spacing, "shape_type": shape,
            "bar_type": "fixed_qty" if qty else "grid", "evidence_text": text, "bar_marks": []}


def _square_pier(label="Concrete pier with cage reinforcement", ref="A", element_type="pier"):
    """G07 as GPT-5.1 r3 read it: no cage_params, the drawing's own callouts."""
    return {"structure_label": label, "structure_ref": ref, "element_type": element_type,
            "dimensions": {"length": "5-3", "width": "2-6", "thickness": "2-6"},
            "rebar_callouts": [_callout(STIRRUPS, "#4", shape="rectangular_hoop", spacing="12in"),
                               _callout(VERTS, "#6", qty=12)]}


# ── what the drawing says the section is ─────────────────────────────────────

def test_closed_stirrups_are_a_rectangular_section():
    assert section_shape(_square_pier()) == "rectangular"


def test_a_spiral_is_a_circular_section():
    pier = {"structure_label": "Drilled pier footing", "rebar_callouts": [
        _callout("VERTICAL REBAR 18#4 (TYP.)", "#4", qty=18),
        _callout("Ø2'-0\" SPIRAL #4 @ 3\" SPACING", "#4", qty=1, shape="circular_hoop", spacing="3in")]}
    assert section_shape(pier) == "circular"


def test_a_round_base_dimension_is_a_circular_section():
    base = {"structure_label": "Light Standard Foundation", "rebar_callouts": [],
            "cage_params": {"archetype": "drilled_shaft_cage",
                            "hole_diameter": {"verbatim": "24\" ROUND BASE", "authority": "DESIGN"}}}
    assert section_shape(base) == "circular"


def test_plain_ties_say_nothing_about_the_section():
    # the UCSB round pole base prints "#3 REBAR TIES": a tie can be round or square
    pole = {"structure_label": "Pole Foundation", "element_type": "pier", "rebar_callouts": [
        _callout("#3 REBAR TIES AT 12\" O.C. TYPICAL, SEE NOTE 1.", "#3", shape="circular_hoop", spacing="12in"),
        _callout("4-NO.6 BARS 66\" LONG AT QUARTER POINTS", "#6", qty=4)]}
    assert section_shape(pole) is None


def test_contradicting_callouts_decide_nothing():
    pier = _square_pier()
    pier["rebar_callouts"].append(_callout("#4 SPIRAL @ 6\" PITCH", "#4", qty=1, shape="spiral"))
    assert section_shape(pier) is None


def test_anchor_rod_diameter_is_not_the_section():
    pier = _square_pier()
    pier["rebar_callouts"].append(_callout("EIGHT Ø1 1/4\" x 36\" ANCHOR RODS", "#8", qty=8))
    assert section_shape(pier) == "rectangular"


def test_the_readers_own_labels_and_shape_guesses_are_not_evidence():
    # "Square" in a model-written label, a circular_hoop shape_type and a drilled_pier_cage
    # element_type are the reader's interpretation, not drawing text
    pier = {"structure_label": "Square pier", "element_type": "drilled_pier_cage", "rebar_callouts": [
        _callout("#3 TIES @ 12\" O.C.", "#3", shape="circular_hoop", spacing="12in"),
        _callout("(8) #5 VERTS", "#5", qty=8)]}
    assert section_shape(pier) is None


# ── which schema the router asks for ─────────────────────────────────────────

def _asked(struct):
    calls = []

    def extractor(s, archetype):
        calls.append(archetype)
        return None
    prefetch_cage_params({"structures": [copy.deepcopy(struct)]}, None, extractor)
    return calls


def test_square_pier_with_a_pier_cage_label_is_asked_the_rectangular_schema():
    assert _asked(_square_pier()) == ["rectangular_cage"]


def test_pier_read_with_closed_stirrups_and_verticals_reaches_the_rectangular_cage():
    # Gemini 3.1 r2/r3: label "Pier", ref "A", type "pier" matched no cage keyword
    assert _asked(_square_pier(label="Pier", element_type="pier")) == ["rectangular_cage"]


def test_round_drilled_pier_is_still_asked_the_circular_schema():
    pier = {"structure_label": "Drilled pier footing", "structure_ref": "DRILLED PIER FOOTING-RBP",
            "element_type": "drilled_pier_cage", "rebar_callouts": [
                _callout("VERTICAL REBAR 18#4 (TYP.)", "#4", qty=18),
                _callout("SPIRAL #4 @ 3\" SPACING", "#4", qty=1, shape="circular_hoop", spacing="3in")]}
    assert _asked(pier) == ["drilled_shaft_cage"]


def test_a_cage_label_without_section_evidence_routes_as_before():
    pole = {"structure_label": "Light standard pier cage", "element_type": "pier", "rebar_callouts": [
        _callout("#3 REBAR TIES AT 12\" O.C. TYPICAL", "#3", shape="circular_hoop", spacing="12in"),
        _callout("4-NO.6 BARS AT QUARTER POINTS", "#6", qty=4)]}
    assert _asked(pole) == ["drilled_shaft_cage"]


def test_an_unlabelled_read_with_one_bar_family_is_not_sent_to_a_cage_engine():
    pier = _square_pier(label="Pier")
    pier["rebar_callouts"] = pier["rebar_callouts"][:1]          # stirrups only, no verticals
    assert _asked(pier) == []


def test_an_unlabelled_read_with_no_section_evidence_is_not_sent_to_a_cage_engine():
    pole = {"structure_label": "Pole Foundation", "element_type": "pier", "rebar_callouts": [
        _callout("#3 REBAR TIES AT 12\" O.C. TYPICAL", "#3", shape="circular_hoop", spacing="12in"),
        _callout("4-NO.6 BARS 66\" LONG AT QUARTER POINTS", "#6", qty=4)]}
    assert _asked(pole) == []


def test_the_route_records_the_label_hint_and_the_drawing_text_that_overrode_it():
    route = cage_schema_route(_square_pier(), "CAGE_DRILLED_PIER")
    assert route["archetype"] == "rectangular_cage" and route["plan"] == "CAGE_RECTANGULAR"
    assert route["label_plan"] == "CAGE_DRILLED_PIER"
    assert any("CLOSED STIRRUPS" in q for q in route["evidence"])


def test_the_dispatcher_fallback_asks_the_same_schema():
    calls = []

    def extractor(s, archetype):
        calls.append(archetype)
        return None
    apply_parametric_solvers({"structures": [_square_pier()]}, None, param_extractor=extractor)
    assert calls == ["rectangular_cage"]


# ── the barlist that follows ─────────────────────────────────────────────────

# What a schema read returns for G07, per schema (recorded shapes, G07 values):
_RECT_REPLY = {"structure_label": "A", "section_width": {"verbatim": "2'-6\"", "authority": "DESIGN"},
               "section_depth": {"verbatim": "2'-6\"", "authority": "DESIGN"},
               "cage_length": {"verbatim": "5'-3\"", "authority": "MARKUP",
                               "source_ref": "ELEVATION, red handwritten dimension"},
               "longitudinal_bars": [{"bar_size": "#6", "verbatim": VERTS, "evidence_view": "SECTION A"}],
               "ties": [{"bar_size": "#4", "spacing": "12\" O.C.", "verbatim": STIRRUPS, "evidence_view": "SECTION A"}],
               "cover_notes": ["FOR REBAR BENDS, HOOKS, LAPS, AND COVER, SEE (1/S3.1)"], "notes": []}
# GPT-5.1 r3's answer to the circular schema for the same square pier (recorded, verbatim values)
_CIRCULAR_REPLY = {"structure_label": "", "cage_depth": {"verbatim": "5ft 3in", "authority": "DESIGN"},
                   "hole_diameter": {"verbatim": "2'-6\"", "authority": "DESIGN",
                                     "source_ref": "PLAN VIEW (A), overall square pier width/height"},
                   "vertical_bars": [{"bar_size": "#6", "verbatim": VERTS, "evidence_view": "PLAN VIEW (A)"}],
                   "rings": [{"bar_size": "#4", "spacing": "12\" O.C.", "verbatim": STIRRUPS}],
                   "cover_notes": ["FOR REBAR BENDS, HOOKS, LAPS, AND COVER, SEE (1/S3.1)"], "notes": []}


def test_square_pier_gets_closed_stirrups_not_circular_rings():
    def extractor(s, archetype):
        return {"params": copy.deepcopy(_RECT_REPLY if archetype == "rectangular_cage" else _CIRCULAR_REPLY)}
    collector = []
    defer_cage_reads(prefetch_cage_params({"structures": [_square_pier()]}, None, extractor), collector, "page_1")
    bars, summary = run_page_cage_pass(collector, [], job_id="t", page_number=1, page_map=None, engine_review=[])
    assert summary["cages"] == 1
    fams = sorted((b.bar_size, int(b.quantity), b.bar_shape) for b in bars if b.classic_engine_row and b.quantity)
    assert ("#4", 7, "closed_tie") in fams, fams        # 5 @ 12" + (2) within the top 5", as Dane's sheet
    assert ("#6", 12, "straight") in fams, fams
    assert not [f for f in fams if f[2] == "ring"], fams
    # the 5'-3" is a red markup: nothing is cut-ready on it
    assert not [b for b in bars if b.cut_length_final and b.bar_size in ("#4", "#6")]


# ── the recorded reads (private pilot recordings; skipped when absent) ───────

_RUNS = Path("/Users/osmb/VistaSteel/_private_benchmark/provider_pilot_2026-11-11")


def _recorded_reads(model_dir, case, run):
    out = []
    for d in sorted(glob.glob(str(_RUNS / "pilot/runs" / model_dir / case / run / "debug/calls/*"))):
        ctx = json.loads(Path(d, "request.json").read_text()).get("context") or ""
        rp = Path(d, "response_parsed.json")
        if ctx.startswith("bar_takeoff") and rp.exists():
            out += [s for s in (json.loads(rp.read_text()) or {}).get("structures") or [] if isinstance(s, dict)]
    return out


@pytest.mark.parametrize("model_dir,run", [("openai-gpt-5.1", "r3"), ("anthropic-claude-sonnet-4-6", "r3"),
                                           ("gemini-gemini-3.1-pro-preview", "r2"),
                                           ("gemini-gemini-3.1-pro-preview", "r3")])
def test_recorded_g07_reads_are_asked_the_rectangular_schema(model_dir, run):
    reads = _recorded_reads(model_dir, "G07_square_cage_ears", run)
    if not reads:
        pytest.skip("private pilot recording not present")
    asked = [a for s in reads for a in _asked(s)]
    assert asked == ["rectangular_cage"], asked
