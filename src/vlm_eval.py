"""
VLM-boundary evaluator — measurement point A.

Measures what the Vision model actually extracted, BEFORE
generate_full_barlist() and the deterministic pipeline touch it, and (where
row identity permits) compares that against the final barlist.csv.

    PDF/image
      -> Vision LLM
      -> [A] raw extraction          <- scored here
      -> deterministic post-processing
      -> [B] final barlist.csv       <- attributed against here

Runs entirely from saved debug artifacts. Makes ZERO API calls.

Three properties this module is built around
--------------------------------------------
1. RAW EVIDENCE IS IMMUTABLE. Saved artifacts are only ever read. Every
   prediction carries both its raw value and the separate normalized value
   used for comparison, so evaluation-time normalization can never quietly
   make the model look better than it was.

2. ROW CORRESPONDENCE BEFORE FIELD SCORING. Fields are never scored
   independently across the whole page. Without one-to-one matching, gold
   rows (#5 x 22) and (#5 x 44) against predictions (#5 x 44) and (#5 x 17)
   would let a field-level scorer take the size from one row and the quantity
   from another and report a match that does not exist.

3. UNVERIFIED LABELS ARE NEVER "GOLD". The baseline20 CSVs are transcriptions
   of a detailer's barlist that have not been signed off. They are scored only
   into the DRAFT artifacts. If no verified rows exist the gold report says so
   explicitly and scores nothing.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

EVAL_VERSION = "vlm_eval_v1"

REVIEW_STATUS_VERIFIED = "verified"


# ─────────────────────────────────────────────────────────────────────────────
# 1. The raw-VLM boundary
# ─────────────────────────────────────────────────────────────────────────────
# Traced from bar_takeoff.extract_bar_takeoff(). These are every VLM call whose
# output feeds `extracted_data`, the dict handed to generate_full_barlist():
#
#   bar_takeoff_page_N          whole-page Pass 2          -> structures[]
#   bar_takeoff_crop_pN_sM      per-structure crop mode    -> structures[]
#   bar_takeoff_remediation_pN  recall-gate remediation    -> structures[]
#   legend_rows_page_N          legend-row recovery        -> legend_rows[]
#   legend_rows_crop_*          focused legend crop        -> legend_rows[]
#   schedule_crop_page_N        scanned-schedule fallback  -> schedule_rows[]
#
# DELIBERATELY EXCLUDED, and why:
#   page_map_page_N   Pass 1. Describes page layout and structure bboxes; emits
#                     no bar callouts. It STEERS extraction but is not itself
#                     extraction, so scoring it here would measure the wrong thing.
#   region:* / page:N Step-1 StructureRecord discovery (prompts.REGION_/
#                     WHOLE_PAGE_EXTRACTION_PROMPT). Explicitly forbidden from
#                     emitting bar data by its own prompt.
#
# NOTE ON COMBINATION (not modified by this module): per-structure-crop mode and
# whole-page extraction are alternatives — extract_bar_takeoff tries crops first
# and only falls back to whole-page. But pipeline.run()'s quality gate may run a
# SECOND whole-page takeoff and pick a winner by score. Both sets of artifacts
# then exist on disk while only one reached the barlist. See
# `lane_overlap_warning` in the per-case report.

LANE_WHOLE_PAGE = "whole_page"
LANE_STRUCTURE_CROP = "structure_crop"
LANE_REMEDIATION = "remediation"
LANE_LEGEND = "legend"
LANE_LEGEND_CROP = "legend_crop"
LANE_SCHEDULE = "schedule"

_LANE_PATTERNS: Sequence[Tuple[str, "re.Pattern[str]"]] = (
    (LANE_STRUCTURE_CROP, re.compile(r"^bar_takeoff_crop_p(\d+)_s\d+$")),
    (LANE_REMEDIATION, re.compile(r"^bar_takeoff_remediation_p(\d+)$")),
    (LANE_WHOLE_PAGE, re.compile(r"^bar_takeoff_page_(\d+)$")),
    (LANE_LEGEND_CROP, re.compile(r"^legend_rows_crop_.*_page_(\d+)_\d+$")),
    (LANE_LEGEND, re.compile(r"^legend_rows_page_(\d+)$")),
    (LANE_SCHEDULE, re.compile(r"^schedule_crop_page_(\d+)$")),
)

# Lanes whose payload is structures[] -> rebar_callouts[] vs a flat row list.
_FLAT_ROW_KEY = {LANE_LEGEND: "legend_rows", LANE_LEGEND_CROP: "legend_rows",
                 LANE_SCHEDULE: "schedule_rows"}


def classify_call(context: str) -> Optional[Tuple[str, int]]:
    """(lane, page) for a boundary call, or None if the call is not part of it."""
    for lane, pat in _LANE_PATTERNS:
        m = pat.match(context)
        if m:
            return lane, int(m.group(1))
    return None


# ─────────────────────────────────────────────────────────────────────────────
# 2. Evaluation-only normalization
# ─────────────────────────────────────────────────────────────────────────────
# Applied IDENTICALLY to gold and prediction, and never written back to the
# artifacts. Each rule is deliberately conservative: where a rule could either
# credit or penalise the model, it penalises.

def norm_size(raw: Any) -> Optional[str]:
    """
    "#5" / "5" / "F#5" / " f#5 " -> "#5"; anything else -> None.

    The F prefix (epoxy/fabricated) is folded because regression's own
    _normalize_bar_size_token already does exactly this, and the gold
    transcription did too — so the rule is symmetric, not a favour.
    Sizes outside the real ASTM set normalize to None rather than passing
    through, so a nonsense size can never accidentally equal a gold value.
    """
    t = str(raw or "").strip().upper().replace(" ", "")
    if not t:
        return None
    if t.startswith("F#"):
        t = "#" + t[2:]
    elif t.startswith("F") and t[1:].isdigit():
        t = "#" + t[1:]
    elif t.isdigit():
        t = "#" + t
    if not re.fullmatch(r"#\d{1,2}", t):
        return None
    return t if t[1:] in {str(n) for n in (3, 4, 5, 6, 7, 8, 9, 10, 11, 14, 18)} else None


def norm_qty(raw: Any) -> Optional[int]:
    """
    Exact non-negative integers only.

    A float is accepted ONLY when it is integral (14.0 -> 14). 13.7 becomes
    None rather than 14: rounding a wrong number into a right one is precisely
    the flattery this module must not commit.
    """
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    if isinstance(raw, float):
        return int(raw) if raw.is_integer() and raw >= 0 else None
    t = str(raw).strip()
    if not t:
        return None
    if re.fullmatch(r"\d+", t):
        return int(t)
    if re.fullmatch(r"\d+\.0+", t):
        return int(float(t))
    return None


def norm_mark(raw: Any) -> Tuple[Optional[str], bool]:
    """
    (normalized_mark, multi_flag).

    A VLM callout carries bar_marks as a LIST while a gold row has one mark.
    Exactly one mark normalizes; zero gives None; MORE THAN ONE gives
    (None, True) — deliberately NOT "does gold's mark appear in the list".
    Crediting a row that claims three marks because one of them is right would
    inflate mark accuracy. The multi flag is counted and reported instead.

    "AUTO" is a pipeline placeholder, not a real mark, and normalizes to None
    (regression's scorer excludes it too).
    """
    if isinstance(raw, (list, tuple)):
        vals = [str(v).strip().upper() for v in raw if str(v or "").strip()]
        vals = [v for v in vals if v not in {"AUTO", "NAN", "NONE"}]
        if not vals:
            return None, False
        if len(set(vals)) > 1:
            return None, True
        return vals[0], False
    t = str(raw or "").strip().upper()
    if t in {"", "AUTO", "NAN", "NONE"}:
        return None, False
    return t, False


# ─────────────────────────────────────────────────────────────────────────────
# 3. Records
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class Prediction:
    """One raw VLM callout. raw_* is the artifact verbatim; norm_* is eval-only."""
    case: str
    page: int
    lane: str
    call_slug: str
    artifact_path: str
    structure: str = ""
    raw_size: Any = None
    raw_quantity: Any = None
    raw_marks: Any = None
    raw_spacing: Any = None
    raw_evidence: str = ""
    norm_size: Optional[str] = None
    norm_quantity: Optional[int] = None
    norm_mark: Optional[str] = None
    multi_mark: bool = False

    @classmethod
    def build(cls, **kw) -> "Prediction":
        p = cls(**kw)
        p.norm_size = norm_size(p.raw_size)
        p.norm_quantity = norm_qty(p.raw_quantity)
        p.norm_mark, p.multi_mark = norm_mark(p.raw_marks)
        return p


@dataclass
class Expected:
    """One gold row, carrying its verification state."""
    case: str
    row_index: int
    raw_size: str = ""
    raw_quantity: str = ""
    raw_mark: str = ""
    review_status: str = ""
    ambiguity: str = ""
    source_line: str = ""
    norm_size: Optional[str] = None
    norm_quantity: Optional[int] = None
    norm_mark: Optional[str] = None

    @classmethod
    def build(cls, **kw) -> "Expected":
        e = cls(**kw)
        e.norm_size = norm_size(e.raw_size)
        e.norm_quantity = norm_qty(e.raw_quantity)
        e.norm_mark, _ = norm_mark(e.raw_mark)
        return e

    @property
    def verified(self) -> bool:
        return self.review_status.strip().lower() == REVIEW_STATUS_VERIFIED


# ─────────────────────────────────────────────────────────────────────────────
# 4. Loading (read-only)
# ─────────────────────────────────────────────────────────────────────────────

class MissingArtifact(RuntimeError):
    """Required debug artifact absent — never triggers re-extraction."""


def _iter_callouts(payload: Dict[str, Any], lane: str) -> Iterable[Tuple[str, Dict[str, Any]]]:
    """(structure_name, callout) pairs for either payload shape."""
    flat_key = _FLAT_ROW_KEY.get(lane)
    if flat_key:
        for row in (payload.get(flat_key) or []):
            if isinstance(row, dict):
                yield str(row.get("structure_label_hint") or ""), row
        return
    for s in (payload.get("structures") or []):
        if not isinstance(s, dict):
            continue
        name = str(s.get("structure_label") or s.get("structure_ref") or "")
        for c in (s.get("rebar_callouts") or []):
            if isinstance(c, dict):
                yield name, c


def collect_predictions(case_dir: Path, case: str) -> Tuple[List[Prediction], Dict[str, Any]]:
    """
    Read every boundary call under <case_dir>/debug/calls.

    Returns (predictions, stats). Malformed and empty responses are counted
    separately and never collapsed into "no bars found" — a page whose call
    returned unparseable JSON is a different failure from a page with no bars.
    """
    calls_dir = case_dir / "debug" / "calls"
    stats: Dict[str, Any] = {
        "boundary_calls": 0, "malformed_calls": 0, "empty_calls": 0,
        "missing_response_artifact": 0, "lanes": {}, "pages": set(),
    }
    preds: List[Prediction] = []
    if not calls_dir.is_dir():
        raise MissingArtifact(f"{case}: no debug/calls directory at {calls_dir}")

    for call in sorted(calls_dir.iterdir()):
        if not call.is_dir():
            continue
        req = call / "request.json"
        context = ""
        if req.is_file():
            try:
                context = str(json.loads(req.read_text()).get("context") or "")
            except Exception:
                context = ""
        if not context:
            # Fall back to the slug, which embeds the context by construction.
            context = re.sub(r"^\d{8}_\d{6}_\d{4}_", "", call.name)
        cls = classify_call(context.replace(":", "_"))
        if cls is None:
            continue
        lane, page = cls
        stats["boundary_calls"] += 1
        stats["lanes"][lane] = stats["lanes"].get(lane, 0) + 1
        stats["pages"].add(page)

        parsed = call / "response_parsed.json"
        if not parsed.is_file():
            raw = call / "response_raw.txt"
            if raw.is_file():
                stats["malformed_calls"] += 1
                logger.info("%s: %s produced unparseable JSON (no response_parsed.json)", case, call.name)
            else:
                stats["missing_response_artifact"] += 1
                logger.warning("%s: %s has neither parsed nor raw response", case, call.name)
            continue
        try:
            payload = json.loads(parsed.read_text())
        except Exception:
            stats["malformed_calls"] += 1
            continue
        if not isinstance(payload, dict):
            stats["malformed_calls"] += 1
            continue

        found = 0
        for struct, c in _iter_callouts(payload, lane):
            preds.append(Prediction.build(
                case=case, page=page, lane=lane, call_slug=call.name,
                artifact_path=str(parsed), structure=struct,
                raw_size=c.get("bar_size"), raw_quantity=c.get("quantity"),
                raw_marks=c.get("bar_marks"), raw_spacing=c.get("spacing"),
                raw_evidence=str(c.get("evidence_text") or ""),
            ))
            found += 1
        if found == 0:
            stats["empty_calls"] += 1

    stats["pages"] = sorted(stats["pages"])
    stats["lane_overlap_warning"] = bool(
        stats["lanes"].get(LANE_WHOLE_PAGE) and stats["lanes"].get(LANE_STRUCTURE_CROP)
    )
    return preds, stats


def load_expected(path: Path, case: str) -> List[Expected]:
    if not path.is_file():
        raise MissingArtifact(f"{case}: label file missing at {path}")
    with open(path, newline="", encoding="utf-8") as f:
        lines = [ln for ln in f if not ln.startswith("#")]
    out: List[Expected] = []
    for i, r in enumerate(csv.DictReader(lines)):
        out.append(Expected.build(
            case=case, row_index=i,
            raw_size=(r.get("BarSize") or "").strip(),
            raw_quantity=(r.get("Quantity") or "").strip(),
            raw_mark=(r.get("BarMark") or "").strip(),
            review_status=(r.get("review_status") or "").strip(),
            ambiguity=(r.get("ambiguity") or "").strip(),
            source_line=(r.get("SourceLine") or "").strip(),
        ))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 5. Row matching
# ─────────────────────────────────────────────────────────────────────────────
# Field scoring happens ONLY on established row correspondence.
#
# Cost function (lower is better). Every term is a mismatch penalty, so the
# optimal assignment is the one explaining the most fields:
#
#   mark   both present and equal      0
#          both present and different  4     (strong disagreement)
#          either side absent          1.5   (uninformative, mildly discourage)
#          predicted claims >1 mark    2     (cannot be one gold row's mark)
#   size   equal 0, different 3
#   qty    equal 0, different 3
#   tiebreak  + min(|dq|,10)/100 so 44-vs-45 is preferred over 44-vs-4 when
#             all else ties. Too small to reorder any real decision; it only
#             makes the assignment deterministic instead of arbitrary.
#
# MATCHABILITY GATE: a pair is only eligible if it agrees on at least one of
# {mark, size, quantity}. Without it the optimal assignment would pair every
# leftover gold row with any leftover prediction, manufacturing "matches" that
# share nothing and hiding genuine missing/extra rows.

COST_MARK_DIFFER = 4.0
COST_MARK_ABSENT = 1.5
COST_MARK_MULTI = 2.0
COST_SIZE_DIFFER = 3.0
COST_QTY_DIFFER = 3.0

STATUS_MATCHED = "matched"
STATUS_MISSING = "missing_prediction"
STATUS_AMBIGUOUS = "ambiguous_match"
STATUS_EXTRA = "extra_prediction"


def pair_cost(e: Expected, p: Prediction) -> Optional[float]:
    """Cost of pairing, or None when the pair is not eligible to match."""
    agrees = (
        (e.norm_mark is not None and e.norm_mark == p.norm_mark)
        or (e.norm_size is not None and e.norm_size == p.norm_size)
        or (e.norm_quantity is not None and e.norm_quantity == p.norm_quantity)
    )
    if not agrees:
        return None

    if p.multi_mark:
        c = COST_MARK_MULTI
    elif e.norm_mark is None or p.norm_mark is None:
        c = COST_MARK_ABSENT
    elif e.norm_mark == p.norm_mark:
        c = 0.0
    else:
        c = COST_MARK_DIFFER

    c += 0.0 if (e.norm_size is not None and e.norm_size == p.norm_size) else COST_SIZE_DIFFER
    if e.norm_quantity is not None and e.norm_quantity == p.norm_quantity:
        pass
    else:
        c += COST_QTY_DIFFER
        if e.norm_quantity is not None and p.norm_quantity is not None:
            c += min(abs(e.norm_quantity - p.norm_quantity), 10) / 100.0
    return c


def _hungarian(cost: List[List[float]]) -> List[int]:
    """
    Optimal one-to-one assignment (Jonker-Volgenant style augmenting path,
    O(n^2 m)). Pure Python: scipy is not a dependency of this repo and the
    matrices here are tiny (tens of rows).

    Returns assignment[i] = column for row i, or -1. Rows are padded so the
    matrix is square; INF entries mark ineligible pairs.
    """
    n = len(cost)
    if n == 0:
        return []
    m = len(cost[0])
    if m == 0:
        return [-1] * n
    INF = float("inf")
    size = max(n, m)
    a = [[cost[i][j] if i < n and j < m else 0.0 for j in range(size)] for i in range(size)]

    u = [0.0] * (size + 1)
    v = [0.0] * (size + 1)
    p = [0] * (size + 1)
    way = [0] * (size + 1)

    for i in range(1, size + 1):
        p[0] = i
        j0 = 0
        minv = [INF] * (size + 1)
        used = [False] * (size + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], INF, 0
            for j in range(1, size + 1):
                if used[j]:
                    continue
                cur = a[i0 - 1][j - 1] - u[i0] - v[j]
                if cur < minv[j]:
                    minv[j], way[j] = cur, j0
                if minv[j] < delta:
                    delta, j1 = minv[j], j
            if delta == INF:
                break
            for j in range(size + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while j0:
            j1 = way[j0]
            p[j0], j0 = p[j1], j1

    assign = [-1] * n
    for j in range(1, size + 1):
        i = p[j] - 1
        if 0 <= i < n and j - 1 < m:
            assign[i] = j - 1
    return assign


@dataclass
class MatchResult:
    expected: Optional[Expected]
    prediction: Optional[Prediction]
    status: str
    cost: Optional[float] = None
    ambiguity_note: str = ""


def match_rows(expected: List[Expected], preds: List[Prediction]) -> List[MatchResult]:
    """
    One-to-one correspondence between gold rows and raw VLM callouts.

    Every expected row ends matched / missing_prediction / ambiguous_match;
    every unmatched prediction ends extra_prediction.
    """
    BIG = 1e6
    raw = [[pair_cost(e, p) for p in preds] for e in expected]
    cost = [[(BIG if c is None else c) for c in row] for row in raw]

    assign = _hungarian(cost) if expected and preds else [-1] * len(expected)

    results: List[MatchResult] = []
    used: set = set()
    for i, e in enumerate(expected):
        j = assign[i] if i < len(assign) else -1
        if j < 0 or raw[i][j] is None:
            results.append(MatchResult(e, None, STATUS_MISSING))
            continue
        used.add(j)
        # Ambiguity: another eligible prediction ties on cost AND differs in
        # its compared values, so the pairing choice is a real coin-flip.
        chosen = preds[j]
        chosen_cost = raw[i][j]
        assert chosen_cost is not None  # guarded above
        ties = [
            k for k, c in enumerate(raw[i])
            if k != j and c is not None and abs(c - chosen_cost) < 1e-9
            and (preds[k].norm_size, preds[k].norm_quantity, preds[k].norm_mark)
                != (chosen.norm_size, chosen.norm_quantity, chosen.norm_mark)
        ]
        if ties:
            note = "tied with: " + ", ".join(
                f"{preds[k].norm_quantity} {preds[k].norm_size} mk={preds[k].norm_mark}" for k in ties[:3]
            )
            results.append(MatchResult(e, chosen, STATUS_AMBIGUOUS, chosen_cost, note))
        else:
            results.append(MatchResult(e, chosen, STATUS_MATCHED, chosen_cost))

    for j, p in enumerate(preds):
        if j not in used:
            results.append(MatchResult(None, p, STATUS_EXTRA))
    return results


# ─────────────────────────────────────────────────────────────────────────────
# 6. Scoring
# ─────────────────────────────────────────────────────────────────────────────
# Spacing is NOT scored. The baseline20 gold CSVs have no Spacing column — the
# detailer's barlist prints spacing inside free-text descriptions ("@12oc"), and
# parsing that into a gold field would be inferring gold rather than
# transcribing it. Reported as a limitation instead.

SCORED_FIELDS = ("BarSize", "Quantity", "BarMark")
_FIELD_ATTR = {"BarSize": "norm_size", "Quantity": "norm_quantity", "BarMark": "norm_mark"}


def _prf(tp: int, fp: int, fn: int) -> Dict[str, float]:
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    f = (2 * p * r / (p + r)) if (p + r) else 0.0
    return {"precision": round(p, 4), "recall": round(r, 4), "f1": round(f, 4)}


def score(results: List[MatchResult]) -> Dict[str, Any]:
    """
    Field and row metrics over one set of match results.

    A field counts as a true positive only on a MATCHED row (not ambiguous)
    where both sides normalized to a non-None value and those values are equal.
    An ambiguous match is never credited: the pairing itself is unreliable, so
    any field agreement inside it is unearned.
    """
    matched = [r for r in results if r.status == STATUS_MATCHED]
    ambiguous = [r for r in results if r.status == STATUS_AMBIGUOUS]
    missing = [r for r in results if r.status == STATUS_MISSING]
    extra = [r for r in results if r.status == STATUS_EXTRA]

    n_expected = sum(1 for r in results if r.expected is not None)
    n_predicted = sum(1 for r in results if r.prediction is not None)

    fields: Dict[str, Any] = {}
    for fname in SCORED_FIELDS:
        attr = _FIELD_ATTR[fname]
        tp = incorrect = miss = 0
        for r in matched:
            ev, pv = getattr(r.expected, attr), getattr(r.prediction, attr)
            if ev is None:
                continue  # gold does not state this field; nothing to score
            if pv is None:
                miss += 1
            elif ev == pv:
                tp += 1
            else:
                incorrect += 1
        # Rows the model never produced, and ambiguous pairings, are recall
        # failures for every field gold actually states.
        for r in missing + ambiguous:
            if getattr(r.expected, attr) is not None:
                miss += 1
        extra_with_value = sum(1 for r in extra if getattr(r.prediction, attr) is not None)
        fp = incorrect + extra_with_value
        fn = miss + incorrect
        denom = tp + incorrect + miss
        # A field the gold never states is NOT a failure. swbd2a's barlist
        # prints no marks at all; reporting BarMark F1 = 0.0 there would read as
        # "the model got every mark wrong" and would drag the macro average
        # down with a case that had nothing to get wrong. Unscored fields are
        # null and are excluded from the macro mean.
        m = _prf(tp, fp, fn) if denom else {"precision": None, "recall": None, "f1": None}
        fields[fname] = {
            "exact": tp, "incorrect": incorrect, "missing": miss,
            "extra": extra_with_value,
            **m,
            "accuracy_on_matched": round(tp / (tp + incorrect), 4) if (tp + incorrect) else None,
            "scored_gold_values": denom,
            "scored": bool(denom),
        }

    complete = 0
    for r in matched:
        vals = [(getattr(r.expected, a), getattr(r.prediction, a)) for a in _FIELD_ATTR.values()]
        stated = [(e, p) for e, p in vals if e is not None]
        if stated and all(e == p for e, p in stated):
            complete += 1

    row = _prf(len(matched), len(extra) + len(ambiguous), len(missing) + len(ambiguous))
    return {
        "expected_rows": n_expected,
        "predicted_rows": n_predicted,
        "matched_rows": len(matched),
        "missing_rows": len(missing),
        "extra_rows": len(extra),
        "ambiguous_rows": len(ambiguous),
        "multi_mark_predictions": sum(1 for r in results if r.prediction is not None and r.prediction.multi_mark),
        "row_precision": row["precision"],
        "row_recall": row["recall"],
        "row_f1": row["f1"],
        "complete_row_exact_matches": complete,
        "complete_row_exact_match_rate": round(complete / n_expected, 4) if n_expected else 0.0,
        "fields": fields,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 7. Downstream attribution (measurement point B)
# ─────────────────────────────────────────────────────────────────────────────

ATTR_VLM_WRONG = "vlm_wrong"
ATTR_PRESERVED = "vlm_correct_downstream_preserved"
ATTR_CHANGED = "vlm_correct_downstream_changed"
ATTR_DROPPED = "vlm_correct_downstream_dropped"
ATTR_ADDED = "downstream_added"
ATTR_UNRESOLVED = "attribution_unresolved"


def _evidence_key(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def load_final_rows(case_dir: Path) -> Optional[List[Dict[str, str]]]:
    p = case_dir / "barlist.csv"
    if not p.is_file():
        return None
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def attribute(results: List[MatchResult], final_rows: Optional[List[Dict[str, str]]]) -> Dict[str, Any]:
    """
    Link each raw VLM row to a final barlist row and classify the outcome.

    LINK KEY: normalized EvidenceText, which bar_takeoff preserves from the raw
    callout onto the BarRecord. It is used only where it is UNIQUE on both
    sides — a duplicated evidence string cannot identify a row, and guessing
    would produce confident nonsense. Everything else is attribution_unresolved.
    """
    out = {
        "available": final_rows is not None,
        "counts": {k: 0 for k in (ATTR_VLM_WRONG, ATTR_PRESERVED, ATTR_CHANGED,
                                  ATTR_DROPPED, ATTR_ADDED, ATTR_UNRESOLVED)},
        "attributable": 0, "unresolved": 0, "total_expected": 0,
        "per_row": [],
        "limitations": [],
    }
    expected_results = [r for r in results if r.expected is not None]
    def _exp(r: MatchResult) -> Expected:
        assert r.expected is not None  # filtered above
        return r.expected
    out["total_expected"] = len(expected_results)
    if final_rows is None:
        out["limitations"].append("barlist.csv not found — no downstream attribution possible")
        out["counts"][ATTR_UNRESOLVED] = len(expected_results)
        out["unresolved"] = len(expected_results)
        for r in expected_results:
            out["per_row"].append({"row_index": _exp(r).row_index, "attribution": ATTR_UNRESOLVED,
                                   "reason": "no barlist.csv"})
        return out

    # Index final rows by unique evidence key.
    ev_index: Dict[str, List[Dict[str, str]]] = {}
    for fr in final_rows:
        ev_index.setdefault(_evidence_key(fr.get("EvidenceText", "")), []).append(fr)
    linked_final: set = set()

    for r in expected_results:
        rec: Dict[str, Any] = {"row_index": _exp(r).row_index}
        if r.prediction is None or r.status == STATUS_AMBIGUOUS:
            rec.update(attribution=ATTR_UNRESOLVED,
                       reason="no unambiguous VLM row for this gold row")
            out["counts"][ATTR_UNRESOLVED] += 1
            out["unresolved"] += 1
            out["per_row"].append(rec)
            continue

        e, p = _exp(r), r.prediction
        assert p is not None  # guarded immediately above
        vlm_correct = (
            (e.norm_size is None or e.norm_size == p.norm_size)
            and (e.norm_quantity is None or e.norm_quantity == p.norm_quantity)
        )
        if not vlm_correct:
            rec.update(attribution=ATTR_VLM_WRONG,
                       reason=f"raw VLM said {p.norm_quantity} {p.norm_size}, gold {e.norm_quantity} {e.norm_size}")
            out["counts"][ATTR_VLM_WRONG] += 1
            out["attributable"] += 1
            out["per_row"].append(rec)
            continue

        key = _evidence_key(p.raw_evidence)
        cands = ev_index.get(key, []) if key else []
        if not key:
            rec.update(attribution=ATTR_UNRESOLVED, reason="raw callout carries no evidence_text to link on")
            out["counts"][ATTR_UNRESOLVED] += 1
            out["unresolved"] += 1
        elif len(cands) == 0:
            rec.update(attribution=ATTR_DROPPED,
                       reason="VLM row was correct but no final row carries its evidence_text")
            out["counts"][ATTR_DROPPED] += 1
            out["attributable"] += 1
        elif len(cands) > 1:
            rec.update(attribution=ATTR_UNRESOLVED,
                       reason=f"evidence_text matches {len(cands)} final rows — not a unique identifier")
            out["counts"][ATTR_UNRESOLVED] += 1
            out["unresolved"] += 1
        else:
            fr = cands[0]
            linked_final.add(id(fr))
            fs, fq = norm_size(fr.get("BarSize")), norm_qty(fr.get("Quantity"))
            if fs == p.norm_size and fq == p.norm_quantity:
                rec.update(attribution=ATTR_PRESERVED, reason="final row matches the raw VLM values")
                out["counts"][ATTR_PRESERVED] += 1
            else:
                rec.update(attribution=ATTR_CHANGED,
                           reason=f"VLM {p.norm_quantity} {p.norm_size} -> final {fq} {fs}")
                out["counts"][ATTR_CHANGED] += 1
            out["attributable"] += 1
        out["per_row"].append(rec)

    added = [fr for fr in final_rows if id(fr) not in linked_final]
    out["counts"][ATTR_ADDED] = len(added)
    out["downstream_added_rows"] = len(added)
    out["limitations"].append(
        "downstream_added counts every final row not linked to a raw VLM row. It CANNOT "
        "currently be split into 'deterministic solver synthesis' vs 'downstream duplication': "
        "BarRecord.family_source (section_callout / legend_row / table_family / computed) is "
        "not written to barlist.csv, so provenance is unavailable at this boundary. Reporting "
        "the limitation rather than guessing."
    )
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 8. Reporting — draft and verified are PHYSICALLY separate artifacts
# ─────────────────────────────────────────────────────────────────────────────

ROW_COLUMNS = [
    "case", "status", "page", "lane", "call_slug", "artifact_path", "structure",
    "gold_row_index", "review_status", "gold_ambiguity",
    "expected_size", "expected_quantity", "expected_mark",
    "raw_pred_size", "raw_pred_quantity", "raw_pred_marks",
    "norm_pred_size", "norm_pred_quantity", "norm_pred_mark", "multi_mark",
    "size_match", "quantity_match", "mark_match",
    "match_cost", "ambiguity_note", "attribution", "attribution_reason",
    "raw_evidence",
]


def _row_dict(r: MatchResult, attr: Dict[str, Any]) -> Dict[str, Any]:
    e, p = r.expected, r.prediction
    per = {x["row_index"]: x for x in attr.get("per_row", [])}
    a = per.get(e.row_index, {}) if e else {}

    def cmp(af: str) -> str:
        if not e or not p:
            return ""
        ev, pv = getattr(e, af), getattr(p, af)
        if ev is None:
            return "gold_not_stated"
        if pv is None:
            return "predicted_missing"
        return "exact" if ev == pv else "incorrect"

    return {
        "case": (e.case if e is not None else (p.case if p is not None else "")),
        "status": r.status,
        "page": (p.page if p else ""),
        "lane": (p.lane if p else ""),
        "call_slug": (p.call_slug if p else ""),
        "artifact_path": (p.artifact_path if p else ""),
        "structure": (p.structure if p else ""),
        "gold_row_index": (e.row_index if e else ""),
        "review_status": (e.review_status if e else ""),
        "gold_ambiguity": (e.ambiguity if e else ""),
        "expected_size": (e.norm_size if e else ""),
        "expected_quantity": (e.norm_quantity if e else ""),
        "expected_mark": (e.norm_mark if e else ""),
        # RAW evidence, never overwritten by normalization.
        "raw_pred_size": (p.raw_size if p else ""),
        "raw_pred_quantity": (p.raw_quantity if p else ""),
        "raw_pred_marks": (json.dumps(p.raw_marks) if p else ""),
        "norm_pred_size": (p.norm_size if p else ""),
        "norm_pred_quantity": (p.norm_quantity if p else ""),
        "norm_pred_mark": (p.norm_mark if p else ""),
        "multi_mark": (p.multi_mark if p else ""),
        "size_match": cmp("norm_size"),
        "quantity_match": cmp("norm_quantity"),
        "mark_match": cmp("norm_mark"),
        "match_cost": ("" if r.cost is None else round(r.cost, 3)),
        "ambiguity_note": r.ambiguity_note,
        "attribution": a.get("attribution", ""),
        "attribution_reason": a.get("reason", ""),
        "raw_evidence": (p.raw_evidence[:300] if p else ""),
    }


def _macro_micro(per_case: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Macro = mean over cases (a hard drawing cannot hide behind a big easy one).
    Micro = pooled over rows."""
    if not per_case:
        return {"macro": {}, "micro": {}}
    keys = ["row_f1", "row_precision", "row_recall", "complete_row_exact_match_rate"]
    macro: Dict[str, Any] = {
        f"macro_{k}": round(sum(c["metrics"][k] for c in per_case) / len(per_case), 4) for k in keys}
    for fname in SCORED_FIELDS:
        vals = [c["metrics"]["fields"][fname]["f1"] for c in per_case
                if c["metrics"]["fields"][fname]["scored"]]
        macro[f"macro_{fname}_f1"] = round(sum(vals) / len(vals), 4) if vals else None
        macro[f"macro_{fname}_cases_scored"] = len(vals)
    tot = {k: sum(c["metrics"][k] for c in per_case) for k in
           ("expected_rows", "predicted_rows", "matched_rows", "missing_rows",
            "extra_rows", "ambiguous_rows", "complete_row_exact_matches")}
    micro: Dict[str, Any] = dict(tot)
    micro.update({f"micro_row_{k}": v for k, v in _prf(
        tot["matched_rows"], tot["extra_rows"] + tot["ambiguous_rows"],
        tot["missing_rows"] + tot["ambiguous_rows"]).items()})
    for fname in SCORED_FIELDS:
        tp = sum(c["metrics"]["fields"][fname]["exact"] for c in per_case)
        inc = sum(c["metrics"]["fields"][fname]["incorrect"] for c in per_case)
        mis = sum(c["metrics"]["fields"][fname]["missing"] for c in per_case)
        ext = sum(c["metrics"]["fields"][fname]["extra"] for c in per_case)
        micro[f"micro_{fname}"] = (
            _prf(tp, inc + ext, mis + inc) if (tp + inc + mis)
            else {"precision": None, "recall": None, "f1": None})
    return {"macro": macro, "micro": micro}


def build_report(bucket: str, per_case: List[Dict[str, Any]], rows: List[Dict[str, Any]],
                 notes: List[str]) -> Dict[str, Any]:
    n_rows = sum(c["metrics"]["expected_rows"] for c in per_case)
    rep: Dict[str, Any] = {
        "version": EVAL_VERSION,
        "bucket": bucket,
        "label_verification": (
            "verified — detailer signed off" if bucket == "gold"
            else "UNVERIFIED transcription — provisional, NOT gold accuracy"
        ),
        "cases": len(per_case),
        "scored_label_rows": n_rows,
        "notes": notes,
    }
    if bucket == "gold" and n_rows == 0:
        rep["verified_rows"] = 0
        rep["status"] = "insufficient_verified_gold"
        rep["message"] = (
            "No label rows carry review_status=verified. No gold accuracy is reported. "
            "This is not a failure — it is the guardrail. Complete detailer sign-off in "
            "data/gold/labeled20/*.gold.csv, then re-run."
        )
        rep["per_case"] = []
        return rep
    rep["verified_rows"] = n_rows if bucket == "gold" else None
    rep["status"] = "scored"
    rep.update(_macro_micro(per_case))
    rep["per_case"] = per_case
    return rep


# ─────────────────────────────────────────────────────────────────────────────
# 9. Driver / CLI — offline only
# ─────────────────────────────────────────────────────────────────────────────

def evaluate_case(case_dir: Path, label_path: Path, case: str) -> Dict[str, Any]:
    """Evaluate one case. Raises MissingArtifact; never invokes a model."""
    expected = load_expected(label_path, case)
    preds, stats = collect_predictions(case_dir, case)
    final_rows = load_final_rows(case_dir)

    buckets: Dict[str, Any] = {}
    for bucket, rows_in in (("gold", [e for e in expected if e.verified]),
                            ("draft", [e for e in expected if not e.verified])):
        results = match_rows(rows_in, preds if rows_in else [])
        attr = attribute(results, final_rows)
        metrics = score(results)
        metrics["malformed_calls"] = stats["malformed_calls"]
        metrics["empty_calls"] = stats["empty_calls"]
        buckets[bucket] = {
            "case": case, "metrics": metrics, "attribution": attr,
            "call_stats": stats,
            "rows": [_row_dict(r, attr) for r in results],
        }
    return buckets


def run(run_dir: Path, manifest: Path, labels_dir: Path, out_dir: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    records = [r for r in csv.DictReader(open(manifest)) if r.get("input_pdf")]
    per_case = {"gold": [], "draft": []}
    all_rows = {"gold": [], "draft": []}
    notes: List[str] = [
        "Spacing is NOT scored: the baseline20 labels have no Spacing column, and "
        "parsing '@12oc' out of the detailer's free-text description would be inferring "
        "gold rather than transcribing it.",
    ]
    skipped: List[str] = []

    for rec in records:
        case = Path(rec["input_pdf"]).stem
        case_dir = run_dir / case
        label_path = labels_dir / Path(rec["gold_csv"]).name
        try:
            buckets = evaluate_case(case_dir, label_path, case)
        except MissingArtifact as exc:
            skipped.append(str(exc))
            logger.warning("skipped: %s", exc)
            continue
        for b in ("gold", "draft"):
            if buckets[b]["metrics"]["expected_rows"] == 0:
                continue
            per_case[b].append({k: buckets[b][k] for k in ("case", "metrics", "attribution", "call_stats")})
            all_rows[b].extend(buckets[b]["rows"])
        if buckets["draft"]["call_stats"].get("lane_overlap_warning"):
            notes.append(
                f"{case}: both whole_page and structure_crop artifacts present. Only one "
                f"reached the barlist (pipeline picks by quality score), so raw predictions "
                f"may be over-counted for this case."
            )

    if skipped:
        notes.append(f"{len(skipped)} case(s) skipped for missing artifacts: " + "; ".join(skipped[:5]))

    for bucket, stem in (("draft", "vlm_eval_draft"), ("gold", "vlm_eval_gold")):
        report = build_report(bucket, per_case[bucket], all_rows[bucket], notes)
        (out_dir / f"{stem}_summary.json").write_text(json.dumps(report, indent=2))
        with open(out_dir / f"{stem}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=ROW_COLUMNS)
            w.writeheader()
            for row in all_rows[bucket]:
                w.writerow(row)

    d, g = per_case["draft"], per_case["gold"]
    print(f"\n=== VLM boundary evaluation ({EVAL_VERSION}) ===")
    print(f"  DRAFT  (unverified transcription — provisional, NOT gold): "
          f"{len(d)} case(s), {sum(c['metrics']['expected_rows'] for c in d)} label row(s)")
    if not g:
        print("  GOLD   (verified): 0 case(s) — status=insufficient_verified_gold; nothing scored.")
    else:
        print(f"  GOLD   (verified): {len(g)} case(s), "
              f"{sum(c['metrics']['expected_rows'] for c in g)} label row(s)")
    if skipped:
        print(f"  skipped: {len(skipped)} case(s) — missing artifacts (run the extraction first)")
    print(f"  -> {out_dir}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python3 -m src.vlm_eval",
        description="Score the raw Vision extraction against labels. Offline; zero API calls.")
    ap.add_argument("--run-dir", required=True, help="directory holding per-case output dirs")
    ap.add_argument("--baseline-manifest", default="tools/goldlabel/baseline20.csv")
    ap.add_argument("--labels-dir", default="data/gold/labeled20")
    ap.add_argument("--out", default="", help="default <run-dir>/vlm_eval")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    run_dir = Path(a.run_dir)
    return run(run_dir, Path(a.baseline_manifest), Path(a.labels_dir),
               Path(a.out) if a.out else run_dir / "vlm_eval")


if __name__ == "__main__":
    sys.exit(main())
