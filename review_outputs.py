#!/usr/bin/env python3
"""
review_outputs.py — quick post-run review of interactive barlists and accuracy.

Usage:
    python review_outputs.py out/regress_mar06_simple
    python review_outputs.py out/regress_mar06_simple out/regress_mar06_extended

Prints:
  - Summary table: job | bars | needs_review | fab_cl present | bbox present
  - Accuracy summary from summary.csv if present
  - List of barlist_interactive.html files ready to open
"""
import csv, sys
from pathlib import Path

def review(out_dir: Path):
    print(f"\n{'='*70}")
    print(f"  {out_dir}")
    print(f"{'='*70}")

    # Overall accuracy from summary.csv
    summary_csv = out_dir / "summary.csv"
    if summary_csv.exists():
        rows = list(csv.DictReader(open(summary_csv)))
        if rows:
            s = rows[0]
            print(f"\n  ACCURACY SUMMARY")
            print(f"    Pairs scored:       {s.get('pairs_scored','?')} / {s.get('pairs_tested','?')}")
            print(f"    Macro qty+size F1:  {s.get('macro_qty_size_f1','?')}")
            print(f"    Micro qty+size F1:  {s.get('micro_qty_size_f1','?')}")
            print(f"    Macro mark F1:      {s.get('macro_mark_f1','?')}")

    # Per-job breakdown
    print(f"\n  {'JOB':<45} {'BARS':>5} {'REVIEW':>7} {'FAB_CL':>7} {'BBOX':>5}  HTML")
    print(f"  {'-'*45} {'-'*5} {'-'*7} {'-'*7} {'-'*5}  ----")

    html_files = []
    for job_dir in sorted(out_dir.iterdir()):
        if not job_dir.is_dir():
            continue
        barlist = job_dir / "barlist.csv"
        html = job_dir / "barlist_interactive.html"
        if not barlist.exists():
            continue

        rows = list(csv.DictReader(open(barlist, encoding="utf-8")))
        n_bars = len(rows)
        n_review = sum(1 for r in rows if r.get("NeedsReview","").lower() in ("true","1"))
        n_fab_cl = sum(1 for r in rows if r.get("FabricatorCutLength","").strip() not in ("","—","None"))
        n_bbox = sum(1 for r in rows if r.get("BBox","").strip() not in ("","None"))
        has_html = "✓" if html.exists() else "✗"

        fab_pct = f"{n_fab_cl/n_bars*100:.0f}%" if n_bars else "—"
        bbox_pct = f"{n_bbox/n_bars*100:.0f}%" if n_bars else "—"

        name = job_dir.name[:45]
        print(f"  {name:<45} {n_bars:>5} {n_review:>7} {fab_pct:>7} {bbox_pct:>5}  {has_html}")

        if html.exists():
            html_files.append(html)

    print(f"\n  {len(html_files)} interactive barlists ready:")
    for h in html_files:
        print(f"    open '{h}'")

if __name__ == "__main__":
    dirs = [Path(a) for a in sys.argv[1:]] if len(sys.argv) > 1 else []
    if not dirs:
        print("Usage: python review_outputs.py <out_dir> [<out_dir2> ...]")
        sys.exit(1)
    for d in dirs:
        if d.exists():
            review(d)
        else:
            print(f"[WARN] Not found: {d}")
