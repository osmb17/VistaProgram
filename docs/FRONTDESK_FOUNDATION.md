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
* The edits outside the package are the env-gated Front Desk block at the end
  of `create_app` in `src/cnstruct_api.py` and, for Markup only, the
  marked-copy save path's body cap in `src/pro_auth.py`. With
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

## Backup and restore (`src/frontdesk/backup.py`)

`src/ops_backup.py` covers `cnstruct.db` only; `frontdesk.db` has its own
tool built on the same primitives. A backup is the whole database: every
draft (including original order text and contact details) and the complete
append-only audit history.

```bash
python -m src.frontdesk.backup backup --db /data/frontdesk.db --dest /data/backups
```

```bash
python -m src.frontdesk.backup verify --db /data/frontdesk.db
```

```bash
python -m src.frontdesk.backup restore --db /data/frontdesk.db --from /data/backups/frontdesk_<ts>.db
```

The restore command above is a dry run. To apply, re-run with the counts it
reports plus `--confirm`, while the PRO server runs with
`CNSTRUCT_PRO_MAINTENANCE=1` (or `--offline` when no server runs at all):

```bash
python -m src.frontdesk.backup restore --db /data/frontdesk.db --from /data/backups/frontdesk_<ts>.db --accept-order-loss N --accept-audit-loss M --confirm
```

* Backups are consistent while the API writes (SQLite backup API snapshot).
* `verify` and every backup summary report attachment counts:
  `attachments` (stored originals), `attachments_bytes`,
  `attachments_mismatched` (originals whose bytes no longer match the
  SHA-256 taken at intake) and `attachments_sha256` (a digest of all of
  them). `verify` exits non-zero on a mismatch. A backup is still written
  when an original mismatches, so the damaged state is preserved for
  investigation, and the mismatch is reported.
* Marked copies (Markup): every summary reports `marked_versions` and
  `marked_versions_sha256` (the `fd_marked_versions` rows), and, for the
  files those rows name, `marked_files_missing` and
  `marked_files_mismatched` (each file re-hashed against its name). Either
  above 0 makes `verify` exit non-zero. `marked_bytes_total` is the storage
  the marked copies take (each distinct file once); it is reported, not
  compared. The files live outside the database
  (`frontdesk_marked/` beside it), so the database copy does not carry
  them. Instead `backup` copies them **incrementally** into
  `<dest>/frontdesk_marked/` (folder `0700`, files `0600`):
  - It copies only the files that folder does not have yet. Names are
    SHA-256 hashes, so a file is never copied twice, and identical saves
    share one file.
  - Each copy is re-hashed before it gets its name. A copy that does not
    match its name is left out and counted as missing.
  - Nothing in either folder is ever replaced or deleted. A damaged file
    already in the backup folder stays as it is and is counted as
    mismatched.
* A restore puts back the database only and never touches
  `<db dir>/frontdesk_marked/`. If the volume itself is lost, copy the
  backup folder's `frontdesk_marked/*.pdf` back there (folder `0700`, files
  `0600`); until then `verify` counts them as missing.
* Backup files, `.json` summaries, staging and `pre_restore` copies are
  `0600`; a destination directory the tool creates is `0700`. Keep backups on
  the protected data volume — never under job output (`out/`), artifacts,
  logs or tickets.
* Output is counts, statuses, schema facts and SHA-256 digests only.
* Restore refuses: a missing/empty/non-SQLite/wrong-schema source, a source
  with a pending `-wal`, any order or audit-event loss not acknowledged by
  exact count (a live order whose version differs from the backup counts as
  lost), other processes holding the database, and a server not in
  maintenance mode. The live database is kept as
  `frontdesk.pre_restore_<ts>.db`; if post-restore verification fails it is
  put back automatically.

### Scheduled backups (`src/frontdesk/scheduled_backup.py`)

The PRO API starts a daily backup thread **only when Front Desk is enabled**
(the same block that registers the routes). With the flag unset there is no
thread, no folder and no file.

* First run 10 minutes after start, then every
  `CNSTRUCT_FRONTDESK_BACKUP_HOURS` (default `24`; `0` turns it off).
* Destination: `<db dir>/backups/frontdesk/` (production:
  `/data/backups/frontdesk/` on the encrypted PRO volume), folder `0700`,
  files `0600`. `CNSTRUCT_FRONTDESK_BACKUP_DIR` overrides it.
