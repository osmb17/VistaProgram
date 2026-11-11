"""SpendGuard (src/spend_guard.py): the hard cap for live benchmark runs.

The real anthropic / openai SDK clients run on an httpx MockTransport, so the
patched ``Messages.create`` / ``Completions.create`` are exercised for real and
``hits`` counts what would have reached the provider. Sockets are disabled.
"""
from __future__ import annotations

import base64
import io
import json
import socket

import anthropic
import httpx
import openai
import pytest
from PIL import Image

import src.model_benchmark as MB
from src.spend_guard import BudgetExceeded, SpendGuard, attempt_scope, input_upper_bound

PRICES = {"claude-sonnet-4-6": (3.0, 15.0), "gpt-5.1": (1.25, 10.0)}


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network access attempted in an offline test")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def _png_b64(w=2550, h=1650) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "white").save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _anthropic(status=200, usage=(1000, 200)):
    hits = []

    def handler(req):
        hits.append(req)
        if status != 200:
            return httpx.Response(status, json={"type": "error", "error": {"type": "api_error", "message": "x"}})
        return httpx.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "claude-sonnet-4-6",
            "content": [{"type": "text", "text": "{}"}], "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": usage[0], "output_tokens": usage[1]}})
    c = anthropic.Anthropic(api_key="test", max_retries=2,
                            http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    return c, hits


def _openai(status=200, usage=(1000, 200)):
    hits = []

    def handler(req):
        hits.append(req)
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "x"}})
        return httpx.Response(200, json={
            "id": "c", "object": "chat.completion", "created": 0, "model": "gpt-5.1",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "{}"}}],
            "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1], "total_tokens": sum(usage)}})
    c = openai.OpenAI(api_key="test", max_retries=2, http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    return c, hits


def _ask_claude(c, max_tokens=7000, img=None):
    content = [{"type": "text", "text": "extract the rebar"}]
    if img:
        content.insert(0, {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": img}})
    return c.messages.create(model="claude-sonnet-4-6", max_tokens=max_tokens,
                             messages=[{"role": "user", "content": content}])


def _ask_gpt(c, **kw):
    return c.chat.completions.create(model="gpt-5.1", messages=[{"role": "user", "content": "x"}], **kw)


def _ledger(p):
    return [json.loads(line) for line in p.read_text().splitlines()]


def test_an_allowed_request_is_charged_its_billed_usage_and_the_ledger_survives_a_restart(tmp_path):
    led = tmp_path / "ledger.jsonl"
    g = SpendGuard(25.0, PRICES, led)
    c, hits = _anthropic(usage=(1000, 200))
    with g.installed(), attempt_scope():
        _ask_claude(c)
    assert len(hits) == 1
    assert g.spent == pytest.approx((1000 * 3 + 200 * 15) / 1e6) and g.outstanding == 0
    assert _ledger(led)[0]["status"] == "ok"
    assert SpendGuard(25.0, PRICES, led).spent == pytest.approx(g.spent)      # restart cannot reset it


def test_a_request_whose_worst_case_exceeds_what_is_left_is_never_sent_and_the_guard_stays_tripped(tmp_path):
    g = SpendGuard(0.05, PRICES, tmp_path / "l.jsonl")       # worst case of a 7000-token call is ~$0.11
    c, hits = _anthropic()
    with g.installed():
        with attempt_scope(), pytest.raises(BudgetExceeded):
            _ask_claude(c)
        with attempt_scope(), pytest.raises(BudgetExceeded, match="tripped"):
            _ask_claude(c, max_tokens=10)                      # would fit, but the run is stopped
    assert hits == [] and g.spent == 0 and g.tripped


def test_no_retries_the_sdk_does_not_retry_and_a_second_attempt_is_refused(tmp_path):
    g = SpendGuard(25.0, PRICES, tmp_path / "l.jsonl")
    c, hits = _openai(status=500)
    with g.installed(), attempt_scope():
        with pytest.raises(openai.InternalServerError):
            _ask_gpt(c, max_completion_tokens=7000)
        assert len(hits) == 1                                  # the SDK's 2 retries were switched off
        with pytest.raises(BudgetExceeded, match="retry blocked"):
            _ask_gpt(c, max_completion_tokens=7000)            # the extractor's own retry loop
    assert len(hits) == 1
    # an errored request keeps its full worst-case reservation (it may have been billed)
    assert g.spent == pytest.approx(_ledger(tmp_path / "l.jsonl")[0]["worst_usd"], abs=1e-6) and g.spent > 0


def test_a_request_outside_a_model_call_is_blocked(tmp_path):
    # e.g. the instructor JSON-repair call, which only Claude's client could make
    g = SpendGuard(25.0, PRICES, tmp_path / "l.jsonl")
    c, hits = _anthropic()
    with g.installed(), pytest.raises(BudgetExceeded, match="outside a metered"):
        _ask_claude(c)
    assert hits == []


def test_fail_closed_on_unknown_price_or_no_output_limit(tmp_path):
    g = SpendGuard(25.0, PRICES, tmp_path / "l.jsonl")
    c, hits = _openai()
    with g.installed():
        with attempt_scope(), pytest.raises(BudgetExceeded, match="no output limit"):
            _ask_gpt(c)
        with attempt_scope(), pytest.raises(BudgetExceeded, match="no verified price"):
            c.chat.completions.create(model="gpt-unknown", max_tokens=10, messages=[{"role": "user", "content": "x"}])
    assert hits == []


def test_the_image_bound_is_above_every_providers_tokenisation():
    kw = {"messages": [{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _png_b64()}}]}]}
    bound = input_upper_bound(kw)
    w, h = 2550, 1650
    claude = w * h / 750                       # before Claude's own downscale
    gpt = (-(-w // 512)) * (-(-h // 512)) * 170 + 85
    gemini = (-(-w // 768)) * (-(-h // 768)) * 258
    assert bound > max(claude, gpt, gemini)


def test_the_patch_is_removed_after_the_run(tmp_path):
    from anthropic.resources.messages import Messages
    from openai.resources.chat.completions import Completions
    before = (Messages.create, Completions.create)
    with SpendGuard(1.0, PRICES, tmp_path / "l.jsonl").installed():
        assert (Messages.create, Completions.create) != before
    assert (Messages.create, Completions.create) == before


def test_a_paid_benchmark_without_a_guard_is_refused(tmp_path):
    plan = MB.BenchmarkPlan(specs=["openai:gpt-5.1"], cases=[MB.Case("c", "x.pdf")])
    with pytest.raises(PermissionError, match="hard spending cap"):
        MB.run_benchmark(plan, tmp_path, allow_live=True)


def test_rounds_stay_balanced_and_stop_when_another_round_may_not_fit(tmp_path, monkeypatch):
    class Guard:
        cap, spent, tripped = 10.0, 0.0, None

        @property
        def remaining(self):
            return self.cap - self.spent

    g = Guard()

    def fake_run_case(case, spec, run_dir, *, label=None, **kw):
        g.spent += 2.0                                   # each run costs $2
        return {"model": label or spec, "spec": spec, "case": case.case_id, "status": "ok", "scored": False,
                "calls": 1, "cost_usd": 2.0, "latency_mean_s": 1.0, "truncated_calls": 0, "model_refusals": 0,
                "json_parse_failures": 0, **{c: 0 for c in MB.CAGE_COLS}}
    monkeypatch.setattr(MB, "run_case", fake_run_case)
    plan = MB.BenchmarkPlan(specs=["anthropic:x", "openai:y"], cases=[MB.Case("c", "x.pdf")], repeats=3)
    res = MB._run_all(plan, tmp_path, runner=None, prices={}, guard=g)
    # round 1 = $4, $6 left >= 1.5 x 4 -> round 2; then $2 left < $6 -> stop, two full rounds
    assert [(r["model"], r["repeat"]) for r in res["rows"]] == [("anthropic:x", 1), ("openai:y", 1), ("anthropic:x", 2), ("openai:y", 2)]
    assert "2 complete round(s)" in (tmp_path / "budget_stop.txt").read_text()
