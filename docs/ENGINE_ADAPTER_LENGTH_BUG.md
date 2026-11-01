# Known issue: vendored-engine adapter alters fabricated lengths (PARTIALLY FIXED 2026-11-01)

Status: documented 2026-10-02 on branch `topology/la4525-slice1`. The **leg double-count is fixed** as of `34c6391` on `checkpoint/pro-security-recovery` — that was the controlled, regression-gated change this file asked for. Several items below remain open.

## What is fixed (2026-11-01, `34c6391`)

`_bar_row_to_callout()` now writes `BarRow.leg_b_in` into `dim_b`, falling back to `length_in` only for straight bars (which have no legs, so there the finished length IS the body). Defects 1 and 3 below — leg loss and the calculator's double-count — are resolved for every shape the calculator can represent.

Measured at $0: `estimated_cut_length` equals the engine's finished length EXACTLY on all 8 representable bent rows across catch basin, wingwall and pipe encasement. The residual on `cut_length_final` is exactly the JIP bend deduction (801: est 11'-0", jip 0-6, fab 10'-6"), i.e. fabricator cut vs finished length — intended, not drift. Gauntlet `DOWNSTREAM_FIDELITY` legs 0% -> 67%; `LEG_LOSS_AT_ADAPTER` 11 -> 4; `FINISHED_LENGTH_REINTERPRETATION` 9 -> 0; 20 known failure instances fixed, 0 regressions. Full suite 1481 passed.

Defect 2 (shape flattening) is **deliberately NOT fixed by mapping**. `Rect`/`Rng` closed hoops, `C`/`L13` C-bars and `S`/`S6` standees carry C/D/K/O/R legs the calculator has nowhere to put; mapping them silently drops those legs and UNDERSTATES the cut, the expensive direction of wrong for an estimator. They stay unmapped and the adapter flags the callout instead. Cost: wingwall 601 (L13) loses an accidental length match it only had because the total was landing in B.

## Still open

- Defect 2 proper: multi-leg shapes need C/D/K/O/R support in the calculator and `BarRecord` before they can round-trip.
- Defect 4: the wingwall 401 standee row is still dropped by `_apply_support_height_rule`.
- The bar dict carries no notes/review channel, so neither the adapter's new flag nor the engine's own `review_flag` reaches the exported row. A flagged row currently looks clean on export.

The original analysis follows, unchanged.

Related audits:
- `docs/EXISTING_REBAR_TOPOLOGY_KNOWLEDGE.md` §0.4 and §4 (2026-09-30)
- `docs/REBAR_TOPOLOGY_CURRENT_CAPABILITIES.md`

## What happens

The chain is:

```
vistadetail rule → BarRow → src/vista_engine_adapter._bar_row_to_callout() → rebar_calculator.generate_full_barlist() → BarRecord
```

1. **The adapter loses the leg structure.**
   - It writes `BarRow.length_in` — the engine's finished bar length — into `dim_b`.
   - It passes legs A/C/G to `dim_a`/`dim_c`/`dim_g`.
   - It drops leg B (the real body) and D/E/F/J/K/O/R.
2. **The adapter loses the shape.** `_SHAPE_MAP` only knows `Str`/`L`/`U`/`Hook`. Every other token (`C`, `Rng`, `Rect`, `S`, `S6`, `T14`, `L13`) becomes `"straight"`.
3. **The calculator double-counts the legs.** It treats `dim_b` as the body and A/G as hooks, re-adds them, and re-applies the bend deduction.
4. **Support rows can disappear.** `_apply_support_height_rule` can drop a standee row outright.

So Vista is not only losing topology: it alters fabrication data the engine had already computed.

## Reproduced cases

These are the template default inputs, run with no API calls.

| Template (plan code) | Engine row | Engine length | Final barlist | Effect |
|---|---|---|---|---|
| Catch basin (`VISTA_RECT_VAULT`) | 801 `U`/2, A=2-0 B=7-0 G=2-0 | 11-0 | dim_b 11-0 + A/G, cut_length_final **14-6** | +3'-6" |
| Catch basin | 802 `U`/2, A=2-0 B=13-2 G=2-0 | 17-2 | **20-8** | +3'-6" |
| Catch basin | 803 `L`/2, A=1-6 B=4-9 | 6-3 | **7-6** | +1'-3" |
| Catch basin | 601 `U`/2, A=3-6 B=13-2 G=3-6 | 20-2 | **26-10** | +6'-8" |
| Catch basin | 602 `U`/2, A=3-6 B=7-0 G=3-6 | 14-0 | **20-8** | +6'-8" |
| Wingwall (`VISTA_WINGWALL`) | 402 spreader `U`/2, A=6 B=6 G=6 | 1-6 | **2-4** | +10" |
| Wingwall | 403 / 404 spreaders | 1-8 / 1-10 | **2-6 / 2-8** | +10" |
| Wingwall | 401 standee `S`/27, B=1-6 C=8 D=5 | 4-9 | **row dropped** | missing bar |
| Wingwall | 601 c-bar `L13`/13, B, C, K, O, R | 9-11 | `right_angle`, bend chart 0, C/K/O/R lost | topology lost; length kept |

Notes:
- "Engine length" is what the vendored template computed.
- The catch-basin template is itself a v0.1 draft whose rows are all review-flagged. The defect here is that the barlist differs from the engine's own output, whatever the template's maturity.
- Per the 09-30 audit, `VISTA_PIPE_ENCASEMENT` is affected too: a `Rect`/T1 hoop of 9-4 comes out at 11-11.

## Reproduction

Run from the VistaProgram root, with pydantic installed:

```python
import logging; logging.disable(logging.WARNING)
from vistadetail.engine.calculator import generate_barlist
from vistadetail.engine.templates.catch_basin import CatchBasinTemplate
from vistadetail.engine.templates.wingwall import WingwallTemplate
from src.vista_engine_adapter import _SilentReasoningLog, _bar_row_to_callout
from src.rebar_calculator import generate_full_barlist

for cls, code, label in [(CatchBasinTemplate, "VISTA_RECT_VAULT", "catch basin"),
                         (WingwallTemplate, "VISTA_WINGWALL", "wingwall")]:
    t = cls(); raw = {f.name: f.default for f in t.inputs if f.default is not None}
    rows = generate_barlist(t, raw, _SilentReasoningLog(), call_ai=False)
    data = {"job_id": "probe", "structures": [{
        "structure_label": label, "structure_ref": "P", "page_number": 1,
        "dimensions": {"length": "10'-0\"", "width": "5'-0\"", "height": "6'-0\""},
        "rebar_callouts": [_bar_row_to_callout(r, code) for r in rows]}]}
    bars = [b for e in generate_full_barlist(data) for b in e.get("bars", [])]
    for r in rows:
        print(label, r.mark, r.shape, r.bend_type, r.length_ft_in)
    for b in bars:
        print("  ->", b.get("bar_mark"), b.get("bar_shape"), b.get("dim_b"), b.get("cut_length_final"))
```

## What a correct fix must satisfy (future regression test)

- For every engine row, the final `cut_length_final` equals `BarRow.length_ft_in`. (Or any intended deviation is explicit and justified.)
- Row count is preserved: the standee 401 is not dropped.
- `dim_b` is the engine's B leg, not the total length.
- The shape token and bend type are preserved, not mapped to "straight".
- Existing golden tests (`tests/test_parametric_golden_rows.py`, D89A, collar) stay green.
