# Cnstruct – Milestone 1 (Dual-mode: Region-first + Whole-page fallback)

**Milestone 1 goal:** Identify all *rebar-related structures* mentioned on plan PDFs (slab/wall/footing/beam/column/etc.) and export a structured list.

This repo implements:
- (Region-first):** Proposing text regions using keyword hits + word bboxes, crop those regions, then call Claude Vision to extract structures
- (Whole-page fallback):** if region extraction is insufficient, run a full-page sweep
- Outputs:
  - `structures.csv`
  - `review_queue.csv`
  - `audit.json` (trace for debugging)
  - rendered page images in `out/<job>/pages/`

## Setup (Mac)
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Add API key
# edit .env and paste:
# ANTHROPIC_API_KEY=sk-ant-...
```

## Run
Page numbers are **1-indexed**.
```bash
python -m src.cli run --pdf "/path/to/input.pdf" --out "./out/job1" --job-id "JOB1" --pages "1-5"
```

If PDF is scanned, add `--ocr`:
```bash
python -m src.cli run --pdf "/path/to/scanned.pdf" --out "./out/job2" --job-id "JOB2" --pages "1-5" --ocr
```

## Notes
- Region proposal is keyword-driven and easy to tune: see `src/keywords.py` and `src/region_propose.py`.
- Claude prompts are in `src/prompts.py`.
- This is Milestone 1 only (structure identification). Bar sizes/quantities are Milestone 2+.

### Rate-limit tuning (429)
If you run large regressions, you can reduce 429 spikes with these env vars:

```bash
export VISTA_MIN_REQUEST_INTERVAL_SECONDS=0.8
export VISTA_ANTHROPIC_CLIENT_RETRIES=0
```

- `VISTA_MIN_REQUEST_INTERVAL_SECONDS`: minimum spacing between Claude requests.
- `VISTA_ANTHROPIC_CLIENT_RETRIES`: Anthropic SDK internal retries (we already do app-level retries).

## Local Web App (Upload + Run + Review)
Use the built-in local web UI if you want a simple interface without changing pipeline architecture.

Run:
```bash
python -m src.cli web --host 127.0.0.1 --port 8080
```

Then open:
```text
http://127.0.0.1:8080
```

What it does:
- Upload one PDF
- Run the existing pipeline synchronously
- Save outputs under `out/web_jobs/<job_id>/`
- Show quick links to `barlist.csv`, `structures.csv`, `review_queue.csv`, `interactive_report.html`, `audit.json`
