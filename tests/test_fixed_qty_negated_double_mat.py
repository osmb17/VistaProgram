"""Fixed-qty "double mat" recoveries must not fire on a negated note (2026-11-06).

The fixed-qty path has three "double mat" checks: the leading-count gate, the
`mat` -> `double mat` location relabel, and the halving recovery. Each used a bare
substring test, so "14 #5 @ 12 EW, not double mat" counted as a double-mat row.
Synthetic callouts only; no model calls.
"""
from __future__ import annotations

import pytest

from src.rebar_calculator import generate_full_barlist


def _bars(evidence: str, qty: int):
    s = {"structure_ref": "A", "structure_label": "PAD", "dimensions": {"length": "10-0", "width": "6-0"},
         "rebar_callouts": [{"bar_type": "fixed_qty", "bar_size": "#5", "quantity": qty, "spacing": "12",
                             "spacing_direction": "each way", "location": "mat",
                             "evidence_text": evidence, "source_page": 1}]}
    return generate_full_barlist({"job_id": "t", "structures": [s]})[0]["bars"]


@pytest.mark.parametrize("evidence", ["14 #5 @ 12 EW, not double mat", "14 #5 @ 12 EW. No double mat"])
def test_negated_double_mat_does_not_raise_stated_quantity(evidence):
    # Same result as the evidence without any double-mat wording: the stated 5 stands.
    assert [b["quantity"] for b in _bars("14 #5 @ 12 EW", 5)] == [5]
    assert [b["quantity"] for b in _bars(evidence, 5)] == [5]


@pytest.mark.parametrize("evidence", ["14 #5 @ 12 EW, not double mat", "14 #5 @ 12 EW. No double mat"])
def test_negated_double_mat_does_not_relabel_location(evidence):
    assert [b["location"] for b in _bars(evidence, 14)] == ["mat"]


def test_genuine_double_mat_fixed_qty_still_recovers_and_relabels():
    bars = _bars("14 #5 @ 12 double mat EW", 5)
    assert [(b["quantity"], b["location"]) for b in bars] == [(14, "double mat")]
    # halved by the model (7 = 14 / 2): still recovered to the stated 14
    assert [b["quantity"] for b in _bars("14 #5 @ 12 double mat EW", 7)] == [14]
