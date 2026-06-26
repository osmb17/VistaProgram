# CNSTRUCT — Session Handoff

**Date:** 2026-06-10  
**Repos:** `vistasteelkey-ctrl/VistaProgram` + `vistasteelkey-ctrl/RebarGenerator` (both private)

---

## What This Project Is

Two repos, one product called **CNSTRUCT**:

- **RebarGenerator** — deterministic rule engine. Takes structure geometry as inputs (pipe diameter, wall height, span, etc.) and outputs a fabricator-ready rebar barlist: bar mark, size, qty, cut length, bend type, A/B/C/D dimensions. Caltrans standard plan compliant. Deployed on Streamlit Community Cloud. 474 tests passing.

- **VistaProgram** — PDF extraction pipeline. Ingests structural drawing PDFs, uses Claude Vision to extract rebar schedules and callouts, outputs `barlist.csv` and a review dashboard. Primary metric: `macro_qty_size_f1` in regression.

The product vision: **VistaProgram becomes the PDF intake layer for RebarGenerator**. Claude Vision extracts governing parameters from a drawing → rule engine produces the barlist deterministically. PDF → parametric → barlist.

---

## What Was Done This Session

### 1. Major architectural fix — `caltrans_params`

**Problem:** The headwall F1 was plateauing at ~0.67. Root cause: the parametric dispatcher was trying to parse dimension strings to find pipe diameter (`D_in`) but the dimensions dict had `{length, width, thickness}` where `width` was wall thickness and `thickness` was wall height — no pipe diameter field. Solver never fired.

**Fix implemented in two files:**

`src/prompts_bar_takeoff.py` — Added mandatory `caltrans_params` instruction to the D89A headwall rules section. Claude is now explicitly told to output:
```json
"caltrans_params": {
  "plan_code": "D89A",
  "L_ft": 8,
  "D_in": 36,
  "H_in": 71
}
```
as a structured field in the structure dict. Updated Example 20 to show this.

`src/parametric_dispatcher.py` — Added `_PLAN_CODE_ALIASES` dict (maps "D89A" → "CALTRANS_D89A"), `_normalize_plan_code()`, and a `caltrans_params` check at the top of the dispatch loop. When present, bypasses all fragile string parsing and fires `solve_by_code("CALTRANS_D89A", {L_ft, D_in, H_in})` directly at confidence=1.0.

**Smoke tested:** Both 8ft/36in (11 rows) and 10ft/48in (11 rows) headwall cases fire the parametric solver correctly.

**Committed:** `ba7bd52` — "parametric: caltrans_params direct solver dispatch for D89A headwall"

### 2. Repo housekeeping
- VistaProgram pushed to `vistasteelkey-ctrl/VistaProgram` (private)
- RebarGenerator README rewritten — professional, tree-style layout, structure type table
- `VISION.md` written to VistaProgram — product vision and technical strategy
- `TASKS.md` written to RebarGenerator — full prioritized task list

### 3. API key fix
The `ANTHROPIC_API_KEY` in `~/.zshrc` had two duplicate entries, one missing the closing quote and one with a trailing space+newline. This caused `httpcore.LocalProtocolError: Illegal header value` on every API call. Fixed — old key revoked, new key set cleanly.

---

## Immediate Next Step

**Run the headwall regression:**

```bash
cd ~/VistaSteel/VistaProgram
source .venv/bin/activate
python -m src.cli regress \
  --gold-dir "data/gold/clean_examples" \
  --out "out/regress_caltrans_params_v1"
```

Expected: F1 jumps from ~0.67 toward 1.0 on headwall cases. This validates the entire parametric dispatch architecture.

---

## Key Files

| File | Purpose |
|---|---|
| `src/parametric_dispatcher.py` | Bridges Vision extraction → parametric solver. NEW this session. |
| `src/prompts_bar_takeoff.py` | Claude extraction prompts. Added `caltrans_params` instruction. |
| `src/parametric_plans.py` | Solver registry — `solve_by_code()`, `match_standard_plan()` |
| `src/caltrans_headwall.py` | D89A headwall solver — 11 bar rows, Dane-validated |
| `src/regression.py` | Regression scorer — `macro_qty_size_f1` is primary metric |
| `VISION.md` | Product vision and build order |
| `TASKS.md` (RebarGenerator) | Full prioritized task list |

---

## Pending Work (Priority Order)

1. **Run headwall regression** → validate F1 improvement
2. **D84/D85 wingwall** — review rules in RebarGenerator, confirm against 2025 standard plan
3. **Page classifier** — lightweight classifier to route pages to the right solver before extraction
4. **Review dashboard** — web UI for flagged extractions, feeds data flywheel
5. **cnstruct.io website** — Next.js landing page + Stripe + Clerk (Dane owns the domain)
6. **Desktop app** — replace Streamlit with React + Tauri, downloadable after subscription

---

## Product Strategy

Three tiers:
- **Standard** — RebarGenerator: type dimensions manually, instant barlist. Shippable now.
- **Pro** — VistaProgram: upload PDF, AI extracts params, barlist auto-generates.
- **Enterprise** — bulk processing: upload full Caltrans drawing set, get complete barlist.

Competitors: Beam AI outputs rebar in pounds (not a barlist), Ferra does structural steel shapes (different market entirely). Nobody does Caltrans CIP structure barlist generation. WSDOT Barlist is end-of-life with no replacement.

The moat: Caltrans rule tables validated by Dane Rios (PE, rebar expert) + growing labeled drawing dataset. Not replicable quickly.
