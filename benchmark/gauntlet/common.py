"""Paths, hashing, git identity, run ids, length parsing. No production imports."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

BENCH = Path(__file__).resolve().parent.parent          # VistaProgram/benchmark
VISTA = BENCH.parent                                    # VistaProgram
CNSTRUCT = Path(os.environ.get("CNSTRUCT_REPO", VISTA.parent / "RebarGenerator"))
GAUNTLET_DIR = BENCH / "gauntlet"


def manifest_path() -> Path:
    """The gauntlet case manifest to use.

    manifest.json (in git) is the public manifest: the G06/G07 entries are
    sanitized (no drawing facts, inputs or answer-bearing caveats) and marked
    as requiring private local fixtures. manifest.private.json (gitignored,
    kept locally and in the private backup) is the complete, original manifest;
    when it is present it is used unchanged, so local runs, scores and frozen
    hashes are exactly what they were before the split.
    """
    private = GAUNTLET_DIR / "manifest.private.json"
    return private if private.exists() else GAUNTLET_DIR / "manifest.json"
RUNS = BENCH / "gauntlet_runs"                          # append-only run store
HISTORY = RUNS / "history.jsonl"                        # one line per run, never rewritten
DASHBOARD = BENCH / "ALL_TESTS_AND_ANSWERS.html"

if str(VISTA) not in sys.path:
    sys.path.insert(0, str(VISTA))
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def new_run_id(tag: str) -> str:
    return f"{now_utc().strftime('%Y%m%dT%H%M%SZ')}_{re.sub(r'[^A-Za-z0-9_.-]+', '-', tag)}"


def sha256_file(p: Path) -> Optional[str]:
    try:
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()
    except Exception:
        return None


def hash_tree(root: Path, patterns: Iterable[str] = ("**/*",), exclude: Iterable[str] = ()) -> Dict[str, Any]:
    """sha256 per file + one combined digest. Deterministic order."""
    root = Path(root)
    files = {}
    for pat in patterns:
        for p in sorted(root.glob(pat)):
            if not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            if any(x in rel for x in exclude) or "__pycache__" in rel:
                continue
            files[rel] = sha256_file(p)
    combined = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return {"root": str(root), "n_files": len(files), "combined_sha256": combined, "files": files}


def git_info(repo: Path) -> Dict[str, Any]:
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")

    def g(*a):
        try:
            r = subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, timeout=20, env=env)
            return r.stdout.strip() if r.returncode == 0 else None
        except Exception:
            return None
    tracked_dirty = g("status", "--porcelain", "--untracked-files=no")
    prod_dirty = g("status", "--porcelain", "--untracked-files=no", "--", "src", "vistadetail", "tests")
    return {"repo": str(repo), "sha": g("rev-parse", "HEAD"), "short": g("rev-parse", "--short", "HEAD"),
            "branch": g("rev-parse", "--abbrev-ref", "HEAD"), "subject": g("log", "-1", "--format=%s"),
            "tracked_dirty": bool(tracked_dirty), "tracked_dirty_files": (tracked_dirty or "").splitlines()[:50],
            "production_code_dirty": bool(prod_dirty)}


def write_json(p: Path, obj: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=1, default=str, sort_keys=False))


def read_json(p: Path, default=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return default


_FT_IN = re.compile(r"^\s*(\d+)\s*(?:'|ft|-)\s*-?\s*(\d+(?:\.\d+)?)?\s*(?:(\d+)/(\d+)|([¼½¾]))?\s*(?:\"|in)?\s*$")
_FRAC = {"¼": 0.25, "½": 0.5, "¾": 0.75}


def parse_len(v) -> Optional[float]:
    """'11'-0\"', '11-0', '9-0½', '2-8¼', 132, '132in' -> inches."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("’", "'").replace("”", '"').replace("′", "'").replace("″", '"')
    m = _FT_IN.match(s)
    if m:
        ft, inch, n, d, uni = m.groups()
        val = int(ft) * 12 + float(inch or 0)
        if n and d:
            val += float(n) / float(d)
        if uni:
            val += _FRAC[uni]
        return val
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:in|\")?", s)
    return float(m.group(1)) if m else None


