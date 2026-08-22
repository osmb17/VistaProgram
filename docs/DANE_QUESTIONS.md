# Open Questions & Needs — Vista takeoff automation

**To:** Dane Rios  ·  **From:** Oswaldo + Waldo (the AI assistant)  ·  **Updated:** 2026-07-08

**How to answer:** reply inline under each numbered item — a sentence or a
formula is enough. Every answer becomes a permanent rule in RebarGenerator,
locked by a regression test against your own gold barlists, and reused on
every future job of that structure type. Nothing here gets guessed: where we
don't have your answer, the software flags the row for review instead.

**Context in one paragraph:** we're teaching the system to do what you did on
the Yara Port Hueneme vault — read a dozen values off the bid drawings, then
*compute* the full barlist including the bars nobody draws (standees,
spreaders, supports, trim). The math engine is RebarGenerator (your app). The
questions below are the conventions only you can confirm.

**Attachments to review:**
- `data/gold/yara/yara_params.json` — the 12 parameters we read off the Yara drawings
- `data/gold/yara/dane_barlist_TRANSCRIBED_UNVERIFIED.csv` — our transcription
  of your handwritten Yara barlist (3 rows low-confidence — please correct)

---

## The 14 open decisions (checklist)

Every question below distills to one of these. Answer these fourteen and the
engine stops guessing. Fill-in blanks with the supporting engine-vs-gold
numbers live in `DANE_SESSION_SHEET.md`; the detail behind each lives in the
lettered sections of this document.

**Counting rules**
1. **Q1 — The "+1 each end" rule.** Yara and 1.s3 counts run above `span ÷ spacing + 1`; SB3126 lands exactly on it. What is the rule, and what makes it change? *(§A, §B)*
2. **Q2 — Wall horizontals.** Yara #6@12 EF computes ~24 rows; barlist shows 33 + 33. Extra rows at footing/roof zones, or a per-wall rule? *(§A)*
3. **Q3 — Vertical leg length.** Yara verts are 7'-6" (1'-6" foot + 6'-0" leg) on a 4'-9" wall. What sets the 6'-0" — roof lap, projection, or stock length? *(§A)*

**Shop extras that appear on no drawing**
4. **Q4 — Standees.** Yara 15 #5 × 6-0; SB3126 45 #4 × 3-7 on a ~4'-0" × ~5'-0" grid. Is that grid standard, and what sets height and bar size? *(§A, §B)*
5. **Q5 — Wall spreaders.** Yara 40 #5 × 2-0. Rule per sf of wall, or per N verticals? Is 2-0 tied to the 18" wall? *(§A)*
6. **Q6 — Drain support.** Yara 25 #8 × 8-6. What member is this, and what drives quantity and size? *(§A)*
7. **Q7 — Opening trim.** Yara 40 #8 × 10-0 straight. Is 40 the Detail-2 tally across all penetrations, and why straight stock rather than hooked? *(§A)*
8. **Q8 — Bury bars.** SB3126 5 #5 × 32-4 under the slab mat. When does a job get bury bars, and how many? *(§B)*

**Hooks & bends**
9. **Q9 — Pad mats into a thickened edge.** Do mats always hook when the section shows a thickened edge? What sets the return length, and what generates the 2 #4 footing pair each way? *(§B)*
10. **Q10 — U-bar returns.** Yara mat legs 2-0, wall-horiz legs 3-6. Class-B lap of the mating bar, standard hook return, or fixed shop values by size? *(§A)*
11. **Q11 — Section conflict on Yara.** Sec A-A says #6@12 horiz, Sec B-B says #8@12; you used #6. Different wall, drawing error, or superseded? *(§A)*

