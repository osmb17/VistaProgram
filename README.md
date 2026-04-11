# Cnstruct — Rebar Estimator

Extracts rebar schedules from structural drawing PDFs using Claude Vision. Upload a plan set, get back a structured barlist with quantities, bar sizes, cut lengths, and an interactive viewer that highlights each bar's location in the drawing.

---

## Setup (one-time, Mac)

Python 3.11 is required. Older interpreters, especially 3.9, can trigger noisy
Pylance/Pyright errors and dependency import failures even when the code parses.

```bash
# If python3.11 is not installed yet:
brew install python@3.11

# 1. Create virtualenv and install dependencies
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
pip install -r requirements.txt

# 2. Add your Anthropic API key
cp .env.example .env          # or create .env manually
# edit .env and set:
# ANTHROPIC_API_KEY=sk-ant-...
```

### Verify everything is working

```bash
python -m src.cli preflight
```

This checks your API key, DNS, and model reachability before you waste time on a failed run.

---

## ▶ Running the app (start here)

```bash
source .venv/bin/activate
python -m src.cli web
```

Open **http://127.0.0.1:8080** in your browser.

- Drag & drop (or click to upload) any structural drawing PDF
- Hit **Run Estimation** — the job starts immediately in the background
- You're taken to a live status page with a spinner and elapsed-time counter
- When done, the page automatically reloads and shows all output files
- All recent jobs are listed in the left sidebar

**Options** (all optional — defaults work for most drawings):

```bash
python -m src.cli web \
  --port 8080 \
  --model claude-sonnet-4-5-20250929 \
  --dpi 300 \
  --out-root out/web_jobs
```

---

## What it produces

| File | Description |
|------|-------------|
| `barlist_interactive.html` | **Main output.** Two-panel viewer: table on the left, drawing on the right. Click any row to highlight its source location. |
| `barlist.csv` | Raw barlist — importable into Excel, estimating software, etc. |
| `structures.csv` | Per-structure breakdown of all extracted callouts. |
| `review_queue.csv` | Bars flagged for manual review (LLM uncertainty, unusual callouts). |
| `audit.json` | Full LLM response trace for debugging. |
| `pages/page_NNN.png` | Rendered page images used by the interactive viewer. |

### Interactive Barlist viewer

The `barlist_interactive.html` file is self-contained (no server needed — open directly in a browser).

- **Left panel:** Full barlist table with Mark, Qty, Size, Bend type, dimensions (A/B/G), Spacing, Location, and Cut lengths
- **Right panel:** The original drawing page, rendered at full quality
- **Click any row** to jump to that bar's callout in the drawing — a black highlight box pulses around the exact text the LLM read
- **Keyboard nav:** Arrow Up/Down to step through bars one by one
- **Zoom:** `+` / `−` buttons or Ctrl+scroll
- **Multi-page drawings:** Page switcher buttons appear automatically when the drawing spans multiple pages
- **Structure groups:** Bars are grouped by structure (slab, footing, wall, etc.) with a gray divider row

---

## CLI — single PDF (no web UI)

If you prefer the terminal over the browser:

```bash
source .venv/bin/activate

python -m src.cli run \
  --pdf "/path/to/drawing.pdf" \
  --out "./out/my_job" \
  --job-id "my_job" \
  --pages "1-5"
```

Page numbers are **1-indexed**. Omit `--pages` to process all pages.

```bash
# Scanned/image-only PDF — force OCR
python -m src.cli run \
  --pdf "/path/to/scanned.pdf" \
  --out "./out/scan_job" \
  --job-id "scan_job" \
  --ocr

# Higher DPI for dense drawings (default is 300)
python -m src.cli run \
  --pdf drawing.pdf --out ./out/job1 --job-id job1 \
  --dpi 400

# Specific pages only
python -m src.cli run \
  --pdf drawing.pdf --out ./out/job1 --job-id job1 \
  --pages "1,3,5-7"
```

---

## Stitch — combine multiple jobs into one barlist

Useful when a plan set spans multiple PDFs or you ran pages in batches.

```bash
python -m src.cli stitch \
  --jobs out/job_sheet1 out/job_sheet2 out/job_sheet3 \
  --out out/combined \
  --job-id "Full Plan Set"
```

Produces a single `barlist_interactive.html` with all bars and pages merged, page numbers re-indexed so they don't collide.

---

## Regression testing

Used to benchmark accuracy against known-good gold barlists.

