"""Conservative offline raw-Vision evaluation. See docs/VLM_EVALUATION_CONTRACT.md."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field, asdict, replace
from fractions import Fraction
from itertools import dropwhile
from pathlib import Path
from typing import Any, List

EVAL_VERSION = "vlm_eval_v2"
FIELDS = ("BarSize", "Quantity", "BarMark", "Spacing")
VISIBILITY = {"drawing_visible", "computed_downstream", "not_represented",
              "ambiguous", "eligibility_unresolved"}
LANES = (
    ("structure_crop", r"bar_takeoff_crop_p(\d+)_s\d+"),
    ("remediation", r"bar_takeoff_remediation_p(\d+)"),
    ("whole_page", r"bar_takeoff_page_(\d+)"),
    ("legend_crop", r"legend_rows_crop_.*_page_(\d+)_\d+"),
    ("legend", r"legend_rows_page_(\d+)"),
    ("schedule", r"schedule_crop_page_(\d+)"),
)
ROW_LANES = {lane for lane, _ in LANES}
LANE_FIELDS = {lane: FIELDS for lane in ROW_LANES}
# The existing schedule prompt does not request spacing.
LANE_FIELDS["schedule"] = ("BarSize", "Quantity", "BarMark")
FLAT = {"legend": "legend_rows", "legend_crop": "legend_rows", "schedule": "schedule_rows"}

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



def norm_spacing(raw):
    if raw is None or isinstance(raw, (bool, dict, list)):
        return None
    text = str(raw).strip().lower()
    text = re.sub(r"\s*(?:o\.?c\.?)$", "", text).strip()
    match = re.fullmatch(r'(\d+(?:\.\d+)?|\d+/\d+)\s*(in|inches|"|ft|feet|\x27)', text)
    if not match:
        return None
    try:
        value = Fraction(match[1]) * (12 if match[2] in {"ft", "feet", "'"} else 1)
        return str(value) if value > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def values(size=None, quantity=None, mark=None, spacing=None):
    return dict(zip(FIELDS, (norm_size(size), norm_qty(quantity), norm_mark(mark)[0],
                            norm_spacing(spacing))))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass
class Expected:
    case: str
    row_index: int
    raw: dict
    verified: bool = False
    annotations: dict = field(default_factory=dict)
    lane_fields: tuple = FIELDS

    @property
    def normalized(self):
        return values(*(self.raw.get(k) for k in FIELDS))

    def reason(self, name):
        if name not in self.lane_fields:
            return "lane_field_not_supported"
        annotation = self.annotations.get(name, {})
        if not isinstance(annotation, dict):
            return "eligibility_unresolved"
        status = annotation.get("status", "eligibility_unresolved")
        if status not in VISIBILITY:
            return "eligibility_unresolved"
        if status == "drawing_visible":
            if not isinstance(annotation.get("evidence"), str) or not annotation["evidence"].strip():
                return "eligibility_unresolved"
            if self.normalized[name] is None:
                return "expected_value_not_represented"
        return status

    @property
    def eligible(self):
        return [name for name in FIELDS if self.reason(name) == "drawing_visible"]


@dataclass
class Prediction:
    case: str
    page: int | None
    lane: str
    call_id: str
    pointer: str
    artifact_path: str
    raw: dict

    @property
    def row_id(self):
        return self.call_id + ":" + self.pointer

    @property
    def normalized(self):
        return values(self.raw.get("bar_size"), self.raw.get("quantity"),
                      self.raw.get("bar_mark") if self.lane == "schedule" else self.raw.get("bar_marks"),
                      self.raw.get("spacing"))


def classify_call(context):
    for lane, pattern in LANES:
        match = re.fullmatch(pattern, context.replace(":", "_"))
        if match:
            return lane, int(match[1])
    if context.startswith(("params:", "params_")):
        return "parameters", None
    if context.startswith(("page_map", "region_map", "region:", "page:", "detail_refs:")):
        return "routing", None
    return "unknown", None


def response_rows(payload, lane):
    rows, errors = [], []

    def walk(container, pointer):
        if not isinstance(container, list):
            errors.append(pointer + ": expected list")
            return
        for index, row in enumerate(container):
            at = pointer + "/" + str(index)
            if not isinstance(row, dict):
                errors.append(at + ": expected object")
            else:
                rows.append((at, row))

    if not isinstance(payload, dict):
        return [], ["response: expected object"]
    if lane in FLAT:
        walk(payload.get(FLAT[lane]), "/" + FLAT[lane])
    elif lane in ROW_LANES:
        structures = payload.get("structures")
        if not isinstance(structures, list):
            errors.append("/structures: expected list")
        else:
            for index, structure in enumerate(structures):
                at = "/structures/" + str(index)
                if not isinstance(structure, dict):
                    errors.append(at + ": expected object")
                else:
                    walk(structure.get("rebar_callouts"), at + "/rebar_callouts")
    return rows, errors


def collect_calls(case_dir, case):
    directory = case_dir / "debug" / "calls"
    if not directory.is_dir():
        return [], ["missing_calls_directory"]
    calls = []
    for path in sorted(directory.iterdir()):
        if not path.is_dir():
            continue
        errors, capture = [], []
        try:
            request = read_json(path / "request.json")
            if not isinstance(request, dict):
                raise ValueError("request must be object")
        except (OSError, ValueError) as exc:
            request = {}
            capture.append("invalid_request: " + str(exc))
        context = str(request.get("context") or re.sub(r"^\d{8}_\d{6}_\d{4}_", "", path.name))
        lane, page = classify_call(context)
        for kind in ("prompt", "image"):
            relative = request.get(kind + "_path")
            try:
                if not isinstance(relative, str) or not relative:
                    raise ValueError("artifact path absent")
                root = case_dir / "debug" if kind == "image" else path
                file = root / relative
                if root.resolve() not in file.resolve().parents:
                    raise ValueError("artifact escapes capture directory")
                if digest(file) != request.get(kind + "_sha256"):
                    raise ValueError("hash mismatch")
            except (OSError, ValueError) as exc:
                capture.append(kind + "_capture_invalid: " + str(exc))
        if request.get("exact_cache_enabled") is not False:
            capture.append("exact_cache_not_disabled")
        if not request.get("model") or "temperature" not in request or not request.get("max_tokens"):
            capture.append("model_configuration_incomplete")
        artifact = path / "response_raw.txt"
        if not artifact.is_file():
            capture.append("missing_raw_response")
            artifact = path / "response_parsed.json"
        rows, sha, response_status = [], None, "valid_response"
        try:
            sha = digest(artifact)
            payload = read_json(artifact)
            rows, errors = response_rows(payload, lane)
            parsed = path / "response_parsed.json"
            if artifact.name == "response_raw.txt" and parsed.is_file():
                try:
                    if read_json(parsed) != payload:
                        capture.append("raw_parsed_disagreement")
                except (OSError, ValueError):
                    capture.append("invalid_parsed_response")
        except OSError as exc:
            response_status = "missing_response"
            errors.append("response: " + str(exc))
        except ValueError as exc:
            response_status = "malformed_response"
            errors.append("response: " + str(exc))
        if errors and response_status == "valid_response":
            response_status = "malformed_response"
        for name in ("prompt.txt", "result.json", "usage.json"):
            if not (path / name).is_file():
                capture.append("missing_" + name)
        try:
            result = read_json(path / "result.json")
            if not isinstance(result, dict):
                raise ValueError("result must be object")
            if result.get("cache_hit") is not False:
                capture.append("uncached_capture_unproven")
            if result.get("stop_reason") in ("max_tokens", "length"):
                capture.append("truncated_response")
            if result.get("stop_reason") not in ("end_turn", "stop", "stop_sequence"):
                capture.append("completion_unproven")
            if result.get("outcome") != "ok":
                capture.append("call_outcome_not_ok")
        except (OSError, ValueError):
            capture.append("capture_result_unavailable")
        predictions = [Prediction(case, page, lane, path.name, pointer, str(artifact), row)
                       for pointer, row in rows]
        calls.append(dict(case_id=case, call_id=path.name, page=page, lane=lane, context=context,
                          artifact_path=str(artifact), response_sha256=sha, predictions=predictions,
                          predicted_count=len(predictions), response_status=response_status,
                          malformed_count=len(errors) if response_status == "malformed_response" else 0,
                          missing_response_count=int(response_status == "missing_response"),
                          expected_count=None, eligible_fields=[],
                          lane_supported_fields=list(LANE_FIELDS.get(lane, ())),
                          errors=errors, capture_issues=capture, selected=False,
                          reason=("parameter_truth_unavailable" if lane == "parameters" else
                                  "routing_only" if lane == "routing" else
                                  "unknown_lane" if lane == "unknown" else "selection_unresolved")))
    return calls, []


def load_expected(path, case):
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(dropwhile(lambda line: line.startswith("#"), stream))
        if not {"BarSize", "Quantity", "BarMark"}.issubset(reader.fieldnames or []):
            raise ValueError("label columns missing")
        return [Expected(case, index, row,
                         str(row.get("review_status") or "").strip().lower() == "verified")
                for index, row in enumerate(reader)]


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
    expected: Expected | None
    prediction: Prediction | None
    status: str


def pair_cost(expected, prediction):
    ev, pv = expected.normalized, prediction.normalized
    eligible = expected.eligible
    if not any(ev[k] == pv[k] for k in eligible):
        return 1000000
    weights = {"BarMark": 8, "BarSize": 3, "Quantity": 3, "Spacing": 2}
    return sum(weights[k] for k in eligible if ev[k] != pv[k])


def match_rows(expected, predictions):
    """One-to-one association; ties in the global optimum are not exact reads."""
    anchors, used_e, used_p = [], set(), set()
    em = Counter(e.normalized["BarMark"] for e in expected if "BarMark" in e.eligible)
    pm = Counter(p.normalized["BarMark"] for p in predictions)
    for i, e in enumerate(expected):
        mark = e.normalized["BarMark"]
        if "BarMark" in e.eligible and mark and em[mark] == pm[mark] == 1:
            j = next(j for j, p in enumerate(predictions) if p.normalized["BarMark"] == mark)
            anchors.append(MatchResult(e, predictions[j], "matched"))
            used_e.add(i)
            used_p.add(j)
    es = [e for i, e in enumerate(expected) if i not in used_e]
    ps = [p for j, p in enumerate(predictions) if j not in used_p]
    costs = [[pair_cost(e, p) for p in ps] + [100] * len(es) for e in es]
    assignment = _hungarian(costs)
    optimum = sum(costs[i][j] for i, j in enumerate(assignment))
    results, consumed = list(anchors), set()
    for i, j in enumerate(assignment):
        if j >= len(ps) or costs[i][j] >= 100:
            results.append(MatchResult(es[i], None, "missing_prediction"))
            continue
        alternative = [row[:] for row in costs]
        alternative[i][j] = 1000000
        alt = _hungarian(alternative)
        tied = sum(alternative[k][v] for k, v in enumerate(alt)) == optimum
        results.append(MatchResult(es[i], ps[j], "ambiguous_match" if tied else "matched"))
        consumed.add(j)
    results.extend(MatchResult(None, p, "extra_prediction")
                   for j, p in enumerate(ps) if j not in consumed)
    return results


def prf(tp, fp, fn):
    # A fully observed empty scope is a clean negative, not a missing metric.
    return dict(precision=tp / (tp + fp) if tp + fp else (0.0 if fn else 1.0),
                recall=tp / (tp + fn) if tp + fn else (0.0 if fp else 1.0),
                f1=2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 1.0)


def exact(result):
    e, p = result.expected, result.prediction
    return bool(e and p and e.eligible and result.status == "matched"
                and all(e.normalized[k] == p.normalized[k] for k in e.eligible))


def metric_totals(totals):
    n, p, m = (totals[k] for k in ("expected_count", "predicted_count", "matched_count"))
    totals.update({"row_match_" + k: v for k, v in prf(m, p - m, n - m).items()})
    complete = totals["complete_row_exact_count"]
    totals.update({"complete_row_" + k: v for k, v in prf(complete, p - complete, n - complete).items()})
    totals["complete_row_exact_rate"] = complete / n if n else (0.0 if p else 1.0)
    for f in totals["fields"].values():
        f.update(prf(f["tp"], f["fp"], f["fn"]) if f["support"] else
                 dict(precision=None, recall=None, f1=None))
    return totals


def score(results):
    counts = Counter(r.status for r in results)
    totals = dict(expected_count=sum(r.expected is not None for r in results),
                  predicted_count=sum(r.prediction is not None for r in results),
                  matched_count=counts["matched"], missing_count=counts["missing_prediction"],
                  extra_count=counts["extra_prediction"], ambiguous_count=counts["ambiguous_match"],
                  complete_row_exact_count=sum(exact(r) for r in results), fields={})
    for name in FIELDS:
        applicable = [r for r in results if r.expected and name in r.expected.eligible]
        tp = sum(r.status == "matched" and r.prediction is not None
                 and r.expected.normalized[name] == r.prediction.normalized[name]
                 for r in applicable)
        fp = sum(r.prediction is not None and r.prediction.normalized[name] is not None
                 and not (r.status == "matched"
                          and r.expected.normalized[name] == r.prediction.normalized[name])
                 for r in applicable)
        if applicable:
            fp += sum(r.expected is None and r.prediction.normalized[name] is not None for r in results)
        totals["fields"][name] = dict(tp=tp, fp=fp, fn=len(applicable) - tp, support=len(applicable))
    return metric_totals(totals)


def aggregate(metrics):
    if not metrics:
        return None
    counts = ("expected_count", "predicted_count", "matched_count", "missing_count",
              "extra_count", "ambiguous_count", "complete_row_exact_count")
    totals = {k: sum(m[k] for m in metrics) for k in counts}
    totals["fields"] = {f: {k: sum(m["fields"][f][k] for m in metrics)
                           for k in ("tp", "fp", "fn", "support")} for f in FIELDS}
    return metric_totals(totals)


def evaluation_sets(expected, calls, contract, label_path):
    candidates = [c for c in calls if c["lane"] in ROW_LANES]
    fallback = dict(id="unresolved", page=None, expected_rows=list(range(len(expected))),
                    selected=[candidates[0]["call_id"]] if len(candidates) == 1 else [],
                    fields={}, scope_complete=False, row_aliases={}, calls=[])
    if contract is None:
        return [fallback], ["eligibility_contract_missing"]
    try:
        if not isinstance(contract, dict) or contract.get("label_sha256") != digest(label_path):
            raise ValueError("label hash mismatch")
        specs = contract.get("sets")
        if not isinstance(specs, list) or not specs:
            raise ValueError("nonempty sets required")
        by_id = {c["call_id"]: c for c in calls}
        seen_rows, seen_calls, seen_ids, output = set(), set(), set(), []
        for spec in specs:
            if not isinstance(spec, dict):
                raise ValueError("set must be object")
            sid, page = spec.get("id"), spec.get("page")
            if not isinstance(sid, str) or not sid or sid in seen_ids:
                raise ValueError("set ID missing or duplicated")
            if type(page) is not int or page < 1:
                raise ValueError("source page required")
            indices = spec.get("expected_rows")
            if not isinstance(indices, list) or any(type(i) is not int or not 0 <= i < len(expected) for i in indices):
                raise ValueError("invalid expected row scope")
            if len(set(indices)) != len(indices) or seen_rows.intersection(indices):
                raise ValueError("overlapping expected scopes")
            relationships = spec.get("calls")
            if not isinstance(relationships, list) or not relationships:
                raise ValueError("selected calls required")
            active = set()
            for position, relationship in enumerate(relationships):
                if not isinstance(relationship, dict):
                    raise ValueError("call relationship must be object")
                cid = relationship.get("call_id")
                if not isinstance(cid, str) or cid not in by_id or cid in seen_calls:
                    raise ValueError("missing or reused call ID")
                call = by_id[cid]
                if call["lane"] not in ROW_LANES or call["page"] != page:
                    raise ValueError("incompatible call lane/page")
                if not call["response_sha256"] or relationship.get("response_sha256") != call["response_sha256"]:
                    raise ValueError("response hash mismatch")
                role = relationship.get("role")
                if position == 0:
                    if role != "primary":
                        raise ValueError("first call must be primary")
                elif role == "replace":
                    targets = relationship.get("replaces")
                    if not isinstance(targets, list) or not targets or any(not isinstance(t, str) for t in targets):
                        raise ValueError("replacement targets required")
                    if not set(targets).issubset(active):
                        raise ValueError("replacement must target active calls")
                    active.difference_update(targets)
                elif role != "supplement":
                    raise ValueError("additional call must replace or supplement")
                active.add(cid)
                seen_calls.add(cid)
            annotations = spec.get("fields", {})
            if not isinstance(annotations, dict):
                raise ValueError("fields must be object")
            for index, fields in annotations.items():
                if index not in {str(i) for i in indices} or not isinstance(fields, dict):
                    raise ValueError("field annotations outside scope")
                for name, entry in fields.items():
                    if name not in FIELDS or not isinstance(entry, dict) or entry.get("status") not in VISIBILITY:
                        raise ValueError("invalid field annotation")
            aliases = spec.get("row_aliases", {})
            if not isinstance(aliases, dict):
                raise ValueError("row_aliases must map duplicate ID to canonical ID")
            pred = {p.row_id: p for c in calls if c["call_id"] in active for p in c["predictions"]}
            for duplicate, canonical in aliases.items():
                if not isinstance(canonical, str) or duplicate not in pred or canonical not in pred or canonical in aliases:
                    raise ValueError("invalid row alias")
                a, b = pred[duplicate], pred[canonical]
                if a.call_id == b.call_id or a.normalized != b.normalized or not any(a.normalized.values()):
                    raise ValueError("alias must identify equal observations across complementary calls")
            output.append(dict(spec, selected=sorted(active), fields=annotations, row_aliases=aliases))
            seen_ids.add(sid)
            seen_rows.update(indices)
        if seen_rows != set(range(len(expected))):
            raise ValueError("expected rows not fully scoped")
        return output, []
    except (OSError, ValueError, TypeError) as exc:
        return [fallback], ["invalid_eligibility_contract: " + str(exc)]


def evaluate_set(spec, expected, calls):
    selected = [c for c in calls if c["call_id"] in spec["selected"]]
    supported = set(FIELDS)
    for call in selected:
        supported.intersection_update(LANE_FIELDS[call["lane"]])
    es = [replace(expected[i], annotations=spec["fields"].get(str(i), {}),
                  lane_fields=tuple(k for k in FIELDS if k in supported))
          for i in spec["expected_rows"]]
    ps = [p for c in selected for p in c["predictions"] if p.row_id not in spec["row_aliases"]]
    verification = ("mixed" if es and any(e.verified for e in es) and not all(e.verified for e in es)
                    else "gold" if es and all(e.verified for e in es) else "draft")
    reasons = []
    if verification == "mixed":
        reasons.append("verification_scope_unresolved")
    if spec.get("scope_complete") is not True:
        reasons.append("scope_incomplete")
    if not selected:
        reasons.append("selection_unresolved")
    if any(not e.eligible for e in es):
        reasons.append("eligibility_unresolved")
    if any(c["response_status"] == "malformed_response" for c in selected):
        reasons.append("malformed_response")
    if any(c["response_status"] == "missing_response" for c in selected):
        reasons.append("missing_response")
    if any("missing_raw_response" in c["capture_issues"] for c in selected):
        reasons.append("missing_raw_response")
    results = (match_rows(es, ps) if not reasons else
               [MatchResult(e, None, "unscored") for e in es])
    metric = score(results) if not reasons else None
    field_reasons = Counter(e.reason(k) for e in es for k in FIELDS if k not in e.eligible)
    report = dict(id=spec["id"], page=spec["page"], call_ids=spec["selected"],
                  lanes=sorted({c["lane"] for c in selected}), relationships=spec.get("calls", []),
                  expected_count=len(es), predicted_count=len(ps),
                  verified_count=sum(e.verified for e in es),
                  deduplicated_count=len(spec["row_aliases"]), verification_status=verification,
                  malformed_count=sum(c["malformed_count"] for c in selected),
                  missing_response_count=sum(c["missing_response_count"] for c in selected),
                  eligible_fields=sorted({k for e in es for k in e.eligible}),
                  unscored_fields=dict(field_reasons), reasons=reasons,
                  status="not_measurable" if reasons else "scored", metrics=metric,
                  matched_count=metric["matched_count"] if metric else None,
                  missing_count=metric["missing_count"] if metric else None,
                  ambiguous_count=metric["ambiguous_count"] if metric else None,
                  extra_count=(metric["extra_count"] if metric else
                               len(ps) if not es and selected and not any(c["errors"] for c in selected) else None))
    for call in calls:
        if call["call_id"] in spec["selected"]:
            call["selected"] = True
            call["reason"] = "selected_unscored" if reasons else "scored"
            call["evaluation_set_id"] = spec["id"]
            call["expected_count"] = len(es)
            call["eligible_fields"] = report["eligible_fields"]
        elif any(r.get("call_id") == call["call_id"] for r in spec.get("calls", [])):
            call["reason"] = "superseded"
    report["rows"] = [dict(expected=asdict(r.expected) if r.expected else None,
                          prediction=asdict(r.prediction) if r.prediction else None,
                          status=r.status, eligible_fields=r.expected.eligible if r.expected else [],
                          unscored_fields={k: r.expected.reason(k) for k in FIELDS if k not in r.expected.eligible}
                          if r.expected else {},
                          expected_normalized=r.expected.normalized if r.expected else None,
                          prediction_normalized=r.prediction.normalized if r.prediction else None)
                      for r in results]
    return report, results


def attribute(results, final_rows, lineage=None):
    """Only explicit one-to-one provenance supports downstream causal claims."""
    expected_results = [r for r in results if r.expected]
    pred_ids = {r.prediction.row_id for r in results if r.prediction}
    links, drops, events, errors = {}, {}, {}, []
    if lineage is not None:
        try:
            if not isinstance(lineage, dict) or final_rows is None:
                raise ValueError("lineage needs final rows and an object")
            used_pred, used_final = set(), set()
            for kind in ("links", "dropped", "added", "synthesized"):
                entries = lineage.get(kind, [])
                if not isinstance(entries, list):
                    raise ValueError("lineage events must be lists")
                for entry in entries:
                    if not isinstance(entry, dict) or not isinstance(entry.get("evidence"), str) or not entry["evidence"].strip():
                        raise ValueError("lineage event evidence required")
                    if kind in {"links", "dropped"}:
                        pid = entry.get("prediction_id")
                        if not isinstance(pid, str) or pid not in pred_ids or pid in used_pred:
                            raise ValueError("invalid or duplicate lineage source")
                        used_pred.add(pid)
                    if kind != "dropped":
                        index = entry.get("final_row")
                        if type(index) is not int or not 0 <= index < len(final_rows) or index in used_final:
                            raise ValueError("invalid or duplicate lineage target")
                        used_final.add(index)
                    if kind == "links":
                        links[pid] = index
                    elif kind == "dropped":
                        drops[pid] = entry
                    else:
                        if kind == "synthesized" and not entry.get("source_rule"):
                            raise ValueError("synthesis source_rule required")
                        events[index] = "downstream_" + kind
        except (ValueError, TypeError) as exc:
            links, drops, events = {}, {}, {}
            errors.append("invalid_lineage: " + str(exc))
    per_row, coverage = [], 0
    for r in expected_results:
        status, supported = "attribution_unresolved", False
        if r.prediction and r.status == "matched" and r.expected.eligible:
            pid = r.prediction.row_id
            supported = pid in links or pid in drops
            if not exact(r):
                status = "vlm_wrong"
            elif pid in drops:
                status = "vlm_correct_downstream_dropped"
            elif pid in links:
                final = final_rows[links[pid]]
                normalized = values(*(final.get(k) for k in FIELDS))
                compare = set(r.expected.eligible)
                if r.prediction.normalized["BarMark"] is not None:
                    compare.add("BarMark")
                same = all(normalized[k] == r.prediction.normalized[k] for k in compare)
                status = "vlm_correct_downstream_preserved" if same else "vlm_correct_downstream_changed"
        coverage += supported
        per_row.append(dict(row_index=r.expected.row_index, status=status, lineage_supported=supported))
    final_status = []
    for index in range(len(final_rows or [])):
        final_status.append(dict(final_row=index, status=events.get(index,
                                 "linked" if index in links.values() else "attribution_unresolved")))
    counts = Counter(row["status"] for row in per_row)
    counts.update(events.values())
    total = len(expected_results)
    return dict(total_expected_rows=total, attributed_expected_rows=coverage,
                attribution_coverage=coverage / total if total else None,
                high_confidence_attribution_coverage=coverage / total if total else None,
                counts=dict(counts), rows=per_row, final_rows=final_status, reasons=errors,
                rule="Causal coverage requires explicit lineage; vlm_wrong alone is raw correctness.")


def evaluate_case(case_dir, label_path, case, contract=None):
    errors = []
    try:
        expected = load_expected(label_path, case)
    except (OSError, ValueError, csv.Error) as exc:
        expected = []
        errors.append("labels_unavailable: " + str(exc))
    calls, call_errors = collect_calls(case_dir, case)
    specs, selection_errors = evaluation_sets(expected, calls, contract, label_path)
    errors.extend(call_errors + selection_errors)
    reports, results = [], []
    for spec in specs:
        report, matches = evaluate_set(spec, expected, calls)
        if any(error.startswith("labels_unavailable") for error in errors):
            report.update(expected_count=None, extra_count=None, matched_count=None,
                          missing_count=None, ambiguous_count=None)
            report["reasons"].extend(errors)
        if errors and report["metrics"] is not None:
            report.update(status="not_measurable", metrics=None, reasons=errors[:])
            matches = [MatchResult(e, None, "unscored") for e in expected]
        reports.append(report)
        results.extend(matches)
    if not selection_errors:
        for call in calls:
            if call["reason"] == "selection_unresolved":
                call["reason"] = "explicit_alternative_not_selected"
    final_path = case_dir / "barlist.csv"
    try:
        with final_path.open(newline="", encoding="utf-8") as stream:
            final_rows = list(csv.DictReader(stream))
    except (OSError, csv.Error):
        final_rows = None
    lineage = contract.get("lineage") if isinstance(contract, dict) else None
    lineage_errors = []
    if lineage is not None:
        source_hashes = {c["call_id"]: c["response_sha256"] for c in calls if c["selected"]}
        try:
            if (not isinstance(lineage, dict) or selection_errors
                    or lineage.get("final_sha256") != digest(final_path)
                    or lineage.get("source_sha256") != source_hashes):
                raise ValueError("lineage artifact hash mismatch")
        except (OSError, ValueError) as exc:
            lineage_errors.append(str(exc))
            lineage = None
    attribution = attribute(results, final_rows, lineage)
    attribution["reasons"].extend(lineage_errors)
    readiness = errors + [reason for r in reports for reason in r["reasons"]]
    readiness += [issue for c in calls if c["selected"] for issue in c["capture_issues"]]
    readiness += [c["reason"] for c in calls if c["lane"] == "unknown"]
    # Run metadata is required to distinguish a reproducible fresh baseline from diagnostics.
    config = case_dir / "debug" / "run_config.json"
    try:
        metadata = read_json(config)
        required = ("model", "provider", "git", "dpi", "ocr", "retrieval_corpus",
                    "prompt_profile", "region_split", "two_pass", "exact_cache")
        if not isinstance(metadata, dict) or any(metadata.get(k) is None for k in required):
            readiness.append("run_configuration_incomplete")
        if isinstance(metadata, dict):
            git = metadata.get("git", {})
            cache = metadata.get("exact_cache", {})
            if not isinstance(git, dict) or not git.get("commit") or git.get("dirty") is not False:
                readiness.append("code_identity_unresolved")
            if not isinstance(cache, dict) or cache.get("enabled") is not False:
                readiness.append("run_cache_not_disabled")
    except (OSError, ValueError):
        readiness.append("run_configuration_unavailable")
    return dict(case_id=case, label_path=str(label_path),
                label_sha256=digest(label_path) if label_path.is_file() else None,
                expected_count=len(expected) if not any(e.startswith("labels_unavailable") for e in errors) else None,
                verified_count=sum(e.verified for e in expected), raw_call_count=len(calls),
                raw_predicted_count=sum(c["predicted_count"] for c in calls),
                scored_predicted_count=sum(r["predicted_count"] for r in reports if r["metrics"] is not None),
                malformed_count=sum(c["malformed_count"] for c in calls),
                missing_response_count=sum(c["missing_response_count"] for c in calls),
                baseline_ready=not readiness, reasons=list(dict.fromkeys(readiness)),
                calls=[dict(c, predictions=[dict(asdict(p), row_id=p.row_id, normalized=p.normalized)
                                            for p in c["predictions"]]) for c in calls],
                sets=reports, attribution=attribution)


def build_report(bucket, cases):
    target = [s for c in cases for s in c["sets"] if s["verification_status"] == bucket]
    measured = [s["metrics"] for s in target if s["metrics"] is not None]
    verified = sum(c["verified_count"] for c in cases)
    per_case = []
    for case in cases:
        scopes = [s for s in case["sets"] if s["verification_status"] == bucket]
        mixed = [s for s in case["sets"] if s["verification_status"] == "mixed"]
        metric = aggregate([s["metrics"] for s in scopes if s["metrics"] is not None])
        per_case.append(dict(case_id=case["case_id"], metrics=metric,
                             set_ids=[s["id"] for s in scopes],
                             verification_scope_unresolved=[s["id"] for s in mixed]))
    keys = ("row_match_precision", "row_match_recall", "row_match_f1",
            "complete_row_exact_rate", "complete_row_precision", "complete_row_recall", "complete_row_f1")
    case_metrics = [c["metrics"] for c in per_case if c["metrics"] is not None]
    macro = {k: sum(m[k] for m in case_metrics) / len(case_metrics) if case_metrics else None for k in keys}
    macro["fields"] = {}
    for name in FIELDS:
        applicable = [m["fields"][name] for m in case_metrics if m["fields"][name]["support"]]
        macro["fields"][name] = {k: sum(m[k] for m in applicable) / len(applicable) if applicable else None
                                for k in ("precision", "recall", "f1")}
    return dict(version=EVAL_VERSION, bucket=bucket,
                status="insufficient_verified_gold" if bucket == "gold" and not verified else
                       "scored" if measured else "not_measurable",
                label_verification="verified only" if bucket == "gold" else "UNVERIFIED; provisional, not gold accuracy",
                case_count=len(cases), scored_case_count=len(case_metrics),
                verified_rows=verified, scored_set_count=len(measured),
                micro=aggregate(measured), macro=macro, per_case=per_case,
                unscored_reasons=dict(Counter(reason for c in cases for reason in c["reasons"])),
                call_reason_counts=dict(Counter(call["reason"] for c in cases for call in c["calls"])),
                field_unscored_reason_counts=dict(sum((Counter(s["unscored_fields"])
                                                       for c in cases for s in c["sets"]), Counter())),
                inventory=dict(expected_count=sum(c["expected_count"] or 0 for c in cases),
                               raw_call_count=sum(c["raw_call_count"] for c in cases),
                               raw_predicted_count=sum(c["raw_predicted_count"] for c in cases),
                               malformed_count=sum(c["malformed_count"] for c in cases),
                               missing_response_count=sum(c["missing_response_count"] for c in cases)),
                inventory_is_not_scored_support=True)


def protect_output(out, inputs):
    target = out.resolve()
    for path in inputs:
        source = path.resolve()
        if target == source or source in target.parents or target in source.parents:
            raise ValueError("output must not overlap input artifacts: " + str(path))
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError("output must be a new or empty directory")


def run(run_dir, manifest, labels_dir, out_dir, eligibility=None):
    protect_output(out_dir, [run_dir, manifest, labels_dir] + ([eligibility] if eligibility else []))
    with manifest.open(newline="", encoding="utf-8") as stream:
        records = [r for r in csv.DictReader(stream) if r.get("input_pdf")]
    sidecar = read_json(eligibility) if eligibility else {"version": 2, "cases": {}}
    if not isinstance(sidecar, dict) or sidecar.get("version") != 2 or not isinstance(sidecar.get("cases"), dict):
        raise ValueError("eligibility sidecar must have version 2 and cases object")
    ids = [Path(r["input_pdf"]).stem for r in records]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate manifest case IDs")
    cases = [evaluate_case(run_dir / case, labels_dir / Path(rec["gold_csv"]).name,
                           case, sidecar["cases"].get(case)) for rec, case in zip(records, ids)]
    out_dir.mkdir(parents=True, exist_ok=True)
    inventory = dict(version=EVAL_VERSION, manifest_sha256=digest(manifest),
                     eligibility_sha256=digest(eligibility) if eligibility else None,
                     baseline_ready=bool(cases) and all(c["baseline_ready"] for c in cases), cases=cases)
    (out_dir / "vlm_eval_cases.json").write_text(json.dumps(inventory, indent=2), encoding="utf-8")
    for bucket in ("draft", "gold"):
        report = build_report(bucket, cases)
        (out_dir / ("vlm_eval_" + bucket + "_summary.json")).write_text(json.dumps(report, indent=2), encoding="utf-8")
        with (out_dir / ("vlm_eval_" + bucket + ".csv")).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=["case_id", "set_id", "page", "verification_status", "row"])
            writer.writeheader()
            for case in cases:
                for scope in case["sets"]:
                    # Mixed predictions live only in shared inventory, never in either denominator.
                    if scope["verification_status"] != bucket:
                        continue
                    for row in scope["rows"]:
                        writer.writerow(dict(case_id=case["case_id"], set_id=scope["id"], page=scope["page"],
                                             verification_status=bucket, row=json.dumps(row)))
    print(json.dumps(dict(output=str(out_dir), case_count=len(cases), baseline_ready=inventory["baseline_ready"])))
    return 0 if inventory["baseline_ready"] else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline raw-Vision evaluation; no model calls.")
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--baseline-manifest", default="tools/goldlabel/baseline20.csv", type=Path)
    parser.add_argument("--labels-dir", default="data/gold/labeled20", type=Path)
    parser.add_argument("--eligibility", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        return run(args.run_dir, args.baseline_manifest, args.labels_dir, args.out, args.eligibility)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
