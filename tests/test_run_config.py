"""
Tests for the run-level configuration record (src/run_config.py).

A regression number without its configuration is not reproducible: prompt
profile, region split, two-pass and the exact cache are all environment
variables read deep in the pipeline, so two runs of the same command can differ
silently. This artifact pins them.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from src.run_config import RUN_CONFIG_VERSION, collect_run_config, write_run_config


REQUIRED_TOP_LEVEL = [
    "version", "recorded_at", "model", "prompt_profile", "region_split",
    "two_pass", "retrieval_corpus", "exact_cache", "git",
]


def test_records_every_required_key():
    cfg = collect_run_config(model="claude-sonnet-4-5-20250929")
    missing = [k for k in REQUIRED_TOP_LEVEL if k not in cfg]
    assert not missing, f"run config missing {missing}"
    assert cfg["version"] == RUN_CONFIG_VERSION
    assert cfg["model"] == "claude-sonnet-4-5-20250929"


def test_env_overrides_are_captured(monkeypatch):
    monkeypatch.setenv("VISTA_PROMPT_PROFILE", "latest")
    monkeypatch.setenv("VISTA_ENABLE_REGION_SPLIT", "1")
    monkeypatch.setenv("VISTA_TWO_PASS", "0")
    monkeypatch.setenv("VISTA_LLM_EXACT_CACHE", "0")

    cfg = collect_run_config(model="m")
    assert cfg["prompt_profile"]["effective"] == "latest"
    assert cfg["region_split"]["effective"] == "1"
    assert cfg["two_pass"]["enabled"] is False
    assert cfg["exact_cache"]["enabled"] is False


def test_defaults_are_reported_when_env_is_unset(monkeypatch):
    for var in ("VISTA_PROMPT_PROFILE", "VISTA_ENABLE_REGION_SPLIT",
                "VISTA_TWO_PASS", "VISTA_LLM_EXACT_CACHE"):
        monkeypatch.delenv(var, raising=False)

    cfg = collect_run_config(model="m")
    # These mirror the live defaults; a drift here means the snapshot lies.
    assert cfg["prompt_profile"]["effective"] == "stable"
    assert cfg["prompt_profile"]["raw"] is None
    assert cfg["region_split"]["effective"] == "auto"
    assert cfg["two_pass"]["enabled"] is True
    assert cfg["exact_cache"]["enabled"] is True


@pytest.mark.parametrize("value,expected", [
    ("0", False), ("false", False), ("no", False), ("FALSE", False),
    ("1", True), ("true", True), ("anything", True),
])
def test_exact_cache_truthiness_matches_the_extractor(monkeypatch, value, expected):
    monkeypatch.setenv("VISTA_LLM_EXACT_CACHE", value)
    assert collect_run_config(model="m")["exact_cache"]["enabled"] is expected


def test_retrieval_corpus_is_hashed(monkeypatch, tmp_path):
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text('{"a": 1}\n{"b": 2}\n')
    monkeypatch.setenv("VISTA_MEMORY_CORPUS_PATH", str(corpus))

    rc = collect_run_config(model="m")["retrieval_corpus"]
    assert rc["exists"] is True
    assert rc["sha256"] == hashlib.sha256(corpus.read_bytes()).hexdigest()
    assert rc["lines"] == 2
    assert rc["path"] == str(corpus)


def test_missing_corpus_is_reported_not_raised(monkeypatch, tmp_path):
    monkeypatch.setenv("VISTA_MEMORY_CORPUS_PATH", str(tmp_path / "nope.jsonl"))
    rc = collect_run_config(model="m")["retrieval_corpus"]
    assert rc["exists"] is False
    assert rc["sha256"] is None


def test_corpus_hash_changes_when_corpus_changes(monkeypatch, tmp_path):
    corpus = tmp_path / "c.jsonl"
    monkeypatch.setenv("VISTA_MEMORY_CORPUS_PATH", str(corpus))
    corpus.write_text('{"a": 1}\n')
    first = collect_run_config(model="m")["retrieval_corpus"]["sha256"]
    corpus.write_text('{"a": 2}\n')
    assert collect_run_config(model="m")["retrieval_corpus"]["sha256"] != first


def test_git_info_is_present_in_this_repo():
    git = collect_run_config(model="m")["git"]
    assert set(git) == {"commit", "branch", "dirty"}
    if git["commit"] is not None:
        assert len(git["commit"]) == 40
        assert isinstance(git["dirty"], bool)


def test_write_creates_the_artifact(tmp_path):
    cfg = collect_run_config(model="m", out_dir=tmp_path, job_id="J1")
    path = write_run_config(tmp_path, cfg)
    assert path == tmp_path / "debug" / "run_config.json"
    assert json.loads(path.read_text())["job_id"] == "J1"


def test_write_is_non_fatal_on_bad_path(tmp_path):
    blocker = tmp_path / "blocked"
    blocker.write_text("i am a file, not a directory")
    assert write_run_config(blocker, {"a": 1}) is None


def test_config_is_json_serializable():
    json.dumps(collect_run_config(model="m", extra={"pages_filter": None}))


def test_collect_does_not_mutate_environment(monkeypatch):
    monkeypatch.delenv("VISTA_TWO_PASS", raising=False)
    collect_run_config(model="m")
    import os
    assert os.getenv("VISTA_TWO_PASS") is None, "run_config must read config, never set it"
