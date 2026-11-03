# Circular-cage replay audit — 2026-11-03

## What was run, and what could not be

The confidential drawing PDFs and estimator barlists live under `data/gold/`,
which is **not in git** (see the skip reasons in `tests/test_sb3126_phase2.py`,
`tests/test_word_coordinate_space.py`). No live model calls were made (none were
authorized). So this pass is **not** an end-to-end run against the UCSB / Xerox
sheets.

What it is: a replay of every **cached, committed** circular-cage model read
through the unchanged deterministic chain
(`apply_parametric_solvers` → `generate_full_barlist` → `convert_barlist_to_records`),
comparing each produced row against the printed evidence carried in the same
fixture:

| case | fixture | rows | note |
|---|---|---|---|
| Xerox/UCSB light-pole pier, unrouted read | `cage_xerox_1027/fallback_*` | 3 | generic calculator lane |
| Xerox/UCSB light-pole pier, cage-routed read | `cage_xerox_1027/routed_*` | 3 | Classic Circular Cage engine |
| Xerox/UCSB original scan (handwriting visible) | `cage_xerox_1027/original_scan_*` | 3 / 6 | estimator markup correctly fenced off |
| G06 Arrellanes drilled pier, Opus 5.5 | `g06_opus55_r2`, `g06_opus55_prodclient` | 3 each | engine lane, spiral |
| G06 Arrellanes drilled pier, Sonnet 4.5 | `g06_sonnet45`, `g06_sonnet45_crop` | 0 each | engine INPUT_BLOCKED |

Dane's handwritten quantities and lengths are not in the repo, so no
quantity-level scoring against estimator gold was possible. Estimator-added
1–3 bar allowances were therefore not a factor in anything below.

## Categorized findings

**Perception** (model-side, no code fix available or warranted)
- `g06_sonnet45`: `VERTICAL REBAR 18#4 (TYP)` read as `bar_size "#8#4"`, and
  `cage_depth "1'-12\""`. Engine blocks the structure (0 rows) and withholds
  2 callouts — correct conservative behavior; the depth is malformed
  independently, so no safe deterministic repair exists.
- `g06_sonnet45_crop`: same sheet read as `hole_diameter "2-5"` where the
  full-page read gives `7'-6"`, plus `cage_depth "12-0"` self-summed from
  `1'-0" + 10'-0" + 1'-0"`. Blocked on ambiguity + arithmetic-derived
  authority. Correct.
- `g06_opus55_r2` vs `g06_opus55_prodclient`: verticals 9'-7" vs 9'-6" on the
  same sheet, from a differently-read top clearance. Read variance, not a
  calculation error.

**Cross-view matching** — nothing reproducible found in these fixtures.

**Geometry / deterministic calculation** — one real defect, fixed:

> The Classic Circular Cage engine builds **straight** verticals. On the
> Xerox/UCSB pier the sheet prints
> `"#5 VERTICAL REBAR TYPICAL OF 4; STANDARD 180° J-HOOK AT BOTTOM OF VERTICAL
> REBAR TYPICAL OF 4"`. The bridge already raised the `vertical_end_hook`
> UNRESOLVED ambiguity for it, so the row was flagged — **but it still shipped
> `cut_length = 5'-6"`** (= depth 6'-0" − 3" top − 3" bottom). That is a bar
> that cannot be cut as drawn and is *short*, published as cuttable.
>
> The generic lane, on the *same* drawing, already withheld it
> (`printed_hook_not_dimensioned`, `cut_length = None`), so the two lanes
> disagreed on the same sheet.

Fix: `cage_engine.fabrication_withheld()` now also withholds the cut length
when an assumption on that row names a printed bend the engine's shape does not
model (`_UNMODELLED_SHAPE_FIELDS`, token `printed_bend_not_modelled`). The row,
its shape and its legs stay visible; the engine's own `length_in` stays
auditable in `classic_engine_row.row`. Same mechanism and same contract as the
existing `shop_default_not_on_drawing` withholding.

Before / after, Xerox routed read, `#5` vertical row:

| | before | after |
|---|---|---|
| `quantity` / `bar_size` / `bar_shape` | 4 / #5 / straight | 4 / #5 / straight *(unchanged)* |
| `cut_length` | `5-6` | `None` |
| `length` | `5-6` | `None` |
| `classic_engine_row.row.length_in` | 66.0 | 66.0 *(unchanged)* |
| review token | — | `printed_bend_not_modelled` |

No other replayed row moved: the `#3` rings on the same cage keep `8'-2 1/2"`,
and every G06 Arrellanes row (verticals 9'-7"/9'-6", spiral 263'-10 3/4",
braces) is byte-identical.

**Provenance** — the `#5` row now carries the drawing text that caused the
withholding, so an estimator reads *why* no cut length is offered.

**Unsupported structures** — the Circular Cage engine has no hooked-vertical
shape at all. This change makes that gap visible per row instead of silently
substituting a straight bar. Modelling the hook is engine work and is **not**
attempted here.

## Deliberately not changed

- user-entered circular cage `vert_count` (kept, per CLAUDE.md);
- ring / spiral counts and the `ring_schedule` reader;
- confirmed Classic rules and the `KEEP_BEND_TYPE_RULES` set;
- output filenames, CSV columns and artifact layout.

## Open risks

1. The Xerox ring count (8) was not verifiable: the estimator's handwritten
   count is not in the repo, and ring-count behavior was out of scope.
2. `printed_bend_not_modelled` blanks `length` as well as the cut-length
   columns, matching the brace precedent. If a downstream consumer sums
   `length` for tonnage, this row drops out of the total — as a brace already
   does. Worth confirming with Dane that a review row should not be weighed.
3. `_UNMODELLED_SHAPE_FIELDS` currently holds only `vertical_end_hook`. Any
   future ambiguity that means "the drawing prints a shape the engine does not
   build" has to be added to it explicitly; it is not inferred.
