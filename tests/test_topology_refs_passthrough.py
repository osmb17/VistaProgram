"""
Stage: opaque `_topology_refs` passthrough (metadata plumbing only).

- Stamped in VistaTemplateSolver.solve() right after _bar_row_to_callout(),
  one ref per engine row, using the identity the registered tap recorded:
  ref = (generation_id, technical_key). With no observer registered nothing is
  stamped (production default).
- rebar_calculator copies the tuple onto every row a callout produces and
  unions it only at genuine N→1 merges: pre-calc hoop merge, post-calc hoop
  merge, key-based duplicate collapse. Drop/dominance paths do not union.
- Never part of dedup keys, calculations, marks or sorting. The engineering
  output must be identical once `_topology_refs` is stripped.

Known production defects (docs/ENGINE_ADAPTER_LENGTH_BUG.md) are pinned UNFIXED.
"""

from __future__ import annotations

import copy
import json
import logging
from contextlib import contextmanager

import pytest

logging.disable(logging.WARNING)

from src import vista_engine_adapter as adapter  # noqa: E402
from src.parametric_plans import _REGISTRY, _ensure_solvers_loaded  # noqa: E402
from src.rebar_calculator import TOPOLOGY_REFS_KEY, generate_full_barlist  # noqa: E402
from src.topology.tap import EngineRowTap  # noqa: E402

K = TOPOLOGY_REFS_KEY
_ensure_solvers_loaded()
VISTA_CODES = sorted(s.plan_code for s in _REGISTRY if isinstance(s, adapter.VistaTemplateSolver))
DIMS = {"length": "10'-0\"", "width": "5'-0\"", "height": "6'-0\""}
SYN_DIMS = {"length": "10'-0\"", "width": "8'-0\"", "height": "10'-0\""}


def _solver(code):
    return next(s for s in _REGISTRY if s.plan_code == code)


def _defaults(code):
    t = _solver(code)._template_cls()
    return {f.name: f.default for f in t.inputs if f.default is not None}


def _chain(callouts, label, dims=DIMS):
    data = {"job_id": "t", "structures": [{"structure_label": label, "structure_ref": "P", "page_number": 1,
                                           "dimensions": dims, "rebar_callouts": copy.deepcopy(callouts)}]}
    return [b for e in generate_full_barlist(data) for b in e.get("bars", [])]


@contextmanager
def tapped():
    tap = EngineRowTap()
    adapter.add_engine_row_observer(tap)
    try:
        yield tap
    finally:
        adapter.remove_engine_row_observer(tap)


def _run(code, label):
    with tapped() as tap:
        co = _solver(code).solve(_defaults(code))
    return tap, tap.generations[-1], co, _chain(co, label)


def _strip(rows):
    return [{k: v for k, v in r.items() if k != K} for r in rows]


def _dump(rows):
    return json.dumps(_strip(rows), sort_keys=True, default=str)


def _ref(tag):
    return (("G", tag),)


# ── stamping: same identity as the tap; none without an observer ─────────────

def test_no_observer_no_stamp():
    co = _solver("VISTA_RECT_VAULT").solve(_defaults("VISTA_RECT_VAULT"))
    assert all(K not in c for c in co)
    assert all(K not in b for b in _chain(co, "catch basin"))


def test_stamp_uses_tap_identity_one_to_one():
    tap, gen, co, _ = _run("VISTA_WINGWALL", "wingwall")
    assert [c[K] for c in co] == [(r,) for r in gen.row_refs()]
    for i, c in enumerate(co):
        assert tap.resolve(c[K][0]) is gen.captures[i]
        assert isinstance(c[K], tuple)


# ── one-to-one ───────────────────────────────────────────────────────────────

def test_catch_basin_801_803_one_ref_each_production_unchanged():
    tap, gen, co, bars = _run("VISTA_RECT_VAULT", "catch basin")
    by_mark = {b["bar_mark"]: b for b in bars}
    for mark, engine_len, prod_cut in (("801", "11'-0\"", "11-0"), ("803", "6'-3\"", "6-3")):
        refs = by_mark[mark][K]
        assert isinstance(refs, tuple) and len(refs) == 1
        cap = tap.resolve(refs[0])
        assert cap.piece.mark == mark and cap.piece.length == engine_len           # engine truth via ref
        # FIXED: the estimated cut now equals the engine's finished length.
        assert by_mark[mark]["estimated_cut_length"] == prod_cut


