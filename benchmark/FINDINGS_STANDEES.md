# Standees: evidence audit (2026-09-26)

Investigation + representation only. No standee rule is implemented; production never adds
standees on its own (RebarGenerator `rule_sog_standees` emits a row only when the estimator
supplies it). Paid model calls: 0.

## A. Evidence

Source classes: **VE** = Vista estimator barlist over a clean design input (standees never drawn);
**VE-c** = Vista estimator barlist, but the input sheet is answer-annotated or the drawing is
pasted into the estimator's sheet (not independent); **SD** = external shop drawing (Atlas, detailer
LLW), reference only, input = the shop drawing itself.

| # | Job | Structure | L x W | Depth | Top clr | Bot clr | Mats | Standee | Qty | Top | Legs | Feet | Drawn? | Class |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | School Canyon swbd pg1 | switchboard pad | 10'-0 x 6'-0 | 22 | 2 (drawn) | 3 (drawn) | #5@12 double | #5 | 5 | 0-5 | 1-2.5 | 1-6 | no | VE |
| 2 | swbd 2a | switchboard pad | 7'-8 x 7'-4 | 22 | 2 | 3 | #5@12 double | #5 | 5 | 0-5 | 1-2.5 | 1-6 | no | VE |
| 3 | swbd 3a | switchboard pad | 9'-8 x 7'-4 | 22 | 2* | 3* | #5@12 double | #5 | 5 | 0-5 | 1-2.5 | 1-6 | no | VE |
| 4 | swbd 4a | switchboard pad | 12'-0 x 6'-0 | 22 | 2* | 3* | #5@12 double | #5 | 6 | 0-5 | 1-2.5 | 1-6 | no | VE |
| 5 | swbd 5a | switchboard pad | 12'-0 x 7'-0 | 22 | 2* | 3* | #5@12 double | #5 | 6 | 0-5 | 1-2.5 | 1-6 | no | VE |
| 6 | swbd 6a | switchboard pad | 12'-0 x 8'-0 | 22 | 2* | 3* | #5@12 double | #5 | 6 | 0-5 | 1-2.5 | 1-6 | no | VE |
| 7 | Equipment floor | equipment pad | 43'-1 x 24'-8 1/4 | 16 (4 min + 12 min) | not stated | 3 (drawn) | #4@10 double | #4 | 77 ("every 4ft") | 0-5 | 0-9 | 1-6 | no | VE |
| 8 | Saturn ES transformer pad | equipment pad | 4'-4 x 4'-0 | not readable | ? | ? | #5@12 T&B | #4 | 5 (row unlabelled, standee shape) | 0-5 | 1-0 | 1-0 | no | VE-c |
| 9 | Saturn ES AHU-3 | equipment pad | 12'-0 x 30'-0 | not readable | ? | ? | #5@12 T&B | #4 | 32 (labelled "Horz @4oc mk 602", standee shape) | 0-5 | 1-0 | 1-6 | no | VE-c |
| 10 | SB County D89A 8 ft pipe headwall | headwall footing | 8'-0 wall | F=12 (D89 table) | ? | ? | #4 bot / #6 d-bars | #4 | 8 (= L ft) | 0-5 | 0-5.5 | 1-0 | no | VE-c (answer-annotated input) |
| 11 | D89A 10 ft 48" pipe headwall | headwall footing | 10'-0 wall | F=12 (table; unverified) | ? | ? | #4 / #6 | #4 | 10 (= L ft) | 0-5 | 0-7 | 1-0 | no | VE-c |
| 12 | SB3126 slab + headwall | slab | 32'-4 x 21'-8 | ? | ? | ? | #10/#5 | #4 mk422 + 9 #2 top support | 45 (9 x 5) | leg dims not transcribed; total 3'-7" | | | | SD |
| 13 | SB3153 P1 tank foundation | mat | ~39' x 21' | ? | ? | ? | #8@12 T&B | #5 mk512 + 9 #5 top support | 36 (9 x 4) | total 9'-0 1/2" | | | | SD |

`*` swbd 3a-6a: same job and section family as pg1/2a (22" pad, #5@12 EW); clears not re-read per sheet.
Also: `data/gold/box_fullplan_examples/DANE_SESSION_SHEET.md` A7 (26 shop jobs, 98 rows): #4 in 83%;
"top support" bars #5 @48" in 19/19 jobs. Single-mat structures in the benchmark (SOG 20x31, SOG 25x22,
GMZ LAPC, AT&T pads A/B, 1/S3) carry **no** standees.

## B. Hypotheses tested

### Presence
| Hypothesis | Evidence | Verdict |
|---|---|---|
| double mat -> standees; single mat -> none | 9/9 Vista double-mat pad rows have them (incl. Saturn if those rows are standees); 0/6 single-mat structures | STRONG CANDIDATE |

