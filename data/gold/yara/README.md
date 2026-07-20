# Yara Port Hueneme — the matched gold pair

The canonical **input → output** example for the `rect_vault` (catch basin)
archetype, and the spec for its future template.

| File | What it is | Status |
|---|---|---|
| `yara_params.json` | The ~12 parameters + penetration list read off the bid drawings (GAI S-001/S-002), as a `rect_vault` schema instance with per-value evidence views | drawing-verified via tile transcription |
| `dane_barlist_TRANSCRIBED_UNVERIFIED.csv` | Dane Rios' hand-produced barlist for this exact job (Vista form, 6-4-26), transcribed from scan | **UNVERIFIED — several cells low confidence; Dane must correct before this becomes scoreable gold** |

Source documents (not in repo):
- Input: `Structural Dwgs - Yara Port Hueneme Stormwater Valve.pdf`
- Output: `New Folder With Items/yaraoutput.pdf` (field sketch), `yaraoutput2.pdf` (Vista form)

## Why this pair matters

Dane read ~a dozen values off the drawing (all captured in
`yara_params.json`) and produced 9 member groups / 400+ bars — **four of the
groups (standees, wall spreaders, drain supports, opening trim) appear
nowhere on the drawings.** They are shop conventions. This pair is the proof
that the system must be parameter-extraction + deterministic template, not
bar-reading.

## Path to scoreable gold

1. Dane corrects the CSV (that correction is itself a flywheel event).
2. Rename to `dane_barlist.gold.csv`.
3. The catch-basin template (pending `docs/DANE_QUESTIONS.md`) gets an
   `ArchetypeCase` in `src/archetype_eval.py` pointing at it.
