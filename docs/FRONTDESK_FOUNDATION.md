# CNStruct Automated Front Desk — Foundation

Internal Vista Steel workflow: contractor order (email, message, phone
transcript, CNStruct form) → structured draft → deterministic validation →
**explicit human approval** → dry-run Pinnacle entry report.

Nothing in this foundation submits, enters, or modifies a real order. There is
no Pinnacle connection, no inbox/phone access, and no model call.

## Where it lives and why

`src/frontdesk/` inside VistaProgram, as an isolated package:

* It reuses the PRO API's existing, already-hardened auth (Clerk verification,
  server-side admin allowlist, fail-closed routing in `src/pro_auth.py`)
  instead of standing up a second auth stack.
* It shares nothing else: its own SQLite file (`frontdesk.db`, next to the
  main `cnstruct.db`), its own tables, no imports from the takeoff pipeline,
  no change to `barlist.csv` or `docs/OUTPUT_CONTRACT.md`.
* The only edit outside the package is a 6-line, env-gated `include_router`
  at the end of `create_app` in `src/cnstruct_api.py`. With
  `CNSTRUCT_FRONTDESK_ENABLED` unset (the default) the routes do not exist.

If Front Desk later needs its own deploy cadence, the package can be lifted
into a separate service unchanged: it only needs a `Principal` from auth.

## Modules

| Module | Purpose |
|---|---|
| `schema.py` | Typed `OrderDraft`: source, customer, contact, project, fulfillment, items (qty, size, grade, length in inches + original text, straight/shape, bend dims A–K), special instructions, per-field `provenance` (method, evidence span, confidence, actor). Unknown = `None`; nothing defaulted. Strict `from_dict` rejects unknown keys. |
| `parsers.py` | `OrderExtractor` protocol; `TextOrderExtractor` (labeled lines + item lines, digits only, never guesses units); `FormOrderAdapter`; inert `AIOrderExtractor` seam for later. Lines mentioning a bar size that cannot be fully parsed are kept as items with `None` fields. Hedged wording ("about", "approx", "~") lowers confidence and is flagged. |
| `validation.py` | Deterministic rules producing `error` (blocks approval) or `review` (must be acknowledged) issues: required customer/contact/job, fulfillment method/date/address, qty/size/grade/length, missing or conflicting bend specs, duplicate lines, mark conflicts, possible duplicate orders (same customer + same PO or identical items). |
| `workflow.py` | `FrontDeskStore`: state machine, optimistic versioning, roles, append-only audit (SQLite triggers forbid UPDATE/DELETE). |
| `pinnacle_mock.py` | Dry-run mapping to a **proposed** entry layout; reports `missing_mappings`, `unsupported_fields`, notes. Imports nothing capable of I/O (test-enforced). |
| `api.py` | Routes under `/api/v1/admin/frontdesk`. |

## Workflow

```
received → extracted → needs_review → approved → ready_for_entry
                            ↑            │
                            └── edit ────┘   (any edit revokes approval)
any non-terminal → rejected (reason required)
```

* Intake runs extraction and validation immediately; every order lands in
  `needs_review` — even a clean one needs a person.
* **Approve**: approver role only, human only (service key refused), only from
  `needs_review`, validation is re-run at approval time; blocked by any
  `error`; every `review` code must be listed in `acknowledged`.
* **Ready for entry**: approver only, requires a clean Pinnacle dry run. It is
  a status, not a submission.
* Every mutation writes an audit event in the same transaction; edits store
  field-level before/after and a reason, and mark edited fields' provenance
  as `human` with the actor id.
* Logs carry order id + action only — never names, addresses, phones, emails.

## Authorization (server-enforced)

1. `/api/v1/admin/*` is admin-only in `pro_auth.make_authorizer`
   (`CNSTRUCT_ADMIN_IDS`), so customers never reach these routes.
2. Front Desk roles from server env:
   `CNSTRUCT_FRONTDESK_APPROVER_IDS` (approve/reject/ready + edit) and
   `CNSTRUCT_FRONTDESK_EDITOR_IDS` (intake/edit). Staff admins with neither
   role get 403. Signed download links are refused.

