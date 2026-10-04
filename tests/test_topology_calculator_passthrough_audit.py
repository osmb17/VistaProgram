"""
DIAGNOSTIC — calculator opaque-metadata passthrough audit (no calculator change).

Question: if a technical topology reference is stamped on a callout before
`rebar_calculator.generate_full_barlist`, does it survive into the generated bar
rows, and with what cardinality?

These tests PIN CURRENT BEHAVIOR:
- An unknown field (`_topology_row_ref`) is dropped on every path, because
  `generate_bar_list_entry` builds new bar dicts from explicit keys.
- Per-callout metadata DOES reach every bar row produced from that callout
  through the existing copy block in `generate_full_barlist` (setdefault of
  evidence_text / source_evidence / conflicts / resolved_from_source / row_bbox).
  `resolved_from_source` is used here ONLY as a diagnostic tracer: it is copied
  verbatim and read by nothing in the calculator.
- Cardinality: 1→1, 1→N (split), N→1 (dedup / drop) and N→1 with a
  quantity merge (multi-zone hoops) all occur.

When the passthrough is implemented in its own stage, update
test_unknown_field_is_dropped_today accordingly.
"""

from __future__ import annotations

import copy
import logging

import pytest

logging.disable(logging.WARNING)

from src import vista_engine_adapter as adapter  # noqa: E402
from src.parametric_plans import _REGISTRY, _ensure_solvers_loaded  # noqa: E402
from src.rebar_calculator import generate_full_barlist  # noqa: E402

_ensure_solvers_loaded()
VISTA_CODES = sorted(s.plan_code for s in _REGISTRY if isinstance(s, adapter.VistaTemplateSolver))
DIMS = {"length": "10'-0\"", "width": "5'-0\"", "height": "6'-0\""}
SYN_DIMS = {"length": "10'-0\"", "width": "8'-0\"", "height": "10'-0\""}


def _engine_callouts(code):
    s = next(x for x in _REGISTRY if x.plan_code == code)
    t = s._template_cls()
    return s.solve({f.name: f.default for f in t.inputs if f.default is not None})


def _run(callouts, label, dims):
    data = {"job_id": "audit", "structures": [{"structure_label": label, "structure_ref": "P",
                                               "page_number": 1, "dimensions": dims,
                                               "rebar_callouts": callouts}]}
    return [b for e in generate_full_barlist(data) for b in e.get("bars", [])]


def _trace(callouts, label, dims=DIMS):
    """Stamp each callout (on private copies) with the hypothetical opaque field
    and a tracer; return bars plus {callout_index: [bar rows]}."""
    cs = [copy.deepcopy(c) for c in callouts]          # distinct dicts, never shared
    for i, c in enumerate(cs):
        c["_topology_row_ref"] = f"REF{i}"
        c["resolved_from_source"] = f"TRACE{i}"
    bars = _run(cs, label, dims)
    m: dict = {}
    for b in bars:
        m.setdefault(int(b["resolved_from_source"][5:]), []).append(b)
    return bars, m


# ── current behavior: unknown field is dropped everywhere ────────────────────

@pytest.mark.parametrize("code", VISTA_CODES)
def test_unknown_field_is_dropped_today(code):
    bars, _ = _trace(_engine_callouts(code), code)
    assert bars and all("_topology_row_ref" not in b for b in bars)


@pytest.mark.parametrize("code", VISTA_CODES)
def test_copy_block_channel_reaches_every_row_and_changes_nothing(code):
    co = _engine_callouts(code)
    traced, m = _trace(co, code)
    plain = _run(copy.deepcopy(co), code, DIMS)
    strip = lambda bs: [{k: v for k, v in b.items() if k != "resolved_from_source"} for b in bs]
    assert strip(traced) == strip(plain)                      # tracer has zero effect
    assert all("resolved_from_source" in b for b in traced)   # every produced row carries its callout's value


# ── engine-path cardinality (registered templates) ───────────────────────────

def test_catch_basin_one_to_one():
    co = _engine_callouts("VISTA_RECT_VAULT")
    bars, m = _trace(co, "catch basin")
    assert len(co) == len(bars) == 5
    assert {i: [b["bar_mark"] for b in rows] for i, rows in m.items()} == {
        0: ["801"], 1: ["802"], 2: ["803"], 3: ["601"], 4: ["602"]}


