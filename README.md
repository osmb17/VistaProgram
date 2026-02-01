# Vista Steel – Milestone 1 (Dual-mode: Region-first + Whole-page fallback)

**Milestone 1 goal:** Identify all *rebar-related structures* mentioned on plan PDFs (slab/wall/footing/beam/column/etc.) and export a structured list.

This repo implements:
- **Option 2 (Region-first):** propose text regions using keyword hits + word bboxes, crop those regions, then call Claude Vision to extract structures
- **Option 1 (Whole-page fallback):** if region extraction is insufficient, run a full-page sweep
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

### Add API key (recommended)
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
