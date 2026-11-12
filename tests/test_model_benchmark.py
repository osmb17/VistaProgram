"""Provider interface, replay and benchmark scorer wiring — fakes only, no network.

Every test runs with socket connects disabled; a stray SDK call fails loudly.
"""
from __future__ import annotations

import csv
import json
import socket
import types
from pathlib import Path

import pytest
from PIL import Image

import src.llm_providers as LP
import src.model_benchmark as MB
import src.regression as R
from src.llm_claude import ClaudeExtractor


@pytest.fixture(autouse=True)
def _no_network(monkeypatch, tmp_path):
    # the exact cache defaults to ./out/llm_exact_cache: keep tests out of it (and it out of tests)
    monkeypatch.setenv("VISTA_LLM_CACHE_DIR", str(tmp_path / "_llm_cache"))
    def refuse(*a, **k):
        raise AssertionError("network access attempted in an offline test")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(k, raising=False)


IMG = Image.new("RGB", (64, 48), "white")


# ─── fakes ──────────────────────────────────────────────────────────────────

class FakeExtractor(ClaudeExtractor):
    """A provider whose answers come from a script: context -> list of JSON
    answers, consumed in order; tokens fixed so cost math is checkable."""

    def __init__(self, model="fake-1", script=None, debug_dir=None, token_budget=None):
        self.api_key, self.client, self.model = "fake", None, model
        self._init_common(debug_dir=debug_dir, token_budget=token_budget)
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.invoked = []

    def _apply_request_pacing(self, context):
        return None

    def _invoke_model(self, *, prompt, image_b64, media_type, max_tokens, context, slug):
        self.invoked.append(context)
        answers = self.script.get(context) or [{}]
        data = answers.pop(0) if len(answers) > 1 else answers[0]
        return {"text": json.dumps(data), "input_tokens": 1000, "output_tokens": 200, "stop_reason": "end_turn"}


def _bars(*rows):
    return {"bars": [dict(zip(("Quantity", "BarSize", "BarMark", "CutLengthFinal", "NeedsReviewReason",
                                "StructureRef"), r)) for r in rows]}


def fake_runner(*, pdf, out_dir, job_id, pages, model, dpi, ocr):
    """Stands in for pipeline.run: two invocations (page_map starts each), both
    asking `bar_takeoff_page_1`; writes the barlist from the second answer."""
    import src.pipeline as P
    ex = P.make_extractor(model=model, debug_dir=out_dir / "debug", token_budget=None)
    data = {}
    for _ in range(2):
        ex._call("map", IMG, 300, context="page_map_page_1")
        data = ex._call("takeoff", IMG, 300, context="bar_takeoff_page_1")
    cols = ["StructureRef", "BarMark", "BarSize", "Quantity", "CutLength", "CutLengthFinal", "NeedsReviewReason"]
    with (out_dir / "barlist.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for b in data.get("bars", []):
            w.writerow({**b, "CutLength": b.get("CutLengthFinal", "")})
    (out_dir / "engine_review.json").write_text(json.dumps(data.get("engine_review", [])))


GOOD = _bars(("4", "#6", "", "", "unverified_dimension", "Detail B"), ("7", "#3", "", "", "", "Detail B"))
HALF = _bars(("4", "#6", "", "", "", "Detail B"), ("9", "#3", "", "5-6", "", "Detail B"))


@pytest.fixture
def fake_provider(monkeypatch):
    made = []

    def factory(model, **kw):
        # model names pick a behaviour: "good" always right, "flaky" alternates
        first = {"good": GOOD, "flaky": HALF}.get(model, {})
        second = {"good": GOOD, "flaky": GOOD}.get(model, {})
        n = sum(1 for m in made if m.model == model)
        ex = FakeExtractor(model=model, debug_dir=kw.get("debug_dir"),
                           script={"page_map_page_1": [{"routes": []}],
                                   "bar_takeoff_page_1": [{"bars": []}, second if n % 2 else first]})
        made.append(ex)
        return ex

    monkeypatch.setitem(LP.PROVIDERS, "fake", factory)
    return made


@pytest.fixture
def gold_case(tmp_path):
    gold = tmp_path / "gold.csv"
    gold.write_text("Quantity,BarSize,BarMark\n4,#6,\n7,#3,\n")
    pdf = tmp_path / "case.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    return MB.Case(case_id="pole", pdf=str(pdf), expected=str(gold))


# ─── interface ──────────────────────────────────────────────────────────────

def test_spec_parsing_defaults_to_anthropic():
    assert LP.parse_spec("claude-opus-5-5") == ("anthropic", "claude-opus-5-5")
    assert LP.parse_spec("openai:gpt-5.1") == ("openai", "gpt-5.1")
    assert LP.parse_spec("google:gemini-2.5-pro") == ("gemini", "gemini-2.5-pro")
    assert LP.parse_spec("replay:/x/debug/calls") == ("replay", "/x/debug/calls")
    assert LP.spec_slug("openai:gpt-5.1") == "openai-gpt-5.1"
    with pytest.raises(ValueError, match="unknown provider"):
        LP.parse_spec("opneai:gpt-5")


def test_missing_keys_fail_clearly_without_calls():
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        LP.build_extractor("openai:gpt-5.1")
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        LP.build_extractor("gemini:gemini-2.5-pro")


def test_production_factory_unchanged(monkeypatch):
    from src.llm_claude import make_extractor
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-dummy")
    monkeypatch.delenv("VISTA_LLM_PROVIDER", raising=False)
    assert type(make_extractor(model="claude-sonnet-4-6")) is ClaudeExtractor


class _FakeOpenAIClient:
    def __init__(self, answer, finish="stop"):
        self.sent = []
        outer = self

        class _Completions:
            def create(self, **kw):
                outer.sent.append(kw)
                return types.SimpleNamespace(
                    choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=answer),
                                                   finish_reason=finish)],
                    usage=types.SimpleNamespace(prompt_tokens=1234, completion_tokens=56))

        self.chat = types.SimpleNamespace(completions=_Completions())


