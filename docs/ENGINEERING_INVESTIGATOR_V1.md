# Engineering Investigator V1

A bounded, deterministic investigation of every cage read on a page, between the model's
extraction and the deterministic cage engines. It does what a careful detailer does with an
unfamiliar sheet: look at everything the PDF holds, test the cage against its own geometry,
and turn every contradiction into a specific question. It never rewrites an engineering
value and never releases a cut.

## Data flow

```
PDF ─┬─ render → model reads (per region / whole page)      [unchanged]
     ├─ PDF comments (pdf_comments.read_pdf_comments)       author, date, position
     └─ text layer (cage_investigator._span_evidence)       font, rotated position
                         │
page-level cage pass (src/page_cage_pass.py)
  1. associate_cage_views          one cage per detail across every pass   [#26/#27]
  2. collect_page_evidence         text layer + comments + model reads → evidence list
  3. enrich_cage_reads             corrupted/missing diameter → single typed diameter as an
                                   UNKNOWN candidate ("possible override"); runs UNRESOLVED
  4. apply_parametric_solvers      deterministic circular / rectangular engines  [unchanged]
  5. investigate_solved            fixed checks over each cage's own contract
  6. apply_findings_to_rows        questions onto affected rows; severe → engineering_conflict
                         │
barlist.csv (reasons) · engine_review.json (investigation_questions) · cage_investigation.json
```

Evidence items: `{id, kind: text_layer | pdf_comment | model_read, page, text, location,
authority, uncertainty, attributes}`. Findings: `{check, severity, field, structure_ref,
statement, question, evidence[], rows[]}`.

## Checks (V1)

| Check | Severity | Fires when |
|---|---|---|
| `bar_longer_than_concrete` | impossible | printed straight vertical > concrete depth (no hook/bend printed) |
| `comment_revises_printed_value` | conflict | a PDF comment explicitly replaces the printed length |
| `cage_does_not_fit` / `verticals_too_close` | impossible / unusual | diameter less 2×cover leaves no hoop / bars closer than 2 db |
| `ring_count_mismatch` / `ring_count_derived` | conflict / unusual | ring row ≠ schedule / count derived from zones, not printed |
| `ties_below_verticals` | conflict | the printed or commented vertical ends above the lowest tie |
| `hook_note_vs_lap` | conflict | notes print 90/135/180° tie hooks but the estimate adds a placeholder lap |
| `duplicate_family` / `family_restated_outside_cage` | conflict | a family twice in one cage / a cage-like generic structure repeats a cage family |
| `diameter_from_typed_text` / `diameter_text_disagrees` / `diameter_text_ambiguous` | unusual / conflict | typed diameter used as candidate / contradicts a read / several on the page |
| `corrupted_cad_text` | info | drawn text such as `ddedit`, `%%c`, placeholders |
| `shop_default_braces` | info | braces come from the shop standard |

`impossible` and `conflict` withhold an otherwise-released row under `engineering_conflict`
(in `derived_recalc.WITHHELD_CUT_LENGTH_TOKENS`, so Accept / Revise / exports keep it withheld).

## Bounds

`MAX_STEPS = 12` per page; each step is a pure function; `model_calls` is always 0.
`VISTA_CAGE_INVESTIGATOR=full | evidence | off` (default `full`). No AI reasoning step in V1:
anything the checks cannot settle is a question for the detailer.

## Results (recorded production reads, no model calls)

Pole base, three uploads of one PDF, real pipeline replayed from each job's recorded calls.
A = main (PRO v24), C = evidence only, D = full investigator.

| | structures | rows | family recall | qty accuracy | evidence surfaced | released cuts |
|---|---|---|---|---|---|---|
| A, uploads 1–2 | 1 | 3 | 1.0 | 1.0 | 6/9 | 0 |
| A, upload 3 | 1 refused | 0 | 0.67 | 0.0 | 5/9 | 0 |
| C, all | 1 | 3 | 1.0 | 1.0 | 7/9 | 0 |
| D, all | 1 | 3 | 1.0 | 1.0 | 9/9 | 0 |

Generalization (8 recorded cages: 3 drilled piers, 2 rectangular, 3 probes): no row changed,
nothing newly withheld, no conflict raised; one `info` per cage (shop braces).

## Known limits

* Ring checks need a `ring_schedule`; spacing-only rings (`ring_spacing_in`) and rectangular
  ties are not yet placed, so those steps report `skipped`.
* The typed-diameter search is page-wide: a sheet with two cages and one typed diameter would
  offer it to both unreadable reads (each still withheld and questioned).
* Comment-to-cage matching is textual (the printed value the comment rejects), not spatial.
* No model step: a question the evidence cannot settle stays a question.
