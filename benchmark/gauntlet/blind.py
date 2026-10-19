"""LA4525 FULL-PLAN DETAILER TEST — blind input / grading truth separation.

Layout (created by `python -m gauntlet.run --init-blind LA4525`):
  benchmark/blind/LA4525/
      blind_manifest.json     BLIND INPUT register: what a detailer legitimately has at job
                              start (contract civil/structural sheets, referenced standard
                              plans, specs, addenda available at bid). sha256 per file.
      inputs/                 the blind input PDFs (put them here)
  benchmark/grading_vault/LA4525/
      grading_manifest.json   GRADING TRUTH register: placing drawings, P-sheets, revisions,
                              release barlists, bend diagrams, estimator/detailer corrections,
                              our prior LA4525 knowledge (topology fixture, workflow notes).
      truth/                  grading documents (sealed during the blind run)
      grading_key.json        structure/family answer key (authored from grading truth)

Enforcement during a blind run (all recorded in the run's blind_audit.json):
  1. Inputs are copied into the run dir under NEUTRAL names (doc01.pdf, ...) so no
     filename ("P1", "R1", "placing", "barlist") reaches the solver.
  2. Retrieval corpus = EMPTY file (no memory of any prior job).
  3. Exact-response cache = fresh per-run dir (no replay of anything seen before).
  4. Correction capture = run-private dir.
  5. A Python audit hook watches every open()/os.listdir/os.scandir in the solver process;
     any access to the grading vault, to registered grading-truth hashes' paths, to
     known prior-knowledge files, or to LA4525 release lists ABORTS the run.
  6. Preflight scans solver-reachable sources (src/, vistadetail/, prompts, corpus,
     correction bank) for LA4525 identifiers and refuses to start if any are found.
  7. The grader refuses to read the vault until run.json records blind_completed_at.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, List

from .common import BENCH, VISTA, now_utc, read_json, sha256_file, write_json

BLIND_ROOT = BENCH / "blind"
VAULT_ROOT = BENCH / "grading_vault"

# Known prior-knowledge / answer-bearing locations for LA4525 (grading knowledge, never solving knowledge)
PRIOR_KNOWLEDGE = [
    "tests/fixtures/la4525_headwall_topology.json",
    "tests/test_topology_la4525_slice.py",
    "data/gold/box_fullplan_examples/LA4525 SCHOLL CYN",
    "data/training/box_v1/images/LA4525_SCHOLL_CYN",
]
EXTERNAL_PRIOR = ["BoxJobs/_cache"]   # relative to VistaSteel/ (miner caches of release lists)
LEAK_PATTERNS = [r"LA\s*-?\s*4525", r"SCHOLL", r"Scholl\s+C(an)?y(o)?n"]


def init(job: str) -> Dict[str, str]:
    b, v = BLIND_ROOT / job, VAULT_ROOT / job
    (b / "inputs").mkdir(parents=True, exist_ok=True)
    (v / "truth").mkdir(parents=True, exist_ok=True)
    if not (b / "blind_manifest.json").exists():
        write_json(b / "blind_manifest.json", {
            "job": job, "schema": "gauntlet.blind_manifest.v1",
            "rule": "ONLY documents a detailer legitimately has when starting the job. Nothing released, revised, placed, or listed by Vista.",
            "required_categories": ["contract civil sheets", "contract structural sheets", "referenced standard plans (Caltrans / LACDPW)",
                                    "specifications / general notes", "addenda / RFIs available before detailing"],
            "documents": []})
    if not (v / "grading_manifest.json").exists():
        write_json(v / "grading_manifest.json", {
            "job": job, "schema": "gauntlet.grading_manifest.v1",
            "rule": "Sealed during the blind run. Unlocked only for scoring after blind_completed_at is recorded.",
            "categories": ["placing drawings / P-sheets", "revisions (R1...)", "release barlists", "bend diagrams",
                           "estimator / detailer corrections", "submittal package", "prior knowledge (fixtures, notes)"],
            "documents": [], "prior_knowledge_paths": PRIOR_KNOWLEDGE + [f"../{p}" for p in EXTERNAL_PRIOR]})
    if not (v / "grading_key.json").exists():
        write_json(v / "grading_key.json", GRADING_KEY_TEMPLATE)
    return {"blind": str(b), "vault": str(v)}


def register(job: str, kind: str) -> Dict[str, Any]:
    """Hash every file under inputs/ (kind='blind') or truth/ (kind='grading') into its manifest."""
    if kind == "blind":
        root, man = BLIND_ROOT / job / "inputs", BLIND_ROOT / job / "blind_manifest.json"
    else:
        root, man = VAULT_ROOT / job / "truth", VAULT_ROOT / job / "grading_manifest.json"
    m = read_json(man) or {}
    m["documents"] = [{"path": p.relative_to(root).as_posix(), "sha256": sha256_file(p), "bytes": p.stat().st_size}
                      for p in sorted(root.rglob("*")) if p.is_file()]
    m["registered_at"] = now_utc().isoformat()
    write_json(man, m)
    return m


def preflight(job: str) -> Dict[str, Any]:
    """Refuse a blind run if solver-reachable material mentions the job, if inputs overlap
    grading truth, or if inputs are missing."""
    problems: List[str] = []
    rx = re.compile("|".join(LEAK_PATTERNS), re.I)
    scan_roots = [VISTA / "src", VISTA / "vistadetail"]
    hits = []
    for root in scan_roots:
        for p in root.rglob("*"):
            if p.is_file() and p.suffix in (".py", ".txt", ".json", ".md", ".jsonl", ".yaml", ".yml"):
                try:
                    if rx.search(p.read_text(errors="ignore")):
                        hits.append(str(p.relative_to(VISTA)))
                except Exception:
                    pass
    for extra in (VISTA / "out/retrieval/structure_archetype_corpus.jsonl", VISTA / "data/corrections/bank.jsonl"):
        if extra.exists() and rx.search(extra.read_text(errors="ignore")):
            hits.append(str(extra.relative_to(VISTA)) + " (not used: blind run swaps in empty/private copies)")
    hard = [h for h in hits if "not used" not in h]
    if hard:
        problems.append(f"solver-reachable files mention {job}: {hard[:10]}")
    bm = read_json(BLIND_ROOT / job / "blind_manifest.json") or {}
    gm = read_json(VAULT_ROOT / job / "grading_manifest.json") or {}
    if not bm.get("documents"):
        problems.append("no BLIND INPUT documents registered (benchmark/blind/%s/inputs/ is empty)" % job)
    overlap = {d["sha256"] for d in bm.get("documents", [])} & {d["sha256"] for d in gm.get("documents", [])}
    if overlap:
        problems.append(f"{len(overlap)} file(s) appear in BOTH blind input and grading truth")
    for d in bm.get("documents", []):
        if re.search(r"(^|[^a-z])(p\d+|r\d+|placing|barlist|bar list|release|submittal|bend)", d["path"].lower()):
            problems.append(f"blind input filename looks answer-bearing: {d['path']}")
    return {"ok": not problems, "problems": problems, "mentions": hits}


def forbidden_paths(job: str) -> List[str]:
    out = [str((VAULT_ROOT).resolve())]
    out += [str((VISTA / p).resolve()) for p in PRIOR_KNOWLEDGE]
    out += [str((VISTA.parent / p).resolve()) for p in EXTERNAL_PRIOR]
    return out


@contextmanager
def guard(job: str, audit_log: List[Dict[str, Any]]):
    """Audit hook: any open/listdir of grading truth or prior knowledge aborts the run."""
    forbid = forbidden_paths(job)
    rx = re.compile("|".join(LEAK_PATTERNS), re.I)
    active = {"on": True}

    def hook(event, args):
        if not active["on"] or event not in ("open", "os.listdir", "os.scandir", "glob.glob"):
            return
        try:
            p = args[0]
            if isinstance(p, int) or p is None:
                return
            sp = os.path.abspath(os.fsdecode(p))
        except Exception:
            return
        if any(sp.startswith(f) for f in forbid) or rx.search(os.path.basename(sp)):
            audit_log.append({"event": event, "path": sp, "at": now_utc().isoformat()})
            raise PermissionError(f"BLIND VIOLATION: solver touched grading truth: {sp}")

    sys.addaudithook(hook)   # cannot be removed; deactivated via flag after the run
    try:
        yield
    finally:
        active["on"] = False


def stage_inputs(job: str, run_case_dir: Path) -> Dict[str, Any]:
    """Copy blind inputs under neutral names; return the private mapping (kept out of the solver)."""
    bm = read_json(BLIND_ROOT / job / "blind_manifest.json") or {}
    dst = run_case_dir / "blind_inputs"
    dst.mkdir(parents=True, exist_ok=True)
    mapping = {}
    for i, d in enumerate(bm.get("documents", []), 1):
        src = BLIND_ROOT / job / "inputs" / d["path"]
        name = f"doc{i:02d}{src.suffix.lower()}"
        shutil.copy2(src, dst / name)
        mapping[name] = {"original": d["path"], "sha256": d["sha256"]}
    write_json(run_case_dir / "blind_mapping.PRIVATE.json", mapping)
    return mapping


def prepare_blind_pdf(job: str, run_case_dir: Path):
    """Neutral-name copies, merged into one PDF for the single-PDF Vista pipeline.
    The solver sees only blind_inputs/combined.pdf (pages in manifest order)."""
    import pymupdf
    mapping = stage_inputs(job, run_case_dir)
    out = pymupdf.open()
    for name in sorted(mapping):
        if name.endswith(".pdf"):
            with pymupdf.open(run_case_dir / "blind_inputs" / name) as d:
                out.insert_pdf(d)
    dst = run_case_dir / "blind_inputs" / "combined.pdf"
    out.save(dst)
    return dst, mapping


def can_grade(run_json: Dict[str, Any]) -> bool:
    return bool(run_json.get("blind_completed_at"))


GRADING_KEY_TEMPLATE: Dict[str, Any] = {
    "schema": "gauntlet.la4525_grading_key.v1",
    "status": "TEMPLATE — author from GRADING TRUTH only; never from or into solver code",
    "workflow": ["Contract Plans", "Structures Found", "Relevant Views Connected", "Reinforcement Families Reconstructed",
                 "Engineering", "Fabrication Pieces", "Final Barlist", "Human Review Required"],
    "structures": [
        {"structure_id": "S1", "name": "e.g. Headwall", "sheets": ["contract sheet ids"], "views": ["plan", "section A-A", "detail 3"],
         "families": [{"family_id": "S1-F1", "description": "", "mark": "", "mark_derivable_from_blind_input": False,
                       "size": "", "spacing": "", "face": "", "mat": "", "direction": "", "shape": "", "bend_type": "",
                       "legs": {}, "hooks": "", "qty": None, "cut_length": "", "opening_or_penetration": False,
                       "support_steel": False, "expected_uncertain": False, "uncertainty_reason": "",
                       "truth_source": "grading document + location"}]}],
    "final_barlist_truth": {"source": "release barlist rows (grading vault)", "rows": []},
    "scorecard_dimensions": ["structures_found", "sheet_relationships", "plan_section_detail_relationships",
                             "families_found", "marks_where_derivable", "size_spacing", "face_mat_direction",
                             "topology_shape", "bends_legs_hooks", "quantities", "cut_lengths", "openings_penetrations",
                             "support_steel", "evidence_provenance", "uncertainty_correctly_identified",
                             "hallucinated_reinforcement", "final_barlist_correctness", "human_decisions_required"],
}
