"""
Build a model-training dataset from the local Box full-plan corpus.

The corpus (`data/gold/box_fullplan_examples`, harvested from the Vista Steel
Box account) contains Vista shop drawings and release barlists. A shop-drawing
sheet is a self-contained supervised pair: the drawing, the detailer's own
line-item barlist and the bend chart all live on one vector page. That barlist
is a HUMAN answer, so mining it is legitimate ground truth — the same boundary
`tools/goldlabel/README.md` draws. Nothing here is produced by asking a model
what a drawing means.

One mining pass produces one page-level record; three task views are derived
from those records so no re-mining is needed when the task changes:

  views/extraction.jsonl      page image -> the detailer's barlist rows
  views/classification.jsonl  page image -> structure types / page role
  views/conventions.jsonl     one row per shop-convention bar (standees, top
                              support, bury bars, spreaders) — the rows that
                              never appear on a customer drawing

Quality gate (strict, the default): a page enters the dataset only when the
sum of its parsed `Total Lbs` reconciles with the weight stated on the sheet
to within `--weight-tolerance` percent. That is the same arithmetic check
`tools.mine_shop_drawings` prints as OK/MISMATCH. Pages the miner read only
partially do not silently become noisy labels; they are recorded in
`quarantine.jsonl` with their ratio and excluded from every view.

Splits are assigned by JOB FOLDER, never by page: two sheets from one job are
near-duplicates, and letting them straddle train/val would leak.

Labels are `review_status: unverified_mined`. The gate is arithmetic, not a
detailer's signature — see DATASET_CARD.md.

Usage:
    python -m tools.build_training_dataset --out data/training/box_v1
    python -m tools.build_training_dataset --out /tmp/probe --limit 40 --dry-run
"""

from __future__ import annotations

import argparse
import concurrent.futures as futures
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import fitz  # PyMuPDF

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.mine_shop_drawings import BarlistRow, MinedSheet, mine_pdf  # noqa: E402

DEFAULT_CORPUS = REPO_ROOT / "data" / "gold" / "box_fullplan_examples"
BUILDER_VERSION = "1.0.0"

# Structure-type vocabulary, as observed across the corpus and recorded in the
# corpus INVENTORY.md. Matched against section headers, the sheet's job name
# and the filename. Ordered specific-before-generic; bare "wall" deliberately
# excludes headwall/wingwall so a headwall sheet is not also tagged "wall".
_STRUCTURE_PATTERNS: List[Tuple[str, str]] = [
    ("headwall", r"headwall|head wall"),
    ("wingwall", r"wingwall|wing wall|warped ww|\bww\b"),
    ("wall", r"(?<!head)(?<!wing)(?<!head )(?<!wing )wall"),
    ("slab", r"\bslab\b|podium"),
    ("footing", r"footing|\bftg\b|\bfdn\b|foundation"),
    ("cage_pier", r"\bcage\b|\bpier\b|drilled shaft|\bcidh\b"),
    ("deck", r"\bdeck\b"),
    ("abutment", r"abutment|\babut\b|backwall"),
    ("inlet", r"\binlet\b|catch basin"),
    ("beam", r"\bbeam\b|\bgirder\b"),
    ("barrier", r"barrier|\bmgs\b|guardrail"),
    ("curb", r"\bcurb\b|\bgutter\b"),
    ("column", r"\bcolumn\b|\bcol\b|moment frame"),
    ("pad", r"\bpad\b|equipment pad"),
    ("culvert", r"culvert|\brcb\b|\bbox\b"),
    ("stair", r"\bstair\b"),
    ("vault", r"\bvault\b|wet well|lift station"),
    ("junction", r"junction"),
    ("manhole", r"manhole|\bmh\b"),
    ("encasement", r"encasement|encase"),
]
_STRUCTURE_RE = [(name, re.compile(pat, re.IGNORECASE)) for name, pat in _STRUCTURE_PATTERNS]

