"""
What CNStruct PRO actually produced for one benchmark run, and why it differs
between providers (bench only; production never imports this).

The model benchmark runs the REAL ``pipeline.run`` with each provider's
extractor swapped in. This module proves that and opens the result up:

* ``StageTrace``: while a run is in progress, counts every call into the PRO
  stages that turn model facts into bars (structure reconciliation, the page
  cage pass, Engineering Investigator V1, the Classic cage engines, withheld-
  cage reconciliation) and records any exception raised inside them, including
  ones the pipeline later swallows as "non-fatal". Written to
  ``stage_trace.json``.
* ``cage_definition``: the run's normalized cage definition, read only from
  the pipeline's own outputs (``classic_barlist.json``, ``barlist.csv``,
  ``structures.csv``, ``cage_investigation.json``, ``engine_review.json``):
  structures, families, sizes / quantities, spacing zones, shapes / hooks /
  lengths, input provenance + evidence, conflicts, fabrication-ready vs
  withheld. Written to ``cage_definition.json``.
* ``reproduce``: re-runs the Classic engine on every cage's SAVED inputs and
  checks the saved engine rows come back identical. Given the same extracted
  facts the calculation is deterministic, so any provider difference in those
  rows must come from the facts (extraction), never from the calculation.
* ``gold_diff``: the gauntlet scorer (``benchmark/gauntlet/score.py``) on the
  run's barlist, keeping its field-level gold confidence. Provisional gold is
  reported as a difference to look at, never as an error.
* ``failure_split``: extraction failures vs deterministic calculation failures,
  each with the evidence that put it in that class.
"""
from __future__ import annotations

import contextlib
import csv
import importlib
import json
import time
import traceback
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

# Stage name -> (module, attribute) entry points. Every one is looked up through
# its module at call time by the pipeline, so patching the module attribute
# sees every call.
STAGES: Dict[str, List[Tuple[str, str]]] = {
    "structure_reconciliation": [("src.pipeline", "_dedup_table_family_rows")],
    "page_cage_pass": [("src.page_cage_pass", "run_page_cage_pass")],
    "investigator": [("src.cage_investigator", "collect_page_evidence"),
                     ("src.cage_investigator", "investigate_solved"),
                     ("src.cage_investigator", "report")],
    "cage_engine": [("src.cage_engine", "solve_circular_cage"),
                    ("src.rect_cage_engine", "solve_rectangular_cage")],
    "withheld_reconciliation": [("src.engine_review", "reconcile_withheld_cages")],
}

# Classic source_rule -> bar role in the cage.
_ROLES = {
    "rule_cage_verticals": "vertical", "rule_rect_cage_longs": "vertical",
    "rule_cage_hoops_standard": "transverse", "rule_cage_spiral": "transverse",
    "rule_rect_cage_ties": "transverse",
    "rule_cage_rack_braces": "brace", "rule_rect_cage_braces": "brace",
}

# Inputs a role's qty / length are built from (for attributing a wrong row).
_DRIVERS = {
    "vertical": ("vert_count", "long_count", "vert_bar_size", "long_bar_size", "cage_depth_ft",
                 "cage_length_ft", "top_clear_in", "bot_clear_in", "long_hook_in", "vertical_end_hook"),
    "transverse": ("ring_bar_size", "tie_bar_size", "ring_spacing_in", "ring_schedule", "tie_spacing_in",
                   "top_zone_len_in", "has_confinement_zone", "cage_depth_ft", "cage_length_ft",
                   "top_clear_in", "bot_clear_in", "hole_diameter_ft", "cover_in", "transverse_type",
                   "ring_lap_in", "section_width_in", "section_depth_in", "spiral_end_turns"),
    "brace": ("brace_count", "brace_leg_in", "brace_type", "hole_diameter_ft", "section_width_in"),
}
_SPACING_FIELDS = ("ring_schedule", "ring_spacing_in", "tie_spacing_in", "top_zone_len_in",
                   "has_confinement_zone", "spiral_end_turns")
_HOOK_FIELDS_BY_ROLE = {"transverse": ("transverse_type", "ring_lap_in", "spiral_end_hook"),
                        "vertical": ("long_hook_in", "vertical_end_hook")}
_NOT_FROM_DRAWING = ("UNRESOLVED", "COMPANY_STANDARD")
_REFUSALS = (("required facts missing:", "read_lacked_required_facts"),
             ("dimension authority:", "read_facts_in_conflict"))


def _refusal_kind(err: str) -> Optional[str]:
    """Engine refusals caused by the facts a read gave it (src/cage_engine.py,
    src/rect_cage_engine.py, src/dimension_authority.py), else None."""
    if not err.startswith("ValueError:"):
        return None
    return next((kind for marker, kind in _REFUSALS if marker in err), None)


def role_of(rule: str) -> str:
    return _ROLES.get(str(rule or ""), "other")