def test_pipe_encasement_rect_one_ref():
    tap, gen, co, bars = _run("VISTA_PIPE_ENCASEMENT", "pipe encasement")
    row = next(b for b in bars if b["bar_mark"] == "501")
    assert len(row[K]) == 1 and tap.resolve(row[K][0]).piece.shape_code == "Rect"
    # Rect hoop: its C/D legs cannot be carried downstream. The row carries the
    # engine's full 12'-10" stock length (it used to export at 6'-6.5", half the
    # bar) and the flag reaches the BAR, with the legs listed for the detailer.
    assert row["estimated_cut_length"] == "12-10"
    assert row["needs_review"] is True
    assert "not representable downstream" in row["needs_review_reason"]
    assert "legs" in row["needs_review_reason"]


# ── standee capture: restored row carries its own ref ───────────────────────

def test_wingwall_standee_row_carries_its_ref():
    """The standee used to be dropped (no production row). Restored, it must be
    traceable to its own engine capture like every other row: exactly one bar,
    exactly one ref, and every engine row accounted for 1:1."""
    tap, gen, co, bars = _run("VISTA_WINGWALL", "wingwall")
    st = next(c for c in gen.captures if c.piece.mark == "401")
    st_ref = gen.row_refs()[st.index]
    assert (len(co), len(bars)) == (11, 11)
    assert sum(st_ref in b.get(K, ()) for b in bars) == 1
    assert all(len(b[K]) == 1 for b in bars)
    assert sorted(b[K][0] for b in bars) == sorted(gen.row_refs())


# ── split 1 → N ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("callout,label", [
    ({"bar_size": "#5", "spacing": "12\"", "bar_type": "grid", "spacing_direction": "each way",
      "location": "bottom mat", "bar_marks": ["501"]}, "slab"),
    ({"bar_size": "#5", "bar_type": "perimeter", "location": "perimeter", "bar_marks": ["510", "511"]}, "slab"),
])
def test_split_rows_share_the_same_immutable_refs(callout, label):
    stamped = dict(callout, **{K: _ref("A")})
    bars = _chain([stamped], label, SYN_DIMS)
    assert len(bars) == 2 and all(b[K] == _ref("A") for b in bars)
    assert all(isinstance(b[K], tuple) for b in bars)
    bars[0][K] = bars[0][K] + (("G", "X"),)                  # downstream replacement on one row …
    assert bars[1][K] == _ref("A")                            # … cannot alter the other
    assert _dump(bars[1:]) == _dump(_chain([callout], label, SYN_DIMS)[1:])


# ── genuine N → 1 merges: union ──────────────────────────────────────────────

def test_pre_calc_hoop_merge_unions_refs():
    co = [{"bar_size": "#4", "quantity": q, "bar_type": "fixed_qty", "location": "hoop", "spacing": sp,
           "dim_b": "3-0", "bar_marks": ["410"], K: _ref(t)} for q, sp, t in ((10, "6\"", "A"), (8, "12\"", "B"))]
    bars = _chain(co, "column", SYN_DIMS)
    assert len(bars) == 1 and bars[0]["quantity"] == 17
    assert bars[0][K] == (("G", "A"), ("G", "B"))
    assert _dump(bars) == _dump(_chain(_strip(co), "column", SYN_DIMS))


def test_post_calc_hoop_merge_unions_refs():
    co = [{"bar_size": "#4", "spacing": sp, "bar_type": "grid", "spacing_direction": "vertical",
           "location": "tie", K: _ref(t)} for sp, t in (("6\"", "A"), ("12\"", "B"))]
    bars = _chain(co, "column", SYN_DIMS)
    assert len(bars) == 1 and "post-merged 2 zones" in bars[0]["description"]
    assert bars[0][K] == (("G", "A"), ("G", "B"))
    assert _dump(bars) == _dump(_chain(_strip(co), "column", SYN_DIMS))


def test_key_dedup_collapse_unions_refs_and_dedups_identically():
    base = {"bar_size": "#4", "quantity": 6, "bar_type": "fixed_qty", "location": "wall vertical",
            "dim_b": "5-0", "bar_marks": ["401"]}
    bars = _chain([dict(base, **{K: _ref("A")}), dict(base, **{K: _ref("B")})], "wall", SYN_DIMS)
    assert len(bars) == 1 and bars[0][K] == (("G", "A"), ("G", "B"))
    assert _dump(bars) == _dump(_chain([dict(base), dict(base)], "wall", SYN_DIMS))
    same = _chain([dict(base, **{K: _ref("A")}), dict(base, **{K: _ref("A")})], "wall", SYN_DIMS)
    assert same[0][K] == _ref("A")                           # exact duplicates removed


