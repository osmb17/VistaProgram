# Engineering clearance approval

How a cage vertical / longitudinal cut that was withheld on a default end clearance is
released, and what a client (the CNSTRUCT web app) must send.

## Rule

A circular cage vertical or rectangular cage longitudinal is cut at
`extent - top clearance - bottom clearance`. A clearance the drawing does not state runs on
the engine's 3" default and the cut is withheld (`shop_default_not_on_drawing`). It is
released only when an authorized reviewer approves the actual clearance value for that cage
AND every other fabrication check passes. "Accept flagged" / "Accept all" never does this.

## Who may approve

A verified Clerk user who is on `CNSTRUCT_ADMIN_IDS` or `CNSTRUCT_CLEARANCE_REVIEWER_IDS`
(both server-side lists of user ids) and can access the job. Not the service key, not a
signed download link, not anything in the request body. The reviewer id, kind and email are
taken from the verified session; the time is the server clock (UTC). A request that carries
a reviewer name or a timestamp is refused (unknown field, 422).

## API

`GET /api/v1/jobs/{job_id}/clearance-approvals` (anyone who can read the job)

- `items[]`: one per withheld family. `structure_key`, `structure_ref`, `family`,
  `family_label`, `bar` (mark, size, quantity), `estimated_length`, `extent`,
  `clearances[]` (each with `source`: `drawing` | `company_default` | `unresolved`,
  `needs_approval`, `state`: `missing` | `approved` | `superseded` | `revoked`,
  `engine_default_in`, `head_id`), `evidence`, `other_restrictions`, `calc_fingerprint`,
  `outcome` (`released`, `cut_length`, `blockers[]`).
- `history[]`: every decision, oldest first.
- `can_approve`, `reviewer`, `limits`.

`POST /api/v1/jobs/{job_id}/clearance-approvals`

```json
{"structure_key": "...", "family": "rule_cage_verticals", "field": "top_clear_in",
 "value_in": 3.0, "confirm_value_in": 3.0, "confirm_structure_ref": "P1",
 "reason": "where the value comes from",
 "calc_fingerprint": "<from the item>", "expected_head_id": null, "request_id": "<new uuid>"}
```

`POST /api/v1/jobs/{job_id}/clearance-approvals/revoke` with `structure_key`, `family`,
`field`, `reason`, `expected_head_id`, `request_id`.

| Answer | Meaning |
|---|---|
| 200, `created: true` | decision recorded; the response carries the refreshed state |
| 200, `created: false` | this `request_id` was already recorded; nothing new was written |
| 401 / 404 | not signed in / not your job |
| 403 | signed in, but not an authorized clearance reviewer |
| 409 | stale: the cage's inputs changed (`calc_fingerprint`), another decision was recorded (`expected_head_id`), the drawing file is missing, or the clearance is on the drawing |
| 422 | value not a number in 0-12 in, the two values differ, cage not confirmed, no reason, bad `request_id`, unknown field |

## What an approval is bound to

`calc_fingerprint` is a hash of the job id, the sha256 of the drawing file, and the whole
cage as the engine ran it (inputs, provenance, dimension authority, every bar with its
restrictions) plus the pipeline's review reason for the row. A decision is in force only
while the stored cage still has that fingerprint. Re-running a job with different results,
or replacing the drawing, makes earlier approvals `superseded`: they stay in the history and
authorize nothing.

## Release checks (all must pass)

1. every defaulted clearance of the cage has an approval in force;
2. the engine reproduces the stored length from the stored inputs exactly;
3. the engine, re-run with the approved values through its reviewer-decision functions,
   gives the same bar size and quantity and a positive length;
4. the engine's withholding rule has nothing left on the stored provenance;
5. no OTHER bar of the cage changes with the approved value (the ring / tie / spiral count is
   spaced along the same run; if it would change, the job must be re-run with that clearance);
6. the row carries no other fabrication restriction (for example `pdf_comment_pending`,
   `unverified_dimension`, `engineering_conflict`);
7. the row has no revised length.

If any fails, the approval is still recorded, the cut stays withheld, and `blockers[]` says
why. A printed length that a markup disputes stays unresolved: neither is chosen.

## Outputs

`/rows`, the XLSX export, the PDF export and the `barlist.csv` download all read the barlist
through one loader that applies approvals in force. A released row shows the recalculated
cut in every length column and its `NeedsReviewReason` carries
`clearance_approved: top clearance 3" is not on the drawing; approved by <id> at <time>
(decision #<n>)`; it stays flagged for review. A row that is not released is served exactly
as the pipeline wrote it. Stored derived overrides never replace an approved cut. The files
on disk (`barlist.csv`, `classic_barlist.json`, `barlist_interactive.html`) are never
rewritten; the interactive HTML always shows the row as withheld.

## Storage

Table `clearance_approvals`, append-only: SQLite triggers refuse `UPDATE` and `DELETE`, and
deleting a job leaves its decisions in place.

## Where the screen is

PRO's built-in dashboard (`/`, open local development only) has the full review panel. The
production review workspace is the CNSTRUCT web app (`osmb17/cnstruct_v1`,
`desktop/src/components/EngineReviewPanel.tsx`); it needs a client for the endpoints above.

## Held spiral turns and rack braces (2026-11-25)

Same endpoints, table, reviewer allowlist, fingerprint and withdraw. More fields:

| Family | Field | Kind | Value (`value_in`) |
|---|---|---|---|
| `rule_cage_hoops_standard` (spiral, shape SPI) | `spiral_end_turns` | `choose` | one of `options[]`: the drawing's printed count or Vista's standard (VISTA-SPIRAL-TURNS-001) |
| `rule_cage_rack_braces` | `brace_leg_in` | `enter` | inches, `min`-`max` (6-48) |
| `rule_cage_rack_braces` | `brace_count` | `confirm` | the shown count only; a different count needs a re-run |

- A spiral is listed only while the drawing prints a count different from the standard and nobody approved one.
- Braces are listed while their leg or count is a shop estimate/default. Both must be approved.
- Each field state carries `label`, `kind`, `unit`, `options[]` (choose/confirm), `min`/`max` (enter), `value_origin`, `why`, and for turns `printed`. Spiral / brace items have `extent: null`.
- On release the engine reproduces the stored row, re-runs with the approved values, re-applies the spiral hook rule (VISTA-SPIRAL-HOOK-001, tails separate), and every check above applies. A recorded value outside the options/range never runs.
- A released row gets the recalculated length, legs (DimA/B/C/G) and description. Its review reason keeps every other note and adds `value_approved: ...` with who, when and the decision id. A spiral also gets `spiral finish recalculated: ...`.
- Picking the drawing's count records the turns as OBSERVED (value_origin `drawing`) with the shop rule named as not applied; picking the standard keeps the rule id. The other value stays on the record.
- `brace_type` (U shape) stays a shop-default note; the engine does not hold on it.
