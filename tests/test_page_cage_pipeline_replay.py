"""The REAL pipeline on the real pole-foundation PDF, answered from production's recorded calls.

Private gate (skipped when the saved production jobs are absent; nothing private is in Git).
src.cli runs exactly as in production; only the extractor's exact-cache lookup is answered
from the job's recorded responses, by call context and order, and any other model call
raises. The test first checks the local call sequence equals production's, so the control
flow (region split, per-region invocations, whole-page recovery) is production's.

Answers are keyed by (invocation, context); an invocation starts at each page_map call. Local
may skip a call production made only when production's answer was empty (upload 222435: a
legend-rows call answered {"legend_rows": []}); every non-empty answer must be consumed.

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
_V23 = _ROOT / "job_v23/CN_20261108_222435_14_Foot_Pole_Base_Detail_-_Ground_Box_Detail_1"
_JOBS = {"upload_211409": _ROOT / "job_v21/CN_20261108_211409_14_Foot_Pole_Base_Detail_-_Ground_Box_Detail_1",
         "upload_200834": _ROOT / "job/CN_20261108_200834_14_Foot_Pole_Base_Detail_-_Ground_Box_Detail_1"}


# Provider benchmark 2026-11-11 (PR #28 harness), Opus 5.5 round 3: the recording and the PDF
# live apart; the PDF is copied to tmp so nothing is written beside the private files.
_BENCH = Path("/Users/osmb/VistaSteel/_private_benchmark/provider_pilot_2026-11-11")
_OPUS_R3 = _BENCH / "opus/runs/anthropic-claude-opus-5-5/UCSB_pole_base/r3"
_OPUS_R3_PDF = _BENCH / "inputs/UCSB_pole_base/pole_base.pdf"


_EMPTY = (None, {}, {"legend_rows": []}, {"structures": []})


def _replay(job, tmp_path, monkeypatch, pdf=None):
    """Run src.cli on the job's PDF, answering every model call from its recording."""
    pdfs = [pdf] if pdf is not None else list(job.glob("*.pdf"))
    if not job.exists() or not pdfs or not pdfs[0].exists():
        pytest.skip("private production job not present")
    if pdf is not None:
        import shutil
        pdfs = [Path(shutil.copy(pdf, tmp_path / pdf.name))]
    import src.llm_claude as LC

    recorded, prod_seq, local_seq, inv = defaultdict(deque), [], [], [0]
    n = 0
    for d in sorted(glob.glob(str(job / "debug/calls/*"))):
        ctx = json.loads(Path(d, "request.json").read_text())["context"]
        n += ctx.startswith("page_map")
        prod_seq.append(ctx)
        rp = Path(d, "response_parsed.json")
        recorded[(n, ctx)].append(json.loads(rp.read_text()) if rp.exists() else None)
    orig_call = LC.ClaudeExtractor._call

    def _call(self, prompt, image, max_tokens, context=""):
        local_seq.append(context)
        inv[0] += context.startswith("page_map")
        self._replay_context = (inv[0], context)
        return orig_call(self, prompt, image, max_tokens, context=context)

    def _cache(self, cache_path):
        key = getattr(self, "_replay_context", None)
        assert recorded[key], f"replay miss for {key!r}"
        data = recorded[key].popleft()
        assert data is not None, f"production call {key!r} had no parsed response"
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

    left = {k: [d for d in v if d not in _EMPTY] for k, v in recorded.items()}
    assert not {k: v for k, v in left.items() if v}, "a non-empty production answer was not replayed"
    assert [c for c in local_seq if c in prod_seq] == local_seq and len(local_seq) <= len(prod_seq)
    items = json.loads((out / "engine_review.json").read_text()) if (out / "engine_review.json").exists() else []
    rows = list(csv.DictReader((out / "barlist.csv").open())) if (out / "barlist.csv").exists() else []
    return items, rows


@pytest.mark.parametrize("name", sorted(_JOBS))
def test_real_pipeline_gives_one_cage_with_three_withheld_rows(name, tmp_path, monkeypatch):
    items, rows = _replay(_JOBS[name], tmp_path, monkeypatch)
    assert [it for it in items if str(it.get("plan_code") or "").startswith("CAGE")] == []
    assert sorted((r["BarSize"], r["Quantity"]) for r in rows) == [("#3", "7"), ("#4", "2"), ("#6", "4")]
    assert {r["StructureRef"] for r in rows} == {"Detail B"}
    for r in rows:
        assert not r["CutLengthFinal"] and not r["CutLength"], (r["BarSize"], r["CutLengthFinal"])
    ties = next(r for r in rows if r["BarSize"] == "#3")
    assert ties["BendChartType"] == "T13" and "ring_lap_unconfirmed" in ties["NeedsReviewReason"]
    verts = next(r for r in rows if r["BarSize"] == "#6")
    assert "unverified_dimension" in verts["NeedsReviewReason"] and '66"' in verts["NeedsReviewReason"]
    # the sticky note on the callout reaches the row (MARKUP, not applied), as does the overlong bar
    assert 'PDF comment by zavalac (2022-08-16)' in verts["NeedsReviewReason"]
    assert 'a straight 66" bar is longer than the 60" of concrete' in verts["NeedsReviewReason"]


