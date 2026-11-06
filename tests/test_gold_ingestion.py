"""Gauntlet gold ingestion + validation, on SYNTHETIC fixtures only.

The real UCSB / Xerox drawings and estimator barlists are not available to this
environment (see benchmark/gauntlet/GOLD_HANDOFF.md). Everything here uses
invented numbers; the one thing checked against reality is that the validator
accepts the four real gold files already in the repo, which is what proves the
schema describes `score.py` rather than something made up.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from benchmark.gauntlet import ingest_gold
from benchmark.gauntlet.gold_schema import DIMENSIONS, summarize, validate_gold

GOLD_DIR = Path(__file__).resolve().parent.parent / "benchmark" / "gauntlet" / "gold"
WS = Path(__file__).parent / "fixtures" / "gold_worksheet_synthetic"


# ── the schema must describe the real scorer, not an invention ────────────────

@pytest.mark.parametrize("path", sorted(GOLD_DIR.glob("*.json")), ids=lambda p: p.stem)
def test_every_committed_gold_file_validates(path):
    ok, problems = validate_gold(json.loads(path.read_text()))
    assert ok, problems


def test_shape_and_length_vocabulary_comes_from_the_scorer():
    from benchmark.gauntlet.gold_schema import _canon_shapes, _len_ok, _shape_ok
    from benchmark.gauntlet.score import _SHAPE
    assert set(_canon_shapes()) == set(_SHAPE.values())
    assert _shape_ok("Str") and _shape_ok("Rng") and _shape_ok("Standee")
    # a token the scorer cannot canonicalize could never pair, so it is refused
    assert not _shape_ok("T13") and not _shape_ok("banana")
    assert _len_ok("9-0 1/2") and _len_ok("2-8¼") and _len_ok(None)
    assert not _len_ok("about four feet")


# ── worksheet -> gold ─────────────────────────────────────────────────────────

def _build(paired=True):
    return ingest_gold.build(ingest_gold.read_worksheet(WS / "synthetic.csv"), paired)


def test_synthetic_worksheet_builds_valid_paired_gold():
    gold, problems = _build()
    assert problems == []
    assert gold["case_id"] == "GX_synthetic_pier" and len(gold["families"]) == 3
    ok, vp = validate_gold(gold, case_id="GX_synthetic_pier", require_provenance=True)
    assert ok, vp


def test_page_level_provenance_survives_ingestion():
    gold, _ = _build()
    f1, f3 = gold["families"][0], gold["families"][2]
    assert f1["provenance"] == {"drawing_page": 1, "barlist_page": 1,
                                "drawing_ref": "synthetic section", "barlist_row": "line 1"}
    assert f3["provenance"]["barlist_page"] == 2
    assert summarize(gold)["drawing_pages"] == [1] and summarize(gold)["barlist_pages"] == [1, 2]


def test_estimator_allowance_is_kept_out_of_the_primary_score():
    gold, _ = _build()
    allow = gold["families"][2]
    assert allow["origin"] == "ESTIMATOR_ALLOWANCE"
    assert allow["row_scoring"] == "NOT_ON_INPUT"        # score.py excludes it
    assert allow["scoring"]["qty"] != "SCORABLE"
    assert allow["allowance"] == {"bars": 2, "why":
                                  "estimator adds 2 rack bars per cage by shop practice"}
    # the drawing families are unaffected
    assert all(f["row_scoring"] == "SCORABLE" for f in gold["families"][:2])
    s = summarize(gold)
    assert s["drawing_bar_count"] == 15 and s["estimator_allowance_bars"] == 2
    assert s["by_origin"] == {"DRAWING": 2, "ESTIMATOR_ALLOWANCE": 1}


def test_scorable_only_marks_what_the_drawing_establishes():
    gold, _ = _build()
    f1, f2 = gold["families"][0], gold["families"][1]
    assert f1["scoring"]["length"] == "SCORABLE" and f1["scoring"]["spacing"] == "NOT_ON_INPUT"
    # on the sheet but not named scorable -> reported, never scored
    assert f2["scoring"]["length"] == "OBSERVED_ONLY"
    assert set(f1["scoring"]) == set(DIMENSIONS)


# ── it refuses rather than inventing ─────────────────────────────────────────

def _row(**kw):
    base = {"family_id": "F01", "label": "x", "size": "#5", "qty": "4", "shape": "Str",
            "evidence": "e", "origin": "DRAWING", "scorable": "family size qty",
            "drawing_page": "1", "barlist_page": "1"}
    return {**base, **kw}


def _probs(**kw):
    out: list = []
    ingest_gold.family_from_row(_row(**kw), 0, out)
    return " ".join(out)


@pytest.mark.parametrize("kw, expect", [
    ({"qty": ""}, "required column 'qty' is empty"),
    ({"evidence": ""}, "required column 'evidence' is empty"),
    ({"drawing_page": ""}, "required column 'drawing_page' is empty"),
    ({"qty": "a few"}, "not a number"),
    ({"origin": "GUESSED"}, "is not one of"),
    ({"scorable": "family size tonnage"}, "unknown dimension"),
    ({"scorable": "family size length"}, "scorable lists 'length' but the worksheet has no length"),
    ({"legs": "1-0"}, "is not LETTER=value"),
    ({"allowance_bars": "2"}, "allowance_bars/allowance_why are set but origin is DRAWING"),
])
def test_worksheet_problems_are_named_never_filled_in(kw, expect):
    assert expect in _probs(**kw)


def test_an_allowance_row_cannot_claim_a_scorable_quantity():
    assert "cannot have a SCORABLE qty" in _probs(
        origin="ESTIMATOR_ALLOWANCE", scorable="family size qty",
        allowance_bars="2", allowance_why="shop practice")


def test_an_allowance_row_must_say_how_many_and_why():
    assert "requires allowance_bars and allowance_why" in _probs(origin="ESTIMATOR_ALLOWANCE")


def test_missing_worksheet_meta_is_rejected():
    _, problems = ingest_gold.build({"families": [_row()]}, False)
    joined = " ".join(problems)
    for k in ("case_id", "quality", "source"):
        assert f"{k!r} is required" in joined


def test_paired_mode_demands_page_provenance():
    gold, _ = _build()
    for f in gold["families"]:
        f.pop("provenance", None)
    ok, problems = validate_gold(gold, require_provenance=True)
    assert not ok and any("provenance.drawing_page is required" in p for p in problems)
    # and is silent about it when the case is not declared paired
    assert validate_gold(gold, require_provenance=False)[0]


def test_gold_claiming_a_value_it_does_not_have_is_rejected():
    gold, _ = _build()
    gold["families"][0]["length"] = None                 # still marked SCORABLE
    ok, problems = validate_gold(gold)
    assert not ok and any("SCORABLE but the gold has no length value" in p for p in problems)


# ── CLI ───────────────────────────────────────────────────────────────────────

def test_cli_build_then_validate_round_trip(tmp_path, capsys):
    out = tmp_path / "GX_synthetic_pier.private.json"
    assert ingest_gold.main(["build", str(WS / "synthetic.csv"), "-o", str(out), "--paired"]) == 0
    assert ingest_gold.main(["validate", str(out), "--case-id", "GX_synthetic_pier", "--paired"]) == 0
    printed = capsys.readouterr().out
    # the summary is counts and page numbers only - no drawing content
    assert "estimator_allowance_bars" in printed
    assert "VERTICAL REBAR" not in printed


def test_cli_build_rejects_and_writes_nothing(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("family_id,label,size,qty,shape,evidence,origin,scorable,drawing_page,barlist_page\n"
                   "F01,x,#5,,Str,e,DRAWING,family size,1,1\n")
    out = tmp_path / "out.json"
    assert ingest_gold.main(["build", str(bad), "-o", str(out)]) == 1
    assert not out.exists()


def test_cli_template_is_itself_ingestible(tmp_path, capsys):
    assert ingest_gold.main(["template"]) == 0
    tpl = json.loads(capsys.readouterr().out)
    gold, problems = ingest_gold.build(tpl, paired=True)
    assert problems == [], problems
    assert validate_gold(gold, require_provenance=True)[0]
