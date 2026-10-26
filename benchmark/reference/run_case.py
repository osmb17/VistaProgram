"""Reference-benchmark harness.

  python -m benchmark.reference.run_case CASE.json --build-reference
      read the reference page(s) into the case's reference fixture
  python -m benchmark.reference.run_case CASE.json --predict OUT_DIR [--model M]
      run PRO on a PDF holding ONLY the case's prediction pages (live, costs credits)
  python -m benchmark.reference.run_case CASE.json --compare OUT_DIR/barlist.csv [--report R.json]
      classify predictions against the reference
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = ROOT          # --data-root: where the (git-ignored) drawings live


def _pdf(case: dict) -> Path:
    return DATA_ROOT / case["pdf"]


def build_reference(case: dict) -> dict:
    from .asa_barlist import read_asa_barlist
    pdf = _pdf(case)
    pages = case["reference_pages"]
    out = {"case_id": case["case_id"], "source_pdf": case["pdf"], "reference_pages": pages,
           "status": case["reference"]["status"],
           "note": "Transcribed from the PDF text layer as printed; nothing corrected or reconciled.",
           "pages": []}
    for p in pages:
        out["pages"].append(read_asa_barlist(str(pdf), p))
    first = out["pages"][0]
    out["lines"], out["shapes"], out["printed_weight_lbs"] = first["lines"], first["shapes"], first["printed_weight_lbs"]
    bars = [ln for ln in out["lines"] if ln["kind"] == "bar"]
    out["checks"] = {"lines": len(out["lines"]), "bar_lines": len(bars),
                     "sum_total_lbs": sum(int(ln["total_lbs"]) for ln in bars if (ln["total_lbs"] or "").isdigit()),
                     "printed_weight_lbs": first["printed_weight_lbs"]}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--build-reference", action="store_true")
    ap.add_argument("--predict")
    ap.add_argument("--model", default="claude-opus-5-5")
    ap.add_argument("--compare")
    ap.add_argument("--report")
    ap.add_argument("--data-root")
    a = ap.parse_args(argv)
    global DATA_ROOT
    if a.data_root:
        DATA_ROOT = Path(a.data_root)
    case = json.loads(Path(a.case).read_text())
    from .prediction_input import assert_separated, write_prediction_pdf
    assert_separated(case)
    if a.build_reference:
        ref = build_reference(case)
        dst = ROOT / case["reference"]["fixture"]
        dst.write_text(json.dumps(ref, indent=1, ensure_ascii=False))
        print(json.dumps(ref["checks"]))
    if a.predict:
        out = Path(a.predict)
        pdf = out / "prediction_input.pdf"
        write_prediction_pdf(_pdf(case), case["prediction_pages"], pdf)
        sys.path.insert(0, str(ROOT))
        from src.pipeline import run
        run(pdf, out / "out", case["case_id"], None, dpi=300, model=a.model)
    if a.compare:
        from .compare import compare
        ref = json.loads((ROOT / case["reference"]["fixture"]).read_text())
        with open(a.compare, newline="") as f:
            preds = list(csv.DictReader(f))
        rep = compare(ref, preds, case)
        if a.report:
            Path(a.report).write_text(json.dumps(rep, indent=1, ensure_ascii=False))
        print(json.dumps(rep["summary"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
