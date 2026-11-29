# Pile count and pile length (2026-11-28)

Status: proposed, waiting on owner approval. Nothing built.

## Why

- Real pile jobs show one typical cage detail used at many piles. PRO lists one cage's bars; the shop sheet lists the job total.
- The cage detail doesn't print the pile length. It's set by elevations (cut-off minus tip) printed elsewhere on the sheet.
- Paid baseline (2 real jobs): 0% of cage values right. A correct count alone fixes the quantity on 3 of 7 values but none fully: the lengths are wrong too.
- Experiment ($0.11, 2 jobs): one focused read of the foundation sheet got both counts right and gave one job's vertical length exactly.

## Goal

- On a pile job, PRO knows how many cages a typical detail covers and how long the pile is, with the printed source of each.
- The estimator confirms what PRO counted or inferred, in the Release panel, without retyping.
- Zero wrong releases stays the first rule.

## Non-goals

- Spiral pitch zones (held by #72; building them is separate).
- The embed of verticals into the cap / abutment. Separate.
- Piers and columns that aren't piles (no tip elevation). Count only, for now.
- Reading the geotech report.

## Anti-goals

- A count or length that runs cut-ready because the model counted symbols or assumed a cut-off.
- Changing what `Quantity` means in `barlist.csv` without the owner saying so.
- A second approval system (use the clearance approval system, as #70 does).

## Constraints

- Per job: one extra model call, about $0.05, only when the sheets have pile / pier wording.
- Opus 5.5 rejects a forced tool choice. Use `tool_choice: auto` with "answer only by calling the tool", and treat a reply without the tool call as "not read".
- Synthetic tests only. No job data in git.
- Builds on #70 (held-value release) and #72 (release gate). Neither is merged yet.

## Approaches

1. **One foundation read per job (picked).** A separate call reads the pile data table and the plan (whole sheet small + table area at full detail). Its facts attach to the cage structures.
   - Pros: the experiment shows it works; cheap; doesn't touch the cage read prompt.
   - Cons: one more call; matching a table row to a cage detail can be ambiguous.
2. **Add count and elevation fields to the cage read.** The cage read sees detail crops, not the plan or the table, so it can't count piles. Dropped.
3. **Always ask the estimator.** No reading; a blank count field on every pile cage. Safe but slow; it's the fallback when the read finds nothing.

## Design

### Foundation read

- New module `src/foundation_read.py`. Runs once per job when any page matches pile wording (PILE DATA, CIDH, CISS, TIP ELEV, CUT-OFF).
- Images: the page with the pile table, whole (2560 px) + the table area at full detail. The table area is found with the OCR words the pipeline already has; no table found -> whole page only.
- Schema per support: `location`, `pile_type`, `pile_count {value, verbatim, how}`, `cutoff_elev_ft {value, verbatim}`, `specified_tip_elev_ft`, `design_tip_elev_ft`, `pile_length_ft` (only if printed), plus `missing`.
- `how` is one of: `printed_in_table`, `printed_note`, `pile_symbols_counted_on_plan`, `coordinate_rows_counted`, `not_found`.

### Trust per value

| Fact | Source | Class | Cut-ready? |
|---|---|---|---|
| Count | printed in a table or note | OBSERVED | yes |
| Count | counted symbols / rows | INFERRED | held until confirmed |
| Pile length | printed in the pile type (e.g. `CIDH 24" x <L>'`) | OBSERVED | held (see builder notes) |
| Pile length | cut-off − tip, both printed | DERIVED | held until confirmed (existing derived-depth rule) |
| Pile length | cut-off not printed (e.g. bottom of abutment used) | not set | held; the panel shows the candidate and why |
| Specified vs design tip | both printed | the specified tip is used; the design tips are kept as evidence | — |

- Quote check: every value's verbatim must contain the value (the quote rule from the reader design). A value whose quote doesn't contain it is dropped to "missing".

### Attaching to cages

- A cage structure takes the facts of the support whose pile type matches its diameter (24" CIDH -> 24" cage) and whose location appears in the cage's label or references.
- One support matching -> attach. Several supports with the same pile type -> the counts add up (one typical detail used at both abutments), the lengths must agree or the length runs UNRESOLVED.
- No match -> nothing attaches; the cage runs as today.

### Cage length

- The pile length feeds `cage_depth_ft` only when the cage read left the depth absent or unresolved ("not shown"). A printed cage depth always wins and a disagreement is a conflict (held).
- The printed rebar extension above the cut-off ("+ 4'-0\" rebar extension") is added only when it is printed on the cage detail; it is listed in the evidence.

### Count on the barlist (owner to confirm: my pick)

- Rows stay one cage's bars. `Quantity` keeps its meaning.
- The structure carries `cage_count` and its source. Takeoff shows "× 8 cages" on the cage header and a total column; XLSX / PDF exports print per-cage and total.
- `barlist.csv` gains no column; the count lives in `structure_inventory.csv` and the classic payload. (If the owner wants Quantity = job total instead, only the export layer changes.)

### Release panel

- New held fields on the cage (built on #70): `cage_count` (kind confirm when counted, enter to correct; whole number 1–500) and `cage_depth_ft` when DERIVED (kind confirm, enter to correct; shows cut-off, tip and extension with their printed text).
- Same rules as #70: approval tied to job, cage, family and calculation fingerprint; withdraw restores the hold; other holds still apply.

### Scoreboard

- Score quantities as `Quantity × cage_count` when the answer key is a job total. Report count right / wrong / held as its own line.

### Decisions from the builder check (my calls, owner can change)

- **What an unconfirmed count holds.** The count changes no row: rows are one cage's bars and their cut lengths don't depend on it. It holds only the totals. Until the count is printed or confirmed, the cage header shows "count unconfirmed (counted N on the plan)" and no total. The Release panel needs a structure-level field that records a decision without recalculating rows (a small new path in `clearance_approval`).
- **Exports with an unconfirmed count.** XLSX / PDF print the per-cage rows and leave the total blank with "count unconfirmed". Never a total from an inferred count.
- **Confirming a derived length.** One confirmation covers the whole cage depth. The panel shows the breakdown (cut-off, tip, extension, each with its printed text); a correction is entered as the total depth. Confirming clears the existing unverified-dimension hold on the verticals and spiral, through the same recalculation #70 uses.
- **Sources that disagree.** Only sources tied to the same support compete. A printed count and a different counted number for one support -> `how: conflict`, held, both shown. A count printed elsewhere that names no support (a printed job total) is evidence only and never attaches.
- **One support, two cage details.** If one support matches more than one cage detail (e.g. two tip elevations), nothing attaches and both cages show the count as unknown. No splitting.
- **Units.** Cage depth is stored in inches in `value_in` (shown in feet). Cage count uses a new unit `cages`, whole numbers 1–500.
- **Branching.** Build on #70's branch; merge order #72, #70, then this.

## Test plan

- Synthetic tests: each row of the trust table; attach rules (one match, two abutments, no match, diameter mismatch); a printed depth beats the pile length; a quote without its value is dropped.
- $0: replay the recorded experiment reads through the new module.
- Paid (needs OK): the two real jobs once each with the foundation read on (about $7 at today's region cost, or about $2 if the region merge lands first).

## Left to the builder

- OCR matching of the table heading, crop margins.
- Field labels on the panel.

## Open

- Owner: per-cage rows + cage count (my pick) or job total in Quantity.
- Estimator: are shop-sheet counts per release or per drawing? (One job prints a total that differs from its pile table and shop sheet.)