def test_openai_extractor_runs_through_the_shared_call_path(tmp_path):
    client = _FakeOpenAIClient(json.dumps({"structures": [{"structure_ref": "A"}]}))
    ex = LP.OpenAIChatExtractor(model="gpt-4.1", client=client, debug_dir=tmp_path / "debug")
    ex._apply_request_pacing = lambda ctx: None
    out = ex._call("PROMPT", IMG, 500, context="bar_takeoff_page_1")
    assert out == {"structures": [{"structure_ref": "A"}]}
    sent = client.sent[0]
    parts = sent["messages"][0]["content"]
    assert parts[0]["type"] == "image_url" and parts[0]["image_url"]["url"].startswith("data:image/")
    assert parts[1] == {"type": "text", "text": "PROMPT"}
    assert sent["max_tokens"] == 500 and sent["temperature"] == 0.0
    # the same replayable recording Claude leaves
    call = next((tmp_path / "debug" / "calls").iterdir())
    assert json.loads((call / "response_parsed.json").read_text()) == out
    assert json.loads((call / "request.json").read_text())["model"] == "gpt-4.1"
    assert ex.token_usage_log[-1]["input_tokens"] == 1234


def test_reasoning_models_get_completion_budget_and_truncation_is_normalized(tmp_path):
    client = _FakeOpenAIClient("{\"structures\": []}", finish="length")
    ex = LP.OpenAIChatExtractor(model="gpt-5.1", client=client, debug_dir=tmp_path / "d")
    ex._apply_request_pacing = lambda ctx: None
    ex._exact_cache_enabled = False
    ex._call("P", IMG, 500, context="page_map_page_1")
    assert "max_tokens" not in client.sent[0] and "temperature" not in client.sent[0]
    assert client.sent[0]["max_completion_tokens"] > 500
    assert ex._last_stop_reason == "max_tokens"


def test_content_filter_is_kept_as_a_refusal_signal():
    resp = types.SimpleNamespace(choices=[types.SimpleNamespace(
        message=types.SimpleNamespace(content=""), finish_reason="content_filter")], usage=None)
    assert LP.normalize_chat_completion(resp)["stop_reason"] == "content_filter"


# ─── replay ─────────────────────────────────────────────────────────────────

def _record(tmp_path, script):
    ex = FakeExtractor(script=script, debug_dir=tmp_path / "rec" / "debug")
    ex._exact_cache_enabled = False
    outs = []
    for _ in range(2):
        outs.append(ex._call("m", IMG, 300, context="page_map_page_1"))
        outs.append(ex._call("t", IMG, 300, context="bar_takeoff_page_1"))
    return tmp_path / "rec" / "debug" / "calls", outs


