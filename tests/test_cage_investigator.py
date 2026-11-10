"""Engineering Investigator V1 (src/cage_investigator.py).

The UCSB pole base ("LIGHT STANDARD FDN. DET. B") is the motivating drawing: a 66" straight
vertical printed in a 60" pier, a sticky note asking for 48", a typed "24\\" BASE" over
corrupted CAD text, Note 1's 135° tie hooks against the engine's placeholder ring lap, and a
tie count the drawing gives only as zones. Each check here is general; the fixtures are
hand-built contracts, not that drawing.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from src import cage_investigator as inv
from src.derived_recalc import fabrication_restricted

_VERTS, _RINGS = inv._VERTS, inv._RINGS


def _row(rule, size, qty, withheld=None, **extra):
    return {"bar_size": size, "quantity": qty, "needs_review_reason": "",
            "classic_engine_row": {"row": {"source_rule": rule, "length_in": 54.0},
                                   "inputs": extra.get("inputs") or {}, "provenance": extra.get("prov") or {},
                                   "fabrication_withheld": withheld}}


def _cage(ref="Detail B", inputs=None, prov=None, rows=None, notes=(), withhold=True):
    inputs = {"cage_depth_ft": 5.0, "hole_diameter_ft": 2.0, "cover_in": 3.0, "vert_bar_size": "#6", "vert_count": 4,
              "top_clear_in": 2.0, "bot_clear_in": 4.0, "ring_bar_size": "#3", "ring_schedule": "3@1.66667, bal@12",
              **(inputs or {})}
    prov = prov or {}
    held = {"token": "unverified_dimension", "why": "x"} if withhold else None
    rows = rows or [_row(_VERTS, "#6", 4, held), _row(_RINGS, "#3", 7, held)]
    for r in rows:
        r["classic_engine_row"]["inputs"] = inputs
        r["classic_engine_row"]["provenance"] = prov
    return {"structure_ref": ref, "parametric_plan": "CAGE_DRILLED_PIER", "rebar_callouts": rows,
            "cage_params": {"archetype": "drilled_shaft_cage", "notes": list(notes)}}


def _run(structs, page_bars=()):
    findings, steps = [], []
    inv.investigate_solved(structs, findings, page_bars, [], steps)
    return {f["check"]: f for f in findings}, steps


# ── before solving ──────────────────────────────────────────────────────────

def _read(hd):
    return {"structure_ref": "Pole Foundation Section", "page_number": 1,
            "cage_params": {"archetype": "drilled_shaft_cage", "hole_diameter": hd}}


TYPED = [{"id": "E1", "kind": "text_layer", "text": '24" BASE', "attributes": {"font": "Calibri-Light"}}]


def test_a_corrupted_diameter_takes_the_typed_text_as_an_unverified_candidate():
    s = _read({"verbatim": "ddedit", "authority": "UNKNOWN"})
    findings = []
    assert inv.enrich_cage_reads([s], TYPED, findings) == 1
    hd = s["cage_params"]["hole_diameter"]
    assert hd["verbatim"] == '24" BASE' and hd["authority"] == "UNKNOWN" and "possible override" in hd["source_ref"]
    checks = {f["check"]: f for f in findings}
    assert checks["corrupted_cad_text"]["severity"] == "info"
    assert "Is the cage diameter 24\"" in checks["diameter_from_typed_text"]["question"]


def test_a_readable_diameter_is_never_replaced_and_a_disagreement_is_a_conflict():
    s = _read({"verbatim": "2'-6\"", "authority": "DESIGN"})
    findings = []
    assert inv.enrich_cage_reads([s], TYPED, findings) == 0
    assert s["cage_params"]["hole_diameter"]["verbatim"] == "2'-6\""
    assert findings[0]["check"] == "diameter_text_disagrees" and findings[0]["severity"] == "conflict"


def test_two_typed_diameters_are_not_chosen_between():
    s = _read({"verbatim": "", "authority": "UNKNOWN"})
    two = TYPED + [{"id": "E2", "kind": "text_layer", "text": '30" DIA', "attributes": {}}]
    findings = []
    assert inv.enrich_cage_reads([s], two, findings) == 0
    assert findings[0]["check"] == "diameter_text_ambiguous"


# ── after solving ───────────────────────────────────────────────────────────

POLE_PROV = {"vert_length_in": {"class": "UNRESOLVED", "value": 54.0, "printed_in": 66.0, "markup_in": 48.0,
                                "markup_evidence": 'PDF comment by zavalac (2022-08-16): "48" not 66""'},
             "ring_schedule": {"class": "UNRESOLVED"},
             "brace_count": {"class": "COMPANY_STANDARD"}}


def test_the_pole_base_contract_raises_each_question_and_rewrites_nothing():
    held = {"token": "ring_lap_unconfirmed", "placeholder_lap_in": 36.0, "why": "x"}
    cage = _cage(prov=POLE_PROV, notes=["1. TIES SHALL HAVE AT EACH END A 135 DEGREE HOOK BEND"],
                 rows=[_row(_VERTS, "#6", 4, {"token": "unverified_dimension"}), _row(_RINGS, "#3", 7, held)])
    before = copy.deepcopy(cage)
    f, steps = _run([cage])
    assert f["bar_longer_than_concrete"]["severity"] == "impossible"
    assert f["comment_revises_printed_value"]["severity"] == "conflict"
    assert "Is the tie count 7?" in f["ring_count_derived"]["question"]
    assert "48\"" in f["ties_below_verticals"]["statement"]
    assert "135° hooks" in f["hook_note_vs_lap"]["statement"]
    assert f["shop_default_braces"]["severity"] == "info"
    assert "ring_count_mismatch" not in f and "cage_does_not_fit" not in f
    assert len(steps) <= inv.MAX_STEPS and inv.MODEL_CALLS == 0
    assert [c["quantity"] for c in cage["rebar_callouts"]] == [c["quantity"] for c in before["rebar_callouts"]]


def test_a_clean_cage_raises_no_conflict():
    f, _ = _run([_cage(prov={"vert_length_in": {"class": "OBSERVED", "value": 54.0}})])
    assert not [k for k, v in f.items() if v["severity"] in ("impossible", "conflict")]


def test_a_cover_that_leaves_no_cage_is_impossible():
    f, _ = _run([_cage(inputs={"hole_diameter_ft": 0.5, "cover_in": 3.0})])
    assert f["cage_does_not_fit"]["severity"] == "impossible"


def test_a_family_listed_twice_or_restated_by_a_second_read_is_a_conflict():
    class Bar:
        def __init__(self, ref, label, size, qty):
            self.structure_ref, self.structure_label, self.bar_size, self.quantity = ref, label, size, qty
            self.classic_engine_row = None
    cage = _cage(rows=[_row(_VERTS, "#6", 4), _row(_VERTS, "#6", 4), _row(_RINGS, "#3", 7)])
    f, _ = _run([cage], [Bar("Detail B", "Light Standard Foundation (Plan View)", "#6", 4),
                         Bar("S1", "Slab", "#6", 4)])
    assert f["duplicate_family"]["severity"] == "conflict"
    assert "second read" in f["family_restated_outside_cage"]["question"]
    assert "Slab" not in f["family_restated_outside_cage"]["structure_ref"]


def test_a_severe_finding_withholds_an_otherwise_released_row_and_accept_keeps_it():
    cage = _cage(prov={"vert_length_in": {"class": "UNRESOLVED", "value": 54.0, "printed_in": 66.0}}, withhold=False)
    findings, _ = [], []
    inv.investigate_solved([cage], findings, [], [], [])
    assert inv.apply_findings_to_rows([cage], findings) >= 1
    vert = cage["rebar_callouts"][0]
    assert vert["classic_engine_row"]["fabrication_withheld"]["token"] == inv.ENGINEERING_CONFLICT_TOKEN
    assert vert["needs_review_reason"].startswith(inv.ENGINEERING_CONFLICT_TOKEN)
    row = {"NeedsReview": "False", "NeedsReviewReason": vert["needs_review_reason"]}   # after "Accept flagged"
    assert fabrication_restricted(row)


# ── the real drawing (private; skipped when absent) ─────────────────────────

_PDF = Path("/Users/osmb/VistaSteel/14 Foot Pole Base Detail - Ground Box Detail (1).pdf")


def test_the_pole_base_pdf_yields_its_typed_overlay_and_its_comment():
    if not _PDF.exists():
        pytest.skip("private drawing not present")
    from src.pdf_comments import read_pdf_comments
    ev = inv.collect_page_evidence(_PDF, 1, read_pdf_comments(_PDF), [])
    typed = inv._typed_diameters(ev)
    assert list(typed) == [24.0] and typed[24.0][0]["attributes"]["font"] == "Calibri-Light"
    comment = next(e for e in ev if e["kind"] == "pdf_comment" and "48" in e["text"])
    assert comment["authority"] == "MARKUP" and comment["attributes"]["author"] == "zavalac"
    assert comment["location"] and comment["location"][0] > 300        # beside the vertical-bar callout
