from __future__ import annotations
from pathlib import Path
from typing import Any, List, Optional, cast
import pandas as pd
import json
import re
from .schema import StructureRecord, DetailLink, BarRecord
from .export_html_barlist import export_html_barlist

COLUMNS = [
  "JobID","SheetNumber","PageNumber","ElementType","ElementLabel","LocationRef",
  "EvidenceText","BBox","Confidence","NeedsReview","NeedsReviewReason","ExtractionSource","RegionID"
]

def export_all(
    records: List[StructureRecord],
    out_dir: Path,
    trial_tag: Optional[str] = None,
    detail_links: Optional[List[DetailLink]] = None,
    bar_records: Optional[List[BarRecord]] = None,
    schedule_review: Optional[List[dict]] = None,
    engine_review: Optional[List[dict]] = None,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    # Sort records for stable output ordering
    records = sorted(records, key=lambda r: (
        r.page_number,
        r.element_type or "",
        r.location_ref or "",
        r.element_label or "",
        r.evidence_text or ""
    ))

    rows=[]
    for r in records:
        rows.append({
            "JobID": r.job_id,
            "SheetNumber": r.sheet_number,
            "PageNumber": r.page_number,
            "ElementType": r.element_type,
            "ElementLabel": r.element_label,
            "LocationRef": r.location_ref,
            "EvidenceText": r.evidence_text,
            "BBox": None if r.bbox_xywh is None else ",".join(map(str, r.bbox_xywh)),
            "Confidence": r.confidence,
            "NeedsReview": r.needs_review,
            "NeedsReviewReason": r.needs_review_reason,
            "ExtractionSource": r.extraction_source,
            "RegionID": r.region_id
        })
    df = pd.DataFrame(rows, columns=COLUMNS)
    df.to_csv(out_dir/"structures.csv", index=False)
    df[df["NeedsReview"]==True].to_csv(out_dir/"review_queue.csv", index=False)
    # Milestone 4:
    # Build an estimator-facing "master list" grouped by structure type/location.
    # This gives the next pipeline stages a stable handoff artifact:
    # - what structures exist
    # - where they are
    # - how many were found
    # - how much review risk exists in each group
    export_structure_inventory(df, out_dir)

    # Write audit.json with optional trial_tag metadata
    audit_data = {
        "trial_tag": trial_tag,
        "total_records": len(records),
        "records": [r.model_dump() for r in records]
    }
    if schedule_review is not None:
        from .schedule_review import export_schedule_review
        audit_data['schedule_review_evidence'] = schedule_review
        export_schedule_review(schedule_review, out_dir)
    if engine_review:
        audit_data["engine_review"] = export_engine_review(engine_review, out_dir)
    with open(out_dir/"audit.json","w") as f:
        json.dump(audit_data, f, indent=2)

    # Milestone 2: Export detail links if provided
    if detail_links:
        export_detail_links(detail_links, out_dir)

    # Milestone 3: Export bar takeoff if provided
    if bar_records:
        export_bar_takeoff(bar_records, out_dir)
        # Milestone 7:
        # Emit a review-prioritized dashboard so estimators can quickly focus
        # on the highest-risk bars first instead of scanning full barlist rows.
        export_review_dashboard(bar_records, out_dir)
        # Milestone 5:
        # Produce a measurement-ready, deduplicated structure dimension table
        # from the generated barlist rows. This is intentionally derived from
        # current outputs so we do not alter extraction logic.
        export_structure_measurements(bar_records, records, out_dir)

    # Interactive barlist HTML:
    # Always emitted when bar records are present. Self-contained file with
    # embedded page images, two-panel layout, and click-to-highlight.
    if bar_records:
        _job_id = bar_records[0].job_id if bar_records else ""
        export_html_barlist(
            bar_records=bar_records,
            out_dir=out_dir,
            job_id=_job_id,
            pdf_name=str(out_dir.name),
        )


def export_structure_inventory(structures_df: pd.DataFrame, out_dir: Path) -> None:
    """
    Milestone 4: Export grouped structure inventory for measurement/estimating.

    Why this function exists:
    - `structures.csv` is row-level extraction data and is excellent for debugging.
    - Estimating workflows usually need grouped inventory views (type + location)
      to plan measurement and production work.
    - We keep this as a pure export/post-process step so extraction behavior
      remains unchanged and low-risk.

    Outputs:
    - structure_inventory.csv: grouped rows by element type + location.
    - structure_inventory_summary.csv: one-line totals for dashboard/status checks.
    """
    # Keep empty-file behavior deterministic so downstream tooling never breaks
    # on missing output files.
    inventory_path = out_dir / "structure_inventory.csv"
    summary_path = out_dir / "structure_inventory_summary.csv"

    if structures_df.empty:
        empty_cols = [
            "ElementType",
            "LocationRef",
            "GroupCount",
            "NeedsReviewCount",
            "NeedsReviewPct",
            "AvgConfidence",
            "MinConfidence",
            "Pages",
            "Labels",
        ]
        pd.DataFrame(columns=empty_cols).to_csv(inventory_path, index=False)
        pd.DataFrame(
            [
                {
                    "TotalStructures": 0,
                    "UniqueTypeLocationGroups": 0,
                    "TotalNeedsReview": 0,
                    "NeedsReviewPct": 0.0,
                    "AvgConfidence": 0.0,
                }
            ]
        ).to_csv(summary_path, index=False)
        return

    # Normalize nullable fields into stable grouping keys.
    # Using explicit placeholders avoids accidental NaN grouping behavior.
    work = structures_df.copy()
    work["ElementType"] = work["ElementType"].fillna("unknown")
    work["LocationRef"] = work["LocationRef"].fillna("unspecified")
    work["ElementLabel"] = work["ElementLabel"].fillna("")
    work["NeedsReview"] = work["NeedsReview"].fillna(False).astype(bool)
    confidence_numeric = pd.Series(pd.to_numeric(work["Confidence"], errors="coerce"), index=work.index)
    work["Confidence"] = confidence_numeric.fillna(0.0).astype(float)

    # Group by the exact inventory dimensions estimator teams care about now:
    # type + location.
    grouped = (
        work.groupby(["ElementType", "LocationRef"], dropna=False)
        .agg(
            GroupCount=("ElementType", "size"),
            NeedsReviewCount=("NeedsReview", "sum"),
            AvgConfidence=("Confidence", "mean"),
            MinConfidence=("Confidence", "min"),
            Pages=("PageNumber", lambda s: ",".join(str(v) for v in sorted(set(s.tolist())))),
            Labels=(
                "ElementLabel",
                # Limit label list length so CSV cells remain readable in spreadsheets.
                lambda s: "; ".join([v for v in sorted(set(x for x in s.tolist() if x))][:8]),
            ),
        )
        .reset_index()
    )

    # Explicit percentage column helps sorting/prioritizing manual review.
    grouped["NeedsReviewPct"] = (grouped["NeedsReviewCount"] / grouped["GroupCount"]).round(4)
    grouped["AvgConfidence"] = grouped["AvgConfidence"].round(4)
    grouped["MinConfidence"] = grouped["MinConfidence"].round(4)

    grouped_cols = [
        "ElementType",
        "LocationRef",
        "GroupCount",
        "NeedsReviewCount",
        "NeedsReviewPct",
        "AvgConfidence",
        "MinConfidence",
        "Pages",
        "Labels",
    ]
    grouped = grouped[
        grouped_cols
    ]
    grouped_records = cast(List[dict[str, Any]], getattr(grouped, "to_dict")(orient="records"))
    grouped_records.sort(
        key=lambda row: (
            -float(row.get("NeedsReviewPct") or 0.0),
            -int(row.get("GroupCount") or 0),
            str(row.get("ElementType") or ""),
            str(row.get("LocationRef") or ""),
        )
    )
    grouped = pd.DataFrame(grouped_records, columns=grouped_cols)
    grouped.to_csv(inventory_path, index=False)

    # Small summary file is useful for quick run health checks and UI widgets.
    total_structures = int(len(work))
    total_review = sum(1 for v in work["NeedsReview"].tolist() if bool(v))
    confidence_values = [float(v) for v in work["Confidence"].tolist()]
    summary = pd.DataFrame(
        [
            {
                "TotalStructures": total_structures,
                "UniqueTypeLocationGroups": int(len(grouped)),
                "TotalNeedsReview": total_review,
                "NeedsReviewPct": round(total_review / max(1, total_structures), 4),
                "AvgConfidence": round(sum(confidence_values) / max(1, len(confidence_values)), 4),
            }
        ]
    )
    summary.to_csv(summary_path, index=False)


# Milestone 2: Detail links export
LINK_COLUMNS = [
    "JobID", "PageNumber", "StructureKey", "ElementType", "ElementLabel", "LocationRef",
    "DetailKind", "DetailRef", "DetailSheet", "EvidenceText", "BBox",
    "Confidence", "NeedsReview", "NeedsReviewReason"
]

def export_detail_links(links: List[DetailLink], out_dir: Path):
    """Export Milestone 2 detail/callout links to structure_links.csv"""
    # Sort for stable output
    links = sorted(links, key=lambda l: (
        l.page_number,
        l.structure_key,
        l.detail_kind,
        l.detail_ref
    ))

    rows = []
    for link in links:
        rows.append({
            "JobID": link.job_id,
            "PageNumber": link.page_number,
            "StructureKey": link.structure_key,
            "ElementType": link.element_type,
            "ElementLabel": link.element_label,
            "LocationRef": link.location_ref,
            "DetailKind": link.detail_kind,
            "DetailRef": link.detail_ref,
            "DetailSheet": link.detail_sheet,
            "EvidenceText": link.evidence_text,
            "BBox": None if link.bbox_xywh is None else ",".join(map(str, link.bbox_xywh)),
            "Confidence": link.confidence,
            "NeedsReview": link.needs_review,
            "NeedsReviewReason": link.needs_review_reason
        })

    df = pd.DataFrame(rows, columns=LINK_COLUMNS)
    df.to_csv(out_dir/"structure_links.csv", index=False)


# Milestone 3: Bar takeoff export
BAR_COLUMNS = [
    # ── Identity / traceability (Steps 3, 9) ─────────────────────────────────
    "JobID", "PageNumber", "StructureKey",
    "StructureRef", "StructureLabel", "StructureDimensions",
    "PlanViewRef", "GoverningDetailRef", "SectionRef", "SourceDetails",
    # ── Bar identity ──────────────────────────────────────────────────────────
    "BarMark", "BarSize", "Quantity", "Spacing", "Location", "Description",
    # ── Bend chart (Step 6) ───────────────────────────────────────────────────
    "BarShape", "BendType", "BendChartType",
    "DimA", "DimB", "DimC", "DimG",
    "HookLeft", "HookRight",
    # ── Cut lengths (Step 7) ──────────────────────────────────────────────────
    # EstimatedCutLength = geometric sum of legs before JIP deduction
    # FabricatorCutLength = EstimatedCutLength minus JIP (what the shop cuts)
    "Length",
    "EstimatedCutLength", "FabricatorCutLength", "JipDeduction",
    # Backward-compat aliases kept for scoring/review code
    "CutLength", "CutLengthRaw", "CutLengthFinal",
    # ── QC ────────────────────────────────────────────────────────────────────
    "EvidenceText", "BBox", "Confidence", "NeedsReview", "NeedsReviewReason",
    "ResolvedFromSource", "SourceEvidenceCount", "ConflictCount", "ConflictSummary",
    # Appended (never reordered): the per-source evidence entries, each with its
    # own bbox_xywh. A bar read from two places on the sheet keeps both regions
    # here; the top-level BBox is only the primary one. The plan workspace reads
    # this to show every recorded region instead of discarding the extras.
    "SourceEvidenceJson",
    "FieldProvenanceJson",
    # Appended: a standard-plan solver's own shape for the row (all legs incl.
    # D, hoop OD/lap, bend radius, what is not modelled). Blank for other rows.
    "EngineGeometryJson",
]

def export_bar_takeoff(bars: List[BarRecord], out_dir: Path):
    """Export Milestone 3 bar takeoff to barlist.csv"""
    # Sort for stable output
    bars = sorted(bars, key=lambda b: (
        b.page_number,
        b.structure_key or "",
        b.bar_mark
    ))

    rows = []
    for bar in bars:
        rows.append({
            # ── Identity / traceability ───────────────────────────────────────
            "JobID": bar.job_id,
            "PageNumber": bar.page_number,
            "StructureKey": bar.structure_key,
            "StructureRef": bar.structure_ref,
            "StructureLabel": bar.structure_label,
            "StructureDimensions": bar.structure_dimensions,
            # Step 3/9 traceability: plan view → detail → section
            "PlanViewRef": bar.plan_view_ref,
            "GoverningDetailRef": bar.governing_detail_ref,
            "SectionRef": bar.section_ref,
            "SourceDetails": bar.source_details,
            # ── Bar identity ──────────────────────────────────────────────────
            "BarMark": bar.bar_mark,
            "BarSize": bar.bar_size,
            "Quantity": bar.quantity,
            "Spacing": bar.spacing,
            "Location": bar.location,
            "Description": bar.description,
            # ── Bend chart (Step 6) ───────────────────────────────────────────
            "BarShape": bar.bar_shape,
            "BendType": bar.bend_type,
            "BendChartType": bar.bend_chart_type,
            "DimA": bar.dim_a,
            "DimB": bar.dim_b,
            "DimC": bar.dim_c,
            "DimG": bar.dim_g,
            "HookLeft": bar.hook_left,
            "HookRight": bar.hook_right,
            # ── Cut lengths (Step 7) ──────────────────────────────────────────
            "Length": bar.length,
            "EstimatedCutLength": bar.estimated_cut_length,   # before JIP
            "FabricatorCutLength": bar.fabricator_cut_length, # after JIP
            "JipDeduction": bar.jip_deduction,
            # Backward-compat aliases
            "CutLength": bar.cut_length,
            "CutLengthRaw": bar.cut_length_raw,
            "CutLengthFinal": bar.cut_length_final,
            # ── QC ────────────────────────────────────────────────────────────
            "EvidenceText": bar.evidence_text,
            "BBox": None if bar.bbox_xywh is None else ",".join(map(str, bar.bbox_xywh)),
            "Confidence": bar.confidence,
            "NeedsReview": bar.needs_review,
            "NeedsReviewReason": bar.needs_review_reason,
            "ResolvedFromSource": bar.resolved_from_source,
            "SourceEvidenceCount": bar.source_evidence_count,
            "SourceEvidenceJson": bar.source_evidence_json,
            "FieldProvenanceJson": getattr(bar, "field_provenance_json", None),
            "EngineGeometryJson": (json.dumps(bar.engine_geometry, sort_keys=True)
                                   if getattr(bar, "engine_geometry", None) else None),
            "ConflictCount": bar.conflict_count,
            "ConflictSummary": bar.conflict_summary,
        })

    df = pd.DataFrame(rows, columns=BAR_COLUMNS)
    df.to_csv(out_dir/"barlist.csv", index=False)
    export_classic_barlist(bars, out_dir)


# Classic Cnstruct barlist columns (vistadetail BarRow.to_row / barlist_to_rows).
CLASSIC_COLUMNS = ["Mark", "Size", "Qty", "Length", "Shape", "Bend #",
                   "A", "B", "C", "D", "G", "J", "K", "O", "Notes", "Ref", "Review Flag"]


def export_engine_review(items: List[dict], out_dir: Path) -> List[dict]:
    """
    Review items for cages withheld from fabrication (ENGINE_REFUSED / INPUT_BLOCKED).

    Written to engine_review.json (full evidence: reason, problems, extracted cage
    parameters with authority/source refs, the model callouts that were withheld, and
    any conflicting rows from another extraction pass) and engine_review.csv (one line
    per cage). These are review items, never bars: nothing here is written to
    barlist.csv or classic_barlist.json. Duplicates from re-extraction are collapsed.
    """
    from .engine_review import extracted_values, unique_items
    unique = unique_items(items)
    (out_dir / "engine_review.json").write_text(json.dumps(unique, indent=2, default=str), encoding="utf-8")
    rows = [{
        "JobID": it.get("job_id"), "PageNumber": it.get("page_number"),
        "StructureRef": it.get("structure_ref"), "StructureLabel": it.get("structure_label"),
        "PlanCode": it.get("plan_code"), "Status": it.get("status"), "Reason": it.get("reason"),
        "Problems": " | ".join(it.get("problems") or []),
        "ExtractedValues": " | ".join(
            f"{v['field']}={v.get('verbatim') or v.get('bar_size') or ''}"
            + (f" [{v['authority']}]" if v.get("authority") else "")
            + (f" @ {v['source_ref']}" if v.get("source_ref") else "")
            for v in extracted_values(it)),
        "WithheldModelCallouts": len(it.get("withheld_callouts") or []),
        "WithheldCrossPassRows": len(it.get("cross_pass_rows") or []),
        "CrossPassConflict": bool(it.get("cross_pass_conflict")),
        "FabricationRows": 0, "ApprovalReady": False, "ReviewRequired": True,
    } for it in unique]
    pd.DataFrame(rows).to_csv(out_dir / "engine_review.csv", index=False)
    return [{k: it.get(k) for k in ("page_number", "structure_ref", "structure_label", "plan_code",
                                     "status", "reason", "problems", "cross_pass_conflict")} for it in unique]


def export_classic_barlist(bars: List[BarRecord], out_dir: Path) -> Optional[Path]:
    """
    Additive output: classic_barlist.json — the Classic engine rows exactly as
    the Classic app holds them, for every bar produced by the validated Classic
    cage engine (src/cage_engine.py). Written only when such rows exist.
    barlist.csv is unchanged.
    """
    classic = [b for b in bars if b.classic_engine_row]
    if not classic:
        return None
    structures: dict = {}
    for b in classic:
        p = b.classic_engine_row or {}
        r = p.get("row") or {}
        f = p.get("fmt") or {}
        legs = f.get("legs") or {}
        key = f"{b.page_number}|{b.structure_ref or ''}|{b.structure_label or ''}"
        s = structures.setdefault(key, {
            "page_number": b.page_number, "structure_ref": b.structure_ref,
            "structure_label": b.structure_label, "engine": p.get("engine"),
            "contract_version": p.get("contract_version"), "inputs": p.get("inputs"),
            "provenance": p.get("provenance"), "engine_warnings": p.get("engine_warnings"),
            "dimension_authority": p.get("dimension_authority"),
            "columns": CLASSIC_COLUMNS, "rows": [], "bars": [], "total_weight_lb": 0.0,
            "fabrication_ready_weight_lb": 0.0, "withheld_weight_lb": 0.0,
            "unweighed_marks": [],
        })
        s["rows"].append([
            r.get("mark"), r.get("size"), r.get("qty"), f.get("length"), r.get("shape"), r.get("bend_type"),
            *[(legs.get(L) or {}).get("fmt", "") for L in ("a", "b", "c", "d", "g", "j", "k", "o")],
            r.get("notes"), r.get("ref"), r.get("review_flag"),
        ])
        s["bars"].append({
            "row": r, "legs": legs, "length": f.get("length"), "weight_lb": p.get("weight_lb"),
            "bend_dims_required": p.get("bend_dims_required"), "assumptions": p.get("assumptions"),
            "needs_review": p.get("needs_review"), "review_reasons": p.get("review_reasons"),
            "fabrication_withheld": p.get("fabrication_withheld"),
        })
        # total_weight_lb keeps its v1.1 meaning (every engine row), and is split
        # so a consumer can tell settled steel from steel that is not cut-ready.
        # A withheld row's weight comes from the engine's own length, which for
        # an unmodelled bend is a LOWER BOUND on the real bar — never a
        # fabrication-ready weight, and never extrapolated to one here.
        # A row can also have NO weight: the engine published none because it
        # established no length (`engine_cut_length_withheld`). `or 0.0` would
        # fold that into the totals as a settled zero, so the three weights
        # would balance while quietly omitting real steel. Such a row is named
        # in `unweighed_marks` instead, and no weight is estimated for it.
        raw_w = p.get("weight_lb")
        if raw_w is None:
            if p.get("fabrication_withheld"):
                s["unweighed_marks"].append(str((p.get("row") or {}).get("mark") or "") or "(no mark)")
            continue
        w = float(raw_w)
        s["total_weight_lb"] = round(s["total_weight_lb"] + w, 2)
        bucket = "withheld_weight_lb" if p.get("fabrication_withheld") else "fabrication_ready_weight_lb"
        s[bucket] = round(s[bucket] + w, 2)
    for s in structures.values():
        # Present only when it has something to say: a structure whose every row
        # has a weight makes no claim about unweighed steel (contract v1.3).
        if not s["unweighed_marks"]:
            s.pop("unweighed_marks")
    path = out_dir / "classic_barlist.json"
    path.write_text(json.dumps({"format": "classic_barlist.v1", "structures": list(structures.values())},
                               indent=2, default=str), encoding="utf-8")
    return path


REVIEW_COLUMNS = [
    "JobID",
    "PageNumber",
    "StructureKey",
    "StructureRef",
    "StructureLabel",
    "BarMark",
    "BarSize",
    "Quantity",
    "CutLengthFinal",
    "BendChartType",
    "NeedsReview",
    "NeedsReviewReason",
    "Confidence",
    "ReadyForUse",
    "RiskScore",
    "ReviewLevel",
    "Recommendation",
]


def _review_reason_tokens(reason_text: Optional[str]) -> List[str]:
    """
    Split reason text into stable tokens.

    Current reason strings are space-separated reason IDs.
    """
    if reason_text is None:
        return []
    return [tok.strip() for tok in str(reason_text).split() if tok.strip()]


def _risk_score_for_bar(bar: BarRecord) -> int:
    """
    Deterministic risk score (0-100) for manual review prioritization.

    Scoring intent:
    - High score = inspect first.
    - Keep model-agnostic and deterministic so reruns are comparable.
    """
    score = 0.0

    # Confidence penalty (0..50): lower confidence -> higher risk.
    conf = float(bar.confidence or 0.0)
    score += max(0.0, min(1.0, 1.0 - conf)) * 50.0

    # Hard review flag adds fixed risk.
    if bool(bar.needs_review):
        score += 25.0

    # Reason-specific weights (tunable, deterministic).
    weights = {
        "placeholder_bar_mark": 20.0,
        "missing_structure_ref": 15.0,
        "missing_or_bad_structure_dims": 15.0,
        "missing_or_bad_spacing": 12.0,
        "missing_or_bad_cut_length": 12.0,
        "missing_or_bad_bar_shape": 10.0,
        "missing_bend_type": 10.0,
        "invalid_bar_size_token": 10.0,
        "missing_location_and_description": 8.0,
        "zero_quantity": 20.0,
        "zero_length": 20.0,
        "source_conflict": 18.0,
    }
    for tok in _review_reason_tokens(bar.needs_review_reason):
        score += weights.get(tok, 5.0)

    # Complex bends are more fabrication-sensitive, so slightly elevate priority.
    if str(bar.bend_chart_type or "").lower() in {"3", "4", "truss", "stirrup_per_90"}:
        score += 5.0

    return int(round(max(0.0, min(100.0, score))))


def _review_level(score: int) -> str:
    if score >= 90:
        return "critical"
    if score >= 60:
        return "high"
    if score >= 30:
        return "medium"
    return "low"


def _recommendation(ready_for_use: bool, level: str) -> str:
    if ready_for_use:
        return "ready_for_use"
    if level in {"critical", "high"}:
        return "manual_check_required"
    return "quick_review"


def export_review_dashboard(bars: List[BarRecord], out_dir: Path) -> None:
    """
    Milestone 7 review dashboard export.

    Output:
    - review_dashboard.csv (one row per bar, prioritized by risk)
    """
    rows = []
    for bar in bars:
        score = _risk_score_for_bar(bar)
        level = _review_level(score)
        ready_for_use = (not bool(bar.needs_review)) and float(bar.confidence or 0.0) >= 0.8
        rows.append(
            {
                "JobID": bar.job_id,
                "PageNumber": bar.page_number,
                "StructureKey": bar.structure_key,
                "StructureRef": bar.structure_ref,
                "StructureLabel": bar.structure_label,
                "BarMark": bar.bar_mark,
                "BarSize": bar.bar_size,
                "Quantity": bar.quantity,
                "CutLengthFinal": bar.cut_length_final or bar.cut_length,
                "BendChartType": bar.bend_chart_type,
                "NeedsReview": bool(bar.needs_review),
                "NeedsReviewReason": bar.needs_review_reason,
                "Confidence": round(float(bar.confidence or 0.0), 4),
                "ReadyForUse": ready_for_use,
                "RiskScore": score,
                "ReviewLevel": level,
                "Recommendation": _recommendation(ready_for_use, level),
            }
        )

    # Highest risk first for immediate triage in spreadsheet/UI.
    df = pd.DataFrame(rows, columns=REVIEW_COLUMNS).sort_values(
        by=["RiskScore", "PageNumber", "StructureKey", "BarMark"],
        ascending=[False, True, True, True],
    )
    df.to_csv(out_dir / "review_dashboard.csv", index=False)


_VULGAR_FRACTIONS = {"¼": " 1/4", "½": " 1/2", "¾": " 3/4", "⅛": " 1/8",
                     "⅜": " 3/8", "⅝": " 5/8", "⅞": " 7/8"}
_NOT_FRACTIONAL = object()
# [feet (' or ft) [-]] [whole inches (- or space)] num/den [" | in | '']
_FRACTIONAL_DIM_RE = re.compile(
    r"(?:(?P<ft>\d+)\s*(?:'|ft)\s*-?\s*)?"
    r"(?:(?P<whole>\d+)\s*(?:-|\s)\s*)?"
    r"(?P<num>\d+)\s*/\s*(?P<den>\d+)\s*"
    r"(?P<unit>\"|''|in\b|inch(?:es)?\b|'|ft\b)?"
)
# Unit-less feet-inches dash form with a fraction: "8-6 1/2" (as "8-6" = 8'-6").
_DASH_FRACTION_RE = re.compile(r"(?P<ft>\d+)\s*-\s*(?P<whole>\d+)\s+(?P<num>\d+)\s*/\s*(?P<den>\d+)")


def _parse_fractional_inches(t: str):
    """Inches for a token whose dimension carries a fraction of an inch.

    Returns a float, None when the fraction makes the token unreadable
    (zero or improper denominator, a fraction of a foot), or _NOT_FRACTIONAL
    when the token does not start with a fractional dimension (the caller
    then applies its existing rules unchanged).
    """
    for ch, rep in _VULGAR_FRACTIONS.items():
        t = t.replace(ch, rep)
    t = t.strip()
    m = _DASH_FRACTION_RE.fullmatch(t)
    if m is None:
        m = _FRACTIONAL_DIM_RE.match(t)
    if m is None:
        return _NOT_FRACTIONAL
    num, den = int(m.group("num")), int(m.group("den"))
    if den == 0 or num >= den:
        return None                      # "7/0", "5/4": not an architectural fraction
    unit = (m.groupdict().get("unit") or "").strip()
    if unit in ("'", "ft"):
        return None                      # fraction of a FOOT ("2 1/2'"): not supported
    if not unit and not m.group("ft") and m.re is _FRACTIONAL_DIM_RE:
        return None                      # bare "1/2" / "7 1/2": no unit, could be a ratio
    feet = float(m.group("ft")) if m.group("ft") else 0.0
    whole = float(m.group("whole")) if m.group("whole") else 0.0
    return feet * 12.0 + whole + num / den


def _parse_dim_token_to_inches(token: str) -> Optional[float]:
    """
    Parse one dimension token into inches.

    Supported token styles seen in current outputs:
    - "8ft 6in"
    - "8-6"
    - "102in"
    - "8'" / '8 ft'

    Returns None when parsing fails.
    """
    if token is None:
        return None
    t = str(token).strip().lower()
    if not t:
        return None

    # Fractional inches ("31'-7 1/2\"", "7-1/2\"", "3/4\" CLR", "6¼\"").
    # Without this branch the inch search below reads the fraction's
    # denominator as the inch value ("31'-7 1/2\"" -> 31'-2"). Only a token
    # that STARTS with the dimension is handled here; anything else keeps the
    # existing behaviour below.
    if "/" in t or any(ch in t for ch in _VULGAR_FRACTIONS):
        frac = _parse_fractional_inches(t)
        if frac is not _NOT_FRACTIONAL:
            return frac

    # Format: "8-6" means 8 feet 6 inches.
    m_dash = re.fullmatch(r"(\d+)\s*-\s*(\d+(?:\.\d+)?)", t)
    if m_dash:
        feet = float(m_dash.group(1))
        inches = float(m_dash.group(2))
        return feet * 12.0 + inches

    # Extract feet + inches if words/symbols are present.
    feet = 0.0
    inches = 0.0
    m_ft = re.search(r"(\d+(?:\.\d+)?)\s*(?:ft|')", t)
    m_in = re.search(r"(\d+(?:\.\d+)?)\s*(?:in|\")", t)
    if m_ft:
        feet = float(m_ft.group(1))
    if m_in:
        inches = float(m_in.group(1))
    if m_ft or m_in:
        return feet * 12.0 + inches

    # Numeric fallback:
    # if unit is unknown and value is large, we still treat as inches because
    # this file is only for measurement support, and conservative parsing avoids
    # hidden feet/inches conversion errors.
    m_num = re.fullmatch(r"\d+(?:\.\d+)?", t)
    if m_num:
        return float(m_num.group(0))
    return None


def _parse_structure_dims_text(dims_text: Optional[str]) -> dict:
    """
    Parse "StructureDimensions" text into normalized numeric fields.

    Expected common format:
    - "8ft 6in x 4ft 0in"
    - "8-6 x 4-0"

    Returns:
    {
      "length_in": Optional[float],
      "width_in": Optional[float],
      "parse_ok": bool,
      "parse_reason": str
    }
    """
    if dims_text is None or str(dims_text).strip() == "":
        return {
            "length_in": None,
            "width_in": None,
            "parse_ok": False,
            "parse_reason": "missing_dimensions_text",
        }

    text = str(dims_text).strip()
    parts = [p.strip() for p in re.split(r"\bx\b", text, flags=re.IGNORECASE) if p.strip()]
    if len(parts) < 2:
        return {
            "length_in": None,
            "width_in": None,
            "parse_ok": False,
            "parse_reason": "could_not_split_length_width",
        }

    length_in = _parse_dim_token_to_inches(parts[0])
    width_in = _parse_dim_token_to_inches(parts[1])
    if length_in is None or width_in is None:
        return {
            "length_in": None,
            "width_in": None,
            "parse_ok": False,
            "parse_reason": "failed_to_parse_numeric_dimensions",
        }

    return {
        "length_in": length_in,
        "width_in": width_in,
        "parse_ok": True,
        "parse_reason": "",
    }


def _contains_dimension_signal(text: Optional[str]) -> bool:
    """
    Detect whether text contains explicit dimensional evidence.

    We use this to label dimensional source quality:
    - explicit_plan_dim: dimensions likely appeared in plan/detail text
    - inferred_from_barlist: dimensions currently only present in bar output
    """
    if text is None:
        return False
    t = str(text).lower()
    patterns = [
        r"\d+\s*(?:ft|')\s*\d*\s*(?:in|\")?",
        r"\d+\s*-\s*\d+(?:\.5)?",
        r"\d+(?:\.\d+)?\s*(?:in|inch|inches)\b",
        r"\d+(?:\.\d+)?\s*(?:mm|cm|m)\b",
    ]
    return any(re.search(p, t) for p in patterns)


def export_structure_measurements(
    bars: List[BarRecord],
    structures: List[StructureRecord],
    out_dir: Path
) -> None:
    """
    Milestone 5: Export measurement-ready dimensions for each detected structure.

    Design constraints:
    - Keep architecture unchanged: this is a post-processing export layer.
    - Use existing extracted data (`barlist` structure_dimensions text).
    - Produce deterministic, auditable fields for estimating workflows.
    """
    out_path = out_dir / "structure_measurements.csv"

    if not bars:
        pd.DataFrame(
            columns=[
                "JobID",
                "PageNumber",
                "StructureKey",
                "StructureRef",
                "StructureLabel",
                "ElementType",
                "LocationRef",
                "StructureDimensionsRaw",
                "DimsSource",
                "LengthIn",
                "WidthIn",
                "AreaSqFt",
                "DimsParseOK",
                "DimsParseReason",
                "NeedsReview",
                "NeedsReviewReason",
                "AvgBarConfidence",
                "BarRowsUsed",
            ]
        ).to_csv(out_path, index=False)
        return

    # Build a small lookup to enrich bar-derived measurements with structure type
    # and location from structures.csv.
    # Keying by (page, label) is conservative and stable with current pipeline.
    struct_lookup = {}
    for s in structures:
        k = (s.page_number, (s.element_label or "").strip().lower())
        if k not in struct_lookup:
            struct_lookup[k] = s

    rows = []
    for b in bars:
        rows.append(
            {
                "JobID": b.job_id,
                "PageNumber": b.page_number,
                "StructureKey": b.structure_key,
                "StructureRef": b.structure_ref,
                "StructureLabel": b.structure_label,
                "StructureDimensionsRaw": b.structure_dimensions,
                "BarNeedsReview": bool(b.needs_review),
                "BarNeedsReviewReason": b.needs_review_reason or "",
                "BarConfidence": float(b.confidence),
            }
        )
    df = pd.DataFrame(rows)

    # Deduplicate to one row per structure identity.
    group_cols = [
        "JobID",
        "PageNumber",
        "StructureKey",
        "StructureRef",
        "StructureLabel",
        "StructureDimensionsRaw",
    ]
    agg = (
        df.groupby(group_cols, dropna=False)
        .agg(
            NeedsReview=("BarNeedsReview", "max"),
            NeedsReviewReason=(
                "BarNeedsReviewReason",
                lambda s: " | ".join(sorted(set(x for x in s.tolist() if x))),
            ),
            AvgBarConfidence=("BarConfidence", "mean"),
            BarRowsUsed=("BarConfidence", "size"),
        )
        .reset_index()
    )

    # Parse dimensions and compute normalized numeric measurement fields.
    parsed = agg["StructureDimensionsRaw"].apply(_parse_structure_dims_text)
    agg["LengthIn"] = parsed.apply(lambda d: d["length_in"])
    agg["WidthIn"] = parsed.apply(lambda d: d["width_in"])
    agg["DimsParseOK"] = parsed.apply(lambda d: d["parse_ok"])
    agg["DimsParseReason"] = parsed.apply(lambda d: d["parse_reason"])
    agg["AreaSqFt"] = (
        (agg["LengthIn"].fillna(0.0) * agg["WidthIn"].fillna(0.0)) / 144.0
    ).round(3)
    agg["AvgBarConfidence"] = agg["AvgBarConfidence"].round(4)

    # Enrich with element_type and location where we can map labels.
    # If no match, default to "unknown"/"unspecified" for deterministic output.
    def _lookup_structure(row):
        k = (int(row["PageNumber"]), str(row.get("StructureLabel") or "").strip().lower())
        return struct_lookup.get(k)

    def _element_type_for_row(row) -> str:
        s = _lookup_structure(row)
        return (s.element_type if s and s.element_type else "unknown")

    def _location_ref_for_row(row) -> str:
        s = _lookup_structure(row)
        return (s.location_ref if s and s.location_ref else "unspecified")

    def _dims_source_for_row(row) -> str:
        """
        Dimension source labeling for milestone tracking and review.

        explicit_plan_dim:
        - matched structure record exists, and its evidence text contains
          dimension-like tokens.
        inferred_from_barlist:
        - no direct dimension evidence found on structure record, so dimensions
          are currently coming from barlist/detail interpretation.
        """
        s = _lookup_structure(row)
        if not s:
            return "inferred_from_barlist"
        evidence_parts = [s.evidence_text, s.element_label, s.location_ref]
        if _contains_dimension_signal(" ".join(str(x or "") for x in evidence_parts)):
            return "explicit_plan_dim"
        return "inferred_from_barlist"

    agg["ElementType"] = agg.apply(_element_type_for_row, axis=1)
    agg["LocationRef"] = agg.apply(_location_ref_for_row, axis=1)
    agg["DimsSource"] = agg.apply(_dims_source_for_row, axis=1)

    # Stricter deterministic review layer for measurement reliability.
    # This does NOT remove rows; it only adds transparent guardrails.
    #
    # Why strict now:
    # - Milestone 5 needs trustworthy dimensions ready for estimator use.
    # - We should surface assumptions/inference explicitly instead of burying them.
    def _review_reasons_for_row(row) -> str:
        reasons = []
        existing = str(row.get("NeedsReviewReason") or "").strip()
        if existing:
            reasons.extend([r.strip() for r in existing.split("|") if r.strip()])

        if not bool(row["DimsParseOK"]):
            reasons.append("dimension_parse_failed")
        if str(row.get("DimsSource") or "") == "inferred_from_barlist":
            reasons.append("dimension_source_inferred")
        if str(row.get("ElementType") or "unknown") in {"unknown", "general_rebar"}:
            reasons.append("unknown_element_type")
        if str(row.get("LocationRef") or "unspecified") == "unspecified":
            reasons.append("missing_location_ref")

        # Typical range checks: wide enough to catch outliers without over-flagging.
        length_in = float(row.get("LengthIn") or 0.0)
        width_in = float(row.get("WidthIn") or 0.0)
        area_sqft = float(row.get("AreaSqFt") or 0.0)
        if row["DimsParseOK"]:
            if length_in < 12.0 or width_in < 12.0:
                reasons.append("dimension_below_typical_min")
            if length_in > 1200.0 or width_in > 1200.0:
                reasons.append("dimension_above_typical_max")
            if area_sqft < 4.0:
                reasons.append("area_below_typical_min")
            if area_sqft > 10000.0:
                reasons.append("area_above_typical_max")

        if float(row.get("AvgBarConfidence") or 0.0) < 0.65:
            reasons.append("low_bar_confidence")

        return " | ".join(sorted(set(reasons)))

    agg["NeedsReviewReason"] = agg.apply(_review_reasons_for_row, axis=1)
    agg["NeedsReview"] = agg["NeedsReview"] | (agg["NeedsReviewReason"].str.len() > 0)

    final_cols = [
        "JobID",
        "PageNumber",
        "StructureKey",
        "StructureRef",
        "StructureLabel",
        "ElementType",
        "LocationRef",
        "StructureDimensionsRaw",
        "DimsSource",
        "LengthIn",
        "WidthIn",
        "AreaSqFt",
        "DimsParseOK",
        "DimsParseReason",
        "NeedsReview",
        "NeedsReviewReason",
        "AvgBarConfidence",
        "BarRowsUsed",
    ]
    final = agg[
        final_cols
    ]
    final_records = cast(List[dict[str, Any]], getattr(final, "to_dict")(orient="records"))
    final_records.sort(
        key=lambda row: (
            int(row.get("PageNumber") or 0),
            str(row.get("ElementType") or ""),
            str(row.get("LocationRef") or ""),
            str(row.get("StructureLabel") or ""),
        )
    )
    final = pd.DataFrame(final_records, columns=final_cols)
    final.to_csv(out_path, index=False)


def _bbox_to_list(bbox) -> Optional[List[int]]:
    """
    Convert bbox tuple/list to a normalized integer list [x, y, w, h].

    We keep this conservative:
    - return None when shape is invalid
    - clamp to non-negative ints for browser overlay safety
    """
    if bbox is None:
        return None
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        x, y, w, h = [int(round(float(v))) for v in bbox]
    except Exception:
        return None
    x = max(0, x)
    y = max(0, y)
    w = max(0, w)
    h = max(0, h)
    return [x, y, w, h]


def export_interactive_report(
    records: List[StructureRecord],
    detail_links: List[DetailLink],
    bar_records: List[BarRecord],
    out_dir: Path,
) -> None:
    """
    Export a lightweight interactive HTML review page.

    Output:
    - interactive_report.html

    Design goals:
    - No new runtime dependencies.
    - No backend required; pure static HTML/JS/CSS.
    - Show plan page image + clickable overlays when bbox exists.
    - Keep deterministic and reproducible from existing run artifacts.
    """
    # Ensure output directory exists so this exporter can also run standalone
    # in smoke tests and tooling scripts.
    out_dir.mkdir(parents=True, exist_ok=True)
    pages_dir = out_dir / "pages"
    page_files = sorted(pages_dir.glob("page_*.png"))

    # Build page descriptors from rendered page images.
    # We parse page number from "page_001.png" style naming.
    page_descriptors = []
    for pf in page_files:
        m = re.match(r"page_(\d+)\.png$", pf.name)
        if not m:
            continue
        page_descriptors.append(
            {
                "page_number": int(m.group(1)),
                "image_path": f"pages/{pf.name}",
            }
        )
    page_descriptors = sorted(page_descriptors, key=lambda p: p["page_number"])

    # Serialize structures for browser rendering.
    structures_payload = []
    for s in records:
        structures_payload.append(
            {
                "page_number": int(s.page_number),
                "element_type": s.element_type or "unknown",
                "element_label": s.element_label or "",
                "location_ref": s.location_ref or "",
                "evidence_text": s.evidence_text or "",
                "confidence": float(s.confidence or 0.0),
                "needs_review": bool(s.needs_review),
                "needs_review_reason": s.needs_review_reason or "",
                "bbox": _bbox_to_list(s.bbox_xywh),
                "extraction_source": s.extraction_source or "",
                "region_id": s.region_id or "",
            }
        )

    # Serialize detail links (Milestone 2 visual linkage view).
    links_payload = []
    for l in detail_links:
        links_payload.append(
            {
                "page_number": int(l.page_number),
                "structure_key": l.structure_key or "",
                "element_type": l.element_type or "",
                "element_label": l.element_label or "",
                "location_ref": l.location_ref or "",
                "detail_kind": l.detail_kind or "unknown",
                "detail_ref": l.detail_ref or "",
                "detail_sheet": l.detail_sheet or "",
                "evidence_text": l.evidence_text or "",
                "confidence": float(l.confidence or 0.0),
                "needs_review": bool(l.needs_review),
                "needs_review_reason": l.needs_review_reason or "",
                "bbox": _bbox_to_list(l.bbox_xywh),
            }
        )

    # Serialize bars (Milestone 3/6 table + inspect).
    bars_payload = []
    for b in bar_records:
        bars_payload.append(
            {
                "page_number": int(b.page_number),
                "structure_key": b.structure_key or "",
                "structure_ref": b.structure_ref or "",
                "structure_label": b.structure_label or "",
                "bar_mark": b.bar_mark or "",
                "bar_size": b.bar_size or "",
                "quantity": b.quantity or "",
                "length": b.length or "",
                "cut_length": b.cut_length_final or b.cut_length or "",
                "bend_type": b.bend_type or "",
                "bend_chart_type": b.bend_chart_type or "",
                "dim_a": b.dim_a or "",
                "dim_b": b.dim_b or "",
                "dim_c": b.dim_c or "",
                "dim_g": b.dim_g or "",
                "location": b.location or "",
                "description": b.description or "",
                "confidence": float(b.confidence or 0.0),
                "needs_review": bool(b.needs_review),
                "needs_review_reason": b.needs_review_reason or "",
                "bbox": _bbox_to_list(b.bbox_xywh),
            }
        )

    # Embed as JSON so report is portable and can be opened directly.
    payload_json = json.dumps(
        {
            "pages": page_descriptors,
            "structures": structures_payload,
            "links": links_payload,
            "bars": bars_payload,
        },
        indent=2,
    )
    # Keep JSON embeddable inside <script> safely without HTML entity escaping.
    # We only neutralize closing tags so browser parser cannot terminate script early.
    payload_json_safe = payload_json.replace("</", "<\\/")

    html_text = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Vista Plan + Barlist Report</title>
  <style>
    :root {{
      --bg: #f5f5f5;
      --panel: #ffffff;
      --line: #e5e7eb;
      --text: #111827;
      --muted: #6b7280;
      --structure: #2563eb;
      --link: #7c3aed;
      --bar: #0f766e;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font: 13px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }}
    .wrap {{
      max-width: 1200px;
      margin: 0 auto;
      padding: 12px;
    }}
    .panel {{
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 10px;
      margin-bottom: 10px;
    }}
    .top {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      margin-bottom: 8px;
    }}
    h1 {{
      font-size: 16px;
      margin: 0 0 6px 0;
      font-weight: 600;
    }}
    select, label {{
      font-size: 12px;
    }}
    select {{
      padding: 4px 6px;
      border: 1px solid var(--line);
      border-radius: 4px;
      background: #fff;
    }}
    .muted {{
      color: var(--muted);
      font-size: 12px;
    }}
    .page-wrap {{
      position: relative;
      width: fit-content;
      max-width: 100%;
      border: 1px solid var(--line);
    }}
    #plan-image {{
      display: block;
      max-width: 100%;
      height: auto;
    }}
    #overlay-root {{
      position: absolute;
      left: 0;
      top: 0;
      width: 100%;
      height: 100%;
      pointer-events: none;
    }}
    .overlay {{
      position: absolute;
      border: 2px solid var(--structure);
      background: rgba(37, 99, 235, 0.10);
      pointer-events: auto;
    }}
    .overlay.link {{
      border-color: var(--link);
      background: rgba(124, 58, 237, 0.10);
    }}
    .overlay.bar {{
      border-color: var(--bar);
      background: rgba(15, 118, 110, 0.10);
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 12px;
    }}
    th, td {{
      border-bottom: 1px solid #f0f0f0;
      text-align: left;
      padding: 6px;
      vertical-align: top;
    }}
    th {{
      background: #fafafa;
      font-weight: 600;
    }}
    .tiny {{
      font-size: 11px;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="panel">
      <h1>Plan Review + Barlist</h1>
      <div class="top">
        <label>Page:
          <select id="page-filter"></select>
        </label>
        <label><input type="checkbox" id="show-structure" checked> Structure</label>
        <label><input type="checkbox" id="show-link" checked> Detail Link</label>
        <label><input type="checkbox" id="show-bar" checked> Bar</label>
      </div>
      <div class="muted" id="summary-line"></div>
      <div class="page-wrap">
        <img id="plan-image" alt="Plan page">
        <div id="overlay-root"></div>
      </div>
      <div class="muted" id="overlay-hint"></div>
    </div>

    <div class="panel">
      <h1>Barlist</h1>
      <table>
        <thead>
          <tr>
            <th>Page</th>
            <th>Structure</th>
            <th>Bar Mark</th>
            <th>Size</th>
            <th>Qty</th>
            <th>Length</th>
            <th>Cut Length</th>
            <th>Bend</th>
            <th>Review</th>
          </tr>
        </thead>
        <tbody id="bar-rows"></tbody>
      </table>
    </div>

    <div class="panel">
      <h1>Structures</h1>
      <table>
        <thead>
          <tr>
            <th>Page</th>
            <th>Type</th>
            <th>Label</th>
            <th>Location</th>
            <th>Confidence</th>
          </tr>
        </thead>
        <tbody id="structure-rows"></tbody>
      </table>
    </div>

    <div class="panel">
      <h1>Detail Links</h1>
      <table>
        <thead>
          <tr>
            <th>Page</th>
            <th>Kind</th>
            <th>Ref</th>
            <th>Sheet</th>
            <th>Confidence</th>
          </tr>
        </thead>
        <tbody id="link-rows"></tbody>
      </table>
    </div>
  </div>

  <script id="report-data" type="application/json">{payload_json_safe}</script>
  <script>
    const data = JSON.parse(document.getElementById("report-data").textContent);
    const pageFilter = document.getElementById("page-filter");
    const planImage = document.getElementById("plan-image");
    const overlayRoot = document.getElementById("overlay-root");
    const overlayHint = document.getElementById("overlay-hint");
    const summaryLine = document.getElementById("summary-line");
    const barRows = document.getElementById("bar-rows");
    const structureRows = document.getElementById("structure-rows");
    const linkRows = document.getElementById("link-rows");
    const showStructure = document.getElementById("show-structure");
    const showLink = document.getElementById("show-link");
    const showBar = document.getElementById("show-bar");

    const pages = data.pages.map(p => p.page_number).sort((a, b) => a - b);
    pageFilter.innerHTML = pages.map(p => `<option value="${{p}}">Page ${{p}}</option>`).join("");
    if (!pages.length) {{
      pageFilter.innerHTML = '<option value="">No pages</option>';
    }}

    function pageImagePath(pageNumber) {{
      const hit = data.pages.find(p => p.page_number === pageNumber);
      return hit ? hit.image_path : "";
    }}

    function kindClass(kind) {{
      if (kind === "link") return "link";
      if (kind === "bar") return "bar";
      return "structure";
    }}

    function formatReview(flag, reason) {{
      if (!flag) return "No";
      return reason ? `Yes (${{reason}})` : "Yes";
    }}

    function renderTables(pageNumber) {{
      const bars = data.bars.filter(b => b.page_number === pageNumber);
      const structs = data.structures.filter(s => s.page_number === pageNumber);
      const links = data.links.filter(l => l.page_number === pageNumber);

      barRows.innerHTML = bars.map(b => `
        <tr>
          <td>${{b.page_number}}</td>
          <td>${{b.structure_label || b.structure_ref || ""}}</td>
          <td>${{b.bar_mark || ""}}</td>
          <td>${{b.bar_size || ""}}</td>
          <td>${{b.quantity || ""}}</td>
          <td>${{b.length || ""}}</td>
          <td>${{b.cut_length || ""}}</td>
          <td>${{b.bend_chart_type || b.bend_type || ""}}</td>
          <td class="tiny">${{formatReview(!!b.needs_review, b.needs_review_reason || "")}}</td>
        </tr>
      `).join("") || '<tr><td colspan="9" class="muted">No bar rows on this page.</td></tr>';

      structureRows.innerHTML = structs.map(s => `
        <tr>
          <td>${{s.page_number}}</td>
          <td>${{s.element_type || ""}}</td>
          <td>${{s.element_label || ""}}</td>
          <td>${{s.location_ref || ""}}</td>
          <td>${{(s.confidence || 0).toFixed(2)}}</td>
        </tr>
      `).join("") || '<tr><td colspan="5" class="muted">No structures on this page.</td></tr>';

      linkRows.innerHTML = links.map(l => `
        <tr>
          <td>${{l.page_number}}</td>
          <td>${{l.detail_kind || ""}}</td>
          <td>${{l.detail_ref || ""}}</td>
          <td>${{l.detail_sheet || ""}}</td>
          <td>${{(l.confidence || 0).toFixed(2)}}</td>
        </tr>
      `).join("") || '<tr><td colspan="5" class="muted">No detail links on this page.</td></tr>';

      summaryLine.textContent = `Page ${{pageNumber}} | Bars: ${{bars.length}} | Structures: ${{structs.length}} | Links: ${{links.length}}`;
    }}

    function renderOverlays(pageNumber) {{
      overlayRoot.innerHTML = "";
      const items = [];
      if (showStructure.checked) {{
        data.structures.filter(s => s.page_number === pageNumber).forEach(s => items.push({{kind: "structure", bbox: s.bbox, label: s.element_label || s.element_type || "structure"}}));
      }}
      if (showLink.checked) {{
        data.links.filter(l => l.page_number === pageNumber).forEach(l => items.push({{kind: "link", bbox: l.bbox, label: l.detail_ref || l.detail_kind || "detail"}}));
      }}
      if (showBar.checked) {{
        data.bars.filter(b => b.page_number === pageNumber).forEach(b => items.push({{kind: "bar", bbox: b.bbox, label: b.bar_mark || "bar"}}));
      }}

      const render = () => {{
        const displayedW = planImage.clientWidth || planImage.naturalWidth;
        const displayedH = planImage.clientHeight || planImage.naturalHeight;
        const scaleX = displayedW / Math.max(1, planImage.naturalWidth);
        const scaleY = displayedH / Math.max(1, planImage.naturalHeight);
        let count = 0;
        items.forEach(item => {{
          if (!item.bbox || item.bbox.length !== 4) return;
          count += 1;
          const [x, y, w, h] = item.bbox;
          const div = document.createElement("div");
          div.className = `overlay ${{kindClass(item.kind)}}`;
          div.style.left = `${{x * scaleX}}px`;
          div.style.top = `${{y * scaleY}}px`;
          div.style.width = `${{Math.max(4, w * scaleX)}}px`;
          div.style.height = `${{Math.max(4, h * scaleY)}}px`;
          div.title = `${{item.kind}} | ${{item.label}}`;
          overlayRoot.appendChild(div);
        }});
        overlayHint.textContent = count ? `${{count}} overlay box(es) shown.` : "No bounding boxes available for selected overlays on this page.";
      }};

      if (planImage.complete) {{
        render();
      }} else {{
        planImage.onload = render;
      }}
    }}

    function renderPage() {{
      const p = parseInt(pageFilter.value || "0", 10);
      if (!p) return;
      planImage.src = pageImagePath(p) || "";
      renderTables(p);
      renderOverlays(p);
    }}

    pageFilter.addEventListener("change", renderPage);
    showStructure.addEventListener("change", renderPage);
    showLink.addEventListener("change", renderPage);
    showBar.addEventListener("change", renderPage);
    renderPage();
  </script>
</body>
</html>
"""

    # Always write report file so users have one canonical artifact to open.
    with open(out_dir / "interactive_report.html", "w", encoding="utf-8") as f:
        f.write(html_text)


# =============================================================================
# Sections A–E: Estimator/Detailer Structured Report
# =============================================================================

def export_sections_report(
    records: List[StructureRecord],
    detail_links: List[DetailLink],
    bar_records: List[BarRecord],
    out_dir: Path,
) -> None:
    """
    Generate the Sections A–E structured HTML report matching the estimator/
    detailer workflow:

      A. Candidate reinforced concrete / rebar items found
      B. Confirmed rebar-bearing items selected for takeoff
      C. Barlist for each confirmed item (full detailer barlist table)
      D. Traceability (plan view → detail ref → section → rebar → barlist)
      E. Missing info / uncertainty / assumptions

    This is the human-facing summary of what the pipeline found and why.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    # ── Helpers ───────────────────────────────────────────────────────────────
    def _h(text: str) -> str:
        """HTML-escape."""
        return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def _td(val) -> str:
        v = str(val) if val is not None else "—"
        return f"<td>{_h(v)}</td>"

    # ── Section A: Candidate items (all structures found by Step 1) ──────────
    sec_a_rows = ""
    for r in sorted(records, key=lambda x: (x.page_number, x.element_type or "")):
        conf_pct = f"{r.confidence*100:.0f}%"
        review_flag = "⚠️" if r.needs_review else "✅"
        sec_a_rows += (
            f"<tr>"
            f"{_td(r.page_number)}{_td(r.element_type)}{_td(r.element_label)}"
            f"{_td(r.location_ref)}{_td(r.evidence_text)}"
            f"{_td(conf_pct)}{_td(review_flag)}{_td(r.needs_review_reason)}"
            f"</tr>\n"
        )

    # ── Section B: Confirmed items (structures that have bars) ───────────────
    confirmed_keys: set = set()
    for b in bar_records:
        if b.structure_key:
            confirmed_keys.add(b.structure_key)

    # Group bar records by structure
    struct_to_bars: dict = {}
    for b in bar_records:
        k = b.structure_key or f"page_{b.page_number}"
        struct_to_bars.setdefault(k, []).append(b)

    sec_b_rows = ""
    for r in sorted(records, key=lambda x: (x.page_number, x.element_type or "")):
        sk = r.region_id or f"page_{r.page_number}"
        if not any(b.structure_key == sk or b.page_number == r.page_number for b in bar_records):
            continue
        bar_count = len(struct_to_bars.get(sk, []))
        links_for = [l for l in detail_links if l.page_number == r.page_number]
        refs = "; ".join(sorted({l.detail_ref for l in links_for})) or "—"
        sec_b_rows += (
            f"<tr>"
            f"{_td(r.page_number)}{_td(r.element_type)}{_td(r.element_label)}"
            f"{_td(r.location_ref)}{_td(refs)}{_td(bar_count)}"
            f"</tr>\n"
        )

    # ── Section C: Full barlist table ────────────────────────────────────────
    sec_c_rows = ""
    for b in sorted(bar_records, key=lambda x: (x.page_number, x.structure_label or "", x.bar_mark)):
        review_flag = "⚠️" if b.needs_review else "✅"
        sec_c_rows += (
            f"<tr>"
            f"{_td(b.bar_mark)}{_td(b.bar_size)}{_td(b.bend_chart_type)}"
            f"{_td(b.dim_a)}{_td(b.dim_b)}{_td(b.dim_g)}"
            f"{_td(b.spacing)}{_td(b.quantity)}"
            f"{_td(b.estimated_cut_length or b.cut_length_raw)}"
            f"{_td(b.fabricator_cut_length or b.cut_length_final)}"
            f"{_td(b.jip_deduction)}"
            f"{_td(b.location)}{_td(b.structure_label)}"
            f"{_td(b.governing_detail_ref or b.structure_ref)}"
            f"{_td(review_flag)}{_td(b.needs_review_reason)}"
            f"</tr>\n"
        )

    # ── Section D: Traceability ───────────────────────────────────────────────
    sec_d_rows = ""
    for b in sorted(bar_records, key=lambda x: (x.page_number, x.bar_mark)):
        if not (b.plan_view_ref or b.governing_detail_ref or b.section_ref or b.source_details):
            continue
        sec_d_rows += (
            f"<tr>"
            f"{_td(b.page_number)}{_td(b.structure_label)}{_td(b.bar_mark)}"
            f"{_td(b.plan_view_ref)}{_td(b.governing_detail_ref)}"
            f"{_td(b.section_ref)}{_td(b.source_details)}"
            f"</tr>\n"
        )
    if not sec_d_rows:
        sec_d_rows = '<tr><td colspan="7" style="color:#888;font-style:italic;">No cross-page traceability data yet — run a multi-sheet plan set to populate this section.</td></tr>'

    # ── Section E: Missing info / uncertainty ────────────────────────────────
    sec_e_rows = ""
    needs_review_bars = [b for b in bar_records if b.needs_review]
    for b in sorted(needs_review_bars, key=lambda x: (x.page_number, x.bar_mark)):
        sec_e_rows += (
            f"<tr>"
            f"{_td(b.page_number)}{_td(b.structure_label)}{_td(b.bar_mark)}"
            f"{_td(b.bar_size)}{_td(b.needs_review_reason)}"
            f"</tr>\n"
        )
    if not sec_e_rows:
        sec_e_rows = '<tr><td colspan="5" style="color:#0a0;font-style:italic;">✅ No unresolved bars — all bars have complete data.</td></tr>'

    # ── HTML template ─────────────────────────────────────────────────────────
    css = """
    body { font-family: Arial, sans-serif; margin: 0; padding: 20px; background: #f5f5f5; color: #222; }
    h1 { background: #1a3a6b; color: #fff; padding: 16px 24px; border-radius: 6px; margin-bottom: 24px; }
    h2 { background: #2d5fa8; color: #fff; padding: 10px 18px; border-radius: 4px; margin-top: 36px; }
    h2 span.badge { background: #fff; color: #2d5fa8; border-radius: 12px; padding: 2px 10px;
                    font-size: 0.85em; margin-left: 12px; }
    table { width: 100%; border-collapse: collapse; background: #fff;
            box-shadow: 0 1px 4px rgba(0,0,0,.1); border-radius: 4px; overflow: hidden; margin-bottom: 12px; }
    th { background: #1a3a6b; color: #fff; text-align: left; padding: 8px 10px; font-size: 0.85em; }
    td { padding: 6px 10px; font-size: 0.82em; border-bottom: 1px solid #e8e8e8; vertical-align: top; }
    tr:hover td { background: #eef3fb; }
    .note { background: #fffbe6; border-left: 4px solid #f0a500; padding: 10px 16px;
            border-radius: 4px; margin: 12px 0; font-size: 0.88em; }
    .ok { color: #0a0; } .warn { color: #b80; } .err { color: #c00; }
    """

    total_bars = len(bar_records)
    total_structures = len(records)
    needs_review_count = len(needs_review_bars)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <title>Rebar Estimator — Sections A–E Report</title>
  <style>{css}</style>
</head>
<body>
<h1>🔩 Rebar Estimator Report — Sections A–E
  <span style="font-size:0.7em;font-weight:normal;opacity:0.85;">
    {total_structures} structures &nbsp;|&nbsp; {total_bars} bars &nbsp;|&nbsp;
    <span class="{'err' if needs_review_count else 'ok'}">{needs_review_count} needing review</span>
  </span>
</h1>

<!-- ============================================================ -->
<!-- SECTION A: CANDIDATE ITEMS                                  -->
<!-- ============================================================ -->
<h2>A. Candidate Reinforced Concrete Items Found
  <span class="badge">{total_structures} items</span>
</h2>
<div class="note">
  Every structure the pipeline detected that <em>may</em> contain reinforcing steel.
  Confidence &lt; 70% or unknown element types are flagged for review.
  This is Step 1 output — identification before bar takeoff.
</div>
<table>
  <thead><tr>
    <th>Page</th><th>Element Type</th><th>Label</th><th>Location Ref</th>
    <th>Evidence</th><th>Confidence</th><th>Status</th><th>Review Reason</th>
  </tr></thead>
  <tbody>{sec_a_rows or '<tr><td colspan="8" style="color:#888">No structures detected.</td></tr>'}</tbody>
</table>

<!-- ============================================================ -->
<!-- SECTION B: CONFIRMED ITEMS SELECTED FOR TAKEOFF            -->
<!-- ============================================================ -->
<h2>B. Confirmed Rebar-Bearing Items Selected for Takeoff
  <span class="badge">{len(struct_to_bars)} items</span>
</h2>
<div class="note">
  Structures that produced at least one bar in the barlist.
  Detail references shown are Milestone 2 callout links found near each structure.
</div>
<table>
  <thead><tr>
    <th>Page</th><th>Element Type</th><th>Label</th>
    <th>Location Ref</th><th>Detail Refs Found</th><th>Bars Generated</th>
  </tr></thead>
  <tbody>{sec_b_rows or '<tr><td colspan="6" style="color:#888">No confirmed items — no bars were generated.</td></tr>'}</tbody>
</table>

<!-- ============================================================ -->
<!-- SECTION C: BARLIST                                          -->
<!-- ============================================================ -->
<h2>C. Barlist — All Bar Marks
  <span class="badge">{total_bars} bars</span>
</h2>
<div class="note">
  Full fabricator barlist. <strong>Bend Type 2</strong> covers both U-bars (A+B+G) and right-angle bars (A+B, no G).
  <br><strong>Estimated Cut Length</strong> = geometric sum of legs before JIP deduction.
  <strong>Fabricator Cut Length</strong> = after JIP bend deduction (what the shop cuts).
</div>
<table>
  <thead><tr>
    <th>Bar Mark</th><th>Size</th><th>Bend Type</th>
    <th>A</th><th>B</th><th>G</th>
    <th>Spacing</th><th>Qty</th>
    <th>Est. Cut Length</th><th>Fab. Cut Length</th><th>JIP Deduction</th>
    <th>Location</th><th>Structure</th><th>Governing Detail</th>
    <th>Status</th><th>Review Reason</th>
  </tr></thead>
  <tbody>{sec_c_rows or '<tr><td colspan="16" style="color:#888">No bars generated.</td></tr>'}</tbody>
</table>

<!-- ============================================================ -->
<!-- SECTION D: TRACEABILITY                                     -->
<!-- ============================================================ -->
<h2>D. Traceability — Plan View → Detail → Section → Barlist</h2>
<div class="note">
  Shows how each bar was traced from its plan view location through the governing
  detail callout to the rebar interpretation. Populated when cross-page detail
  references are resolved.
</div>
<table>
  <thead><tr>
    <th>Page</th><th>Structure</th><th>Bar Mark</th>
    <th>Plan View Ref</th><th>Governing Detail</th>
    <th>Section Ref</th><th>Source Details</th>
  </tr></thead>
  <tbody>{sec_d_rows}</tbody>
</table>

<!-- ============================================================ -->
<!-- SECTION E: MISSING INFO / UNCERTAINTY                       -->
<!-- ============================================================ -->
<h2>E. Missing Info / Uncertainty / Assumptions
  <span class="badge">{needs_review_count} items</span>
</h2>
<div class="note">
  Bars flagged for estimator review: ambiguous dimensions, inferred spacing,
  missing cut lengths, unknown bend types, or other assumptions made during takeoff.
</div>
<table>
  <thead><tr>
    <th>Page</th><th>Structure</th><th>Bar Mark</th><th>Bar Size</th><th>Review Reason(s)</th>
  </tr></thead>
  <tbody>{sec_e_rows}</tbody>
</table>

</body>
</html>
"""

    out_path = out_dir / "sections_report.html"
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    import logging as _log
    _log.getLogger(__name__).info("Sections A–E report written to %s", out_path)