def _chain_no_copy(callouts, label, dims=SYN_DIMS):
    """Like _chain but hands the calculator the caller's own dicts (no deepcopy)."""
    data = {"job_id": "t", "structures": [{"structure_label": label, "structure_ref": "P", "page_number": 1,
                                           "dimensions": dims, "rebar_callouts": callouts}]}
    return [b for e in generate_full_barlist(data) for b in e.get("bars", [])]


def test_key_dedup_does_not_mutate_caller_owned_callouts():
    base = {"bar_size": "#4", "quantity": 6, "bar_type": "fixed_qty", "location": "wall vertical",
            "dim_b": "5-0", "bar_marks": ["401"]}
    for first, second in ((_ref("A"), _ref("B")), (None, _ref("B"))):   # survivor with / without refs
        a = dict(base, **({K: first} if first else {}))
        b = dict(base, **{K: second})
        snap = copy.deepcopy([a, b])
        bars = _chain_no_copy([a, b], "wall")
        assert [a, b] == snap                                 # caller-owned inputs unchanged
        assert a.get(K) == first and b[K] == second
        expected = (first or ()) + second
        assert len(bars) == 1 and bars[0][K] == expected      # survivor carries the union
        assert _dump(bars) == _dump(_chain([dict(base), dict(base)], "wall", SYN_DIMS))   # engineering unchanged


def test_merge_paths_do_not_mutate_caller_owned_callouts():
    hoops = [{"bar_size": "#4", "quantity": q, "bar_type": "fixed_qty", "location": "hoop", "spacing": sp,
              "dim_b": "3-0", "bar_marks": ["410"], K: _ref(t)} for q, sp, t in ((10, "6\"", "A"), (8, "12\"", "B"))]
    ties = [{"bar_size": "#4", "spacing": sp, "bar_type": "grid", "spacing_direction": "vertical",
             "location": "tie", K: _ref(t)} for sp, t in (("6\"", "A"), ("12\"", "B"))]
    for co in (hoops, ties):
        snap = copy.deepcopy(co)
        bars = _chain_no_copy(co, "column")
        assert co == snap and bars[0][K] == (("G", "A"), ("G", "B"))


# ── drop / dominance: no union ───────────────────────────────────────────────

def test_dominance_drop_does_not_claim_dropped_ref():
    co = [{"bar_size": "#8", "quantity": q, "bar_type": "fixed_qty", "location": "vertical longitudinal",
           "dim_b": "20-0", K: _ref(t)} for q, t in ((8, "A"), (4, "B"))]
    bars = _chain(co, "column", SYN_DIMS)
    assert len(bars) == 1 and bars[0]["quantity"] == 8 and bars[0][K] == _ref("A")


# ── mixed engine / Vision ────────────────────────────────────────────────────

BASE = {"bar_size": "#5", "quantity": 12, "bar_type": "fixed_qty", "location": "bottom mat",
        "spacing_direction": "longitudinal", "dim_b": "9-6", "bar_marks": ["530"]}


def test_mixed_engine_plus_vision_keeps_engine_ref():
    for order in ((dict(BASE, **{K: _ref("E")}), dict(BASE)), (dict(BASE), dict(BASE, **{K: _ref("E")}))):
        bars = _chain(list(order), "slab", SYN_DIMS)
        assert len(bars) == 1 and bars[0][K] == _ref("E")


def test_mixed_engine_plus_engine_unions():
    bars = _chain([dict(BASE, **{K: _ref("E1")}), dict(BASE, **{K: _ref("E2")})], "slab", SYN_DIMS)
    assert bars[0][K] == (("G", "E1"), ("G", "E2"))


def test_vision_plus_vision_has_no_refs():
    bars = _chain([dict(BASE), dict(BASE)], "slab", SYN_DIMS)
    assert len(bars) == 1 and K not in bars[0]


# ── global production equivalence ────────────────────────────────────────────

@pytest.mark.parametrize("code", VISTA_CODES)
def test_all_templates_identical_except_private_refs(code):
    plain_co = _solver(code).solve(_defaults(code))
    tap, gen, refs_co, _ = _run(code, code)
    assert _dump(refs_co) == _dump(plain_co)                              # callouts
    plain_bars, ref_bars = _chain(plain_co, code), _chain(refs_co, code)
    assert _dump(ref_bars) == _dump(plain_bars)                           # calculator rows
    assert [set(b) - {K} for b in ref_bars] == [set(b) for b in plain_bars]   # only extra key is K
    assert all(tap.resolve(r) is not None for b in ref_bars for r in b[K])
