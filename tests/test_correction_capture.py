"""
Tests for the correction-capture flywheel (src/correction_capture.py).

These lock the contract that makes banked events usable as training data
months from now:
  - row_key is stable across runs and volatile-field changes
  - predictions + corrections join into training pairs with field diffs
  - confirmations are positive labels
  - partial corrections merge over the prediction
  - retrieval (find_similar) surfaces the relevant pair deterministically
  - a torn/garbage line never poisons the bank

No API calls — pure deterministic, fast.
"""

from __future__ import annotations

import json

from src.correction_capture import (
    SCHEMA_VERSION,
    TakeoffCaptureStore,
    row_key,
)


def _row(**over):
    base = {
        "JobID": "J1",
        "PageNumber": 2,
        "StructureKey": "s1",
        "StructureLabel": "Catch Basin",
        "BarMark": "800",
        "BarSize": "#8",
        "Quantity": 46,
        "Spacing": "10\"",
        "Location": "bottom mat",
        "Description": "transverse",
        "EvidenceText": "#8 @ 10\" O.C. TOP AND BOTTOM EACH WAY",
        "BBox": [10, 20, 30, 40],
        "Confidence": 0.9,
        "NeedsReview": False,
    }
    base.update(over)
    return base


def test_row_key_stable_across_volatile_fields():
    a = _row()
    b = _row(Confidence=0.2, NeedsReview=True, EvidenceText="different")
    assert row_key(a) == row_key(b), "volatile fields must not change identity"
    c = _row(Quantity=44)
    assert row_key(a) != row_key(c), "identity fields must change identity"


def test_prediction_correction_roundtrip(tmp_path):
    store = TakeoffCaptureStore(tmp_path)
    r = _row()
    assert store.record_predictions("J1", [r]) == 1
    key = row_key(r)

    # Partial correction: estimator fixes only the quantity.
    store.record_correction("J1", key, {"Quantity": 44}, reason="recount", corrector="DR")

    pairs = store.export_training_pairs()
    assert len(pairs) == 1
    p = pairs[0]
    assert p["label"] == "corrected"
    assert p["corrected"]["Quantity"] == 44
    # merge semantics: untouched fields survive from the prediction
    assert p["corrected"]["BarSize"] == "#8"
    assert p["fields_changed"] == ["Quantity"]
    assert p["reason"] == "recount"
    # evidence rides along for future training crops
    assert p["evidence"]["evidence_text"].startswith("#8 @ 10")


def test_confirmation_is_positive_label(tmp_path):
    store = TakeoffCaptureStore(tmp_path)
    r = _row()
    store.record_predictions("J1", [r])
    store.record_confirmation("J1", row_key(r), corrector="DR")

    pairs = store.export_training_pairs()
    assert len(pairs) == 1
    assert pairs[0]["label"] == "confirmed"
    assert pairs[0]["corrected"] is None
    assert pairs[0]["fields_changed"] == []


def test_unreviewed_predictions_produce_no_pairs(tmp_path):
    store = TakeoffCaptureStore(tmp_path)
    store.record_predictions("J1", [_row()])
    assert store.export_training_pairs() == []
    s = store.stats()
    assert s["prediction"] == 1 and s["labeled_pairs"] == 0


def test_latest_prediction_wins_on_rerun(tmp_path):
    # Rerunning the same PDF re-banks the same row_key; the join must use
    # the newest prediction, and the correction stays attached.
    store = TakeoffCaptureStore(tmp_path)
    r1 = _row(Confidence=0.5)
    store.record_predictions("J1", [r1])
    r2 = _row(Confidence=0.95)  # same identity, new run
    store.record_predictions("J1", [r2])
    store.record_correction("J1", row_key(r1), {"Quantity": 44})

    pairs = store.export_training_pairs()
    assert len(pairs) == 1
    assert pairs[0]["predicted"]["Confidence"] == 0.95


def test_export_writes_jsonl(tmp_path):
    store = TakeoffCaptureStore(tmp_path)
    r = _row()
    store.record_predictions("J1", [r])
    store.record_correction("J1", row_key(r), {"BarSize": "#6"})
    out = tmp_path / "pairs.jsonl"
    pairs = store.export_training_pairs(out)
    assert len(pairs) == 1
    lines = [json.loads(x) for x in out.read_text().splitlines() if x.strip()]
    assert lines[0]["fields_changed"] == ["BarSize"]


def test_find_similar_retrieves_relevant_pair(tmp_path):
    store = TakeoffCaptureStore(tmp_path)
    wall = _row(StructureKey="w", Location="wall vertical",
                EvidenceText="#8 @ 10\" O.C. EACH SIDE, VERTICAL")
    slab = _row(StructureKey="s", Location="floor slab",
                EvidenceText="#8 @ 10\" O.C. TOP AND BOTTOM EACH WAY")
    store.record_predictions("J1", [wall, slab])
    store.record_confirmation("J1", row_key(wall))
    store.record_confirmation("J1", row_key(slab))

    hits = store.find_similar("vertical wall bars each side", k=1)
    assert len(hits) == 1
    assert hits[0]["predicted"]["Location"] == "wall vertical"


def test_garbage_line_does_not_poison_bank(tmp_path):
    store = TakeoffCaptureStore(tmp_path)
    r = _row()
    store.record_predictions("J1", [r])
    with open(store.bank_path, "a", encoding="utf-8") as f:
        f.write("{not json!!!\n")
    store.record_confirmation("J1", row_key(r))
    assert len(store.export_training_pairs()) == 1


def test_events_carry_schema_version(tmp_path):
    store = TakeoffCaptureStore(tmp_path)
    store.record_predictions("J1", [_row()])
    ev = next(store.events())
    assert ev["schema_version"] == SCHEMA_VERSION


