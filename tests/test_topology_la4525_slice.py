"""
RTL slice 1 — LA4525 headwall marks 524–527 as a truth fixture for the GENERIC
topology layer (src/topology).

Proves: physical structure geometry + reinforcement family + face + plan-derived
bends + evidence from multiple views → fabricated pieces, without touching the
production pipeline.

Reference: claude/la4525_detailing_workflow_notes.md (truth values; Q7, Q10 open).
Nothing here derives B/C or encodes an LA4525 observation as an engineering rule.
"""

from __future__ import annotations

import ast
import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

from src.topology import (
    EvidenceKind, Structure, check_bend_angle_vs_kink, derive_kink_slots,
    implied_bend_angle_deg, map_pieces_to_slots, provenance, render_tree, trace,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "la4525_headwall_topology.json"
FAM = "fam_wall_horiz"

TRUTH = {  # mark: (kink, face, B, C, H, K, O, length) — approved barlist, unchanged v0 → R1
    "524": ("k_lower", "soil",    "4-8",  "3-6", "1-8", "3-1", "7-9", "8-2"),
    "525": ("k_lower", "exposed", "4-4",  "3-6", "1-8", "3-1", "7-5", "7-10"),
    "526": ("k_upper", "soil",    "4-1",  "3-6", "1-8", "3-1", "7-2", "7-7"),
    "527": ("k_upper", "exposed", "3-11", "3-6", "1-8", "3-1", "7-0", "7-5"),
}


@pytest.fixture(scope="module")
def raw() -> dict:
    return json.loads(FIXTURE.read_text())


@pytest.fixture(scope="module")
def s(raw) -> Structure:
    return Structure.from_dict(raw)


# 1. the structure contains the wall path
def test_structure_contains_wall_path(s):
    wall = s.region("wall")
    assert wall.kind == "wall" and wall.path is not None
    assert [g.seg_id for g in wall.path.segments] == ["seg_wing", "seg_main", "seg_return"]
    assert wall.path.plane == "plan"
    assert {f.name for f in wall.faces} == {"soil", "exposed"}


# 2. the two plan kinks are represented independently
def test_two_kinks_independent(s):
    kinks = {k.kink_id: k for k in s.region("wall").path.kinks}
    assert set(kinks) == {"k_lower", "k_upper"}
    assert kinks["k_lower"].turn_deg == 30.0
    assert kinks["k_upper"].turn_deg == pytest.approx(28.404)
    assert (kinks["k_lower"].from_seg, kinks["k_lower"].to_seg) == ("seg_wing", "seg_main")
    assert (kinks["k_upper"].from_seg, kinks["k_upper"].to_seg) == ("seg_main", "seg_return")


# 3. the family retains host region, direction, faces, size, spacing
def test_family_design_intent(s):
    fam = s.family(FAM)
    assert fam.region_id == "wall"
    assert fam.direction == "horizontal"
    assert fam.faces == ["soil", "exposed"]
    assert fam.bar_size == "#5" and fam.spacing_in == 12.0
    assert fam.follows_path is True


# 4. design intent (Family) is separate from fabrication (Piece)
def test_family_separate_from_pieces(s, raw):
    fam_keys = set(raw["families"][0])
    assert not fam_keys & {"mark", "legs", "qty", "length"}      # intent carries no fabrication data
    pieces = s.pieces_of(FAM)
    assert len(pieces) == 4 and all(p.family_id == FAM for p in pieces)
    assert all(p.bar_size == s.family(FAM).bar_size for p in pieces)


# 5. two kinks × two faces → four physical piece identities
def test_kinks_times_faces_gives_four_slots(s):
    slots = derive_kink_slots(s, FAM)
    assert len(slots) == 4
    assert {(x.kink_id, x.face) for x in slots} == {
        ("k_lower", "soil"), ("k_lower", "exposed"), ("k_upper", "soil"), ("k_upper", "exposed")}
    assert len({x.slot_id for x in slots}) == 4
    # pure geometry: both kinks turn right, so the left (soil) face is outside of the bend
    for x in slots:
        assert x.outside_of_bend == (x.face == "soil")


# 6. 524–527 map uniquely onto those four identities
def test_marks_map_one_to_one(s):
    m = map_pieces_to_slots(s, FAM)
    assert m.is_one_to_one, (m.empty_slots, m.unplaced_pieces, m.collisions)
    got = {(sid.split("@")[1].split("/")[0], sid.split("/")[1]): p.mark for sid, p in m.assignments.items()}
    assert got == {(v[0], v[1]): mk for mk, v in TRUTH.items()}


# 7. bend dimensions are preserved, not flattened; 8. H is accepted
def test_bend_dims_preserved_including_h(s):
    for p in s.pieces_of(FAM):
        _, _, B, C, H, K, O, L = TRUTH[p.mark]
        assert p.legs == {"B": B, "C": C, "H": H, "K": K, "O": O}
        assert p.length == L and p.qty == 8
        assert "H" in p.legs          # engine BarRow has no H column (documented in the proposal)


def test_engine_barrow_has_no_h_column_today():
    """Documents the current gap the open leg map closes. If the engine gains an
    H column, update the proposal and this note — it is not a topology failure."""
    from dataclasses import fields
    from vistadetail.engine.schema import BarRow
    assert "leg_h_in" not in {f.name for f in fields(BarRow)}


# Geometry relationships we understand (validation only — nothing is derived)
def test_truth_leg_relationships(s):
    for p in s.pieces_of(FAM):
        B, C, H, K, O = (p.leg_in(x) for x in "BCHKO")
        assert p.length_in() == B + C, p.mark
        assert O == B + K, p.mark
        assert math.hypot(H, K) == pytest.approx(C, abs=0.25), p.mark


# 9. provenance identifies which source established which property
def test_property_level_provenance(s):
    k_lower = next(k for k in s.region("wall").path.kinks if k.kink_id == "k_lower")
    fam, p524 = s.family(FAM), next(p for p in s.pieces if p.mark == "524")

    def views(obj, prop):
        return {e.view_id for e in provenance(obj, prop) if e.view_id}

    assert views(k_lower, "turn_deg") == {"s7_plan"}                    # 30° ← plan
    assert views(fam, "bar_size") == views(fam, "spacing_in") == {"s7_sec_aa"}  # #5 @ 12 ← section callout
    assert views(p524, "legs") >= {"bl_v0", "bl_r1"}                    # dims ← barlists
    assert views(p524.bends[0], "at_kink") == {"p3_plan_markup"}        # location ← detailer markup
    face_ev = provenance(p524, "face")
    assert {e.kind for e in face_ev} == {EvidenceKind.CROSS_VIEW}       # face is inferred, not observed
    assert any("NOT a rule" in e.note for e in face_ev)
    assert {s.view(v).stage for v in views(p524, "legs")} == {"detailing", "resubmittal"}


# 10. unresolved information stays explicitly unresolved
def test_unresolved_is_explicit(s):
    main = next(g for g in s.region("wall").path.segments if g.seg_id == "seg_main")
    assert main.length_in is None
    assert [e.open_question for e in provenance(main, "length_in")] == ["Q10"]
    for p in s.pieces_of(FAM):
        assert any(e.kind == EvidenceKind.UNRESOLVED and e.open_question == "Q7"
                   for e in provenance(p, "legs")), p.mark
        assert p.shape_code is None
    assert {q.qid for q in s.open_questions} == {"Q7", "Q10"}


# 11. serialization round-trip preserves the topology
def test_json_round_trip(s, raw):
    again = Structure.from_dict(json.loads(json.dumps(s.to_dict())))
    assert again.to_dict() == s.to_dict()
    expected = {k: v for k, v in raw.items() if not k.startswith("_")}
    assert s.to_dict() == expected


# 12. the 524/525 angle mismatch is reported, not hidden; 526/527 agree
def test_angle_discrepancy_reported_not_hidden(s):
    findings = {f.subject.split()[1]: f for f in check_bend_angle_vs_kink(s, FAM, tol_deg=0.5)}
    for mk in ("526", "527"):
        assert findings[mk].status == "agree"
        assert abs(findings[mk].delta) < 0.1
    for mk in ("524", "525"):
        f = findings[mk]
        assert f.status == "discrepancy"
        assert f.expected == 30.0 and f.observed == pytest.approx(28.39, abs=0.05)
        assert "Q7" in f.open_questions
    # nothing normalized
    k = next(k for k in s.region("wall").path.kinks if k.kink_id == "k_lower")
    assert k.turn_deg == 30.0
    assert next(p for p in s.pieces if p.mark == "524").legs["H"] == "1-8"
    assert implied_bend_angle_deg(s.pieces[0], s.pieces[0].bends[0]) == pytest.approx(28.39, abs=0.05)


def test_truth_case_outside_leg_observation(s):
    """LA4525 consistency OBSERVATION (not a rule): at each kink the
    outside-of-bend piece carries the longer B leg."""
    m = map_pieces_to_slots(s, FAM)
    slots = {x.slot_id: x for x in derive_kink_slots(s, FAM)}
    for kid in ("k_lower", "k_upper"):
        pair = {slots[sid].outside_of_bend: p for sid, p in m.assignments.items() if slots[sid].kink_id == kid}
        assert pair[True].leg_in("B") > pair[False].leg_in("B")


def test_render_and_trace_are_human_readable(s):
    tree = render_tree(s, FAM)
    assert "lower kink: turn 30.0° right" in tree and "mark 524" in tree
    k = next(k for k in s.region("wall").path.kinks if k.kink_id == "k_lower")
    assert trace(s, k, "turn_deg")[0].startswith("OBSERVED: S-7 PLAN")


# 13. production behavior unchanged: package is isolated in both directions
def test_topology_imports_nothing_from_production():
    pkg = ROOT / "src" / "topology"
    for py in pkg.glob("*.py"):
        for node in ast.walk(ast.parse(py.read_text())):
            if isinstance(node, ast.ImportFrom):
                assert node.level >= 1 or not (node.module or "").startswith("src"), py.name
            if isinstance(node, ast.Import):
                assert not any(a.name.startswith("src") for a in node.names), py.name


def test_no_production_module_imports_topology():
    for py in (ROOT / "src").rglob("*.py"):
        if "topology" in py.parts:
            continue
        txt = py.read_text(errors="ignore")
        assert "src.topology" not in txt and "from .topology" not in txt and "from . import topology" not in txt, py


def test_import_does_not_load_pipeline_modules():
    code = ("import sys, src.topology; "
            "bad=[m for m in sys.modules if m.startswith('src.') and not m.startswith('src.topology')]; "
            "print(bad); sys.exit(1 if bad else 0)")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
