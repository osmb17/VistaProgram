"""
Slab parity — PRO's VISTA_SLAB_ON_GRADE runs CNStruct Classic's Slab on Grade
v2.5 engine (pinned byte-for-byte in vistadetail/UPSTREAM_SLAB.json), and the
solver bridge feeds it only what the drawing states (rules A-F).

No model calls. Classic is read with `git archive` of the pinned commit into a
temp dir; the RebarGenerator checkout itself is never modified.
"""
from __future__ import annotations

import copy
import dataclasses
import hashlib
import io
import json
import os
import random
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = Path(os.environ.get("REBARGENERATOR_DIR", ROOT.parent / "RebarGenerator"))
PIN = json.loads((ROOT / "vistadetail" / "UPSTREAM_SLAB.json").read_text())
PLAN = "VISTA_SLAB_ON_GRADE"

G01_PARAMS = {
    "structure_label": "(N) SLAB DEPRESSION",
    "pad_length": "31'-7 1/2\"", "pad_width": "20'-10\"", "pad_thickness": "6\"",
    "mats": [{"bar_size": "#4", "spacing": "18\"", "distribution": "EA WAY",
              "verbatim": "6\" CONC SLAB ON GRADE W/ #4@18\" EA WAY", "evidence_view": "Plan View"}],
    "edge_condition": "unknown", "footing_depth": "", "dowels": [], "cover_notes": [],
    "notes": ["Only a plan view is shown; no section, so edge condition, mat count (single vs double) "
              "and cover are not stated."],
}


def _params(**over):
    p = copy.deepcopy(G01_PARAMS)
    p.update(over)
    return p


def _mat(verbatim="6\" CONC SLAB ON GRADE W/ #4@18\" EA WAY", size="#4", spacing="18\"", dist="EA WAY"):
    return {"bar_size": size, "spacing": spacing, "distribution": dist, "verbatim": verbatim}


def _bridge(params):
    from src.param_solver_bridge import params_to_solver_dims
    return params_to_solver_dims(PLAN, copy.deepcopy(params))


def _solver():
    from src.parametric_plans import _ensure_solvers_loaded, list_solvers
    _ensure_solvers_loaded()
    return next(s for s in list_solvers() if s.plan_code == PLAN)


def _rows(dims):
    """Engine callouts for bridge dims, or None when the solver refuses."""
    from src.parametric_plans import solve_by_code
    r = solve_by_code(PLAN, dims)
    return None if r is None else [(c["bar_marks"][0], c["bar_size"], c["quantity"], c["dim_b"]) for c in r.bar_rows]


def _dispatch(params, label="SLAB ON GRADE"):
    """Real dispatcher with a cached-param stub (no Vision dims, no model)."""
    from src.parametric_dispatcher import apply_parametric_solvers
    struct = {"structure_label": label, "structure_ref": "P", "page_number": 1,
              "dimensions": {}, "rebar_callouts": []}
    stub = lambda _s, _a: {"params": copy.deepcopy(params), "problems": [], "conflicts": [], "needs_review": False}
    return apply_parametric_solvers({"job_id": "t", "structures": [struct]}, None, param_extractor=stub)["structures"][0]


# ── Phase 1: pinned Classic source ─────────────────────────────────────────

def test_pinned_slab_files_match_hashes():
    for rel, sha in PIN["byte_identical_files"].items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == sha, rel


def test_slab_dependencies_match_hashes():
    for rel, sha in PIN["dependencies_byte_identical"].items():
        if rel.startswith("_"):
            continue
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == sha, rel


def test_pin_records_commit_paths_and_sync_date():
    assert len(PIN["upstream_commit"]) == 40 and PIN["synced"] == "2026-10-19"
    assert set(PIN["file_commits"]) == set(PIN["byte_identical_files"])


