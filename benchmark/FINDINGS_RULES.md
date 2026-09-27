# Estimator rule investigation (2026-09-23) — no paid calls, no engine changes

## Counting (rules/count_evidence.py -> count_evidence.json; 38 bar rows from estimator sheets)
| Family | Rows | floor+1 | ceil(D/S) | floor(D/S) | ceil((D-2c)/S) |
|---|---|---|---|---|---|
| slab on grade (verified Easy) | 4 | 4 | 4 | 0 | 1 |
| AT&T hooked pads (2slab) | 4 | 4 | 3 | 0 | 0 |
| flat slabs (answer sheets) | 16 | 3 | 4 | 13 | 14 |
| SWBD double mats | 12 | 2 | 10 | 10 | 12 |
| 1/S3 thickened-edge pad | 2 | 0 | 0 | 0 | 0 |

Exact multiples (distinguish ceil from floor+1): 10 found.
- 9 favour NO extra bar (ceil): swbd pg1 72/12->6, 120/12->10; swbd4a 72->6, 144->12; swbd5a 84->7, 144->12; swbd6a 96->8, 144->12; flatslab 9.2x4.4 110/10->11.
- 1 favours floor+1: 2slab AT&T pad 48/12 -> 5.
No verified slab-on-grade example is an exact multiple.
Conclusion: counting varies by structure family (or job/estimator). floor+1 stays confirmed only for the two SOG examples.

## Pad 1/S3 (PAD_EXTRA_BAR_RULE, GOLD_RULE_PENDING)
Sibling AT&T pad sheet: same 8'-6" dim, #4@12, hooked mat -> 9 bars; 4'-0" -> 5 (both floor+1).
1/S3 gives 10 and 6: exactly one more in each direction. Only difference on the drawings is the thickened-edge footing
(rows labelled "mat and footing"). No drawing note supports an extra bar. No defensible reason yet.
Evidence classes kept separate in gold/pad_1s3: drawing / estimator convention / company rule / unsupported assumption.

## swbd2a (GOLD_RULE_PENDING, but explained within its family)
7 per mat across 88", 8 per mat across 92". Dimension, not orientation: ceil((D - 2x3" clr)/12) = ceil(6.83)=7, ceil(7.17)=8.
That formula fits all 12 SWBD rows (6 exact multiples). floor+1 would give 8 and 8.

## Rounding
Whole-inch cut lengths: confirmed on both SOG slabs. Dimension-first vs cut-length-last: indistinguishable for length
whenever cover is whole inches (ceil(D)-2c == ceil(D-2c)); could only change a count, and no corpus example does.
The 25x22 sheet describes dimension-first. Atlas-detailed shop drawings (SB3126/SB3153) keep 1/2" lengths -> whole-inch
rounding is a Vista estimator convention, not universal. Method: UNRESOLVED (immaterial so far).

## D89A: GOLD_SOURCE_CONFLICT (conflicts/d89a_headwall.json). ENGINE_CEILING_ONLY.
## SB3126: SHOP_DRAWING_INPUT (Atlas shop drawing, 2 pages, aSa table, marks 422-821). Excluded from estimating pilot.
