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


def test_drift_reports_added_and_removed():
    from benchmark.cage_scoreboard.score import drift
    out = drift({"r1": {("#4", "2", "u_bar", "6-0")}}, {"r1": {("#4", "2", "u_bar", "5-11")}})
    assert len(out) == 2 and out[0].startswith("+ r1") and out[1].startswith("- r1")


def _setup(tmp_path, cut):
    import csv, json
    tmp_path.mkdir(parents=True, exist_ok=True)
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps({"gold": {"J": [{"name": "verticals", "size": "#5", "cls": "long", "qty": 10,
                                                "length_in": 120.0, "disputed": False}]},
                                "cached_jobs": [{"case": "J", "case_id": "MVP_J", "input": "x", "corpus_exclude": [], "piers": 1}]}))
    d = tmp_path / "runs" / "t" / "J" / "vista_out"
    d.mkdir(parents=True)
    with (d / "barlist.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, ["BarSize", "BarShape", "Quantity", "CutLengthFinal", "EstimatedCutLength", "NeedsReviewReason"])
        w.writeheader()
        w.writerow({"BarSize": "#5", "BarShape": "straight", "Quantity": "10", "CutLengthFinal": cut,
                    "EstimatedCutLength": "", "NeedsReviewReason": ""})
    return jobs


def test_run_without_baseline_exits_zero(tmp_path, capsys):
    from benchmark.cage_scoreboard.__main__ import main
    jobs = _setup(tmp_path, "10-0")
    assert main(["run", "--jobs", str(jobs), "--label", "t", "--skip-replay"]) == 0
    out = capsys.readouterr().out
    assert "no baseline" in out and "released_wrong=0" in out
    assert (tmp_path / "score_t.csv").stat().st_mode & 0o077 == 0


def test_more_released_wrong_than_baseline_exits_one(tmp_path, capsys):
    from benchmark.cage_scoreboard.__main__ import main
    jobs = _setup(tmp_path, "10-0")
    assert main(["run", "--jobs", str(jobs), "--label", "t", "--skip-replay"]) == 0
    assert main(["save-baseline", "--jobs", str(jobs), "--label", "t"]) == 0
    jobs = _setup(tmp_path / "x", "11-0")                 # same job, now released at the wrong length
    (tmp_path / "x" / "baseline.json").write_text((tmp_path / "baseline.json").read_text())
    assert main(["run", "--jobs", str(jobs), "--label", "t", "--skip-replay"]) == 1
    out = capsys.readouterr().out
    assert "RIGHT_READY -> WRONG_READY" in out and "released_wrong=1" in out


def test_replay_recorded_reads_the_replay_report(tmp_path, monkeypatch):
    import json, subprocess
    from benchmark.cage_scoreboard import replay
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        out = __import__("pathlib").Path(cmd[4])
        out.mkdir(parents=True, exist_ok=True)
        misses = 1 if "MISS" in cmd[4] else 0
        (out / "_replay.json").write_text(json.dumps({"error": None, "misses": ["x"] * misses}))
        if not misses:
            (out / "barlist.csv").write_text("BarSize\n")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(replay.subprocess, "run", fake_run)
    script = tmp_path / "replay_pipeline.py"
    ok = replay.replay_cached({"case": "OK", "recording": "/rec", "input": "x.pdf"}, tmp_path, replay_script=script)
    miss = replay.replay_cached({"case": "MISS", "recording": "/rec", "input": "x.pdf"}, tmp_path, replay_script=script)
    assert ok["status"] == "OK" and ok["barlist"].name == "barlist.csv"
    assert miss["status"] == "CACHE_MISS" and miss["barlist"] is None
    assert calls[0][2:4] == ["/rec", "x.pdf"]


def test_cause_counts():
    from benchmark.cage_scoreboard.score import cause_counts
    lines = [{"job": "J", "fam": "spiral", "state": "WRONG_HELD"},
             {"job": "J", "fam": "braces", "state": "MISSING"},
             {"job": "J", "fam": "verticals", "state": "RIGHT_READY"}]
    causes = [{"case": "J", "fam": "spiral", "cause": "not_seen"}]
    assert cause_counts(lines, causes) == {"not_seen": 1, "unsorted": 1}


def test_explain_lists_only_non_right_lines(tmp_path, capsys):
    from benchmark.cage_scoreboard.__main__ import main
    jobs = _setup(tmp_path, "11-0")
    assert main(["run", "--jobs", str(jobs), "--label", "t", "--skip-replay"]) == 0
    capsys.readouterr()
    assert main(["explain", "--jobs", str(jobs), "--label", "t"]) == 0
    out = capsys.readouterr().out
    assert "J verticals WRONG_READY" in out and "RIGHT" not in out


def test_explain_helpers_read_real_layouts(tmp_path):
    import json
    from benchmark.cage_scoreboard.__main__ import _investigation, _params_reads
    call = tmp_path / "debug" / "calls" / "0001_bar_takeoff_page_1"
    call.mkdir(parents=True)
    (call / "response_normalized.json").write_text(json.dumps({"structures": [{"cage_params": {
        "cage_depth": {"value": "8ft", "verbatim": "8'-0\" PIER"}, "rings": [{"verbatim": "#4 SPIRAL @ 6\""}]}}]}))
    (tmp_path / "cage_investigation.json").write_text(json.dumps([{"findings": [
        {"severity": "conflict", "check": "comment_vs_print", "question": "Which governs?"}]}]))
    reads = _params_reads(tmp_path)
    assert any("cage_depth=8ft" in r and "PIER" in r for r in reads)
    assert any(r.startswith("rings=[1]") for r in reads)
    assert _investigation(tmp_path) == ["conflict comment_vs_print: Which governs?"]


# ── final-review fixes (2026-11-28) ─────────────────────────────────────────

def test_released_garbage_length_is_wrong_even_without_gold_length():
    g = [GoldFamily("ties", "#3", "transverse", 3, None)]
    L = score_job("J", [row("#3", "tie", 3, cut="??")], g)
    assert L[0]["state"] == "WRONG_READY"


def test_stray_lines_have_distinct_keys():
    rows = [row("#8", "straight", 1, cut="1-0"), row("#8", "straight", 2, cut="2-0")]
    L = [l for l in score_job("J", rows, GOLD) if l["state"] == "STRAY_READY"]
    assert len({l["fam"] for l in L}) == 2


def test_unanswered_call_in_cache_path_is_a_miss(tmp_path, monkeypatch):
    from benchmark.cage_scoreboard import replay
    from benchmark.gauntlet import e2e

    def fake_run_case(case, *, case_dir, **kw):      # pipeline swallowed the 401 and still wrote a barlist
        vo = case_dir / "vista_out"
        (vo / "debug" / "calls" / "0001_bar_takeoff_page_1").mkdir(parents=True)
        (vo / "barlist.csv").write_text("BarSize\n")
        return {"cost": {"usd": 0}}

    monkeypatch.setattr(e2e, "run_case", fake_run_case)
    res = replay.replay_cached({"case": "J", "case_id": "MVP_J", "input": "x", "corpus_exclude": []}, tmp_path)
    assert res["status"] == "CACHE_MISS"


def test_replay_clears_its_own_old_output_but_not_foreign_dirs(tmp_path, monkeypatch):
    import pytest
    from benchmark.cage_scoreboard import replay
    from benchmark.gauntlet import e2e
    monkeypatch.setattr(e2e, "run_case", lambda case, *, case_dir, **kw: {"error": "boom"})
    out = tmp_path / "runs" / "t"
    replay.claim_dir(out)
    stale = out / "J" / "vista_out"
    stale.mkdir(parents=True)
    (stale / "barlist.csv").write_text("BarSize\n")             # left over from an earlier run of this label
    res = replay.replay_cached({"case": "J", "case_id": "MVP_J", "input": "x", "corpus_exclude": []}, out)
    assert res["status"] == "ERROR" and not (stale / "barlist.csv").exists()
    foreign = tmp_path / "someone_elses_label"
    foreign.mkdir()
    (foreign / "keep.txt").write_text("x")
    with pytest.raises(replay.ForeignDir):
        replay.claim_dir(foreign)
    assert (foreign / "keep.txt").exists()


def _gauntlet_setup(tmp_path, names_on_disk):
    import json
    jobs = _setup(tmp_path, "10-0")
    d = json.loads(jobs.read_text())
    ga = tmp_path / "ga"
    (ga / "runs" / "t").mkdir(parents=True)
    (ga / "runs.json").write_text(json.dumps([{"name": "m__CASEJ__r1"}, {"name": "m__CASEJ__r2"}]))
    for n in names_on_disk:
        (ga / "runs" / "t" / n).mkdir()
    d["gauntlet"] = {"run_all": str(ga / "run_all.py"), "case_of_run": {"CASEJ": "J"}, "piers": {"J": 1}}
    jobs.write_text(json.dumps(d))
    return jobs


def test_missing_gauntlet_run_is_incomplete(tmp_path, capsys):
    from benchmark.cage_scoreboard.__main__ import main
    jobs = _gauntlet_setup(tmp_path, ["m__CASEJ__r1"])
    assert main(["run", "--jobs", str(jobs), "--label", "t", "--skip-replay"]) == 2
    assert "m__CASEJ__r2" in capsys.readouterr().out


def test_incomplete_run_cannot_become_baseline(tmp_path, capsys):
    from benchmark.cage_scoreboard.__main__ import main
    jobs = _gauntlet_setup(tmp_path, ["m__CASEJ__r1"])
    main(["run", "--jobs", str(jobs), "--label", "t", "--skip-replay"])
    assert main(["save-baseline", "--jobs", str(jobs), "--label", "t"]) == 2
    assert not (tmp_path / "baseline.json").exists()


def test_swapping_a_right_release_for_a_wrong_one_fails(tmp_path, capsys):
    import json
    from benchmark.cage_scoreboard.__main__ import main
    jobs = _setup(tmp_path, "10-0")
    assert main(["run", "--jobs", str(jobs), "--label", "t", "--skip-replay"]) == 0
    s = json.loads((tmp_path / "summary_t.json").read_text())
    k = next(iter(s["states"]))
    s["states"][k] = "WRONG_READY"                    # baseline already had one released wrong...
    s["totals"]["jobs"]["released_wrong"] = 1
    s["states"]["jobs|J|braces"] = "RIGHT_READY"       # ...and a right release that now turns wrong
    (tmp_path / "baseline.json").write_text(json.dumps(s))
    d = json.loads(jobs.read_text())
    d["gold"]["J"].append({"name": "braces", "size": "#4", "cls": "u_bar", "qty": 2, "length_in": 60.0, "disputed": False})
    jobs.write_text(json.dumps(d))
    import csv
    bl = tmp_path / "runs" / "t" / "J" / "vista_out" / "barlist.csv"
    rows = list(csv.DictReader(bl.open()))
    rows.append({**rows[0], "BarSize": "#4", "BarShape": "u_bar", "Quantity": "2", "CutLengthFinal": "6-0"})
    with bl.open("w", newline="") as fh:
        w = csv.DictWriter(fh, list(rows[0])); w.writeheader(); w.writerows(rows)
    assert main(["run", "--jobs", str(jobs), "--label", "t", "--skip-replay"]) == 1
    assert "newly released wrong" in capsys.readouterr().out
