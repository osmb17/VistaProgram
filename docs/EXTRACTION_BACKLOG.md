# Extraction Improvement Backlog

**Status:** BANKED — not scheduled. Nothing here is implemented.
**Gate:** Items 1–4 must not land before the first pinned 20-case baseline run.

Changing a prompt or the extraction contract before the baseline exists destroys
the number the baseline is meant to produce. The baseline is also what tells us
whether these are worth doing at all: if it shows extraction is accurate and the
loss is downstream, items 1–4 are wasted effort aimed at the wrong layer.

Each item records the evidence, the concrete change, why it is gated, and how we
will know afterwards whether it worked.

---

## Source

Reviewed 2026-08-30: `engineering-diagrams-parsing-master/ExtractImages` — the
dataset-generation pipeline behind **Enginuity** (Seefried et al., 2026,
`arxiv.org/html/2606.03410`), a figure↔parts-table benchmark for engineering
diagrams.

Different domain (military/aviation parts catalogs: SMR codes, NSN, CAGEC, UOC),
but a near-identical problem shape:

| Enginuity | VistaProgram |
|---|---|
| `figure_path → tsv_path` manifest | `input_pdf → expected_pdf` pair manifest |
| parts table: `item_no, part_no, description, uoc, quantity` | barlist: `BarMark, BarSize, Quantity, Location, …` |
| "figure + the parts list that belongs to it" | "drawing + its barlist" |
| `create_local_manifest.py` accept/reject | `tools/goldlabel/verify.py` |

The prompt *content* is not reusable. The techniques are.

**Do not adopt its dependencies.** `requirements.txt` is a full ML research
environment — torch, vllm, CUDA 12, ultralytics, transformers,
unstructured-inference. Multiple GB, and every item below needs zero new
packages. Also skipped: `unstructured` for figure/table detection
(`region_splitter.py` already does OpenCV projection profiles), and their 200 DPI
pdf2image render (we render 300 DPI via PyMuPDF, and their pages are letter-size
manual pages, not 36×24 sheets).

The repo ships **no dataset** — `data/` is gitignored and absent. It is tooling
only, so there is no Enginuity gold to score against without running their
pipeline over manuals we supply. Not a substitute for baseline20.

---

## 1. An affirmative "nothing here" signal — HIGH

**The hole.** `ClaudeExtractor._call` returns `{"structures": []}` when JSON
recovery fails entirely ([llm_claude.py](../src/llm_claude.py)). That is
byte-identical to a successful call on a page with no rebar. A crashed call and
an empty page are currently the same event, and the audit flagged this as
loss point D-9.

**Their pattern.** The extraction prompt carries a CRITICAL rule: if the image is
not a parts list — an index, a cross-reference, a List of Effective Pages, a
figure — emit *only the header row*. An affirmative empty result that cannot be
confused with a failure.

**The change.** Have the extraction prompt emit an explicit not-applicable marker
(e.g. `{"structures": [], "page_applicable": false}`) and have `_call` return a
structurally different value on recovery failure, so the two are distinguishable
downstream and countable in the run report.

**Why gated.** Touches the extraction prompt and the parsed-response contract.

**How we will know.** `vlm_eval` already counts `malformed_calls` and
`empty_calls` separately. Today it infers the split from artifacts on disk; this
change makes the model state it. Watch `collar_example` — the near-empty
false-positive probe is the case this most affects.

---

## 2. Deterministic sanitization instead of a second billed call — HIGH

**The cost.** Our recovery ladder is `_clean_json_text` →
`_fix_unescaped_inch_symbols` → `json.loads` → `_try_extract_first_json_object`
(3 strategies) → **`_try_repair_with_instructor`, which spends another API call**
→ `{"structures": []}`.

**Their pattern.** `_strip_fences` → `_fix_numeric_o` → `_enforce_tsv`, all
local, never re-calling the model. Note the O→0 rule is context-guarded:

```python
re.sub(r'(?<=[0-9.])O(?=[0-9.])', '0', text)   # only BETWEEN digits
```

It cannot corrupt a real letter O. Same conservatism as `vlm_eval.norm_size`,
which returns None rather than coercing a nonsense size.

**The change.** Add a local repair pass before the billed repair call, and count
how often each rung of the ladder fires. We currently do not know whether
`_try_repair_with_instructor` is load-bearing or dead weight.

**Why gated.** Changes what reaches the parser, which changes extraction output.

**How we will know.** Per-rung counts in the run report; the billed-repair rate
should drop toward zero without `malformed_calls` rising.

