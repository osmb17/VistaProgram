#!/usr/bin/env python3
"""
add_gold_pair.py — Gold Dataset Management Tool
================================================
Adds a new input/expected PDF pair to a Cnstruct gold dataset directory.

What it does
------------
1. Copies input and expected PDFs into the target gold directory.
2. Appends (or updates) the pair_manifest.csv entry.
3. Validates the manifest is well-formed before writing.
4. Supports confirmed / candidate status tiers.

Usage examples
--------------
  # Add a confirmed pair to the simple gold set:
  python scripts/add_gold_pair.py \\
      --input   /path/to/slab_plan.pdf \\
      --expected /path/to/slab_barlist.csv \\
      --gold-dir data/gold/simple_examples \\
      --status  confirmed \\
      --notes   "Hand-validated by estimator 2026-03"

  # Add a candidate pair (not yet validated) to extended:
  python scripts/add_gold_pair.py \\
      --input   jobs/abc123/out/barlist.csv \\
      --gold-dir data/gold/extended_examples \\
      --status  candidate \\
      --notes   "Auto-generated from job abc123; needs human review"

  # Self-paired (input IS the expected — PDF contains its own barlist):
  python scripts/add_gold_pair.py \\
      --input   combined_drawing_with_schedule.pdf \\
      --gold-dir data/gold/extended_examples

  # List current manifest entries:
  python scripts/add_gold_pair.py --list --gold-dir data/gold/simple_examples

  # Promote a candidate to confirmed:
  python scripts/add_gold_pair.py \\
      --promote slab_plan.pdf \\
      --gold-dir data/gold/simple_examples

Arguments
---------
  --input     PATH   Input PDF/CSV to add (always required unless --list/--promote).
  --expected  PATH   Expected output PDF/CSV (default: same as --input = self-pair).
  --gold-dir  DIR    Target gold directory (default: data/gold/simple_examples).
  --status    STR    confirmed | candidate  (default: candidate)
  --notes     STR    Free-text annotation written to manifest.
  --overwrite        Replace an existing entry with the same input filename.
  --list             Print all manifest entries and exit.
  --promote   NAME   Promote <filename> from candidate → confirmed, then exit.
  --dry-run          Show what would be done without writing anything.

Exit codes
----------
  0  Success.
  1  Validation / file error.
  2  Duplicate entry (use --overwrite to replace).
"""
from __future__ import annotations

import argparse
import csv
import shutil
import sys
from pathlib import Path

# ── Manifest ──────────────────────────────────────────────────────────────────
MANIFEST_FILENAME = "pair_manifest.csv"
MANIFEST_HEADERS  = ["input_pdf", "expected_pdf", "pair_status", "notes"]
VALID_STATUSES    = {"confirmed", "candidate"}


