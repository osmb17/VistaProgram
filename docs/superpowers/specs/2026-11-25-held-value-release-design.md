# Release held spiral and brace rows (design, 2026-11-25)

## Why
- Held rows could never become cuts inside Takeoff. Dane had to retype them.
- Circular cage MVP: the spiral (drawing prints 1½ turns, Vista uses 2) and the rack braces (2'-0" legs, a shop estimate) are held on every G06-family job.

## What the owner decided
- Spiral: show the drawing value and Vista's standard. Dane picks one. The cut is recalculated with it.
- Hook tails stay separate (VISTA-SPIRAL-HOOK-001 is applied again on the recalculated body).
- Braces: show the proposed 2'-0" legs. Dane confirms or enters a corrected leg. The cut is recalculated. The original value and its source are kept.
- Build on the clearance approval system: same auth, same reviewer allowlist, same append-only table, same withdraw.
- An approval is tied to job + cage + bar family + engineering inputs (calc fingerprint) + drawing file hash.
- A changed drawing, extraction or calculation ends the approval (it stays in history).
- Withdraw puts the hold back right away.
- Approving one thing never skips another open hold.
- Never release a cut because someone approved an estimated total.

## Approaches
- **A. Extend `clearance_approval` (picked).** New fields on the same decisions: `spiral_end_turns`, `brace_leg_in`, `brace_count`. Same endpoints and table. One release path to reason about.
- B. A second module and table for "held values". Rejected: a parallel approval system, which the owner ruled out.
- C. A row-level "release" flag. Rejected: it skips the engine re-run and the other gates.

## How it works
- Fields per bar family:
  - circular verticals / rect longs: `top_clear_in`, `bot_clear_in` (as before)
  - spiral (`rule_cage_hoops_standard`, shape SPI): `spiral_end_turns` when the drawing prints a count different from the convention. Choose only: drawing value or Vista standard.
  - rack braces (`rule_cage_rack_braces`): `brace_leg_in` (enter 6-48 in) and `brace_count` (confirm the shown count) when they are shop estimates/defaults. The engine holds braces on both.
- The value column (`value_in`) holds the field's own unit: inches, turns, or bars.
- Release = the engine reproduces the stored row exactly, then re-runs with the approved values, re-applies the spiral hook rule, and every check passes: same size and qty, no other bar of the cage changes, `fabrication_withheld` returns nothing, no other restriction token on the row, no revised length.
- Released rows get the recalculated length, legs and description; the review reason keeps every other note and adds `value_approved: ...` lines with who and when.

## Not in this change
- Changing the brace count (confirm only; a different count needs a re-run).
- Brace shape (`brace_type`) stays a shop-default note; the engine does not hold on it.
- Rings (ring cages), laps, other cage types.