def test_row_key_type_stable_across_int_float_str():
    # Pipeline banks native types; a reviewed CSV reads back strings; both
    # must hash identically or corrections silently detach (found in review).
    assert row_key(_row(Quantity=46)) == row_key(_row(Quantity="46"))
    assert row_key(_row(Quantity=46)) == row_key(_row(Quantity=46.0))
    assert row_key(_row(Quantity=46)) == row_key(_row(Quantity="46.0"))
    # and zero is a value, not a missing field
    assert row_key(_row(Quantity=0)) != row_key(_row(Quantity=""))


def test_diff_is_type_stable(tmp_path):
    # 46 (banked int) vs "46" (CSV string) must NOT count as a change.
    store = TakeoffCaptureStore(tmp_path)
    r = _row(Quantity=46)
    store.record_predictions("J1", [r])
    store.record_correction("J1", row_key(r), {"Quantity": "46", "BarSize": "#6"})
    pairs = store.export_training_pairs()
    assert pairs[0]["fields_changed"] == ["BarSize"]


def _write_csv(path, rows):
    import csv as _csv
    cols = list(rows[0].keys())
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = _csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow(r)


def test_ingest_review_roundtrip(tmp_path):
    # The no-UI labeling path: pipeline banks predictions (native types),
    # estimator edits the CSV (strings), ingest attaches everything.
    store = TakeoffCaptureStore(tmp_path)
    wall = _row(StructureKey="w", Location="wall vertical", Quantity=125)
    slab = _row(StructureKey="s", Location="floor slab", Quantity=46)
    store.record_predictions("J1", [wall, slab])

    def to_csv_row(r):
        out = {k: ("" if v is None else v) for k, v in r.items() if k != "BBox"}
        return out

    orig = tmp_path / "barlist.csv"
    reviewed = tmp_path / "barlist_reviewed.csv"
    _write_csv(orig, [to_csv_row(wall), to_csv_row(slab)])
    # estimator fixes the wall qty (identity field!) and leaves slab untouched
    wall_fixed = to_csv_row(wall)
    wall_fixed["Quantity"] = "120"
    _write_csv(reviewed, [wall_fixed, to_csv_row(slab)])

    summary = store.ingest_review("J1", orig, reviewed, corrector="DR")
    assert summary["corrections"] == 1
    assert summary["confirmations"] == 1

    pairs = store.export_training_pairs()
    assert len(pairs) == 2
    by_label = {p["label"]: p for p in pairs}
    # the correction attached to the ORIGINAL prediction despite Quantity
    # (an identity field) having been edited
    assert by_label["corrected"]["fields_changed"] == ["Quantity"]
    assert by_label["corrected"]["corrected"]["Quantity"] == "120"
    assert by_label["corrected"]["predicted"]["Quantity"] == 125
    assert by_label["confirmed"]["predicted"]["Quantity"] == 46


def test_ingest_review_counts_extra_rows(tmp_path):
    store = TakeoffCaptureStore(tmp_path)
    r = _row()
    store.record_predictions("J1", [r])
    csv_row = {k: ("" if v is None else v) for k, v in r.items() if k != "BBox"}
    orig = tmp_path / "o.csv"
    reviewed = tmp_path / "r.csv"
    _write_csv(orig, [csv_row])
    added = dict(csv_row); added["BarMark"] = "999"; added["Location"] = "added in review"
    _write_csv(reviewed, [csv_row, added])
    summary = store.ingest_review("J1", orig, reviewed)
    assert summary["extra_reviewed_rows"] == 1
    assert summary["confirmations"] == 1


# ── withheld cages (refusal / completion events) ─────────────────────────

def _refusal(**over):
    item = {
        "job_id": "J1", "page_number": 3, "structure_ref": "Pier 1",
        "status": "needs_input", "reason": "hoop size not stated",
        "cage_params": {"vert_bar_size": {"verbatim": "#8", "authority": "CALLOUT",
                                          "source_ref": "sec A"}},
    }
    item.update(over)
    return item


def test_refusal_is_banked_and_joined_with_completion(tmp_path):
    store = TakeoffCaptureStore(tmp_path)
    assert store.record_refusals("J1", [_refusal()]) == 1
    key = next(e["row_key"] for e in store.events() if e["event"] == "refusal")

    open_pairs = store.export_refusal_pairs()
    assert open_pairs[0]["label"] == "open" and open_pairs[0]["inputs"] is None
    assert open_pairs[0]["extracted"][0]["verbatim"] == "#8"

    store.record_completion("J1", key, {"hoop_size": "#4"}, corrector="DR")
    done = store.export_refusal_pairs()
    assert done[0]["label"] == "completed" and done[0]["inputs"] == {"hoop_size": "#4"}


def test_refusal_key_ignores_reason_text_and_duplicates_collapse(tmp_path):
    store = TakeoffCaptureStore(tmp_path)
    n = store.record_refusals("J1", [_refusal(), _refusal()])   # same cage, re-extracted
    assert n == 1
    store.record_refusals("J1", [_refusal(reason="reworded")])
    keys = {e["row_key"] for e in store.events() if e["event"] == "refusal"}
    assert len(keys) == 1                                        # reason is not identity


def test_refusals_do_not_change_row_training_pairs(tmp_path):
    store = TakeoffCaptureStore(tmp_path)
    store.record_predictions("J1", [_row()])
    store.record_refusals("J1", [_refusal()])
    s = store.stats()
    assert s["refusal"] == 1 and s["labeled_pairs"] == 0
    assert store.export_training_pairs() == []