* Each run is verified (integrity, schema, attachment hashes, marked-copy
  files). When something changed it makes a new database copy, and it
  copies the marked-copy files not yet in `<destination>/frontdesk_marked/`,
  and only those.
* When nothing changed since the newest backup (same order, audit,
  attachment and marked-copy digests), no new database copy is made, but
  the run still:
  - copies any marked-copy file the backup folder lacks (only those,
    re-hashed, never replacing), so a copy that failed earlier is repaired
    by the next run. Status `marked_files_copied`, with
    `marked_files_copied` in the log line;
  - checks the live originals and marked files and the backed-up marked
    copies. Any one missing or damaged makes the status `unhealthy`
    (logged at ERROR), never `unchanged`.
  Only a clean run with nothing to copy reports `unchanged`. A run is
  skipped when the database doesn't exist yet or another run holds the
  lock.
* The log line (`cnstruct.frontdesk.backup`) carries status, counts
  (including `marked_versions`, `marked_bytes_total`, `marked_files_missing`
  and `marked_files_mismatched`) and the backup file name only. It never includes order text, names, contacts or
  attachment names. A failure, or a damaged or missing original or
  marked-copy file, logs at ERROR.
* **Nothing is ever deleted.** There is no rotation. Old backups are removed
  only under an approved retention policy (below).

Fly's daily volume snapshots still cover the whole volume, backup folder
included.

### Off-site copy (`scripts/frontdesk_offsite_backup.py`)

The scheduled backups and the snapshots share the PRO volume. The off-site
copy doesn't depend on that volume, that machine or Fly. Run it from the
owner's machine (encrypted disk, FileVault on), before each pilot session and
at least weekly:

```bash
python scripts/frontdesk_offsite_backup.py --dest ~/VistaSteel/_private_backups/frontdesk
```

Each run:
1. Takes a fresh verified backup on the server.
2. Copies it with `fly ssh sftp get` (folder 0700, files 0600).
3. Checks the SHA-256 on both ends.
4. Pulls the marked-copy files **only when missing**. The run fetches just
   the files the backup names that `<dest>/frontdesk_marked/` does not have
   yet, from the server's backup folder, and reports how many in
   `marked_files_fetched`. Each file must hash to its name, or it is not
   kept and the run fails at `marked files sha256` (`marked files copy`
   when a transfer fails). Such a file does not hold back the others, and
   the next run asks for it again. A file already here is never fetched
   again or replaced.
5. Re-verifies the copy: integrity, schema, attachment hashes, marked-copy
   files, and counts and digests equal to the server's. A server on the
   release before marked copies reports no marked-copy keys; that counts as
   a match only while the copy holds no marked versions. So the pre-deploy
   off-site copy can run from the new checkout.
6. Runs a restore drill with the real `restore` command into a throwaway
   folder, which must match exactly.

The report and `offsite_log.jsonl` hold counts, digests and file names only.
It never deletes a backup. Exit 1 names the failed step.

## Source & Communication History (`fd_sources`)

One place per RFQ/order for everything the customer sent or said, next to the
extracted fields Dane edits.

| Rule | How |
|---|---|
| Originals immutable | `fd_sources` has no-update / no-delete triggers; files are `fd_attachments` rows (write-once), served only as downloads. The order's first message is source #1 (from `draft.source`, no migration). |
| Verbatim vs summary | Every added source must say `verbatim` or `summary`; a summary names its author (`summary_by`, e.g. "Dane's call notes", "phone system AI"). A transcript pasted at intake shows "not stated". Nothing is generated or filled in. |
| Draft untouched | Adding a source does not change the draft, its version or its status; Dane edits fields (with a reason) if the order changed. Audit row `source_added` holds counts only. |
| Backups | `sources`, `sources_mismatched`, `sources_sha256` in every summary; texts re-hashed; off-site compares them. |
| Channels | email (pasted text or a further .eml with its attachments), phone, text, document (RFQ / drawing file), other. No live phone, mailbox, reply or Pinnacle path. |

**RFQ vs order** (`draft.request_type`): wording cues only (quote / pricing /
RFQ / bid vs PO / "please deliver" / "place the order"); both or neither ->
null + review flag. Editable with audit. A CNSTRUCT form with a PO = order.
Only `order` can be marked ready for order entry.

## Send to PRO Takeoff (`fd_pro_links`, `src/frontdesk/pro_takeoff.py`)

A Front Desk editor/approver (a signed-in person, never a service key) sends one
PDF attachment of an order/RFQ into a NEW PRO job:

