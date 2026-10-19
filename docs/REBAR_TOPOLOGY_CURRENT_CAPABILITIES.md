# Rebar Topology: Current Capabilities

Audit date: 2026-09-30  
Scope: current `VistaProgram` code only. This is a read-only architecture audit, not a proposal for a scene model.

## Executive conclusion

VistaProgram has a useful **bar-schedule representation**, a narrow **simple-bend representation**, and substantial deterministic bend knowledge in the vendored `vistadetail` engine. It does **not** currently have a representation of physical reinforcement placed in concrete.

The live pipeline has three incompatible topology vocabularies:

1. Vision callouts can emit `shape_type`, `dim_a`, `dim_b`, `dim_c`, `dim_g`, hook fields, orientation-like `spacing_direction`, and free-text location.
2. The vendored engine's `BarRow` can represent a bend type plus A/B/C/D/E/F/G/J/K/O/R dimensions.
3. Final `BarRecord` retains only A/B/C/G, two hook strings, a few shape labels, and cut-length results.

The most damaging boundary is the conversion from `vistadetail.engine.schema.BarRow` to the general callout dictionary in `src.vista_engine_adapter._bar_row_to_callout()`. It drops most bend dimensions, maps unrecognized shape tokens to `straight`, and maps `BarRow.length_in` (the engine's finished bar length) into `dim_b` (the general calculator's main body/gut). The downstream calculator can then add legs a second time or discard the row.

## Classification meanings

- **REPRESENTED** — explicit structured data exists and the intended concept is usable without parsing prose.
- **PARTIALLY REPRESENTED** — some structured or free-text evidence exists, but identity, geometry, placement, or end-to-end survival is incomplete.
- **INFERRED BUT NOT STORED** — code uses the concept transiently or derives it from text/dimensions, but there is no durable field for it.
- **PRESENT IN CLASSIC/VENDORED ENGINE ONLY** — the richer concept exists in vendored `vistadetail`, but the live VistaProgram bridge/final schema cannot preserve it.
- **MISSING** — no clean current representation was found.

## Current representation layers

| Layer | Exact code | What it can represent | Main limitation |
|---|---|---|---|
| Drawing structure inventory | `src/schema.py` — `StructureRecord`, `DetailLink` | Structure type/label, page, one page-pixel bbox, nearby detail/section references | No concrete solid, face model, reinforcement placement, or stable physical object identity |
| Vision callout IR | `src/prompts_bar_takeoff_archetypes.py` — `BASE` JSON contract; `src/prompts_bar_takeoff.py` legacy contract | Bar size/count/spacing, `spacing_direction`, free-text `location`, narrow `shape_type`, A/B/C/G, circular-hoop OD/lap, evidence bbox | Dictionary contract, not a validated topology schema; no segment list, bend sequence, placement, layer/face enums, or physical-instance ID |
| General calculator row | `src/rebar_calculator.py` — `generate_bar_list_entry()`, `_normalize_bar_row()` | Simple straight/right-angle/U classification; A/B/C/G; hook-left/right; selected hoop/spiral formulas; estimated/fabricator cut length | Often re-infers shape from prose/hooks; does not propagate all input topology fields; no placed geometry |
| Vendored deterministic row | `vistadetail/engine/schema.py` — `BarRow`; `vistadetail/engine/bend_types.py` | Shape token, bend type, total length, and A/B/C/D/E/F/G/J/K/O/R dimensions; broad numbered/S/T/SP bend vocabulary | Schedule geometry only, not bar coordinates in a structure; most of this vocabulary is lost at the live adapter |
| Final record | `src/schema.py` — `BarRecord` | Bar mark/family row, quantity, refs, free-text location, shape/bend labels, A/B/C/G, two hooks, hoop OD/lap, cut lengths, evidence bboxes | Cannot carry arbitrary legs, bend order, vertices, placement, face/layer, physical-instance identity, or multi-view equivalence |
| CSV export | `src/export.py` — `BAR_COLUMNS`, `export_bar_takeoff()` | Refs, mark/size/qty, free-text location, bar/bend/chart labels, A/B/C/G, hooks, cut lengths, evidence and source-evidence bboxes | Omits `shape_type`, `hoop_od_in`, `lap_length_in`, `family_source`, `table_family`, and full conflict JSON |