---

## 3. Structural discriminators instead of semantic reasoning — HIGH

**Their hardest problem.** A kit item lists sub-components (NUT, SCREW, WASHER)
beneath it that must not become rows. Rather than asking the model to reason
about what a sub-component *is*, they point at a **visual marker**: every
sub-component line carries its own figure-item tag (`"2) 208-14"`) in an adjacent
column. Their wrapped-text rule is equally concrete — `"PARTS KIT,HINGE TAI"` +
`"HINGE,BUTT"` joins; `"PARTS KIT,HINGE TAIL"` + `"NUT,SELF-LOCKING"` does not.

**Our equivalent.** CLAUDE.md §2: a real schedule row usually outranks a broad
layout note, and both describing the same bars must not double-count. Plus legend
rows split across stacked short lines, which `_augment_with_legend_rows` already
fights with a crop pass.

**The change.** Where the drawing carries a visual tell that separates the two
cases, state the tell in the prompt instead of asking for judgement.

**Why gated.** Prompt change, directly affects extraction.

**How we will know.** `downstream_added` and the dedup counters
(`_deduplicate_bars`, `_dedup_table_family_rows`) should fall without recall
dropping.

---

## 4. Name the decoy columns explicitly — HIGH

**Their pattern.** The prompt enumerates the decoys by name: SMR code, NSN, and
CAGEC sit beside PART NUMBER, and only PART NUMBER goes in `part_no`.

**Ours is already written down, just not in the prompt.** CLAUDE.md: *"far-right
numeric columns may be weight/totals, not quantity; leftmost numeric tokens may
be row IDs, not bar marks."*

**This is concrete right now.** The aSa fabricator table transcribed for
baseline20 (SB3126, SB3153) has columns:

```
Item# · Mult · Qty · Total Qty · Size/Grade · Length · Mark · Total Lbs · Remarks
```

Four numeric decoys for Quantity, and `Item#` is a decoy for Mark — exactly the
two failure modes CLAUDE.md warns about. `Total Qty` (= Mult × Qty) is the
fabricated quantity; `Qty` alone undercounts every multiplied row.

**The change.** Name `Item#`, `Mult`, `Total Lbs` and `Remarks` as decoys in the
schedule prompt, and state that `Total Qty` is the quantity when both it and
`Qty` are present.

**Why gated.** Prompt change.

**How we will know.** Per-case Quantity and Mark F1 on the three aSa cases
(SB3126, SB3153_P1, SB3153_P2), which `vlm_eval` reports separately.

---

## 5. `drop_adjacent_duplicates` in the label verifier — SAFE TO DO NOW

**The one item not gated.** It touches
[tools/goldlabel/verify.py](../tools/goldlabel/verify.py) only — no prompt, no
model, no extraction, no calculator. It improves the labels *before* sign-off
rather than changing what we measure.

**Their pattern.** Before accepting a TSV: drop columns ≥95% NaN, drop a column
≥90% identical to its left neighbour, then require both `item_no` and
`description` to survive with at least one data row. A parse that loses its key
columns is rejected, not stored.

**Why it matters here.** The baseline20 transcriber reconstructs the aSa table by
gap-midpoint column spans. When two spans overlap, the same value lands in two
columns — and `verify.py` has no check for that today. It would have caught the
same class of bug as the three defects the verifier already found (bend
annotations read as rows, the dropped `F#` row, the mis-split `#2` size).

**The change.** Add an adjacent-duplicate-column check to `verify.py`, reported
as a hard error.

---

## Not adopted (recorded so it is not re-litigated)

| Thing | Why not |
|---|---|
| `cache_control: ephemeral` on the system prompt | Token optimization — explicitly out of scope for the baseline work. Revisit only after cost becomes the question. |
| `unstructured` figure/table detection | Heavyweight dependency; `region_splitter.py` covers this with OpenCV. |
| Their 200 DPI pdf2image render | We render 300 DPI with PyMuPDF, on much larger sheets. Note their pages hit the same ~1568px API downscale ours do. |
| The prompt content itself | SMR / NSN / CAGEC / UOC have no rebar analogue. |
| `requirements.txt` | Full ML research environment. Would wreck our dependency surface for zero gain. |

---

## Sequencing

```
detailer sign-off  →  first pinned 20-case run  →  read the A/B split
                                                     ↓
                          extraction is the problem  →  items 1–4
                          downstream is the problem  →  none of the above
```

Item 5 may land at any time.
