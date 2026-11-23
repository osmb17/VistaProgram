from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, cast
import csv
import re
import traceback
import logging
import time

import fitz  # PyMuPDF
import pandas as pd

from .llm_claude import DEFAULT_PRO_MODEL
from .pipeline import run as run_pipeline

logger = logging.getLogger(__name__)


# -----------------------------------------------------------------------------
# Regex signatures used for lightweight scoring
# -----------------------------------------------------------------------------
# Why these signatures:
# - They are robust against row order changes and many formatting changes.
# - They let us quickly detect regressions in core estimating behavior.
# - They are intentionally simple so we can run hundreds of PDFs quickly.
# Match patterns like "5 #5", "12 #4", "77 f#4" on the SAME line.
# We intentionally use [ \t]* (not \s*) to prevent cross-line matches such as
# "4-8\n#5" (bar-length followed by bar-size on the next line) which would
# produce spurious (8, '#5') hits.
QTY_SIZE_PATTERN = re.compile(r"(\d+)[ \t]*[F]?[ \t]*#[ \t]*(\d{1,2})\b", re.IGNORECASE)
MARK_PATTERN = re.compile(r"\b(?:MK|MARK)\s*([A-Z]?\d{3,4})\b", re.IGNORECASE)


@dataclass
class Pair:
    input_pdf: str
    expected_pdf: str


def _normalize_bar_size_token(size_raw: str) -> str:
    t = str(size_raw or "").strip().upper().replace(" ", "")
    if t.startswith("F#"):
        t = "#" + t[2:]
    elif t.startswith("F") and len(t) > 1 and t[1:].isdigit():
        t = "#" + t[1:]
    elif t.isdigit():
        t = f"#{t}"
    return t