## Concept-by-concept audit

The “BarRecord” and “export” columns refer to durable survival, not merely the ability to recover a hint from prose.

| Concept | Classification | Exact representation and actual stored information | Survives `BarRecord`? | Survives export? | Deterministic solver use? |
|---|---|---|---|---|---|
| Physical bar identity / bar family | **PARTIALLY REPRESENTED** | `BarRecord.bar_mark`, `bar_size`, `quantity`; callout `bar_marks`; `family_source` and `table_family`. This identifies a schedule row/family, not each physical piece. | Yes, as one aggregate row; no instance ID | Mark/size/quantity yes; family-source fields no | Yes, for counts, grouping, and dedup; not for individual-bar topology |
| Straight bars | **REPRESENTED** | Callout `shape_type="straight"`; `_infer_shape_and_bend_type()` returns `straight/0`; `BarRecord.bar_shape`, `bend_type`, `bend_chart_type`, `dim_b` | Yes | Yes | Yes; straight length and quantity calculations are the strongest path |
| Bent bars, general | **PARTIALLY REPRESENTED** | General path has selected `shape_type` values and A/B/C/G. Vendored `BarRow` has a much broader bend type and dimension vocabulary. No bend sequence or arbitrary segment list exists in final schema. | Only narrowed A/B/C/G plus labels | Only narrowed labels/A/B/C/G | Yes for supported named forms; incomplete for richer vendored shapes |
| Hooks | **REPRESENTED** for simple end hooks | Callout `dim_a`/`dim_g` and transient `hook_type`; calculated `hook_left`/`hook_right`; final `BarRecord.hook_left/right` | Yes | Yes | Yes; hook presence drives right-angle/U inference and cut/JIP calculations |
| Tails / legs | **PARTIALLY REPRESENTED** | General path uses A/B/C/G. Vendored `BarRow` has A/B/C/D/E/F/G/J/K/O/R. There is no generic ordered leg collection. | Only A/B/C/G | Only A/B/C/G | Yes for simple one- and two-leg bars; most richer legs are unavailable downstream |
| U-bars | **REPRESENTED** for simple planar U-bars | Vision `bent_type_2`; vendored `shape="U"`, bend type 2; calculator `u_bar`; final A+B+G and hook fields | Yes, if the row reaches normalization | Yes | Yes, but the adapter can misinterpret engine total length as B and double-count legs |
| L-bars | **REPRESENTED** for simple planar L/right-angle bars | Vision `l_bar`; vendored `shape="L"`; calculator `right_angle`; final A+B and one hook | Yes | Yes | Yes for the simple form; specialized L shapes with extra dimensions are not cleanly preserved |
| Other bend types | **PRESENT IN CLASSIC/VENDORED ENGINE ONLY** as a full vocabulary; **PARTIALLY REPRESENTED** live | `vistadetail/engine/bend_types.py` defines numbered, S, T, and SP types and required dimensions; `BarRow` stores them. Live `BarRecord` explicitly names 2/11/27 and hoops but lacks most required dimensions. | Bend label may survive; full topology usually does not | Label and A/B/C/G only | Vendored rules can use them; the general calculator cannot faithfully consume most of them |
| Main segment vs legs | **PARTIALLY REPRESENTED** | `_normalize_bar_row()` defines B as main body, A/G as end legs. `BarRecord` comments are internally inconsistent (`dim_a` is also described as “Main span / gut length”). The adapter maps engine total `length_in` to B. | Yes, but semantics are not reliable across producers | Yes | Yes for general simple bends; semantic mismatch at adapter is unsafe |
| Longitudinal orientation | **PARTIALLY REPRESENTED** | Vision callout `spacing_direction`; many solver `notes`/`location` strings. `generate_bar_list_entry()` uses it transiently to select a span axis. | Not as a structured field; only prose may remain | Only prose in Location/Description | Yes for axis/quantity selection before it is discarded |
| Transverse orientation | **PARTIALLY REPRESENTED** | Same `spacing_direction` path and solver prose | Not structured | Prose only | Yes transiently |
| Vertical orientation | **PARTIALLY REPRESENTED** | `spacing_direction="vertical"` affects cage-height and support guards; `location` commonly carries “vertical” | Not structured | Prose only | Yes transiently |
| Horizontal orientation | **PARTIALLY REPRESENTED** | `spacing_direction="horizontal"` affects selected span; `location` commonly carries “horizontal” | Not structured | Prose only | Yes transiently |
| Reinforcement layers: top | **PARTIALLY REPRESENTED** | Free-text `location`/`notes`; solver rules name top mats; calculator keyword logic decides hooks and quantities | Free text only | Free text only | Yes through keyword parsing and rule-specific logic |
| Reinforcement layers: bottom | **PARTIALLY REPRESENTED** | Same as top | Free text only | Free text only | Yes through keyword parsing and rule-specific logic |
| Reinforcement layers: inner / outer | **PARTIALLY REPRESENTED** | Vendored rule notes and callout location can say inner/outer; no enum or placement coordinate | Free text only | Free text only | Rule-specific use only |
| Faces: inside / outside / each face | **PARTIALLY REPRESENTED** | Prompts and vendored rules emit these terms in `location`/`notes`; some solvers multiply quantities for “each face” | Free text only | Free text only | Yes in individual rules or text-based quantity multipliers; no face object survives |
| Mats | **PARTIALLY REPRESENTED** | “top mat”, “bottom mat”, “double mat”, “each way” occur in location/evidence; calculator has double-mat quantity recovery and mat-size context | Free text only | Free text only | Yes for count/hook/support-height logic; no mat entity or membership relation |
| Edge reinforcement | **PARTIALLY REPRESENTED** | Prompt/rule-specific `location` or separate schedule row; `bar_type="perimeter"` exists for one calculator behavior | As a row plus prose, not an edge attachment | Yes as prose/row | Yes for selected perimeter rules; no edge-to-bar relation |
| Corner reinforcement | **PARTIALLY REPRESENTED** | Rule/prompt text can create corner-specific rows; no corner identifier or geometric adjacency | Prose only | Prose only | Rule-specific only |
| Opening reinforcement | **PARTIALLY REPRESENTED** | Prompt/rules create “opening bars”/pipe-opening rows; no opening object or bar-to-opening relation | Prose only | Prose only | Yes for explicit templates such as D89A; generic schema does not model the opening |
| Standees / support bars | **PARTIALLY REPRESENTED** | Vision supports `bent_type_27`; `_detect_support_type()` and `_apply_support_height_rule()` infer standee/hairpin height; vendored bend type 26/27 supports richer legs. No durable support relationship to a mat. | Sometimes; can be dropped when thickness is missing | Only if a row survives | Yes, but multiple incompatible paths exist; current wingwall Type-27 standee is lost in the live bridge/calculator path |
| Cages | **PARTIALLY REPRESENTED** | Cage templates/callouts create vertical, hoop/ring, spiral, and rack-brace rows; rack-brace math uses cage dimensions | Separate schedule rows only; no cage container or connectivity | Rows/prose only | Yes for selected cage formulas |
| Rings / hoops | **PARTIALLY REPRESENTED** | `circular_hoop` has explicit `hoop_od_in` and `lap_length_in`; rectangular hoops/ties use perimeter formulas and prose; vendored T-types are richer | Shape and hoop fields can survive `BarRecord` | Shape labels survive, but OD/lap do not export | Yes for circular/perimeter calculations; no placed loop geometry |
| Bar-to-structure association | **PARTIALLY REPRESENTED** | `StructureRecord`, `structure_ref`, `structure_label`, dimensions. However `convert_barlist_to_records()` stamps `structure_key=f"page_{page_number}"`, not the originating structure's stable key. | Coarse refs yes; unique parent association no | Coarse refs yes | Solvers consume one structure dictionary at a time; final association is weakened |
| Bar-to-view association | **PARTIALLY REPRESENTED** | `plan_view_ref`, `governing_detail_ref`, `section_ref`, `source_details`, primary bbox and source-evidence bboxes | Yes | Yes | Used for provenance and review, not spatial bar placement |
| Plan/detail/section relationships | **REPRESENTED** as document references | `DetailLink`; `BarRecord.plan_view_ref`, `governing_detail_ref`, `section_ref`; `src/detail_refs.py` extraction | Yes as strings | Yes | Used for evidence routing/traceability, not for geometric projection between views |
| Cross-page relationships | **PARTIALLY REPRESENTED** | `src/cross_page_resolver.py` — `DetailAnchor`, `ResolvedLink`, `resolve_cross_page_links()`, `build_governing_detail_map()` store source structure/page, target page, match score | Only selected reference strings are copied to bars; resolved target-page identity is not a bar topology relation | Separate `cross_page_links.csv`; barlist has refs, not a physical equivalence link | Used to locate governing detail pages, not to fuse bars across views |
| Source bboxes / coordinates | **REPRESENTED** for evidence regions | `bbox_xywh` on structures, detail links, source evidence, and bars; `region_splitter.translate_bar_bboxes()` converts crop-relative boxes to page coordinates | Yes, including JSON list of multiple evidence bboxes | Yes | Used for review/crops/evidence, not as bar geometry |
| Structure dimensions | **PARTIALLY REPRESENTED** | Intermediate `dimensions` dictionary and template `InputField`s carry length/width/height/thickness/diameter; final `structure_dimensions` is a display string | Flattened string only | Yes as display text | Extensively used by calculators/templates before flattening |
| Concrete geometry | **PARTIALLY REPRESENTED** as scalar template parameters | Templates/rules model widths, heights, slab/wall/footing thicknesses and derived spans. There is no boundary, face topology, opening geometry, or solid/surface model. | Display dimensions only | Display dimensions only | Yes as scalar inputs to rule formulas |
| Cover | **INFERRED BUT NOT STORED** | Hard-coded/defaulted in many deterministic rules; `_extract_cover_in()` parses notes; calculations subtract it | No dedicated field | No | Yes transiently in length/support/loop formulas |
| Thickness / depth | **PARTIALLY REPRESENTED** | Intermediate `dimensions["thickness"]`, template inputs such as `*_thickness_in`, and solver-specific parameters | Only flattened into `structure_dimensions`; no typed final field | Display string only | Yes, including standee height and cover checks |
| Repeated physical bar shown in multiple views | **MISSING** | `SourceEvidence` can preserve multiple text/bbox observations for one merged schedule row, but `src/schedule_recovery.py` explicitly performs “No physical identity inference.” No instance/equivalence ID links depictions across plan/detail/section. | No | No | No |
| 2D / 3D / diagram bar geometry | **PARTIALLY REPRESENTED** only as schematic fabrication form | Evidence bboxes are 2D regions. Bend types plus dimensions allow HTML/UI bend icons (`src/export_html_barlist.py`) and vendored descriptions include isometric forms, but no stored bar polyline, vertices, local axes, 3D coordinates, or placement transform exists. | No geometric object | No | Solvers use scalar formulas, not geometric operations on a bar path |

