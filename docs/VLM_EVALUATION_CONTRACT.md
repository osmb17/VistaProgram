# Offline VLM Evaluation Contract (v2)

This contract governs evaluation only. It does not change extraction, labels,
retrieval, or the calculator.

## Evaluation Units

- Case: the benchmark PDF/example, identified by manifest input filename stem.
- Page: the source PDF page; a page-context call may actually contain a crop.
- Call: one saved request, with immutable call ID, lane, and response artifacts.
- Expected row: an existing label CSV row, referenced by zero-based row index.
- Predicted row: one call response JSON location, identified by call ID + pointer.
- Final row: a separate final barlist row, referenced by zero-based CSV index.
- Evaluation set: explicitly selected calls for a page and disjoint expected-row
  scope. A case's expected rows and calls may not be scored in multiple sets.

## Lane Contract

Whole-page/structure-crop/remediation responses expose candidate bar observations.
Schedule responses expose bar_mark (singular); legend responses expose bar_marks.
Whole-page, structure-crop, remediation, and legend lanes can score BarSize,
Quantity, BarMark, and Spacing. The current schedule prompt only requests
BarSize, Quantity, and BarMark, so a stray spacing key is NOT scoreable.
Fields are scored ONLY where an
independent eligibility annotation says that field is drawing_visible and the
expected CSV actually states a valid value. JSON-key presence never establishes
eligibility. A predicted missing value for an eligible field is an error.

params:* calls are inventoried as parameter extraction, present but unscored:
there is no parameter-truth contract yet. Discovery/page-map/region-map/reference
calls are routing-only. Unrecognized calls remain visible with an exclusion reason.

## Selection and Truth Sidecar

Optional CLI --eligibility points to a version-2 JSON document:

```json
{
  "version": 2,
  "cases": {
    "example": {
      "label_sha256": "SHA256 of unchanged label CSV",
      "sets": [{
        "id": "page-1", "page": 1, "expected_rows": [0],
        "scope_complete": true,
        "calls": [{"call_id": "saved-call-directory", "role": "primary",
                   "response_sha256": "SHA256 of response_raw.txt"}],
        "fields": {"0": {
          "BarSize": {"status": "drawing_visible", "evidence": "source sheet/callout reference"},
          "Quantity": {"status": "computed_downstream"},
          "BarMark": {"status": "not_represented"},
          "Spacing": {"status": "eligibility_unresolved"}
        }}
      }]
    }
  }
}
```

The sidecar annotates existing truth; it never supplies replacement expected
values. Other statuses are ambiguous and eligibility_unresolved. Missing or
insufficient annotations default to eligibility_unresolved, not drawing_visible.
scope_complete asserts that the expected rows exhaust the selected calls' target
scope; otherwise extra predictions cannot be interpreted as false positives.

Each set has one primary call. Additional calls must be explicit supplements or
replacements. A replacement declares replaces:[call_id,...] and superseded calls
are excluded. No automatic merging across calls or attempts is allowed. Explicit
row_aliases can identify the same observation across complementary calls; aliases
must reference equal field values within the set. Otherwise duplicate emitted rows
remain separate predictions and can be penalized as extras: identical fields alone
do not prove two physical bars are the same.

row_aliases is a mapping from duplicate prediction ID to canonical prediction ID.
Each ID is call_id:/structures/0/rebar_callouts/0 (or a flat-row JSON pointer).
Within-call aliases and chained aliases are rejected. The sidecar is an explicit
independent assertion of identity, not an evaluator-generated value-based merge.
For complementary sets with different lane capabilities, only the intersection
of supported fields is scoreable. Split scopes when more precise support exists.

Without a sidecar, one row-producing call can be inventoried as a provisional
set, but no final-barlist field is presumed drawing-visible. Multiple calls remain
selection_unresolved. Zero-label cases remain in draft case accounting, including
extra counts when a single call is identifiable. An empty transcription is not
automatically a verified negative case.

## Matching and Metrics