def _extract_expected_signatures_from_csv(expected_csv: Path) -> Tuple[Counter, Set[str]]:
    """
    Extract expected signatures from a hand-verified gold CSV when present.

    Supported columns:
    - Quantity
    - BarSize
    - BarMark
    """
    qty_size_counter: Counter = Counter()
    marks: Set[str] = set()

    with open(expected_csv, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            qty_raw = str(row.get("Quantity", "")).strip()
            size_raw = _normalize_bar_size_token(str(row.get("BarSize", "")))
            if qty_raw and size_raw and qty_raw.lower() != "nan" and size_raw.lower() != "nan":
                try:
                    qty_size_counter[(int(float(qty_raw)), size_raw)] += 1
                except Exception:
                    pass

            mark = str(row.get("BarMark", "")).strip().upper()
            if mark and mark not in {"AUTO", "NAN"}:
                marks.add(mark)

    return qty_size_counter, marks


def _extract_expected_signatures_from_pdf(expected_pdf: Path) -> Tuple[Counter, Set[str]]:
    """
    Extract expected signatures from a "gold" PDF.

    Returns:
    - qty/size multiset as Counter[(qty, '#N')]
    - unique bar marks set
    """
    doc = fitz.open(expected_pdf)
    page_text = [str(doc[p].get_text("text") or "") for p in range(len(doc))]
    text = "\n".join(page_text).upper()

    qty_size_counter: Counter = Counter()
    for qty, size_num in QTY_SIZE_PATTERN.findall(text):
        qty_size_counter[(int(qty), f"#{size_num}")] += 1

    marks = set(MARK_PATTERN.findall(text))
    return qty_size_counter, marks


def _extract_expected_signatures(expected_pdf: Path) -> Tuple[Counter, Set[str]]:
    """
    Extract expected signatures from the gold artifact for a case.

    Priority:
    1. Sibling hand-verified .gold.csv file when present
    2. The gold PDF itself
    """
    if expected_pdf.suffix.lower() == ".csv":
        return _extract_expected_signatures_from_csv(expected_pdf)

    gold_csv = expected_pdf.with_suffix(".gold.csv")
    if gold_csv.exists():
        logger.info("Using gold CSV override for regression scoring: %s", gold_csv.name)
        return _extract_expected_signatures_from_csv(gold_csv)

    return _extract_expected_signatures_from_pdf(expected_pdf)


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


def _extract_pred_bend_rows(barlist_csv: Path) -> List[Dict[str, Any]]:
    """
    Read per-bar bend-type rows from a generated barlist.csv for the
    per-bend-type diagnostic breakdown.

    Returns a list of dicts: {bend_key, needs_review, confidence, qty}.
    Empty list when the file is missing or unreadable.

    The bend key prefers BendChartType (the canonical bend designation), then
    BendType, then BarShape — whichever is first populated. This is a
    prediction-side diagnostic that surfaces WHICH shapes the pipeline emits and
    how often each needs review, so effort can target the hard shapes that fail
    most. It does NOT alter accuracy scoring.
    """
    if not barlist_csv.exists():
        return []
    try:
        df = pd.read_csv(barlist_csv)
    except Exception:
        # A malformed barlist must never break a regression run; the accuracy
        # path reports its own status separately.
        return []

    def _norm_bend_token(s: str) -> str:
        # Pandas reads an all-numeric bend column as float, so "11" arrives as
        # "11.0". Strip the artifact so it groups with "11" read as a string
        # elsewhere. Only touches "<digits>.0" — "2.5", "S1", "truss" pass through.
        s = str(s).strip()
        m = re.fullmatch(r"(\d+)\.0+", s)
        return m.group(1) if m else s

    def _first_nonempty(*vals) -> str:
        for v in vals:
            s = str(v).strip()
            if s and s.lower() != "nan":
                return _norm_bend_token(s)
        return "unknown"

    def _as_bool(v) -> bool:
        return str(v).strip().lower() in {"true", "1", "yes"}

    records: List[Dict[str, Any]] = []
    for _, row in df.iterrows():
        bend_key = _first_nonempty(
            row.get("BendChartType", ""),
            row.get("BendType", ""),
            row.get("BarShape", ""),
        )
        try:
            conf = float(row.get("Confidence", 0.0) or 0.0)
        except Exception:
            conf = 0.0
        try:
            qty = int(float(str(row.get("Quantity", 0)).strip() or 0))
        except Exception:
            qty = 0
        records.append(
            {
                "bend_key": bend_key,
                "needs_review": _as_bool(row.get("NeedsReview", False)),
                "confidence": conf,
                "qty": qty,
            }
        )
    return records


def _write_bend_type_breakdown(bend_rows: List[Dict[str, Any]], out_dir: Path) -> None:
    """
    Write a per-bend-type diagnostic across all scored cases to
    ``bend_type_breakdown.csv``.

    Columns:
    - BendType:        canonical bend designation (BendChartType/BendType/Shape)
    - Rows:            predicted bar rows of this type
    - TotalQty:        summed quantity
    - NeedsReviewRows: rows flagged for review
    - NeedsReviewPct:  NeedsReviewRows / Rows
    - AvgConfidence:   mean predicted confidence
    - Cases:           number of distinct PDFs this type appeared in

    Purpose: surface WHICH shapes the pipeline emits and which carry the most
    review risk, so the hardest shapes can be targeted first. Purely additive —
    does not touch macro/micro accuracy metrics.
    """
    cols = [
        "BendType",
        "Rows",
        "TotalQty",
        "NeedsReviewRows",
        "NeedsReviewPct",
        "AvgConfidence",
        "Cases",
    ]
    if not bend_rows:
        pd.DataFrame(columns=pd.Index(cols)).to_csv(out_dir / "bend_type_breakdown.csv", index=False)
        return

    agg: Dict[str, Dict[str, Any]] = {}
    for br in bend_rows:
        key = str(br.get("bend_key") or "unknown")
        a = agg.setdefault(
            key,
            {"rows": 0, "qty": 0, "review": 0, "conf_sum": 0.0, "cases": set()},
        )
        a["rows"] += 1
        a["qty"] += int(br.get("qty") or 0)
        a["review"] += 1 if br.get("needs_review") else 0
        a["conf_sum"] += float(br.get("confidence") or 0.0)
        a["cases"].add(str(br.get("case") or ""))

    records: List[Dict[str, Any]] = []
    for key, a in agg.items():
        rows_n = max(1, int(a["rows"]))
        records.append(
            {
                "BendType": key,
                "Rows": int(a["rows"]),
                "TotalQty": int(a["qty"]),
                "NeedsReviewRows": int(a["review"]),
                "NeedsReviewPct": round(a["review"] / rows_n, 4),
                "AvgConfidence": round(a["conf_sum"] / rows_n, 4),
                "Cases": len(a["cases"]),
            }
        )
    # Highest review risk first, then most rows — hard shapes float to the top.
    records.sort(
        key=lambda r: (-float(r["NeedsReviewPct"]), -int(r["Rows"]), str(r["BendType"]))
    )
    # records carry keys in `cols` order, so column order is preserved without
    # passing columns= (which trips pandas-stubs' Axes typing).
    pd.DataFrame(records).to_csv(out_dir / "bend_type_breakdown.csv", index=False)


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


def score_barlist(barlist_csv: Path, expected: Path) -> Dict[str, Any]:
    """Score one predicted barlist.csv against a gold artifact (PDF or .gold.csv).

    Same signature extraction and P/R/F1 as run_regression's per-case block, for
    callers (the model benchmark) that run the pipeline themselves. Additive:
    run_regression does not call this, so its numbers cannot drift through here.
    """
    pred_counter, pred_marks, pred_rows = _extract_pred_signatures(barlist_csv)
    exp_counter, exp_marks = _extract_expected_signatures(expected)
    _, pred_items, exp_items, qty_prec, qty_rec, qty_f1 = _counter_prf(pred_counter, exp_counter)
    _, pred_mark_count, exp_mark_count, mark_prec, mark_rec, mark_f1 = _set_prf(pred_marks, exp_marks)
    return {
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
        "has_gold_signatures": bool(exp_items > 0 or exp_mark_count > 0),
    }


def aggregate_scores(scored: List[Dict[str, Any]]) -> Dict[str, float]:
    """macro/micro qty-size and macro mark F1 over already-scoreable case rows.

    Mirrors run_regression's summary math: micro TP is recovered as
    recall * expected items, and mark F1 averages only cases where either side
    has marks.
    """
    def _mean(vals: List[float]) -> float:
        return round(sum(vals) / len(vals), 4) if vals else 0.0

    tp = sum(float(r["qty_size_recall"]) * int(r["exp_qty_size_items"]) for r in scored)
    pred = sum(int(r["pred_qty_size_items"]) for r in scored)
    exp = sum(int(r["exp_qty_size_items"]) for r in scored)
    mp = tp / pred if pred else 0.0
    mr = tp / exp if exp else 0.0
    mf = (2 * mp * mr / (mp + mr)) if (mp + mr) else 0.0
    marked = [r for r in scored if int(r["pred_marks"]) > 0 or int(r["exp_marks"]) > 0]
    return {
        "macro_qty_size_precision": _mean([float(r["qty_size_precision"]) for r in scored]),
        "macro_qty_size_recall": _mean([float(r["qty_size_recall"]) for r in scored]),
        "macro_qty_size_f1": _mean([float(r["qty_size_f1"]) for r in scored]),
        "macro_mark_f1": _mean([float(r["mark_f1"]) for r in marked]),
        "micro_qty_size_precision": round(mp, 4),
        "micro_qty_size_recall": round(mr, 4),
        "micro_qty_size_f1": round(mf, 4),
    }


def _load_manifest_pairs(manifest_csv: Path, include_statuses: Optional[Set[str]] = None) -> List[Pair]:
    """
    Load manifest pairs filtered by pair_status.

    Guardrail:
    - Default behavior keeps legacy semantics ("confirmed" only).
    - Callers can explicitly include additional statuses (e.g. candidate)
      when they want broader coverage runs.
    """
    statuses = {s.strip().lower() for s in (include_statuses or {"confirmed"}) if str(s).strip()}
    if not statuses:
        statuses = {"confirmed"}

    pairs: List[Pair] = []
    with open(manifest_csv, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            pair_status = str(row.get("pair_status") or "").strip().lower()
            if pair_status not in statuses:
                continue
            input_pdf = (row.get("input_pdf") or "").strip()
            expected_pdf = (row.get("expected_pdf") or "").strip()
            if not input_pdf or not expected_pdf:
                continue
            pairs.append(Pair(input_pdf=input_pdf, expected_pdf=expected_pdf))
    return pairs


def _is_infra_connection_failure(error_tail: str) -> bool:
    """
    Classify non-model infrastructure failures from traceback text.

    Purpose:
    - Detect repeated network/API transport issues where continuing the run
      is unlikely to succeed.
    - Abort early to save runtime and avoid spending credits on doomed retries.
    """
    t = str(error_tail or "").lower()
    tokens = [
        "apiconnectionerror",
        "connecterror",
        "nodename nor servname",
        "name or service not known",
        "temporary failure in name resolution",
        "failed to resolve",
    ]
    return any(tok in t for tok in tokens)


def _read_dropped_noise_stats(case_out: Path) -> Dict[str, object]:
    """
    Read deterministic structure-drop diagnostics from a case output folder.

    Source:
    - <case_out>/debug/dropped_structures.csv (written by pipeline filter)

    Returns stable counters so regression reports can track:
    - how much noise we filtered
    - which noise classes are most common
    """
    p = case_out / "debug" / "dropped_structures.csv"
    stats = {
        "dropped_structures_total": 0,
        "dropped_noise_schedule_table": 0,
        "dropped_noise_pipe_penetration_detail": 0,
        "dropped_noise_wall_corner_detail": 0,
        "dropped_noise_unknown_non_estimating": 0,
        "dropped_other": 0,
        "dropped_reasons": "",
    }
    if not p.exists():
        return stats

    reason_counter: Counter = Counter()
    try:
        with open(p, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                reason = str(row.get("DropReason") or "").strip()
                if not reason:
                    reason = "unknown_reason"
                reason_counter[reason] += 1
    except Exception:
        # Keep regression robust even if diagnostics file is malformed.
        return stats

    total = sum(reason_counter.values())
    stats["dropped_structures_total"] = int(total)
    stats["dropped_noise_schedule_table"] = int(reason_counter.get("noise_schedule_table", 0))
    stats["dropped_noise_pipe_penetration_detail"] = int(reason_counter.get("noise_pipe_penetration_detail", 0))
    stats["dropped_noise_wall_corner_detail"] = int(reason_counter.get("noise_wall_corner_detail", 0))
    stats["dropped_noise_unknown_non_estimating"] = int(reason_counter.get("noise_unknown_non_estimating", 0))

    known = {
        "noise_schedule_table",
        "noise_pipe_penetration_detail",
        "noise_wall_corner_detail",
        "noise_unknown_non_estimating",
    }
    stats["dropped_other"] = int(sum(v for k, v in reason_counter.items() if k not in known))

    # Human-readable compact reason rollup for quick triage.
    # Example: "noise_wall_corner_detail:3;noise_pipe_penetration_detail:2"
    stats["dropped_reasons"] = ";".join(
        f"{k}:{reason_counter[k]}" for k in sorted(reason_counter.keys())
    )
    return stats


def run_regression(
    gold_dir: Path,
    out_dir: Path,
    model: str = DEFAULT_PRO_MODEL,
    manifest_csv: Optional[Path] = None,
    pair_statuses: Optional[Set[str]] = None,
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
    pairs = _load_manifest_pairs(manifest, include_statuses=pair_statuses)
    if max_cases is not None and max_cases > 0:
        pairs = pairs[:max_cases]

    status_label = ",".join(sorted({s.strip().lower() for s in (pair_statuses or {"confirmed"}) if str(s).strip()}))
    logger.info("Regression start: %d pair(s) [pair_status in: %s]", len(pairs), status_label or "confirmed")
    rows: List[Dict[str, object]] = []
    # Per-bend-type diagnostic accumulator (additive; never affects scoring).
    bend_rows_all: List[Dict[str, Any]] = []
    consecutive_infra_failures = 0
    infra_abort_threshold = 2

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

        # Per-bend-type diagnostic: collect predicted bend rows for this case.
        # Defensive and additive — failures here never change scoring or status.
        if status == "ok":
            try:
                for _br in _extract_pred_bend_rows(case_out / "barlist.csv"):
                    _br["case"] = pair.input_pdf
                    bend_rows_all.append(_br)
            except Exception:
                logger.warning("Bend-type breakdown collection failed for %s (non-fatal)", pair.input_pdf)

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

        # Regression guardrail: if gold extractor finds no qty/size signatures and
        # no marks, the pair cannot be scored meaningfully.
        #
        # Why we keep the case:
        # - We still want runtime visibility (pipeline success/failure, outputs).
        # - We do NOT want this case to drag macro/micro metrics to 0 artificially.
        #
        # This is common when a manifest row points to a layout PDF without a bar
        # list table, or when the expected PDF formatting is not parseable by the
        # lightweight regex evaluator.
        has_gold_signatures = (exp_items > 0) or (exp_mark_count > 0)
        if status == "ok" and not has_gold_signatures:
            status = "no_gold_signatures"
        drop_stats = _read_dropped_noise_stats(case_out)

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
            "scored_for_accuracy": bool(status == "ok" and has_gold_signatures),
            "dropped_structures_total": drop_stats["dropped_structures_total"],
            "dropped_noise_schedule_table": drop_stats["dropped_noise_schedule_table"],
            "dropped_noise_pipe_penetration_detail": drop_stats["dropped_noise_pipe_penetration_detail"],
            "dropped_noise_wall_corner_detail": drop_stats["dropped_noise_wall_corner_detail"],
            "dropped_noise_unknown_non_estimating": drop_stats["dropped_noise_unknown_non_estimating"],
            "dropped_other": drop_stats["dropped_other"],
            "dropped_reasons": drop_stats["dropped_reasons"],
            "error_tail": error_tail,
        }
        rows.append(row)

        # Early abort guard for infrastructure outages:
        # - If two cases in a row fail due connectivity, the service/network is
        #   likely down for this environment.
        # - Stop immediately to preserve credits and let operator retry later.
        if status not in {"ok", "no_gold_signatures"} and _is_infra_connection_failure(error_tail):
            consecutive_infra_failures += 1
        else:
            consecutive_infra_failures = 0

        if consecutive_infra_failures >= infra_abort_threshold:
            logger.error(
                "Aborting regression early after %d consecutive infrastructure failures. "
                "Likely DNS/API connectivity issue; retry when network is stable.",
                consecutive_infra_failures,
            )
            # Persist progress immediately before breaking.
            pd.DataFrame(rows).to_csv(out_dir / "accuracy_report.csv", index=False)
            break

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

    # Aggregate metrics across rows that are truly scoreable.
    #
    # Scoreable row definition:
    # - status == "ok"
    # - expected side has at least one extracted signature (qty/size or mark)
    #
    # This keeps the benchmark honest: runtime/infra issues are still counted in
    # status columns, but accuracy math only uses cases with evaluatable gold.
    if len(report_df) == 0:
        summary = {
            "pairs_tested": 0,
            "pairs_scored": 0,
            "mark_scored_cases": 0,
            "status_ok": 0,
            "status_no_gold_signatures": 0,
            "status_failed": 0,
            "macro_qty_size_precision": 0.0,
            "macro_qty_size_recall": 0.0,
            "macro_qty_size_f1": 0.0,
            "macro_mark_f1": 0.0,
            "micro_qty_size_precision": 0.0,
            "micro_qty_size_recall": 0.0,
            "micro_qty_size_f1": 0.0,
            "dropped_structures_total": 0,
            "dropped_noise_schedule_table": 0,
            "dropped_noise_pipe_penetration_detail": 0,
            "dropped_noise_wall_corner_detail": 0,
            "dropped_noise_unknown_non_estimating": 0,
            "dropped_other": 0,
            "avg_dropped_structures_per_case": 0.0,
        }
    else:
        if "scored_for_accuracy" in report_df.columns:
            scored_mask = report_df["scored_for_accuracy"] == True  # noqa: E712
        else:
            scored_mask = report_df["status"] == "ok"
        scored_df = report_df[(report_df["status"] == "ok") & scored_mask]

        tp_sum = 0.0
        pred_sum = 0
        exp_sum = 0
        scored_records = cast(List[Dict[str, Any]], getattr(scored_df, "to_dict")(orient="records"))
        for r in scored_records:
            # Recover TP using recall * expected_count for micro aggregate.
            tp_sum += float(r.get("qty_size_recall") or 0.0) * int(r.get("exp_qty_size_items") or 0)
            pred_sum += int(r.get("pred_qty_size_items") or 0)
            exp_sum += int(r.get("exp_qty_size_items") or 0)

        micro_prec = tp_sum / pred_sum if pred_sum else 0.0
        micro_rec = tp_sum / exp_sum if exp_sum else 0.0
        micro_f1 = (2 * micro_prec * micro_rec / (micro_prec + micro_rec)) if (micro_prec + micro_rec) else 0.0

        # Mark F1 is only meaningful for cases where at least one side has marks.
        # When both pred_marks=0 and exp_marks=0, the F1 is vacuously 0.0 from
        # the prf function (0/0), but these cases should not be scored as failures
        # — they are simply "no marks expected and none produced", which is correct.
        # We exclude them from the macro average so the metric reflects only cases
        # where mark extraction was actually attempted or expected.
        mark_scored_df = scored_df[
            (scored_df["pred_marks"] > 0) | (scored_df["exp_marks"] > 0)
        ]

        status_values = [str(v) for v in report_df["status"].tolist()]
        qty_size_precision_values = [float(v) for v in scored_df["qty_size_precision"].tolist()]
        qty_size_recall_values = [float(v) for v in scored_df["qty_size_recall"].tolist()]
        qty_size_f1_values = [float(v) for v in scored_df["qty_size_f1"].tolist()]
        mark_f1_values = [float(v) for v in mark_scored_df["mark_f1"].tolist()]
        dropped_structures_total_values = [int(v) for v in report_df["dropped_structures_total"].tolist()]
        dropped_noise_schedule_values = [int(v) for v in report_df["dropped_noise_schedule_table"].tolist()]
        dropped_noise_pipe_values = [int(v) for v in report_df["dropped_noise_pipe_penetration_detail"].tolist()]
        dropped_noise_wall_values = [int(v) for v in report_df["dropped_noise_wall_corner_detail"].tolist()]
        dropped_noise_unknown_values = [int(v) for v in report_df["dropped_noise_unknown_non_estimating"].tolist()]
        dropped_other_values = [int(v) for v in report_df["dropped_other"].tolist()]

        summary = {
            "pairs_tested": int(len(report_df)),
            "pairs_scored": int(len(scored_df)),
            "mark_scored_cases": int(len(mark_scored_df)),
            "status_ok": sum(1 for v in status_values if v == "ok"),
            "status_no_gold_signatures": sum(1 for v in status_values if v == "no_gold_signatures"),
            "status_failed": sum(1 for v in status_values if v not in {"ok", "no_gold_signatures"}),
            "macro_qty_size_precision": round(sum(qty_size_precision_values) / len(qty_size_precision_values), 4) if qty_size_precision_values else 0.0,
            "macro_qty_size_recall": round(sum(qty_size_recall_values) / len(qty_size_recall_values), 4) if qty_size_recall_values else 0.0,
            "macro_qty_size_f1": round(sum(qty_size_f1_values) / len(qty_size_f1_values), 4) if qty_size_f1_values else 0.0,
            "macro_mark_f1": round(sum(mark_f1_values) / len(mark_f1_values), 4) if mark_f1_values else 0.0,
            "micro_qty_size_precision": round(micro_prec, 4),
            "micro_qty_size_recall": round(micro_rec, 4),
            "micro_qty_size_f1": round(micro_f1, 4),
            "dropped_structures_total": sum(dropped_structures_total_values),
            "dropped_noise_schedule_table": sum(dropped_noise_schedule_values),
            "dropped_noise_pipe_penetration_detail": sum(dropped_noise_pipe_values),
            "dropped_noise_wall_corner_detail": sum(dropped_noise_wall_values),
            "dropped_noise_unknown_non_estimating": sum(dropped_noise_unknown_values),
            "dropped_other": sum(dropped_other_values),
            "avg_dropped_structures_per_case": round(
                sum(float(v) for v in dropped_structures_total_values) / max(1, len(dropped_structures_total_values)),
                4,
            ),
        }

    pd.DataFrame([summary]).to_csv(out_dir / "summary.csv", index=False)

    # Per-bend-type diagnostic breakdown (additive; independent of accuracy math).
    _write_bend_type_breakdown(bend_rows_all, out_dir)

    logger.info("Regression complete. Summary: %s", summary)
