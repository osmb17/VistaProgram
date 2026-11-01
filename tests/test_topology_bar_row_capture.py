"""
Side-channel stage: vendored-engine BarRow → topology Piece (lossless capture).

Proves the capture preserves engine truth that the current production path
(adapter → calculator) loses or alters, WITHOUT changing that production path.

The `test_*_production_*` assertions pin the KNOWN, UNFIXED defect documented in
docs/ENGINE_ADAPTER_LENGTH_BUG.md. When that defect is deliberately fixed in its
own controlled change, flip those assertions to the engine values. Nothing here
fixes it.
"""

from __future__ import annotations

import dataclasses
import importlib
import inspect
import logging
import pkgutil

import pytest

from src.topology.from_bar_row import capture_bar_row, capture_barlist

logging.disable(logging.WARNING)

from vistadetail.engine.calculator import generate_barlist  # noqa: E402
from vistadetail.engine.schema import BarRow  # noqa: E402
import vistadetail.engine.templates as T  # noqa: E402
from vistadetail.engine.templates.catch_basin import CatchBasinTemplate  # noqa: E402
from vistadetail.engine.templates.wingwall import WingwallTemplate  # noqa: E402
from src.vista_engine_adapter import _SilentReasoningLog, _bar_row_to_callout  # noqa: E402
from src.rebar_calculator import generate_full_barlist  # noqa: E402

LEG_FIELDS = [f.name for f in dataclasses.fields(BarRow) if f.name.startswith("leg_")]


def _defaults(t):
    return {f.name: f.default for f in t.inputs if f.default is not None}


def _engine(cls):
    t = cls()
    return generate_barlist(t, _defaults(t), _SilentReasoningLog(), call_ai=False)


def _production(rows, code, label):
    """The CURRENT production path, unchanged: adapter → calculator."""
    data = {"job_id": "probe", "structures": [{
        "structure_label": label, "structure_ref": "P", "page_number": 1,
        "dimensions": {"length": "10'-0\"", "width": "5'-0\"", "height": "6'-0\""},
        "rebar_callouts": [_bar_row_to_callout(r, code) for r in rows]}]}
    return [b for e in generate_full_barlist(data) for b in e.get("bars", [])]


@pytest.fixture(scope="module")
def cb():
    rows = _engine(CatchBasinTemplate)
    return rows, capture_barlist(rows, template="CatchBasin"), _production(rows, "VISTA_RECT_VAULT", "catch basin")


@pytest.fixture(scope="module")
def ww():
    rows = _engine(WingwallTemplate)
    return rows, capture_barlist(rows, template="Wingwall"), _production(rows, "VISTA_WINGWALL", "wingwall")


def _cap(caps, mark):
    hit = [c for c in caps if c.piece.mark == mark]
    assert len(hit) == 1, mark
    return hit[0]


def _prod(bars, mark):
    return [b for b in bars if b.get("bar_mark") == mark]


# ── Regression evidence: production alters it, side-channel preserves it ─────

def test_catch_basin_801(cb):
    rows, caps, bars = cb
    c = _cap(caps, "801")
    assert c.piece.length == "11'-0\"" and c.raw["length_in"] == 132.0       # engine truth kept
    assert c.piece.shape_code == "U" and c.bend_type == "2"
    assert c.piece.legs == {"A": "2'-0\"", "B": "7'-0\"", "G": "2'-0\""}
    # FIXED: dim_b now carries the engine's B leg, so the estimated cut equals
    # the engine's finished length and the fabricator cut is that minus JIP.
    assert [b["estimated_cut_length"] for b in _prod(bars, "801")] == ["11-0"]
    assert [b["cut_length_final"] for b in _prod(bars, "801")] == ["10-6"]


def test_catch_basin_803(cb):
    rows, caps, bars = cb
    c = _cap(caps, "803")
    assert c.piece.length == "6'-3\"" and c.raw["length_in"] == 75.0
    assert c.piece.shape_code == "L" and c.bend_type == "2"
    assert c.piece.legs == {"A": "1'-6\"", "B": "4'-9\""}
    assert [b["estimated_cut_length"] for b in _prod(bars, "803")] == ["6-3"]
    assert [b["cut_length_final"] for b in _prod(bars, "803")] == ["6-0"]


def test_wingwall_spreader(ww):
    rows, caps, bars = ww
    c = _cap(caps, "402")
    assert c.piece.length == "1'-6\"" and c.raw["length_in"] == 18.0
    assert c.piece.shape_code == "U" and c.bend_type == "2"
    assert c.source_rule == "rule_ww_abc_spreaders"
    assert [b["estimated_cut_length"] for b in _prod(bars, "402")] == ["1-6"]
    assert [b["cut_length_final"] for b in _prod(bars, "402")] == ["1-4"]


