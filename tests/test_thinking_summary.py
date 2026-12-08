"""Saved thinking summaries for each extraction call.

Opus 5.x always thinks, but by default the API returns empty thinking text, so a
reviewer can only see the final JSON. Asking for display "summarized" changes what
comes back (not what is billed or what the model answers) and the summary is saved
next to response_raw.txt as thinking.txt. The JSON answer must stay byte-identical.
"""
from __future__ import annotations

import types

import pytest
from PIL import Image

from src.llm_claude import ClaudeExtractor, thinking_kwargs

OPUS, OLD_SONNET = "claude-opus-5-5", "claude-sonnet-4-5-20250929"
ANSWER = '{"structures": []}'


class _Messages:
    def __init__(self, blocks):
        self.blocks, self.sent = blocks, []

    def create(self, **kw):
        self.sent.append(kw)
        return types.SimpleNamespace(content=self.blocks, stop_reason="end_turn",
                                     usage=types.SimpleNamespace(input_tokens=10, output_tokens=5))


def _extractor(model, tmp_path, monkeypatch, blocks):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "offline-test")
    monkeypatch.setenv("VISTA_LLM_EXACT_CACHE", "0")
    ex = ClaudeExtractor(model=model, debug_dir=tmp_path / "debug")
    ex.client = types.SimpleNamespace(messages=_Messages(blocks))
    ex._apply_request_pacing = lambda ctx: None
    return ex


def _call_dir(tmp_path):
    (d,) = list((tmp_path / "debug" / "calls").iterdir())
    return d


def _blocks(summary="Read the depth from the elevation note."):
    return [types.SimpleNamespace(type="thinking", thinking=summary, signature="sig"),
            types.SimpleNamespace(type="text", text=ANSWER)]


@pytest.mark.parametrize("model", [OPUS, "claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5"])
def test_thinking_models_ask_for_a_summary(model, monkeypatch):
    monkeypatch.delenv("VISTA_THINKING_SUMMARY", raising=False)
    assert thinking_kwargs(model) == {"thinking": {"type": "adaptive", "display": "summarized"}}


@pytest.mark.parametrize("model", [OLD_SONNET, "claude-sonnet-4-6", "claude-haiku-4-5-20251001"])
def test_older_models_send_no_thinking_parameter(model, monkeypatch):
    monkeypatch.delenv("VISTA_THINKING_SUMMARY", raising=False)
    assert thinking_kwargs(model) == {}


def test_switch_off_sends_nothing(monkeypatch):
    monkeypatch.setenv("VISTA_THINKING_SUMMARY", "0")
    assert thinking_kwargs(OPUS) == {}


def test_extraction_call_sends_summary_request(tmp_path, monkeypatch):
    monkeypatch.delenv("VISTA_THINKING_SUMMARY", raising=False)
    ex = _extractor(OPUS, tmp_path, monkeypatch, _blocks())
    ex._call("prompt", Image.new("RGB", (64, 64), "white"), max_tokens=900, context="page_map_page_1")
    (sent,) = ex.client.messages.sent
    assert sent["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert sent["max_tokens"] == 900 + 14000 and sent["output_config"] == {"effort": "high"}


def test_summary_saved_beside_raw_reply_and_answer_unchanged(tmp_path, monkeypatch):
    monkeypatch.delenv("VISTA_THINKING_SUMMARY", raising=False)
    ex = _extractor(OPUS, tmp_path, monkeypatch, _blocks())
    data = ex._call("prompt", Image.new("RGB", (64, 64), "white"), max_tokens=900, context="page_map_page_1")
    d = _call_dir(tmp_path)
    assert (d / "thinking.txt").read_text() == "Read the depth from the elevation note."
    assert (d / "response_raw.txt").read_text() == ANSWER          # thinking never leaks into the JSON
    assert data == {"structures": []}


def test_no_file_when_no_summary_comes_back(tmp_path, monkeypatch):
    monkeypatch.delenv("VISTA_THINKING_SUMMARY", raising=False)
    ex = _extractor(OPUS, tmp_path, monkeypatch, _blocks(summary=""))
    ex._call("prompt", Image.new("RGB", (64, 64), "white"), max_tokens=900, context="page_map_page_1")
    assert not (_call_dir(tmp_path) / "thinking.txt").exists()