Matching uses only eligible expected fields. Unique equal marks take precedence;
remaining candidates use one-to-one minimum-cost assignment. Equal-cost global
alternatives are reported ambiguous. Rows with no eligible fields are unscored,
not missing. Fields lacking scope/observability do not enter PRF denominators.

row_match_precision/recall/f1 measure association, never semantic correctness.
complete_row_exact_rate measures rows where all eligible fields match, divided by
eligible expected rows. complete_row_precision/recall/f1 penalize incorrect,
missing, ambiguous, and extra rows. The obsolete row_f1 name is removed. A clean
negative with complete scope scores association/exactness as 1; a negative with
extras scores 0. Field PRF is null when no truth value exists for that field.

Verified and draft CSV/JSON outputs remain distinct. A mixed-verification set is
not scored in either bucket: verification_scope_unresolved. Explicit disjoint
sets may isolate verified and draft scope. Gold with zero verified rows always
reports insufficient_verified_gold. Case/call counts include unscored scopes.

## Downstream Attribution

EvidenceText similarity never proves a drop, addition, or identity. Optional
lineage metadata must bind the label, final CSV, and source responses by SHA256,
identify source predicted-row IDs and final CSV indices one-to-one, and explicitly
record drops, additions, or synthesis. Without it attribution is unresolved.
Marks and all eligible fields participate in correctness. Wrong reads may be
vlm_wrong but do not become downstream_added. Causal coverage counts only explicit
lineage-supported outcomes, separate from raw correctness and raw Vision metrics.

The optional case-level lineage object has final_sha256, source_sha256 (a mapping
of every selected call ID to response hash), and lists named links, dropped,
added, synthesized. Each event requires nonblank evidence. links entries carry
prediction_id and final_row; dropped entries carry prediction_id; added entries
carry final_row; synthesized entries carry final_row and source_rule. Final-row
indices are zero-based. Conflicting or stale lineage is rejected as a unit.
These events must come from independently defensible traces, never text matching.

## Offline Evidence and Readiness

Use raw response JSON directly where available; do not score a repaired parsed
file in place of malformed raw output. Parsed-only historical calls are inventory
only, marked missing_raw_response, and cannot be scored or baseline-ready. Artifact digests,
cache flags, truncation, missing files, and unknown scope are reported. All output
must go outside source artifact/label/sidecar paths. No API imports or requests.

Readiness requires complete selected scope, eligible fields for nonempty truth,
valid selected responses, complete uncached capture and run configuration, and
no unresolved case/set contract. No-gold is a separate limitation: draft metrics
must remain explicitly provisional. Existing historical transcriptions without
observability annotations do not become measurable merely by upgrading the code.

## Output and CLI

Run python -m src.vlm_eval with --run-dir, --baseline-manifest, --labels-dir,
--out, and optionally --eligibility. --out is required and must be new/empty and
outside input paths. Exit 0 means the selected raw scope is baseline-ready;
exit 2 means diagnostic reports were written but the readiness gate failed
(or, for invalid CLI inputs, no replay was run).

vlm_eval_cases.json is shared inventory, not a precision denominator. It retains
all calls, raw/normalized rows, response failures, selection reasons, set metrics,
and separate downstream attribution. Missing responses are counted separately
from malformed responses. A malformed container is never a clean negative.
CSV row records contain case/set/page identifiers and a JSON row cell preserving
raw values, normalized values, field eligibility, and association status.

Bucket summary micro metrics pool only measurable, disjoint sets in that bucket.
Macro metrics first pool measurable sets within each case, then average cases;
unmeasurable cases are retained with null metrics and explicit support counts.
Field PRF uses eligible expected values: incorrect/missing/ambiguous values are
false negatives; incorrect stated predictions and stated extras are false
positives only for fields with truth support. Ambiguous rows receive no exact
credit. Unsupported fields have null PRF, not zero. A complete-row exact score
means exact over eligible fields ONLY, not all fabrication attributes.

The evaluator does not verify sidecar annotations, signed-off labels, source
image interpretation, or historical raw-capture fidelity. Missing observability,
provenance, or artifacts must be resolved independently; evaluation does not
generate those facts. Parameter accuracy remains outside this bar-row contract.