def test_wingwall_standee_has_no_row_unmarked_rows_traceable_without_marks():
    co = _engine_callouts("VISTA_WINGWALL")
    bars, m = _trace(co, "wingwall")
    assert (len(co), len(bars)) == (11, 10)
    assert 7 not in m                                          # standee (S/27): no production row
    assert all(len(rows) == 1 for rows in m.values())          # every surviving row 1:1
    auto = [i for i, rows in m.items() if rows[0]["bar_mark"] == "auto"]
    assert len(auto) == 6                                      # unmarked straights: traceable only by carried ref
    assert [m[i][0]["bar_mark"] for i in (4, 8)] == ["601", "402"]   # C-bar, spreader


def test_pipe_encasement_rect_one_to_one():
    co = _engine_callouts("VISTA_PIPE_ENCASEMENT")
    bars, m = _trace(co, "pipe encasement")
    assert len(bars) == len(co) and all(len(v) == 1 for v in m.values())
    assert m[0][0]["bar_mark"] == "501"


def test_all_registered_engine_paths_never_split():
    for code in VISTA_CODES:
        _, m = _trace(_engine_callouts(code), code)
        assert all(len(v) == 1 for v in m.values()), code


# ── general calculator cardinality (Vision-style callouts) ───────────────────

def _syn(callouts, label):
    bars, m = _trace(callouts, label, SYN_DIMS)
    return bars, {i: [(b.get("bar_mark"), b.get("quantity")) for b in rows] for i, rows in m.items()}


def test_split_one_callout_many_rows():
    _, m = _syn([{"bar_size": "#5", "spacing": "12\"", "bar_type": "grid", "spacing_direction": "each way",
                  "location": "bottom mat", "bar_marks": ["501"]}], "slab")
    assert len(m[0]) == 2                                       # each way → two rows from one callout
    _, m = _syn([{"bar_size": "#5", "bar_type": "perimeter", "location": "perimeter",
                  "bar_marks": ["510", "511"]}], "slab")
    assert [r[0] for r in m[0]] == ["510", "511"]


def test_merge_many_callouts_one_row_with_combined_quantity():
    _, m = _syn([
        {"bar_size": "#4", "quantity": 10, "bar_type": "fixed_qty", "location": "hoop", "spacing": "6\"",
         "dim_b": "3-0", "bar_marks": ["410"]},
        {"bar_size": "#4", "quantity": 8, "bar_type": "fixed_qty", "location": "hoop", "spacing": "12\"",
         "dim_b": "3-0", "bar_marks": ["410"]}], "column")
    assert m == {0: [("410", 17)]}                              # 10 + 8 − 1: both inputs live in one row; 2nd tracer lost


@pytest.mark.parametrize("name,callouts,label,kept", [
    ("exact duplicate", [{"bar_size": "#4", "quantity": 6, "bar_type": "fixed_qty", "location": "wall vertical",
                          "dim_b": "5-0", "bar_marks": ["401"]} for _ in range(2)], "wall", 0),
    ("dominant vert", [{"bar_size": "#8", "quantity": q, "bar_type": "fixed_qty",
                        "location": "vertical longitudinal", "dim_b": "20-0"} for q in (8, 4)], "column", 0),
    ("grid duplicate spacing", [{"bar_size": "#5", "spacing": sp, "bar_type": "grid", "spacing_direction": "longitudinal",
                                 "location": "top mat", "bar_marks": ["520"]} for sp in ("12\"", "10\"")], "slab", 1),
    ("marked vs auto", [{"bar_size": "#5", "quantity": 12, "bar_type": "fixed_qty", "location": "bottom mat",
                         "spacing_direction": "longitudinal", "dim_b": "9-6", "bar_marks": mk}
                        for mk in (["530"], [])], "slab", 0),
    ("collar alias", [{"bar_size": "#4", "spacing": "9\"", "bar_type": "grid", "spacing_direction": "transverse",
                       "location": loc} for loc in ("top transverse", "transverse")], "collar", 0),
])
def test_drop_paths_many_to_one_without_merge(name, callouts, label, kept):
    _, m = _syn(callouts, label)
    assert list(m) == [kept], name


def test_latent_engine_row_dropped_by_marked_family_rule():
    """Unregistered template, latent only: an UNMARKED engine straight row
    (L-headwall front-face verts) is dropped by the P2-C 'marked family' rule
    because a marked C-bar shares its family signature."""
    from vistadetail.engine.calculator import generate_barlist
    from vistadetail.engine.templates.l_headwall import LHeadwallTemplate
    t = LHeadwallTemplate()
    rows = generate_barlist(t, {f.name: f.default for f in t.inputs if f.default is not None},
                            adapter._SilentReasoningLog(), call_ai=False)
    co = [adapter._bar_row_to_callout(r, "AUDIT") for r in rows]
    _, m = _trace(co, "l headwall")
    ff = next(i for i, r in enumerate(rows) if "FF VERTS" in r.notes)
    assert ff not in m and rows[ff].mark == ""