def test_v23_upload_detail_letter_only_on_callout_reads_is_one_withheld_cage(tmp_path, monkeypatch):
    """PRO v23, upload 222435: cage_params only on unlabelled reads, "B" only on callout reads.
    v23 shipped 6 generic rows (4 #6 twice with a 5'-6" length) beside a refused section; v24
    gave one refused "Detail B" (no readable diameter: the drawn text is corrupted "ddedit").
    The investigator takes the typed "24\" BASE" as an UNRESOLVED candidate, so the cage
    solves like the other uploads: three rows, every cut withheld, the questions attached."""
    items, rows = _replay(_V23, tmp_path, monkeypatch)
    assert [it for it in items if str(it.get("plan_code") or "").startswith("CAGE")] == []
    assert sorted((r["BarSize"], r["Quantity"]) for r in rows) == [("#3", "7"), ("#4", "2"), ("#6", "4")]
    assert {r["StructureRef"] for r in rows} == {"Detail B"}
    assert all(not r["CutLengthFinal"] for r in rows)
    verts = next(r for r in rows if r["BarSize"] == "#6")
    assert "PDF comment by zavalac" in verts["NeedsReviewReason"]
    report = json.loads((tmp_path / "out" / "cage_investigation.json").read_text())[0]
    checks = {f["check"] for f in report["findings"]}
    assert {"diameter_from_typed_text", "corrupted_cad_text", "bar_longer_than_concrete",
            "comment_revises_printed_value", "ring_count_derived", "ties_below_verticals",
            "hook_note_vs_lap", "shop_default_braces"} <= checks
    assert report["budget"]["model_calls"] == 0


@pytest.mark.parametrize("name", sorted(_JOBS))
def test_every_upload_gets_the_same_investigation(name, tmp_path, monkeypatch):
    """Three uploads, three different model reads: one set of engineering questions."""
    _replay(_JOBS[name], tmp_path, monkeypatch)
    report = json.loads((tmp_path / "out" / "cage_investigation.json").read_text())[0]
    checks = {f["check"] for f in report["findings"]}
    assert {"bar_longer_than_concrete", "comment_revises_printed_value", "ring_count_derived",
            "ties_below_verticals", "hook_note_vs_lap", "shop_default_braces"} <= checks


def test_opus_r3_unlinked_generic_read_is_not_counted_beside_the_solved_cage(tmp_path, monkeypatch):
    """Benchmark 2026-11-11, Opus 5.5 round 3: the cage solved "Detail B" (3 rows) and a region
    read with no detail number listed the same three printed callouts as a generic structure:
    6 rows, one a cut-ready 5'-6". The generic rows are the cage's own callouts (identical text
    and size; the #6 at the same place on the sheet), so they move onto the cage as cross-view
    observations: 3 rows, every cut withheld, the other read's numbers kept on the cage."""
    items, rows = _replay(_OPUS_R3, tmp_path, monkeypatch, pdf=_OPUS_R3_PDF)
    assert [it for it in items if str(it.get("plan_code") or "").startswith("CAGE")] == []
    assert sorted((r["BarSize"], r["Quantity"]) for r in rows) == [("#3", "7"), ("#4", "2"), ("#6", "4")]
    assert {r["StructureRef"] for r in rows} == {"Detail B"}
    assert all(not r["CutLengthFinal"] and not r["CutLength"] for r in rows)
    verts = next(r for r in rows if r["BarSize"] == "#6")
    assert "cross_view_duplicate" in verts["NeedsReviewReason"] and "length 5-6" in verts["NeedsReviewReason"]
    ties = next(r for r in rows if r["BarSize"] == "#3")
    assert ties["BendChartType"] == "T13" and ties["NeedsReviewReason"].count("cross_view_duplicate") == 1
    report = json.loads((tmp_path / "out" / "cage_investigation.json").read_text())[0]
    seen = report["cross_view_rows"]
    assert sorted((a["bar_size"], str(a["quantity"])) for a in seen) == [("#3", "3"), ("#3", "None"), ("#6", "4")]
    assert {a["structure_ref"] for a in seen} == {"Pole Foundation detail (no detail number visible)"}
    assert all(a["absorbed_by"] == "Detail B" and a["consumed_verbatim"] == a["evidence_text"] for a in seen)


# Written before the #3 pole-base ring lap and bottom ring were confirmed (2026-11-18): these pin the ring as
# "7 rings, lap unconfirmed". The verified rules are covered in tests/test_cage_pole_base_ring_rules.py.
import pytest as _pytest  # noqa: E402

pytestmark = _pytest.mark.usefixtures("unconfirmed_pole_base_ring_rules")
