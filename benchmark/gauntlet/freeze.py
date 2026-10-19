"""Freeze record: everything needed to say exactly what a run measured."""
from __future__ import annotations

import os
import platform
import sys
from pathlib import Path
from typing import Any, Dict

from . import GAUNTLET_VERSION, RESULT_SCHEMA
from .common import BENCH, CNSTRUCT, GAUNTLET_DIR, VISTA, git_info, hash_tree, manifest_path, now_utc, sha256_file

# Deployed Vista configuration as shipped at the frozen commit (src/llm_claude.py,
# src/pipeline.py defaults). Recorded, never changed by the benchmark.
DEPLOYED_MODEL_CONFIG = {
    "label": "deployed",
    "model": "claude-sonnet-4-5-20250929",
    "effort": None,
    "temperature": 0.0,
    "max_tokens": "per call site (900-4096)",
    "client": "src.llm_claude.ClaudeExtractor (unmodified)",
}


def _pkg_version(name: str):
    try:
        import importlib.metadata as md
        return md.version(name)
    except Exception:
        return None


def freeze(model_config: Dict[str, Any] | None = None, cache_config: Dict[str, Any] | None = None,
           extra: Dict[str, Any] | None = None) -> Dict[str, Any]:
    corpus = VISTA / "out/retrieval/structure_archetype_corpus.jsonl"
    rec = {
        "gauntlet_version": GAUNTLET_VERSION,
        "result_schema": RESULT_SCHEMA,
        "frozen_at_utc": now_utc().isoformat(),
        "vista": git_info(VISTA),
        "rebargenerator": git_info(CNSTRUCT),
        "hashes": {
            "gauntlet_manifest": sha256_file(manifest_path()),
            "gauntlet_gold": hash_tree(GAUNTLET_DIR / "gold", ("*.json",)),
            "benchmark_gold": hash_tree(BENCH / "gold", ("*.json",)),
            "benchmark_expected": hash_tree(BENCH / "expected", ("*.json",)),
            "benchmark_rules": hash_tree(BENCH / "rules", ("*.json",)),
            "pairing_manifest": sha256_file(BENCH / "pairing_manifest.json"),
            "gold_csvs": hash_tree(VISTA / "data/gold", ("barlistexpected/*.csv", "labeled20/*.csv")),
            "benchmark_code": hash_tree(BENCH, ("vbench/*.py", "gauntlet/*.py")),
            "gauntlet_gold_confidence": sha256_file(GAUNTLET_DIR / "gold_confidence.json"),
            "production_code": hash_tree(VISTA, ("src/*.py", "src/**/*.py", "vistadetail/**/*.py")),
            "retrieval_corpus_production": sha256_file(corpus),
        },
        "model_config": model_config or {"VISTA_E2E": DEPLOYED_MODEL_CONFIG},
        "cache_config": cache_config or {},
        "environment": {"python": sys.version.split()[0], "platform": platform.platform(),
                        "anthropic_sdk": _pkg_version("anthropic"), "pymupdf": _pkg_version("pymupdf"),
                        "env_overrides": {k: os.environ.get(k) for k in sorted(os.environ)
                                          if k.startswith(("VISTA_", "CNSTRUCT_"))}},
    }
    if extra:
        rec.update(extra)
    return rec
