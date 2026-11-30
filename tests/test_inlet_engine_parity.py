"""The vendored G Inlet engine equals Classic's at the pinned commit (vistadetail/UPSTREAM_INLET.json).

The fixture was generated from the upstream engine at that commit: a digest of the rows for each
of 100 input combinations, and five combinations in full. Standard-plan inputs only.
"""
from __future__ import annotations

import dataclasses
import hashlib
import importlib
import itertools
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIX = json.loads((ROOT / "tests" / "fixtures" / "g_inlet_parity.json").read_text())
PIN = ROOT / "vistadetail" / "UPSTREAM_INLET.json"
GRID = list(itertools.product(["G1", "G3", "G4", "G5", "G6"], [3.0, 4.5, 6.0, 8.0, 10.5], ["Type 24", "Type 18"], [1, 3]))


class _Log:
    def __getattr__(self, name):
        return lambda *a, **k: None


def _rows(inlet_type, h, grate, n):
    from vistadetail.engine.rules import RULE_REGISTRY
    from vistadetail.engine.templates.g_inlet import TEMPLATE
    raw = {f.name: f.default for f in TEMPLATE.inputs}
    raw.update(inlet_type=inlet_type, y_dim_ft=h, grate_type=grate, num_structures=n)
    rows = RULE_REGISTRY["rule_g_inlet"](TEMPLATE.parse_and_validate(raw), _Log())
    return [{f: getattr(r, f) for f in FIX["fields"]} for r in rows]


def _digest(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()


def test_pin_file_hashes_match_the_vendored_files():
    pin = json.loads(PIN.read_text())
    assert pin["upstream_commit"].startswith(FIX["upstream_commit"])
    assert len(pin["byte_identical_files"]) == 7
    for rel, sha in pin["byte_identical_files"].items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == sha, rel


def test_fixture_fields_are_the_engine_row_fields():
    from vistadetail.engine.schema import BarRow
    assert sorted(f.name for f in dataclasses.fields(BarRow)) == FIX["fields"]


@pytest.mark.parametrize("inlet_type,h,grate,n", GRID)
def test_rows_equal_upstream(inlet_type, h, grate, n):
    assert _digest(_rows(inlet_type, h, grate, n)) == FIX["digests"][f"{inlet_type}|{h}|{grate}|{n}"]


@pytest.mark.parametrize("key", sorted(FIX["rows"]))
def test_rows_equal_upstream_field_by_field(key):
    t, h, grate, n = key.split("|")
    got, want = _rows(t, float(h), grate, int(n)), FIX["rows"][key]
    assert len(got) == len(want)
    for g, w in zip(got, want):
        assert json.loads(json.dumps(g, default=str)) == w


def test_no_row_is_review_flagged_or_blank():
    for t, h, grate, n in GRID:
        for r in _rows(t, h, grate, n):
            assert r["size"] and r["qty"] > 0 and r["length_in"] > 0


@pytest.mark.parametrize("mod", ["g1_inlet", "g3_inlet", "g4_inlet", "g5_inlet", "g6_inlet"])
def test_retired_per_type_templates_still_import_and_resolve(mod):
    from vistadetail.engine.rules import RULE_REGISTRY
    m = importlib.import_module(f"vistadetail.engine.templates.{mod}")
    assert all(name in RULE_REGISTRY for name in m.TEMPLATE.rules)


# ── final barlist (Classic post-processing, bend types included) ─────────

def _final(inlet_type, h, grate, n):
    from vistadetail.engine.classic_parity import generate_barlist_classic
    from vistadetail.engine.templates.g_inlet import TEMPLATE
    raw = {f.name: f.default for f in TEMPLATE.inputs}
    raw.update(inlet_type=inlet_type, y_dim_ft=h, grate_type=grate, num_structures=n)
    return [{f: getattr(r, f) for f in FIX["fields"]} for r in generate_barlist_classic(TEMPLATE, raw, _Log())]


@pytest.mark.parametrize("inlet_type,h,grate,n", GRID)
def test_final_barlist_equals_upstream(inlet_type, h, grate, n):
    assert _digest(_final(inlet_type, h, grate, n)) == FIX["final_digests"][f"{inlet_type}|{h}|{grate}|{n}"]


@pytest.mark.parametrize("key", sorted(FIX["final_rows"]))
def test_final_barlist_equals_upstream_field_by_field(key):
    t, h, grate, n = key.split("|")
    got, want = _final(t, float(h), grate, int(n)), FIX["final_rows"][key]
    assert len(got) == len(want)
    for g, w in zip(got, want):
        assert json.loads(json.dumps(g, default=str)) == w


def test_relabel_module_matches_its_pin():
    pin = json.loads(PIN.read_text())["partial_copies"]["vistadetail/engine/dane_bend_types.py"]
    assert hashlib.sha256((ROOT / "vistadetail" / "engine" / "dane_bend_types.py").read_bytes()).hexdigest() == pin["sha256"]


def test_relabel_runs_only_for_the_inlet_calculator():
    from vistadetail.engine.classic_parity import DANE_BEND_TYPE_TEMPLATES
    assert DANE_BEND_TYPE_TEMPLATES == frozenset({"G Inlet"})


def test_cage_and_slab_pinned_files_are_untouched():
    for name in ("UPSTREAM_CAGE.json", "UPSTREAM_SLAB.json"):
        pin = json.loads((ROOT / "vistadetail" / name).read_text())
        for rel, sha in (pin.get("byte_identical_files") or {}).items():
            assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == sha, rel
