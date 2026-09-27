# AGHS pig barn (isolated pad + pedestal), 2026-09-26

Physical: 2'-0" square footing, 12" MIN; 10" formed pedestal, 8" above grade; 24" MIN grade to
footing bottom (governs over 6" + 12"); "3" Cover" dimensioned at the footing bottom; (4) #4 verts
w/ 8" hooks landing on the #4 @12 EW mat (3 bars EW min); #3 ties @12" o.c. All DRAWING.

| Row | Automation (corrected data) | AGHS representation ceiling | Why |
|---|---|---|---|
| bottom mat dir 1, 3 #4 1-6 | PASS | PASS | drawn "3 bars EW min" |
| bottom mat dir 2, 3 #4 1-6 | PASS | PASS | same |
| verts 4 #4, 2-2 leg + 0-8 hook | PASS (after DATA CORRECTION 28 -> 32) | PASS | 32 - 3 - 3 = 26; top 3" is an ENGINE ASSUMPTION |
| ties 3 #3, 6x6 plain | FAIL: 4x4 + 4" ears (template cover 3", ears 4) | PASS with cover 2" (ESTIMATOR_OVERRIDE / REVIEW_REQUIRED), ears 0 | 10 - 2x2 = 6 to the tie outside; qty 3 from 12" over 26" |
| rack braces (Vista only) | EXTRA: template default brace_count = 2 | absent with brace_count 0 (ESTIMATOR_OVERRIDE) | RECT_CAGE_BRACE_DEFAULT_2, see RebarGenerator REPO_HEALTH M7 |

Corpus (at most three): AGHS.pig.barn.cages (same detail x17 cages: same verts/ties, no braces;
same job, not independent); ACI Jet Center epoxy cages (Dane; 92 ft trench/grade cage, #4 @18
stirrups, cover by 3x4 combo dobies below and 3" wire dobies at the sides, no braces, no footing
link); Pacific Tide Kunst JH (Dane; drilled pier, 21 #5 verts, spiral, 2 #4 U rack braces).
Braces: standalone lifted cages yes; footing pedestal and trench cage no.