## Why easy straight bars succeed while physical topology is missed

This is a combination of failures at different boundaries, not one cause.

### 1. Vision has only a narrow topology contract

`src/prompts_bar_takeoff_archetypes.py` asks for `shape_type` and A/B/C/G plus hoop OD/lap. It can therefore extract simple straight, L, U, selected numbered bends, and hoops. It cannot encode arbitrary segment sequences, D/E/F/H/J/K/O/R, bend vertices/radii as a complete form, a bar's placed orientation, face/layer as enums, or the same physical bar appearing in several views. Richer topology may remain only in `location`, `notes`, or `evidence_text`.

Result: some topology is never extracted into structured data.

### 2. Deterministic topology is narrowed by the vendored-engine adapter

`vistadetail.engine.schema.BarRow` can hold A/B/C/D/E/F/G/J/K/O/R. `src.vista_engine_adapter._bar_row_to_callout()` transfers only:

- `length_in` → `dim_b`
- `leg_a_in` → `dim_a`
- `leg_c_in` → `dim_c`
- `leg_g_in` → `dim_g`

It does not transfer `leg_b_in`, D/E/F/J/K/O/R, `source_rule`, or a generic bend-dimension map. Its shape map recognizes only `Str`, `L`, `U`, and `Hook`; all other tokens default to `straight` even when `bend_type` says otherwise.

