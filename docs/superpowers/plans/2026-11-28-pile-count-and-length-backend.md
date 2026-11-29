# Pile Count and Pile Length (backend) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On a pile job, read each support's pile count and cut-off / tip elevations once, attach them to the matching cage, hold anything counted or derived until the estimator confirms it, and expose the count without changing `Quantity`.

**Architecture:** New module `src/foundation_read.py` (pure parsing / trust / attach functions + one model-call adapter). The pipeline runs it once per job before the page loop, behind `VISTA_FOUNDATION_READ=1` (default off). Facts reach the cage through `struct["foundation"]`; the cage depth goes through the existing UNRESOLVED path; the count rides the classic payload. The Release panel gets two fields on top of #70.

**Tech Stack:** Python 3.11, anthropic SDK 0.86, PyMuPDF, pytesseract (already used by `src/ingest.py`), pytest.

**Spec:** `docs/superpowers/specs/2026-11-28-pile-count-and-length-design.md` (approved 2026-11-28, per-cage rows + cage count).

**Base:** new branch `pro/pile-count-length` from `pro/held-value-release` (#70). Merge order #72, #70, this. The Takeoff screen / export (cnstruct_v1) is a separate plan.

## Global Constraints

- `barlist.csv` columns and `Quantity` meaning unchanged. `classic_barlist.json` gains `cage_count` (additive; document in `docs/OUTPUT_CONTRACT.md` §1a).
- Flag `VISTA_FOUNDATION_READ` default off: with it off, every existing test and replay is byte-identical.
- One model call per job, only when a page matches pile wording. Opus 5.5 rejects forced tool choice: use `tool_choice={"type": "auto"}` and treat a reply without a `tool_use` block as "not read".
- Every value needs a verbatim that contains the value; otherwise it is dropped to `missing`.
- Never cut-ready from an INFERRED count or a DERIVED length. Never a total from an unconfirmed count.
- Synthetic tests only; no job names, paths or values in git.
- VistaProgram commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. No push without owner OK.
- Run tests with `/Users/osmb/VistaSteel/VistaProgram/.venv/bin/python -m pytest tests -q -p no:cacheprovider`.

## Review Focus

1. A reply with no tool call, or a tool call that fails the schema: expected no facts attached, cage runs exactly as today. Test in Task 3.
2. Two supports with the same pile type but different elevations: expected counts add, length UNRESOLVED (conflict), verticals held. Test in Task 4.
3. A cage whose read printed its own depth: expected the printed depth wins; a different foundation length is a conflict (held), never a silent override. Test in Task 5.
4. Counted 12 on the plan but a support row prints 10: expected `how: conflict`, count held, both shown. Test in Task 1.
5. Flag off: expected no OCR pre-pass and no model call. Test in Task 6.

---

## File Structure

- Create `src/foundation_read.py`: schema, prompt, `classify_support`, `find_pile_pages`, `table_crop`, `call_foundation_model`, `attach_foundation`.
- Modify `src/parametric_dispatcher.py:924` area: after `_cage_params_to_dims`, apply `struct["foundation"]`.
- Modify `src/cage_engine.py:273` area: pop `_cage_count` from dims into the contract.
- Modify `src/export.py` (`export_classic_barlist` structure payload): carry `cage_count`.
- Modify `src/pipeline.py` `run()`: pre-pass before the page loop, behind the flag.
- Modify `src/clearance_approval.py` (#70): fields `cage_depth_ft` (row field) and `cage_count` (structure field).
- Modify `docs/OUTPUT_CONTRACT.md` §1a.
- Tests: `tests/test_foundation_read.py`, `tests/test_foundation_cage.py`, `tests/test_foundation_release.py`.

---

### Task 1: Trust rules (pure)

**Files:** Create `src/foundation_read.py`; Test `tests/test_foundation_read.py`

**Interfaces — Produces:**
- `SCHEMA: dict` (tool input schema; fields as the spec's "Foundation read" section, plus per support `alt_counts: [{value, verbatim, how}]` for any second count the reader sees; `conflict` is computed, never read).
- `classify_support(s: dict) -> dict` returning
  `{"location": str, "pile_type": str, "diameter_in": float | None,`
  ` "count": {"value": int | None, "class": "OBSERVED" | "INFERRED" | "CONFLICT" | None, "evidence": str},`
  ` "length_in": {"value": float | None, "class": "OBSERVED" | "DERIVED" | None, "evidence": str, "breakdown": dict},`
  ` "missing": list[str]}`
- `quote_holds(value, verbatim) -> bool`: the verbatim contains the value (`30` in `CIDH 24"X30'`, `+55.0`, `310.0`).

Rules (pinned):
- count `how` in (`printed_in_table`, `printed_note`) -> OBSERVED; (`pile_symbols_counted_on_plan`, `coordinate_rows_counted`) -> INFERRED; `not_found`/null -> None.
- A support carrying both a printed count and a counted count (`alt_counts` list in the read) that differ -> CONFLICT, value None, evidence lists both.
- length: printed `pile_length_ft` -> OBSERVED (inches). Else cut-off and specified tip both printed -> DERIVED = (cutoff - tip) * 12, breakdown `{cutoff_ft, tip_ft}`. Else None. Design tips are evidence only.
- Any value whose quote fails `quote_holds` -> treated as absent, reason added to `missing`.
- `diameter_in` parsed from `pile_type` (`24"`, `24 in`, `2'-0"`).

- [ ] **Step 1: Failing tests** — one per rule: printed count OBSERVED; counted INFERRED; conflict; printed length wins over elevations; derived length 30' -> 360.0 DERIVED with breakdown; cut-off missing -> length None and "cut-off" in missing; quote `"+55.0"` for 55.0 holds, quote `"see table"` for 55.0 fails; diameter from three formats.
- [ ] **Step 2: Run** `... -m pytest tests/test_foundation_read.py -q` -> FAIL (module missing).
- [ ] **Step 3: Implement** `classify_support`, `quote_holds`, `SCHEMA`.
- [ ] **Step 4: Run** -> PASS.
- [ ] **Step 5: Commit** `feat(pro): foundation read trust rules`.

### Task 2: Find the pile page and crop the table (pure)

**Files:** Modify `src/foundation_read.py`; Test `tests/test_foundation_read.py`

**Interfaces — Produces:**
- `PILE_WORDS = ("PILE DATA", "CIDH", "CISS", "TIP ELEV", "CUT-OFF", "CUT OFF")`
- `find_pile_pages(pages: dict[int, list[dict]]) -> list[int]`: page numbers whose words (each `{"text", "bbox"}`) contain any of `PILE_WORDS` as consecutive tokens, ordered by hits desc.
- `table_crop(img: PIL.Image, words: list[dict]) -> PIL.Image | None`: box from 30% page width left of the "PILE"+"DATA" heading to the right edge, 15% height above to 25% below (the experiment's margins). None when no heading.

- [ ] **Step 1: Failing tests** with synthetic word lists: heading found -> crop size matches the margins on a 1000x800 blank image; no heading -> None; page with "CIDH" only ranks below a page with "PILE DATA" + "TIP ELEV".
- [ ] **Step 2–4:** fail, implement, pass.
- [ ] **Step 5: Commit** `feat(pro): find the pile table page`.

### Task 3: Model call adapter

**Files:** Modify `src/foundation_read.py`; Test `tests/test_foundation_read.py`

**Interfaces — Produces:**
- `call_foundation_model(client, model: str, full: PIL.Image, table: PIL.Image | None, debug_dir: Path | None) -> dict | None`: one `messages.create` with both images (each kept within 2560 px / 3.6 MP, same rule as `llm_claude.model_view_size`), `tools=[{"name": "pile_data", "input_schema": SCHEMA}]`, `tool_choice={"type": "auto"}`, prompt from the experiment ("only printed values; quote each; null if not visible; say how a count was found; answer only by calling the tool"). Returns the tool input, or None for no tool call / API error. Writes `debug_dir/calls/<ts>_foundation_read/{request.json, response_parsed.json, usage.json}` like other calls.
- `read_foundation(client, model, page_images: dict[int, Path], page_words: dict[int, list], debug_dir) -> list[dict]`: find page, crop, call, `classify_support` each support. `[]` when nothing found.

- [ ] **Step 1: Failing tests** with a fake client object: tool_use reply -> classified supports; text-only reply -> `[]`; client raising -> `[]`; request has `tool_choice == {"type": "auto"}` and two image blocks.
- [ ] **Step 2–4:** fail, implement, pass.
- [ ] **Step 5: Commit** `feat(pro): foundation read model call`.

### Task 4: Attach facts to cages (pure)

**Files:** Modify `src/foundation_read.py`; Test `tests/test_foundation_read.py`

**Interfaces — Produces:**
- `attach_foundation(structs: list[dict], supports: list[dict]) -> list[dict]`: sets `struct["foundation"] = {"count": ..., "length_in": ..., "supports": [locations], "why": str}` on each cage struct (has `cage_params`, archetype `drilled_shaft_cage`) per the spec's attach rules; returns the structs.
- Cage diameter = `cage_params.hole_diameter` parsed with `param_extract.normalize_dim` (inches).

Rules (pinned): match = diameter equal (±0.5") AND (a support location token appears in the cage label/refs, OR exactly one support exists). Several matching supports: counts add (class = weakest: CONFLICT > INFERRED > OBSERVED), lengths must agree within 1" else `length_in.class = "CONFLICT"`. One support matching two cage structs: attach to neither (`why` says so). No match: no key.

- [ ] **Step 1: Failing tests:** single support single cage; two abutments same type -> count 8 from 4+4; two supports different tips -> length CONFLICT; diameter mismatch -> nothing; one support, two cage details -> nothing on either.
- [ ] **Step 2–4:** fail, implement, pass.
- [ ] **Step 5: Commit** `feat(pro): attach foundation facts to cages`.

### Task 5: Cage depth and count into the engine and export

**Files:** Modify `src/parametric_dispatcher.py` (after line 924 `_cage_params_to_dims`), `src/cage_engine.py` (near line 273), `src/export.py` (`export_classic_barlist` structure dict), `docs/OUTPUT_CONTRACT.md` §1a; Test `tests/test_foundation_cage.py` (reuse `_circ`, `_run` from `tests/test_cage_dimension_referent.py`)

**Interfaces:**
- Consumes: `struct["foundation"]` from Task 4.
- Produces: `_apply_foundation(struct, dims, info) -> None` in `parametric_dispatcher.py`; contract key `cage_count = {"value", "class", "evidence"}`; `classic_barlist.json` structure key `cage_count`.

Rules (pinned):
- Depth: only when `cage_depth_ft` is absent or its provenance is UNRESOLVED from an absent reading. OBSERVED foundation length -> `cage_depth_ft` OBSERVED. DERIVED -> value set, provenance UNRESOLVED, evidence `"derived from the pile table: cut-off <c> − tip <t> = <L>"` (so the existing `_UNVERIFIED_DIMENSION_ROWS` withholds the verticals). CONFLICT -> UNRESOLVED with both values in evidence.
- A printed extension on the cage's own depth reading (a reading clause with "extension" / "projection" / "embed into") is added to the depth and named in the evidence; never taken from anywhere else.
- A printed cage depth that differs from the foundation length by more than 1" -> the depth runs UNRESOLVED with both values (conflict).
- Count: `dims["_cage_count"]`, popped in `cage_engine` beside `_shop_shape_rule` into `contract["cage_count"]`; rows and `Quantity` untouched.

- [ ] **Step 1: Failing tests:** derived length + "not shown" depth -> verticals listed, no cut, evidence names cut-off and tip; observed length -> verticals cut-ready at length − clears; printed depth 20' vs foundation 30' -> UNRESOLVED; count INFERRED 8 -> `classic_barlist.json` structure has `cage_count.value == 8` and every row's `Quantity` equals the run without foundation.
- [ ] **Step 2–4:** fail, implement, pass.
- [ ] **Step 5:** add the §1a contract line; commit `feat(pro): pile length feeds cage depth; cage count on the payload`.

### Task 6: Pipeline wiring behind the flag

**Files:** Modify `src/pipeline.py` `run()` (before `for p in tqdm(page_artifacts, ...)`, line ~481) and the page cage pass call (line ~857); Test `tests/test_foundation_read.py`

**Interfaces — Produces:** `_foundation_prepass(page_artifacts, extractor, debug_dir) -> list[dict]` in `pipeline.py`. Uses `p.words` when the page has at least `AUTO_OCR_MIN_WORDS` words, else `ocr_words_for_page(p.image_path)` (separate copy; `p.words` not touched). Uses `extractor.client` and `extractor.model`. The supports list is passed to `run_page_cage_pass(..., foundation=supports)`, which calls `attach_foundation` on the collected cage reads before solving.

- [ ] **Step 1: Failing tests:** flag unset -> `_foundation_prepass` never called (monkeypatch to raise) on a tiny run of an existing synthetic fixture; flag set with a stub `read_foundation` -> the cage struct reaching `apply_parametric_solvers` carries `foundation`.
- [ ] **Step 2–4:** fail, implement, pass.
- [ ] **Step 5: Full suite** -> same pass count as base + new tests. Commit `feat(pro): foundation read pre-pass (flag, default off)`.

### Task 7: Release panel fields (on #70)

**Files:** Modify `src/clearance_approval.py`; Test `tests/test_foundation_release.py`

**Interfaces — Produces:**
- `DEPTH = "cage_depth_ft"` in `HELD_FIELDS`; `FIELD_SPECS[DEPTH] = {"kind": "enter", "unit": "in", "min": 12.0, "max": 1200.0}`; `field_options` shows the breakdown; `apply_held_value(DEPTH, ...)` sets the depth OBSERVED with `accepted_by`, the recalc releases the verticals/spiral when nothing else holds them.
- `COUNT = "cage_count"`: structure field, `FIELD_SPECS[COUNT] = {"kind": "enter", "unit": "cages", "min": 1, "max": 500, "integer": True}`; listed in `pending_items` once per cage (family `"structure"`), no row recalculation; an approval sets `cage_count.accepted_by` on the stored structure; `row_patches` returns nothing for it.

- [ ] **Step 1: Failing tests:** derived depth pending -> approve 384 -> verticals released at the engine length; approve then withdraw -> held again; a cage with another open hold stays held after the depth approval; count INFERRED 8 pending -> approve 8 -> no row changes, payload shows accepted; count value 8.5 rejected; count 0 rejected; reviewer not on the allowlist -> 403 path unchanged.
- [ ] **Step 2–4:** fail, implement, pass.
- [ ] **Step 5: Commit** `feat(pro): release panel fields for pile length and cage count`.

### Task 8: $0 replay and full check

- [ ] **Step 1:** private script (outside git, in the experiments folder) feeds the recorded experiment reads (`e5_reads.json`) into `classify_support` + `attach_foundation` + the cage path on the two recorded real-job cage reads. Expected: both counts attached as INFERRED; each depth held until confirmed (embed into the abutment not modelled).
- [ ] **Step 2:** full suite; scoreboard replay with the flag off -> no drift.
- [ ] **Step 3:** report: what releases after confirming each held value, and what stays (spiral zones, abutment embed).
