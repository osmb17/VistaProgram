# Dane session sheet — conventions that unblock the auto-barlist

*One sitting, ~45 minutes. Every answer here converts a pinned failing test
into a correct engine template the same week. Write answers in the blanks —
short phrases are enough; "depends" answers should say what it depends on.
Full technical context lives in DANE_QUESTIONS.md; this sheet is just the
decisions.*

**How to read the evidence lines:** "engine" = what our deterministic
template computes today from the drawing's dimensions. "you" = your actual
barlist for that job. The gap is the rule we're missing.

---

## Part 1 — Counting rules (10 min, unlocks the most)

**Q1. The +1 each end question.** On the Yara vault and the 1.s3 pad, your
counts run higher than `span ÷ spacing + 1`:
- pad mats: extent/spacing gives 4 & 8 → you show **6 & 10**
- Yara wall verts @10" both faces: perimeter math gives ~100 → you show **125**
- Yara floor mat: ~32 & ~18 → you show **46 & 28**

But on SB3126 (Bella Vista) every slab mat is exactly `span/spacing + 1`
(66, 23, 34). What's the rule, and when does it change?

> ANSWER: ____________________________________________

**Q2. Wall horizontals.** Yara: #6@12 EF on a ~4'-9" wall → our math says
~24 rows total, you show **33 + 33**. Extra rows at footing/roof zones? A
per-wall rule?

> ANSWER: ____________________________________________

**Q3. Vertical leg length.** Yara verts are 7'-6" (1'-6" foot + **6'-0"**
leg) on a 4'-9" wall. Where does 6'-0" come from — roof lap, projection,
stock length?

> ANSWER: ____________________________________________

---

## Part 2 — Shop extras that are never drawn (15 min)

These appear in your barlists but on no drawing. We refuse to guess them.

**Q4. Standees.** Yara: 15 #5 × 6-0 (Type 27). SB3126: TOP SUPPORT 9 × #2 ×
21-8 plus STANDEES 9×5 = 45 #4 × 3-7 mk422 — which works out to a **~4'-0" ×
~5'-0" grid** over the 21-8 × 32-4 slab. Is that grid your standard? What
sets standee height and bar size?

> ANSWER: ____________________________________________

**Q5. Wall spreaders.** Yara: 40 #5 × 2-0 (1-0/0-6/0-6). Rule per sf of
wall, per N verts? Is 2-0 tied to the 18" wall?

> ANSWER: ____________________________________________

**Q6. Drain support.** Yara: 25 #8 × 8-6. What is this member and what
drives qty/size?

> ANSWER: ____________________________________________

**Q7. Opening trim.** Yara: 40 #8 × 10-0 straight. Is 40 the Detail-2 tally
across all penetrations? Why straight stock instead of hooked?

> ANSWER: ____________________________________________

**Q8. Bury bars.** SB3126: 5 #5 × 32-4 under the slab mat. When does a job
get bury bars and how many?

> ANSWER: ____________________________________________

---

## Part 3 — Hooks & bends (10 min)

**Q9. Pad mats into a thickened edge.** 1.s3: your mat bars hook down 0-10
into the edge; and 2 #4 × (2-0 legs) footing bars appear each way. Rule:
section shows thickened edge → mats always hook? Return length rule? What
generates the footing pair?

> ANSWER: ____________________________________________

**Q10. U-bar returns.** Yara mat legs 2-0, wall-horiz legs 3-6. Class-B lap
of the mating bar, standard hook return, or shop values by size?

> ANSWER: ____________________________________________

**Q11. Section conflict on Yara.** Sec A-A says #6@12 horiz, Sec B-B says
#8@12. You used #6. Different wall, error, or superseded?

> ANSWER: ____________________________________________

---

## Part 4 — Cages (5 min)

**Q12. Vert length.** Gold 4-6 for a 5-0 hole (depth − 6"?); engine does
depth + embed. Rule?

> ANSWER: ____________________________________________

**Q13. Rings.** Follow the drawing's ring size (#5) always? And when does a
cage get a rack brace (2 #4, 1-0/2-5/1-0) — is 2-5 the ring OD?

> ANSWER: ____________________________________________

---

## Part 5 — Verify the transcription (5 min)

**Q14.** Please eyeball `data/gold/yara/dane_barlist_TRANSCRIBED_UNVERIFIED.csv`
(9 lines). Three rows are marked low-confidence. Corrections here become the
official scoring target.

> CORRECTIONS: ____________________________________________

---

*After the session: answers go to the engine templates in RebarGenerator
(the source of truth), the vendored copy re-syncs, and the pinned regression
tests flip from "documented gap" to "matches Dane". Each Part stands alone —
a partial session still converts whatever it covers.*