## API

| Method | Path | Role |
|---|---|---|
| POST | `/orders` `{source_kind, source_ref?, text? \| form?}` | editor |
| GET | `/orders?status=` , `/orders/{id}`, `/orders/{id}/audit`, `/orders/{id}/pinnacle-dry-run` | editor |
| PATCH | `/orders/{id}` `{expected_version, changes, reason?}` | editor |
| POST | `/orders/{id}/approve` `{expected_version, acknowledged[], note?}` | approver |
| POST | `/orders/{id}/reject` `{expected_version, reason}` | approver |
| POST | `/orders/{id}/ready` `{expected_version}` | approver |

## Data safety and concurrency

* `frontdesk.db` is created/tightened to mode `0600` (owner only); SQLite
  journal files inherit that mode.
* Every mutation runs in one `BEGIN IMMEDIATE` transaction (version check,
  re-validation, guarded `UPDATE … AND version=?`, audit insert), so two API
  workers cannot interleave an edit under an approval. A writer that cannot
  get the lock within 5 s gets 409, never a stale write.
* Edits and stored drafts are type-checked against the schema; wrong-typed
  values are refused with 400 and never stored.
* Error messages name fields, not values. Original order text is returned
  only to Front Desk staff on `GET /orders/{id}`; never in list views or logs.

## Blockers before enabling on a server

* **Backups:** `src/ops_backup.py` backs up `cnstruct.db` only. `frontdesk.db`
  (drafts + audit trail) is NOT covered. Add it to the backup/verify/restore
  runbook before setting `CNSTRUCT_FRONTDESK_ENABLED=1` anywhere real.
* **Retention:** no retention or purge policy for raw order text and contact
  details yet. Decide one (and how purges interact with the append-only
  audit) before real customer orders are ingested.
* Fill both role lists (`CNSTRUCT_FRONTDESK_APPROVER_IDS`,
  `CNSTRUCT_FRONTDESK_EDITOR_IDS`); with neither set, every request is 403.

## Known limitations

* No review UI yet — API only. Next step: a small page in the CNStruct web
  app (same Clerk session) listing `needs_review` orders with issue chips,
  inline edit, and an approve dialog listing review codes to acknowledge.
* Text parsing is deliberately narrow: one item per line, digits only
  (spelled numbers like "twenty" are not read), no multi-item sentences.
  Such lines are kept and flagged, not dropped.
* Duplicate-order detection is exact-match (customer + PO, or identical items).
* Dates: only explicit `YYYY-MM-DD` / `M/D/YYYY`; "Thursday" is kept as text
  and flagged `date_ambiguous`.
* No retention policy yet for raw order text in `frontdesk.db`.

## Inspect on the Linux workstation (before any real Pinnacle work)

All Pinnacle field names in `pinnacle_mock.py` are placeholders. On Vista
Steel's Linux workstation, with a read-only/test company if available:

1. Pinnacle version, toolkit (Qt/GTK/Java/terminal/Wine), X11 vs Wayland, and
   whether an accessibility tree (AT-SPI) exposes field names.
2. Whether Pinnacle offers any supported import path (CSV/EDI/ODBC/API) —
   prefer that over GUI automation.
3. Order-entry screen: header fields, which are required, customer lookup
   (account number vs name search), ship-via / pickup codes, date format.
4. Line entry: size and grade codes, length format (ft-in, inches, metric),
   the bar-shape catalogue and its dimension slots (A–?), how bundles/tags,
   marks and notes are entered.
5. Existence of a test/training company or sandbox to dry-run against.
6. Who may enter orders, audit/undo behaviour inside Pinnacle, and how an
   entered order is confirmed (order number to record back into the audit).

Fill `HEADER_MAP`, `REQUIRED_HEADER`, `PROPOSED_SHAPES`, `PROPOSED_DIM_SLOTS`
from that inspection, and keep any real-entry adapter behind a separate,
explicitly approved change with its own kill switch.
