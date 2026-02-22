from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
import csv
import re
import traceback
import logging
import time

import fitz  # PyMuPDF
import pandas as pd

from .pipeline import run as run_pipeline

logger = logging.getLogger(__name__)


# -----------------------------------------------------------------------------
# Regex signatures used for lightweight scoring
# -----------------------------------------------------------------------------
# Why these signatures:
# - They are robust against row order changes and many formatting changes.
# - They let us quickly detect regressions in core estimating behavior.
# - They are intentionally simple so we can run hundreds of PDFs quickly.
QTY_SIZE_PATTERN = re.compile(r"(\d+)\s*[F]?\s*#\s*(\d{1,2})\b", re.IGNORECASE)
MARK_PATTERN = re.compile(r"\b(?:MK|MARK)\s*([A-Z]?\d{3,4})\b", re.IGNORECASE)


@dataclass
class Pair:
    input_pdf: str
    expected_pdf: str


def _extract_expected_signatures(expected_pdf: Path) -> Tuple[Counter, Set[str]]:
    """
    Extract expected signatures from a "gold" PDF.

    Returns:
    - qty/size multiset as Counter[(qty, '#N')]
    - unique bar marks set
    """
    doc = fitz.open(expected_pdf)
    text = "\n".join((doc[p].get_text("text") or "") for p in range(len(doc))).upper()

    qty_size_counter: Counter = Counter()
    for qty, size_num in QTY_SIZE_PATTERN.findall(text):
        qty_size_counter[(int(qty), f"#{size_num}")] += 1

    marks = set(MARK_PATTERN.findall(text))
    return qty_size_counter, marks


def _extract_pred_signatures(barlist_csv: Path) -> Tuple[Counter, Set[str], int]:
    """
    Extract prediction signatures from generated barlist.csv.

    Returns:
    - qty/size multiset as Counter[(qty, '#N')]
    - unique bar marks set
    - raw predicted row count
    """
    if not barlist_csv.exists():
        return Counter(), set(), 0

    df = pd.read_csv(barlist_csv)
    qty_size_counter: Counter = Counter()
    marks: Set[str] = set()

    for _, row in df.iterrows():
        qty_raw = str(row.get("Quantity", "")).strip()
        size_raw = str(row.get("BarSize", "")).strip().upper().replace(" ", "")
        if qty_raw and size_raw and qty_raw.lower() != "nan" and size_raw.lower() != "nan":
            try:
                qty_size_counter[(int(float(qty_raw)), size_raw)] += 1
            except Exception:
                # Keep evaluation robust: one malformed row should not abort a run.
                pass

        mark = str(row.get("BarMark", "")).strip().upper()
        if mark and mark not in {"AUTO", "NAN"}:
            marks.add(mark)

    return qty_size_counter, marks, len(df)


def _counter_prf(pred: Counter, exp: Counter) -> Tuple[int, int, int, float, float, float]:
    keys = set(pred) | set(exp)
    tp = sum(min(pred[k], exp[k]) for k in keys)
    pred_total = sum(pred.values())
    exp_total = sum(exp.values())
    precision = tp / pred_total if pred_total else 0.0
    recall = tp / exp_total if exp_total else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return tp, pred_total, exp_total, precision, recall, f1


def _set_prf(pred: Set[str], exp: Set[str]) -> Tuple[int, int, int, float, float, float]:
    tp = len(pred & exp)
    pred_total = len(pred)
    exp_total = len(exp)
    precision = tp / pred_total if pred_total else 0.0
    recall = tp / exp_total if exp_total else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return tp, pred_total, exp_total, precision, recall, f1


