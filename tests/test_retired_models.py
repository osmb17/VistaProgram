"""Claude Sonnet 4.5 retires 2026-11-30: no live code path may call it.

Defaults name Opus 5.5, the allowlist refuses Sonnet 4.5 even with the model
policy opened, and a chat on an old Sonnet 4.5 job is answered by Opus 5.5.
No API call is made (the extractor is replaced by a recorder).
"""
from __future__ import annotations

import inspect
import io
from types import SimpleNamespace

import pytest

from src.llm_claude import (DEFAULT_PRO_MODEL, RETIRED_MODELS, accepts_temperature, live_model,
                            model_request_kwargs)

RETIRED = "claude-sonnet-4-5-20250929"
OPUS = "claude-opus-5-5"
SONNET55 = "claude-sonnet-5-5"


def test_sonnet_45_is_listed_retired_and_the_default_is_not():
    assert RETIRED in RETIRED_MODELS
    assert DEFAULT_PRO_MODEL == OPUS and DEFAULT_PRO_MODEL not in RETIRED_MODELS


@pytest.mark.parametrize("stored, used", [
    (RETIRED, OPUS), (None, OPUS), ("", OPUS), (OPUS, OPUS), (SONNET55, SONNET55),
    ("claude-sonnet-4-6", "claude-sonnet-4-6"),
])
def test_live_model_swaps_only_retired_or_blank(stored, used):
    assert live_model(stored) == used


def test_library_and_cli_defaults_are_opus():
    from src import cli, pipeline, regression
    from src.llm_claude import ClaudeExtractor
    assert cli.DEFAULT_MODEL == DEFAULT_PRO_MODEL
    for fn in (ClaudeExtractor.__init__, pipeline.run, regression.run_regression):
        assert inspect.signature(fn).parameters["model"].default == DEFAULT_PRO_MODEL, fn


def test_no_model_falls_back_to_opus(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-used")
    monkeypatch.delenv("VISTA_LLM_PROVIDER", raising=False)
    from src.llm_claude import make_extractor
    from src.llm_providers import PROVIDERS
    assert make_extractor(model=None).model == OPUS
    assert PROVIDERS["anthropic"]("").model == OPUS


def test_sonnet_55_gets_the_sonnet_5_request_shape():
    assert accepts_temperature(SONNET55) is False                       # temperature is a 400 there
    kw = model_request_kwargs(SONNET55, 4096)
    assert "temperature" not in kw and kw["max_tokens"] > 4096          # thinking headroom
    assert model_request_kwargs(SONNET55, 4096) == model_request_kwargs(OPUS, 4096)


def test_allowlist_and_upload_page_drop_sonnet_45():
    from src import cnstruct_api
    assert RETIRED not in cnstruct_api._ALLOWED_MODELS
    assert SONNET55 in cnstruct_api._ALLOWED_MODELS


def test_upload_page_offers_sonnet_55_not_45(client):
    html = client.get("/").text
    assert RETIRED not in html
    assert "setUploadModel('claude-sonnet-5-5')" in html


def test_sonnet_45_upload_refused_even_with_policy_open(client, minimal_pdf, monkeypatch):
    monkeypatch.setenv("CNSTRUCT_PRO_MODEL_POLICY", "open")
    r = client.post("/api/v1/jobs/upload",
                    files={"file": ("drawing.pdf", io.BytesIO(minimal_pdf), "application/pdf")},
                    data={"extract": "false", "model": RETIRED})
    assert r.status_code == 400 and "Unsupported model" in r.json()["detail"]


def test_chat_on_an_old_sonnet_45_job_is_answered_by_opus(client, tmp_db, tmp_out, monkeypatch):
    from src.cnstruct_store import JobStore
    out = tmp_out / "J_OLD45"
    out.mkdir()
    (out / "barlist.csv").write_text("StructureLabel,Size,Quantity\nWall,#5,10\n")
    JobStore(tmp_db).create_job("J_OLD45", "x.pdf", str(out / "x.pdf"), str(out), RETIRED, False)

    sent = []

    class _Recorder:
        def __init__(self, model, **_):
            self.client = SimpleNamespace(messages=SimpleNamespace(create=self._create))

        @staticmethod
        def _create(**kw):
            sent.append(kw)
            return SimpleNamespace(content=[SimpleNamespace(text="ok")])

    monkeypatch.setattr("src.cnstruct_api.ClaudeExtractor", _Recorder)
    r = client.post("/api/v1/chat", json={"job_id": "J_OLD45", "question": "How many bars?"})
    assert r.status_code == 200, r.text
    assert [kw["model"] for kw in sent] == [OPUS]
    assert "temperature" not in sent[0]
    assert JobStore(tmp_db).get_job("J_OLD45")["model"] == RETIRED        # the record is unchanged