**Cages**
12. **Q12 — Vertical length.** Gold is 4-6 for a 5-0 hole (depth − 6"?); engine computes depth + embed. Which is the rule? *(§C)*
13. **Q13 — Rings and rack braces.** Always follow the drawing's ring size (#5)? When does a cage get a rack brace (2 #4, 1-0/2-5/1-0), and is 2-5 the ring OD? *(§C)*

**Scoring target**
14. **Q14 — Verify the transcription.** Confirm or correct `data/gold/yara/dane_barlist_TRANSCRIBED_UNVERIFIED.csv` (9 lines, 3 marked low-confidence). Corrections here become the official scoring target. *(attachments above)*

## A. Catch basin / rectangular vault (Yara job — highest value)

Geometry we read from the drawings: outside 13'-2" × 7'-0", walls 1'-6",
interior 10'-2" × 4'-0", floor ~1'-0" thick, top EL 0'-1" → bottom EL −4'-8"
(≈4'-9" overall), floor mat #8@10" T&B EW, wall verts #8@10" EF, wall horiz
#6@12" EF, cover 3" typ.

A **DRAFT catch-basin template now exists in RebarGenerator** using
placeholder conventions — every row it emits is review-flagged until you
confirm or correct these:

| # | Item | Drawing says | Your barlist shows | Draft assumes (flagged) | Question |
|---|---|---|---|---|---|
| A1 | Bottom mat transverse qty | #8@10" over 13'-2" → ~17/layer, 34 T&B | **46** × 11'-0" | 17/layer × 2 | What gets 34→46? Roof mat in same line? end extras? different rounding? |
| A2 | Bottom mat longitudinal | across 7'-0" → ~9/layer, ~20 T&B; box is 13'-2" | **28** × 18'-0", leg B=**14'-0"** | 9/layer × 2; B=13'-2" | Where do the extra ~8 come from? Is B = box length + lap? |
| A3 | U-bar hook returns | — | mat legs **2'-0"**; wall-horiz legs **3'-6"** | those exact values as defaults | Are these class-B laps of the mating bar (per S-001 table), standard hook returns, or shop values by bar size? |
| A4 | Wall verticals | #8@10" EF, wall height ≈4'-9" | **125** × 7'-6" (1'-6" foot + **6'-0"** leg) | perimeter/10" both faces; leg = height + foot | Exact counting rule (corners? +1 per face per wall?), and why is the leg 6'-0" on a 4'-9" wall — roof lap? |
| A5 | Wall horizontals | #6@12" EF | **33** long + **33** short | rows = H/12+1 per face | What produces 33 (≈24 by our math) — footing/roof-zone rows? |
| A6 | Size conflict | Sec A-A says **#6**@12" horiz; Sec B-B says **#8**@12" | you used #6 | flags the conflict for review | Was #8 a different wall / an error / superseded? |
| A7 | Standees | not drawn | **15 #5** × 6'-0" Type 27 (legs 1-6/1-0/1-0/1-0/1-6) | none emitted (stub) | Rule? (1 per N sf of top mat? rows @ N ft o.c.?) Legs fixed or slab-driven? |
| A8 | Wall spreaders | not drawn | **40 #5** × 2'-0" (1-0/0-6/0-6) | none emitted (stub) | Rule? (per sf of wall? per N verts?) Is 2'-0" tied to the 18" wall? |
| A9 | Drain support | not drawn | **25 #8** × 8'-6" (Type 3?) | none emitted (stub) | What is this bar and what drives its qty/size/legs? |
| A10 | Opening trim | Detail 2 rule on dwg | **40 #8** × 10'-0" straight (+ a "32 #8 8-0" line on the sketch) | none emitted (stub) | Is 40 the Detail-2 tally (interrupted/2 each side each direction, min 1) across all penetrations? Why straight 10'-0" stock instead of hooked-to-match? |
| A11 | Roof | grating spans top, 4" seats | (in bottom-mat lines?) | no separate roof mat | Did this job have a roof slab mat, or do the mat lines cover everything horizontal? |
| A12 | Transcription check | — | — | — | Please correct `dane_barlist_TRANSCRIBED_UNVERIFIED.csv` (3 rows marked low-confidence). Corrected file becomes the regression gold. |

## B. Equipment pad (engine F1 0.00 vs your 1.s3 gold)

*Re-verified 2026-07-08 against current RebarGenerator — the gap exists
upstream, so fixes land in RebarGenerator first, then re-vendor.*

13. **Bent vs straight mats.** Your 1.s3 gold mat bars are U-bars (0-10
    returns) into the thickened edge; the template emits straight bars.
    Rule: when the section shows a footing/thickened edge, mats always hook
    down? Return length rule?
14. **Qty +2.** Gold shows 6 & 10 where extent/spacing gives 4 & 8. Is the
    rule count+1 each end?
15. **Footing bars mk402/403 (2 #4 each, 2-0 legs).** What generates these
    two extra groups?

## C. Drilled shaft cage (engine F1 0.29 vs gold — also upstream)

16. **Vert length.** Gold = 4'-6" for a 5'-0" hole (depth − 6"?); engine does
    depth + embed. What's the rule?
17. **Ring size.** Engine hardcodes #4 rings; drawing/gold say #5. Confirm
    ring size should follow the callout.
18. **Rack brace — 2 #4 (1-0/2-5/1-0).** When does a cage get one, and how
    is it sized (2-5 ≈ ring OD?)?
19. **Ring bend type.** Should rings be stamped T3 (ring w/ lap) so the
    bend-dimension gate can validate their legs?

## D. Wingwall (deltas found when adopting current RebarGenerator)

20. **Stirrup size.** June rules: **#4** footing stirrups for H≤24 (step to
    #5 at H≥26). Current RebarGenerator emits **#5 at H=18**. Tests now lock
    RG's behavior — confirm the all-#5 (or lower step) rule is intended.
21. **Load-case decoupling (FYI, locked).** RG selects B3-1 A/B/C steel by
    the `load_case` input only; the wingwall letter is geometry. Flag if that
    redesign is not final.
22. **Hand-sheet deviations (from the June gold work) still marked "Dane
    re-verifying":** A4 distribution count (sheet 32 vs formula 20); A1/A2
    row-1 D-bar sheet values vs the B-3+18 formula; Type-13 c-bar interior
    bend legs (lengths are firm; legs were best-effort).

---

## Empirical evidence from Vista shop drawings (mined, verify with Dane)

`tools/mine_shop_drawings.py` reads the barlist table out of Vista's own shop
drawings (weight-sum validated against the sheet's stated total). First mined
sheet — **SB3126 P1, Bella Vista Low Water Crossing** (detailer llw, 10,315
lbs, slab 21-8 x 32-4, parse = 100.0% of stated weight):

| Relates to | SB3126 shows | Implied rule candidate |
|---|---|---|
| A7 / B standees | TOP SUPPORT: 9 × #2 × 21-8; STANDEES: 9×5 = **45 #4 × 3-7, mk 422** | 9 runs across 32-4 → **~4'-0" o.c.**; 5 standees per run over 21-8 → **~5'-0" o.c.** (span/spacing+1 both ways) |
| A10-adjacent | BURY BARS: 5 × #5 × 32-4 (slab) | ~1 per ~5' of slab width? |
| B14 counting | #10@6 BOTT TRANSV = 66 over 32-4; #5@12 = 23 over 21-8; #5@12 = 34 over 32-4 | all exactly **span/spacing + 1** |
| Pad/curb dowels | #6@18 CURB DWLS: 2×15 = 30 × 2-11, mk 623 | dowels @18 o.c. per curb |

Ask Dane: "is this your standard?" — one job is a precedent, not a rule
(standee height 3-7 presumably tracks slab thickness). Every additional Vista
shop drawing pulled from Box refines these for free — run the miner on it.

## E. Operational needs (Oswaldo, not Dane)

- **GLM bake-off:** get a Z.ai API key → `pip install openai`, set
  `GLM_API_KEY`, then `python -m src.glm_probe <sample images>` (step 1), and
  `VISTA_LLM_PROVIDER=glm` on a regression run (step 2). Use
  **non-confidential drawings only** for the hosted probe.
- **Start the flywheel:** after any pipeline run, have the reviewer edit a
  copy of `barlist.csv`, then
  `python -m src.correction_capture ingest-review --job <id> --original <orig> --reviewed <edited> --by DR`.
  Every edit becomes training data; ~200 accumulated pairs unlock
  fine-tuning experiments (~$10 each).
- **Desktop app:** the bend-dimension gate is in RebarGenerator source
  (`e82fe51`) but reaches the installed app only after a sidecar rebuild
  (`cd desktop && ./build-app.sh`).
- **Push RebarGenerator** commit(s) to the remote when ready (nothing pushed
  by the assistant).
- **Template roadmap data:** a ranked list of past jobs by structure type
  (even rough) tells us which archetype templates to build next.