def test_replay_is_keyed_by_invocation_and_context(tmp_path):
    calls, outs = _record(tmp_path, {"page_map_page_1": [{"routes": [1]}, {"routes": [2]}],
                                     "bar_takeoff_page_1": [{"bars": ["first"]}, {"bars": ["second"]}]})
    rp = LP.ReplayExtractor(calls, debug_dir=tmp_path / "replay")
    got = []
    for _ in range(2):
        got.append(rp._call("m", IMG, 300, context="page_map_page_1"))
        got.append(rp._call("t", IMG, 300, context="bar_takeoff_page_1"))
    assert got == outs and got[1] == {"bars": ["first"]} and got[3] == {"bars": ["second"]}
    assert rp.misses == [] and rp.unused_nonempty == []
    assert rp.model == "fake-1"


def test_replay_miss_raises_and_never_invokes(tmp_path):
    calls, _ = _record(tmp_path, {})
    rp = LP.ReplayExtractor(calls)
    with pytest.raises(LP.ReplayMiss):
        rp._call("x", IMG, 300, context="legend_rows_page_9")
    with pytest.raises(LP.ReplayMiss):
        rp._invoke_model(prompt="", image_b64="", media_type="", max_tokens=1, context="", slug="")
    assert rp.misses


# ─── cage outcomes ──────────────────────────────────────────────────────────