# Which shop convention a row encodes. Narrower than the miner's catch-all
# convention regex so the conventions view carries a usable class label.
_CONVENTION_KINDS: List[Tuple[str, str]] = [
    ("standee", r"standee"),
    ("top_support", r"top\s*support|\btop\s*spt\b"),
    ("bury_bar", r"bury"),
    ("spreader", r"spreader"),
    ("dowel", r"\bdwls?\b|dowel"),
    ("chair", r"\bchair\b"),
    ("rack_brace", r"rack brace"),
    ("support_other", r"support"),
]
_CONVENTION_KIND_RE = [(name, re.compile(pat, re.IGNORECASE)) for name, pat in _CONVENTION_KINDS]

# Bar sizes we are willing to normalise to. Anything else is left unnormalised
# and flagged rather than coerced — a wrong size is worse than a missing one.
_VALID_SIZES = {2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 14, 18}


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _slug(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return s[:80] or "unnamed"


def normalize_bar_size(raw: str) -> Optional[str]:
    """
    Conservative size normalisation: '#5', '5', 'F#5', '#5 (60)' -> '#5'.

    Returns None when the token is not unambiguously one of the standard bar
    sizes, so the caller can flag the row instead of inventing a size.
    """
    if not raw:
        return None
    m = re.search(r"#?\s*(\d{1,2})", raw)
    if not m:
        return None
    n = int(m.group(1))
    return f"#{n}" if n in _VALID_SIZES else None


def convention_kind(remarks: str) -> Optional[str]:
    for name, rx in _CONVENTION_KIND_RE:
        if rx.search(remarks or ""):
            return name
    return None


def structure_types(*texts: str) -> List[str]:
    blob = " ".join(t for t in texts if t)
    return [name for name, rx in _STRUCTURE_RE if rx.search(blob)]


def assign_splits(job_pages: Dict[str, int],
                  ratios: Tuple[float, float, float]) -> Dict[str, str]:
    """
    Assign whole JOBS to splits, balanced by gated page count.

    Splitting by job (not by page) is what keeps near-duplicate sheets from one
    job out of two splits. But hashing jobs into buckets is far too lumpy at
    this scale: 46 jobs of wildly different size put 1 job and 20 pages in
    test, which measures that job rather than generalisation.

    So: largest job first, place each into whichever split is furthest below
    its page quota. Deterministic (ties break on the job digest), stable enough
    to rebuild, and it actually hits the requested ratios.
    """
    total = sum(job_pages.values()) or 1
    names = ("train", "val", "test")
    targets = {n: r * total for n, r in zip(names, ratios)}
    filled = {n: 0.0 for n in names}
    order = sorted(job_pages, key=lambda j: (-job_pages[j],
                                             hashlib.sha256(j.encode()).hexdigest()))
    out: Dict[str, str] = {}
    for job in order:
        # Largest ABSOLUTE deficit, not relative. Relative deficit hits the
        # same page ratios but parks val and test on 2 jobs each; absolute
        # sends the big jobs to train first and then spreads the long tail,
        # giving 11 jobs each to val and test for the same page split.
        best = max(names, key=lambda n: targets[n] - filled[n])
        out[job] = best
        filled[best] += job_pages[job]
    return out


def _git_rev() -> str:
    try:
        out = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def _row_payload(r: BarlistRow, scale: float, rot: "fitz.Matrix") -> Dict[str, Any]:
    size_norm = normalize_bar_size(r.size)
    total_qty = int(r.total_qty) if r.total_qty.strip().isdigit() else None
    total_lbs = int(r.total_lbs.replace(",", "")) if r.total_lbs.replace(",", "").strip().isdigit() else None
    payload: Dict[str, Any] = {
        "item": r.item,
        "mult": r.mult,
        "qty": r.qty,
        "total_qty": r.total_qty,
        "total_qty_int": total_qty,
        "size": r.size,
        "size_normalized": size_norm,
        "length": r.length,
        "mark": r.mark,
        "total_lbs": r.total_lbs,
        "total_lbs_int": total_lbs,
        "remarks": r.remarks,
        "section": r.section,
        "is_line_item": r.is_line_item(),
        "is_convention": r.is_convention(),
        "convention_kind": convention_kind(r.remarks) if r.is_convention() else None,
        # Flags, not corrections: the trainer decides what to do with them.
        "flags": [],
    }
    if r.is_line_item() and size_norm is None:
        payload["flags"].append("unnormalizable_size")
    if r.is_line_item() and total_qty is None:
        payload["flags"].append("non_integer_total_qty")
    if r.bbox:
        # page.get_text("words") reports UNROTATED mediabox coordinates, while
        # page.rect (and therefore the rendered pixmap) is rotation-applied.
        # On these D-size sheets /Rotate is 90, so an untransformed box lands
        # outside the image entirely. Map through the page's rotation matrix
        # first; bbox_pt is then stored in the same display space as the
        # render, which keeps bbox_px == bbox_pt x scale_px_per_pt true.
        rect = fitz.Rect(*r.bbox) * rot
        rect.normalize()
        pts = (rect.x0, rect.y0, rect.x1, rect.y1)
        payload["bbox_pt"] = [round(v, 2) for v in pts]
        payload["bbox_px"] = [round(v * scale, 1) for v in pts]
    else:
        payload["bbox_pt"] = None
        payload["bbox_px"] = None
    return payload


# --------------------------------------------------------------------------
# per-PDF work (runs in a worker process)
# --------------------------------------------------------------------------

@dataclass
class PageResult:
    record: Optional[Dict[str, Any]] = None
    quarantined: Optional[Dict[str, Any]] = None
    negative: Optional[Dict[str, Any]] = None


def _render_page(page: fitz.Page, dpi: int, max_edge: int) -> Tuple[Any, float]:
    """Render at `dpi`, downscaling so the long edge is at most `max_edge`."""
    zoom = dpi / 72.0
    rect = page.rect
    long_pt = max(rect.width, rect.height)
    if long_pt * zoom > max_edge:
        zoom = max_edge / long_pt
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
    return pix, zoom


def process_pdf(args: Tuple[str, str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Mine one PDF and emit page payloads. Returns a list of dicts tagged with
    `kind` in {record, quarantine, negative, error} so the parent can sort them.
    """
    pdf_str, corpus_str, cfg = args
    pdf = Path(pdf_str)
    corpus = Path(corpus_str)
    out: List[Dict[str, Any]] = []
    rel = pdf.relative_to(corpus).as_posix()
    job_folder = rel.split("/")[0] if "/" in rel else "_loose"
    # Slugs collide: two PDFs in one job can differ only in punctuation, or
    # past the slug's 80-char truncation. A colliding id silently overwrote
    # one sheet's PNG with another's while keeping both records. The relpath
    # digest makes the id (and therefore the image path) unique by
    # construction, and stays stable across rebuilds.
    rel_digest = hashlib.sha256(rel.encode("utf-8")).hexdigest()[:6]

    try:
        sheets = mine_pdf(pdf)
    except Exception as exc:  # a corrupt or encrypted PDF must not kill the build
        return [{"kind": "error", "pdf_relpath": rel, "error": f"{type(exc).__name__}: {exc}"}]

    if not sheets and not cfg["want_negatives"]:
        return out

    try:
        pdf_sha = _sha256_file(pdf)
        doc = fitz.open(pdf)
    except Exception as exc:
        return [{"kind": "error", "pdf_relpath": rel, "error": f"{type(exc).__name__}: {exc}"}]

    mined_pages = {s.page_number: s for s in sheets}
    image_root = Path(cfg["out"]) / "images"
    negatives_left = cfg["negatives_per_pdf"] if cfg["want_negatives"] else 0

    for page_no in range(1, doc.page_count + 1):
        sheet = mined_pages.get(page_no)
        page = doc[page_no - 1]
        rect = page.rect

        if sheet is None:
            if negatives_left <= 0:
                continue
            # Classification negatives: a real page from this corpus that
            # carries no barlist table. Never given an extraction label.
            # Emitted unrendered — the parent trims to a per-JOB budget first,
            # so rendering here would burn most of the work on pages that are
            # about to be dropped.
            negatives_left -= 1
            stem = f"{_slug(pdf.stem)}.{rel_digest}.p{page_no}"
            out.append({
                "kind": "negative",
                "example_id": f"{_slug(job_folder)}/{stem}",
                "job_folder": job_folder,
                "pdf_relpath": rel,
                "pdf_sha256": pdf_sha,
                "page_number": page_no,
                "image": {"path": f"images/{_slug(job_folder)}/{stem}.png",
                          "dpi": cfg["dpi"]},
                "has_barlist_table": False,
                "structure_types": structure_types(pdf.stem, job_folder),
            })
            continue

        parsed, stated = sheet.weight_check()
        ratio = (100.0 * parsed / stated) if (parsed is not None and stated) else None
        line_items = [r for r in sheet.rows if r.is_line_item()]

        gate_reasons: List[str] = []
        if not stated:
            # None (no release header) or 0 (a sheet stating no weight) — a
            # 0/0 page reconciles trivially and must not pass the gate.
            gate_reasons.append("no_stated_weight")
        if not parsed:
            gate_reasons.append("no_parsed_weight")
        if ratio is not None and abs(ratio - 100.0) > cfg["weight_tolerance"]:
            gate_reasons.append("weight_mismatch")
        if not line_items:
            gate_reasons.append("no_line_items")

        stem = f"{_slug(pdf.stem)}.{rel_digest}.p{page_no}"
        base = {
            "example_id": f"{_slug(job_folder)}/{stem}",
            "job_folder": job_folder,
            "pdf_relpath": rel,
            "pdf_sha256": pdf_sha,
            "page_number": page_no,
            "job_name": sheet.job_name,
            "stated_weight_lbs": stated,
            "parsed_weight_lbs": parsed,
            "weight_ratio_pct": round(ratio, 2) if ratio is not None else None,
            "n_rows": len(sheet.rows),
            "n_line_items": len(line_items),
        }

        if gate_reasons:
            out.append({**base, "kind": "quarantine",
                        "gate_reasons": gate_reasons})
            continue

        img_rel = f"{_slug(job_folder)}/{stem}.png"
        if not cfg["dry_run"]:
            dest = image_root / img_rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            pix, zoom = _render_page(page, cfg["dpi"], cfg["max_edge"])
            pix.save(dest)
            img_meta = {"path": f"images/{img_rel}", "width": pix.width,
                        "height": pix.height, "dpi": cfg["dpi"],
                        "scale_px_per_pt": round(zoom, 6),
                        "sha256": _sha256_file(dest)}
        else:
            zoom = min(cfg["dpi"] / 72.0, cfg["max_edge"] / max(rect.width, rect.height))
            img_meta = {"path": f"images/{img_rel}", "dpi": cfg["dpi"],
                        "scale_px_per_pt": round(zoom, 6)}

        sections = {k: list(v) for k, v in sheet.section_dims.items()}
        rows = [_row_payload(r, zoom, page.rotation_matrix) for r in sheet.rows]
        conv_rows = [r for r in rows if r["is_convention"]]

        out.append({
            **base,
            "kind": "record",
            "review_status": "unverified_mined",
            "source": {
                "pdf_relpath": rel,
                "pdf_sha256": pdf_sha,
                "page_number": page_no,
                "page_width_pt": round(rect.width, 2),
                "page_height_pt": round(rect.height, 2),
                "page_rotation": page.rotation,
            },
            "image": img_meta,
            "label": {
                "job_name": sheet.job_name,
                "stated_weight_lbs": stated,
                "parsed_weight_lbs": parsed,
                "sections": sections,
                "rows": rows,
            },
            "labels_derived": {
                "structure_types": structure_types(
                    " ".join(sections.keys()), sheet.job_name, pdf.stem, job_folder),
                "sections": sorted(sections.keys()),
                "n_line_items": len(line_items),
                "n_convention_rows": len(conv_rows),
                "convention_kinds": sorted({c["convention_kind"] for c in conv_rows
                                            if c["convention_kind"]}),
                "n_rows_with_bbox": sum(1 for r in rows if r["bbox_px"]),
            },
            "has_barlist_table": True,
        })

    doc.close()
    return out


# --------------------------------------------------------------------------
# views
# --------------------------------------------------------------------------

def write_views(records: List[Dict[str, Any]], negatives: List[Dict[str, Any]],
                out: Path) -> Dict[str, int]:
    views = out / "views"
    views.mkdir(parents=True, exist_ok=True)
    counts: Dict[str, int] = {}

    with open(views / "extraction.jsonl", "w", encoding="utf-8") as f:
        n = 0
        for r in records:
            target = [
                {"total_qty": row["total_qty_int"], "size": row["size_normalized"] or row["size"],
                 "length": row["length"], "mark": row["mark"], "section": row["section"],
                 "remarks": row["remarks"], "bbox_px": row["bbox_px"]}
                for row in r["label"]["rows"] if row["is_line_item"]
            ]
            f.write(json.dumps({
                "example_id": r["example_id"], "split": r["split"],
                "image": r["image"]["path"], "sections": r["label"]["sections"],
                "stated_weight_lbs": r["stated_weight_lbs"],
                "target_rows": target,
                "review_status": r["review_status"],
            }) + "\n")
            n += 1
        counts["extraction"] = n

    with open(views / "classification.jsonl", "w", encoding="utf-8") as f:
        n = 0
        for r in records:
            f.write(json.dumps({
                "example_id": r["example_id"], "split": r["split"],
                "image": r["image"]["path"],
                "has_barlist_table": True,
                "structure_types": r["labels_derived"]["structure_types"],
                "sections": r["labels_derived"]["sections"],
            }) + "\n")
            n += 1
        for r in negatives:
            f.write(json.dumps({
                "example_id": r["example_id"], "split": r["split"],
                "image": r["image"]["path"],
                "has_barlist_table": False,
                "structure_types": r["structure_types"],
                "sections": [],
            }) + "\n")
            n += 1
        counts["classification"] = n

    with open(views / "conventions.jsonl", "w", encoding="utf-8") as f:
        n = 0
        for r in records:
            for row in r["label"]["rows"]:
                if not row["is_convention"]:
                    continue
                f.write(json.dumps({
                    "example_id": r["example_id"], "split": r["split"],
                    "image": r["image"]["path"],
                    "job_folder": r["job_folder"], "job_name": r["job_name"],
                    "convention_kind": row["convention_kind"],
                    "section": row["section"],
                    "size": row["size_normalized"] or row["size"],
                    "length": row["length"], "mark": row["mark"],
                    "mult": row["mult"], "qty": row["qty"],
                    "total_qty": row["total_qty_int"],
                    "remarks": row["remarks"], "bbox_px": row["bbox_px"],
                }) + "\n")
                n += 1
        counts["conventions"] = n

    return counts


# --------------------------------------------------------------------------
# dataset card
# --------------------------------------------------------------------------

def _tally(items: Iterable[str]) -> List[Tuple[str, int]]:
    counts: Dict[str, int] = {}
    for it in items:
        counts[it] = counts.get(it, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def write_dataset_card(out: Path, manifest: Dict[str, Any],
                       records: List[Dict[str, Any]],
                       negatives: List[Dict[str, Any]],
                       quarantine: List[Dict[str, Any]],
                       errors: List[Dict[str, Any]]) -> None:
    cfg = manifest["config"]
    splits = _tally(r["split"] for r in records)
    jobs_by_split: Dict[str, set] = {}
    for r in records:
        jobs_by_split.setdefault(r["split"], set()).add(r["job_folder"])
    stypes = _tally(t for r in records for t in r["labels_derived"]["structure_types"])
    ckinds = _tally(k for r in records for k in r["labels_derived"]["convention_kinds"])
    gates = _tally(g for q in quarantine for g in q["gate_reasons"])
    n_rows = sum(r["n_line_items"] for r in records)
    n_bbox = sum(r["labels_derived"]["n_rows_with_bbox"] for r in records)
    n_flagged = sum(1 for r in records for row in r["label"]["rows"] if row["flags"])

    def table(rows: List[Tuple[str, int]], head: str) -> str:
        if not rows:
            return "_none_\n"
        out_s = f"| {head} | count |\n|---|---:|\n"
        for k, v in rows:
            out_s += f"| {k} | {v} |\n"
        return out_s

    card = f"""# Box full-plan training dataset — `{out.name}`

Built {manifest['built_at']} by `tools/build_training_dataset.py` v{BUILDER_VERSION}
(repo `{manifest['git_rev']}`) from `{cfg['corpus']}`.

## What the labels are

Each example is one page of a Vista shop drawing or release barlist. The label
is **the detailer's own line-item barlist, printed on that same page**,
reconstructed geometrically by `tools/mine_shop_drawings.py`. No model read a
drawing and decided what it meant — that boundary is the one
`tools/goldlabel/README.md` sets, and it is why this corpus can be trained on
at all.

Every record carries `review_status: unverified_mined`. **The gate below is
arithmetic, not a detailer's signature.** A row is not gold until a detailer
signs it off; treat this as high-confidence machine-read supervision.

## Quality gate

A page enters the dataset only if all of:

- the sheet states a weight, and the parsed `Total Lbs` column sums to a number
- those two agree to within **±{cfg['weight_tolerance']}%** (the miner's own OK/MISMATCH test)
- at least one parsed row is a line item (has both a total quantity and a size)

Pages failing any of these go to `quarantine.jsonl` with their reasons and
ratio, and appear in **no** view. Most failures are the miner reading part of a
dense rotated D-size table — see `MISMATCH_CLASSIFICATION.md` in the corpus.

## Counts

| | |
|---|---:|
| Gated page records | {len(records)} |
| Line-item rows (labels) | {n_rows} |
| Rows carrying a pixel bbox | {n_bbox} |
| Rows carrying a data-quality flag | {n_flagged} |
| Classification negatives (no table) | {len(negatives)} |
| Quarantined pages | {len(quarantine)} |
| PDFs that failed to open/mine | {len(errors)} |
| Source PDFs scanned | {manifest['pdfs_scanned']} |
| Jobs represented | {len(set(r['job_folder'] for r in records))} |

### Splits

Assigned by **job folder**, so two sheets from one job never straddle a split —
sheets within a job are near-duplicates and would otherwise leak.

| split | pages | jobs |
|---|---:|---:|
""" + "".join(f"| {s} | {c} | {len(jobs_by_split.get(s, set()))} |\n" for s, c in splits) + f"""
Ratios requested: train {cfg['ratios'][0]:.2f} / val {cfg['ratios'][1]:.2f} / test {cfg['ratios'][2]:.2f}.
Realised counts differ because whole jobs move together and jobs differ in size.

### Structure types (page-level, multi-label)

{table(stypes, 'structure type')}
### Shop-convention rows by kind

{table(ckinds, 'convention')}
### Why pages were quarantined

{table(gates, 'gate reason')}
## Files

| path | what it is |
|---|---|
| `records.jsonl` | one rich record per gated page — rows, sections, bboxes, provenance |
| `views/extraction.jsonl` | page image -> barlist rows |
| `views/classification.jsonl` | page image -> structure types / has-table (includes negatives) |
| `views/conventions.jsonl` | one row per shop-convention bar |
| `quarantine.jsonl` | pages that failed the gate, with reasons |
| `errors.jsonl` | PDFs that could not be opened or mined |
| `manifest.json` | exact build configuration and counts |
| `images/<job>/<sheet>.p<N>.png` | rendered page, {cfg['dpi']} dpi, long edge capped at {cfg['max_edge']} px |

Coordinates: `bbox_pt` is PDF points in page space; `bbox_px` is the same box
scaled by `image.scale_px_per_pt`, so it indexes the rendered PNG directly.

## Known limits — read before training

1. **Labels are machine-read.** The gate proves the weights reconcile, not that
   every mark or length is right. Marks in particular are the miner's weakest
   column.
2. **Bar sizes are normalised conservatively.** A token that is not one of the
   standard sizes is left verbatim with an `unnormalizable_size` flag rather
   than coerced.
3. **Release-barlist pages carry no drawing.** They are legitimate table-reading
   examples but teach nothing about geometry. Filter on `structure_types` or
   join back to `records.jsonl` if a task needs drawing pages only.
4. **The corpus is customer material, local only.** 1.4 GB, gitignored, from
   the Vista Steel Box account. Do not push it, and do not send it to a
   third-party training service without checking the customer agreements.
5. **Four sheets in the corpus are genuine weight discrepancies**
   (`MISMATCH_CLASSIFICATION.md`); the gate excludes them automatically.
"""
    (out / "DATASET_CARD.md").write_text(card, encoding="utf-8")


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", default=str(DEFAULT_CORPUS), help="corpus root")
    ap.add_argument("--out", default="data/training/box_v1", help="dataset output directory")
    ap.add_argument("--dpi", type=int, default=200, help="render DPI before the max-edge cap")
    ap.add_argument("--max-edge", type=int, default=2048, help="cap the long edge in pixels")
    ap.add_argument("--weight-tolerance", type=float, default=2.0,
                    help="percent the parsed weight may differ from the stated weight")
    ap.add_argument("--ratios", default="0.8,0.1,0.1", help="train,val,test job-split ratios")
    ap.add_argument("--negatives-per-pdf", type=int, default=2,
                    help="candidate no-table pages to consider per PDF")
    ap.add_argument("--negatives-per-job", type=int, default=4,
                    help="no-table pages actually kept per job, for the classifier")
    ap.add_argument("--no-negatives", action="store_true", help="skip classification negatives")
    ap.add_argument("--limit", type=int, default=0, help="scan only the first N PDFs")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) - 1))
    ap.add_argument("--dry-run", action="store_true",
                    help="mine and gate, but render no images and write no dataset")
    args = ap.parse_args()

    corpus = Path(args.corpus).resolve()
    if not corpus.is_dir():
        print(f"corpus not found: {corpus}", file=sys.stderr)
        return 2
    out = Path(args.out).resolve()

    try:
        parts = [float(x) for x in args.ratios.split(",")]
        assert len(parts) == 3 and abs(sum(parts) - 1.0) < 1e-6
        ratios: Tuple[float, float, float] = (parts[0], parts[1], parts[2])
    except Exception:
        print("--ratios must be three floats summing to 1.0", file=sys.stderr)
        return 2

    pdfs = sorted(p for p in corpus.rglob("*.pdf") if not p.name.startswith("."))
    if args.limit:
        pdfs = pdfs[: args.limit]
    if not pdfs:
        print("no PDFs found", file=sys.stderr)
        return 2

    cfg = {
        "corpus": str(corpus), "out": str(out), "dpi": args.dpi,
        "max_edge": args.max_edge, "weight_tolerance": args.weight_tolerance,
        "ratios": list(ratios), "negatives_per_pdf": args.negatives_per_pdf,
        "negatives_per_job": args.negatives_per_job,
        "want_negatives": (not args.no_negatives) and args.negatives_per_job > 0,
        "dry_run": args.dry_run,
    }
    if not args.dry_run:
        (out / "images").mkdir(parents=True, exist_ok=True)

    records: List[Dict[str, Any]] = []
    negatives: List[Dict[str, Any]] = []
    quarantine: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []

    started = time.time()
    print(f"mining {len(pdfs)} PDFs from {corpus} with {args.workers} worker(s)"
          f"{' (dry run)' if args.dry_run else ''}")

    payload = [(str(p), str(corpus), cfg) for p in pdfs]
    done = 0
    with futures.ProcessPoolExecutor(max_workers=args.workers) as pool:
        for results in pool.map(process_pdf, payload, chunksize=1):
            done += 1
            for item in results:
                kind = item.pop("kind")
                if kind == "record":
                    records.append(item)
                elif kind == "quarantine":
                    quarantine.append(item)
                elif kind == "negative":
                    negatives.append(item)
                else:
                    errors.append(item)
            if done % 50 == 0 or done == len(pdfs):
                el = time.time() - started
                print(f"  {done}/{len(pdfs)} pdfs — {len(records)} gated, "
                      f"{len(quarantine)} quarantined, {len(errors)} errors "
                      f"({el:.0f}s)", flush=True)

    records.sort(key=lambda r: r["example_id"])
    negatives.sort(key=lambda r: r["example_id"])
    quarantine.sort(key=lambda r: r["example_id"])

    # Splits are decided here, not in the workers: balancing needs the gated
    # page count per job, which no single worker can know.
    job_pages: Dict[str, int] = {}
    for r in records:
        job_pages[r["job_folder"]] = job_pages.get(r["job_folder"], 0) + 1
    for r in negatives + quarantine:
        job_pages.setdefault(r["job_folder"], 0)
    job_split = assign_splits(job_pages, (ratios[0], ratios[1], ratios[2]))
    for r in records + negatives + quarantine:
        r["split"] = job_split[r["job_folder"]]

    # Per-JOB negative budget. Sorting by example_id first makes the choice
    # deterministic; a job with 180 pages must not outvote one with 4.
    kept: List[Dict[str, Any]] = []
    per_job: Dict[str, int] = {}
    for neg in negatives:
        job = neg["job_folder"]
        if per_job.get(job, 0) >= args.negatives_per_job:
            continue
        per_job[job] = per_job.get(job, 0) + 1
        kept.append(neg)
    negatives = kept

    manifest = {
        "builder_version": BUILDER_VERSION,
        "git_rev": _git_rev(),
        "built_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
        "config": cfg,
        "pdfs_scanned": len(pdfs),
        "counts": {
            "records": len(records), "negatives": len(negatives),
            "quarantine": len(quarantine), "errors": len(errors),
            "line_item_rows": sum(r["n_line_items"] for r in records),
        },
        "elapsed_seconds": round(time.time() - started, 1),
    }

    if args.dry_run:
        print(json.dumps(manifest["counts"], indent=2))
        by_reason: Dict[str, int] = {}
        for q in quarantine:
            for g in q["gate_reasons"]:
                by_reason[g] = by_reason.get(g, 0) + 1
        print("quarantine reasons:", json.dumps(by_reason, indent=2))
        return 0

    out.mkdir(parents=True, exist_ok=True)
    if negatives:
        print(f"rendering {len(negatives)} classification negatives")
        for neg in negatives:
            src = corpus / neg["pdf_relpath"]
            try:
                doc = fitz.open(src)
                page = doc[neg["page_number"] - 1]
                pix, zoom = _render_page(page, args.dpi, args.max_edge)
                dest = out / neg["image"]["path"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                pix.save(dest)
                neg["image"].update({"width": pix.width, "height": pix.height,
                                     "scale_px_per_pt": round(zoom, 6)})
                doc.close()
            except Exception as exc:
                errors.append({"pdf_relpath": neg["pdf_relpath"],
                               "error": f"negative render: {type(exc).__name__}: {exc}"})
                neg["image"]["path"] = None
        negatives = [n for n in negatives if n["image"]["path"]]

    for name, rows in (("records.jsonl", records), ("quarantine.jsonl", quarantine),
                       ("errors.jsonl", errors), ("negatives.jsonl", negatives)):
        with open(out / name, "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")

    view_counts = write_views(records, negatives, out)
    manifest["counts"]["views"] = view_counts
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    write_dataset_card(out, manifest, records, negatives, quarantine, errors)

    print(f"\nwrote {out}")
    print(json.dumps(manifest["counts"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
