"""Engine (parametric) rows keep the drawing evidence that governs them.

Offline, $0, no model calls. Covers (2026-10-23):
1. G01: both Classic slab rows quote the drawing note, with its bbox and page.
2. Several reinforcement families map to their own callouts, never to each other's.
3. Engine rows with no defensible source get NO evidence and are flagged.
4. Review reasons from the dispatcher survive BarRecord conversion.
5. Evidence linking changes no quantity, length, bend or mark (G01, G10 pad A,
   and a vision-only G02/G03-style structure).
"""
from __future__ import annotations

import copy
import json

import pytest

pytest.importorskip("fitz", reason="PRO pipeline deps not installed")

from src import engine_evidence as EE  # noqa: E402
from src import parametric_dispatcher as PD  # noqa: E402
from src.bar_takeoff import convert_barlist_to_records  # noqa: E402
from src.rebar_calculator import generate_full_barlist  # noqa: E402

G01_NOTE = '6" CONC SLAB ON GRADE W/ #4@18" EA WAY'
NUMERIC_FIELDS = ("bar_mark", "bar_size", "quantity", "spacing", "length", "cut_length", "cut_length_raw",
                  "cut_length_final", "estimated_cut_length", "fabricator_cut_length", "jip_deduction",
                  "dim_a", "dim_b", "dim_c", "dim_g", "hook_left", "hook_right", "bar_shape", "bend_type",
                  "bend_chart_type", "shape_type", "description", "location")


def _prov(page, pointer="/structures/0/rebar_callouts/0/row_bbox"):
    return [{"pointer": pointer, "target_frame": f"page_{page}:raster"}]


def _vision(size, spacing, text, bbox, location, page=1, **extra):
    c = {"bar_size": size, "spacing": spacing, "spacing_direction": "each way", "location": location,
         "bar_type": "grid", "evidence_text": text, "row_bbox": bbox, "_coordinate_provenance": _prov(page),
         "source_evidence": [{"source_kind": "primary_extraction", "text": text, "bbox_xywh": bbox, "chosen": True}]}
    c.update(extra)
    return c


def _engine(size, qty, desc, **extra):
    r = {"quantity": qty, "bar_size": size, "bar_type": "fixed_qty", "description": desc,
         "location": desc.lower(), "source": "vista_engine:TEST", "parametric_plan": "TEST", "dim_b": "8-0"}
    r.update(extra)
    return r


def _records(extracted, page=1):
    calc = generate_full_barlist(copy.deepcopy(extracted))
    return [r.model_dump() for r in convert_barlist_to_records(calc, "T", page)]


def _numeric(records):
    return [tuple(r.get(k) for k in NUMERIC_FIELDS) for r in records]


# ── 1. G01 ───────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def g01():
    from benchmark.gauntlet import g01_diagnostic as G
    return G.run_pipeline(G.load_fixture())


def test_g01_rows_quote_the_drawing_note_with_its_bbox(g01):
    recs = g01["records"]
    assert len(recs) == 2
    for r in recs:
        assert r["evidence_text"] == G01_NOTE
        assert r["bbox_xywh"] == (430, 1265, 680, 125)
        assert r["page_number"] == 1
        assert "@18oc" in r["description"] and "@18oc" not in r["evidence_text"]   # kept separate
        entries = json.loads(r["source_evidence_json"])
        assert r["source_evidence_count"] == len(entries) >= 1
        assert [e["text"] for e in entries if e["chosen"]] == [G01_NOTE]
        assert "engine_row_evidence" not in (r.get("needs_review_reason") or "")


def test_g01_review_reason_is_kept(g01):
    for r in g01["records"]:
        assert r["needs_review"] is True
        assert "mat count not stated on the drawing" in r["needs_review_reason"]


def test_g01_quantities_and_lengths_unchanged_by_evidence(g01, monkeypatch):
    from benchmark.gauntlet import g01_diagnostic as G
    monkeypatch.setattr(PD, "attach_drawing_evidence", lambda rows, sources: rows)
    without = G.run_pipeline(G.load_fixture())["records"]
    assert _numeric(g01["records"]) == _numeric(without)
    assert sorted((r["quantity"], r["length"]) for r in g01["records"]) == [("14", "31-2"), ("22", "20-4")]


# ── 2. several families ──────────────────────────────────────────────────────

def test_each_family_maps_to_its_own_callout():
    top = _vision("#5", "12in", "#5 @ 12 EW TOP", [100, 100, 80, 20], "top mat")
    bot = _vision("#4", "18in", "#4 @ 18 EW BOT", [100, 300, 80, 20], "bottom mat")
    src = EE.collect_sources({"rebar_callouts": [top, bot]})
    rows = EE.attach([_engine("#5", 7, "@12oc EW top mat"), _engine("#4", 9, "@18oc EW bottom mat"),
                      _engine("#5", 4, "@12oc EW bottom mat")], src)
    ev = [r[EE.DRAWING_EVIDENCE_KEY] for r in rows]
    assert (ev[0]["status"], ev[0]["text"], ev[0]["bbox"]) == (EE.MATCHED, "#5 @ 12 EW TOP", [100, 100, 80, 20])
    assert (ev[1]["status"], ev[1]["text"], ev[1]["bbox"]) == (EE.MATCHED, "#4 @ 18 EW BOT", [100, 300, 80, 20])
    # #5 @12 BOTTOM: the only #5@12 callout is explicitly TOP -> not this row's evidence
    assert ev[2]["status"] == EE.UNAVAILABLE and ev[2]["text"] == "" and ev[2]["bbox"] is None


