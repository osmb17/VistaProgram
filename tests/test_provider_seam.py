"""
Tests for the provider seam that lets us run a GLM-vs-Claude bake-off.

The bake-off is only honest if the ONLY thing that differs between providers is
the model call. These lock that invariant:

  - `_call` (image encoding, exact cache, JSON recovery, token accounting, debug)
    is INHERITED unchanged by GLMExtractor — not reimplemented.
  - `extract_region` / `extract_page` are inherited too.
  - Only `_invoke_model` and `__init__` differ.
  - `make_extractor` routes by VISTA_LLM_PROVIDER, defaulting to Claude.

No API keys, no network — routing is proven via the constructor's key checks.
"""

from __future__ import annotations

import pytest

from src.llm_claude import ClaudeExtractor, GLMExtractor, make_extractor


def test_shared_harness_is_inherited_not_reimplemented():
    # The whole point: GLM reuses _call and the public entry points verbatim,
    # so a comparison varies the model and nothing else.
    assert GLMExtractor._call is ClaudeExtractor._call
    assert GLMExtractor.extract_region is ClaudeExtractor.extract_region
    assert GLMExtractor.extract_page is ClaudeExtractor.extract_page
    assert GLMExtractor._init_common is ClaudeExtractor._init_common


def test_only_the_model_call_is_overridden():
    # _invoke_model is the single provider seam — it MUST differ.
    assert GLMExtractor._invoke_model is not ClaudeExtractor._invoke_model


def test_factory_defaults_to_claude(monkeypatch):
    # No provider set → Claude. We prove routing by clearing the Anthropic key
    # and asserting the Claude-specific error (no network needed).
    monkeypatch.delenv("VISTA_LLM_PROVIDER", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        make_extractor(model="claude-sonnet-4-5-20250929")


def test_factory_routes_to_glm(monkeypatch):
    # provider=glm → GLMExtractor. Prove it by clearing GLM keys and asserting
    # the GLM-specific error (so we know it didn't fall through to Claude).
    monkeypatch.setenv("VISTA_LLM_PROVIDER", "glm")
    monkeypatch.delenv("GLM_API_KEY", raising=False)
    monkeypatch.delenv("ZAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GLM_API_KEY"):
        make_extractor()


def test_glm_aliases_all_route_to_glm(monkeypatch):
    monkeypatch.delenv("GLM_API_KEY", raising=False)
    monkeypatch.delenv("ZAI_API_KEY", raising=False)
    for alias in ("glm", "zai", "zhipu", "GLM", "Zhipu"):
        monkeypatch.setenv("VISTA_LLM_PROVIDER", alias)
        with pytest.raises(RuntimeError, match="GLM_API_KEY"):
            make_extractor()


def test_glm_missing_key_is_clear_error(monkeypatch):
    monkeypatch.delenv("GLM_API_KEY", raising=False)
    monkeypatch.delenv("ZAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GLM_API_KEY"):
        GLMExtractor()


def test_glm_defaults_documented_on_class():
    # The bake-off runner / probe rely on these being the resolved defaults.
    assert GLMExtractor.DEFAULT_MODEL == "glm-4.6v"
    assert GLMExtractor.DEFAULT_BASE_URL.startswith("https://")