def _load_manifest(manifest_path: Path) -> list[dict]:
    if not manifest_path.exists():
        return []
    with open(manifest_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    # Normalise: ensure all rows have MANIFEST_HEADERS keys
    return [{h: row.get(h, "") for h in MANIFEST_HEADERS} for row in rows]


def _save_manifest(manifest_path: Path, rows: list[dict], dry_run: bool = False) -> None:
    if dry_run:
        print("[dry-run] Would write manifest:")
        for r in rows:
            print(f"  {r['input_pdf']} -> {r['expected_pdf']}  [{r['pair_status']}]  {r['notes']}")
        return
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with open(manifest_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=MANIFEST_HEADERS)
        w.writeheader()
        w.writerows(rows)


def _list_manifest(gold_dir: Path) -> None:
    manifest_path = gold_dir / MANIFEST_FILENAME
    rows = _load_manifest(manifest_path)
    if not rows:
        print(f"[{gold_dir.name}] Manifest is empty or missing.")
        return
    print(f"\n[{gold_dir.name}] {len(rows)} pair(s) in manifest:\n")
    print(f"  {'Status':<12} {'Input PDF':<45} {'Expected PDF'}")
    print(f"  {'─'*12} {'─'*45} {'─'*30}")
    confirmed_count = 0
    candidate_count = 0
    for r in rows:
        status = r["pair_status"]
        if status == "confirmed":
            confirmed_count += 1
        else:
            candidate_count += 1
        icon = "✅" if status == "confirmed" else "🕐"
        inp  = r["input_pdf"][:43]
        exp  = r["expected_pdf"]
        same = "(self)" if exp == r["input_pdf"] else exp[:28]
        print(f"  {icon} {status:<10} {inp:<45} {same}")
    print(f"\n  Total: {len(rows)} pairs  ({confirmed_count} confirmed, {candidate_count} candidate)\n")


def _promote(gold_dir: Path, filename: str, dry_run: bool) -> None:
    manifest_path = gold_dir / MANIFEST_FILENAME
    rows = _load_manifest(manifest_path)
    found = False
    for r in rows:
        if r["input_pdf"] == filename:
            if r["pair_status"] == "confirmed":
                print(f"[ok] '{filename}' is already confirmed — nothing to do.")
                return
            r["pair_status"] = "confirmed"
            found = True
            break
    if not found:
        print(f"[error] '{filename}' not found in manifest.", file=sys.stderr)
        sys.exit(1)
    _save_manifest(manifest_path, rows, dry_run=dry_run)
    if not dry_run:
        print(f"[ok] Promoted '{filename}' → confirmed.")


def _copy_file(src: Path, dst_dir: Path, dry_run: bool) -> str:
    """Copy src into dst_dir; return the basename written."""
    dst = dst_dir / src.name
    if dry_run:
        print(f"[dry-run] Would copy {src} → {dst}")
        return src.name
    if not src.exists():
        print(f"[error] Source file not found: {src}", file=sys.stderr)
        sys.exit(1)
    dst_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(src), str(dst))
    return src.name


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Add a PDF pair to a Cnstruct gold dataset directory.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--input",     type=Path, metavar="PATH", help="Input PDF (source).")
    parser.add_argument("--expected",  type=Path, metavar="PATH",
                        help="Expected output PDF/CSV (default: same as --input).")
    parser.add_argument("--gold-dir",  type=Path, default=Path("data/gold/simple_examples"),
                        metavar="DIR", help="Target gold directory.")
    parser.add_argument("--status",    choices=list(VALID_STATUSES), default="candidate",
                        help="confirmed | candidate (default: candidate).")
    parser.add_argument("--notes",     default="", metavar="TEXT",
                        help="Free-text annotation for the manifest.")
    parser.add_argument("--overwrite", action="store_true",
                        help="Replace an existing entry with the same input filename.")
    parser.add_argument("--list",      action="store_true",
                        help="Print manifest entries and exit.")
    parser.add_argument("--promote",   metavar="FILENAME",
                        help="Promote a candidate → confirmed by input filename.")
    parser.add_argument("--dry-run",   action="store_true",
                        help="Show what would happen without writing anything.")
    args = parser.parse_args()

    gold_dir = args.gold_dir.resolve()

    # ── List mode ─────────────────────────────────────────────────────────────
    if args.list:
        _list_manifest(gold_dir)
        return

    # ── Promote mode ──────────────────────────────────────────────────────────
    if args.promote:
        _promote(gold_dir, args.promote, dry_run=args.dry_run)
        return

    # ── Add pair mode ─────────────────────────────────────────────────────────
    if not args.input:
        parser.print_help()
        print("\n[error] --input is required.", file=sys.stderr)
        sys.exit(1)

    input_src    = args.input.resolve()
    expected_src = (args.expected or args.input).resolve()
    is_self_pair = (input_src == expected_src)

    manifest_path = gold_dir / MANIFEST_FILENAME
    rows = _load_manifest(manifest_path)

    # Check for duplicate
    input_filename    = input_src.name
    expected_filename = expected_src.name
    existing_idx = next(
        (i for i, r in enumerate(rows) if r["input_pdf"] == input_filename),
        None,
    )
    if existing_idx is not None and not args.overwrite:
        print(
            f"[error] '{input_filename}' already exists in manifest. "
            f"Use --overwrite to replace it.",
            file=sys.stderr,
        )
        sys.exit(2)

    # Copy files into gold dir
    _copy_file(input_src, gold_dir, dry_run=args.dry_run)
    if not is_self_pair:
        _copy_file(expected_src, gold_dir, dry_run=args.dry_run)

    # Build manifest row
    notes = args.notes or (
        f"Self-paired (input contains expected barlist)" if is_self_pair
        else f"Added via add_gold_pair.py"
    )
    new_row = {
        "input_pdf":    input_filename,
        "expected_pdf": expected_filename,
        "pair_status":  args.status,
        "notes":        notes,
    }

    # Upsert
    if existing_idx is not None:
        rows[existing_idx] = new_row
        action = "Updated"
    else:
        rows.append(new_row)
        action = "Added"

    _save_manifest(manifest_path, rows, dry_run=args.dry_run)

    if not args.dry_run:
        pair_type = "(self-pair)" if is_self_pair else f"+ {expected_filename}"
        print(
            f"[ok] {action} [{args.status}] {input_filename} {pair_type}\n"
            f"     gold-dir: {gold_dir}\n"
            f"     manifest: {manifest_path} ({len(rows)} total pairs)\n"
            f"     notes:    {notes}"
        )
        if args.status == "candidate":
            print(
                "\n     Tip: once human-reviewed, promote to confirmed with:\n"
                f"       python scripts/add_gold_pair.py --promote {input_filename} "
                f"--gold-dir {args.gold_dir}"
            )


if __name__ == "__main__":
    main()
