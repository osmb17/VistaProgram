# Baseline-20 gold labelling

20 PDFs selected for **diagnostic coverage**, not statistical significance. The
goal is that when the baseline reports a number, the failure is attributable to
a named condition (dense sheet, poor scan, multi-structure page) rather than to
"the corpus".

## The boundary that matters

`data/gold/labeled20/*.gold.csv` are **transcriptions of the detailer's
barlist**, positionally reconstructed from the `expected_pdf`. That PDF is a
human answer — a real fabricator/detailer barlist — so transcribing it is
legitimate ground truth, the same basis as RebarGenerator's `g2_gold` fixtures.

**Nothing here was produced by reading an input drawing and deciding what it
means.** That would manufacture gold from a model's interpretation, and the
regression would then measure agreement-with-Claude rather than accuracy.

Every file is written `review_status=unverified_transcription`. **A file is not
gold until a detailer signs each row off.** The scorer will happily read a draft;
the discipline has to come from this workflow.

## Files

| Path | What it is |
|---|---|
| `baseline20.csv` | the selection: input, expected, target gold path, coverage axes, and why each was chosen |
| `transcribe.py` | expected barlist PDF -> draft gold CSV |
| `verify.py` | independent cross-check of a draft against its source PDF |
| `data/gold/labeled20/*.gold.csv` | the drafts |

## Why the transcriber is positional

PyMuPDF's flat `get_text()` returns the aSa fabricator table **column-major** —
every Item#, then every Qty, then every Size. Read in order it pairs the wrong
quantity with the wrong size, silently. Two further traps, both found by
building this and both now handled:

1. **The aSa table is printed rotated 90 degrees.** Columns advance in y, rows
   in x, and reading order is reversed. Detected geometrically and corrected by
   swapping *and mirroring* the axes.
2. **Column alignment is mixed.** Item#/Mult/Qty/Total Qty are right-aligned;
   Size/Grade and Length are left-aligned. Neither header-centre distance nor
   edge matching works, so columns are assigned by **gap-midpoint spans**.

`Total Qty` (= Mult x Qty) is the transcribed quantity, because that is what the
shop fabricates. `Qty` is preserved in the description, and `verify.py`
re-checks the multiplication on every row.

## Workflow

```bash
python3 tools/goldlabel/transcribe.py --manifest tools/goldlabel/baseline20.csv
python3 tools/goldlabel/verify.py
```

`verify.py` deliberately does **not** reuse the transcriber's parsing — a
verifier sharing the extractor's assumptions only confirms its bugs. It checks
qty/size presence in the source text, mark presence, mark *recall*, real bar
sizes, positive integer quantities, and the aSa `Mult x Qty == Total Qty`
arithmetic. Non-zero exit on any hard error.

## Detailer sign-off

For each row: confirm `Quantity`, `BarSize`, `BarMark` against the sheet; resolve
anything in `ambiguity`; then set `review_status=verified` and fill
`reviewed_by` / `reviewed_on`. Leave a row unverified rather than guessing —
`verify.py` counts unverified rows and will keep reporting them.

**Do not "fix" the source.** Where the detailer's sheet contradicts itself,
transcribe it verbatim and note it, exactly as `g2_gold/README.md` does. Tests
must not contort formulas to fit an anomaly.

## Wiring into regression

`regression._extract_expected_signatures()` already prefers a sibling
`.gold.csv` over regex-scraping the expected PDF, and reads `Quantity`,
`BarSize`, `BarMark`. **No scorer change is needed** — place the verified CSV
next to the expected PDF as `<expected_stem>.gold.csv`, or point a manifest at
these paths.

Until sign-off, keep them in `data/gold/labeled20/` so a draft cannot be picked
up as gold by accident.