Result: topology that the deterministic engine did create is lost or semantically relabeled before the general calculator sees it.

### 3. The general calculator consumes topology inconsistently

`generate_bar_list_entry()` has dedicated branches for circular hoops, rack braces, loop-like cage bars, explicit simple legs, and supports. Other paths reduce a callout to `length`, two hook strings, and prose. Many returned bar dictionaries do not propagate the input `shape_type`; `_normalize_bar_row()` then re-infers `bar_shape` from location/description/hooks.

Support bars have a separate override: `_apply_support_height_rule()` requires a usable structure thickness and returns `None` when it cannot obtain one. This can remove an otherwise explicit standee row rather than preserve it with review status.

Result: the solver consumes simple topology, re-infers other topology, and can discard support topology.

### 4. `BarRecord` cannot preserve the vendored bend vocabulary

`BarRecord` has only A/B/C/G and two hook fields. There is no generic dimension map, ordered segment list, bend list, radius-per-bend, placement, layer/face enum, or multi-view identity. Even a perfect Type-27 extraction needs B/C/D/E/F, which the final schema cannot store cleanly.

Result: richer bend topology must be flattened even if extraction and solver logic were correct.

### 5. CSV export narrows the record again

`src/export.py` exports bar/bend/chart labels, A/B/C/G, hooks, and cut lengths. It omits `shape_type`, hoop OD/lap, family-source/table-family, and full conflict JSON.

