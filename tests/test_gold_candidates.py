"""Gold candidates written from the correction bank (src/gold_candidates.py)."""
from __future__ import annotations

import csv

from src.correction_capture import TakeoffCaptureStore, row_key
from src.gold_candidates import write_gold_candidates


def _row(**over):
    base = {"JobID": "J1", "PageNumber": 1, "StructureKey": "S1", "StructureLabel": "Pier 1",
            "BarMark": "A1", "BarSize": "#8", "Quantity": 8, "Location": "vert", "Description": "verts"}
    base.update(over)
    return base


def _read(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_corrected_values_win_and_confirmed_rows_keep_prediction(tmp_path):
    store = TakeoffCaptureStore(tmp_path / "bank")
    a, b, c = _row(), _row(BarMark="A2", Quantity=4), _row(BarMark="A3", Quantity=2)
    store.record_predictions("J1", [a, b, c])
    store.record_correction("J1", row_key(a), {"Quantity": 10}, corrector="DR")
    store.record_confirmation("J1", row_key(b), corrector="DR")      # c stays unreviewed

    paths = write_gold_candidates(tmp_path / "out", tmp_path / "bank")
    assert [p.name for p in paths] == ["J1.candidate.gold.csv"]
    rows = {r["BarMark"]: r for r in _read(paths[0])}
    assert set(rows) == {"A1", "A2"}                                  # unreviewed row left out
    assert rows["A1"]["Quantity"] == "10" and rows["A1"]["Label"] == "corrected"
    assert rows["A2"]["Quantity"] == "4" and rows["A2"]["Label"] == "confirmed"


def test_candidates_are_not_picked_up_as_gold_and_unsafe_job_ids_are_cleaned(tmp_path):
    store = TakeoffCaptureStore(tmp_path / "bank")
    r = _row(JobID="../evil job")
    store.record_predictions("../evil job", [r])
    store.record_confirmation("../evil job", row_key(r))
    paths = write_gold_candidates(tmp_path / "out", tmp_path / "bank")
    assert paths[0].parent == tmp_path / "out"                        # no path escape
    assert paths[0].name.endswith(".candidate.gold.csv")              # regression only reads *.gold.csv beside a PDF stem


def test_empty_bank_writes_nothing(tmp_path):
    assert write_gold_candidates(tmp_path / "out", tmp_path / "bank") == []
