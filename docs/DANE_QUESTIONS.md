# Questions for Dane — convention rules the templates need

These are the engineering conventions the code must NOT guess
(CLAUDE.md: "do not fabricate engineering facts"). Each answer becomes a
deterministic rule; the Yara barlist (`data/gold/yara/`) is then the
regression gold that proves the template right.

Format: what the drawing gives → what your barlist shows → the question.

---

## A. Catch basin / rect vault (Yara job — template spec)

Geometry read from the drawings: outside 13'-2" × 7'-0", walls 1'-6",
interior 10'-2" × 4'-0", floor ~1'-0" thick, top EL 0'-1" → bottom
EL −4'-8" (≈4'-9" overall), floor mat #8@10" T&B EW, wall verts #8@10" EF,
wall horiz #6@12" EF, cover 3" typ.

1. **Bottom mat transverse — qty 46.** One layer along 13'-2" @ 10" ≈ 17
   bars; top & bottom = 34. Your form shows **46 #8 × 11'-0" (Type 2,
   2-0/7-0/2-0)**. What gets it from 34 to 46 — roof mat included in the
   same line? extra bars at edges/sump? different counting rule
   (round-up + N)?
2. **Bottom mat longitudinal — qty 28, B = 14'-0".** Across 7'-0" @ 10" ≈
   9–10/layer → ~20 T&B. And leg B is written 14'-0" though the box is
   13'-2" out-to-out. Is B = box length + laps? Where do the extra ~8 bars
   come from?
3. **U-bar returns.** Mat bars carry 2'-0" returns; wall horizontals carry
   3'-6" returns. Are these class-B lap lengths of the mating bar (per the
   S-001 splice table), a standard hook return, or shop-standard values by
   bar size?
4. **Verticals — qty 125 × 7'-6" (1-6 foot + 6-0 vertical).** Perimeter
   both faces @ 10" gives ~105–115 depending on corner handling. What's the
   exact counting rule (per-wall +1 each face? corner extras?), and is the
   1'-6" foot a standard footing hook for all wall verts?
5. **Horizontals — 33 long + 33 short.** Wall height ≈ 4'-9" @ 12" ≈ 5–6
   rows/face → 24 per direction for 2 walls × 2 faces. What produces 33 —
   rows in the footing/roof zone? a per-wall rule?
6. **Wall horizontal size conflict.** Section A-A reads **#6**@12",
   Section B-B reads **#8**@12". Your barlist uses #6 horizontals. Was the
   #8 in B-B a different wall / an error / superseded? (This drives whether
   the system flags this drawing pair as a real conflict or a drafting
   inconsistency.)
7. **Standees — 15 #5 × 6'-0" Type 27.** Floor plan ≈ 92 sf → ≈1 per 6 sf.
   What's the rule (1 per N sf of top mat? rows at N'-0" o.c.?) and are the
   legs (1-6/1-0/1-0/1-0/1-6) fixed or slab-thickness-driven?
8. **Wall spreaders — 40 #5 × 2'-0" (1-0/0-6/0-6).** What drives the 40
   (per sf of wall? per N verticals?) and is 2'-0" tied to the 1'-6" wall
   thickness (wall − 2×cover + hooks)?
9. **Drain support — 25 #8 × 8'-6" (Type 3?).** We couldn't read this row
   confidently and nothing on the drawing names it. What is it, and what's
   the rule?
10. **Opening trim — 40 #8 × 10'-0" straight (plus a "32 #8 8-0" line on
    the sketch).** Is this Detail 2's rule (added = interrupted/2 each side
    each direction, min 1) tallied across all penetrations? Why straight
    10'-0" stock rather than hooked-to-match?
11. **Roof.** The top is mostly removable grating with 4" seats. Did this
    job have a roof slab mat at all, or do the "bottom mat" lines cover
    everything horizontal?
12. **Please correct
    `data/gold/yara/dane_barlist_TRANSCRIBED_UNVERIFIED.csv`** — 3 rows are
    marked low-confidence transcription. Once corrected it becomes the
    regression gold for the whole template.

## B. Equipment pad (from archetype_eval: engine F1 0.00 vs 1.s3 gold)

*Re-verified 2026-07-08 against the freshly-vendored RebarGenerator engine —
identical score, so the gap exists upstream too. Per the source-of-truth
rule, B and C fixes should land in RebarGenerator first, then re-vendor.*

13. **Bent vs straight mats.** 1.s3's gold mat bars are U-bars (0-10
    returns) into a thickened edge; the template emits straight bars. Rule:
    when the section shows a footing/thickened edge, mats always hook down?
    Return length rule?
14. **Qty +2.** Gold shows 6 & 10 where extent/spacing gives 4 & 8. Is the
    rule count+1 each end / count+2?
15. **Footing bars mk402/403 (2 #4 each, 2-0 legs).** What generates these
    two extra footing bar groups?

## C. Drilled shaft cage (from archetype_eval: engine F1 0.29 vs gold)

16. **Vert length.** Gold = 4'-6" for a 5'-0" hole (depth − 6"?); engine
    does depth + embed. What's the rule?
17. **Ring size.** Engine hardcodes #4 rings; the drawing/gold say #5. Ring
    size should follow the callout — confirm no shop override exists.
18. **Rack brace — 2 #4 (1-0/2-5/1-0).** Rule for when a cage gets one and
    how it's sized (2-5 ≈ ring OD?).
19. **Ring bend type.** Should rings be stamped T3 (ring w/ lap) so the
    bend-dim gate can validate their legs?

## D. Wingwall (RG re-vendor deltas, 2026-07)

20. **Stirrup size.** The June rules emitted **#4** footing stirrups for
    H≤24 (stepping to #5 at H≥26); current RebarGenerator emits **#5 at
    H=18**. Was the size-step rule deliberately changed to all-#5 (or a
    lower step height)? The regression now locks RG's behavior — confirm
    it's intended.
21. **Load-case decoupling (FYI, locked).** RG now selects B3-1 A/B/C steel
    by the `load_case` input only; the wingwall letter is geometry. The June
    tests assumed letter→case. Tests updated to RG semantics — flag if that
    redesign is not final.

---

*Answering A1–A12 fully specs the catch-basin template. B and C close the
two verified template gaps. D confirms the RG re-vendor deltas. Every answer
gets encoded once, regression-locked against gold, and reused on every future
job of that archetype.*