def _load_manifest_pairs(manifest_csv: Path) -> List[Pair]:
    """
    Load only confirmed pairs from manifest.

    Guardrail:
    - We intentionally skip non-confirmed rows so noisy/unverified pairs
      do not pollute regression metrics.
    """
    pairs: List[Pair] = []
    with open(manifest_csv, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("pair_status") != "confirmed":
                continue
            input_pdf = (row.get("input_pdf") or "").strip()
            expected_pdf = (row.get("expected_pdf") or "").strip()
            if not input_pdf or not expected_pdf:
                continue
            pairs.append(Pair(input_pdf=input_pdf, expected_pdf=expected_pdf))
    return pairs


def run_regression(
    gold_dir: Path,
    out_dir: Path,
    model: str = "claude-sonnet-4-5-20250929",
    manifest_csv: Optional[Path] = None,
    ocr: bool = False,
    max_cases: Optional[int] = None,
    case_retries: int = 1,
    retry_backoff_seconds: float = 3.0,
) -> None:
    """
    Run a regression benchmark against gold PDFs and produce scored reports.

    Outputs:
    - out_dir/accuracy_report.csv (per-case detail)
    - out_dir/summary.csv (macro/micro aggregates)
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = manifest_csv or (gold_dir / "pair_manifest.csv")
    pairs = _load_manifest_pairs(manifest)
    if max_cases is not None and max_cases > 0:
        pairs = pairs[:max_cases]

    logger.info("Regression start: %d confirmed pair(s)", len(pairs))
    rows: List[Dict[str, object]] = []

    # Ensure retry configuration is always sane.
    case_retries = max(1, int(case_retries))
    retry_backoff_seconds = max(0.0, float(retry_backoff_seconds))

    for idx, pair in enumerate(pairs, start=1):
        input_pdf = gold_dir / pair.input_pdf
        expected_pdf = gold_dir / pair.expected_pdf
        case_out = out_dir / Path(pair.input_pdf).stem
        case_out.mkdir(parents=True, exist_ok=True)

        status = "ok"
        error_tail = ""
        attempts_used = 0

        if not input_pdf.exists() or not expected_pdf.exists():
            status = "missing_file"
            error_tail = f"input_exists={input_pdf.exists()} expected_exists={expected_pdf.exists()}"
            attempts_used = 0
            logger.warning("Case %d/%d missing files: %s", idx, len(pairs), pair.input_pdf)
        else:
            # Case-level retry loop:
            # - API-level retry is already handled inside ClaudeExtractor.
            # - This outer retry catches any remaining transient failures and
            #   keeps long benchmark runs from failing permanently on one case.
            for attempt in range(1, case_retries + 1):
                try:
                    run_pipeline(
                        pdf=input_pdf,
                        out_dir=case_out,
                        job_id=f"REG_{idx:03d}_A{attempt}",
                        pages=None,
                        model=model,
                        ocr=ocr,
                    )
                    status = "ok"
                    error_tail = ""
                    attempts_used = attempt
                    break
                except Exception:
                    status = "run_failed"
                    error_tail = traceback.format_exc()[-1800:]
                    attempts_used = attempt
                    if attempt < case_retries:
                        logger.warning(
                            "Case %d/%d attempt %d/%d failed. Retrying in %.1fs: %s",
                            idx,
                            len(pairs),
                            attempt,
                            case_retries,
                            retry_backoff_seconds,
                            pair.input_pdf,
                        )
                        if retry_backoff_seconds > 0:
                            time.sleep(retry_backoff_seconds)
                    else:
                        logger.exception("Case %d/%d failed after retries: %s", idx, len(pairs), pair.input_pdf)

        pred_counter: Counter = Counter()
        pred_marks: Set[str] = set()
        pred_rows = 0
        if status == "ok":
            try:
                pred_counter, pred_marks, pred_rows = _extract_pred_signatures(case_out / "barlist.csv")
            except Exception:
                status = "pred_read_failed"
                error_tail = traceback.format_exc()[-1800:]

        exp_counter: Counter = Counter()
        exp_marks: Set[str] = set()
        if status == "ok":
            try:
                exp_counter, exp_marks = _extract_expected_signatures(expected_pdf)
            except Exception:
                status = "expected_read_failed"
                error_tail = traceback.format_exc()[-1800:]

        _, pred_items, exp_items, qty_prec, qty_rec, qty_f1 = _counter_prf(pred_counter, exp_counter)
        _, pred_mark_count, exp_mark_count, mark_prec, mark_rec, mark_f1 = _set_prf(pred_marks, exp_marks)

        row = {
            "input_pdf": pair.input_pdf,
            "expected_pdf": pair.expected_pdf,
            "status": status,
            "attempts_used": attempts_used,
            "pred_rows": pred_rows,
            "pred_qty_size_items": pred_items,
            "exp_qty_size_items": exp_items,
            "qty_size_precision": round(qty_prec, 4),
            "qty_size_recall": round(qty_rec, 4),
            "qty_size_f1": round(qty_f1, 4),
            "pred_marks": pred_mark_count,
            "exp_marks": exp_mark_count,
            "mark_precision": round(mark_prec, 4),
            "mark_recall": round(mark_rec, 4),
            "mark_f1": round(mark_f1, 4),
            "error_tail": error_tail,
        }
        rows.append(row)

        # Write incremental progress so long benchmarks are recoverable/debuggable.
        pd.DataFrame(rows).to_csv(out_dir / "accuracy_report.csv", index=False)
        logger.info(
            "Case %d/%d: %s status=%s qty_f1=%.4f mark_f1=%.4f",
            idx,
            len(pairs),
            pair.input_pdf,
            status,
            qty_f1,
            mark_f1,
        )

    report_df = pd.DataFrame(rows)

    # Aggregate macro metrics across rows.
    if len(report_df) == 0:
        summary = {
            "pairs_tested": 0,
            "status_ok": 0,
            "status_failed": 0,
            "macro_qty_size_precision": 0.0,
            "macro_qty_size_recall": 0.0,
            "macro_qty_size_f1": 0.0,
            "macro_mark_f1": 0.0,
            "micro_qty_size_precision": 0.0,
            "micro_qty_size_recall": 0.0,
            "micro_qty_size_f1": 0.0,
        }
    else:
        tp_sum = 0.0
        pred_sum = 0
        exp_sum = 0
        for _, r in report_df.iterrows():
            # Recover TP using recall * expected_count for micro aggregate.
            tp_sum += float(r["qty_size_recall"]) * int(r["exp_qty_size_items"])
            pred_sum += int(r["pred_qty_size_items"])
            exp_sum += int(r["exp_qty_size_items"])

        micro_prec = tp_sum / pred_sum if pred_sum else 0.0
        micro_rec = tp_sum / exp_sum if exp_sum else 0.0
        micro_f1 = (2 * micro_prec * micro_rec / (micro_prec + micro_rec)) if (micro_prec + micro_rec) else 0.0

        summary = {
            "pairs_tested": int(len(report_df)),
            "status_ok": int((report_df["status"] == "ok").sum()),
            "status_failed": int((report_df["status"] != "ok").sum()),
            "macro_qty_size_precision": round(float(report_df["qty_size_precision"].mean()), 4),
            "macro_qty_size_recall": round(float(report_df["qty_size_recall"].mean()), 4),
            "macro_qty_size_f1": round(float(report_df["qty_size_f1"].mean()), 4),
            "macro_mark_f1": round(float(report_df["mark_f1"].mean()), 4),
            "micro_qty_size_precision": round(micro_prec, 4),
            "micro_qty_size_recall": round(micro_rec, 4),
            "micro_qty_size_f1": round(micro_f1, 4),
        }

    pd.DataFrame([summary]).to_csv(out_dir / "summary.csv", index=False)
    logger.info("Regression complete. Summary: %s", summary)