Result: some structured information that reaches `BarRecord` is unavailable to the principal barlist export.

## One bent-bar trace: D84 Type-A wingwall wall spreader

This trace uses the existing deterministic example locked by `tests/test_wingwall_abc_golden.py`: Type A, load case 1, wall height 6 ft, wall length 10 ft, one structure. A focused local audit probe used only current deterministic code; no API or benchmark was run.

### A. Drawing/extracted evidence

The dispatcher accepts the structure-level evidence as:

```python
caltrans_params = {
    "plan_code": "WINGWALL",
    "wingwall_type": "A",
    "load_case": 1,
    "wall_height_ft": 6.0,
    "wall_length_ft": 10.0,
    "num_structures": 1,
}
```

At this point there is no extracted physical spreader path. `src.parametric_dispatcher.apply_parametric_solvers()` resolves this to `VISTA_WINGWALL`; the shape comes from deterministic rules, not Vision.

### B. Vendored intermediate representation

`vistadetail/engine/rules/wingwall_rules.py::rule_ww_abc_spreaders()` creates the first spreader as:

```text
BarRow(mark="WSP1", size="#4", qty=6,
       length_in=18, shape="U", bend_type="2",
       leg_a_in=6, leg_b_in=6, leg_g_in=6,
       notes="Wall spreader (gap 0'-6\")")
```

Topology is explicit here: a 6-inch main gap with two 6-inch legs. `length_in=18` is the engine's complete bar length. The generated/golden schedule length is 1'-6".

### C. Adapter boundary