```bash
# Run full regression and tag it
./run_regression.sh mar09

# Or call the CLI directly
python -m src.cli regress \
  --gold-dir data/gold/clean_examples \
  --manifest data/gold/clean_examples/pair_manifest_simple.csv \
  --out out/regress_mar09_simple \
  --model claude-sonnet-4-5-20250929

# Extended examples (confirmed pairs only)
python -m src.cli regress \
  --gold-dir data/gold/clean_examples \
  --manifest data/gold/clean_examples/pair_manifest_extended.csv \
  --out out/regress_mar09_extended \
  --pair-status confirmed

# One combined clean-input suite
python -m src.cli regress \
  --gold-dir data/gold/clean_examples \
  --out out/regress_mar09_clean \
  --pair-status confirmed

# Include candidate pairs too
EXT_PAIR_STATUS=confirmed,candidate ./run_regression.sh mar09
```

Key metric: **`macro_qty_size_f1`** — harmonic mean of precision and recall over `(qty, bar_size)` pairs matched against gold. Higher is better. Baseline: ~0.77+.

### Build retrieval memory from reviewed jobs + gold cases

```bash
python3 scripts/build_retrieval_corpus.py \
  --db out/cnstruct/cnstruct.db \
  --gold-dir data/gold/clean_examples \
  --out out/retrieval/structure_archetype_corpus.jsonl
```

When `out/retrieval/structure_archetype_corpus.jsonl` exists, bar takeoff will use it as
retrieval guidance for similar structure archetypes.

---

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `ANTHROPIC_API_KEY` | *(required)* | Your Anthropic API key |
| `VISTA_PROMPT_PROFILE` | `stable` | Prompt set to use. `stable` = proven baseline. `latest` = experimental. |
| `VISTA_ENABLE_REGION_SPLIT` | `0` | Set to `1` to enable region-cropping extraction mode. |
| `VISTA_MEMORY_CORPUS_PATH` | `out/retrieval/structure_archetype_corpus.jsonl` | Retrieval corpus used to inject similar reviewed structures into bar takeoff prompts. |
| `VISTA_LLM_EXACT_CACHE` | `1` | Enable exact-result cache keyed by prompt hash + image hash. |
| `VISTA_LLM_CACHE_DIR` | `out/llm_exact_cache` | Cross-job cache location for parsed LLM responses. |

```bash
# Use experimental prompts for testing
export VISTA_PROMPT_PROFILE=latest

# Force stable baseline
export VISTA_PROMPT_PROFILE=stable
```

---

## Project structure

```
src/
  cli.py                  # Entry point — all subcommands
  webapp.py               # Local web UI (drag & drop, async jobs, status polling)
  pipeline.py             # Main extraction pipeline
  rebar_calculator.py     # Bar quantity/length calculations
  prompts_bar_takeoff.py  # LLM prompts for bar extraction
  export_html_barlist.py  # Interactive barlist HTML generator
  regression.py           # Regression benchmark runner
  cnstruct_api.py         # FastAPI production backend (see Advanced section)
  cnstruct_worker.py      # RQ background worker
  cnstruct_queue.py       # Queue abstraction (Redis or in-process)
  cnstruct_store.py       # SQLite metadata store
  keywords.py             # Region-proposal keyword list
  region_propose.py       # Text-region cropping logic
  llm_claude.py           # Anthropic API wrapper
  schema.py               # Output data models
data/
  gold/
    clean_examples/       # Shared clean drawing inputs + manifests
    barlistexpected/      # Shared expected gold PDFs / .gold.csv files
    simple_examples.left/ # Legacy pre-clean input/expected bundle (backup)
    extended_examples.left/ # Legacy pre-clean input/expected bundle (backup)
out/                      # All job outputs (gitignored)
run_regression.sh         # Convenience wrapper for regression runs
```

---

## Advanced: Production API (Redis + FastAPI)

> **You almost certainly don't need this.** The web app (`python -m src.cli web`) handles everything including background jobs and multiple concurrent uploads. Only consider this if you're deploying to a server for multi-user access.

The FastAPI backend adds a Redis job queue and SQLite metadata store. It runs on **port 8081** (not 8080).

```bash
# Terminal 1 — start Redis
brew services start redis

# Terminal 2 — start worker
python -m src.cli worker \
  --redis-url redis://127.0.0.1:6379/0 \
  --queue-name cnstruct

# Terminal 3 — start API
python -m src.cli api \
  --host 127.0.0.1 \
  --port 8081 \
  --out-root out/cnstruct_jobs \
  --db out/cnstruct/cnstruct.db \
  --redis-url redis://127.0.0.1:6379/0 \
  --queue-name cnstruct
```

Open **http://127.0.0.1:8081**

API endpoints: `POST /api/v1/jobs/upload`, `GET /api/v1/jobs/{job_id}`, `GET /api/v1/jobs/{job_id}/artifacts`, `GET /api/v1/jobs/{job_id}/download/{name}`, `POST /api/v1/chat`, `POST /api/v1/addendum/diff`
