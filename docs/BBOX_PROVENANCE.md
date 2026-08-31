# Drawing provenance: where row bboxes come from and where they go

Track B5.5. Why only some barlist rows can be highlighted on the sheet.

## The finding, in one line

The bbox is **not lost in merge or reconciliation**. It is never produced:
the model answers `row_bbox: null` for most callouts under the archetype
prompt. Everything downstream of extraction already preserves it correctly.

## Measured

Final-row `BBox` coverage per regression run, ordered by date:

| Run | Coverage |
|---|---|
| `regressfeb27` | 0 / 96 (feature not yet present) |
| `regress_mar06_simple` … `regress_mar21_simple` | **90–100%** |
| `regress_mar22_all` | 49 / 150 (33%) |
| `regress_mar24_all` … `regress_mar26_all` | 25–32% |
| `regress_caltrans_params_v1` (Jun) | 26 / 118 (22%) |
| `cnstruct_jobs` (mixed, Mar–Aug) | 83 / 140 (59%) |

A sharp cliff between Mar 21 and Mar 22, then a flat ~30%.

Two measurements identify the cause:

1. **Cached VLM responses** (`out/llm_exact_cache`, 377 files containing the
   field): **401** real `row_bbox` arrays against **625** explicit `null`s.
   The model declines the box ~61% of the time.

2. **The same job across runs** produces *different callouts*, not the same
   callouts minus a field. `Cambria.WWTP.cushman.aeration.blower.layout`:

   ```
   Mar 09  6 rows, 6 boxes   evidence_text "6 #5 top mat"
   Mar 24  8 rows, 0 boxes   evidence_text "#5 AT 12\"o.c. E.W."
   ```

   Different row count, different evidence text. This is a different
   extraction, not a dropped column.

The mechanism is the prompt. The legacy prompt
(`prompts_bar_takeoff.py:2987`) spends ten lines on a `=== BOUNDING BOX ===`
section with minimum box sizes and "err on the side of LARGER boxes". The
archetype prompt now in use (`prompts_bar_takeoff_archetypes.py:84`) spends
one soft line:

> `row_bbox` should cover the full text group for the callout when visible.
> If not visible, use null.

## The path, verified lossless

```
VLM callout {row_bbox}
  ↓  dict(callout) at every rewrite            rebar_calculator.py:3337-3720
  ↓  _merge_callout_with_candidate             bar_takeoff.py:817
  ↓  bar_row.setdefault("row_bbox", ...)       rebar_calculator.py:4160
  ↓  _parse_row_bbox(bar["row_bbox"])          bar_takeoff.py:2061
  ↓  BarRecord.bbox_xywh → "BBox"              export.py:341
```

Every callout rewrite in the calculator is a shallow copy, so no field is
dropped. `tests/test_bbox_provenance.py` pins each hop.

Independent check: of 1150 final rows lacking a `BBox`, **0** had a
recoverable box in their own `SourceEvidenceJson`. There is no stranded
provenance to rescue.

## Merge rules (already implemented, now pinned by tests)

| Case | Behaviour |
|---|---|
| One contributor has a box | Preserved (`bar_takeoff.py:817`) |
| Both have the same box | Preserved unchanged |
| Contributors disagree | The primary's box wins, by the merge's existing source-priority order. Never averaged, unioned, or reassigned by arrival order. Both boxes survive in `source_evidence`. |
| Row synthesized by the solver | No box. A shop extra appears on no drawing; a box would claim a location that does not exist. |

## Multiple evidence regions (Task 5)

**Already representable — no schema change needed.** `SourceEvidence`
(`schema.py:109`) carries `source_kind`, `text` and `bbox_xywh` per entry, a
list of them rides on every row, and it is already exported as
`SourceEvidenceJson`. A multi-region overlay would read that column. Adding
an `evidence_regions` field would duplicate it.

## Deliberately not done

- **Copying a structure bbox onto its bar rows.** Rows recovered by
  `_recover_legend_rows_from_upstream` (`bar_takeoff.py:1285`) inherit a
  structure whose `bbox_xywh` is often known. That box is the structure's
  extent, not the callout's location. Drawing it as a row highlight would be
  the audit.json mistake with a different source.
- **A `source_evidence` → `bbox_xywh` fallback on the final record.** Measured
  benefit on the current corpus: 0 rows. The merge already lifts a
  contributor's box before the record is built.

## What would actually move the number

Restoring the legacy prompt's bounding-box section in the archetype prompt.
The Mar 6–21 runs show what that path achieves on the same corpus: 90–100%
rather than ~30%. That is an extraction-side change and was out of scope for
B5.5.
