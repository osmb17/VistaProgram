"""cage_params + dimension authority through every Vision extraction path.

Drives the real page pipeline (``extract_bar_takeoff``) with a stubbed model
(no API): page map → {single-call | per-structure crops | remediation} →
filters/augmenters → dispatcher → Classic cage engine → BarRecords.
G06 = circular drilled pier (RBP), G07 = square pier with a red 5'-3" markup.
"""
from __future__ import annotations

import copy

import pytest
from PIL import Image

from tests.test_dimension_authority_extraction import _run as _schema_run
from tests.test_main_vision_authority import CIRC_P, RECT

G06_REF, G07_REF, PAD_REF = "DRILLED PIER RBP", "SQUARE PIER", "EQUIPMENT PAD"

G06_CAGE = {
    "archetype": "drilled_shaft_cage", **copy.deepcopy(CIRC_P),
    "cage_depth": {"verbatim": "10'-0\"", "authority": "DESIGN", "source_ref": "S2.1 DETAIL, printed"},
    "hole_diameter": {"verbatim": "2'-6\"", "authority": "DESIGN", "source_ref": "S2.1 DETAIL, printed",
                      "candidates": [{"verbatim": "3'-0\"", "authority": "MARKUP",
                                      "source_ref": "pencil note beside detail"}]},
    # model-generated reviewer decision: must be rejected on every path
    "_accepted": {"hole_diameter_ft": {"value": 3.0, "accepted_by": "model"}},
}
G07_CAGE = {
    "archetype": "rectangular_cage", **copy.deepcopy(RECT),
    "cage_length": {"verbatim": "5'-3\"", "authority": "MARKUP",
                    "source_ref": "ELEVATION, red handwritten dimension", "accepted_by": "model"},
}


def _struct(ref, cage, et):
    s = {"structure_ref": ref, "structure_label": ref, "element_type": et,
         "dimensions": {"length": "5'-3\""},
         "rebar_callouts": [{"bar_size": "#4", "quantity": 4, "bar_type": "fixed_qty",
                             "location": "vertical cage bars", "evidence_text": "VERTS"}]}
    if cage:
        s["cage_params"] = copy.deepcopy(cage)
    return s


G06 = _struct(G06_REF, G06_CAGE, "drilled_pier_cage")
G07 = _struct(G07_REF, G07_CAGE, "pier")
PAD = {"structure_ref": PAD_REF, "structure_label": PAD_REF, "element_type": "equipment_pad",
       "dimensions": {"length": "6'-0\"", "width": "4'-0\"", "thickness": "1'-0\""},
       "rebar_callouts": [{"bar_size": "#4", "quantity": 7, "bar_type": "fixed_qty",
                           "location": "bottom mat", "cut_length_raw": "5-6", "evidence_text": "#4 @ 12"}]}


class _Model:
    """Stubbed ClaudeExtractor: answers by call context."""

    def __init__(self, page_map, full=None, crops=None, remediation=None):
        self.page_map, self.full, self.crops, self.remediation = page_map, full, crops or [], remediation
        self.contexts = []

    def _call(self, prompt, image, **kw):
        ctx = kw.get("context") or ""
        self.contexts.append(ctx)
        if ctx.startswith("page_map"):
            return copy.deepcopy(self.page_map)
        if ctx.startswith("bar_takeoff_crop_"):
            return {"structures": [copy.deepcopy(self.crops[int(ctx.rsplit("_s", 1)[1])])]}
        if ctx.startswith("bar_takeoff_remediation"):
            return {"structures": copy.deepcopy(self.remediation or [])}
        if ctx.startswith("bar_takeoff_page"):
            return {"structures": copy.deepcopy(self.full or [])}
        return {}

    def _write_debug_file(self, *a, **k):
        pass


def _pm(names, bbox=False):
    out = {"page_type": "detail", "structures": []}
    for i, n in enumerate(names):
        s = {"name": n, "governing_detail": "pier cage stirrup spiral"}
        if bbox:
            s["bbox"] = [50 + i * 650, 50, 600, 600]
        out["structures"].append(s)
    return out


