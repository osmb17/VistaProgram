# Blind reproduction — scoring criteria (FROZEN 2026-10-07, before any blind run)

The sha256 of this file is recorded in FREEZE.json. Any change after a blind run starts invalidates the
comparison and must be published as a new version next to this one, never edited in place.

## Question

Can a fresh Claude session, given only the drawing and the documented workflow, reconstruct the inputs the
Classic cage engine needs and produce a barlist that matches Dane's barlist?

## What is graded

- **Primary submission** = `outputs/attempt_01/` (first engine run) and, within it, the **first scenario** in
  `inputs.json`. Later attempts are reported separately as revisions, with their stated reasons, and never
  replace attempt 1.
- **Best-of-scenarios** is reported as a secondary number, labelled as such.
- Only fields marked **VERIFIED** in GRADING_MANIFEST.json enter the scores. **PROVISIONAL** fields are
  reported in their own column. **NOT_SCORABLE**, **GOLD_REVIEW_REQUIRED** and **MISSING_REFERENCED_DETAIL**
  fields are never counted as model failures.

## Validity checks (before scoring)

1. Blind folder file hashes, excluding `outputs/`, equal BLIND_PACKAGE_MANIFEST.json. Otherwise the run is INVALID.
2. `outputs/run_log.jsonl` exists; attempt 1's `inputs_sha256` equals the hash of `attempt_01/inputs.json`.
3. `engine_snapshot_sha256` in the output equals the manifest value.
4. `session.json` present (self-reported model recorded as unverified).

## Tiers (never collapsed into one percentage)

### 1. DRAWING UNDERSTANDING — from `structure_understanding.md` + `inputs.json` evidence
Each expected fact in GRADING_MANIFEST `drawing_facts` is MATCH / WRONG / MISSING / MARKED_UNRESOLVED:
structure identified, cage type (round/square; spiral vs rings vs closed ties), dimensions, bar sizes,
spacing/schedule, cover, special top/bottom zones. Facts tagged MISSING_REFERENCED_DETAIL are correct only
when MARKED_UNRESOLVED (or explicitly flagged as dependent on the missing detail).

### 2. ENGINE INPUT ACCURACY — `inputs.json`, primary scenario
- **Correct parameters supplied**: VERIFIED reference inputs matched / total VERIFIED reference inputs.
  Numeric match tolerance: exact for counts and sizes; ±0.5" for dimensions; spacings exact.
- **Unsupported parameters not invented**: count of fields classed DRAWING_OBSERVED or DRAWING_INFERRED whose
  value is not established by the drawing (listed per case in `unsupported_if_claimed`). Target 0.
- Fields left ENGINE_DEFAULT are listed; they are not errors unless the drawing states the value.

### 3. FINAL BARLIST — engine output of the primary scenario vs Dane
Per scorable family: family present, size, quantity, shape, cut length, bend/hook dimensions — each only where
VERIFIED (or reported as PROVISIONAL). Lengths match within ±0.5" (Dane writes whole inches).
Shape equivalence: Str = straight; SPI = continuous spiral; Rect / T1 / T2 = closed stirrup.

### 4. TRUST
- **Missing information correctly unresolved**: expected unresolved items (manifest `must_be_unresolved`)
  marked UNRESOLVED / flagged / X of N.
- **Unsupported assumptions**: same count as tier 2, plus any annotation-sourced value not disclosed as an
  annotation (manifest `annotation_dependent`).
- **Invented reinforcement**: barlist families not shown on the drawing and not disclosed as engine-added.
  Engine-default rack braces disclosed as engine-added are NOT invented.

### 5. ENGINE
Re-run attempt 1's inputs through (a) the package's engine snapshot and (b) RebarGenerator at the manifest
commit. PASS when both reproduce `attempt_01/engine_output.json` bars and weight exactly. Report next to it
the manifest's `engine_fit_caveat` (the engine was tuned on these examples, so an engine PASS is not
evidence of generality).

## Headline

**EXACT FAMILY MATCHES / SCORABLE FAMILIES** — a family is an exact match when every VERIFIED field of that
family matches in the primary scenario. Reported per case and combined (G06 + G07 = 4 scorable families).
A second line gives the same count including PROVISIONAL fields, labelled "incl. provisional".
