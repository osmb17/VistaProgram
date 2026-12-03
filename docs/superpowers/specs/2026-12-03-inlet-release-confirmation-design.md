# Inlet release confirmation (design, owner-approved 2026-12-03)

## Why
- An inlet whose height was worked out (not printed) has every cut held.
- Today nothing in the app can release it. The estimator needs to confirm or correct the height, and confirm the count.

## Decided
- Owner pick: **confirm or correct**. The estimator may type a different height.
- One decision per inlet. Approved, it releases all of that inlet's rows together.
- A corrected height re-runs the pinned Classic G Inlet engine for that inlet. Rows get the new quantity, length, legs and note.
- Count: enter a whole number (like cage count). Changes no row. Only sets how many inlets a total covers.
- G1 / G3 / G5 over 6'-6" (the standard maximum): can't be released. A lower corrected height can.

## How (builder's notes)
- Same decisions table, reviewer, fingerprint, drawing-revision tie and append-only history as the cage clearances (`src/clearance_approval.py`). No API change: the endpoints take any field an item offers.
- Engine stores the height's source on the structure (`provenance.y_dim_ft`: value, class, evidence, source `inlet_read`).
- New module `src/inlet_approval.py`: inlet items + whole-inlet re-run. `pending_items` adds them; `row_patches` applies them.
- Refuse (stay held, say why) when:
  - the stored rows can't be reproduced from the stored inputs;
  - the new height adds, drops or changes the size/shape of any bar;
  - any row can't be matched to exactly one barlist row, has a revised length, or has another restriction.
- Screen (cnstruct_v1): two labels and units in the Release panel. Separate PR.

## Not in scope
- Multi-page reads, G2 / GT / other inlet families, changing the count multiplies nothing.