def _have_upstream_commit() -> bool:
    try:
        return subprocess.run(["git", "-C", str(UPSTREAM), "cat-file", "-e", PIN["upstream_commit"]],
                              capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


needs_upstream = pytest.mark.skipif(not _have_upstream_commit(),
                                    reason="sibling RebarGenerator checkout with the pinned commit not present")


@pytest.fixture(scope="module")
def upstream_tree(tmp_path_factory):
    """`git archive` of the pinned commit's vistadetail package (read-only on the repo)."""
    out = tmp_path_factory.mktemp("rg_pin")
    data = subprocess.run(["git", "-C", str(UPSTREAM), "archive", PIN["upstream_commit"], "vistadetail"],
                          capture_output=True, check=True, timeout=120).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        try:
            tf.extractall(out, filter="data")
        except TypeError:                     # Python without extraction filters
            tf.extractall(out)
    return out


@needs_upstream
def test_pinned_files_equal_the_upstream_commit(upstream_tree):
    for rel, sha in PIN["byte_identical_files"].items():
        assert hashlib.sha256((upstream_tree / rel).read_bytes()).hexdigest() == sha, rel


def test_standee_rule_registered_and_template_rules_resolve():
    from vistadetail.engine.rules import RULE_REGISTRY
    from vistadetail.engine.templates.slab_on_grade import SlabOnGradeTemplate
    t = SlabOnGradeTemplate()
    assert t.name == "Slab on Grade" and t.version.startswith("2.5")
    assert all(r in RULE_REGISTRY for r in t.rules) and "rule_sog_standees" in t.rules


# ── 14. Classic / PRO engine parity ────────────────────────────────────────

def _random_cases(n, seed=11):
    rnd = random.Random(seed)
    fams = ["unclassified", "slab_on_grade", "att_hooked_pad", "equipment_double_mat_pad", "other_pad_or_slab"]
    cases = [dict(structure_family="slab_on_grade", slab_length_ft=379.5 / 12, slab_width_ft=250 / 12,
                  slab_thickness_in=6, bar_size="#4", spacing_in=18, mats="single")]
    for _ in range(n):
        c = dict(structure_family=rnd.choice(fams),
                 slab_length_ft=rnd.choice([4, 8.5, 10 + 10 / 12, 20.8125, 31.625, 64.25, 15 + 4.125 / 12]),
                 slab_width_ft=rnd.choice([3, 4, 10 + 10 / 12, 12.5, 20 + 10 / 12, 22 + 9.75 / 12]),
                 slab_thickness_in=rnd.choice([4, 5, 6, 8, 12]),
                 bar_size=rnd.choice(["#3", "#4", "#5", "#6"]),
                 spacing_in=rnd.choice([6, 8, 10, 12, 16, 18]),
                 cover_in=rnd.choice([1.5, 2, 3]), mats=rnd.choice(["single", "double"]))
        if rnd.random() < 0.3:
            c.update(mat_ends=rnd.choice(["hook one end", "hook both ends"]), mat_hook_leg_in=rnd.choice([6, 9, 12]),
                     hook_leg_provenance="DRAWING")
        if rnd.random() < 0.25:
            c.update(has_edge_beam="yes", edge_bar_size=rnd.choice(["#4", "#5"]),
                     edge_bars_per_side=rnd.choice([1, 2]), edge_bar_evidence="drawing")
        if rnd.random() < 0.2:
            c.update(min_bars_each_way=rnd.choice([3, 4]))
        cases.append(c)
    return cases


_UPSTREAM_SCRIPT = (
    "import io,contextlib,dataclasses,json,sys\n"
    "from vistadetail.engine.calculator import generate_barlist\n"
    "from vistadetail.engine.reasoning_logger import ReasoningLogger\n"
    "from vistadetail.engine.templates.slab_on_grade import SlabOnGradeTemplate\n"
    "out=[]\n"
    "for p in json.load(sys.stdin):\n"
    "    try:\n"
    "        with contextlib.redirect_stdout(io.StringIO()):\n"
    "            rows=generate_barlist(SlabOnGradeTemplate(),p,ReasoningLogger(None),call_ai=False)\n"
    "        out.append([dataclasses.asdict(r) for r in rows])\n"
    "    except Exception as e:\n"
    "        out.append({'error': type(e).__name__ + ': ' + str(e)})\n"
    "print(json.dumps(out))\n"
)


def _upstream_rows(tree, cases):
    env = dict(os.environ, PYTHONPATH=str(tree), PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run([sys.executable, "-c", _UPSTREAM_SCRIPT], input=json.dumps(cases), cwd=str(tree),
                       capture_output=True, text=True, env=env, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def _pro_rows(p):
    from src.vista_engine_adapter import _SilentReasoningLog
    from vistadetail.engine.classic_parity import generate_barlist_classic
    from vistadetail.engine.templates.slab_on_grade import SlabOnGradeTemplate
    try:
        rows = generate_barlist_classic(SlabOnGradeTemplate(), dict(p), _SilentReasoningLog())
        return json.loads(json.dumps([dataclasses.asdict(r) for r in rows]))
    except Exception as e:
        return {"error": type(e).__name__ + ": " + str(e)}


@needs_upstream
def test_pro_slab_engine_rows_identical_to_classic(upstream_tree):
    cases = _random_cases(60)
    up = _upstream_rows(upstream_tree, cases)
    assert sum(isinstance(u, list) for u in up) >= 40          # most cases really produce rows
    for c, u in zip(cases, up):
        assert _pro_rows(c) == u, c


@needs_upstream
def test_known_gap_standee_ref_label_only(upstream_tree):
    """Standees are never turned on by the bridge; when an estimator does, the
    only difference is the vendored calculator's missing _REF_MAP label."""
    c = dict(structure_family="slab_on_grade", slab_length_ft=20, slab_width_ft=10, slab_thickness_in=8,
             bar_size="#4", spacing_in=12, mats="double", standee_qty=6, standee_bar_size="#4",
             standee_top_in=6, standee_leg_in=4, standee_foot_in=6)
    up, pro = _upstream_rows(upstream_tree, [c])[0], _pro_rows(c)
    assert isinstance(up, list) and len(up) == len(pro)
    for u, p in zip(up, pro):
        if u["source_rule"] == "rule_sog_standees":
            assert p["ref"] == "See rule_sog_standees" and u["ref"] != p["ref"]
            u, p = {**u, "ref": None}, {**p, "ref": None}
        assert u == p


def test_adapter_routes_slab_through_classic_post_processing():
    from vistadetail.engine.classic_parity import UPSTREAM_PARITY_TEMPLATES
    assert UPSTREAM_PARITY_TEMPLATES == {"Circular Cage", "Rectangular Cage", "Slab on Grade", "G Inlet"}
    assert _rows(_bridge(G01_PARAMS)) == [("S400", "#4", 14, "31-2"), ("S401", "#4", 22, "20-4")]


# ── 1/2. G01 ───────────────────────────────────────────────────────────────

def test_g01_bridge_and_engine_match_gold():
    d = _bridge(G01_PARAMS)
    assert {k: d[k] for k in ("L_ft", "W_ft", "T_in", "bar_size", "spacing_in", "structure_family")} == {
        "L_ft": 31.625, "W_ft": 250 / 12, "T_in": 6.0, "bar_size": "#4", "spacing_in": 18.0,
        "structure_family": "slab_on_grade"}
    assert _rows(d) == [("S400", "#4", 14, "31-2"), ("S401", "#4", 22, "20-4")]


def test_g01_full_pipeline_rows_and_provenance():
    s = _dispatch(G01_PARAMS)
    assert s["parametric_plan"] == PLAN
    assert sorted((c["quantity"], c["dim_b"]) for c in s["rebar_callouts"]) == [(14, "31-2"), (22, "20-4")]
    px = s["param_extraction"]
    assert px["provenance"]["cover_in"] == "COMPANY_STANDARD"
    assert px["provenance"]["bar_size"] == px["provenance"]["spacing_in"] == "OBSERVED"
    assert px["provenance"]["mats"] == "UNRESOLVED"
    assert s["needs_review"] and all(c["needs_review"] for c in s["rebar_callouts"])
    assert all("mat count not stated" in c["needs_review_reason"] for c in s["rebar_callouts"])


def test_g01_diagnostic_harness_final_barlist_passes():
    pytest.importorskip("fitz", reason="PRO pipeline deps not installed")
    from benchmark.gauntlet import g01_diagnostic as G
    res = G.run(with_classic=False)
    assert res["model_calls"] == 0
    assert res["scorecard"]["E_final_barlist"]["status"] == "PASS"


# ── B. reinforcement must come from the drawing ────────────────────────────

def test_3_missing_bar_size_refuses():
    d = _bridge(_params(mats=[_mat(size="")]))
    assert "bar_size" not in d and "spacing_in" not in d
    assert _rows(d) is None
    assert _solver().matches("slab on grade", d) < 0.5


def test_3b_bar_size_alone_cannot_run_on_template_default():
    """The solver refuses a missing bar size even when spacing is supplied."""
    d = _bridge(G01_PARAMS)
    d.pop("bar_size")
    assert _rows(d) is None


def test_4_missing_spacing_refuses():
    d = _bridge(_params(mats=[_mat(spacing="")]))
    assert "bar_size" not in d and "spacing_in" not in d
    assert _rows(d) is None
    s = _dispatch(_params(mats=[_mat(spacing="")]))
    assert "parametric_plan" not in s and s["needs_review"]
    assert any("missing its bar size or spacing" in r for r in s["param_extraction"]["review"])


def test_no_mats_refuses():
    d = _bridge(_params(mats=[]))
    assert _rows(d) is None and d["_provenance"]["bar_size"] == "UNRESOLVED"


def test_conflicting_mat_callouts_refuse():
    d = _bridge(_params(mats=[_mat(), _mat(verbatim="#5@12\" EA WAY", size="#5", spacing="12\"")]))
    assert "bar_size" not in d and _rows(d) is None
    assert any("disagree" in r for r in d["_review"])


# ── D. mat count ───────────────────────────────────────────────────────────

def test_5_explicit_single_mat():
    d = _bridge(_params(mats=[_mat(verbatim="6\" SLAB ON GRADE W/ #4@18\" EA WAY, SINGLE MAT")]))
    assert (d["mats"], d["_provenance"]["mats"]) == ("single", "OBSERVED")
    assert not any("mat count" in r for r in d.get("_review", []))
    assert _rows(d) == [("S400", "#4", 14, "31-2"), ("S401", "#4", 22, "20-4")]


def test_6_explicit_double_mat():
    d = _bridge(_params(mats=[_mat(verbatim="10\" SLAB ON GRADE W/ #4@18\" EA WAY T&B")]))
    assert (d["mats"], d["_provenance"]["mats"]) == ("double", "OBSERVED")
    assert _rows(d) == [("S400", "#4", 28, "31-2"), ("S401", "#4", 44, "20-4")]


def test_6b_separate_top_and_bottom_callouts_are_double():
    d = _bridge(_params(mats=[_mat(verbatim="SLAB ON GRADE #4@18\" EW TOP", dist="TOP"),
                              _mat(verbatim="SLAB ON GRADE #4@18\" EW BOT", dist="BOTTOM")]))
    assert d["mats"] == "double"


def test_7_unknown_mat_count_is_flagged_not_doubled():
    for verb in ("6\" CONC SLAB ON GRADE W/ #4@18\" EA WAY",
                 "6\" CONC SLAB ON GRADE W/ #4@18\" EA WAY (no T&B stated)",
                 "6\" SLAB ON GRADE W/ #4@18\" EA WAY, NOT T&B"):
        d = _bridge(_params(mats=[_mat(verbatim=verb)]))
        assert "mats" not in d and d["_provenance"]["mats"] == "UNRESOLVED", verb
        assert any("mat count not stated" in r for r in d["_review"]), verb
        assert [q for _, _, q, _ in _rows(d)] == [14, 22], verb      # Classic default single, never doubled


def test_7b_model_notes_are_not_read_as_mat_count():
    d = _bridge(_params(notes=["mat count: T&B (double)"]))
    assert "mats" not in d


def test_7c_single_and_double_wording_together_refuses():
    d = _bridge(_params(mats=[_mat(verbatim="SLAB ON GRADE #4@18\" EW SINGLE MAT"),
                              _mat(verbatim="SLAB ON GRADE #4@18\" EW T&B")]))
    assert _rows(d) is None and any("both single and double" in r for r in d["_review"])


# ── C. cover ───────────────────────────────────────────────────────────────

def test_8_explicit_drawing_cover():
    d = _bridge(_params(cover_notes=["2\" CLR"]))
    assert (d["cover_in"], d["_provenance"]["cover_in"]) == (2.0, "OBSERVED")
    assert d["_evidence"]["cover_in"] == "2\" CLR"
    # 379.5 - 4 = 375.5 -> 376 ; 250 - 4 = 246
    assert _rows(d) == [("S400", "#4", 14, "31-4"), ("S401", "#4", 22, "20-6")]


def test_8b_fractional_cover_and_top_bottom_clear_not_side_cover():
    assert _bridge(_params(cover_notes=["1 1/2\" CLR"]))["cover_in"] == 1.5
    d = _bridge(_params(cover_notes=["2\" CLR TOP"]))
    assert "cover_in" not in d and d["_provenance"]["cover_in"] == "COMPANY_STANDARD"


def test_8c_conflicting_cover_refuses():
    d = _bridge(_params(cover_notes=["2\" CLR", "3\" CLR"]))
    assert _rows(d) is None and any("conflicting clear-cover" in r for r in d["_review"])


def test_9_company_default_cover_is_labelled():
    d = _bridge(G01_PARAMS)
    assert "cover_in" not in d and d["_provenance"]["cover_in"] == "COMPANY_STANDARD"
    assert "company default" in d["_evidence"]["cover_in"]
    from vistadetail.engine.templates.slab_on_grade import SlabOnGradeTemplate
    assert next(f.default for f in SlabOnGradeTemplate().inputs if f.name == "cover_in") == 3.0


def test_9b_cover_deferred_to_a_detail_is_unresolved():
    d = _bridge(_params(cover_notes=["COVER: SEE 3/S5.1"]))
    assert d["_provenance"]["cover_in"] == "UNRESOLVED"
    assert any("deferred" in r for r in d["_review"])


# ── E. precision ───────────────────────────────────────────────────────────

def test_10_exact_fractional_dims():
    d = _bridge(_params(pad_length="15'-4 1/8\"", pad_width="8'-1 3/4\""))
    assert d["L_ft"] * 12 == 184.125 and d["W_ft"] * 12 == 97.75
    assert d["L_ft"] == 184.125 / 12 and d["W_ft"] == 97.75 / 12            # not rounded to 4 dp


def test_11_spacing_boundary_10ft10_at_10in():
    """130" / 10" is an exact multiple: floor+1 = 14 bars. The old 4-dp feet
    (10.8333 ft = 129.9996") would have dropped one."""
    d = _bridge(_params(pad_length="20'-0\"", pad_width="10'-10\"",
                        mats=[_mat(verbatim="SLAB ON GRADE W/ #4@10\" EA WAY", spacing="10\"")]))
    assert d["W_ft"] * 12 == 130.0
    rows = _rows(d)
    assert rows[0][2] == 14            # bars running the 20' way, counted across the 10'-10" width
    from vistadetail.engine import estimator_policy as pol
    assert pol.mat_count("slab_on_grade", round(130 / 12, 4) * 12, 10, 3).qty == 13   # the old drop


# ── A. structure type ──────────────────────────────────────────────────────

def test_12_unknown_structure_type_stays_unclassified():
    d = _bridge(_params(mats=[_mat(verbatim="6\" CONC SLAB W/ #4@18\" EA WAY")]))
    assert "structure_family" not in d and d["_provenance"]["structure_family"] == "UNRESOLVED"
    assert any("structure type not confirmed" in r for r in d["_review"])
    from src.parametric_plans import solve_by_code
    rows = solve_by_code(PLAN, d).bar_rows
    assert [r["quantity"] for r in rows] == [13, 21]           # Classic legacy floor, not SOG floor+1
    assert all("structure type not set" in r.get("notes", "") for r in rows)


def test_12b_slab_template_selection_alone_is_not_slab_on_grade():
    d = _bridge(_params(structure_label="SLAB", mats=[_mat(verbatim="#4@18\" EA WAY")]))
    assert "structure_family" not in d


def test_13_equipment_pad_wording_is_not_classified_slab_on_grade():
    d = _bridge(_params(structure_label="EQUIPMENT PAD",
                        mats=[_mat(verbatim="6\" CONC SLAB ON GRADE EQUIPMENT PAD W/ #4@18\" EA WAY")]))
    assert "structure_family" not in d
    assert any("pad wording" in r for r in d["_review"])


def test_13b_equipment_pad_plan_uses_the_same_slab_bridge():
    """Changed 2026-10-23 (was: pad bridge unchanged). VISTA_EQUIPMENT_PAD now runs the
    same Classic Slab on Grade engine, so both plans read identical inputs."""
    from src.param_solver_bridge import params_to_solver_dims
    assert params_to_solver_dims("VISTA_EQUIPMENT_PAD", G01_PARAMS) == params_to_solver_dims(
        "VISTA_SLAB_ON_GRADE", G01_PARAMS)


def test_13c_negated_slab_on_grade_is_not_positive():
    d = _bridge(_params(mats=[_mat(verbatim="STRUCTURAL SLAB (NOT SLAB ON GRADE) W/ #4@18\" EA WAY")]))
    assert "structure_family" not in d


# ── F. optional reinforcement ──────────────────────────────────────────────

def test_f_hooks_edges_standees_never_switched_on():
    d = _bridge(_params(edge_condition="thickened edge",
                        mats=[_mat(verbatim="SLAB ON GRADE W/ #4@18\" EA WAY W/ STD HOOKS, CHAIRS @4'-0\"")]))
    for k in ("mat_ends", "has_edge_beam", "standee_qty", "mat_hook_leg_in", "edge_bars_per_side"):
        assert k not in d
    assert any("hooks, edge bars, standees" in r for r in d["_review"])
    rows = _rows(d)
    assert [r[0] for r in rows] == ["S400", "S401"]              # mat bars only, straight


def test_g01_has_no_optional_reinforcement_review():
    assert not any("not generated" in r for r in _bridge(G01_PARAMS).get("_review", []))
