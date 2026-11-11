"""The REAL pipeline on the UCSB pole-base PDF, answered from the multi-provider
pilot's recorded responses (2026-11-11). Private gate: skipped when the recordings
are absent (nothing private is in Git). No model is called.

Gemini 3.1 Pro and Claude Sonnet 4.6 both gave reads the cage engine refused; the
generic calculator then built rows from the same extraction and released:
  * Gemini: "(3) #3 REBAR TIES WITHIN TOP 5\\"" as a straight 9'-0" (5'-0" structure)
  * Gemini and Sonnet: "4-NO.6 BARS 66\\" LONG" at 5'-6" while the sheet's PDF comment
    says 48" and NOT 66".
After the shared fabrication gate, barlist.csv carries no cut length on either row;
the rows, quantities, printed lengths and evidence stay. Every row whose reason
tokens restrict it is blank in every cut-length column.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_PILOT = Path("/Users/osmb/VistaSteel/_private_benchmark/provider_pilot_2026-11-11/pilot/runs")
_RUNS = {"gemini_r1": _PILOT / "gemini-gemini-3.1-pro-preview/UCSB_pole_base/r1",
         "sonnet_r1": _PILOT / "anthropic-claude-sonnet-4-6/UCSB_pole_base/r1"}
_PDF = Path("/Users/osmb/VistaSteel/_private_benchmark/provider_pilot_2026-11-11/inputs/UCSB_pole_base")
_CUT = ("CutLength", "CutLengthRaw", "CutLengthFinal", "FabricatorCutLength")
# tokens that, by the generic calculator's / pdf_comments' own meaning, make a length unsupported
_UNSUPPORTED = ("pdf_comment_pending", "transverse_shape_not_drawn", "shape_not_drawn_straight_assumed")


def _replay_module():
    spec = importlib.util.spec_from_file_location("_cage_replay", Path(__file__).parent / "test_page_cage_pipeline_replay.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _job(run: Path, tmp_path: Path) -> Path:
    """A job folder the replay helper understands: the pilot's PDF + this run's recording."""
    pdf = next(_PDF.glob("*.pdf"), None)
    if not (run / "debug" / "calls").is_dir() or pdf is None:
        pytest.skip("private pilot recording not present")
    job = tmp_path / "job"
    (job / "debug").mkdir(parents=True)
    (job / pdf.name).write_bytes(pdf.read_bytes())          # never write beside the private files
    (job / "debug" / "calls").symlink_to(run / "debug" / "calls")
    return job


@pytest.mark.parametrize("name", sorted(_RUNS))
def test_no_unsupported_length_leaves_cut_ready_when_the_cage_was_refused(name, tmp_path, monkeypatch):
    items, rows = _replay_module()._replay(_job(_RUNS[name], tmp_path), tmp_path, monkeypatch)
    assert any(it.get("status") in ("ENGINE_REFUSED", "INPUT_BLOCKED") for it in items)   # the cage was refused
    verts = [r for r in rows if '66"' in r["EvidenceText"]]
    assert verts, "the 66\" vertical callout is still in the barlist (partial row kept)"
    for r in verts:
        assert "pdf_comment_pending" in r["NeedsReviewReason"]
        assert all(not r[c] for c in _CUT), (r["BarSize"], {c: r[c] for c in _CUT})
        assert r["Length"] in ("5-6", "5ft 6in") or r["EstimatedCutLength"]                # printed 66" kept
    for r in rows:
        if any(t in r["NeedsReviewReason"] for t in _UNSUPPORTED):
            assert all(not r[c] for c in _CUT), (r["BarSize"], r["EvidenceText"][:40], r["CutLengthFinal"])
    ties = [r for r in rows if "WITHIN TOP 5" in r["EvidenceText"].upper()]
    for r in ties:
        assert all(not r[c] for c in _CUT) and r["BarSize"] == "#3"