def _takeoff(tmp_path, model, monkeypatch):
    import src.bar_takeoff as bt
    real, seen = bt.apply_parametric_solvers, {}

    def spy(data, *a, **k):
        out = real(data, *a, **k)
        seen.update({s.get("structure_ref"): s for s in out.get("structures") or []})
        return out

    monkeypatch.setattr(bt, "apply_parametric_solvers", spy)
    from src.bar_takeoff import extract_bar_takeoff
    img = tmp_path / "p1.png"
    Image.new("RGB", (2100, 800), "white").save(img)
    recs, _ = extract_bar_takeoff([], 1, [], 2100, 800, img, "t", extractor=model)
    by = {}
    for r in recs:
        by.setdefault(r.structure_ref, {})[r.bar_mark] = r
    return by, seen


def _rows(recs):
    return {m: r.classic_engine_row["row"] for m, r in recs.items()}


def _pv(recs, field):
    return next(iter(recs.values())).classic_engine_row["provenance"][field]


def _check_g06(recs, struct):
    assert recs and all(r.classic_engine_row for r in recs.values())
    depth, dia = _pv(recs, "cage_depth_ft"), _pv(recs, "hole_diameter_ft")
    assert (depth["authority"], depth["resolution"], depth["verbatim"], depth["source_ref"]) == (
        "DESIGN", "RESOLVED", "10'-0\"", "S2.1 DETAIL, printed")
    assert (dia["authority"], dia["value"], dia["accepted_by"]) == ("DESIGN", 2.5, None)
    assert ("MARKUP", 3.0) in {(c["authority"], c["value"]) for c in dia["candidates"]}
    info = struct["cage_params_extraction"]
    assert info["source"] == "main_vision" and info["archetype"] == "drilled_shaft_cage"
    assert info["rejected_reviewer_keys"] == ["drilled_shaft_cage._accepted"] and info["needs_review"]
    assert all(r.needs_review for r in recs.values())
    plain = {k: v for k, v in G06_CAGE.items() if k not in ("archetype", "_accepted")}
    assert _rows(recs) == _rows(_schema_run(plain, label=f"{G06_REF} cage"))


def _check_g07(recs, struct):
    assert set(recs) == {"S600", "400", "401"}
    assert struct["parametric_plan"] == "CAGE_RECTANGULAR"
    assert struct["cage_params_extraction"]["rejected_reviewer_keys"] == ["rectangular_cage.cage_length.accepted_by"]
    pv = _pv(recs, "cage_length_ft")
    assert (pv["class"], pv["authority"], pv["resolution"], pv["provisional"], pv["accepted_by"]) == (
        "OBSERVED", "MARKUP", "UNRESOLVED", True, None)
    assert pv["verbatim"] == "5'-3\"" and pv["source_ref"] == "ELEVATION, red handwritten dimension"
    assert [c["verbatim"] for c in pv["candidates"]] == ["5'-3\""]
    da = recs["S600"].classic_engine_row["dimension_authority"]
    assert da["approval_ready"] is False and "cage_length_ft" in da["blocking"]
    assert _rows(recs) == _rows(_schema_run(RECT))    # unchanged fabrication


def test_single_call_path(tmp_path, monkeypatch):
    m = _Model(_pm([G06_REF, G07_REF]), full=[G06, G07])
    by, st = _takeoff(tmp_path, m, monkeypatch)
    assert not any(c.startswith(("bar_takeoff_crop_", "bar_takeoff_remediation")) for c in m.contexts)
    _check_g06(by[G06_REF], st[G06_REF])
    _check_g07(by[G07_REF], st[G07_REF])


def test_per_structure_crop_path(tmp_path, monkeypatch):
    m = _Model(_pm([G06_REF, G07_REF, PAD_REF], bbox=True), crops=[G06, G07, PAD])
    by, st = _takeoff(tmp_path, m, monkeypatch)
    assert sum(c.startswith("bar_takeoff_crop_") for c in m.contexts) == 3
    assert not any(c.startswith("bar_takeoff_page") for c in m.contexts)
    _check_g06(by[G06_REF], st[G06_REF])
    _check_g07(by[G07_REF], st[G07_REF])
    assert not any(r.classic_engine_row for r in by[PAD_REF].values())   # non-cage untouched
    assert "cage_params_extraction" not in st[PAD_REF]


def test_remediation_path(tmp_path, monkeypatch):
    m = _Model(_pm([G06_REF, G07_REF, PAD_REF]), full=[PAD], remediation=[G06, G07])
    by, st = _takeoff(tmp_path, m, monkeypatch)
    assert any(c.startswith("bar_takeoff_remediation") for c in m.contexts)
    _check_g06(by[G06_REF], st[G06_REF])
    _check_g07(by[G07_REF], st[G07_REF])