### Quantity / layout (gross dims unless noted; swbd pg1..6a, equipment floor, Saturn x2)
| Estimator | ceil(L/4)ceil(W/4) | (floor(L/4)+1)(floor(W/4)+1) | nearest | ceil on clear dims | floor+1 on clear dims |
|---|---|---|---|---|---|
| pg1 5 | 6 | 6 | 6 | 6 | 6 |
| 2a 5 | 4 | 4 | 4 | 4 | 4 |
| 3a 5 | 6 | 6 | 4 | 6 | 6 |
| 4a 6 | **6** | 8 | **6** | **6** | **6** |
| 5a 6 | **6** | 8 | **6** | **6** | **6** |
| 6a 6 | **6** | 12 | **6** | **6** | **6** |
| equipment 77 | **77** | **77** | 66 | **77** | **77** |
| Saturn transformer 5 | 2 | 4 | 1 | 1 | 1 |
| Saturn AHU 32 | 24 | **32** | 24 | 24 | 24 |
| exact | 4/9 | 2/9 | 3/9 | 4/9 | 4/9 |

- No single grid formula fits. The two LARGE pads are both labelled 4 ft by the estimator and both
  fit **(floor(L/4')+1) x (floor(W/4')+1) on gross dims** (a 4' grid including both edges);
  ceil fits the equipment floor but not the AHU.
- SMALL pads (<= 12'): 5, 5, 5 (7'-8" to 10' long, and the 4' x 4' transformer pad) and 6 (12' long,
  any width 6-8'). Looks like a per-pad layout (5 = four corners + centre? 6 = 2 x 3), not a grid.
- Setback / gross vs clear: indistinguishable on this corpus (identical results except the AHU, where
  gross floor+1 is the only fit). Standee positions are never shown, so no offset is observable.
- Verdict: large-pad 4' grid WEAK CANDIDATE (2 examples, one of them a mislabelled-looking row);
  small-pad count UNRESOLVED.

### Height (vertical leg)
| Formula | swbd (22", 2/3 clr drawn, #5 mats) | Equipment floor (16", 3" bot drawn) | D89A 8 ft / 10 ft |
|---|---|---|---|
| depth - top clr - bot clr - 4 x mat db (= clear gap between the mats) | 14.5 = 1-2.5 exact (all values drawn) | 9 = 0-9 exact **only with a 2" top clear** (not on drawing; 3" gives 8) | F not verified |
| depth - 7.5 (headwall pipe rule) | 14.5 exact | 8.5 (est 9) | 4.5 / 4.5 (est 5.5 / 7) |
| depth - 6 - 2 x db | 14.75 | 9 exact | 5 / 5 |
| F - 8 (wingwall code) | 14 | 8 | 4 / 4 |

- Best: the clear gap between the two mats (2" top, 3" bottom cover, four bar diameters). Exact on
  both Vista pad jobs; physically what a standee spans. The equipment floor fit needs the 2" top cover
  that the drawing does not state. Verdict: STRONG CANDIDATE (two structures; one assumption).
- Height does NOT track bar size of the standee itself; supported bar diameters enter via 4 x mat db.

### Shape
| Dim | Values | Verdict |
|---|---|---|
| Top | 0-5 in 11/11 Vista rows (swbd x6, equipment, Saturn x2, D89A x2); headwall/wingwall code 5" (Dane-confirmed for headwalls) | STRONG CANDIDATE (CONFIRMED for headwalls) |
| Feet | 1-6 on swbd x6, equipment floor, AHU; **1-0** on the 4' transformer pad and both D89A headwalls (code says Dane confirmed 18" for headwalls; the March golds show 12") | WEAK CANDIDATE: 18" usual, 12" on small pads / old headwall sheets |
| Bar size | #5 swbd (mats #5); #4 equipment (mats #4); #4 Saturn (mats #5); #4 headwalls; shop corpus #4 83% | WEAK CANDIDATE: #4 default, #5 on the swbd job unexplained ("match the mat" fails on Saturn) |

## C. Representation (RebarGenerator, uncommitted)
`vistadetail/engine/standees.py` (Type 27 S-standee, reuses bend_reduce("shape_4")), Slab on Grade
inputs `standee_*` + `rule_sog_standees` (explicit only), tests `vistadetail/tests/test_standees.py`.

## D. Standee representation ceiling (NOT automation)
Run `runs/20260926T231200Z_standee_representation_ceiling`, values from the estimator barlists as
ESTIMATOR_OVERRIDE (gold `standee_representation_inputs`): swbd2a 3/3, swbd pg1 3/3, equipment floor
5/5 practically correct (standee rows exact). Automation run `runs/20260926T231153Z_engine_ceiling`
unchanged: 2/9 structures, 22/38 rows.
