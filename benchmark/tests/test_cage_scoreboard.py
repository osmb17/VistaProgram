"""Cage scoreboard (benchmark/cage_scoreboard). Synthetic rows only, invented values."""
from benchmark.cage_scoreboard.score import GoldFamily, ft_in, score_job, totals


def row(size, shape, qty, cut="", est="", reason=""):
    return {"BarSize": size, "BarShape": shape, "Quantity": str(qty), "CutLengthFinal": cut,
            "EstimatedCutLength": est, "NeedsReviewReason": reason}


GOLD = [GoldFamily("verticals", "#5", "long", 10, 120.0),
        GoldFamily("spiral", "#4", "transverse", 1, 3000.0),
        GoldFamily("braces", "#4", "u_bar", 2, 60.0)]


def test_ft_in():
    assert (ft_in("9-7"), ft_in("264-7.75"), ft_in("")) == (115.0, 3175.75, None)


def test_right_ready_and_held():
    L = score_job("J", [row("#5", "straight", 10, cut="10-0"), row("#4", "spiral", 1, est="250-0")], GOLD)
    assert [l["state"] for l in L][:2] == ["RIGHT_READY", "RIGHT_HELD"]


def test_no_barlist_is_all_missing():
    assert {l["state"] for l in score_job("J", [], GOLD)} == {"MISSING"}


def test_closest_qty_wins_and_leftover_release_is_stray():
    rows = [row("#5", "straight", 4, cut="10-0"), row("#5", "straight", 10, cut="10-0")]
    L = score_job("J", rows, GOLD)
    assert L[0]["state"] == "RIGHT_READY" and L[0]["pro_qty"] == "10"
    assert L[-1]["state"] == "STRAY_READY"


def test_released_blank_length_is_wrong():
    L = score_job("J", [row("#5", "straight", 10, cut="??")], GOLD)
    assert L[0]["state"] == "WRONG_READY"


def test_open_row_with_no_size():
    L = score_job("J", [row("", "spiral", "")], GOLD)
    assert L[1]["state"] == "OPEN_HELD"


def test_totals():
    L = score_job("J", [row("#5", "straight", 10, cut="10-0"), row("#4", "u_bar", 2, cut="6-0")], GOLD)
    assert totals(L, piers=1) == {"released_wrong": 1, "right": 1, "wrong_held": 0, "blank": 1,
                                  "questions_per_pier": 1.0}


def test_replay_cached_reports_cache_miss(tmp_path, monkeypatch):
    import os
    from benchmark.cage_scoreboard import replay
    from benchmark.gauntlet import e2e
    seen = {}

    def fake_run_case(case, *, config_name, case_dir, usd_cap, **kw):
        seen.update(key=os.environ.get("ANTHROPIC_API_KEY"), cap=usd_cap, config=config_name)
        return {"error": "authentication_error: invalid x-api-key", "cost": {"usd": 0}}

    monkeypatch.setattr(e2e, "run_case", fake_run_case)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "real-key-must-not-be-used")
    job = {"case": "J", "case_id": "MVP_J", "input": "/nowhere.pdf", "corpus_exclude": ["j"], "piers": 1}
    res = replay.replay_cached(job, tmp_path)
    assert res["status"] == "CACHE_MISS" and res["barlist"] is None
    assert seen == {"key": replay.DUMMY_KEY, "cap": 0.01, "config": "deployed"}
    assert os.environ["ANTHROPIC_API_KEY"] == "real-key-must-not-be-used"   # restored after the call


def test_replay_cached_ok_and_refused(tmp_path, monkeypatch):
    from benchmark.cage_scoreboard import replay
    from benchmark.gauntlet import e2e

    def fake_run_case(case, *, case_dir, **kw):
        if case["case_id"] == "MVP_OK":
            (case_dir / "vista_out").mkdir(parents=True)
            (case_dir / "vista_out" / "barlist.csv").write_text("BarSize\n")
        return {"cost": {"usd": 0}}

    monkeypatch.setattr(e2e, "run_case", fake_run_case)
    ok = replay.replay_cached({"case": "OK", "case_id": "MVP_OK", "input": "x", "corpus_exclude": []}, tmp_path)
    no = replay.replay_cached({"case": "NO", "case_id": "MVP_NO", "input": "x", "corpus_exclude": []}, tmp_path)
    assert ok["status"] == "OK" and ok["barlist"].name == "barlist.csv"
    assert no["status"] == "REFUSED" and no["barlist"] is None