`src.vista_engine_adapter._bar_row_to_callout()` produces the current live callout (the engine's mark allocator assigns `402`):

```text
qty=6, size=#4, mark=402, shape_type=bent_type_2, bend_chart_type=2,
dim_a=0-6, dim_b=1-6, dim_g=0-6
```

This is the first semantic loss. `leg_b_in=6` is ignored, while total `length_in=18` is stored as `dim_b`. The callout now describes 6 + 18 + 6 inches rather than the engine's 6 + 6 + 6 inches.

### D. General calculator, shape, legs, and cut length

`src.rebar_calculator.generate_bar_list_entry()` treats `dim_b=1-6` as the body and A/G as hooks. Its returned bar dictionary no longer carries `shape_type`, but `_normalize_bar_row()` recovers a U classification from the two hook fields.

The observed calculated row is:

```text
length=1-6
hook_left=0-6, hook_right=0-6
bar_shape=u_bar, bend_type=2, bend_chart_type=2
dim_a=0-6, dim_b=1-6, dim_g=0-6
estimated_cut_length=2-6
jip_deduction=0-2
fabricator_cut_length=2-4
```

Topology labels survive, but the segment semantics are wrong. The engine's complete 1'-6" bar has become a 2'-6" geometric sum before a 2-inch deduction.

### E. `BarRecord`

`src.bar_takeoff.convert_barlist_to_records()` preserves the values above in `BarRecord`: mark 402, U/type-2 labels, A/B/G, hooks, and the 2'-6"/2'-4" cut-length values. `shape_type` is already `None` because the general calculator did not propagate it.

The record has no physical placement, layer/face enum, bar path, link to the two wall faces it spreads, or stable structure key beyond `page_<n>`.

### F. Export

`src.export.export_bar_takeoff()` exports `BarShape=u_bar`, `BendType=2`, `BendChartType=2`, A/B/G, hooks, and both cut lengths. It cannot reveal that B came from the engine's total bar length rather than `leg_b_in`, because that provenance and original leg value were discarded at the adapter.

### Adjacent proof: the standee is lost completely

The same deterministic fixture creates a Type-27 standee (`WST`, allocated mark `401`) with:

```text
length_in=57, shape="S", bend_type="27",
leg_b_in=18, leg_c_in=8, leg_d_in=5
```

The adapter defaults unknown shape `S` to `shape_type="straight"`, drops B and D, maps total 57 to `dim_b`, and retains only C=8 plus the bend label 27. In the current full chain, `_apply_support_height_rule()` detects “standees,” cannot find a structure thickness in this wingwall input, returns `None`, and the row never reaches `BarRecord` or export. The focused audit probe produced 10 final rows from the engine's 11 rows; the missing row was this standee.

This is direct evidence that the standee weakness is not only a Vision problem: deterministic topology exists, is narrowed by the adapter, and is then dropped by the general solver.

## End-to-end survival summary

| Information | Vision IR | Vendored `BarRow` | General calculated row | `BarRecord` | CSV |
|---|---:|---:|---:|---:|---:|
| Mark/size/aggregate quantity | Yes | Yes | Yes | Yes | Yes |
| Simple straight/L/U class | Yes | Yes | Re-inferred/yes | Yes | Yes |
| Broad bend-type label | Selected | Yes | Sometimes | Yes | Yes |
| A/B/C/G | Yes | Yes | Yes, with producer-dependent semantics | Yes | Yes |
| D/E/F/H/J/K/O/R | No | Yes | No | No | No |
| Ordered segments / bend sequence | No | No | No | No | No |
| Bar path coordinates | No | No | No | No | No |
| Orientation enum | Yes (`spacing_direction`) | Usually prose/rule context | Used then dropped | No | No |
| Layer / face enum | No; prose | Prose/rule context | Prose | Prose | Prose |
| Physical instance identity | No | No | No | No | No |
| Multiple depictions of same physical bar | No | No | No | No | No |
| Evidence page bbox | Yes | No | Yes when Vision-sourced | Yes | Yes |
| Concrete scalar dimensions | Yes | Template params | Used | Flattened string | String |
| Concrete/bar placed geometry | No | No | No | No | No |

## Concepts the current schema cannot cleanly represent

The current final schema cannot cleanly encode:

- an arbitrary bent bar as an ordered set of straight/curved segments and bends;
- bend dimensions beyond A/B/C/G, including the D/E/F/H/J/K/O/R dimensions already used by vendored bend types;
- the difference between total cut length, overall dimension, and a named main segment in a producer-independent way;
- a physical bar instance distinct from its schedule family/mark and aggregate quantity;
- one physical bar observed in plan, detail, and section as the same object;
- a bar's local orientation and placement in or on concrete;
- explicit top/bottom/inner/outer layer and inside/outside/each-face membership;
- attachment to a particular concrete face, edge, corner, opening, mat, cage, or support target;
- concrete boundary/face/opening geometry or a local coordinate frame;
- a 2D/3D bar path, placement transform, or projection relationship between views;
- Type-27 standee topology and other multi-leg bend types without flattening or dropping dimensions;
- cover as a sourced, durable value associated with a face or bar family.

## Five most important findings

1. VistaProgram currently models schedule rows and simple fabrication shapes, not placed physical reinforcement.
2. The vendored engine already knows substantially more bend topology than the live `BarRecord` schema can carry.
3. `_bar_row_to_callout()` is the largest active topology-loss boundary: it drops most leg dimensions and conflates total length with the B body dimension.
4. Orientation, layers, faces, mats, edges, corners, and openings mostly survive only as prose after transient solver use; they are not durable topology.
5. Missing standees/support steel is demonstrably an end-to-end combination: a Type-27 standee can be generated deterministically, narrowed by the adapter, then removed by the support-height path before `BarRecord`.
