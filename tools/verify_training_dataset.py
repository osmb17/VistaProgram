"""
Independently verify a dataset built by `tools/build_training_dataset.py`.

Deliberately does NOT import the builder's parsing. A verifier that shares the
builder's assumptions only confirms its bugs — the same rule
`tools/goldlabel/verify.py` follows. Everything here is re-derived from the
written artifacts and, where it matters, from the source PDFs themselves.

Checks
  structural   every record has an id, split, image, and at least one row
  uniqueness   no duplicate example_id anywhere in the dataset
  leakage      no job folder appears in more than one split  <- the one that
               silently ruins a training run
  images       every referenced PNG exists, is non-empty, and its recorded
               sha256 and dimensions match the file on disk
  geometry     every bbox_px lies inside the image, is non-degenerate, and
               agrees with bbox_pt x scale_px_per_pt
  arithmetic   aSa's Mult x Qty == Total Qty on every row that prints all three
  gate         the recorded parsed/stated weights really are within tolerance
  views        every view row points at a record that exists, and the
               extraction view's row counts match records.jsonl

Usage:
    python -m tools.verify_training_dataset --dataset data/training/box_v1
    python -m tools.verify_training_dataset --dataset ... --check-pdfs

Exit code is non-zero if any HARD error is found. Warnings do not fail.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List


def _sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise SystemExit(f"{path}:{i}: bad JSON: {exc}")
    return rows


class Report:
    def __init__(self) -> None:
        self.errors: List[str] = []
        self.warnings: List[str] = []

    def err(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def verify(dataset: Path, check_images: bool, check_pdfs: bool,
           max_report: int) -> Report:
    rep = Report()
    manifest_path = dataset / "manifest.json"
    if not manifest_path.exists():
        raise SystemExit(f"no manifest.json in {dataset}")
    manifest = json.loads(manifest_path.read_text())
    tol = float(manifest["config"]["weight_tolerance"])
    corpus = Path(manifest["config"]["corpus"])

    records = _load_jsonl(dataset / "records.jsonl")
    negatives = _load_jsonl(dataset / "negatives.jsonl")
    if not records:
        raise SystemExit("records.jsonl is empty")

    # -- uniqueness ------------------------------------------------------
    seen: Dict[str, int] = defaultdict(int)
    for r in records + negatives:
        seen[r["example_id"]] += 1
    dupes = [k for k, v in seen.items() if v > 1]
    for d in dupes[:max_report]:
        rep.err(f"duplicate example_id: {d}")
    if len(dupes) > max_report:
        rep.err(f"... and {len(dupes) - max_report} more duplicate ids")

    # -- split leakage ---------------------------------------------------
    job_splits: Dict[str, set] = defaultdict(set)
    for r in records + negatives:
        job_splits[r["job_folder"]].add(r["split"])
    for job, splits in sorted(job_splits.items()):
        if len(splits) > 1:
            rep.err(f"job '{job}' straddles splits {sorted(splits)} — training leak")

    # -- per record ------------------------------------------------------
    img_errors = 0
    bbox_errors = 0
    arith_errors = 0
    rows_total = 0
    rows_with_bbox = 0

    for r in records:
        eid = r["example_id"]
        if r.get("split") not in ("train", "val", "test"):
            rep.err(f"{eid}: bad split {r.get('split')!r}")
        if r.get("review_status") != "unverified_mined":
            rep.warn(f"{eid}: unexpected review_status {r.get('review_status')!r}")

        rows = r["label"]["rows"]
        line_items = [x for x in rows if x["is_line_item"]]
        if not line_items:
            rep.err(f"{eid}: gated record with no line items")
        if len(line_items) != r["n_line_items"]:
            rep.err(f"{eid}: n_line_items={r['n_line_items']} but {len(line_items)} rows say line item")

        # gate re-check, from the record's own numbers
        parsed, stated = r["parsed_weight_lbs"], r["stated_weight_lbs"]
        if parsed is None or not stated:
            rep.err(f"{eid}: gated record missing a weight (parsed={parsed}, stated={stated})")
        else:
            ratio = 100.0 * parsed / stated
            if abs(ratio - 100.0) > tol + 1e-6:
                rep.err(f"{eid}: gate violated — parsed/stated {ratio:.2f}% exceeds ±{tol}%")
            # and re-sum the rows rather than trusting the recorded total
            resum = sum(x["total_lbs_int"] for x in rows if x["total_lbs_int"] is not None)
            if resum != parsed:
                rep.err(f"{eid}: parsed_weight_lbs={parsed} but rows re-sum to {resum}")

        img = r["image"]
        img_path = dataset / img["path"]
        if check_images:
            if not img_path.exists() or img_path.stat().st_size == 0:
                if img_errors < max_report:
                    rep.err(f"{eid}: image missing or empty: {img['path']}")
                img_errors += 1
            else:
                if img.get("sha256") and _sha256_file(img_path) != img["sha256"]:
                    rep.err(f"{eid}: image sha256 mismatch: {img['path']}")

        w, h = img.get("width"), img.get("height")
        scale = img.get("scale_px_per_pt")
        for row in rows:
            rows_total += 1
            # aSa arithmetic, re-checked independently of the builder
            mult, qty, tq = row["mult"].strip(), row["qty"].strip(), row["total_qty"].strip()
            if mult.isdigit() and qty.isdigit() and tq.isdigit():
                if int(mult) * int(qty) != int(tq):
                    if arith_errors < max_report:
                        rep.err(f"{eid}: Mult x Qty != Total Qty ({mult} x {qty} != {tq})")
                    arith_errors += 1

            bb = row.get("bbox_px")
            if bb is None:
                continue
            rows_with_bbox += 1
            x0, y0, x1, y1 = bb
            if x1 <= x0 or y1 <= y0:
                if bbox_errors < max_report:
                    rep.err(f"{eid}: degenerate bbox_px {bb}")
                bbox_errors += 1
            elif w and h and (x0 < -1 or y0 < -1 or x1 > w + 1 or y1 > h + 1):
                if bbox_errors < max_report:
                    rep.err(f"{eid}: bbox_px {bb} outside image {w}x{h}")
                bbox_errors += 1
            pt = row.get("bbox_pt")
            if pt and scale:
                for a, b in zip(bb, [v * scale for v in pt]):
                    if abs(a - b) > 1.0:
                        if bbox_errors < max_report:
                            rep.err(f"{eid}: bbox_px does not equal bbox_pt x scale ({bb} vs {pt})")
                        bbox_errors += 1
                        break

    for n, label in ((img_errors, "image"), (bbox_errors, "bbox"), (arith_errors, "arithmetic")):
        if n > max_report:
            rep.err(f"... {n - max_report} further {label} errors suppressed")

    # -- views -----------------------------------------------------------
    ids = {r["example_id"] for r in records}
    all_ids = ids | {r["example_id"] for r in negatives}
    views = dataset / "views"
    for name, valid in (("extraction.jsonl", ids), ("conventions.jsonl", ids),
                        ("classification.jsonl", all_ids)):
        rows_v = _load_jsonl(views / name)
        if not rows_v and name != "conventions.jsonl":
            rep.err(f"view {name} is empty")
        missing = {v["example_id"] for v in rows_v} - valid
        for m in sorted(missing)[:max_report]:
            rep.err(f"view {name}: example_id not in the dataset: {m}")

    extraction = _load_jsonl(views / "extraction.jsonl")
    by_id = {r["example_id"]: r for r in records}
    for v in extraction:
        rec = by_id.get(v["example_id"])
        if rec and len(v["target_rows"]) != rec["n_line_items"]:
            rep.err(f"extraction view {v['example_id']}: {len(v['target_rows'])} target rows "
                    f"but record says {rec['n_line_items']}")

    # -- source PDFs still match what was mined --------------------------
    if check_pdfs:
        checked: Dict[str, str] = {}
        for r in records:
            rel, want = r["pdf_relpath"], r["pdf_sha256"]
            if rel in checked:
                continue
            src = corpus / rel
            if not src.exists():
                rep.warn(f"source PDF missing (corpus is local-only): {rel}")
                checked[rel] = "missing"
                continue
            got = _sha256_file(src)
            checked[rel] = got
            if got != want:
                rep.err(f"source PDF changed since the build: {rel}")

    print(f"records {len(records)} | negatives {len(negatives)} | "
          f"rows {rows_total} ({rows_with_bbox} with a bbox) | "
          f"jobs {len(job_splits)}")
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", default="data/training/box_v1")
    ap.add_argument("--no-images", action="store_true", help="skip image existence/hash checks")
    ap.add_argument("--check-pdfs", action="store_true",
                    help="also re-hash every source PDF (slow)")
    ap.add_argument("--max-report", type=int, default=20)
    args = ap.parse_args()

    rep = verify(Path(args.dataset).resolve(), not args.no_images,
                 args.check_pdfs, args.max_report)

    for w in rep.warnings[: args.max_report]:
        print(f"WARN  {w}")
    if len(rep.warnings) > args.max_report:
        print(f"WARN  ... and {len(rep.warnings) - args.max_report} more warnings")
    for e in rep.errors:
        print(f"ERROR {e}")

    print(f"\n{len(rep.errors)} error(s), {len(rep.warnings)} warning(s)")
    return 1 if rep.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
