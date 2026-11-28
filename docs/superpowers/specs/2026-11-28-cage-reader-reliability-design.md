# Circular cage reader: reliability design (2026-11-28)

Status: proposed, waiting on owner approval. Nothing built.

## Why

- PRO can't reliably read circular cage drawings (drilled piers, round columns). The engine math is fine.
- We've been stuck on this for about six months.
- Reference: Protagona's public case study (drilled piers, no code published). Their six ideas: tiling, ask instead of guess, validation loop, one agent, code by section, cross-reference sources.

## Goal

- Zero wrong values on cage reads first. Blanks and questions are OK.
- Then fewer questions.
- the estimator reviews and releases with the existing Release button. No retyping.

## Non-goals

- Rectangular cages, Classic, Front Desk.
- Reading the geotech report (later, if the sort shows we need it).
- Code requirements text (ACI/CRSI) as model input. Checks stay in code.

## Anti-goals (a failure even if it "works")

- A retry that makes the model invent a value that passes the check.
- Any new path that releases a cut without the existing holds.
- Any read that beats the existing guards: read-twice, extent referent, segment-with-datums, shop rules, Release button.

## Constraints

- No paid model calls without owner OK and a cost cap per run.
- Never use the blind holdouts or their gold. Use only the private job set (13 MVP jobs, 43 recorded replays).
- Nothing confidential in git, PR text or logs. Synthetic test fixtures only.
- Draft PRs only. No merge or deploy without owner OK.
- Fly invoice blocks deploys today.

## What we have today (main b400f8a)

- Sheet split: `region_splitter.py`. White-space gutters, then a 1200 px whole-sheet picture asks the model for boxes. No overlap, no context picture sent with a crop.
- Image size: `llm_claude.model_view_size` shrinks every image to 2560 px long edge. A full 36x24 sheet reaches the model at about 70 DPI. A single detail crop arrives near full detail.
- Schema: `archetype_schemas.DRILLED_SHAFT_CAGE`. Values carry verbatim text, view and authority. The schema is pasted into the prompt text, not enforced by the API. That's why 9 of 19 recorded reads came back wrapped in the schema (#46).
- Several passes read one cage: region pass, whole-page recovery, remediation, per-structure crop, `prefetch_cage_params`. `page_cage_pass` combines views per page. `cage_read_twice` guards duplicates.
- Missing data: holds plus questions (withholding tokens, clearance approvals, Release button).
- Checks: `cage_investigator.investigate_solved` (lengths, section vs cover, rings vs zones, verticals vs ties, hooks, shop defaults, duplicates). It makes no model calls by design.
- Quote check: `text_oracle.py` already verifies that claimed tokens exist in the PDF text layer. Vector pages only.

## Approaches

1. Sort first, then add to the current reader. PICKED.
   - Pros: keeps every guard. Small diffs. Step 1 and the checks test for $0 on recordings.
   - Cons: keeps several passes per cage.
2. New single cage reader behind a switch.
   - Pros: closest to Protagona's "one agent". Simplest to explain.
   - Cons: biggest build. Every guard has to be proven again on all 43 runs. Paid runs from day one. Guards were each added after a real wrong cut.
3. Tiling only.
   - Dropped. Our records say most misses aren't small text.

Why 1: our recorded wrong lines traced to shop rules, to which number the reader picked, and to the schema wrapper. Not to resolution. Approach 2 stays open: if the sort shows the multiple passes cause the misses, we build it next.

## Design

### Step 1: cause sort ($0)

- Input: the 13 MVP jobs and the 43 recorded replays (private folders only).
- For every cage value that is wrong or missing vs the estimator's barlist, one cause:
  - `not_seen`: the value is printed, the read has nothing or garbage.
  - `wrong_meaning`: the value is printed and read, but used for the wrong thing (embed vs pier length, total vs per pier).
  - `not_on_drawing`: the estimator used a shop rule or knowledge.
  - `pipeline`: read right, lost or broken later (wrapper, merge, duplicate).
- Output: one private table plus a short summary. Counts only go in chat.
- Also count scanned vs vector jobs, since the quoted retry only helps on vector pages.
- Decision gate: the order of steps 2-4 follows the counts. If `pipeline` misses caused by several passes reading one cage are the largest cause and at least a third of all misses, we stop and bring approach 2 back to the owner. (My call on the threshold.)

### Step 2: enforced schema

- The cage read uses tool use with `DRILLED_SHAFT_CAGE` as the input schema, so the model can only fill fields.
- Add fields:
  - `quantity` and `quantity_is_total` (per pier vs total), each with verbatim and source.
  - transverse zones as a list: `from`, `to`, `pitch`, each with verbatim.
- Nulls allowed everywhere. Required means "must answer, null OK", not "must give a number".
- Same prompt rules as today: only printed values, cite the source, report conflicts.
- Tool use lives only in the cage read path (a new call next to the existing client), not in the shared client, so non-cage reads can't regress. (My call.)
- Keeps `defer_cage_reads` and `page_cage_pass` unchanged downstream.

