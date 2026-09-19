# Repair #5 — preserve schedule evidence outside fabrication output

Repair #5 is complete. The frozen Repair #4 behavior and expectations are preserved.

## Result

Schedule review evidence is captured after Repair #4 and before solver/calculator/conversion steps can omit it. The run-level exporter writes it to:

- `audit.json` under `schedule_review_evidence` (the existing accessible audit artifact).
- `schedule_review_evidence.csv`, a separate evidence-only file.

Every captured review record has `record_type: schedule_review_evidence` and `eligible_for_fabrication: false`. No BarRecord is created from this channel. Evidence is not added to barlist totals, trust/risk scores, measurement summaries, recovery ranking, deduplication or correction capture.

The calculator still rejects the same ineligible inputs. No structure dimensions, physical identity, quantity, cut length or eligibility are fabricated to make a row calculable.

## Exact scope

Production files:

| File | Change |
|---|---|
| `src/schedule_review.py` | New 79-line snapshot/CSV helper |
| `src/bar_takeoff.py` | +8 lines: optional review sink and one capture call |
| `src/pipeline.py` | +7/-1 lines: collect evidence from all four extraction call sites and pass it to export |
| `src/export.py` | +5 lines: optional review data in audit JSON and companion CSV |

New tests: `tests/test_schedule_review_evidence.py` (five tests).

Exact production patch: `docs/repair5/production.diff`. Audit: `docs/repair5/ast_audit.json`.

The review sink is per run and independent of which regional/whole-page bar result wins. Repeated observations are retained with distinct run-local review IDs, not deduplicated or treated as physical instance IDs. Capture deep-copies the data, preserving raw rows, callouts, ambiguity/conflict flags, original structure references/dimensions, image source, page, job and the Repair #3 frame chain. It does not transform bare evidence into guessed page coordinates.

Capture includes unresolved vector row units, review/unassigned schedule observations, schedule observations without usable structure dimensions, and unresolved schedule scope where no row is available. A collapsed multiline row remains one unresolved source unit; it is not split into invented bar rows.

## Failing-before evidence

The new integration regression runs the actual pipeline handoff, actual calculator guard, and actual exporter, with upstream model/vector responses controlled by fixtures.

Before the patch:

- Repair #4 preserves mark 101, quantity 12, with empty structure dimensions.
- Calculator returns no bar rows.
- `audit.json` has no schedule review evidence.
- Test fails: **“Schedule evidence disappeared when the real calculator emitted no bars.”**

After the patch, the same calculator result remains empty, while the observation is present in both review exports and marked ineligible for fabrication.

## Regression results

**465 tests passed, 6 warnings in 3.98 seconds**: the frozen 460 plus five new tests.

All **31 Repair #4 tests remain unchanged and passing**. No Repair #4 regression occurred and no baseline expectation was modified.

The five new tests cover:

1. Actual calculator omission followed by preserved audit/CSV export.
2. Collapsed row retention through the no-structures early return.
3. Immutable snapshots, repeated marks, separate observations and crop-frame ancestry.
4. Existing BarRecord/barlist quantity remains unchanged; unresolved evidence never becomes a bar or bar-review dashboard row.
5. No-evidence behavior and clearing stale review CSV contents on an empty rerun.

One new test initially failed because its fixture supplied integer quantity 2 to the existing string-only BarRecord field. The fixture was corrected to `'2'`; production/schema behavior and existing expectations were not changed.

Warnings: five existing PyMuPDF/SWIG deprecations, plus an existing pandas `fillna` downcasting warning in export measurement code newly exercised by the isolation test. No warnings were suppressed.

The final suite is the Repair #4 report's full 460-test command with `tests/test_schedule_review_evidence.py` added.

## Frozen-baseline proof

- `schedule_recovery.py` and `schedule_table_extractor.py` are byte-for-byte unchanged from frozen Repair #4.
- All three Repair #4 test files are byte-for-byte unchanged.
- The deterministic calculator is byte-for-byte unchanged.
- Removing only the explicit Repair #5 review parameter/collection/capture/export plumbing yields ASTs identical to the frozen versions of `bar_takeoff.py`, `pipeline.py` and `export.py`.
- Thus schedule eligibility, completeness detection, association, physical identity safety, ambiguity preservation, conflict handling, bounded recovery and existing calculation remain unchanged.
- `git diff --check` passes.
- All 19 frozen PDF hashes still match.

## SB3126 saved-evidence check

The existing frozen vector table outputs were passed through actual Repair #4 completeness handling, new review capture and actual export. No extraction/model replay or live OCR was used. A 72-DPI render of the real PDF established the audit image frame only.

| Metric | Frozen Repair #4 | Repair #5 |
|---|---:|---:|
| Unresolved vector row units | 1 | 1 |
| Fabrication rows | 0 | 0 |
| Exported schedule review records | 0 | 1 |
| Exported review entries | 0 | 1 |

The exported entry contains the original multiline raw cells and unresolved reasons. It is explicitly not eligible for fabrication.

Proof artifacts: `docs/repair5/sb3126_comparison.json`, `sb3126_audit.json`, and `sb3126_review_evidence.csv`. The comparison is evidence-transport validation, not a fabrication benchmark.

## Costs and remaining limitations

- No added model stage, live model calls, model tokens or API cost.
- Additional local memory copies and audit output scale with preserved evidence; production latency/storage overhead was not benchmarked.
- SB3126 parsing remains unresolved. No verified fabrication-accuracy improvement is claimed.
- Ambiguous/repeated observations intentionally remain review evidence; this repair does not resolve global physical identity or deduplicate review observations.
- Review artifacts are separate JSON/CSV output. No new estimator-review UI was introduced.
- Direct callers of `extract_bar_takeoff` can provide the optional review sink; pipeline.run supplies it at every existing call site. The existing `(bar_records, page_map)` return contract is unchanged.
- Existing fabrication/bar-review output behavior is unchanged; the new evidence representation does not reclassify existing BarRecords.

The verified improvement is that previously disappearing schedule evidence now survives in review/audit output while staying out of fabrication rows.