- **Source.** The original attachment is the default. With
  `?copy=&version=` the request sends that stored marked-copy version
  instead. Both must be given, or neither. They are the storage numbers
  the marked-copies list shows, from 1 up. One alone is 400, and with the
  Markup switch off a marked source is 404.
- Upload goes through PRO's own upload path (`_create_pdf_job`, shared with
  `POST /api/v1/jobs/upload`) with `extract=false`: PRO renders sheets and stops
  at status `rendered`. No model call, no paid gate is touched. The estimator
  starts extraction inside PRO ("Generate Barlist").
- Before upload a `pending` row is claimed. A link is unique per order,
  attachment and source, so the original and each marked version can each
  have their own PRO job. A double click or retry cannot create two jobs for
  one source; a repeat returns that source's existing link. A pending row
  older than 10 min is closed as `failed` (abandoned).
- After upload the PRO job's input file is re-hashed. Only a SHA-256 equal to
  the sent bytes' (the attachment's, or the marked version's) makes the link
  `linked`. Anything else is `failed` (kept, with the PRO job id) and the
  request answers 409.
- Rows are permanent (triggers: finished rows never change, no deletes). Audit
  events: `pro_takeoff_requested`, `pro_takeoff_linked`, `pro_takeoff_failed`
  (who + when + job id + both hashes).
- Front Desk shows only the PRO job's status and an "Open in PRO" link
  (`/?cnMode=pro&job=<id>`). It never reads or copies bars, quantities or cage
  counts back, and never approves or releases anything in PRO.
- Routes: `GET /orders/{id}/pro-takeoffs`,
  `POST /orders/{id}/attachments/{index}/pro-takeoff[?copy=&version=]`.
  Backups count and digest `fd_pro_links` (`pro_links`, `pro_links_sha256`).
  A marked copy's link also hashes its source (copy, version); the
  original's hashes exactly as before.
- PRO's per-user upload rate limit (`CNSTRUCT_MAX_UPLOADS_PER_HOUR`) applies.

## Marked copies (Markup) (`src/frontdesk/marked_copies.py`) — off by default

An estimator marks up an order's PDF attachment in cnstruct's Markup view;
each save is stored as a new version of a **marked copy**. The contractor's
original attachment is never changed.

**Switch.** `CNSTRUCT_FRONTDESK_MARKUP_ENABLED` (`1`/`true`/`yes`/`on`), on top
of `CNSTRUCT_FRONTDESK_ENABLED`. Unset (the default): none of the routes below
exist (they answer 404), the route count is unchanged, no marked-copy store is
built, no folder is created, and the save path keeps the default body cap.
Turning it off keeps everything saved; turning it on again shows it again.
Switched on, Front Desk gains exactly four routes:

| Method | Path (under `/api/v1/admin/frontdesk`) | Who | Answer |
|---|---|---|---|
| GET | `/marked-copies/enabled` | editor | `{"enabled": true}` (the screen's probe; 404 = off) |
| GET | `/orders/{id}/attachments/{index}/marked-copies` | editor | The original (file name, size, SHA-256) and each copy with its versions. Who saved a version is `saved_by_label` ("Owner", "Editor", …), never a user id. |
| GET | `/orders/{id}/attachments/{index}/marked-copies/file?copy=&version=` | editor | The bytes, always as a download (`application/octet-stream`, `nosniff`). No `copy` = the original; `copy` alone = its latest version; a `version` without a `copy` is 400. |
| POST | `/orders/{id}/attachments/{index}/marked-copies/{copy}/versions?base_version=` | editor, signed-in person (never the service key) | Body = the whole marked-up PDF (raw). Answers `{copy, version, conflict, label}`. |

"editor" means either Front Desk role (approvers can also edit); staff
admins with neither role get 403. Numbers in paths and queries must be
0 … 2³¹−1 (422 otherwise).

**Saving.**
- `base_version` is the version the person opened; 0 = the original, nothing
  saved yet. A save on the copy's latest version becomes the next version.
- A save based on an older version (two tabs, two people, or a second save
  from the original) becomes version 1 of a new **conflict copy**, labelled
  `<label> (conflict YYYY-MM-DD)`; both saves survive. A `base_version` above
  the latest is 400.
- The body must be a PDF that opens with at least one page (400 otherwise).
- Body cap: `CNSTRUCT_MAX_UPLOAD_MB` (default 50) + 1 MiB on the save path
  only, and only while both switches are on (`pro_auth` reads them itself;
  it never imports Front Desk). Every other request keeps
  `CNSTRUCT_MAX_BODY_KB` (default 2048 KiB).
- A save that would leave less than 20% of the volume free is refused with
  507 `Storage is nearly full; nothing was saved`. Every refusal stores
  nothing: no row, no file.

**Storage.**
- Files: `<frontdesk.db dir>/frontdesk_marked/<sha256>.pdf` (production:
  `/data/frontdesk_marked/`), folder `0700`, files `0600`. Each is written to
  a temp file, fsynced, then renamed. Identical bytes share one file.
- Rows: `fd_marked_copies` (one per copy: label, fork point, creator) and
  `fd_marked_versions` (one per save: base version, SHA-256, size, who,
  when). Both are write-once: triggers refuse UPDATE and DELETE, and no route
  deletes anything.
- A read re-hashes the file and answers 409 when the file is missing or no
  longer matches its row's SHA-256.

**Audit and logs.** `marked_copy_saved` and `marked_copy_conflict` carry
ids, numbers and hashes only, never a file name. A storage-full refusal logs
the order id, attachment index, free fraction and bytes needed only. The
file route's download names are neutral (`attachment-<index>`,
`attachment-<index>-marked-copy-<copy>[-v<version>].pdf`), never the
customer's file name.