### Step 3: tiles plus context picture

- Only for the cage read on the cage's region, not the whole pipeline.
- Render at 300 DPI. If the region's long edge is over 2560 px, cut overlapping tiles (about 1600 px, 200 px overlap).
- Always add one small picture of the full sheet so the model knows where the tile sits.
- Each value's source names the tile, so the retry can go back to it.
- Tile boxes map back to page coordinates (same as `translate_bar_bboxes`).

### Step 4: new checks plus quoted retry

New checks in `cage_investigator`:
- Verticals fit around the cage at minimum clear spacing.
- Cage diameter = pier diameter - 2 x cover (already partly in `_check_section`; extend, don't duplicate).
- Pitch zones cover the full cage height with no gaps or overlaps.
- Per-pier vs total: a quantity marked total is never used as per-pier.

Retry rule (owner decision 2026-11-28, "change with quote"):
- Runs only when a check fails, only for the values that failed. At most 2 tries.
- The model gets a closer tile of the view the value came from, plus the failed check in plain words.
- A changed value is accepted only with a quote of the printed text.
- Vector page: the quote must (a) contain the new value itself, (b) exist in the PDF text, and (c) sit inside the tile or view the value came from, using PDF word boxes. `text_oracle` only checks (b) for the whole page, so this is a new function next to it, not a reuse. (My call: a whole-page match would let the model quote a number from another view or pier.) If any part fails, the change is thrown out and the value goes blank plus a question.
- Scanned page: a changed value is held for review (cannot check the quote).
- No quote, still failing after 2 tries, or two quotes that disagree: blank plus a question.
- A retry never releases a cut by itself. Every existing hold still applies.
- The original read and every retry stay in the evidence, so the estimator sees what changed and why.

### Step 0: one scoreboard command (build first, before step 1)

Goal: know in minutes, for $0, whether a change helped. Today each check is a one-off script per session.

- One command, run from any worktree: replays every recorded cage read through the current code and scores it against the estimator's barlist.
- Prints one line per run, then a total. Five numbers:
  - `released_wrong`: cut-ready rows that don't match the estimator. Must stay 0. Any rise fails the run.
  - `right`: fields that match the estimator.
  - `wrong_held`: wrong but withheld (safe, but a miss).
  - `blank`: no value, became a question.
  - `questions`: questions per pier.
- Compares against a saved baseline and prints only what moved, field by field.
- Time target: under 5 minutes, no network, no model calls.
- Lives in the private gauntlet folder (job data). Only the scorer code and a synthetic test go in git.
- Step 1's cause sort is the same scorer with a cause column filled in by hand once.
- Paid runs, when approved, write recordings the same command can replay later for $0.
- Limit: recordings only replay when the model request is unchanged. Steps 2 and 3 change the request, so the first read of each job after them is a paid run. Step 4's checks replay for $0. The retry call is new, so it's tested for $0 with a fake model that returns scripted answers (good quote, bad quote, quote from another view, no quote). Paid runs then record real retries for later replay. (My call.)
- Start from the existing `scoreboard.py` / `ALL_scoreboard.csv` in `_private_benchmark/cage_mvp_2026-11-15/` (13 jobs scored against the estimator). The 43 gauntlet replays have no the estimator score yet; they measure drift only (did a cut-ready row appear, vanish or change vs the saved baseline), not correctness. Correctness, and the zero-wrong claim, come from the 13 scored jobs. Matching rule: reuse `scoreboard.py`'s (per mark: size, qty, length, shape). (My call.)

Why this comes first: every later step is judged by these five numbers. Without it, each step needs a hand-built comparison and we can't tell faster whether we're winning.

### Step 5: test

- $0 first: replay all 43 runs on each change. The cut-ready set is compared, not just refusal counts (lesson from #46).
- Paid A/B (needs owner OK and a cap): the private jobs, current reader vs new reader, tiles on vs off.
- Measure per field: right, wrong, blank. Plus questions asked, time and cost per pier.
- Pass bar: zero new wrong released cuts. Then more right fields, fewer questions.
- Every new job goes into the cage gauntlet.

### Paid budget (owner 2026-11-28: "use Claude's 100 API credit this month")

- Total: $100, Claude models only, this month's credit. No GPT or Gemini runs.
- Every batch runs under a spend cap set in `spend_guard`. I report what each batch cost.
- Split:
  - $25: steps 2-3 A/B. 13 jobs, tiles off vs on, 3 repeats each.
  - $10: real retries, recorded for $0 replay later.
  - $25: final check of the whole change on all 13 jobs.
  - $40: held back for reruns after fixes. Not spent unless needed.
- Only the private job set. Never the blind holdouts.

## Left to the builder

- Tile size and overlap fine-tuning, within the 2560 px limit.
- How the failed check is worded to the model.
- Field names for the new schema fields, as long as the output contract and `barlist.csv` don't change.

## Open questions for the estimator

- None new. Shop rules already settled stay settled (turns, hook tails, brace legs).
