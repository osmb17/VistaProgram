"""
Cage Phase 1 — PRO routes CAGE_DRILLED_PIER to the validated Classic Circular
Cage engine and preserves the Classic barlist losslessly through the final rows.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = Path(os.environ.get("REBARGENERATOR_DIR", ROOT.parent / "RebarGenerator"))
PIN = json.loads((ROOT / "vistadetail" / "UPSTREAM_CAGE.json").read_text())

G06 = dict(cage_depth_ft=10, hole_diameter_ft=2.5, vert_bar_size="#4", vert_count=18,
           top_clear_in=2, bot_clear_in=3, cover_in=3, transverse_type="Spiral",
           ring_bar_size="#4", ring_spacing_in=3, spiral_end_turns=1.5, top_zone_len_in=0)


def _pro(dims, label="Drilled pier cage"):
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    struct = {"structure_label": label, "structure_ref": "P", "page_number": 1,
              "caltrans_params": {"plan_code": "CAGE_DRILLED_PIER", **dims},
              "dimensions": {}, "rebar_callouts": []}
    out = apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None)
    barlist = generate_full_barlist(copy.deepcopy(out))
    return out, barlist, convert_barlist_to_records(copy.deepcopy(barlist), "t", 1)


def _vendored_rows(inputs):
    from src.cage_engine import run_classic_engine
    import dataclasses
    rows, _ = run_classic_engine(inputs)
    return [dataclasses.asdict(r) for r in rows]


# ── pin / single source of truth ────────────────────────────────────────────

def test_vendored_cage_files_match_pin():
    for rel, sha in PIN["byte_identical_files"].items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == sha, rel


def test_cage_route_is_the_classic_engine_only():
    from src.cage_engine import CircularCageSolver
    from src.parametric_plans import _REGISTRY, _ensure_solvers_loaded
    _ensure_solvers_loaded()
    cage = [s for s in _REGISTRY if s.plan_code == "CAGE_DRILLED_PIER"]
    assert len(cage) == 1 and isinstance(cage[0], CircularCageSolver)
    import src.caltrans_cage as cc
    assert not hasattr(cc, "DrilledShaftCageSolver")   # old divergent solver removed


def _upstream_rows(cases):
    script = (
        "import io,contextlib,dataclasses,json,sys\n"
        "from vistadetail.engine.calculator import generate_barlist\n"
        "from vistadetail.engine.reasoning_logger import ReasoningLogger\n"
        "from vistadetail.engine.templates.cage import CageTemplate\n"
        "out=[]\n"
        "for p in json.load(sys.stdin):\n"
        "    with contextlib.redirect_stdout(io.StringIO()):\n"
        "        rows=generate_barlist(CageTemplate(),p,ReasoningLogger(None),call_ai=False)\n"
        "    out.append([dataclasses.asdict(r) for r in rows])\n"
        "print(json.dumps(out))\n"
    )
    env = dict(os.environ, PYTHONPATH=str(UPSTREAM))
    r = subprocess.run([sys.executable, "-c", script], input=json.dumps(cases), cwd=str(UPSTREAM),
                       capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def _random_cases(n, seed=7):
    rnd = random.Random(seed)
    cases = [dict(G06)]
    for _ in range(n):
        tt = rnd.choice(["T3 Rings", "T13 Rings", "Spiral"])
        c = dict(cage_depth_ft=rnd.choice([4, 4.5, 6.5, 10, 12, 20, 35]),
                 hole_diameter_ft=rnd.choice([1.5, 2, 2.5, 3, 4]),
                 vert_bar_size=rnd.choice(["#4", "#5", "#6", "#8"]), vert_count=rnd.choice([4, 6, 8, 12, 18, 20]),
                 top_clear_in=rnd.choice([2, 3]), bot_clear_in=rnd.choice([3, 4]), cover_in=rnd.choice([2, 3]),
                 transverse_type=tt, ring_bar_size=rnd.choice(["#3", "#4", "#5"]),
                 ring_spacing_in=rnd.choice([3, 6, 12]), top_zone_len_in=rnd.choice([0, 0, 5, 6]))
        if tt == "Spiral":
            c["spiral_end_turns"] = rnd.choice([1.5, 2])
        if rnd.random() < 0.25:
            c["ring_schedule"] = rnd.choice(["3 #3 ties in the top 5in, #3 ties @12in oc",
                                             "3 #3 ties in the top 5in, #3 ties @6in oc"])
        cases.append(c)
    return cases


@pytest.mark.skipif(not (UPSTREAM / "vistadetail" / "engine" / "templates" / "cage.py").exists(),
                    reason="sibling RebarGenerator checkout not present")
def test_pro_engine_rows_identical_to_upstream_classic():
    cases = _random_cases(40)
    up = _upstream_rows(cases)
    for c, u in zip(cases, up):
        assert _vendored_rows(c) == u, c


@pytest.mark.skipif(not (UPSTREAM / "vistadetail" / "engine" / "templates" / "cage.py").exists()
                    or "ring_lap_in" not in (UPSTREAM / "vistadetail" / "engine" / "templates" / "cage.py").read_text(),
                    reason="sibling RebarGenerator checkout predates the ring lap input (63ea636)")
def test_explicit_ring_lap_rows_identical_to_upstream_classic():
    cases = [dict(c, ring_lap_in=lap) for c in _random_cases(12, seed=11)
             if c["transverse_type"] != "Spiral" for lap in (12.0, 18.0, 30.0)]
    up = _upstream_rows(cases)
    for c, u in zip(cases, up):
        assert _vendored_rows(c) == u, c


# ── G06 lossless survival through PRO's final rows ──────────────────────────

def test_g06_final_rows_keep_classic_geometry():
    _, barlist, recs = _pro(G06)
    assert len(recs) == 3 == len(_vendored_rows(G06))          # no extra / duplicate rows
    by = {r.bar_mark: r for r in recs}
    v, s, b = by["S400"], by["400"], by["401"]
    # vertical stays straight
    assert (v.bar_size, v.quantity, v.cut_length_final, v.bar_shape) == ("#4", "18", "9-7", "straight")
    assert v.classic_engine_row["row"]["shape"] == "Str" and v.classic_engine_row["row"]["length_in"] == 115.0
    # spiral stays a spiral (one continuous bar), not hoops
    assert (s.quantity, s.bar_shape, s.bend_chart_type) == ("1", "spiral", "SPI")
    sr = s.classic_engine_row["row"]
    assert (sr["shape"], sr["bend_type"], sr["leg_a_in"], sr["leg_b_in"], sr["leg_c_in"]) == ("SPI", "SPI", 115.0, 24.0, 3.0)
    assert (s.dim_a, s.dim_b, s.dim_c) == ("9-7", "2-0", "0-3")
    # rack brace: two separate legs + 1'-11" middle, Classic bend type 2. Spiral cage (2026-11-22): legs are
    # the held 2'-0" estimate from the estimator's spiral-pier sheets (ring cages keep 1'-0").
    br = b.classic_engine_row["row"]
    assert (b.quantity, b.bend_chart_type, br["shape"], br["bend_type"]) == ("2", "2", "U", "2")
    assert (br["leg_a_in"], br["leg_b_in"], br["leg_g_in"]) == (24.0, 23.0, 24.0)
    assert (b.dim_a, b.dim_b, b.dim_g) == ("2-0", "1-11", "2-0")
    assert br["length_in"] == 71.0                                   # 2 x 2'-0" + 1'-11" = 5'-11"
    # bend sketch inputs: every dimension the bend chart needs is populated
    for rec in (s, b):
        p = rec.classic_engine_row
        for L in p["bend_dims_required"]:
            if L in ("D", "E", "J"):          # SPI turn counts live in notes, as in Classic
                continue
            assert p["row"][f"leg_{L.lower()}_in"] is not None, (rec.bar_mark, L)



_EVIDENCE_TOKENS = {"engine_row_evidence_location_unavailable", "engine_row_evidence_unavailable",
                    "engine_row_evidence_ambiguous", "engine_row_evidence_page_mismatch"}


def _only_evidence_reasons(reason: str) -> bool:
    """True when every review reason on the row is a drawing-evidence token,
    i.e. no engineering input was assumed."""
    toks = set(str(reason or "").split())
    return bool(toks) and toks <= _EVIDENCE_TOKENS


def test_g06_review_state_survives():
    _, _, recs = _pro(G06)
    by = {r.bar_mark: r for r in recs}
    assert by["400"].needs_review and "60'-0\" mill stock" in by["400"].needs_review_reason
    assert by["401"].needs_review and "rack brace" in by["401"].needs_review_reason
    assert "COMPANY_STANDARD".lower() in by["401"].needs_review_reason
    # Every input the verticals depend on was supplied: no engineering
    # assumption is flagged. Cage rows now carry drawing evidence like every
    # other engine row; this synthetic structure carries no linkable drawing
    # callout, so the only reasons left are evidence reasons.
    assert _only_evidence_reasons(by["S400"].needs_review_reason)


def test_unknowns_are_labelled_and_flag_affected_rows():
    dims = {k: v for k, v in G06.items() if k not in ("top_clear_in", "bot_clear_in", "cover_in")}
    _, _, recs = _pro(dims)
    by = {r.bar_mark: r for r in recs}
    prov = by["S400"].classic_engine_row["provenance"]
    assert prov["top_clear_in"]["class"] == "COMPANY_STANDARD" and prov["top_clear_in"]["assumed"]
    assert prov["vert_count"]["class"] == "OBSERVED"
    assert by["S400"].needs_review and "top_clear_in" in by["S400"].needs_review_reason
    assert "cover_in" in by["400"].needs_review_reason


def test_confinement_without_dimensions_is_unresolved_not_invented():
    dims = {k: v for k, v in G06.items() if k != "top_zone_len_in"}
    dims["has_confinement_zone"] = True
    _, _, recs = _pro(dims)
    s = {r.bar_mark: r for r in recs}["400"]
    assert s.classic_engine_row["provenance"]["top_zone_len_in"]["class"] == "UNRESOLVED"
    assert "unresolved: top_zone_len_in" in s.needs_review_reason


def test_missing_ring_size_refuses_rather_than_inventing():
    from src.parametric_plans import solve_by_code
    dims = {k: v for k, v in G06.items() if k != "ring_bar_size"}
    assert solve_by_code("CAGE_DRILLED_PIER", dims) is None


def test_multi_zone_rings_are_not_merged_or_recomputed():
    dims = dict(cage_depth_ft=20, hole_diameter_ft=3, vert_bar_size="#5", vert_count=20, cover_in=3,
                top_clear_in=3, bot_clear_in=3, transverse_type="T3 Rings", ring_bar_size="#3",
                ring_schedule="3 #3 ties in the top 5in, #3 ties @6in oc")
    engine = _vendored_rows(dims)
    _, _, recs = _pro(dims)
    got = sorted((r.classic_engine_row["row"]["mark"], r.classic_engine_row["row"]["qty"],
                  r.classic_engine_row["row"]["length_in"]) for r in recs)
    assert got == sorted((e["mark"], e["qty"], e["length_in"]) for e in engine)
    assert [int(r.quantity) for r in sorted(recs, key=lambda r: r.bar_mark)] == \
           [e["qty"] for e in sorted(engine, key=lambda e: e["mark"])]


def test_classic_barlist_export(tmp_path):
    from src.export import export_bar_takeoff
    _, _, recs = _pro(G06)
    export_bar_takeoff(recs, tmp_path)
    doc = json.loads((tmp_path / "classic_barlist.json").read_text())
    st = doc["structures"][0]
    rows = {r[0]: r for r in st["rows"]}
    assert rows["401"][:6] == ["401", "#4", 2, "5'-11\"", "U", "2"]              # spiral cage: held 2'-0" legs
    assert rows["401"][6:9] == ["2'-0\"", "1'-11\"", ""] and rows["401"][10] == "2'-0\""   # A, B, C .. G
    assert rows["400"][4:6] == ["SPI", "SPI"]
    # 296.7 before 2026-11-22: 2 finishing turns each end (one more turn) and 2'-0" spiral-cage brace legs.
    assert abs(st["total_weight_lb"] - 303.61) < 0.1
    import pandas as pd
    assert list(pd.read_csv(tmp_path / "barlist.csv").columns)[:3] == ["JobID", "PageNumber", "StructureKey"]


# ── Cage Fix #2: drawing clearances reach the engine through the bridge ─────

_G06_PARAMS = {
    "structure_label": "DRILLED PIER FOOTING-RBP",
    "cage_depth": "10'-0\"", "hole_diameter": "2'-6\"",
    "vertical_bars": [{"bar_size": "#4", "count": 18, "verbatim": "VERTICAL REBAR 18#4"}],
    "rings": [{"bar_size": "#4", "spacing": "3\"", "verbatim": "SPIRAL #4 @ 3\" SPACING"}],
    "ring_od": "2'-0\"", "lap": "", "cover_notes": ["3\" CLR"],
    "notes": ["continuous spiral, 1 1/2 turns top and bottom"],
}


def _routed(params):
    """Real dispatcher schema-param path (stub answers the extraction call) → calculator → BarRecord."""
    from src.bar_takeoff import convert_barlist_to_records
    from src.parametric_dispatcher import apply_parametric_solvers
    from src.rebar_calculator import generate_full_barlist
    struct = {"structure_label": "Drilled pier footing - RBP", "structure_ref": "P", "page_number": 1,
              "dimensions": {}, "rebar_callouts": []}
    stub = lambda _s, _a: {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}
    out = apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None, param_extractor=stub)
    barlist = generate_full_barlist(copy.deepcopy(out))
    return {r.bar_mark: r for r in convert_barlist_to_records(copy.deepcopy(barlist), "t", 1)}


def test_routed_g06_with_drawing_clearances_is_exact_9_7():
    p = dict(_G06_PARAMS, top_clear="2\" CLEAR", bottom_clear="3\" MIN", side_cover="3\" CLR.")
    by = _routed(p)
    v = by["S400"]
    assert (v.bar_size, v.quantity, v.cut_length_final, v.bar_shape) == ("#4", "18", "9-7", "straight")
    assert v.classic_engine_row["row"]["length_in"] == 115.0
    prov = v.classic_engine_row["provenance"]
    assert prov["top_clear_in"]["class"] == "OBSERVED" and prov["top_clear_in"]["value"] == 2.0
    assert prov["bot_clear_in"]["class"] == "OBSERVED" and prov["bot_clear_in"]["value"] == 3.0
    assert prov["cover_in"]["class"] == "OBSERVED"
    # Nothing it depends on is assumed any more; the only flag is the drawing
    # evidence (synthetic callouts) -- see test above.
    assert _only_evidence_reasons(v.needs_review_reason)
    # Same rows as the Classic engine run on the same facts (marks, spiral, brace untouched).
    engine = _vendored_rows(v.classic_engine_row["inputs"])
    assert [r.classic_engine_row["row"] for r in by.values()] == engine
    s, b = by["400"].classic_engine_row["row"], by["401"].classic_engine_row["row"]
    assert (s["shape"], s["leg_a_in"], s["leg_b_in"], s["leg_c_in"]) == ("SPI", 115.0, 24.0, 3.0)
    assert (b["bend_type"], b["leg_a_in"], b["leg_b_in"], b["leg_g_in"]) == ("2", 24.0, 23.0, 24.0)   # spiral cage


def test_routed_g06_without_clearances_withholds_the_default_length():
    """Was `..._keeps_flagged_defaults` and expected cut_length_final == "9-6".
    2026-11-12 policy (owner-approved): a vertical cut built on an end clearance the drawing does
    not state is withheld until a reviewer approves the clearance value. Recorded reads had
    released 9-6 and 10-6 on the 3" default where the verified bar is 9-7. The defaults are still
    labelled COMPANY_STANDARD and flagged; the 9-6 is kept as the estimate only."""
    by = _routed(_G06_PARAMS)
    v = by["S400"]
    assert not v.cut_length_final and v.estimated_cut_length == "9-6"            # 3"/3" engine defaults
    assert "shop_default_not_on_drawing" in v.needs_review_reason
    prov = v.classic_engine_row["provenance"]
    assert prov["top_clear_in"]["class"] == "COMPANY_STANDARD" and prov["top_clear_in"]["assumed"]
    assert v.needs_review and "top_clear_in" in v.needs_review_reason and "bot_clear_in" in v.needs_review_reason


def test_stated_clearance_outside_engine_range_is_unresolved_not_default():
    by = _routed(dict(_G06_PARAMS, top_clear="1'-2\"", bottom_clear="3\""))
    v = by["S400"]
    prov = v.classic_engine_row["provenance"]
    assert prov["top_clear_in"]["class"] == "UNRESOLVED"
    assert prov["bot_clear_in"]["class"] == "OBSERVED"
    assert "unresolved: top_clear_in" in v.needs_review_reason


def test_top_or_bottom_note_is_not_read_as_side_cover():
    from src.param_solver_bridge import params_to_solver_dims
    p = dict(_G06_PARAMS, cover_notes=["2\" CLEAR TOP"], ring_od="")
    dims = params_to_solver_dims("CAGE_DRILLED_PIER", p)
    assert "cover_in" not in dims and "top_clear_in" not in dims


# ── Cage Fix #3: the spacing check validates the spacing that placed the bars ─

_CRS = dict(hole_diameter_ft=3, cage_depth_ft=20, vert_bar_size="#5", vert_count=20, cover_in=3,
            top_clear_in=3, bot_clear_in=3, ring_bar_size="#3", transverse_type="T3 Rings")


def _validator_lines(inputs):
    import contextlib, io
    from vistadetail.engine.classic_parity import generate_barlist_classic
    from vistadetail.engine.reasoning_logger import ReasoningLogger
    from vistadetail.engine.templates.cage import CageTemplate
    log = ReasoningLogger(None)
    with contextlib.redirect_stdout(io.StringIO()):
        rows = generate_barlist_classic(CageTemplate(), dict(inputs), log)
    lines = [(t.strip(), m.strip()) for (_, t, m, _d, s) in log.get_lines()
             if s == "Validator" and ("spacing" in m.lower() or "pitch" in m.lower())]
    return rows, lines


def _params(inputs):
    from vistadetail.engine.templates.cage import CageTemplate
    return CageTemplate().parse_and_validate(dict(inputs))


def test_validator_reads_the_schedule_not_the_16in_default():
    from vistadetail.engine.rules.cage_rules import transverse_spacings
    inp = dict(_CRS, ring_schedule="3 #3 ties in the top 5in, #3 ties @6in oc")
    assert _params(inp).ring_spacing_in == 16.0              # the unused default is still there
    assert transverse_spacings(_params(inp)) == pytest.approx([5 / 3, 6.0])
    rows, lines = _validator_lines(inp)
    assert lines == [("✓ OK", "Transverse spacing 1.66667 / 6 in  [ACI §26.7.2]")]
    assert not any("16" in m for _, m in lines)
    ring = [r for r in rows if r.source_rule == "rule_cage_hoops_standard"][0]
    assert ring.qty == 41                                     # fabrication unchanged


def test_supplied_spacing_over_limit_is_flagged_even_though_default_16_passes():
    inp = dict(_CRS, ring_schedule="#3 ties @24in oc")
    _, lines = _validator_lines(inp)
    assert lines and lines[0][0] == "WARN" and lines[0][1].startswith("Ring spacing 24 in > 18 in")
    # ... and the warning lands on the PRO ring row's review state.
    from src.cage_engine import solve_circular_cage
    ring = [c for c in solve_circular_cage(inp)
            if c["classic_engine_row"]["row"]["source_rule"] == "rule_cage_hoops_standard"][0]
    assert ring["needs_review"] and "Ring spacing 24 in > 18 in" in ring["needs_review_reason"]


def test_valid_supplied_spacing_passes_and_reports_itself():
    _, lines = _validator_lines(dict(_CRS, ring_schedule="#3 ties @6in oc"))
    assert lines == [("✓ OK", "Transverse spacing 6 in  [ACI §26.7.2]")]


def test_two_tier_top_zone_validates_both_spacings():
    from vistadetail.engine.rules.cage_rules import transverse_spacings
    inp = dict(_CRS, ring_spacing_in=12, top_zone_len_in=6, top_zone_spacing_in=3)
    assert transverse_spacings(_params(inp)) == [3.0, 12.0]
    _, lines = _validator_lines(inp)
    assert lines == [("✓ OK", "Transverse spacing 3 / 12 in  [ACI §26.7.2]")]


def test_spiral_pitch_check_uses_the_pitch():
    inp = dict(_CRS, transverse_type="Spiral", ring_spacing_in=4, spiral_end_turns=1.5)
    _, lines = _validator_lines(inp)
    assert lines[0][0] == "WARN" and lines[0][1].startswith("Spiral pitch 4 in > 3 in")
    _, ok = _validator_lines(dict(inp, ring_spacing_in=3))
    assert ok == [("✓ OK", "Transverse spacing 3 in  [ACI §26.7.2]")]


# ── Cage Fix #4: spiral review text reports the finishing turns actually used ─

def _spiral_callout(dims):
    from src.cage_engine import solve_circular_cage
    return [c for c in solve_circular_cage(dims) if c["classic_engine_row"]["row"]["shape"] == "SPI"][0]


@pytest.mark.usefixtures("no_spiral_shop_rules")   # engine echo of the turns it ran with
def test_spiral_review_reports_1_5_when_run_with_1_5():
    c = _spiral_callout(G06)                                   # G06 locked: 1.5 turns, OBSERVED
    flag = c["classic_engine_row"]["row"]["review_flag"]
    assert "finishing turns: 1.5 each end as run" in flag and "settled at 2" not in flag
    assert "spiral finishing turns: 1.5 each end (OBSERVED)" in c["needs_review_reason"]


@pytest.mark.usefixtures("no_spiral_shop_rules")   # engine echo of the turns it ran with
def test_spiral_review_reports_2_when_run_with_2():
    c = _spiral_callout(dict(G06, spiral_end_turns=2))
    assert "finishing turns: 2 each end as run" in c["classic_engine_row"]["row"]["review_flag"]
    assert "spiral finishing turns: 2 each end (OBSERVED)" in c["needs_review_reason"]


@pytest.mark.usefixtures("no_spiral_shop_rules")   # engine echo of the turns it ran with
def test_default_finishing_turns_are_labelled_company_standard():
    dims = {k: v for k, v in G06.items() if k != "spiral_end_turns"}
    c = _spiral_callout(dims)
    assert "spiral finishing turns: 2 each end (COMPANY_STANDARD)" in c["needs_review_reason"]
    assert "company_standard: spiral_end_turns" in c["needs_review_reason"]


@pytest.mark.usefixtures("no_spiral_shop_rules")   # engine echo of the turns it ran with
def test_no_hardcoded_settled_text_survives():
    for turns in (1.0, 1.5, 2.0):
        flag = _spiral_callout(dict(G06, spiral_end_turns=turns))["classic_engine_row"]["row"]["review_flag"]
        assert "settled" not in flag and f"finishing turns: {turns:g} each end as run" in flag


@pytest.mark.usefixtures("no_spiral_shop_rules")   # engine echo of the turns it ran with
def test_finishing_turn_text_fix_leaves_geometry_unchanged():
    r = _spiral_callout(G06)["classic_engine_row"]["row"]
    assert (round(r["length_in"], 4), r["leg_a_in"], r["leg_b_in"], r["leg_c_in"], r["qty"], r["mark"]) == \
        (3166.7254, 115.0, 24.0, 3.0, 1, "400")
    assert r["notes"] == 'Spiral @3" pitch, 42 turns (1.5 finishing each end)'