def _read_json(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        return None


def _read_csv(p: Path) -> List[Dict[str, str]]:
    if not p.exists():
        return []
    with p.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ─────────────────────────────────────────────────────────────────────────────
# Stage trace
# ─────────────────────────────────────────────────────────────────────────────

class StageTrace:
    """Counts calls into each PRO stage during one pipeline run."""

    def __init__(self) -> None:
        self.stages: Dict[str, Dict[str, Any]] = {
            s: {"calls": 0, "seconds": 0.0, "errors": []} for s in STAGES}

    def _wrap(self, stage: str, fn):
        trace = self

        def traced(*a, **k):
            rec = trace.stages[stage]
            rec["calls"] += 1
            t0 = time.perf_counter()
            try:
                return fn(*a, **k)
            except Exception as exc:
                rec["errors"].append({"entry": fn.__name__, "error": f"{type(exc).__name__}: {exc}"[:300],
                                      "where": traceback.format_exc()[-400:].replace("\n", " | ")})
                raise
            finally:
                rec["seconds"] += time.perf_counter() - t0
        traced.__wrapped__ = fn   # type: ignore[attr-defined]
        return traced

    @contextlib.contextmanager
    def installed(self) -> Iterator["StageTrace"]:
        saved = []
        for stage, entries in STAGES.items():
            for mod_name, attr in entries:
                mod = importlib.import_module(mod_name)
                fn = getattr(mod, attr)
                saved.append((mod, attr, fn))
                setattr(mod, attr, self._wrap(stage, fn))
        try:
            yield self
        finally:
            for mod, attr, fn in saved:
                setattr(mod, attr, fn)

    def to_json(self) -> Dict[str, Any]:
        return {s: {**v, "seconds": round(v["seconds"], 3)} for s, v in self.stages.items()}


def stage_summary(trace: Dict[str, Any]) -> str:
    return " ".join(f"{s}={v['calls']}" + (f"(!{len(v['errors'])})" if v["errors"] else "")
                    for s, v in trace.items())


# ─────────────────────────────────────────────────────────────────────────────
# Normalized cage definition
# ─────────────────────────────────────────────────────────────────────────────

def _input_view(name: str, value: Any, pv: Any) -> Dict[str, Any]:
    pv = pv if isinstance(pv, dict) else {}
    return {"value": value, "class": pv.get("class"), "evidence": pv.get("evidence"),
            "verbatim": pv.get("verbatim"), "source_ref": pv.get("source_ref")}


def _family(bar: Dict[str, Any], inputs: Dict[str, Any]) -> Dict[str, Any]:
    row = bar.get("row") or {}
    rule = str(row.get("source_rule") or "")
    role = role_of(rule)
    held = bar.get("fabrication_withheld") or None
    legs = {L.upper(): v.get("fmt") for L, v in (bar.get("legs") or {}).items() if v.get("in") is not None}
    spacing = {k: inputs[k] for k in _SPACING_FIELDS if k in inputs} if role == "transverse" else {}
    hook_fields = _HOOK_FIELDS_BY_ROLE.get(role, ())
    hooks = {k: inputs[k] for k in hook_fields if k in inputs}
    return {"rule": rule, "role": role, "mark": row.get("mark"), "size": row.get("size"), "qty": row.get("qty"),
            "shape": row.get("shape"), "bend": row.get("bend_type"), "length_in": row.get("length_in"),
            "length": bar.get("length") or ((bar.get("fmt") or {}).get("length")), "legs": legs,
            "spacing": spacing, "hooks": hooks, "weight_lb": bar.get("weight_lb"),
            "fabrication_ready": not held and row.get("qty") is not None,
            "withheld": (held or {}).get("token"), "withheld_why": (held or {}).get("why"),
            "withheld_fields": (held or {}).get("fields") or ([held["field"]] if held and held.get("field") else []),
            "review_reasons": bar.get("review_reasons") or []}


def cage_definition(run_dir: Path) -> Dict[str, Any]:
    """Normalized view of what the pipeline produced for this run (outputs only)."""
    run_dir = Path(run_dir)
    classic = _read_json(run_dir / "classic_barlist.json") or {}
    cages = []
    for s in classic.get("structures") or []:
        inputs = s.get("inputs") or {}
        prov = s.get("provenance") or {}
        fams = [_family(b, inputs) for b in s.get("bars") or []]
        classes: Dict[str, int] = {}
        for pv in prov.values():
            c = (pv or {}).get("class") if isinstance(pv, dict) else None
            classes[str(c)] = classes.get(str(c), 0) + 1
        cages.append({
            "page": s.get("page_number"), "ref": s.get("structure_ref"), "label": s.get("structure_label"),
            "template": (s.get("engine") or {}).get("template"),
            "inputs": {k: _input_view(k, v, prov.get(k)) for k, v in sorted(inputs.items())},
            "provenance_counts": classes,
            "not_from_drawing": sorted(k for k, pv in prov.items()
                                       if isinstance(pv, dict) and pv.get("class") in _NOT_FROM_DRAWING),
            "families": fams,
            "spacing_zones": {k: inputs[k] for k in _SPACING_FIELDS if k in inputs},
            "engine_warnings": [w.get("message") for w in s.get("engine_warnings") or []],
            "approval_ready": (s.get("dimension_authority") or {}).get("approval_ready"),
            "weight_lb": {"total": s.get("total_weight_lb"), "fabrication_ready": s.get("fabrication_ready_weight_lb"),
                          "withheld": s.get("withheld_weight_lb")},
        })
    rows = _read_csv(run_dir / "barlist.csv")

    def has_cut(r):
        return bool(str(r.get("CutLengthFinal") or "").strip() or str(r.get("CutLength") or "").strip())
    structures = sorted({f"{r.get('ElementType') or ''}: {r.get('ElementLabel') or r.get('LocationRef') or ''}".strip()
                         for r in _read_csv(run_dir / "structures.csv")})
    findings, questions = [], []
    for page in _read_json(run_dir / "cage_investigation.json") or []:
        for f in page.get("findings") or []:
            findings.append({k: f.get(k) for k in ("check", "severity", "field", "structure_ref", "statement",
                                                  "question", "evidence")})
        questions += page.get("questions") or []
    review = [{k: it.get(k) for k in ("structure_ref", "status", "plan_code", "approval_ready",
                                      "investigation_questions") if k in it}
              for it in (_read_json(run_dir / "engine_review.json") or []) if isinstance(it, dict)]
    return {
        "structures_identified": structures,
        "barlist_structures": sorted({str(r.get("StructureRef") or r.get("StructureLabel") or "") for r in rows} - {""}),
        "cages": cages,
        "barlist": {
            "rows": len(rows), "fabrication_ready": sum(1 for r in rows if has_cut(r)),
            "withheld": sum(1 for r in rows if not has_cut(r)),
            "with_evidence_text": sum(1 for r in rows if str(r.get("EvidenceText") or "").strip()),
            "with_bbox": sum(1 for r in rows if str(r.get("BBox") or "").strip() not in ("", "[]", "None")),
            "lines": [{k: r.get(k) for k in ("StructureRef", "BarMark", "BarSize", "Quantity", "Spacing", "BarShape",
                                             "BendChartType", "DimA", "DimB", "DimC", "DimG", "CutLengthFinal",
                                             "NeedsReviewReason", "EvidenceText", "BBox")} for r in rows],
        },
        "conflicts": [f for f in findings if f.get("severity") in ("impossible", "conflict")],
        "findings": findings,
        "questions": questions,
        "engine_review": review,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Determinism: the engine on the saved inputs gives the saved rows
# ─────────────────────────────────────────────────────────────────────────────

def _row_key(r: Dict[str, Any]) -> tuple:
    return (r.get("source_rule"), r.get("mark"), r.get("size"), r.get("qty"),
            None if r.get("length_in") is None else round(float(r["length_in"]), 3), r.get("shape"), r.get("bend_type"))


def reproduce(run_dir: Path) -> List[Dict[str, Any]]:
    """Per cage: re-run the Classic engine on its saved inputs; every saved
    engine row (one with a quantity) must come back identical."""
    import dataclasses
    from .cage_engine import run_classic_engine
    out = []
    for s in (_read_json(Path(run_dir) / "classic_barlist.json") or {}).get("structures") or []:
        tmpl_name = (s.get("engine") or {}).get("template") or "Circular Cage"
        template = None
        if tmpl_name.startswith("Rectangular"):
            from vistadetail.engine.templates.rectangular_cage import RectangularCageTemplate
            template = RectangularCageTemplate()
        try:
            rows, _ = run_classic_engine(dict(s.get("inputs") or {}), template)
            again = [_row_key(dataclasses.asdict(r)) for r in rows]
            err = None
        except Exception as exc:
            again, err = [], f"{type(exc).__name__}: {exc}"[:300]
        saved = [_row_key(b.get("row") or {}) for b in s.get("bars") or []
                 if (b.get("row") or {}).get("qty") is not None]
        pool = list(again)
        missing = []
        for k in saved:
            if k in pool:
                pool.remove(k)
            else:
                missing.append(k)
        out.append({"ref": s.get("structure_ref"), "template": tmpl_name, "saved_rows": len(saved),
                    "reproduced": not missing and err is None, "error": err,
                    "not_reproduced": [list(m) for m in missing]})
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Gold
# ─────────────────────────────────────────────────────────────────────────────

def gold_diff(run_dir: Path, gauntlet_case: Optional[Dict[str, Any]], vista_root: Path) -> Optional[Dict[str, Any]]:
    """The gauntlet scorer on this run's barlist.csv (same pairing, same field
    rules, same gold-confidence handling as the gauntlet). None without gold."""
    if not gauntlet_case:
        return None
    from benchmark.gauntlet import score as GS
    view = Path(run_dir) / "_gold_view"
    (view / "vista_out").mkdir(parents=True, exist_ok=True)
    src = Path(run_dir) / "barlist.csv"
    dst = view / "vista_out" / "barlist.csv"
    if src.exists():
        dst.write_bytes(src.read_bytes())
    elif dst.exists():
        dst.unlink()
    res = GS.score_case(gauntlet_case, view, Path(vista_root))
    quality = str(gauntlet_case.get("gold_quality") or "")
    provisional = not quality.startswith(("A_", "B_"))
    fams = []
    for f in res.get("families") or []:
        conf = f.get("confidence") or {}
        fields = f.get("fields") or {}
        sc = f.get("scoring") or {}
        wrong = [k for k, v in fields.items() if v == "WRONG" and sc.get(k) == "SCORABLE"]
        fams.append({
            "family_id": f.get("family_id"), "label": f.get("label"), "primary": f.get("primary"),
            "expected": f.get("expected"), "found": f.get("found"), "pro": f.get("vista"),
            "fields": fields,
            # differs on a field the gauntlet scores for this family
            "wrong": wrong,
            # the gold field was reviewed field-by-field (gold_confidence.json VERIFIED) — still only
            # as good as the case's gold quality, which is reported beside it
            "wrong_on_reviewed_field": [k for k in wrong if conf.get(k) == "VERIFIED"],
            # a confirmed error needs non-provisional gold (A_/B_ quality); provisional never counts
            "confirmed_wrong": [] if provisional else wrong,
            "unscored_diffs": [k for k, v in fields.items() if v == "WRONG" and k not in wrong],
            "evidence": f.get("evidence"),
        })
    return {"case_id": gauntlet_case.get("case_id"), "gold_quality": quality, "gold_provisional": provisional,
            "gold_source": res.get("gold_source"), "status": res.get("status"), "dims": res.get("dims"),
            "families": fams, "extras": res.get("extras") or [],
            "note": ("PROVISIONAL gold: every difference is a review item, not a verified error"
                     if provisional else "")}


# ─────────────────────────────────────────────────────────────────────────────
# Extraction vs calculation
# ─────────────────────────────────────────────────────────────────────────────

def failure_split(row: Dict[str, Any], trace: Dict[str, Any], definition: Dict[str, Any],
                  repro: List[Dict[str, Any]], gold: Optional[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Run-level split. Cross-provider attribution of gold differences is done
    in ``attribute_across_runs`` (it needs every provider's inputs)."""
    ext: List[Dict[str, Any]] = []
    calc: List[Dict[str, Any]] = []
    harness: List[Dict[str, Any]] = []
    notes: List[Dict[str, Any]] = []
    err = str(row.get("error") or "")
    if int(row.get("replay_misses") or 0) or "ReplayMiss" in err:
        # an offline replay whose recording does not answer every call the current
        # code makes: a limit of the recording, not a provider or engine failure
        harness.append({"kind": "replay_incomplete", "misses": int(row.get("replay_misses") or 0),
                        "detail": err[-200:]})
        if row.get("status") == "run_failed":
            return {"extraction": ext, "calculation": calc, "harness": harness, "notes": notes}
    for k, kind in (("call_errors", "model_call_error"), ("json_parse_failures", "invalid_json"),
                    ("truncated_calls", "truncated_output"), ("model_refusals", "model_refusal")):
        if int(row.get(k) or 0):
            ext.append({"kind": kind, "count": int(row[k])})
    if row.get("status") == "run_failed":
        model_side = int(row.get("call_errors") or 0) or "llm_providers" in err or "BudgetExceeded" in err
        (ext if model_side else calc).append({"kind": "pipeline_exception", "detail": err[-300:]})
    refused: Dict[str, Dict[str, int]] = {}
    for stage, rec in trace.items():
        for e in rec.get("errors") or []:
            kind = _refusal_kind(e["error"]) if stage == "cage_engine" else None
            if kind:
                # the engine refusing a read that lacks required facts, or whose facts
                # conflict: the intended gate, an extraction problem, never a calculation fault
                why = e["error"].split(": ", 2)[-1].strip()[:200]
                refused.setdefault(kind, {})[why] = refused.get(kind, {}).get(why, 0) + 1
            else:
                calc.append({"kind": "stage_exception", "stage": stage, "detail": e["error"]})
    for kind, whys in sorted(refused.items()):
        entry = {"kind": kind, "reads_refused": sum(whys.values()), "why": sorted(whys)}
        # partial reads refused but the cage still solved: a note; no cage at all: the
        # extraction failed to give the engine usable facts
        (notes if definition.get("cages") else ext).append(entry)
    for r in repro:
        if not r["reproduced"]:
            calc.append({"kind": "engine_not_reproducible", "cage": r["ref"],
                         "detail": r["error"] or f"{len(r['not_reproduced'])} saved row(s) not regenerated"})
    if int(row.get("unverified_cut_released") or 0):
        calc.append({"kind": "withholding_gate_leak", "count": int(row["unverified_cut_released"])})
    for c in definition.get("cages") or []:
        missing = [k for k in c["not_from_drawing"] if (c["inputs"].get(k) or {}).get("class") == "UNRESOLVED"]
        if missing:
            ext.append({"kind": "fact_not_established", "cage": c["ref"], "fields": missing})
    if gold and not definition.get("cages") and any(f["primary"] for f in gold["families"]):
        ext.append({"kind": "no_cage_read", "detail": "gold has cage families; no cage reached the engine"})
    if gold:
        for f in gold["families"]:
            if f["primary"] and not f["found"]:
                ext.append({"kind": "family_missing", "family": f["label"]})
    return {"extraction": ext, "calculation": calc, "harness": harness, "notes": notes}


def _driver_snapshot(cage: Dict[str, Any], role: str) -> Dict[str, Any]:
    return {k: (cage["inputs"][k]["value"], cage["inputs"][k]["class"])
            for k in _DRIVERS.get(role, ()) if k in cage["inputs"]}


def attribute_across_runs(runs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """For each gold family a run got wrong, compare the facts it extracted with
    every other run of the same case. Same facts give the same rows (the engine
    is deterministic), so:

    * another run got the family right from DIFFERENT facts -> extraction;
    * the facts the row is built on are not from the drawing -> extraction gap;
    * every run that built it from the SAME facts is wrong too -> rule / gold
      (calculation side, or the gold itself; never blamed on a provider);
    * otherwise undetermined.
    """
    out = []
    runs = [r for r in runs if (r.get("row") or {}).get("status") != "run_failed"]   # nothing PRO produced

    def effective_wrong(run, f) -> List[str]:
        """Fields wrong in the barlist, plus the engine's own length when the
        row is withheld (its cut length is blank, so the barlist diff cannot see it)."""
        if not f["found"]:
            return ["missing"]
        exp = f["expected"] or {}
        role = _guess_role(f)
        extra = (["length (engine, withheld)"] if not f["wrong"] and _engine_length_differs(
            _cage_for(run["definition"], exp.get("size"), role), role, exp) else [])
        return list(f["wrong"]) + extra

    for run in runs:
        gold = run.get("gold")
        if not gold:
            continue
        for f in gold["families"]:
            if not f["primary"]:
                continue
            wrong = effective_wrong(run, f)
            if not wrong:
                continue
            exp = f["expected"] or {}
            role = _guess_role(f)
            cage = _cage_for(run["definition"], exp.get("size"), role)
            snap = _driver_snapshot(cage, role) if cage else {}
            verdict, why = "undetermined", "no other run to compare"
            not_drawn = sorted(k for k, (_, cls) in snap.items() if cls in _NOT_FROM_DRAWING)
            same_wrong, right_diff = [], []
            for other in runs:
                if other is run or other["case"] != run["case"] or not other.get("gold"):
                    continue
                of = next((g for g in other["gold"]["families"] if g["family_id"] == f["family_id"]), None)
                oc = _cage_for(other["definition"], exp.get("size"), role)
                osnap = _driver_snapshot(oc, role) if oc else {}
                if of and not effective_wrong(other, of):
                    if osnap != snap:
                        right_diff.append(other["label"])
                elif osnap == snap and snap:
                    same_wrong.append(other["label"])
            if right_diff:
                verdict = "extraction"
                why = f"{', '.join(sorted(set(right_diff)))} got it right from different extracted facts"
            elif not_drawn:
                verdict = "extraction_gap"
                why = f"built on values not established from the drawing: {', '.join(not_drawn)}"
            elif same_wrong:
                verdict = "rule_or_gold"
                why = (f"same extracted facts as {', '.join(sorted(set(same_wrong)))}, same result; "
                       "the engine rule or the gold differs, not the provider")
            out.append({"model": run["model"], "case": run["case"], "repeat": run["repeat"],
                        "family": f["label"], "wrong": wrong, "confirmed_wrong": f["confirmed_wrong"],
                        "gold_quality": gold["gold_quality"], "verdict": verdict, "why": why,
                        "facts": {k: v for k, (v, _) in snap.items()}})
    return out


def _ft_in(v: Any) -> Optional[float]:
    from benchmark.gauntlet.common import parse_len
    try:
        return parse_len(v)
    except Exception:
        return None


def engine_length(cage: Optional[Dict[str, Any]], role: str, size: Optional[str]) -> Optional[Dict[str, Any]]:
    """The engine's own length for this family, released or not (a withheld
    row has no cut length in barlist.csv, so the barlist diff cannot see it)."""
    for fam in (cage or {}).get("families") or []:
        if fam["role"] == role and fam["size"] == size:
            return {"length": fam.get("length"), "length_in": fam.get("length_in"),
                    "released": bool(fam.get("fabrication_ready"))}
    return None


def _engine_length_differs(cage, role, exp) -> bool:
    e = engine_length(cage, role, exp.get("size"))
    want = _ft_in(exp.get("length")) if exp.get("length") else None
    return bool(e and want is not None and e["length_in"] is not None and abs(float(e["length_in"]) - want) > 0.5)


def _guess_role(f: Dict[str, Any]) -> str:
    t = f"{f.get('label') or ''} {(f.get('expected') or {}).get('shape') or ''}".lower()
    if any(w in t for w in ("spiral", "hoop", "tie", "ring", "stirrup")):
        return "transverse"
    if "brace" in t:
        return "brace"
    return "vertical"


def _cage_for(definition: Dict[str, Any], size: Optional[str], role: str) -> Optional[Dict[str, Any]]:
    for c in definition.get("cages") or []:
        if any(fam["role"] == role and fam["size"] == size for fam in c["families"]):
            return c
    cages = definition.get("cages") or []
    return cages[0] if len(cages) == 1 else None


def inspect_run(run_dir: Path, row: Dict[str, Any], trace: Dict[str, Any],
                gauntlet_case: Optional[Dict[str, Any]], vista_root: Path) -> Dict[str, Any]:
    """Write cage_definition.json / inspection.json for one run; return them."""
    run_dir = Path(run_dir)
    definition = cage_definition(run_dir)
    try:
        repro = reproduce(run_dir)
    except Exception as exc:
        repro = [{"ref": None, "template": None, "saved_rows": 0, "reproduced": False,
                  "error": f"{type(exc).__name__}: {exc}"[:300], "not_reproduced": []}]
    try:
        gold = gold_diff(run_dir, gauntlet_case, vista_root)
    except Exception as exc:
        gold = {"error": f"{type(exc).__name__}: {exc}"[:300], "families": [], "gold_quality": "",
                "gold_provisional": True}
    split = failure_split(row, trace, definition, repro, gold if gold and "error" not in gold else None)
    (run_dir / "stage_trace.json").write_text(json.dumps(trace, indent=2))
    (run_dir / "cage_definition.json").write_text(json.dumps(definition, indent=2, default=str))
    insp = {"stage_trace": trace, "reproducibility": repro, "gold": gold, "failures": split}
    (run_dir / "inspection.json").write_text(json.dumps(insp, indent=2, default=str))
    return {"definition": definition, **insp}


# ─────────────────────────────────────────────────────────────────────────────
# Side-by-side report (one per case, every provider run as a column)
# ─────────────────────────────────────────────────────────────────────────────

_ROLE_ORDER = ("vertical", "transverse", "brace", "other")


def _cell(v: Any) -> str:
    if v is None or v == "" or v == [] or v == {}:
        return "—"
    if isinstance(v, (list, tuple)):
        v = "<br>".join(_cell(x) for x in v)
    elif isinstance(v, dict):
        v = ", ".join(f"{k}={x}" for k, x in v.items())
    return str(v).replace("|", "\\|").replace("\n", " ")


def _table(header: List[str], rows: List[List[Any]]) -> List[str]:
    out = ["| " + " | ".join(_cell(h) for h in header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(_cell(c) for c in r) + " |" for r in rows]
    return out + [""]


def _fams(d: Dict[str, Any], role: str) -> List[Dict[str, Any]]:
    return [f for c in d.get("cages") or [] for f in c["families"] if f["role"] == role]


def _load_run(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    rd = Path(str(r.get("run_dir") or ""))
    d = _read_json(rd / "cage_definition.json")
    i = _read_json(rd / "inspection.json")
    if d is None or i is None:
        return None
    return {"label": f"{r['model']} r{r.get('repeat', 1)}", "model": r["model"], "case": r["case"],
            "repeat": r.get("repeat", 1), "row": r, "definition": d, **i}


def write_side_by_side(rows: List[Dict[str, Any]], out_dir: Path) -> Dict[str, Any]:
    """side_by_side/<case>.md + .json, failures.csv, attribution.csv."""
    runs = [x for x in (_load_run(r) for r in rows) if x]
    sbs = Path(out_dir) / "side_by_side"
    sbs.mkdir(parents=True, exist_ok=True)
    attribution = attribute_across_runs(runs)
    failures = [{"model": x["model"], "case": x["case"], "repeat": x["repeat"], "class": cls,
                 **{k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in e.items()}}
                for x in runs for cls in ("extraction", "calculation", "harness", "notes")
                for e in x["failures"].get(cls) or []]
    _csv(Path(out_dir) / "failures.csv", failures)
    _csv(Path(out_dir) / "attribution.csv",
         [{**a, "wrong": ",".join(a["wrong"]), "confirmed_wrong": ",".join(a["confirmed_wrong"]),
           "facts": json.dumps(a["facts"], default=str)} for a in attribution])
    for case in dict.fromkeys(x["case"] for x in runs):
        cr = [x for x in runs if x["case"] == case]
        (sbs / f"{case}.md").write_text(_case_markdown(case, cr, [a for a in attribution if a["case"] == case]))
        (sbs / f"{case}.json").write_text(json.dumps(
            {x["label"]: {"definition": x["definition"], "gold": x["gold"], "failures": x["failures"],
                          "reproducibility": x["reproducibility"], "stage_trace": x["stage_trace"]} for x in cr},
            indent=2, default=str))
    return {"attribution": attribution, "failures": failures}


def _csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    cols = list(dict.fromkeys(k for r in rows for k in r)) or ["none"]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def _case_markdown(case: str, cr: List[Dict[str, Any]], attribution: List[Dict[str, Any]]) -> str:
    H = ["", *[x["label"] for x in cr]]
    L: List[str] = [f"# {case}: what CNStruct PRO produced with each provider", ""]
    gold = next((x["gold"] for x in cr if x.get("gold")), None)
    if gold:
        L += [f"Gold: `{gold.get('case_id')}` quality **{gold.get('gold_quality')}**"
              + (f". {gold['note']}." if gold.get("note") else ""), ""]
    else:
        L += ["Gold: none for this case. Provider outputs are compared with each other only.", ""]

    def row(label, fn):
        return [label, *[fn(x) for x in cr]]

    L += ["## Run, pipeline stages and cost", ""]
    L += _table(H, [
        row("status", lambda x: x["row"].get("status")),
        row("PRO stages executed (calls)", lambda x: stage_summary(x["stage_trace"]).replace(" ", "<br>")),
        row("engine rows reproduced from saved inputs",
            lambda x: "n/a (no cage)" if not x["reproducibility"] else
            ("yes" if all(r["reproduced"] for r in x["reproducibility"]) else "NO")),
        row("model calls", lambda x: x["row"].get("calls")),
        row("invalid JSON / truncated / call errors", lambda x: f"{x['row'].get('json_parse_failures')} / "
            f"{x['row'].get('truncated_calls')} / {x['row'].get('call_errors')}"),
        row("cost $", lambda x: x["row"].get("cost_usd")),
        row("wall time s", lambda x: x["row"].get("wall_s")),
        row("latency s / call (mean, max)", lambda x: f"{x['row'].get('latency_mean_s')}, {x['row'].get('latency_max_s')}"),
    ])

    L += ["## Physical structures identified", ""]
    L += _table(H, [
        row("structures read", lambda x: x["definition"]["structures_identified"]),
        row("structures in barlist", lambda x: x["definition"]["barlist_structures"]),
        row("cages solved", lambda x: [f"{c['ref']} ({c['template']})" for c in x["definition"]["cages"]]),
    ])

    L += ["## Reinforcement families, bar sizes and quantities", ""]
    L += _table(H, [row(role, lambda x, role=role: [f"{f['size']} × {_cell(f['qty'])}" + (f" mk {f['mark']}" if f["mark"] else "")
                                                   for f in _fams(x["definition"], role)]) for role in _ROLE_ORDER]
                + [row("barlist rows (all structures)", lambda x: [
                    f"{r['BarSize']} × {r['Quantity'] or '?'} {r['BarShape'] or ''} ({r['StructureRef'] or ''})"
                    for r in x["definition"]["barlist"]["lines"]])])

    L += ["## Spacing zones", ""]
    L += _table(H, [row("transverse", lambda x: [f.get("spacing") for f in _fams(x["definition"], "transverse")])])

    L += ["## Shapes, hooks and lengths", ""]
    L += _table(H, [row(role, lambda x, role=role: [
        f"{f['shape']} bend {f['bend'] or '—'} · {f['length'] or 'no length'}"
        + (f" · legs {_cell(f['legs'])}" if f["legs"] else "") + (f" · {_cell(f['hooks'])}" if f["hooks"] else "")
        for f in _fams(x["definition"], role)]) for role in _ROLE_ORDER])

    fields = sorted({k for x in cr for c in x["definition"]["cages"] for k in c["inputs"]})
    if fields:
        def val(x, k):
            for c in x["definition"]["cages"]:
                if k in c["inputs"]:
                    v = c["inputs"][k]
                    return f"{v['value']} ({v['class']})"
            return None
        L += ["## Extracted cage facts (engine inputs) and their provenance", "",
              "⚠ = the runs that read this fact do not agree on its value (— = not read / no cage).", ""]
        def raw(x, k):
            for c in x["definition"]["cages"]:
                if k in c["inputs"]:
                    return json.dumps(c["inputs"][k]["value"], default=str)
            return None

        def flag(k):
            vals = {raw(x, k) for x in cr} - {None}
            return "⚠ " if len(vals) > 1 else ""
        L += _table(H, [[flag(k) + k, *[val(x, k) for x in cr]] for k in fields])

    L += ["## Drawing evidence and conflicts", ""]
    L += _table(H, [
        row("input provenance", lambda x: [c["provenance_counts"] for c in x["definition"]["cages"]]),
        row("not established from drawing", lambda x: [", ".join(c["not_from_drawing"]) for c in x["definition"]["cages"]]),
        row("barlist rows with evidence text / bbox", lambda x: f"{x['definition']['barlist']['with_evidence_text']} / "
            f"{x['definition']['barlist']['with_bbox']} of {x['definition']['barlist']['rows']}"),
        row("Investigator conflicts", lambda x: [f"{f['check']}: {f['statement']}" for f in x["definition"]["conflicts"]]),
        row("Investigator questions", lambda x: x["definition"]["questions"]),
    ])

    L += ["## Fabrication-ready vs withheld", ""]
    L += _table(H, [row(role, lambda x, role=role: [
        "ready" if f["fabrication_ready"] else f"withheld: {f['withheld'] or 'no qty'}"
        + (f" ({', '.join(f['withheld_fields'])})" if f["withheld_fields"] else "")
        for f in _fams(x["definition"], role)]) for role in _ROLE_ORDER]
        + [row("barlist rows ready / withheld", lambda x: f"{x['definition']['barlist']['fabrication_ready']} / "
               f"{x['definition']['barlist']['withheld']}"),
           row("engine review", lambda x: [f"{e.get('structure_ref')}: {e.get('status')}" for e in x["definition"]["engine_review"]])])

    if gold:
        L += ["## Differences from gold", "",
              f"Gold quality {gold.get('gold_quality')}. A cell lists fields PRO got differently on fields the gauntlet "
              "scores; `*` marks a field reviewed in gold_confidence.json. None of these is a confirmed error "
              "unless the gold is A_/B_ quality.", ""]
        fam_ids = [(f["family_id"], f["label"], f["expected"]) for f in gold["families"] if f["primary"]]

        def gcell(x, fid):
            g = x.get("gold") or {}
            f = next((f for f in g.get("families") or [] if f["family_id"] == fid), None)
            if not f:
                return "—"
            if not f["found"]:
                return "MISSING"
            exp = f["expected"] or {}
            role = _guess_role(f)
            el = engine_length(_cage_for(x["definition"], exp.get("size"), role), role, exp.get("size"))
            tail = ""
            if el and exp.get("length"):
                differs = _engine_length_differs(_cage_for(x["definition"], exp.get("size"), role), role, exp)
                tail = (f" · engine length {el['length']} {'≠' if differs else '='} {exp['length']}"
                        f" ({'released' if el['released'] else 'withheld'})")
            if not f["wrong"]:
                return "match" + tail
            p = f["pro"] or {}
            return "; ".join(f"{k}{'*' if k in f['wrong_on_reviewed_field'] else ''}: "
                             f"{_cell(p.get(k))} vs {_cell((f['expected'] or {}).get(k))}" for k in f["wrong"]) + tail
        L += _table(H, [[f"{lbl} (expected {_cell({k: e.get(k) for k in ('size', 'qty', 'shape', 'length') if e.get(k)})})",
                         *[gcell(x, fid) for x in cr]] for fid, lbl, e in fam_ids]
                    + [row("extra rows (not in gold)", lambda x: len((x.get("gold") or {}).get("extras") or []))])

    L += ["## Extraction failures vs deterministic calculation failures", ""]
    L += _table(H, [
        row("extraction", lambda x: [f"{e['kind']}: " + _cell({k: v for k, v in e.items() if k != 'kind'})
                                     for e in x["failures"]["extraction"]] or "none"),
        row("calculation", lambda x: [f"{e['kind']}: " + _cell({k: v for k, v in e.items() if k != 'kind'})
                                      for e in x["failures"]["calculation"]] or "none"),
        row("harness (not the provider)", lambda x: [f"{e['kind']}: {e.get('misses')} unanswered call(s)"
                                                    for e in x["failures"].get("harness") or []] or "none"),
        row("notes", lambda x: [f"{e['kind']}: " + _cell({k: v for k, v in e.items() if k != 'kind'})
                                for e in x["failures"].get("notes") or []] or "none"),
    ])
    if attribution:
        L += ["### Why each gold difference happened (compared across providers)", ""]
        L += _table(["run", "family", "fields", "verdict", "why"],
                    [[f"{a['model']} r{a['repeat']}", a["family"], ", ".join(a["wrong"]), a["verdict"], a["why"]]
                     for a in attribution])
    L += ["Files per run: `barlist.csv`, `classic_barlist.json`, `cage_definition.json`, `inspection.json`, "
          "`stage_trace.json`, `cage_investigation.json`, `debug/calls/` under `runs/<model>/<case>/r<k>/`.", ""]
    return "\n".join(L)
