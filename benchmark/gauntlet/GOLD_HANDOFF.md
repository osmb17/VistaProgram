# Producing a Gauntlet gold fixture from paired PDFs

For a session running **on the machine that holds the drawings** (VistaSteel),
to produce gold the cloud gauntlet can score. Nothing in this workflow uploads,
commits or prints drawing content.

## What you need per case

Two PDFs and the knowledge of how they pair:

| | |
|---|---|
| **drawing** | the engineering drawing the pipeline is given as input |
| **barlist** | Dane's estimator barlist for that same structure |
| **pairing** | which drawing page(s) correspond to which barlist page(s), and how you know |

A case with only one of the two is **not a gold case**. The drawing alone has no
answer key; the barlist alone has nothing to score against.

## Step 1 — worksheet

```bash
python3 -m benchmark.gauntlet.ingest_gold template --csv > ucsb_pole.csv
```

Write **one row per reinforcement family** — one bar size + shape + role group,
as the estimator grouped them, not one row per piece. Columns:

**Required.** `family_id` (`F01`, `F02`, …), `label`, `size` (`#3`–`#18`), `qty`
(the estimator's count, a positive integer), `shape`, `evidence` (quote what on
the sheet establishes the family), `origin`, `scorable`, `drawing_page`,
`barlist_page` (1-based).

**Optional, and empty means "not on the sheet" — never a default.** `mark`,
`length` (`5-6`, `9-0 1/2`), `legs` (`A=1-0;B=2-5`), `spacing` (inches, a bare
number), `mat` (`top`/`bottom`/`side`/`both`), `direction`, `drawing_ref`,
`barlist_row`, `allowance_bars`, `allowance_why`, `note`.

Plus `ucsb_pole.meta.json` beside it:

```json
{"case_id": "G12_ucsb_pole_base",
 "quality": "C_PROVISIONAL",
 "source": "<barlist PDF file name>",
 "drawing_source": "<drawing PDF file name>",
 "barlist_source": "<barlist PDF file name>",
 "pairing": "<which pages pair, and how you confirmed it>",
 "transcribed": "<YYYY-MM-DD, by whom, from text layer or image, verified by whom>"}
```

File **names** only — never page text, never a bar table.

### `origin` — keep the estimator's own steel separate

| value | meaning |
|---|---|
| `DRAWING` | every bar in the family is drawn or called out |
| `ESTIMATOR_ALLOWANCE` | the drawing does not show it; the estimator added it (shop rack bars, bury bars, a 1–3 bar cushion) |
| `DRAWING_PLUS_ALLOWANCE` | drawn family whose count the estimator padded |

The last two require `allowance_bars` and `allowance_why`. The ingester then
forces the family out of the primary score (`row_scoring: NOT_ON_INPUT`) or
demotes just its `qty`, so **an estimator allowance can never be recorded as a
drawing-extraction miss.** This is the one judgment the tool will not make for
you: if you are unsure whether bars are drawn, say `DRAWING_PLUS_ALLOWANCE` and
explain, or leave the case out.

### `scorable` — what the INPUT DRAWING establishes

A space-separated subset of
`family mark size qty spacing mat direction shape legs length`, or `all`.

Name a dimension **only** if the drawing the pipeline is given establishes it.
Everything else is recorded and shown, never scored — a detailer's leg split,
company mark numbering, or a count that follows an estimator convention belongs
outside `scorable`. Over-naming here manufactures false failures; it is the
most common way a gold file goes wrong.

## Step 2 — build and validate

```bash
python3 -m benchmark.gauntlet.ingest_gold build ucsb_pole.csv \
    -o benchmark/gauntlet/gold/G12_ucsb_pole_base.private.json --paired
```

`--paired` additionally demands page provenance on every family. Exit 0 means
compatible with `score.py`; anything else prints each problem with the row
named and **writes nothing**. The tool never fills a missing value in.

It prints a summary that is safe to paste into a PR or a chat: case id, quality,
family count, families by origin, how many fields are scorable per dimension,
drawing bar count, allowance bars, and the page numbers touched.

## Step 3 — register the case

`.private.json` is already gitignored (`benchmark/gauntlet/**/*.private.json`).
Add the case to **`benchmark/gauntlet/manifest.private.json`** (also gitignored;
`common.manifest_path()` prefers it when present), following the G06 entry:

```json
{"case_id": "G12_ucsb_pole_base",
 "title": "<short, no drawing facts>",
 "family": "round_cage", "tier": 2, "role": "real-world cage",
 "input": "<path to the drawing PDF under data/gold/...>",
 "expected_source": "<path to the barlist PDF>",
 "gold": "benchmark/gauntlet/gold/G12_ucsb_pole_base.private.json",
 "gold_quality": "C_PROVISIONAL",
 "modes": ["VISTA_E2E", "ENGINE_CEILING"],
 "scorable": ["family", "size", "qty", "shape", "length"],
 "phase": "REAL_WORLD",
 "caveats": ["<no answer-bearing text here - the public manifest is in git>"]}
```

If the case ever needs a public manifest entry, sanitize it the way G06/G07 are:
no drawing facts, no inputs, no answer-bearing caveats.

## Step 4 — baseline

```bash
python3 -m benchmark.gauntlet.run --case G12_ucsb_pole_base --mode ENGINE_CEILING
```

`ENGINE_CEILING` and replays of cached reads cost nothing. `VISTA_E2E` calls a
paid model — get explicit approval first.

## Rules

1. **Never invent gold.** A number you cannot point at on a sheet does not go in.
   A missing family is better than a guessed one; the validator is built to
   refuse rather than fill in.
2. **Quality honestly.** `C_PROVISIONAL` for a transcription nobody has checked;
   `B_RULES_CONFIRMED` only once Dane has confirmed the count/length rules;
   `A_RECONCILED` only when the line weights sum to the sheet's stated weight —
   put that arithmetic in `reconciliation`.
3. **Nothing confidential leaves the machine.** No PDFs, no page text, no bar
   tables in git, PR bodies, logs or chat. File names, counts and page numbers
   are fine. `data/*` and `*.private.json` are gitignored — keep gold there.
4. **Transcribe, do not derive.** Copy what is printed. If a length is only
   obtainable by arithmetic, say so in `evidence` and leave it out of `scorable`.
