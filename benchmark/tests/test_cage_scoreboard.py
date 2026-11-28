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
