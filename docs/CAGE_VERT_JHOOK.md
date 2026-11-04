# Circular cage: bottom 180° J-hook verticals in PRO (provisional, opt-in)

Status: **OFF by default.** Consumes the upstream engine change in
[osmb17/cnstruct_v1 PR #11](https://github.com/osmb17/cnstruct_v1/pull/11), which is a
**draft and not merged**. With `CNSTRUCT_CAGE_VERT_JHOOK` unset, PRO output is
byte-identical to `main` on every committed cage fixture.

## Turning it on

`CNSTRUCT_CAGE_VERT_JHOOK=1` (also `true` / `yes` / `on`). Only the bridge reads it
(`src/param_solver_bridge.py`); nothing else is gated, because nothing else does
anything unless the engine produces the hooked row.

## What the bridge accepts

`bottom_180_jhook_clause()` sets `vert_hook = "180 J-hook bottom"` (provenance
`OBSERVED`, the printed clause as evidence) only when **every** clause on the
verticals that mentions a hook, bend or J/L-bar:

* prints the angle as **180** (`J-HOOK` alone is not enough), and
* ties that hook to the **BOTTOM**, and
* does not say both / each end, or top and bottom.

Anything else (90°, top hook, two-ended hooks, a second hook clause, `L-BARS`, no end
stated) keeps today's behaviour: straight verticals plus the UNRESOLVED
`vertical_end_hook` review reason. `vert_hook_leg_in` is **never** set: no drawing in
the corpus dimensions the hook, so the leg stays unresolved.

The `vertical_end_hook` ambiguity is still raised when the hook is recognised (its text
says the row is the provisional shape), so draft PR #3's trigger keeps firing.

## What the hooked row is

From the vendored engine (`_vert_jhook_row`, PR #11):

| | value |
|---|---|
| Classic shape / bend type | `Hook` / `""` (chart Type 1 hooks **both** ends, so it is not claimed) |
| qty, size, body `B` | unchanged (`B` = depth − top/bottom clearance, the old vertical length) |
| hook leg `A` | blank unless drawn (never 5/7/9", CRSI or 4db) |
| engine `length_in` | `0.0` — the cut length is withheld |

PRO then (`src/cage_engine.py`, `src/rebar_calculator.py`):

* withholds every cut-length field (`engine_cut_length_withheld`) — keyed on
  `rule_cage_verticals` + `Hook`, because Classic `Hook` is overloaded upstream
  (Caltrans e-bars carry bend 1; junction standees use it);
* emits `BarShape = j_hook`, `hook_right = unresolved`, no `jip_deduction` (`"0-0"` would
  claim a confirmed zero deduction), `DimA` blank, `DimB` = body;
* writes `length: null` and `weight_lb: null` in `classic_barlist.json` (never `0'-0"`
  or `0 lb`); the engine's own `0.0` stays in `row.length_in`.

Rings, rack braces, user-entered counts and every non-hooked cage are unchanged. The
vertical's mark becomes `500` instead of `S500`: the engine's numeric-mark pass gives
the `S` prefix to straight bars only.

## Scoring

`j_hook` → the single-hook class `l` in `benchmark/gauntlet/score.py` and
`benchmark/vbench`. Bare `hook` and `hooked` are deliberately **not** mapped (overloaded
upstream / ends undetermined), and `j_hook` never maps to the two-ended class.

## Vendoring

`vistadetail/UPSTREAM_CAGE.json`: `templates/cage.py` is byte-identical to PR #11
(`dc7c89f`). `rules/cage_rules.py` is the pinned `750793f` plus PR #11's two hunks
(`patched_files`): PR #11 branched from `62eca3d`, before the cage fixes vendored here,
so its whole file would regress PRO. `schema.py` is **not** ported (its
`LENGTH_WITHHELD_TEXT` change affects every Classic template and is only used by
upstream web/api; `UPSTREAM_SLAB.json` also pins it).

## Before the flag can default on

1. **Upstream:** PR #11 merged and rebased onto cnstruct_v1 `main`, then re-vendored
   byte-identically; `classic_parity.UPSTREAM_COMMIT` bumped.
2. **Dane:** single-hook bend type; 180° deduction and whether `J` counts; the shop's
   "STANDARD 180° J-HOOK" dimensions; whether `B` holds with a bottom hook.
3. **Draft PR #3 reconciliation** (whichever lands second): PR #3's
   `printed_bend_not_modelled` check must skip a `Hook` row —
   `getattr(row, "shape", "") != "Hook"` in its `_UNMODELLED_SHAPE_FIELDS` test — or it
   labels the row "the engine's shape does not include the bend", which is no longer
   true. The row is withheld either way.
4. **Tests that pin the straight vertical** on this read need flag-aware expectations:
   `test_cage_xerox_1027.py::test_routed_read_runs_the_cage_engine_with_every_assumption_flagged`
   (`S500`), `test_cage_shop_default_rows.py::test_drawing_bars_keep_their_cut_lengths`,
   and (with PR #3) four in `test_cage_unmodelled_bend_rows.py`.
5. **Weights:** a withheld row contributes nothing to `total_weight_lb`; with PR #3's
   split it lands in `withheld_weight_lb` as 0. Decide how a hooked vertical is weighed.
6. **Output contract:** document `BarShape = j_hook` in `docs/OUTPUT_CONTRACT.md` (left
   out here to avoid colliding with PR #3's 1.2 bump in the same section).