def test_same_size_spacing_on_both_layers():
    a = _vision("#5", "12in", '#5 @ 12 EW; 2" CLR', [975, 1197, 120, 22], "top mat")
    b = _vision("#5", "12in", '#5 @ 12 EW; 3" CLR', [975, 1197, 120, 22], "bottom mat")
    src = EE.collect_sources({"rebar_callouts": [a, b]})
    tb, top, plain = (r[EE.DRAWING_EVIDENCE_KEY] for r in EE.attach(
        [_engine("#5", 12, "@12oc EW T&B"), _engine("#5", 6, "@12oc EW top mat"), _engine("#5", 6, "@12oc EW")], src))
    assert tb["status"] == EE.MATCHED and "2\" CLR" in tb["text"] and "3\" CLR" in tb["text"]
    assert tb["bbox"] == [975, 1197, 120, 22]           # both layers share the one leader bbox
    assert top["status"] == EE.MATCHED and top["text"] == '#5 @ 12 EW; 2" CLR'
    assert plain["status"] == EE.AMBIGUOUS and plain["text"] == "" and plain["bbox"] is None
    assert len(plain["source_evidence"]) == 2 and not any(e["chosen"] for e in plain["source_evidence"])


# ── 3. no fabricated evidence ────────────────────────────────────────────────

@pytest.mark.parametrize("row", [
    _engine("#4", 4, "Thickened edge, long sides"),       # counted row, nothing states 4 bars
    _engine("#6", 7, "@18oc EW"),                          # size not on the drawing
    _engine("#4", 7, "@12oc EW"),                          # spacing not on the drawing
    _engine("", 7, "@18oc EW"),                            # no size
])
def test_unmatched_engine_rows_get_no_evidence(row):
    src = EE.collect_sources({"rebar_callouts": [_vision("#4", "18in", G01_NOTE, [430, 1265, 680, 125], "slab")]})
    ev = EE.attach([row], src)[0][EE.DRAWING_EVIDENCE_KEY]
    assert ev["status"] == EE.UNAVAILABLE and ev["text"] == "" and ev["bbox"] is None
    text, bbox, entries, reasons = EE.record_fields(ev, 1)
    assert (text, bbox, entries, reasons) == ("", None, [], [EE.REASON_UNAVAILABLE])


def test_unmatched_row_record_is_blank_and_flagged_not_synthesized():
    struct = {"structure_ref": "S1", "structure_label": "pad", "dimensions": {"length": "8-6", "width": "6-6"},
              "rebar_callouts": EE.attach([_engine("#4", 4, "Thickened edge, long sides")], [])}
    rec = _records({"structures": [struct]})[0]
    assert rec["evidence_text"] == "" and rec["bbox_xywh"] is None
    assert rec["needs_review"] and EE.REASON_UNAVAILABLE in rec["needs_review_reason"]
    assert rec["description"] and rec["quantity"] == "4"


def test_model_notes_and_engine_rows_are_never_sources():
    struct = {"rebar_callouts": [
        _engine("#4", 22, "@18oc EW", evidence_text="22 #4 @18oc ew"),          # an engine row
        {"bar_size": "#4", "spacing": "18in", "notes": "#4@18 per model", "location": "slab"},  # no drawing text
    ], "param_extraction": {"provenance": {"bar_size": "UNRESOLVED"}, "evidence": {"bar_size": "#4@18"}}}
    assert EE.collect_sources(struct) == []


def test_bbox_is_dropped_when_invalid_or_on_another_page():
    assert EE.valid_bbox([1, 2, 0, 5]) is None and EE.valid_bbox([-1, 2, 3, 4]) is None
    assert EE.valid_bbox(["a", 2, 3, 4]) is None and EE.valid_bbox([1, 2, 3]) is None
    src = EE.collect_sources({"rebar_callouts": [_vision("#4", "18in", G01_NOTE, [1, 2, 3, 4], "slab", page=2)]})
    ev = EE.attach([_engine("#4", 22, "@18oc EW")], src)[0][EE.DRAWING_EVIDENCE_KEY]
    text, bbox, _, reasons = EE.record_fields(ev, 1)
    assert text == G01_NOTE and bbox is None and EE.REASON_PAGE_MISMATCH in reasons