**Backups.** Every `frontdesk.db` backup (scheduled, off-site, manual)
carries the marked-copy rows, and the backup tools keep the marked **files**
too. Each backup copies, incrementally, the files its rows name that
`<backup dir>/frontdesk_marked/` does not have yet. The off-site copy pulls
a file only when it is missing locally. Every copy is re-hashed against its
name, and summaries count and digest the versions (`marked_versions*`) and
check the files (`marked_files_missing`, `marked_files_mismatched`). See
"Backup and restore".

**Turn off:** unset `CNSTRUCT_FRONTDESK_MARKUP_ENABLED`; marked copies stay
stored.

**Rolling back.** Prefer turning Markup off over rolling back the release.
- Until a marked copy is first sent to Takeoff, the release before marked
  copies runs safely on the migrated database. It ignores the new columns and
  tables.
- After that, it still starts, because the per-source unique index keeps the
  old name `fd_pro_links_active`, so that release's `CREATE UNIQUE INDEX IF
  NOT EXISTS` does nothing. But it does not know link sources: an attachment's
  marked-copy link reads as the original's link, and Send to Takeoff for that
  original opens the marked copy's PRO job instead of making a new one. Its
  backups also skip the marked files.
- Rule: roll back only to a release that has marked copies. To go back past
  it, restore the Front Desk backup taken before the deploy. Front Desk
  changes made since that backup are lost.

## Front Desk roadmap (2026-11-12)

1. **Done:** owner-only pilot; scheduled + off-site backups; contact split;
   straight-bar bend UI; Source & Communication History (manual intake);
   RFQ-vs-order type.
2. **Next (pilot with Dane's test emails):** date/method read from inline
   sentences ("pickup 2026-11-30" inside a sentence is not read today);
   "what still needs attention" summary per order (open flags + sources added
   since the last correction).
3. **Later, each a separate owner decision:** read-only Gmail test inbox
   (VistaProgram #42, draft); quote-to-order linking for RFQs; phone-system
   transcripts (import only, never live handling).
4. **Not planned without explicit authorization:** customer replies, mailbox
   changes, automatic phone handling, Pinnacle submission.

## Read-only Gmail ingestion (`src/frontdesk/gmail_ingest.py`) — off by default

Polls **one** authorized inbox and feeds each new message to the existing
`FrontDeskStore.intake_email`: same parser, extractor, validation and review
screen. Drafts land in `needs_review`; only a signed-in approver can move them.

| Guarantee | How it is enforced |
|---|---|
| Read-only | Token must carry **exactly** `gmail.readonly`; anything wider is refused before any read. Code issues only GETs to `gmail/v1/users/me/{profile,messages,messages/<id>?format=raw}` plus the OAuth token refresh. A test pins these URLs and the outbound guard allows urllib in this one file only. |
| One inbox | Every poll compares the token's mailbox with `CNSTRUCT_FRONTDESK_GMAIL_ADDRESS`; mismatch → nothing ingested. |
| Originals kept | Whole `.eml` stored in `fd_inbound` (append-only trigger) in the **same transaction** as the draft; attachments as before. Backups count, size and re-hash them (`inbound*` keys); a mismatch makes `verify` fail. |
| No duplicates | Gmail id and Message-ID are unique keys per mailbox, and identical bytes are checked; a re-delivered or re-polled message never makes a second draft. Unreadable messages are recorded as `skipped:*` and not retried. |
| Human review | The ingest actor (`gmail-ingest`) has the editor role only and is not a person, so it cannot approve. No reply, label, archive, delete or Pinnacle submission exists. |
| Logs | Counts only (`listed/new_drafts/duplicates/skipped/failed`). |

Settings (Fly secrets on `cnstruct-pro-api`; ingestion runs only when Front Desk is enabled too):
`CNSTRUCT_FRONTDESK_GMAIL_ENABLED=1`, `CNSTRUCT_FRONTDESK_GMAIL_ADDRESS`,
`CNSTRUCT_FRONTDESK_GMAIL_CLIENT_ID`, `CNSTRUCT_FRONTDESK_GMAIL_CLIENT_SECRET`,
`CNSTRUCT_FRONTDESK_GMAIL_REFRESH_TOKEN`, `CNSTRUCT_FRONTDESK_GMAIL_SINCE` (YYYY-MM-DD; older mail ignored),
optional `CNSTRUCT_FRONTDESK_GMAIL_POLL_SECONDS` (default 120, min 60). Half a configuration refuses to start.

Turn off: `fly secrets unset -a cnstruct-pro-api CNSTRUCT_FRONTDESK_GMAIL_ENABLED`; revoke fully at
myaccount.google.com → Security → Third-party access.

Note: after this ships, run the off-site script only against a server on the same release (it now
compares the `inbound*` keys too).

## Proposed retention policy (NOT active — needs owner approval)

Nothing deletes or redacts Front Desk data today. The audit log blocks
deletes at the database level, attachments are read-only by trigger, no
purge job exists, and the scheduled backups never rotate. The proposal for
the owner to approve, change or reject:

| Data | Proposed retention | Why |
|---|---|---|
| Original email text and attachments (`source.raw_text`, `fd_attachments`) | Pilot: until the pilot review is closed, +90 days. Steady state: 12 months after the draft is closed (approved / rejected / ready). | Evidence of what the customer asked for; personal data, so not kept indefinitely. |
| Order drafts (extracted and corrected fields, statuses, approver ids) | 24 months after closing. | The business record of the order as reviewed. |
| Audit history | Same as its draft: kept while the draft exists, removed only with it. Personal values inside `details_json` follow the originals' window through redaction (`"[redacted]"`), never by deleting events. | Append-only by design; it must never outlive or under-live its order. |
| Open orders (`received` … `approved`) | Never purged automatically; listed for staff after 30 days idle. | An open order is live work. |
| Scheduled file backups (`/data/backups/frontdesk/`) | 30 days. | Restore window; old copies hold personal data, and redaction does not reach existing backups. |
| Fly volume snapshots | 14 days during the pilot, 5 afterwards unless the owner chooses otherwise. | Disaster recovery for the whole volume. |

Rules for any future implementation (a separate, reviewed change after
approval): dry run by default, counts-only output, an explicit `--confirm`,
one audit event per redacted or removed order, and no timer without the
owner's written approval.

## Role configuration

Set on the server only (Fly secrets or environment), comma-separated Clerk
**user ids** (never emails, never tokens). Placeholders shown:

```bash
fly secrets set CNSTRUCT_ADMIN_IDS="user_<staff1>,user_<staff2>" CNSTRUCT_FRONTDESK_EDITOR_IDS="user_<staff2>" CNSTRUCT_FRONTDESK_APPROVER_IDS="user_<staff1>"
```

* A Front Desk user must also be on `CNSTRUCT_ADMIN_IDS` (the routes are under
  `/api/v1/admin`). Admins on neither Front Desk list get 403.
* Approvers can also edit. Editors can take in and edit only.
* The service key (`CNSTRUCT_SERVICE_KEY`) acts as an editor, never an
  approver. Local dev without Clerk acts as both.
* Changes take effect on the next request; removing an id revokes access.
* **Owner-only pilot:** `CNSTRUCT_FRONTDESK_APPROVER_IDS` = the owner's single
  id (equal to `CNSTRUCT_ADMIN_IDS`), with `CNSTRUCT_FRONTDESK_EDITOR_IDS`,
  `CNSTRUCT_SERVICE_KEY` and `CNSTRUCT_DEV_OPEN` all unset. No other user and
  no service principal can reach Front Desk.

## Enabling (owner decision — owner-only pilot active since 2026-11-12)

`CNSTRUCT_FRONTDESK_ENABLED` is unset by default; with it unset no Front Desk
route is registered and no `frontdesk.db` is created. Production has run the
**owner-only pilot** since 2026-11-12: the flag is set on `cnstruct-pro-api`
with the owner-only role configuration above. Retention is still the proposal
above, not active. Any user beyond the owner is a separate owner decision.
Scheduled backups start with the flag (see above). Turn off:
`fly secrets unset -a cnstruct-pro-api CNSTRUCT_FRONTDESK_ENABLED`.
Markup has its own switch on top of this one (see "Marked copies (Markup)").
The Pinnacle adapter remains a dry-run mock regardless of this flag.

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
* Retention is proposed, not enforced: all Front Desk data is kept until the
  owner approves a policy.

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

## Reading what an RFQ says (email facts, OCR, AI page reader)

Front Desk reads three layers of an incoming RFQ. Every value is an unapproved suggestion with the
line or page it came from, and stays a review flag until a person confirms or edits it.

1. **The email itself** (`rfq_facts.py`, automatic, no model): the customer company from the original
   sender's signature (only with a company suffix or a match to the sender's email domain), a signature
   phone (cell first, never a fax), the job site written under a `Project:` line (kept as
   `project.site_address`, never as a delivery address), and requested counts from sentences
   ("11 rebar cages", "Bollard (7)") or from a line on an attached sheet ("11 cages total").
2. **Scanned PDFs** (`attachment_reader.ocr_pdf`, automatic, free): a PDF with no text layer is read with
   PRO's existing Tesseract OCR. Status `ocr`; the text is shown (`text_excerpt`) but never parsed into
   fields or items.
3. **AI page reader** (`attachment_reader.read_pdf`, off by default): each attachment page goes through
   PRO's Claude client with a document-reading prompt and is stored in `attachment_readings`. Empty
   fields may receive a suggestion (provenance method `ai`). No takeoff code is called.

Counts and per-assembly quantities are separate everywhere (`requested_counts` vs. callouts /
`reinforcement[].qty` with `per`). Nothing is multiplied, no item is created from a drawing, and no
total is computed.

### Automatic reading: jobs, budget, dedup (`read_jobs.py`)

`CNSTRUCT_FRONTDESK_AI_READ`: unset = off (start route answers 503); `manual` = a signed-in person
starts a read per draft; `auto` = each NEW draft the Gmail poller creates is also queued. A background
thread does the reading; the poller itself never calls the model, and a duplicate message, a thread
reply or a skipped Google notice never queues a read.

- **Pages:** at most 8 per draft. Pages are ranked from free signals (text layer, file name, sheet size):
  RFQ forms, cage detail sheets, bar schedules and pages with bar callouts first. Pages not chosen are
  stored in `ai_read.pages_not_read` with the reason and flagged (`ai_pages_not_read`); a person can
  choose pages and read again. Only the first 40 pages of a file are examined.
- **Budget:** `CNSTRUCT_FRONTDESK_AI_DAILY_USD` (default 3.00), checked before any page is sent, using
  `CNSTRUCT_FRONTDESK_AI_EST_PAGE_USD` (default 0.10). Actual cost is recorded per job from token counts
  (`..._USD_PER_MTOK_IN` / `_OUT`, default 4 / 20). Over budget, pages stay unread and are flagged.
- **Dedup:** one stored reading per (attachment SHA-256, page, reading configuration) in `fd_page_reads`.
  The same file in another email, or a retry, reuses it at no cost; "Read again" (`force`) does not.
- **States** (`fd_read_jobs`): queued, reading, completed, needs_review, failed. One queued or running
  read per draft. A read interrupted by a restart is closed as failed at startup; its finished pages stay
  stored, so a retry pays only for the rest.
- **Large sheets** (longer side over 24 in): read scaled down to one image, marked `reduced_resolution`
  and flagged (`ai_large_sheet`) so the reviewer checks the sheet or uses Send to PRO Takeoff.
- **Routes:** `GET /orders/{id}/ai-read` (latest job, plan, estimated cost, today's budget; no model
  call) and `POST /orders/{id}/ai-read` (`confirmed`, optional `force` and `pages`).
- Audit events `ai_read_queued` and `attachments_read` record counts, tokens and cost only.