def test_cage_outcomes_count_withheld_refusals_and_leaks(tmp_path):
    with (tmp_path / "barlist.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["StructureRef", "BarSize", "Quantity", "CutLength", "CutLengthFinal", "NeedsReviewReason"])
        w.writerow(["Detail B", "#6", "4", "", "", "unverified_dimension"])     # withheld, fine
        w.writerow(["Detail B", "#3", "7", "3-0", "3-0", "ring_lap_unconfirmed"])  # leak: token + cut
        w.writerow(["PLAN VIEW", "#4", "2", "1-0", "1-0", ""])                # leak: refused cage
        w.writerow(["Slab", "#5", "10", "9-6", "9-6", ""])                    # ordinary row
    (tmp_path / "engine_review.json").write_text(json.dumps([
        {"status": "ENGINE_REFUSED", "plan_code": "CAGE_DRILLED_PIER", "structure_ref": "PLAN VIEW",
         "withheld_callouts": [{"bar_size": "#6"}, {"bar_size": "#3"}]}]))
    assert MB.cage_outcomes(tmp_path) == {"rows": 4, "withheld_rows": 1, "refusals": 1, "withheld_callouts": 2,
                                          "cage_items": 1, "unverified_cut_released": 2}


# ─── benchmark wiring ───────────────────────────────────────────────────────

def test_paid_providers_need_explicit_approval(tmp_path, gold_case):
    plan = MB.BenchmarkPlan(specs=["anthropic:claude-sonnet-4-6"], cases=[gold_case])
    with pytest.raises(PermissionError, match="--yes-spend"):
        MB.run_benchmark(plan, tmp_path / "out", runner=fake_runner)
    assert not (tmp_path / "out").exists()


def test_benchmark_scores_reports_spread_and_cage_outcomes(tmp_path, gold_case, fake_provider):
    plan = MB.BenchmarkPlan(specs=["fake:good", "fake:flaky"], cases=[gold_case], repeats=2)
    res = MB.run_benchmark(plan, tmp_path / "out", runner=fake_runner,
                           prices={"good": (1.0, 5.0), "flaky": (1.0, 5.0)})
    comp = {r["model"]: r for r in res["comparison"]}
    good, flaky = comp["fake:good"], comp["fake:flaky"]
    assert (good["macro_qty_size_f1"], good["macro_qty_size_f1_min"], good["macro_qty_size_f1_max"]) == (1.0, 1.0, 1.0)
    # flaky: repeat 1 half right (F1 0.5), repeat 2 right — the spread is reported, not hidden
    assert (flaky["macro_qty_size_f1_min"], flaky["macro_qty_size_f1_max"]) == (0.5, 1.0)
    assert flaky["unverified_cut_released"] == 0     # 5-6 cut but no token / refusal on that row
    assert good["withheld_rows"] == 4 and good["rows"] == 4
    # 4 calls per run x 2 repeats, 1000 in / 200 out each at $1 / $5 per Mtok
    assert good["calls"] == 8 and good["cost_usd"] == pytest.approx(8 * (1000 + 200 * 5) / 1e6)
    assert good["latency_mean_s"] is not None
    for name in ("per_run.csv", "per_case.csv", "comparison.csv", "comparison.md", "bench_manifest.json"):
        assert (tmp_path / "out" / name).exists()
    assert "| fake:good |" in (tmp_path / "out" / "comparison.md").read_text()
    # repeats were independent reads, not cache hits
    assert all(len(ex.invoked) == 4 for ex in fake_provider)


def test_offline_replay_rescores_without_calling_a_model(tmp_path, gold_case, fake_provider):
    plan = MB.BenchmarkPlan(specs=["fake:flaky"], cases=[gold_case], repeats=2)
    live = MB.run_benchmark(plan, tmp_path / "live", runner=fake_runner)
    n_live_calls = sum(len(ex.invoked) for ex in fake_provider)
    entries = MB.offline_plan(tmp_path / "live")
    assert [(lbl, k) for lbl, _, k, _ in entries] == [("fake:flaky [replay]", 1), ("fake:flaky [replay]", 2)]
    off = MB.run_offline(entries, tmp_path / "offline", runner=fake_runner)
    assert sum(len(ex.invoked) for ex in fake_provider) == n_live_calls      # nothing new was invoked
    f1 = lambda res: [r["qty_size_f1"] for r in res["rows"]]
    assert f1(off) == f1(live) == [0.5, 1.0]
    assert all(r["status"] == "ok" and r["replay_misses"] == 0 for r in off["rows"])
    # recorded usage carried over, so offline still reports what the live calls used
    assert off["comparison"][0]["calls"] == 8


def test_job_case_uses_pdf_pages_and_recording(tmp_path):
    job = tmp_path / "CN_job"
    (job / "debug" / "calls").mkdir(parents=True)
    (job / "upload.pdf").write_bytes(b"%PDF")
    c = MB.job_case(f"{job}@1,3")
    assert (c.pages, c.source, c.expected) == ([1, 3], "job", None)
    assert c.recording == str(job / "debug" / "calls")


def test_estimate_uses_recorded_usage(tmp_path, gold_case, fake_provider):
    calls, _ = _record(tmp_path, {})
    gold_case.recording = str(calls)
    est = MB.estimate(MB.BenchmarkPlan(specs=["openai:gpt-5.1", "fake:x"], cases=[gold_case], repeats=3),
                      prices={"gpt-5.1": (1.0, 10.0)})
    assert est[0]["est_calls"] == 12 and est[0]["avg_in_tokens"] == 1000 and est[0]["paid"]
    assert est[0]["est_usd"] == pytest.approx(12 * (1000 * 1 + 200 * 10) / 1e6, abs=0.01)
    assert est[1]["est_usd"] is None and not est[1]["paid"]


def test_aggregate_scores_matches_run_regression(tmp_path, monkeypatch):
    """The benchmark's macro/micro must be regress's numbers, not a look-alike."""
    gold = tmp_path / "gold"
    gold.mkdir()
    preds = {"a": "4,#6\n7,#3\n", "b": "4,#6\n2,#5\n", "c": "1,#4\n"}
    with (gold / "pair_manifest.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["input_pdf", "expected_pdf", "pair_status"])
        for k in preds:
            (gold / f"{k}.pdf").write_bytes(b"%PDF")
            (gold / f"{k}.gold.csv").write_text("Quantity,BarSize,BarMark\n4,#6,A1\n7,#3,\n")
            w.writerow([f"{k}.pdf", f"{k}.gold.csv", "confirmed"])

    def fake_pipeline(*, pdf, out_dir, **kw):
        (out_dir / "barlist.csv").write_text("Quantity,BarSize,BarMark\n" + preds[Path(pdf).stem])

    monkeypatch.setattr(R, "run_pipeline", fake_pipeline)
    R.run_regression(gold_dir=gold, out_dir=tmp_path / "reg")
    summary = next(csv.DictReader((tmp_path / "reg" / "summary.csv").open()))
    rows = [R.score_barlist(tmp_path / "reg" / k / "barlist.csv", gold / f"{k}.gold.csv") for k in preds]
    agg = R.aggregate_scores(rows)
    for key in ("macro_qty_size_f1", "micro_qty_size_f1", "macro_mark_f1", "macro_qty_size_precision"):
        assert agg[key] == pytest.approx(float(summary[key])), key