def test_text_only_param_evidence_is_used_without_inventing_a_location():
    struct = {"rebar_callouts": [], "param_extraction": {
        "provenance": {"bar_size": "OBSERVED"}, "evidence": {"bar_size": G01_NOTE}}}
    ev = EE.attach([_engine("#4", 22, "@18oc EW")], EE.collect_sources(struct))[0][EE.DRAWING_EVIDENCE_KEY]
    assert ev["status"] == EE.MATCHED and ev["text"] == G01_NOTE and ev["bbox"] is None
    assert EE.record_fields(ev, 1)[3] == [EE.REASON_NO_LOCATION]


# ── 4. review reasons ────────────────────────────────────────────────────────

def test_dispatcher_review_reason_reaches_the_record():
    struct = {"structure_ref": "S1", "structure_label": "pad", "dimensions": {"length": "8-6", "width": "6-6"},
              "rebar_callouts": EE.attach([_engine("#4", 7, "@12oc EW", needs_review=True,
                                                   needs_review_reason="cover deferred to a referenced detail")],
                                          EE.collect_sources({"rebar_callouts": [
                                              _vision("#4", "12in", '#4 @ 12" O.C. EACH WAY', [5, 5, 50, 10], "mat")]}))}
    rec = _records({"structures": [struct]})[0]
    assert rec["needs_review"] and "cover deferred to a referenced detail" in rec["needs_review_reason"]
    assert rec["evidence_text"] == '#4 @ 12" O.C. EACH WAY' and rec["bbox_xywh"] == (5, 5, 50, 10)


# ── 5. no quantity / geometry change ─────────────────────────────────────────

def _g10_pad_a():
    return {"structures": [{
        "structure_ref": "Pad A", "structure_label": "New concrete equipment pad (AT&T walk-up cabinet)",
        "element_type": "equipment_pad", "dimensions": {"length": "8-6", "width": "6-6", "thickness": "0-8"},
        "rebar_callouts": [_vision("#4", "12in", '#4 REINFORCING BAR @ 12" O.C. EACH WAY', [200, 400, 300, 30],
                                   "pad mat, hooked down at thickened edge")]}]}


def _g10_params_stub(struct, archetype):
    return {"params": {"structure_label": "NEW AT&T WALK-UP-CABINET (W.U.C.) ON CONCRETE PAD",
                       "pad_length": "8'-6\"", "pad_width": "6'-6\"", "pad_thickness": "8\"",
                       "mats": [{"bar_size": "#4", "spacing": "12\"", "distribution": "EACH WAY",
                                 "verbatim": '#4 REINFORCING BAR @ 12" O.C. EACH WAY', "evidence_view": "SECTION"}],
                       # flat edge: a turned-down edge without total depth is withheld (no engine rows)
                       "edge_condition": "flat", "footing_depth": "",
                       "dowels": [], "cover_notes": [], "notes": []},
            "problems": [], "conflicts": [], "needs_review": False}


def test_g10_pad_a_engine_rows_identical_with_and_without_evidence(monkeypatch):
    """Corrected 2026-10-23: the first version passed no param_extractor, so the pad
    never reached an engine and the test compared Vision rows. It now asserts the
    engine path is taken before comparing."""
    def run():
        out = PD.apply_parametric_solvers(copy.deepcopy(_g10_pad_a()), None, param_extractor=_g10_params_stub)
        assert out["structures"][0]["parametric_plan"] == "VISTA_EQUIPMENT_PAD"
        assert all(c.get("source", "").startswith("vista_engine") for c in out["structures"][0]["rebar_callouts"])
        return _records(out)
    with_ev = run()
    monkeypatch.setattr(PD, "attach_drawing_evidence", lambda rows, sources: rows)
    without = run()
    assert with_ev and _numeric(with_ev) == _numeric(without)
    assert all(r["evidence_text"] == '#4 REINFORCING BAR @ 12" O.C. EACH WAY' for r in with_ev)
    # ...and that note came from the evidence link, not from anywhere else
    assert all(r["evidence_text"] != '#4 REINFORCING BAR @ 12" O.C. EACH WAY' for r in without)


def test_vision_only_structure_is_untouched():
    """G02/G03-style: no engine route, so no drawing_evidence key and the old
    record behaviour (incl. the existing fallback text) is unchanged."""
    struct = {"structure_ref": "Section A", "structure_label": "SWBD equipment foundation pad",
              "dimensions": {"length": "10-0", "width": "6-0", "thickness": "1-10"},
              "rebar_callouts": [_vision("#5", "12in", '#5 @ 12 EW; 2" CLR', [975, 1197, 120, 22], "top mat")]}
    calc = generate_full_barlist({"structures": [copy.deepcopy(struct)]})
    assert not any(EE.DRAWING_EVIDENCE_KEY in b for s in calc for b in s["bars"])
    recs = [r.model_dump() for r in convert_barlist_to_records(calc, "T", 1)]
    assert recs and all(r["evidence_text"] == '#5 @ 12 EW; 2" CLR' for r in recs)
