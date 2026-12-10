"""
Correction capture — the data-flywheel intake valve.

Every barlist row the pipeline predicts, and every edit an estimator makes
to one, is logged here as a schema-stable JSONL event. The resulting bank
of (predicted, corrected, evidence) triples is the single asset that powers,
in order:

  1. retrieval few-shot prompting  (useful from ~20-50 pairs, zero training)
  2. LoRA fine-tuning a small VLM  (decisive from ~500-1,000 pairs)
  3. per-archetype accuracy dashboards (who edits what, where)

Estimators are domain-expert labelers already doing this work during review;
this module just stops the labels from evaporating.

Relationship to `vistadetail.engine.correction_store` (Feature A): that store
learns qty/length ADJUSTMENTS per template mark for the deterministic engine.
This module captures EXTRACTION-side evidence-linked training pairs. They
serve different layers and do not overlap.

Design rules
------------
- Append-only JSONL (one event per line). Never rewritten, trivially
  greppable, schema versioned.
- Non-fatal by construction: the pipeline wraps calls in try/except; a
  capture failure must never break a takeoff run.
- No new dependencies (stdlib only).
- A "correction" carries the FULL corrected row; field diffs are computed
  at export time against the latest prediction for the same row_key.

CLI
---
    python -m src.correction_capture stats
    python -m src.correction_capture correct --job JOB --row-key KEY \
        --json '{"Quantity": 12}' --reason "schedule says 12" --by DR
    python -m src.correction_capture confirm --job JOB --row-key KEY --by DR
    python -m src.correction_capture export --out out/training_pairs.jsonl
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

import logging

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

# Fields that identify "the same bar row" across runs. Deliberately excludes
# volatile fields (confidence, review reasons) so a rerun of the same PDF
# yields the same row_key and corrections stay attached.
IDENTITY_FIELDS = (
    "JobID",
    "PageNumber",
    "StructureKey",
    "StructureLabel",
    "BarMark",
    "BarSize",
    "Quantity",
    "Location",
    "Description",
)

# Fields worth diffing when an estimator corrects a row. Kept aligned with
# the barlist.csv columns an estimator actually edits.
DIFFABLE_FIELDS = (
    "BarMark", "BarSize", "Quantity", "Spacing", "Location", "Description",
    "BarShape", "BendType", "BendChartType",
    "DimA", "DimB", "DimC", "DimG",
    "Length", "CutLength", "CutLengthFinal",
)


def default_bank_dir() -> Path:
    """Central bank location (env-overridable)."""
    return Path(os.getenv("VISTA_CAPTURE_DIR", "data/corrections"))


def _canon(v: Any) -> str:
    """
    Canonical string for identity hashing and field diffing.

    Type-stable on purpose: the pipeline banks rows with native types
    (Quantity=46 int, or 46.0 float) while a reviewed barlist.csv read back
    through csv.DictReader yields strings ("46"). All three MUST canonicalize
    identically or corrections silently detach from their predictions.
    Also: 0 is a real value, not a missing one (no `or ""` falsy collapse).
    """
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        f = float(v)
        return str(int(f)) if f.is_integer() else repr(f)
    s = str(v).strip()
    try:
        f = float(s)
        return str(int(f)) if f.is_integer() else repr(f)
    except ValueError:
        return s.lower()


def row_key(row: Dict[str, Any]) -> str:
    """Stable identity hash for a barlist row (see IDENTITY_FIELDS)."""
    material = "\x1f".join(_canon(row.get(f)) for f in IDENTITY_FIELDS)
    return hashlib.sha1(material.encode("utf-8")).hexdigest()


def refusal_key(job_id: str, item: Dict[str, Any]) -> str:
    """Stable identity for a withheld cage: job + page + structure + status.
    The reason text is left out so a re-run with reworded text keeps the key."""
    material = "\x1f".join(
        [_canon(job_id), _canon(item.get("page_number")),
         _canon(item.get("structure_ref")), _canon(item.get("status"))]
    )
    return hashlib.sha1(material.encode("utf-8")).hexdigest()


def bar_record_to_capture_row(bar: Any) -> Dict[str, Any]:
    """
    Convert a BarRecord (src.schema) into the flat dict this store logs.
    Mirrors the barlist.csv column names so corrections read naturally.
    Uses getattr so it never hard-fails on schema evolution.
    """
    g = lambda name: getattr(bar, name, None)  # noqa: E731 — local shorthand
    bbox = g("bbox_xywh")
    return {
        "JobID": g("job_id"),
        "PageNumber": g("page_number"),
        "StructureKey": g("structure_key"),
        "StructureLabel": g("structure_label"),
        "BarMark": g("bar_mark"),
        "BarSize": g("bar_size"),
        "Quantity": g("quantity"),
        "Spacing": g("spacing"),
        "Location": g("location"),
        "Description": g("description"),
        "BarShape": g("bar_shape"),
        "BendType": g("bend_type"),
        "BendChartType": g("bend_chart_type"),
        "DimA": g("dim_a"),
        "DimB": g("dim_b"),
        "DimC": g("dim_c"),
        "DimG": g("dim_g"),
        "Length": g("length"),
        "CutLength": g("cut_length"),
        "CutLengthFinal": g("cut_length_final"),
        "EvidenceText": g("evidence_text"),
        "BBox": list(bbox) if bbox else None,
        "Confidence": g("confidence"),
        "NeedsReview": bool(g("needs_review") or False),
        "NeedsReviewReason": g("needs_review_reason"),
    }


_WORD_RE = re.compile(r"[a-z0-9#@'\"/-]+")


def _tokens(text: str) -> set:
    return set(_WORD_RE.findall(str(text or "").lower()))


class TakeoffCaptureStore:
    """Append-only JSONL bank of prediction / correction / confirmation events."""

    def __init__(self, bank_dir: Optional[Path] = None):
        self.bank_dir = Path(bank_dir) if bank_dir else default_bank_dir()
        self.bank_path = self.bank_dir / "bank.jsonl"

    # ── writing ──────────────────────────────────────────────────────────

    def _append(self, event: Dict[str, Any]) -> None:
        self.bank_dir.mkdir(parents=True, exist_ok=True)
        with open(self.bank_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")

    def record_predictions(
        self,
        job_id: str,
        rows: Iterable[Dict[str, Any]],
        *,
        source: str = "extraction",
        archetype: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Log every predicted barlist row for a job. Returns rows logged."""
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        n = 0
        for row in rows:
            evidence = {
                "bbox_xywh": row.get("BBox"),
                "evidence_text": row.get("EvidenceText"),
                "page_number": row.get("PageNumber"),
            }
            if context:
                evidence.update(context)
            self._append(
                {
                    "schema_version": SCHEMA_VERSION,
                    "event": "prediction",
                    "ts": datetime.now().isoformat(),
                    "job_id": job_id,
                    "run_id": run_id,
                    "row_key": row_key(row),
                    "source": source,
                    "archetype": archetype,
                    "page_number": row.get("PageNumber"),
                    "evidence": evidence,
                    "predicted": row,
                }
            )
            n += 1
        return n

    def record_correction(
        self,
        job_id: str,
        key: str,
        corrected: Dict[str, Any],
        *,
        reason: str = "",
        corrector: str = "",
    ) -> None:
        """
        Log an estimator's correction. `corrected` may be a FULL row or a
        partial dict of just the changed fields — export merges it over the
        latest prediction either way.
        """
        self._append(
            {
                "schema_version": SCHEMA_VERSION,
                "event": "correction",
                "ts": datetime.now().isoformat(),
                "job_id": job_id,
                "row_key": key,
                "corrected": corrected,
                "reason": reason,
                "corrector": corrector,
            }
        )

    def record_confirmation(self, job_id: str, key: str, *, corrector: str = "") -> None:
        """Log that a reviewer confirmed a predicted row as-is (a positive label)."""
        self._append(
            {
                "schema_version": SCHEMA_VERSION,
                "event": "confirmation",
                "ts": datetime.now().isoformat(),
                "job_id": job_id,
                "row_key": key,
                "corrector": corrector,
            }
        )

    def record_refusals(self, job_id: str, items: Iterable[Dict[str, Any]]) -> int:
        """
        Log cages the engine WITHHELD (engine_review items). They produce no
        barlist rows, so record_predictions never sees them; without this the
        refused read, which is what a reviewer teaches most from, leaves no
        trace. Returns events written.
        """
        from .engine_review import extracted_values, unique_items

        n = 0
        for item in unique_items(items):
            self._append(
                {
                    "schema_version": SCHEMA_VERSION,
                    "event": "refusal",
                    "ts": datetime.now().isoformat(),
                    "job_id": job_id,
                    "row_key": refusal_key(job_id, item),
                    "page_number": item.get("page_number"),
                    "structure_ref": item.get("structure_ref"),
                    "status": item.get("status"),
                    "reason": item.get("reason"),
                    "extracted": extracted_values(item),
                }
            )
            n += 1
        return n

    def record_completion(
        self,
        job_id: str,
        key: str,
        inputs: Dict[str, Any],
        *,
        corrector: str = "",
    ) -> None:
        """Log the values a human supplied to finish a withheld cage (the label)."""
        self._append(
            {
                "schema_version": SCHEMA_VERSION,
                "event": "completion",
                "ts": datetime.now().isoformat(),
                "job_id": job_id,
                "row_key": key,
                "inputs": inputs,
                "corrector": corrector,
            }
        )

    # ── reading ──────────────────────────────────────────────────────────

    def events(self) -> Iterator[Dict[str, Any]]:
        if not self.bank_path.exists():
            return
        with open(self.bank_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    # A torn write must not poison the whole bank.
                    logger.warning("capture bank: skipping malformed line")

    def stats(self) -> Dict[str, int]:
        counts = {"prediction": 0, "correction": 0, "confirmation": 0,
                  "refusal": 0, "completion": 0}
        jobs = set()
        for ev in self.events():
            kind = str(ev.get("event") or "")
            if kind in counts:
                counts[kind] += 1
            if ev.get("job_id"):
                jobs.add(ev["job_id"])
        counts["jobs"] = len(jobs)
        counts["labeled_pairs"] = counts["correction"] + counts["confirmation"]
        return counts

    # ── the asset: training pairs ────────────────────────────────────────

    def export_training_pairs(self, out_path: Optional[Path] = None) -> List[Dict[str, Any]]:
        """
        Join predictions with their corrections/confirmations into training
        pairs. Latest prediction per (job_id, row_key) wins; latest human
        event per key decides the label.

        Pair shape:
        {
          "job_id", "row_key", "archetype",
          "evidence": {...},
          "predicted": {...},
          "corrected": {...} | null   (null => confirmed as-is),
          "label": "corrected" | "confirmed",
          "fields_changed": [...]     (empty for confirmations)
        }
        """
        latest_pred: Dict[tuple, Dict[str, Any]] = {}
        latest_human: Dict[tuple, Dict[str, Any]] = {}
        for ev in self.events():
            k = (str(ev.get("job_id")), str(ev.get("row_key")))
            kind = ev.get("event")
            if kind == "prediction":
                latest_pred[k] = ev
            elif kind in {"correction", "confirmation"}:
                latest_human[k] = ev

        pairs: List[Dict[str, Any]] = []
        for k, human in latest_human.items():
            pred_ev = latest_pred.get(k)
            if pred_ev is None:
                continue  # correction without a logged prediction — skip
            predicted = dict(pred_ev.get("predicted") or {})
            if human["event"] == "confirmation":
                corrected = None
                fields_changed: List[str] = []
                label = "confirmed"
            else:
                # Merge partial corrections over the prediction.
                corrected = dict(predicted)
                corrected.update(human.get("corrected") or {})
                fields_changed = [
                    f for f in DIFFABLE_FIELDS
                    if _canon(predicted.get(f)) != _canon(corrected.get(f))
                ]
                label = "corrected"
            pairs.append(
                {
                    "job_id": k[0],
                    "row_key": k[1],
                    "archetype": pred_ev.get("archetype"),
                    "evidence": pred_ev.get("evidence") or {},
                    "predicted": predicted,
                    "corrected": corrected,
                    "label": label,
                    "fields_changed": fields_changed,
                    "reason": human.get("reason", ""),
                }
            )

        if out_path is not None:
            out_path = Path(out_path)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as f:
                for p in pairs:
                    f.write(json.dumps(p, ensure_ascii=False, sort_keys=True) + "\n")
        return pairs

    def export_refusal_pairs(self) -> List[Dict[str, Any]]:
        """Join each withheld cage with the latest human completion, if any.
        Separate from export_training_pairs so its row-pair shape is unchanged.
        Shape: {job_id, row_key, page_number, structure_ref, status, reason,
        extracted, inputs | None, label: 'completed' | 'open'}."""
        latest_ref: Dict[tuple, Dict[str, Any]] = {}
        latest_done: Dict[tuple, Dict[str, Any]] = {}
        for ev in self.events():
            k = (str(ev.get("job_id")), str(ev.get("row_key")))
            if ev.get("event") == "refusal":
                latest_ref[k] = ev
            elif ev.get("event") == "completion":
                latest_done[k] = ev
        out: List[Dict[str, Any]] = []
        for k, ref in latest_ref.items():
            done = latest_done.get(k)
            out.append(
                {
                    "job_id": k[0],
                    "row_key": k[1],
                    "page_number": ref.get("page_number"),
                    "structure_ref": ref.get("structure_ref"),
                    "status": ref.get("status"),
                    "reason": ref.get("reason"),
                    "extracted": ref.get("extracted") or [],
                    "inputs": (done or {}).get("inputs"),
                    "label": "completed" if done else "open",
                }
            )
        return out

    # ── retrieval (few-shot rung of the ladder) ──────────────────────────

    def find_similar(self, text: str, k: int = 5) -> List[Dict[str, Any]]:
        """
        Return up to k labeled pairs most similar to `text` by token overlap
        (Jaccard) over evidence text + location + description. Deterministic,
        dependency-free; good enough to seed retrieval few-shot prompting.
        """
        query = _tokens(text)
        if not query:
            return []
        scored = []
        for pair in self.export_training_pairs():
            hay = " ".join(
                str(x or "")
                for x in (
                    (pair.get("evidence") or {}).get("evidence_text"),
                    pair["predicted"].get("Location"),
                    pair["predicted"].get("Description"),
                    pair["predicted"].get("BarSize"),
                    pair["predicted"].get("Spacing"),
                )
            )
            cand = _tokens(hay)
            if not cand:
                continue
            score = len(query & cand) / float(len(query | cand))
            if score > 0:
                scored.append((score, pair))
        scored.sort(key=lambda sp: -sp[0])
        return [p for _s, p in scored[:k]]

    # ── review ingestion (no-UI labeling path) ───────────────────────────

    def ingest_review(
        self,
        job_id: str,
        original_csv: Path,
        reviewed_csv: Path,
        *,
        corrector: str = "",
        confirm_unchanged: bool = True,
    ) -> Dict[str, int]:
        """
        Turn an estimator's edited copy of barlist.csv into flywheel events.

        Workflow: the pipeline writes barlist.csv (and banks predictions);
        the estimator copies it, edits rows in Excel, saves; this ingests the
        pair. Rows are matched BY POSITION (barlist.csv row order is
        deterministic and Excel edits-in-place preserve it) and keyed by the
        ORIGINAL row's identity — so editing an identity field like Quantity
        still attaches to the right prediction.

        Changed rows -> corrections; untouched rows -> confirmations (the
        estimator reviewed the sheet as a whole — Dane signs the form).
        Extra/missing trailing rows are counted, not guessed at.
        """
        import csv as _csv

        def _read(p: Path) -> List[Dict[str, Any]]:
            with open(p, newline="", encoding="utf-8-sig") as f:
                return [dict(r) for r in _csv.DictReader(f)]

        orig = _read(Path(original_csv))
        rev = _read(Path(reviewed_csv))
        n = min(len(orig), len(rev))
        summary = {"rows": n, "corrections": 0, "confirmations": 0,
                   "extra_reviewed_rows": max(0, len(rev) - n),
                   "missing_reviewed_rows": max(0, len(orig) - n)}

        for i in range(n):
            o, r = orig[i], rev[i]
            key = row_key(o)
            changed = [
                f for f in DIFFABLE_FIELDS
                if _canon(o.get(f)) != _canon(r.get(f))
            ]
            if changed:
                self.record_correction(
                    job_id, key, dict(r),
                    reason=f"review edit: {', '.join(changed)}",
                    corrector=corrector,
                )
                summary["corrections"] += 1
            elif confirm_unchanged:
                self.record_confirmation(job_id, key, corrector=corrector)
                summary["confirmations"] += 1

        if summary["extra_reviewed_rows"]:
            logger.warning(
                "ingest_review: %d reviewed row(s) beyond the original — bars "
                "ADDED in review are not yet captured as events (log them "
                "manually or extend the original run).",
                summary["extra_reviewed_rows"],
            )
        return summary


# ── CLI ──────────────────────────────────────────────────────────────────


def _main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Takeoff correction-capture bank")
    ap.add_argument("--bank-dir", default=None, help="override VISTA_CAPTURE_DIR")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("stats", help="show event counts")

    p_cor = sub.add_parser("correct", help="record a correction")
    p_cor.add_argument("--job", required=True)
    p_cor.add_argument("--row-key", required=True)
    p_cor.add_argument("--json", required=True, help="corrected fields as JSON")
    p_cor.add_argument("--reason", default="")
    p_cor.add_argument("--by", default="")

    p_conf = sub.add_parser("confirm", help="record a confirmation")
    p_conf.add_argument("--job", required=True)
    p_conf.add_argument("--row-key", required=True)
    p_conf.add_argument("--by", default="")

    p_exp = sub.add_parser("export", help="export training pairs JSONL")
    p_exp.add_argument("--out", required=True)

    p_ing = sub.add_parser(
        "ingest-review",
        help="diff an estimator-edited barlist.csv against the original and bank the events",
    )
    p_ing.add_argument("--job", required=True)
    p_ing.add_argument("--original", required=True, help="the pipeline's barlist.csv")
    p_ing.add_argument("--reviewed", required=True, help="the estimator-edited copy")
    p_ing.add_argument("--by", default="")
    p_ing.add_argument("--no-confirm", action="store_true",
                       help="do not log confirmations for unchanged rows")

    args = ap.parse_args(argv)
    store = TakeoffCaptureStore(Path(args.bank_dir) if args.bank_dir else None)

    if args.cmd == "stats":
        print(json.dumps(store.stats(), indent=2))
    elif args.cmd == "correct":
        store.record_correction(
            args.job, args.row_key, json.loads(args.json),
            reason=args.reason, corrector=args.by,
        )
        print("correction recorded")
    elif args.cmd == "confirm":
        store.record_confirmation(args.job, args.row_key, corrector=args.by)
        print("confirmation recorded")
    elif args.cmd == "export":
        pairs = store.export_training_pairs(Path(args.out))
        print(f"exported {len(pairs)} training pair(s) to {args.out}")
    elif args.cmd == "ingest-review":
        summary = store.ingest_review(
            args.job, Path(args.original), Path(args.reviewed),
            corrector=args.by, confirm_unchanged=not args.no_confirm,
        )
        print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
