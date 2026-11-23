"""Opus 5.5 compatibility of the production Claude client.

Anthropic: "Setting temperature, top_p, or top_k to any non-default value on Claude
Opus 4.7 and later models, including Claude Opus 5.5, returns a 400 error." Sonnet keeps
temperature=0.0 exactly as before; the deployed default model does not change.
"""
from __future__ import annotations

import inspect
import json
import sys
import types

import pytest
from PIL import Image

from src.llm_claude import ClaudeExtractor, accepts_temperature, make_extractor, sampling_kwargs

SONNET, OPUS = "claude-sonnet-4-5-20250929", "claude-opus-5-5"


@pytest.mark.parametrize("model, accepts", [
    (SONNET, True), ("claude-sonnet-4-6", True), ("claude-haiku-4-5-20251001", True),
    ("claude-opus-4-5-20251101", True),
    (OPUS, False), ("claude-opus-5", False), ("claude-opus-4-7", False), ("CLAUDE-OPUS-5-5", False),
    ("claude-sonnet-5-5", False), ("claude-sonnet-5", False),
])
def test_which_models_accept_temperature(model, accepts):
    assert accepts_temperature(model) is accepts
    assert sampling_kwargs(model) == ({"temperature": 0.0} if accepts else {})


class _FakeMessages:
    def __init__(self):
        self.sent = []

    def create(self, **kw):
        self.sent.append(kw)
        usage = types.SimpleNamespace(input_tokens=10, output_tokens=5)
        return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text='{"structures": []}')],
                                     usage=usage, stop_reason="end_turn")


def _extractor(model, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "offline-test")
    monkeypatch.setenv("VISTA_LLM_EXACT_CACHE", "0")
    ex = ClaudeExtractor(model=model, debug_dir=tmp_path / "debug")
    ex.client = types.SimpleNamespace(messages=_FakeMessages())
    ex._apply_request_pacing = lambda ctx: None
    return ex


@pytest.mark.parametrize("model, expect_temperature", [(SONNET, 0.0), (OPUS, None)])
def test_production_request_and_debug_record(model, expect_temperature, tmp_path, monkeypatch):
    ex = _extractor(model, tmp_path, monkeypatch)
    ex._call("prompt", Image.new("RGB", (64, 64), "white"), max_tokens=900, context="page_map_page_1")
    (sent,) = ex.client.messages.sent
    assert sent["model"] == model
    if expect_temperature is None:
        assert "temperature" not in sent and "top_p" not in sent and "top_k" not in sent
        # Opus 5.x: the live-validated shape (effort high + 14000 thinking headroom)
        assert sent["max_tokens"] == 900 + 14000 and sent["output_config"] == {"effort": "high"}
    else:
        assert sent["temperature"] == expect_temperature
        assert sent["max_tokens"] == 900 and "output_config" not in sent   # Sonnet unchanged
    (req,) = [json.loads(p.read_text()) for p in (tmp_path / "debug" / "calls").glob("*/request.json")]
    assert req["temperature"] == expect_temperature and req["model"] == model
    assert req["max_tokens"] == 900 and req["sent_max_tokens"] == sent["max_tokens"]


def test_opus_largest_call_stays_under_the_sdk_non_streaming_limit():
    import anthropic
    from anthropic._constants import MODEL_NONSTREAMING_TOKENS
    import src.bar_takeoff as BT
    from src.llm_claude import model_request_kwargs
    largest = max(BT._EXTRACTION_MAX_TOKENS, BT._REMEDIATION_MAX_TOKENS, BT._PER_STRUCT_MAX_TOKENS,
                  900, 1100, 1400, 1500, 1800, 2000, 800)
    sent = model_request_kwargs(OPUS, largest)["max_tokens"]
    anthropic.Anthropic(api_key="offline")._calculate_nonstreaming_timeout(
        sent, MODEL_NONSTREAMING_TOKENS.get(OPUS))       # raises if streaming would be required


@pytest.mark.parametrize("model, expect_temperature", [(SONNET, 0.0), (OPUS, None)])
def test_json_repair_path_omits_temperature_for_opus(model, expect_temperature, monkeypatch):
    from src import llm_claude
    seen = {}

    class _IC:
        class messages:
            @staticmethod
            def create(**kw):
                seen.update(kw)
                return types.SimpleNamespace(structures=[])

    monkeypatch.setitem(sys.modules, "instructor", types.SimpleNamespace(from_anthropic=lambda c: _IC))
    llm_claude._try_repair_with_instructor(object(), "{bad", model, "ctx")
    assert seen["model"] == model
    assert seen.get("temperature") == expect_temperature and (("temperature" in seen) == (expect_temperature is not None))


def test_opus_is_allowed_and_every_default_is_opus(monkeypatch):
    from src import cnstruct_api, pipeline
    assert OPUS in cnstruct_api._ALLOWED_MODELS and SONNET not in cnstruct_api._ALLOWED_MODELS
    assert inspect.signature(pipeline.run).parameters["model"].default == OPUS
    assert inspect.signature(ClaudeExtractor).parameters["model"].default == OPUS
    monkeypatch.setenv("ANTHROPIC_API_KEY", "offline-test")
    monkeypatch.delenv("VISTA_LLM_PROVIDER", raising=False)
    assert make_extractor(model=None).model == OPUS
    # PRO API: new jobs default to Opus 5.5 (2026-10-14 decision). The library
    # and CLI defaults moved from Sonnet 4.5 to Opus 5.5 when Sonnet 4.5 retired
    # (2026-11-30); SONNET above is kept only to test the request shape.
    assert cnstruct_api.DEFAULT_PRO_MODEL == OPUS
    assert 'model: Optional[str] = Form(None)' in inspect.getsource(cnstruct_api)
