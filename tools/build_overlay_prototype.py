#!/usr/bin/env python3
"""
Build the PRO drawing-overlay prototype for G06 / G07 (read-only).

Inputs (none are modified; their hashes are checked before and after):
  * customer PDFs            ../blind_tests/G06|G07/drawing.pdf
  * barlist rows             an existing run's barlist.csv (default: the recorded copies)
  * page raster + OCR words  --fixtures DIR (recorded; no tesseract needed)
  * callout spec             --fixtures DIR/spec.json
    The real G06/G07 fixtures are confidential and never in Git: DIR defaults to
    $CNSTRUCT_OVERLAY_FIXTURES, else ../_private_backups/overlay_g06_g07_from_557ae96.

Outputs (new files only):
  <out>/overlay_G06.json, <out>/overlay_G07.json   vista_overlay.v0 annotation layers
  <out>/overlay_viewer.html                         PDF background + SVG layer + barlist

No LLM calls. Usage:
  python tools/build_overlay_prototype.py [--rows G06=out/.../barlist.csv --rows G07=...]
"""
from __future__ import annotations

import argparse
import os
import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from src.drawing_overlay import (CalloutSpec, PageGeom, build_annotations, load_barlist_csv,  # noqa: E402
                                 overlay_document)
from src.overlay_viewer import write_overlay_html  # noqa: E402

PRIVATE_FX = REPO.parent / "_private_backups" / "overlay_g06_g07_from_557ae96"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", action="append", default=[], help="JOB=path to an existing run's barlist.csv (read-only)")
    ap.add_argument("--blind", default=str(REPO.parent / "blind_tests"))
    ap.add_argument("--out", default=str(REPO / "out" / "overlay_prototype"))
    ap.add_argument("--fixtures", default=os.environ.get("CNSTRUCT_OVERLAY_FIXTURES", str(PRIVATE_FX)),
                    help="private G06/G07 fixtures (raster, OCR, spec); never committed")
    a = ap.parse_args()
    FX = Path(a.fixtures)
    if not (FX / "spec.json").exists():
        raise SystemExit(f"no private overlay fixtures at {FX} (they are kept out of Git; see --fixtures)")
    rows_src = dict(r.split("=", 1) for r in a.rows)
    spec = json.loads((FX / "spec.json").read_text())
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    docs, pdfs, rasters, before = [], {}, {}, {}
    for job in ("G06", "G07"):
        pdf = Path(a.blind) / job / "drawing.pdf"
        rows_path = Path(rows_src.get(job) or FX / f"barlist_{job}.csv")
        before[job] = (_sha(pdf), _sha(rows_path))
        rec = json.loads((FX / f"ocr_{job}.json").read_text())
        raster = FX / rec["raster"]
        if _sha(raster) != rec["raster_sha256"]:
            raise SystemExit(f"{job}: raster does not match the recorded OCR")
        geom = PageGeom.from_frame_json(rec["frame"])
        gray = np.array(Image.open(raster).convert("L"))
        rows = load_barlist_csv(rows_path)
        specs = [CalloutSpec(**c, model_bbox_source=spec[job]["model_bbox_source"]) for c in spec[job]["callouts"]]
        ann = build_annotations(specs, rows, rec["words"], gray, geom)
        doc = overlay_document(job, pdf, raster, geom, rows_path, rows, ann, f'{rec["ocr_engine"]} {rec["ocr_args"]}')
        (out / f"overlay_{job}.json").write_text(json.dumps(doc, indent=1))
        docs.append(doc)
        pdfs[job], rasters[job] = pdf.read_bytes(), raster.read_bytes()
        for x in ann:
            pl, ev = x["placement"], x["evidence"]
            print(f'{x["id"]:12s} row={x["barlist_link"]["row_index"]} ev={ev["status"]:13s} '
                  f'place={pl["status"]:11s} {pl.get("point_pt") or pl.get("why")}')
    html = write_overlay_html(out / "overlay_viewer.html", docs, pdfs, rasters)
    for job in ("G06", "G07"):
        pdf = Path(a.blind) / job / "drawing.pdf"
        rows_path = Path(rows_src.get(job) or FX / f"barlist_{job}.csv")
        assert (_sha(pdf), _sha(rows_path)) == before[job], f"{job}: an input changed"
    print("wrote", html)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