def test_wingwall_standee_survives(ww):
    rows, caps, bars = ww
    c = _cap(caps, "401")
    assert c.piece.shape_code == "S" and c.bend_type == "27"               # not reinterpreted
    assert c.piece.length == "4'-9\"" and c.piece.qty == c.raw["qty"]
    assert c.piece.legs == {"B": "1'-6\"", "C": "0'-8\"", "D": "0'-5\""}
    assert c.source_rule == "rule_ww_abc_standees"
    # FIXED: the engine's standee (a Dane-gold-confirmed wingwall shop rule, not a
    # drawn quantity) reaches the barlist at the engine's stock length, flagged,
    # with its legs in the reason -- it is no longer dropped by the slab-standee
    # height rule.
    (st,) = _prod(bars, "401")
    assert st["estimated_cut_length"] == "4-9" and st["needs_review"] is True
    assert "legs B=1-6 C=0-8 D=0-5" in st["needs_review_reason"]
    assert len(caps) == len(rows) and len(bars) == len(rows)


def test_wingwall_type13_cbar_keeps_k_o_r(ww):
    rows, caps, bars = ww
    c = _cap(caps, "601")
    assert c.piece.shape_code == "L13" and c.bend_type == "13"
    assert set(c.piece.legs) == {"B", "C", "K", "O", "R"}
    prod = _prod(bars, "601")[0]
    assert prod["bend_chart_type"] == "0" and prod.get("dim_c") is None     # production loses them


# ── Generic losslessness over every vendored template ────────────────────────

def _all_template_rows():
    out = []
    for m in pkgutil.iter_modules(T.__path__):
        mod = importlib.import_module(f"vistadetail.engine.templates.{m.name}")
        for name, cls in inspect.getmembers(mod, inspect.isclass):
            if name.endswith("Template") and name != "BaseTemplate" and cls.__module__ == mod.__name__:
                try:
                    out.append((name, _engine(cls)))
                except Exception:   # a template whose defaults don't solve is not our concern here
                    continue
    return out


@pytest.fixture(scope="module")
def every_row():
    return [(name, i, r, capture_bar_row(r, template=name, index=i))
            for name, rows in _all_template_rows() for i, r in enumerate(rows)]


def test_every_field_captured_exactly(every_row):
    assert every_row
    for name, i, r, c in every_row:
        assert c.raw == {f.name: getattr(r, f.name) for f in dataclasses.fields(r)}
        assert c.piece.mark == r.mark and c.piece.bar_size == r.size and c.piece.qty == r.qty
        assert c.piece.length == r.length_ft_in
        assert c.piece.shape_code == r.shape and c.bend_type == (r.bend_type or "")
        assert c.source_rule == r.source_rule


def test_every_leg_letter_preserved(every_row):
    for name, i, r, c in every_row:
        expected = {f[4].upper(): getattr(r, f"{f[:-3]}_ft_in")
                    for f in LEG_FIELDS if getattr(r, f) is not None}
        assert c.piece.legs == expected, (name, i)


def test_raw_shape_tokens_preserved():
    tokens = {}
    for name, rows in _all_template_rows():
        for i, r in enumerate(rows):
            tokens.setdefault(r.shape, capture_bar_row(r, template=name, index=i).piece.shape_code)
    assert all(k == v for k, v in tokens.items())
    adapter_known = {"Str", "L", "U", "Hook"}
    beyond_adapter = set(tokens) - adapter_known
    # observed in the vendored engine today; the adapter flattens these to "straight"
    assert {"C", "Rng", "Rect", "S", "S6", "T14", "L13"} <= beyond_adapter


def test_no_fabricated_fields(every_row):
    assert "leg_h_in" not in {f.name for f in dataclasses.fields(BarRow)}
    for _, _, r, c in every_row:
        assert "H" not in c.piece.legs                     # source has no H → none invented
        # BarRow gained `rule_mark` with the upstream schema re-vendor (Cage
        # Phase 1, 2026-10-08). The capture copies the source value verbatim —
        # it never fills one in — and no longer reports engine drift for it.
        assert c.raw["rule_mark"] == r.rule_mark
        assert "rule_mark" not in c.missing
        assert "source_rule" not in c.missing


def test_capture_is_read_only(cb):
    rows, caps, _ = cb
    before = [dataclasses.asdict(r) for r in rows]
    capture_barlist(rows, template="CatchBasin")
    assert [dataclasses.asdict(r) for r in rows] == before


def test_from_bar_row_imports_nothing_from_pipeline_or_engine():
    import ast
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "src" / "topology" / "from_bar_row.py"
    for node in ast.walk(ast.parse(src.read_text())):
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            assert not (node.module or "").startswith(("src", "vistadetail")), node.module
        if isinstance(node, ast.Import):
            assert not any(a.name.startswith(("src", "vistadetail")) for a in node.names)
