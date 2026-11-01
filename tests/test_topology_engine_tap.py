"""
Stage: topology capture travels alongside REAL parametric generation (in memory).

`src.topology.tap.EngineRowTap` registers with the adapter's read-only observer
hook (`src.vista_engine_adapter.add_engine_row_observer`). It sees the exact
BarRow objects `VistaTemplateSolver.solve()` is about to pass to
`_bar_row_to_callout()`. The engine runs once, and production output is unchanged.

Production assertions marked "known defect" pin docs/ENGINE_ADAPTER_LENGTH_BUG.md
(UNFIXED on purpose). Flip them only in the controlled fix.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import logging
from contextlib import contextmanager

import pytest

logging.disable(logging.WARNING)

import vistadetail.engine.calculator as engine_calc  # noqa: E402
from src import vista_engine_adapter as adapter  # noqa: E402
from src.parametric_dispatcher import apply_parametric_solvers  # noqa: E402
from src.parametric_plans import _REGISTRY, _ensure_solvers_loaded  # noqa: E402
from src.rebar_calculator import generate_full_barlist  # noqa: E402
from src.topology.tap import TECHNICAL_KEY_SCOPE, EngineRowTap  # noqa: E402

_ensure_solvers_loaded()
VISTA_CODES = sorted(s.plan_code for s in _REGISTRY if isinstance(s, adapter.VistaTemplateSolver))


def _solver(code):
    return next(s for s in _REGISTRY if s.plan_code == code)


def _defaults(code):
    t = _solver(code)._template_cls()
    return {f.name: f.default for f in t.inputs if f.default is not None}


def _chain(callouts, label):
    data = {"job_id": "probe", "structures": [{
        "structure_label": label, "structure_ref": "P", "page_number": 1,
        "dimensions": {"length": "10'-0\"", "width": "5'-0\"", "height": "6'-0\""},
        "rebar_callouts": copy.deepcopy(callouts)}]}
    return [b for e in generate_full_barlist(data) for b in e.get("bars", [])]


@contextmanager
def observing(*fns):
    for f in fns:
        adapter.add_engine_row_observer(f)
    try:
        yield
    finally:
        for f in fns:
            adapter.remove_engine_row_observer(f)


@contextmanager
def counting_engine():
    """Counts engine runs on both adapter paths: the vendored calculator and the
    Classic-parity pipeline (Slab on Grade since 2026-10-19)."""
    import vistadetail.engine.classic_parity as parity
    calls = {"n": 0}
    real, real_classic = engine_calc.generate_barlist, parity.generate_barlist_classic

    def counted(*a, **k):
        calls["n"] += 1
        return real(*a, **k)

    def counted_classic(*a, **k):
        calls["n"] += 1
        return real_classic(*a, **k)
    engine_calc.generate_barlist = counted
    parity.generate_barlist_classic = counted_classic
    try:
        yield calls
    finally:
        engine_calc.generate_barlist = real
        parity.generate_barlist_classic = real_classic


def _run(code, label):
    """One real solve with the tap attached + the unchanged production chain."""
    tap = EngineRowTap()
    with observing(tap), counting_engine() as calls:
        callouts = _solver(code).solve(_defaults(code))
    gen = tap.generations[-1]
    return tap, gen, callouts, _chain(callouts, label), calls["n"]


def _cap(gen, mark):
    hit = [c for c in gen.captures if c.piece.mark == mark]
    assert len(hit) == 1, mark
    return hit[0]


def _prod(bars, mark):
    return [b for b in bars if b.get("bar_mark") == mark]


# 1–4 · engine runs once; one capture per row, in order, with technical keys

@pytest.mark.parametrize("code", VISTA_CODES)
def test_one_engine_run_one_capture_per_row_in_order(code):
    tap, gen, callouts, _, n_engine = _run(code, code)
    assert n_engine == 1 and len(tap.generations) == 1
    assert len(gen.captures) == len(callouts)                         # 1 capture per engine row
    assert [c.index for c in gen.captures] == list(range(len(callouts)))
    for c, co in zip(gen.captures, callouts):                         # same row, same position
        assert co["bar_marks"] == ([c.piece.mark] if c.piece.mark else [])
        assert co["quantity"] == c.piece.qty and co["bar_size"] == c.piece.bar_size
    keys = gen.technical_keys
    assert len(set(keys)) == len(keys)
    assert all(k.startswith(f"exec:1:{code}:") for k in keys)
    assert gen.key_scope == TECHNICAL_KEY_SCOPE and "not a reinforcement-family" in gen.key_scope


def test_technical_keys_are_deterministic():
    a = _run("VISTA_WINGWALL", "wingwall")[1].technical_keys
    b = _run("VISTA_WINGWALL", "wingwall")[1].technical_keys
    assert a == b


# 5–6 · adapter and calculator do not mutate the capture

def test_adapter_and_calculator_do_not_mutate_capture():
    tap = EngineRowTap()
    snaps = []
    snap = lambda ev: snaps.append(copy.deepcopy([dataclasses.asdict(c) for c in tap.generations[-1].captures]))
    with observing(tap, snap):                                     # snap runs right after tap, BEFORE the adapter
        callouts = _solver("VISTA_RECT_VAULT").solve(_defaults("VISTA_RECT_VAULT"))
    now = lambda: [dataclasses.asdict(c) for c in tap.generations[-1].captures]
    assert now() == snaps[0]                                       # adapter ran
    _chain(callouts, "catch basin")
    assert now() == snaps[0]                                       # calculator ran


# 7–8 · alignment proofs: altered rows keep engine values; dropped rows survive

def test_catch_basin_alignment():
    _, gen, callouts, bars, _ = _run("VISTA_RECT_VAULT", "catch basin")
    assert (len(gen.captures), len(callouts), len(bars)) == (5, 5, 5)
    assert [c.piece.mark for c in gen.captures] == ["801", "802", "803", "601", "602"]
    assert sorted(b["bar_mark"] for b in bars) == sorted(c.piece.mark for c in gen.captures)
    c801, c803 = _cap(gen, "801"), _cap(gen, "803")
    assert c801.piece.length == "11'-0\"" and c803.piece.length == "6'-3\""        # engine truth
    assert _prod(bars, "801")[0]["estimated_cut_length"] == "11-0"                    # == engine finished length
    assert _prod(bars, "801")[0]["cut_length_final"] == "10-6"                       # engine length - JIP
    assert _prod(bars, "803")[0]["estimated_cut_length"] == "6-3"                     # == engine finished length
    assert _prod(bars, "803")[0]["cut_length_final"] == "6-0"
    assert gen.technical_keys[0] == "exec:1:VISTA_RECT_VAULT:rule_cb_floor_mat_transverse:0:0"


def test_wingwall_alignment_standee_survives():
    _, gen, callouts, bars, _ = _run("VISTA_WINGWALL", "wingwall")
    assert (len(gen.captures), len(callouts), len(bars)) == (11, 11, 11)
    st = _cap(gen, "401")
    assert st.piece.shape_code == "S" and st.bend_type == "27" and st.piece.length == "4'-9\""
    assert gen.by_key()[gen.technical_keys[st.index]] is st
    assert gen.technical_keys[st.index] == f"exec:1:VISTA_WINGWALL:rule_ww_abc_standees:0:{st.index}"
    (row401,) = _prod(bars, "401")                                                    # restored, flagged
    assert row401["estimated_cut_length"] == "4-9" and row401["needs_review"] is True
    sp = _cap(gen, "402")
    assert sp.piece.length == "1'-6\"" and _prod(bars, "402")[0]["estimated_cut_length"] == "1-6"
    assert _prod(bars, "402")[0]["cut_length_final"] == "1-4"


def test_type13_cbar_kept_in_topology_flattened_in_production():
    _, gen, _, bars, _ = _run("VISTA_WINGWALL", "wingwall")
    c = _cap(gen, "601")
    assert c.piece.shape_code == "L13" and c.bend_type == "13"
    assert {"C", "K", "O", "R"} <= set(c.piece.legs)
    p = _prod(bars, "601")[0]
    assert p["bend_chart_type"] == "0" and p.get("dim_c") is None                    # known: flattened


def test_other_templates_capture_shapes_the_adapter_flattens():
    _, gen, callouts, _, _ = _run("VISTA_PIPE_ENCASEMENT", "pipe encasement")
    rect = [(c, co) for c, co in zip(gen.captures, callouts) if c.piece.shape_code == "Rect"]
    assert rect
    for c, co in rect:
        assert co["shape_type"] == "straight"                                         # adapter vocabulary
        assert c.piece.shape_code == "Rect" and c.bend_type == c.raw["bend_type"]


# real dispatcher path: tap fires inside apply_parametric_solvers, engine once

def test_tap_fires_through_real_dispatcher():
    tap = EngineRowTap()
    params = {"plan_code": "VISTA_WINGWALL", **_defaults("VISTA_WINGWALL")}
    data = {"job_id": "probe", "structures": [{"structure_label": "wingwall", "structure_ref": "W1",
                                               "page_number": 1, "caltrans_params": params}]}
    with observing(tap), counting_engine() as calls:
        out = apply_parametric_solvers(data)
    assert calls["n"] == 1 and len(tap.generations) == 1
    gen = tap.generations[0]
    injected = out["structures"][0]["rebar_callouts"]
    assert len(gen.captures) == len(injected) == 11
    assert [ (c.get("bar_marks") or [""])[0] for c in injected] == [c.piece.mark for c in gen.captures]


# 9–10 · production output unchanged

def test_no_observers_registered_by_default():
    assert adapter._ENGINE_ROW_OBSERVERS == []
    import ast
    tree = ast.parse(open(adapter.__file__).read())
    mods = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    mods += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    assert not any("topology" in m for m in mods)          # adapter never imports topology


@pytest.mark.parametrize("code", VISTA_CODES)
def test_output_identical_with_and_without_tap(code):
    plain = _solver(code).solve(_defaults(code))
    bad = lambda ev: (_ for _ in ()).throw(RuntimeError("observer failure must not leak"))
    with observing(EngineRowTap(), bad):
        tapped = _solver(code).solve(_defaults(code))
    # the only permitted difference is the private opaque `_topology_refs` metadata
    strip = lambda rows: [{k: v for k, v in r.items() if k != "_topology_refs"} for r in rows]
    dump = lambda x: json.dumps(strip(x), sort_keys=True, default=str)
    assert dump(tapped) == dump(plain)
    assert dump(_chain(tapped, code)) == dump(_chain(plain, code))
