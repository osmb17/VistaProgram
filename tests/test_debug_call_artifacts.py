"""
Replayability tests for the per-call debug artifacts and the run-config record.

A baseline experiment is only auditable if each Vision call can be
reconstructed offline. Before this, calls/<slug>/request.json stored a 2000-char
prompt PREVIEW and no image at all, so a call could be counted but never
replayed. These tests pin the full capture.

No network: _invoke_model is stubbed, so nothing here spends credits.
"""

from __future__ import annotations

import base64
import json
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from src.llm_claude import ClaudeExtractor


@pytest.fixture
def extractor(tmp_path, monkeypatch):
    """A ClaudeExtractor with a stubbed transport and an isolated cache."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setenv("VISTA_LLM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VISTA_LLM_EXACT_CACHE", "1")
    monkeypatch.setenv("VISTA_DEBUG_SAVE_IMAGES", "1")

    # A model that takes temperature, so request.json records 0.0 and the exact max_tokens.
    ex = ClaudeExtractor(model="claude-sonnet-4-6", debug_dir=tmp_path / "debug")

    def _fake_invoke(*, prompt, image_b64, media_type, max_tokens, context, slug):
        return {
            "text": '{"structures": [{"name": "test pad"}]}',
            "input_tokens": 1234,
            "output_tokens": 56,
            "stop_reason": "end_turn",
        }

    monkeypatch.setattr(ex, "_invoke_model", _fake_invoke)
    return ex


def _img(w=220, h=140, color=(30, 60, 90)):
    return Image.new("RGB", (w, h), color)


def _only_call(debug_dir: Path) -> Path:
    calls = sorted((debug_dir / "calls").iterdir())
    assert len(calls) == 1, f"expected one call dir, got {[c.name for c in calls]}"
    return calls[0]


# ── every required field is present ──────────────────────────────────────────

REQUIRED_REQUEST_FIELDS = [
    "model", "max_tokens", "temperature", "image_media_type",
    "image_size", "image_bytes", "image_sha256", "image_path",
    "prompt_chars", "prompt_sha256", "prompt_path", "requested_at",
    "exact_cache_enabled", "exact_cache_key", "context", "slug",
]


def test_request_json_has_every_required_field(extractor, tmp_path):
    extractor._call("PROMPT", _img(), max_tokens=999, context="unit:1")
    req = json.loads((_only_call(tmp_path / "debug") / "request.json").read_text())
    missing = [f for f in REQUIRED_REQUEST_FIELDS if f not in req]
    assert not missing, f"request.json missing {missing}"
    assert req["model"] == extractor.model
    assert req["max_tokens"] == 999
    assert req["temperature"] == 0.0
    assert req["context"] == "unit:1"


def test_result_json_records_outcome_fields(extractor, tmp_path):
    extractor._call("PROMPT", _img(), max_tokens=500, context="unit:2")
    res = json.loads((_only_call(tmp_path / "debug") / "result.json").read_text())
    for field in ("cache_hit", "stop_reason", "usage", "requested_at", "completed_at", "outcome"):
        assert field in res, f"result.json missing {field}"
    assert res["cache_hit"] is False
    assert res["stop_reason"] == "end_turn"
    assert res["usage"]["input_tokens"] == 1234
    assert res["usage"]["output_tokens"] == 56
    assert res["outcome"] == "ok"


# ── the full prompt, not a preview ───────────────────────────────────────────

def test_complete_prompt_is_written_not_truncated(extractor, tmp_path):
    long_prompt = "REBAR TAKEOFF INSTRUCTIONS\n" + ("x" * 50_000) + "\nEND"
    extractor._call(long_prompt, _img(), max_tokens=100, context="unit:long")

    call = _only_call(tmp_path / "debug")
    saved = (call / "prompt.txt").read_text()
    assert saved == long_prompt, "prompt.txt must hold the COMPLETE prompt"
    assert len(saved) > 50_000

    req = json.loads((call / "request.json").read_text())
    assert req["prompt_chars"] == len(long_prompt)
    # The preview is still there for quick grep, but is no longer the only copy.
    assert len(req["prompt_preview"]) == 2000


def test_prompt_digest_matches_the_saved_prompt(extractor, tmp_path):
    import hashlib
    prompt = "EXTRACT THE BARS\nwith detail"
    extractor._call(prompt, _img(), max_tokens=100, context="unit:hash")
    call = _only_call(tmp_path / "debug")
    req = json.loads((call / "request.json").read_text())
    assert req["prompt_sha256"] == hashlib.sha256(
        (call / "prompt.txt").read_bytes()
    ).hexdigest()


# ── the exact image bytes ────────────────────────────────────────────────────

def test_exact_image_bytes_are_saved_and_reloadable(extractor, tmp_path):
    src = _img(300, 200, (12, 200, 90))
    extractor._call("P", src, max_tokens=100, context="unit:img")

    debug = tmp_path / "debug"
    req = json.loads((_only_call(debug) / "request.json").read_text())
    assert req["image_saved"] is True

    saved = debug / req["image_path"]
    assert saved.is_file(), f"image payload missing at {req['image_path']}"

    raw = saved.read_bytes()
    assert len(raw) == req["image_bytes"], "saved bytes must equal the reported payload size"

    import hashlib
    assert hashlib.sha256(raw).hexdigest() == req["image_sha256"]

    # It is a real image of the size the model was told about.
    with Image.open(BytesIO(raw)) as reloaded:
        assert (reloaded.width, reloaded.height) == (
            req["image_size"]["w"], req["image_size"]["h"]
        )
        assert reloaded.size == src.size


def test_saved_image_is_byte_identical_to_what_the_api_received(extractor, tmp_path, monkeypatch):
    """The strongest guarantee: bytes on disk == bytes in the request body."""
    captured = {}

    def _capture(*, prompt, image_b64, media_type, max_tokens, context, slug):
        captured["b64"] = image_b64
        return {"text": "{}", "input_tokens": 1, "output_tokens": 1, "stop_reason": "end_turn"}

    monkeypatch.setattr(extractor, "_invoke_model", _capture)
    extractor._call("P", _img(410, 260), max_tokens=100, context="unit:exact")

    debug = tmp_path / "debug"
    req = json.loads((_only_call(debug) / "request.json").read_text())
    assert (debug / req["image_path"]).read_bytes() == base64.b64decode(captured["b64"])


def test_identical_images_are_stored_once(extractor, tmp_path):
    """Content-addressed: one page image sent by many calls costs one file."""
    img = _img(180, 120)
    for i in range(4):
        extractor._call(f"prompt {i}", img, max_tokens=100, context=f"unit:dedup{i}")

    debug = tmp_path / "debug"
    assert len(list((debug / "calls").iterdir())) == 4
    assert len(list((debug / "images").iterdir())) == 1

    digests = {
        json.loads((c / "request.json").read_text())["image_sha256"]
        for c in (debug / "calls").iterdir()
    }
    assert len(digests) == 1


def test_different_images_are_stored_separately(extractor, tmp_path):
    extractor._call("p", _img(color=(255, 0, 0)), max_tokens=100, context="unit:a")
    extractor._call("p", _img(color=(0, 0, 255)), max_tokens=100, context="unit:b")
    assert len(list((tmp_path / "debug" / "images").iterdir())) == 2


def test_image_saving_can_be_disabled_but_metadata_survives(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setenv("VISTA_LLM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VISTA_DEBUG_SAVE_IMAGES", "0")

    # A model that takes temperature, so request.json records 0.0 and the exact max_tokens.
    ex = ClaudeExtractor(model="claude-sonnet-4-6", debug_dir=tmp_path / "debug")
    monkeypatch.setattr(ex, "_invoke_model", lambda **kw: {
        "text": "{}", "input_tokens": 1, "output_tokens": 1, "stop_reason": "end_turn"})
    ex._call("P", _img(), max_tokens=100, context="unit:noimg")

    req = json.loads((_only_call(tmp_path / "debug") / "request.json").read_text())
    assert req["image_saved"] is False
    assert req["image_sha256"], "digest must still identify the payload"
    assert not (tmp_path / "debug" / "images").exists()


# ── cache hit is distinguishable from a live call ────────────────────────────

def test_cache_hit_is_recorded_as_such(extractor, tmp_path):
    img = _img(160, 110)
    extractor._call("SAME", img, max_tokens=100, context="unit:first")
    extractor._call("SAME", img, max_tokens=100, context="unit:second")

    calls = sorted((tmp_path / "debug" / "calls").iterdir())
    assert len(calls) == 2
    first = json.loads((calls[0] / "result.json").read_text())
    second = json.loads((calls[1] / "result.json").read_text())
    assert first["cache_hit"] is False
    assert second["cache_hit"] is True
    # A cache hit still carries a full, replayable request.
    req = json.loads((calls[1] / "request.json").read_text())
    assert req["prompt_sha256"] and req["image_sha256"]
    assert (calls[1] / "prompt.txt").read_text() == "SAME"


# ── no credentials anywhere ──────────────────────────────────────────────────

def test_no_credential_appears_in_any_artifact(extractor, tmp_path, monkeypatch):
    secret = "sk-ant-SUPERSECRET-do-not-leak"
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret)
    extractor.api_key = secret
    extractor._call("P", _img(), max_tokens=100, context="unit:secret")

    for path in (tmp_path / "debug").rglob("*"):
        if path.is_file():
            blob = path.read_bytes()
            assert secret.encode() not in blob, f"credential leaked into {path}"
            assert b"api_key" not in blob.lower(), f"api_key key present in {path}"


def test_debug_dir_none_is_safe(monkeypatch):
    """No debug dir configured must not break a call."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    ex = ClaudeExtractor(debug_dir=None)
    monkeypatch.setattr(ex, "_invoke_model", lambda **kw: {
        "text": '{"structures": []}', "input_tokens": 1, "output_tokens": 1,
        "stop_reason": "end_turn"})
    assert ex._call("P", _img(), max_tokens=100, context="unit:nodebug") == {"structures": []}