def fmt_len(v: Optional[float]) -> str:
    if v is None:
        return "—"
    ft, inch = divmod(round(v * 8) / 8, 12)
    i = int(inch) if float(inch).is_integer() else inch
    return f"{int(ft)}'-{i}\""


# ── Contract-checked template inputs (2026-10-23) ─────────────────────────────
INPUT_MISSING = "INPUT_MISSING"


def contract_inputs(solver, given):
    """For a VistaTemplateSolver with a required-input contract (`_required_inputs`,
    e.g. the Classic Slab on Grade engine), check manifest inputs exactly as production
    does: no template-default pre-fill. Returns (ok, unknown_names, missing_names).
    Unknown names (e.g. retired 'pad_length_ft') are never silently ignored."""
    t = solver._template_cls()
    fields = {f.name: f for f in t.inputs}
    given = dict(given or {})
    unknown = sorted(k for k in given if k not in fields and k not in solver._dim_aliases)
    provided = {solver._dim_aliases.get(k, k) for k, v in given.items() if v is not None}
    missing = sorted(n for n in solver._required_inputs if n not in provided)
    for name, f in fields.items():
        if name in provided or name in missing:
            continue
        flag = (name.startswith(("has_", "is_", "use_")) or name == "num_structures"
                or name in solver._default_ok or getattr(f, "optional", False))
        if f.dtype in (float, int) and not flag:
            missing.append(name)
        elif f.default is None and not getattr(f, "optional", False):
            missing.append(name)
    ok = not unknown and not missing and solver._resolve_inputs(given) is not None
    return ok, unknown, sorted(missing)


# Cage engines publish their contract as module constants (REQUIRED_FIELDS /
# TEMPLATE_FIELDS) instead of a vistadetail template; extra keys each contract reads.
_CAGE_CONTRACTS = {"CAGE_DRILLED_PIER": ("src.cage_engine", ("has_confinement_zone",)),
                   "CAGE_RECTANGULAR": ("src.rect_cage_engine", ())}


def cage_contract(plan_code):
    """(accepted input names, required names) of a cage engine, or None for other plans.
    Read from the engine module itself so the harness cannot drift from the engine."""
    entry = _CAGE_CONTRACTS.get(plan_code)
    if entry is None:
        return None
    import importlib
    mod = importlib.import_module(entry[0])
    return tuple(mod.TEMPLATE_FIELDS) + entry[1], tuple(mod.REQUIRED_FIELDS)


# Provenance metadata both cage contracts read from their dims (src.cage_engine /
# src.rect_cage_engine build_*contract and src.dimension_authority.apply_authority).
# A curated fixture may pass these so the engine records a fact's authority
# (e.g. a MARKUP length) or a missing governing detail instead of running it as
# an unattributed legacy input. They never change a value the engine computes.
CAGE_CONTRACT_METADATA = ("_authority", "_candidates", "_provenance", "_evidence", "_governing", "_ambiguities")
# Reviewer decisions grant governance (accept a markup, verify an approval). The
# dispatcher strips them from solver dims and takes them only from an authorized
# reviewer, so a fixture carrying them would look approved while production
# ignores them: refused as unknown inputs, never passed through.
CAGE_REVIEWER_KEYS = ("_accepted", "_verified_approvals")


def refusal_missing(reason: str):
    """Field names out of an engine contract refusal ('... required facts missing: [...]')."""
    import ast
    import re
    m = re.search(r"required facts missing: (\[.*?\])", reason or "")
    try:
        return sorted(ast.literal_eval(m.group(1))) if m else []
    except (ValueError, SyntaxError):
        return []


def has_input_contract(solver) -> bool:
    return bool(getattr(solver, "_required_inputs", None)) and hasattr(solver, "_template_cls")
