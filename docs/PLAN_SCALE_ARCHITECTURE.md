# Drawing scale architecture (Track B4)

How the plan workspace knows what a page measures, and what it would take to
support a sheet whose details are drawn at different scales.

## The unit chain

Three spaces, and one conversion that is easy to get wrong:

```
PAGE space  ──(× inchesPerPagePx)──>  real-world inches
   ▲
   │ pixels of the rendered PNG (canonical; see lib/planCoords)
   │
PAPER space ──(× 72)──> PDF points
```

A stated architectural scale is defined against **paper**: `1/4" = 1'-0"` means
a quarter inch *on the sheet* is a foot in the world. Canonical page space is
**pixels**. Converting between them needs the page's pixels-per-paper-inch:

```
pxPerPaperInch      = width_px / (width_pt / 72)
inchesPerPagePx     = scaleFactor / pxPerPaperInch      # scaleFactor = 48 for 1/4"=1'
scaleFactor         = inchesPerPagePx × pxPerPaperInch  # the inverse
```

**pxPerPaperInch is measured per page, never assumed.** `render_pdf_to_pages`
raises DPI for small pages, and `_enhance_low_dpi_page` can replace a page
with an upscaled image at different pixel dimensions. A hardcoded 300 would
silently mis-scale exactly the sheets that needed the bump. It is served by
`GET /api/v1/jobs/{id}/pages/{page}/info`.

Two-point calibration needs none of this — it measures page pixels against a
stated real length directly — which is why it remains the fallback whenever
paper size is unavailable.

## Scale sources and trust

| Source | Status | Produced by |
|---|---|---|
| `manual_calibration` | confirmed | two clicks on a known dimension (B1) |
| `manual_scale_entry` | confirmed | user picks/types a scale (B4) |
| `pdf_metadata` | suggested | read from the document — not yet implemented |
| `ai_detected` | suggested | model reads the sheet — **not implemented** |

`status` is **derived from the source server-side** (`JobStore.CONFIRMED_SOURCES`),
so no client can label its own guess "confirmed".

The rule that protects the estimator, enforced in the store rather than the UI:

> A *suggested* scale never overwrites a *confirmed* one.

The write returns `{ok: false, skipped_reason}` rather than an error — declining
is normal behaviour, not a failure. Humans override anything; a machine may
refine another machine's guess.

## What AI detection will need (not built)

The storage, the API contract and the trust rules already accept
`ai_detected`. A detector would only need to:

1. read a scale from the title block / scale bar,
2. `PUT .../calibration/{page}` with `source: "ai_detected"`, a `scale_factor`
   and a `confidence`,
3. leave every confirmed page alone — the store already guarantees this.

The UI already renders `Source: AI detected · unconfirmed · 83%` in amber and
distinguishes it from a human scale. No schema change, no new endpoint.

## Multiple details at different scales on one sheet

**Investigated; deliberately not built.** Today scale is per *page*, which is
correct for plan sheets and for the current corpus (the mined Vista shop
drawings carry one governing scale per sheet, with details noted separately).

It is genuinely wrong for a detail sheet where `1/2" = 1'-0"` sections sit
beside `3" = 1'-0"` blowups. Building it now would add a region system the
corpus cannot yet justify — but the model is already shaped so it can arrive
without a rewrite:

**Required shape when it lands**

1. **A scale region is a markup.** `type: 'scale_region'`, geometry = the
   existing page-space rectangle, `metadata: {scaleFactor, label, source,
   confidence}`. It persists in `job_markups` with no migration, and inherits
   selection, deletion and page isolation for free.

2. **Resolution becomes a lookup, not a field.** Everywhere that reads
   `calibration` today would call:

   ```
   scaleAt(page, point) -> the smallest scale_region containing the point,
                           else the page scale, else null
   ```

   Smallest-wins handles a blowup nested inside a plan view. This is the only
   structural change, and it is confined to one function because takeoff values
   are already recomputed from `(geometry, calibration)` on every render —
   nothing caches a scaled number.

3. **Takeoff objects resolve at their centroid**, recorded on the object as
   `metadata.scaleRegionId` so a result can explain which scale produced it.
   An object spanning two regions is ambiguous and should be review-flagged
   rather than silently averaged.

4. **The viewer shows region boundaries** only while a scale tool is active,
   so the drawing stays dominant.

**Trigger to build it:** the first real sheet in the corpus with two drawn
scales and takeoffs needed from both. Until then, per-page scale plus a clearly
displayed source is the honest model, and a mis-scaled detail is visible
(`Scale: 1/4" = 1'-0"` in the corner) rather than hidden.
