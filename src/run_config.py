"""
Run-level configuration record — reproducibility for baseline experiments.

A regression number is only meaningful next to the configuration that produced
it. Most of the knobs below are environment variables read deep inside the
pipeline (prompt profile in llm_claude, region split in pipeline, two-pass in
bar_takeoff), so two runs of the same command can differ silently. This module
snapshots them into one artifact written beside the outputs.

Purely observational: it reads configuration, never sets it, and no default
anywhere changes because this module exists.

Written to ``<out_dir>/debug/run_config.json``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

RUN_CONFIG_VERSION = "run_config_v1"

# Default must mirror bar_takeoff._TWO_PASS_ENABLED / pipeline's split_mode /
# llm_claude's prompt profile. Kept as literals so importing this module never
# drags in the pipeline (and so a mismatch shows up in review, not at runtime).
_FALSEY = {"0", "false", "no"}


def _git_info(repo_root: Optional[Path] = None) -> Dict[str, Any]:
    """Best-effort git identity. Returns nulls outside a repo rather than raising."""
    root = str(repo_root or Path(__file__).resolve().parent.parent)
    def _run(*args: str) -> Optional[str]:
        try:
            out = subprocess.run(
                ["git", *args], cwd=root, capture_output=True, text=True, timeout=5,
            )
            return out.stdout.strip() if out.returncode == 0 else None
        except Exception:
            return None

    commit = _run("rev-parse", "HEAD")
    status = _run("status", "--porcelain")
    return {
        "commit": commit,
        "branch": _run("rev-parse", "--abbrev-ref", "HEAD"),
        # A dirty tree means the commit alone does not identify the code that ran.
        "dirty": bool(status) if status is not None else None,
    }


def _file_digest(path: Path) -> Dict[str, Any]:
    """sha256 + size for a corpus/manifest file, or existence=False."""
    try:
        if not path.is_file():
            return {"path": str(path), "exists": False, "sha256": None, "bytes": None, "lines": None}
        raw = path.read_bytes()
        return {
            "path": str(path),
            "exists": True,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
            "lines": raw.count(b"\n"),
        }
    except Exception as exc:
        logger.debug("run_config: could not digest %s: %s", path, exc)
        return {"path": str(path), "exists": False, "sha256": None, "bytes": None, "lines": None}


def _env(name: str, default: str) -> Dict[str, Any]:
    """Record both what was set and what took effect."""
    raw = os.getenv(name)
    return {"env": name, "raw": raw, "effective": (raw if raw is not None else default)}


def collect_run_config(
    *,
    model: str,
    pdf: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    job_id: Optional[str] = None,
    dpi: Optional[int] = None,
    ocr: Optional[bool] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build the configuration snapshot for one pipeline run."""
    corpus_path = Path(
        str(os.getenv("VISTA_MEMORY_CORPUS_PATH", "")).strip()
        or "out/retrieval/structure_archetype_corpus.jsonl"
    )
    two_pass_raw = os.getenv("VISTA_TWO_PASS")
    exact_cache_raw = os.getenv("VISTA_LLM_EXACT_CACHE")

    cfg: Dict[str, Any] = {
        "version": RUN_CONFIG_VERSION,
        "recorded_at": datetime.now().isoformat(),
        "job_id": job_id,
        "pdf": str(pdf) if pdf else None,
        "out_dir": str(out_dir) if out_dir else None,

        # ── model ────────────────────────────────────────────────────────────
        "model": model,
        "provider": _env("VISTA_LLM_PROVIDER", "claude"),

        # ── prompt / routing ─────────────────────────────────────────────────
        "prompt_profile": _env("VISTA_PROMPT_PROFILE", "stable"),
        "region_split": _env("VISTA_ENABLE_REGION_SPLIT", "auto"),
        "two_pass": {
            **_env("VISTA_TWO_PASS", "1"),
            "enabled": str(two_pass_raw if two_pass_raw is not None else "1").strip() not in _FALSEY,
        },

        # ── retrieval ────────────────────────────────────────────────────────
        "retrieval_corpus": _file_digest(corpus_path),

        # ── caching ──────────────────────────────────────────────────────────
        # The single most dangerous setting for a baseline: a warm cache serves
        # responses recorded under an older prompt or model.
        "exact_cache": {
            **_env("VISTA_LLM_EXACT_CACHE", "1"),
            "enabled": str(exact_cache_raw if exact_cache_raw is not None else "1").strip().lower() not in _FALSEY,
            "dir": os.getenv("VISTA_LLM_CACHE_DIR", "out/llm_exact_cache"),
        },
        "debug_save_images": _env("VISTA_DEBUG_SAVE_IMAGES", "1"),
        "token_budget": _env("CNSTRUCT_TOKEN_BUDGET_PER_JOB", ""),

        # ── render ───────────────────────────────────────────────────────────
        "dpi": dpi,
        "ocr": ocr,
        "ocr_engine": _env("VISTA_OCR_ENGINE", "tesseract"),

        # ── code identity ────────────────────────────────────────────────────
        "git": _git_info(),
    }
    if extra:
        cfg["extra"] = extra
    return cfg


def write_run_config(out_dir: Path, config: Dict[str, Any]) -> Optional[Path]:
    """Write the snapshot to <out_dir>/debug/run_config.json. Never fatal."""
    try:
        target = Path(out_dir) / "debug" / "run_config.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(config, indent=2), encoding="utf-8")
        return target
    except Exception as exc:
        logger.warning("Could not write run_config.json (non-fatal): %s", exc)
        return None
