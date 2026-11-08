"""The REAL pipeline on the real pole-foundation PDF, answered from production's recorded calls.

Private gate (skipped when the saved production jobs are absent; nothing private is in Git).
src.cli runs exactly as in production; only the extractor's exact-cache lookup is answered
from the job's recorded responses, by call context and order, and any other model call
raises. The test first checks the local call sequence equals production's, so the control
flow (region split, per-region invocations, whole-page recovery) is production's.

Before the page-level cage pass, PRO v22 gave: upload 211409 -> 3 refusals + 4 rows (4 #6
twice, 3 + 6 #3, a cut-ready 5-6); upload 200834 -> 3 refusals + 0 rows.
"""
from __future__ import annotations

import csv
import glob
import json
import sys
from collections import defaultdict, deque
from pathlib import Path

import pytest

_ROOT = Path("/Users/osmb/VistaSteel/_private_benchmark/p0_ucsb_2026-11-08")
_JOBS = {"upload_211409": _ROOT / "job_v21/CN_20261108_211409_14_Foot_Pole_Base_Detail_-_Ground_Box_Detail_1",
         "upload_200834": _ROOT / "job/CN_20261108_200834_14_Foot_Pole_Base_Detail_-_Ground_Box_Detail_1"}


@pytest.mark.parametrize("name", sorted(_JOBS))
def test_real_pipeline_gives_one_cage_with_three_withheld_rows(name, tmp_path, monkeypatch):
    job = _JOBS[name]
    pdfs = list(job.glob("*.pdf"))
    if not job.exists() or not pdfs:
        pytest.skip("private production job not present")
    import src.llm_claude as LC

    recorded, prod_seq, local_seq = defaultdict(deque), [], []
    for d in sorted(glob.glob(str(job / "debug/calls/*"))):
        ctx = json.loads(Path(d, "request.json").read_text())["context"]
        prod_seq.append(ctx)
        rp = Path(d, "response_parsed.json")
        recorded[ctx].append(json.loads(rp.read_text()) if rp.exists() else None)
    orig_call = LC.ClaudeExtractor._call

    def _call(self, prompt, image, max_tokens, context=""):
        local_seq.append(context)
        self._replay_context = context
        return orig_call(self, prompt, image, max_tokens, context=context)

    def _cache(self, cache_path):
        ctx = getattr(self, "_replay_context", None)
        assert recorded[ctx], f"replay miss for {ctx!r}"
        data = recorded[ctx].popleft()
        assert data is not None, f"production call {ctx!r} had no parsed response"
        return {"data": json.loads(json.dumps(data)), "stop_reason": "end_turn"}

    def _no_network(self, *a, **k):
        raise AssertionError("a model call was attempted during replay")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-dummy-replay-only")
    empty = tmp_path / "empty_corpus.jsonl"
    empty.write_text("")
    monkeypatch.setenv("VISTA_MEMORY_CORPUS_PATH", str(empty))
    monkeypatch.setattr(LC.ClaudeExtractor, "_call", _call)
    monkeypatch.setattr(LC.ClaudeExtractor, "_load_exact_cache", _cache)
    monkeypatch.setattr(LC.ClaudeExtractor, "_save_exact_cache", lambda self, *a, **k: None)
    monkeypatch.setattr(LC.ClaudeExtractor, "_invoke_model", _no_network)
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["cli", "run", "--pdf", str(pdfs[0]), "--out", str(out), "--job-id", "replay",
                                      "--pages", "1", "--model", "claude-opus-5-5", "--dpi", "300"])
    from src.cli import main
    try:
        main()
    except SystemExit:
        pass

    assert local_seq == prod_seq, "local control flow differs from production; the replay would not be faithful"
    items = json.loads((out / "engine_review.json").read_text()) if (out / "engine_review.json").exists() else []
    assert [it for it in items if str(it.get("plan_code") or "").startswith("CAGE")] == []
    rows = list(csv.DictReader((out / "barlist.csv").open()))
    assert sorted((r["BarSize"], r["Quantity"]) for r in rows) == [("#3", "7"), ("#4", "2"), ("#6", "4")]
    assert {r["StructureRef"] for r in rows} == {"Detail B"}
    for r in rows:
        assert not r["CutLengthFinal"] and not r["CutLength"], (r["BarSize"], r["CutLengthFinal"])
    ties = next(r for r in rows if r["BarSize"] == "#3")
    assert ties["BendChartType"] == "T13" and "ring_lap_unconfirmed" in ties["NeedsReviewReason"]
    verts = next(r for r in rows if r["BarSize"] == "#6")
    assert "unverified_dimension" in verts["NeedsReviewReason"] and '66"' in verts["NeedsReviewReason"]
