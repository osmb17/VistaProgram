# Cage Scoreboard and Cause Sort Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One $0 command that replays every recorded cage read through the current code and prints five numbers against the estimator's barlists, plus a cause column for every wrong or missing value.

**Architecture:** Generic scorer and command in git (`benchmark/cage_scoreboard/`), tested on synthetic rows. All job data (PDF paths, the estimator's values, recordings, outputs, causes) stays in a private folder passed in by path. Replay reuses the existing $0 paths: `benchmark.gauntlet.e2e.run_case` with a dummy key (13 MVP jobs) and the private gauntlet `run_all.py` (recorded pilot runs).

**Tech Stack:** Python 3.11, stdlib csv/json/argparse, PyMuPDF (`fitz`) for page text counts, pytest.

**Spec:** `docs/superpowers/specs/2026-11-28-cage-reader-reliability-design.md` (Step 0 and Step 1).

**Scope:** This plan covers Steps 0-1 only. Steps 2-4 (enforced schema, tiles, checks + quoted retry) get their own plans after the cause sort, because the sort decides their order.

## Global Constraints

- $0 only. No model calls. Replays use the dummy key `sk-ant-dummy-no-spend` and `usd_cap=0.01`; a cache miss is reported, never paid.
- Nothing confidential in git: no PDF paths, job names, the estimator values, bar tables or run output. Git gets code and synthetic fixtures only.
- Private files are written mode 0600, private dirs 0700.
- Never read or register anything under `_private_benchmark/blind_cages_2026-11-12/` or `~/BlindBenchVault`. Never use the holdout or excluded jobs listed in the private notes.
- Do not change `barlist.csv` columns, output filenames or `src/` behaviour. This plan touches `benchmark/` and `tests` only.
- Python: `/Users/osmb/VistaSteel/VistaProgram/.venv/bin/python` (has fitz).
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Local commits only; push needs owner OK.

## Review Focus

1. A job whose replay misses the cache: expected a `CACHE_MISS` line for that job, totals marked incomplete, exit code 2, no spend. Test in Task 2.
2. A run that produced no `barlist.csv` (engine refused): expected every the estimator family scored `MISSING`, not a crash. Test in Task 1.
3. Two rows of the same size and class (e.g. two #4 transverse rows): expected each the estimator family takes the closest-quantity row once, and the leftover released row counts as `STRAY_READY`. Test in Task 1.
4. A released row with a blank or unparseable length: expected `WRONG_READY`, never `RIGHT_READY`. Test in Task 1.
5. No baseline saved yet: expected totals printed, "no baseline" line, exit code 0. Test in Task 3.

---

## File Structure

In git (worktree `worktrees/pro/VistaProgram-cage-reader`):
- Create `benchmark/cage_scoreboard/__init__.py` (empty)
- Create `benchmark/cage_scoreboard/score.py`: matching and totals. Pure functions, no I/O beyond reading a CSV.
- Create `benchmark/cage_scoreboard/replay.py`: $0 replay of cached jobs and gauntlet runs.
- Create `benchmark/cage_scoreboard/__main__.py`: the command.
- Create `benchmark/tests/test_cage_scoreboard.py`: synthetic tests.

Private (`/Users/osmb/VistaSteel/_private_benchmark/cage_scoreboard/`, not in git):
- `export_jobs.py`: one-time export of gold and job list from the existing private scripts.
- `jobs.json`: job list and the estimator values.
- `runs/<label>/`, `score_<label>.csv`, `baseline.json`, `causes.csv`, `CAUSE_SORT.md`.

---

### Task 1: Scorer

**Files:**
- Create: `benchmark/cage_scoreboard/__init__.py`, `benchmark/cage_scoreboard/score.py`
- Test: `benchmark/tests/test_cage_scoreboard.py`

**Interfaces:**
- Produces:
  - `GoldFamily` (frozen dataclass): `name: str, size: str, cls: str, qty: int, length_in: Optional[float], disputed: bool = False`
  - `shape_class(shape: str) -> str` returning `"long" | "transverse" | "u_bar" | "other"`. Same rule as `_shape_class` in the private `audit_lib.py` and `cls_of` in `build_all.py` (read both; copy the rule, not the data).
  - `ft_in(s: str) -> Optional[float]`: `"9-7"` -> 115.0, `"270-2"` -> 3242.0, `"264-7.75"` -> 3175.75, blank/garbage -> None.
  - `score_job(job: str, rows: list[dict], gold: list[GoldFamily]) -> list[dict]`; each line has keys `job, fam, state, pro_qty, pro_len, gold_qty, gold_len, restrict, disputed`.
  - `totals(lines: list[dict], piers: int) -> dict` with keys `released_wrong, right, wrong_held, blank, questions_per_pier`.
  - `STATES = ("RIGHT_READY","RIGHT_HELD","WRONG_READY","WRONG_HELD","OPEN_HELD","MISSING","STRAY_READY")`

Matching rule (pinned, from `build_all.py`):
- Candidates for a family: unused rows with the same `BarSize` and `shape_class(BarShape) == fam.cls`.
- None, but an unused row with blank size and the same class: `OPEN_HELD`.
- None at all: `MISSING`.
- Else take the candidate with quantity closest to `fam.qty`. `qty_ok = int(float(Quantity)) == fam.qty`. Length = `CutLengthFinal` or else `EstimatedCutLength`. `len_ok = None` if `fam.length_in is None`, else `abs(ft_in(length) - fam.length_in) <= 0.5` (None length -> False). Right = `qty_ok and len_ok is not False`. Ready = `CutLengthFinal` not blank.
- After all families: every unused row with a non-blank `CutLengthFinal` is `STRAY_READY`.
- `restrict`: the `NeedsReviewReason` tokens, joined by `,`.

Totals (pinned):
- `released_wrong` = WRONG_READY + STRAY_READY
- `right` = RIGHT_READY + RIGHT_HELD
- `wrong_held` = WRONG_HELD
- `blank` = OPEN_HELD + MISSING
- `questions_per_pier` = (lines not ending in `_READY`) / piers, rounded to 2 places; 0 when piers is 0.

- [ ] **Step 1: Write the failing tests** (synthetic rows, invented values)

```python
from benchmark.cage_scoreboard.score import GoldFamily, score_job, totals, ft_in

def row(size, shape, qty, cut="", est="", reason=""):
    return {"BarSize": size, "BarShape": shape, "Quantity": str(qty), "CutLengthFinal": cut,
            "EstimatedCutLength": est, "NeedsReviewReason": reason}

GOLD = [GoldFamily("verticals", "#5", "long", 10, 120.0),
        GoldFamily("spiral", "#4", "transverse", 1, 3000.0),
        GoldFamily("braces", "#4", "u_bar", 2, 60.0)]

def test_ft_in(): assert (ft_in("9-7"), ft_in("264-7.75"), ft_in("")) == (115.0, 3175.75, None)

def test_right_ready_and_held():
    L = score_job("J", [row("#5","straight",10,cut="10-0"), row("#4","spiral",1,est="250-0")], GOLD)
    assert [l["state"] for l in L][:2] == ["RIGHT_READY", "RIGHT_HELD"]

def test_no_barlist_is_all_missing():
    assert {l["state"] for l in score_job("J", [], GOLD)} == {"MISSING"}

def test_closest_qty_wins_and_leftover_release_is_stray():
    rows = [row("#5","straight",4,cut="10-0"), row("#5","straight",10,cut="10-0")]
    L = score_job("J", rows, GOLD)
    assert L[0]["state"] == "RIGHT_READY" and L[-1]["state"] == "STRAY_READY"

def test_released_blank_length_is_wrong():
    L = score_job("J", [row("#5","straight",10,cut="??")], GOLD)
    assert L[0]["state"] == "WRONG_READY"

def test_open_row_with_no_size():
    L = score_job("J", [row("","spiral","")], GOLD)
    assert L[1]["state"] == "OPEN_HELD"

def test_totals():
    L = score_job("J", [row("#5","straight",10,cut="10-0"), row("#4","u_bar",2,cut="6-0")], GOLD)
    assert totals(L, piers=1) == {"released_wrong": 1, "right": 1, "wrong_held": 0, "blank": 1, "questions_per_pier": 1.0}
```

(The implementer checks `shape_class` maps `"straight"` to long, `"spiral"` to transverse and `"u_bar"` to u_bar; adjust the test shapes to the copied rule if the names differ.)

- [ ] **Step 2: Run to see it fail**
Run: `/Users/osmb/VistaSteel/VistaProgram/.venv/bin/python -m pytest benchmark/tests/test_cage_scoreboard.py -v`
Expected: FAIL, `ModuleNotFoundError: benchmark.cage_scoreboard`

- [ ] **Step 3: Implement `score.py`** with the interfaces and rules above.

- [ ] **Step 4: Run to see it pass**
Same command. Expected: 7 passed.

- [ ] **Step 5: Commit**
```bash
git add benchmark/cage_scoreboard/__init__.py benchmark/cage_scoreboard/score.py benchmark/tests/test_cage_scoreboard.py
git commit -m "benchmark: cage scoreboard scorer (synthetic tests)"
```

### Task 2: Private job list and $0 replay

**Files:**
- Create (private): `_private_benchmark/cage_scoreboard/export_jobs.py`, `jobs.json`
- Create: `benchmark/cage_scoreboard/replay.py`
- Test: `benchmark/tests/test_cage_scoreboard.py` (add)

**Interfaces:**
- Consumes: `GoldFamily` from Task 1.
- Produces:
  - `jobs.json` shape (private):
    ```json
    {"gold": {"<case>": [{"name","size","cls","qty","length_in","disputed"}]},
     "cached_jobs": [{"case": "<case>", "case_id": "MVP_<case>", "input": "<pdf>", "corpus_exclude": ["<case lower>"], "piers": 1}],
     "gauntlet": {"run_all": "<path to run_all.py>", "case_of_run": {"<run-name substring>": "<case>"}, "piers": {"<case>": 1}}}
    ```
  - `load_jobs(path: Path) -> dict` returning the JSON with `gold` values as `list[GoldFamily]`.
  - `replay_cached(job: dict, out_dir: Path) -> dict` returning `{"case", "barlist": Path | None, "status": "OK" | "CACHE_MISS" | "REFUSED"}`. Calls `e2e.run_case(job_subset, config_name="deployed", case_dir=out_dir/case, usd_cap=0.01)` with `ANTHROPIC_API_KEY=sk-ant-dummy-no-spend`, exactly as private `rerun_cached.py` does. Status `CACHE_MISS` when `run_case` returns an error mentioning auth/API or a cost > 0; `REFUSED` when it ran but wrote no `barlist.csv`.
  - `replay_gauntlet(cfg: dict, label: str, worktree: Path) -> list[dict]`: runs `python <run_all> <label>` with `cwd=worktree`, then returns one `{"run", "case", "barlist"}` per run dir under the run_all folder's `runs/<label>/`, case from `case_of_run`.

- [ ] **Step 1: Write `export_jobs.py`** (private, run once). Imports the private `build_all.py` JOBS/GOLD2 and `audit_lib.GOLD`, writes `jobs.json` (0600). Gold for the three gauntlet cases comes from `audit_lib.GOLD`; the other 10 from `build_all.py`. Where a settled owner rule differs from the estimator's sheet (spiral finishing turns, hook tails, brace legs), keep the estimator's value and set `disputed: true`.
- [ ] **Step 2: Run it and check counts**
Run: `cd /Users/osmb/VistaSteel/_private_benchmark/cage_scoreboard && /Users/osmb/VistaSteel/VistaProgram/.venv/bin/python export_jobs.py && python3 -c "import json;d=json.load(open('jobs.json'));print(len(d['gold']),len(d['cached_jobs']))"`
Expected: 13 gold cases, 10 cached jobs (the other 3 replay through the gauntlet).
- [ ] **Step 3: Write the failing test** `test_replay_cached_reports_cache_miss`: monkeypatch `benchmark.gauntlet.e2e.run_case` to return `{"error": "authentication_error", "cost": {"usd": 0}}`; assert status `CACHE_MISS` and that `os.environ["ANTHROPIC_API_KEY"]` was the dummy during the call.
- [ ] **Step 4: Run to see it fail**, then **implement `replay.py`**, then **run to see it pass**.
Run: `.../python -m pytest benchmark/tests/test_cage_scoreboard.py -v` -> all pass.
- [ ] **Step 5: Commit** (`replay.py` and the test only; nothing from the private folder)
```bash
git add benchmark/cage_scoreboard/replay.py benchmark/tests/test_cage_scoreboard.py
git commit -m "benchmark: cage scoreboard \$0 replay"
```

### Task 3: The command, baseline and drift

**Files:**
- Create: `benchmark/cage_scoreboard/__main__.py`
- Test: `benchmark/tests/test_cage_scoreboard.py` (add)

**Interfaces:**
- Consumes: Task 1 `score_job`, `totals`; Task 2 `load_jobs`, `replay_cached`, `replay_gauntlet`.
- Produces:
  - `python -m benchmark.cage_scoreboard run --jobs PATH --label LABEL [--skip-replay]`
    - Replays (unless `--skip-replay`), scores every job and every gauntlet run, writes `score_<label>.csv` next to `jobs.json` (0600).
    - Prints one line per job: `case state-counts`, then the five totals for the 13 jobs, then the five totals for the gauntlet runs, then any `CACHE_MISS` jobs.
    - If `baseline.json` exists: prints only what moved (per case and family: old state -> new state), and drift of cut-ready rows per gauntlet run (added / removed / changed `(BarSize, Quantity, BarShape, CutLengthFinal)`).
    - Exit 1 if `released_wrong` (either set) is above the baseline. Exit 2 on any CACHE_MISS. Else 0.
  - `python -m benchmark.cage_scoreboard save-baseline --jobs PATH --label LABEL`: copies that label's totals, states and cut-ready sets to `baseline.json` (0600).
  - `drift(cur: dict[str, set[tuple]], base: dict[str, set[tuple]]) -> list[str]` in `score.py`.

- [ ] **Step 1: Write the failing tests**
  - `test_drift_reports_added_and_removed`: `drift({"r1": {("#4","2","u_bar","6-0")}}, {"r1": {("#4","2","u_bar","5-11")}})` returns two lines, one `+` and one `-`, both naming `r1`.
  - `test_run_without_baseline_exits_zero`: build a tmp `jobs.json` with one synthetic job and a tmp run dir holding a synthetic `barlist.csv`; call `main(["run","--jobs",p,"--label","t","--skip-replay"])`; assert return 0 and `"no baseline"` in captured output.
  - `test_more_released_wrong_than_baseline_exits_one`: same setup with a saved baseline of `released_wrong: 0` and a synthetic `WRONG_READY` row; assert return 1.
- [ ] **Step 2: Run to see them fail**, **implement**, **run to see them pass**.
- [ ] **Step 3: Real $0 run and time it**
Run (from the worktree): `time /Users/osmb/VistaSteel/VistaProgram/.venv/bin/python -m benchmark.cage_scoreboard run --jobs /Users/osmb/VistaSteel/_private_benchmark/cage_scoreboard/jobs.json --label main_b400f8a`
Expected: no CACHE_MISS, `released_wrong` 0 on the 13 jobs (the 2026-11-15 board had 0 released wrong after fixes), under 5 minutes. If a job misses the cache, list it; do not pay to fill it.
- [ ] **Step 4: Save the baseline**
Run: `... save-baseline --jobs .../jobs.json --label main_b400f8a`
- [ ] **Step 5: Full test suites still pass**
Run: `.../python -m pytest tests -q` then `.../python -m pytest benchmark/tests -q` (separately; one process gives order-dependent failures).
Expected: same pass counts as main.
- [ ] **Step 6: Commit**
```bash
git add benchmark/cage_scoreboard/__main__.py benchmark/cage_scoreboard/score.py benchmark/tests/test_cage_scoreboard.py
git commit -m "benchmark: cage scoreboard command, baseline and drift"
```

### Task 4: Cause sort

**Files:**
- Modify: `benchmark/cage_scoreboard/__main__.py` (add `explain`), `score.py` (add `cause_counts`)
- Create (private): `causes.csv`, `CAUSE_SORT.md`
- Test: `benchmark/tests/test_cage_scoreboard.py` (add)

**Interfaces:**
- Produces:
  - `python -m benchmark.cage_scoreboard explain --jobs PATH --label LABEL`: for every line not `RIGHT_*`, prints the job, family, state, the row's `NeedsReviewReason`, the matching entries from the run's `vista_out/cage_investigation.json` and `engine_review.json`, the cage params read (the `params:` call under `vista_out/debug/calls/`: the field's value and verbatim), and the page's text-layer character count via `fitz` (under 200 = scanned). Output goes to the terminal only.
  - `causes.csv` (private) columns: `case, fam, state, cause, note`. `cause` in `not_seen | wrong_meaning | not_on_drawing | pipeline`, plus `pipeline_multipass: yes|no` for pipeline rows.
  - `cause_counts(lines: list[dict], causes: list[dict]) -> dict[str, int]`; lines with no cause count as `unsorted`.
  - `run` prints cause counts when `causes.csv` exists.
- [ ] **Step 1: Failing test** `test_cause_counts`: two lines, one cause row `not_seen`; expect `{"not_seen": 1, "unsorted": 1}`.
- [ ] **Step 2: Implement `cause_counts` and `explain`; test passes.**
- [ ] **Step 3: Sort by hand.** Run `explain` on `main_b400f8a`, fill `causes.csv` one line per non-right value. Rule of thumb:
  - value printed, read empty or garbage -> `not_seen`
  - printed and read, used for the wrong thing -> `wrong_meaning`
  - the estimator used a shop rule or knowledge -> `not_on_drawing`
  - read right, lost later (wrapper, merge, duplicate) -> `pipeline`; `pipeline_multipass: yes` when two passes read the same cage.
  - Also note per job: scanned or vector.
- [ ] **Step 4: Write `CAUSE_SORT.md`** (private): counts per cause, scanned vs vector, and the gate. Gate from the spec: if `pipeline` with `pipeline_multipass: yes` is the largest cause and at least a third of all misses, stop and bring the single-reader approach back to the owner. Else, order Steps 2-4 by count (`pipeline` wrapper -> Step 2 first, `not_seen` -> Step 3, `wrong_meaning` -> Step 4 checks).
- [ ] **Step 5: Commit** (code and test only)
```bash
git add benchmark/cage_scoreboard/__main__.py benchmark/cage_scoreboard/score.py benchmark/tests/test_cage_scoreboard.py
git commit -m "benchmark: cage scoreboard explain and cause counts"
```
- [ ] **Step 6: Report to the owner** in chat: counts only (no job values), the gate result, and the proposed order for the Step 2-4 plans.
