"""Rule 0b: the detail identifier may sit only on callout-only reads.

Production, PRO v23 (2026-11-08, upload 222435): cage_params came back only on reads with
no detail letter (the plan view and the section crop, whose diameter read "ddedit"); the
letter "B" came back only on two callout-only reads. The section refused alone and the two
"Detail B" callout reads shipped generic rows: 4 #6 twice (one with a 5'-6" length), 3 + 6
and 3 + 1 #3 ties. Joined, it is one cage "Detail B"; it still refuses (no readable
diameter in any cage read) and lists every family as withheld, with no generic rows.
"""
from __future__ import annotations

import copy

from src.parametric_dispatcher import associate_cage_views
from tests.test_page_cage_pass import _run_page, _sig
from tests.test_pole_base_partial_facts import SECTION


def _section(ref="Pole Foundation Section (title cropped)", verts="4-NO.6 BARS 66\" LONG AT QUARTER POINTS", size="#6"):
    cp = copy.deepcopy(SECTION)
    cp.update(structure_label="Pole Foundation (drilled pier) Section",
              hole_diameter={"verbatim": "ddedit", "authority": "UNKNOWN", "source_ref": "garbled"})
    cp["vertical_bars"] = [{"bar_size": size, "verbatim": verts}]
    return {"structure_ref": ref, "structure_label": "Pole Foundation (drilled pier) Section",
            "element_type": "pier", "page_number": 1, "dimensions": {}, "rebar_callouts": [], "cage_params": cp}


def _callouts(ref="Detail B", gov="B", label="Light Standard Foundation (24\" Round Base)", six=4):
    return {"structure_ref": ref, "structure_label": label, "element_type": "pier", "governing_detail_ref": gov,
            "page_number": 1, "dimensions": {"length": "2-0", "width": "2-0"},
            "rebar_callouts": [
                {"bar_size": "#6", "quantity": six, "bar_type": "fixed_qty", "location": "vertical bars at quarter points",
                 "length": "5-6", "evidence_text": "4-NO.6 BARS 66\" LONG AT QUARTER POINTS"},
                {"bar_size": "#3", "quantity": 3, "bar_type": "fixed_qty", "location": "top ties within top 5\""},
                {"bar_size": "#3", "spacing": "12in", "bar_type": "grid", "location": "ties below top ties"}]}


def _views(out):
    return [(s.get("structure_ref"), s.get("view_association")) for s in out if s.get("view_of")]


def test_callout_only_detail_reads_anchor_the_single_unidentified_cage():
    out = associate_cage_views([_section(), _callouts(), _callouts(label="Light Standard Foundation (Detail B)")])
    primary = next(s for s in out if not s.get("view_of"))
    assert primary["structure_ref"] == "Detail B"
    assert primary["cage_views"]["primary_ref_as_read"] == "Pole Foundation Section (title cropped)"
    assert _views(out) == [("Detail B", "single_cage_unidentified_detail")] * 2
    assert all(s["rebar_callouts"] == [] for s in out if s.get("view_of"))


def test_two_detail_letters_are_not_guessed():
    out = associate_cage_views([_section(), _callouts(), _callouts(ref="Detail C", gov="C")])
    assert _views(out) == []


def test_two_unidentified_cages_are_not_guessed():
    other = _section(ref="Pier section 2", verts="8-NO.8 BARS AT EQUAL SPACING", size="#8")
    out = associate_cage_views([_section(), other, _callouts()])
    assert not any(s.get("view_association") == "single_cage_unidentified_detail" for s in out)


def test_a_count_that_disagrees_is_not_joined():
    out = associate_cage_views([_section(), _callouts(six=6)])
    assert _views(out) == []


def test_pipeline_shape_of_upload_222435_gives_one_refused_cage_and_no_generic_rows():
    plan = _section(ref="PLAN VIEW")
    plan["cage_params"].update(cage_depth={"verbatim": "", "authority": "UNKNOWN"},
                               hole_diameter={"verbatim": "", "authority": "UNKNOWN"}, rings=[])
    plan["cage_params"]["vertical_bars"] = [{"bar_size": "#6", "verbatim": "NO.6 BARS 4 PLACES"}]
    regions = [[plan], [], [], [_section()]]
    whole = [_callouts(), _callouts(label="Light Standard Foundation (Detail B) - Plan View + Elevation")]
    bars, review = _run_page(regions, whole)
    cages = [it for it in review if str(it.get("plan_code") or "").startswith("CAGE")]
    assert [it["structure_ref"] for it in cages] == ["Detail B"]
    assert bars == [], _sig(bars)
    held = {(c["bar_size"], c.get("quantity")) for c in cages[0]["withheld_callouts"]}
    assert ("#6", 4) in held and any(s == "#3" for s, _ in held)
