# Takeoff for inlets (2026-11-30)

Status: proposed, waiting on owner approval. Nothing built.

## Why

- Classic has about 48 calculators. Takeoff routes to 14. Inlets are the largest family with no route (owner 2026-11-30: "Inlets first").
- An inlet is a standard-plan structure. The drawing gives a few values (type, height, how many); the calculator does the rest. Fewer values read = fewer misreads.
- 2026-11-30 paid test: Takeoff is weakest where it must read many dimensions and strongest where a calculator does the work.

## Goal

- Takeoff reads an inlet job and produces the same rows Classic produces for the same inputs.
- Every value it read is quoted from the drawing. Anything counted or worked out is held until confirmed.
- Zero wrong releases stays the first rule.

## Non-goals

- New inlet calculators, or changes to Classic.
- The Takeoff screen (cnstruct_v1). Separate plan.
- Pipes, grates, frames, steps: not rebar.
- Non-standard inlets with their own reinforcing detail (they stay on the general path).

## Anti-goals

- Rows from a DRAFT calculator shown as ready.
- A second copy of inlet math in Takeoff that can drift from Classic.
- A height worked out from elevations running cut-ready.

## What exists today

- Takeoff's only inlet route is G2, through `src/caltrans_g2_inlet.py`: an older, separate transcription of the Excel sheets, not the Classic engine. G4 is aliased to it; Classic treats G4 inside "G Inlet".
- Takeoff's vendored `vistadetail/` is older than Classic: no merged G Inlet, no GT / GO / GDO / OS / OL / GOL, no tops.
- Classic marks draft calculators (most inlet tops, catch basin); its G-inlet tops are approved.

## Approaches

1. **One shared path (picked).** Sync Takeoff's copy of the inlet calculators to a pinned Classic version. One "input card" per calculator. One focused, quoted read per job fills the cards.
   - Pros: one source of math; adding a type is a card plus tests; the later families reuse it.
   - Cons: the sync has to be kept honest (parity test).
2. Hand-written solver per inlet type (as G2 today). About 15 builds, and each can drift from Classic. Dropped.
3. Takeoff calls Classic's live service. No copy to sync, but every Takeoff run depends on a second deployment. Dropped.

## Design

### 1. Engine sync

- Vendor the inlet templates from Classic at one pinned commit, recorded in a pin file (same pattern as `UPSTREAM_SLAB.json`).
- Parity test: for a grid of inputs per inlet type, Takeoff's rows equal Classic's rows exactly. Fixtures are generated from the pinned Classic commit.
- Each calculator carries its Classic status: approved or draft.

### 2. Input cards

- Per calculator: required inputs (inlet type, H), the count, and optional inputs (wall thickness, grate type, box / interior dimensions).
- An optional input not printed on the drawing takes the standard-plan value and is labelled as such. It is shown, not hidden.
- A required input that is missing holds the rows with a question. Never a refusal with no rows.

### 3. Inlet read

- Once per job, only when a page has inlet wording (INLET, D72, D73, TYPE G / GT / GO / GDO / OS / OL, DI schedule).
- The reader fills, per inlet: mark or station, type, H, and where each came from.
- Trust, same rules as the pile read (#73):

| Fact | Source | Result |
|---|---|---|
| Type | printed in a schedule or callout | observed |
| Type | two different types for one inlet | conflict, held |
| H | printed | observed |
| H | worked out from elevations | held until confirmed, with the breakdown |
| Count | printed | observed |
| Count | counted symbols or rows | held until confirmed |

- Every value's quote must contain the value, or the value is dropped.

### 4. Output

- Rows are one inlet's bars from the Classic engine. `Quantity` keeps its meaning.
- Identical inlets (same type and H) are one structure with a count, the same way a pile cage carries its cage count.
- Draft calculator: every row held, reason "draft calculator".

### 5. Release panel

- Confirm a worked-out H, confirm a counted count. Same workflow, reviewer and fingerprint as #70 / #73.

### 6. G2

- Step 1 measures Takeoff's G2 against the pinned Classic G2 on the example set.
- If they differ, G2 moves to the Classic engine (owner decision, with the diff in hand). Until then G2 is untouched.

## Order

1. G family: G1, G3, G4, G5, G6 (one Classic calculator), plus the G2 parity report.
2. GT1–GT4, GO, GDO, OS, OL, GOL.
3. Tops: approved ones cut-ready, draft ones held.

## Test plan

- Synthetic unit tests for the cards, the trust table and the count.
- Parity with Classic on every type ($0).
- Example set ($0 after one paid recording): about 40 G2 pairs, 4 G1 examples, 10 `ds400` barlists.
- One real drop-inlet job, after checking it has an engineer sheet and a shop list. Paid, needs the owner's OK.
- Scoreboard numbers: released wrong, right, held, blank, as for cages.

## Depends on

- #73 (pile read): the quote check, the once-per-job read and the count pattern are reused. Merge order: #72, #70, #73, then this.

## Left to the builder

- Wording of the inlet-page finder; crop margins around a schedule.
- Field labels.

## Open (owner)

- G2: move to the Classic engine if the parity report shows differences? (My pick: yes.)
- Draft calculators: show their rows held (my pick), or hide the structure until the calculator is approved?
