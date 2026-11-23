"""
Provider-agnostic extractor registry — the thin interface for model bake-offs.

Every extractor is a ``ClaudeExtractor`` subclass that overrides ONLY the provider
seam (``_invoke_model``, plus client construction). Image encoding, coordinate
frames, the exact cache, JSON recovery, token accounting and the
``debug/calls/<slug>/`` recording (prompt.txt, request.json, response_raw.txt,
response_parsed.json, result.json, usage.json) are inherited unchanged — so a
comparison varies the model and nothing else, and every provider leaves the same
replayable recording behind.

Spec strings name a provider and a model:

    anthropic:claude-sonnet-4-6     ClaudeExtractor           ANTHROPIC_API_KEY
    openai:gpt-5.1                  OpenAIChatExtractor       OPENAI_API_KEY
    gemini:gemini-2.5-pro           GeminiExtractor           GEMINI_API_KEY / GOOGLE_API_KEY
    glm:glm-4.6v                    GLMExtractor (existing)   GLM_API_KEY / ZAI_API_KEY
    replay:<dir>[,<dir>...]         ReplayExtractor           none — never calls a model

A bare model name with no provider ("claude-opus-5-5") means anthropic.

Production is untouched: ``pipeline.run`` still calls ``llm_claude.make_extractor``,
which defaults to Claude. This module is used by the benchmark command and tests.
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from .llm_claude import DEFAULT_PRO_MODEL, ClaudeExtractor, GLMExtractor

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# OpenAI-compatible chat-completions providers (OpenAI, Gemini, any compatible)
# ─────────────────────────────────────────────────────────────────────────────

class OpenAIChatExtractor(ClaudeExtractor):
    """Vision extraction through an OpenAI-compatible Chat Completions endpoint.

    Same prompts, same JSON contract, same recording as Claude: only the request
    shape differs. The image goes first as a base64 data URL, then the prompt
    text, mirroring Claude's message order.
    """

    PROVIDER = "openai"
    KEY_ENVS: Tuple[str, ...] = ("OPENAI_API_KEY",)
    BASE_URL_ENV = "OPENAI_BASE_URL"
    DEFAULT_BASE_URL: Optional[str] = None      # None = SDK default (api.openai.com)
    DEFAULT_MODEL = "gpt-5.1"

    def __init__(
        self,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        debug_dir: Optional[Path] = None,
        token_budget: Optional[int] = None,
        client: Any = None,
    ):
        # Does NOT call ClaudeExtractor.__init__ (that needs ANTHROPIC_API_KEY).
        self.model = model or self.DEFAULT_MODEL
        if client is None:
            self.api_key = api_key or next((os.getenv(k) for k in self.KEY_ENVS if os.getenv(k)), None)
            if not self.api_key:
                raise RuntimeError(f"{' / '.join(self.KEY_ENVS)} is not set — needed for provider "
                                   f"'{self.PROVIDER}'.")
            try:
                from openai import OpenAI  # type: ignore
            except ImportError as exc:
                raise RuntimeError(f"provider '{self.PROVIDER}' needs the 'openai' package: "
                                   "pip install openai") from exc
            url = base_url or os.getenv(self.BASE_URL_ENV) or self.DEFAULT_BASE_URL
            client = OpenAI(api_key=self.api_key, base_url=url) if url else OpenAI(api_key=self.api_key)
        else:
            self.api_key = api_key or "injected-client"
        self.client = client
        self._init_common(debug_dir=debug_dir, token_budget=token_budget)

    # Reasoning models (o-series, gpt-5*) reject `max_tokens` and any temperature
    # but the default; they take `max_completion_tokens`, whose budget includes
    # hidden reasoning tokens — so give them the same thinking headroom Claude's
    # adaptive-thinking models get (model_request_kwargs) rather than a cap that
    # silently truncates the JSON.
    def request_kwargs(self, max_tokens: int) -> Dict[str, Any]:
        m = self.model.lower()
        if m.startswith(("o1", "o3", "o4", "gpt-5")):
            return {"max_completion_tokens": max_tokens + 16000}
        return {"max_tokens": max_tokens, "temperature": 0.0}

    def _invoke_model(self, *, prompt: str, image_b64: str, media_type: str, max_tokens: int,
                      context: str, slug: str) -> Optional[Dict[str, Any]]:
        max_attempts = 4
        backoff_seconds = [2.0, 5.0, 10.0]
        resp = None
        data_url = f"data:{media_type};base64,{image_b64}"
        for attempt in range(1, max_attempts + 1):
            try:
                self._apply_request_pacing(context)
                resp = self.client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "user", "content": [
                        {"type": "image_url", "image_url": {"url": data_url}},
                        {"type": "text", "text": prompt},
                    ]}],
                    **self.request_kwargs(max_tokens),
                )
                break
            except Exception as e:  # the openai SDK has its own exception tree
                self._append_error_csv({
                    "timestamp": datetime.now().isoformat(), "context": context,
                    "stage": f"{self.PROVIDER}_api_retryable", "error_type": type(e).__name__,
                    "error_message": str(e)[:400],
                })
                if attempt == max_attempts or not _is_retryable(e):
                    self._write_debug_file(f"calls/{slug}/error.json", json.dumps({
                        "context": context, "attempt": attempt, "provider": self.PROVIDER,
                        "error_type": type(e).__name__, "error_message": str(e)}, indent=2))
                    raise
                sleep_s = backoff_seconds[min(attempt - 1, len(backoff_seconds) - 1)]
                logger.warning("%s: transient %s error (%s), attempt %d/%d; retrying in %.1fs",
                               context, self.PROVIDER, type(e).__name__, attempt, max_attempts, sleep_s)
                time.sleep(sleep_s)
        if resp is None:
            return None
        return normalize_chat_completion(resp)


class GeminiExtractor(OpenAIChatExtractor):
    """Google Gemini through its OpenAI-compatible endpoint (no extra SDK)."""

    PROVIDER = "gemini"
    KEY_ENVS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")
    BASE_URL_ENV = "GEMINI_BASE_URL"
    DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
    DEFAULT_MODEL = "gemini-2.5-pro"

    def request_kwargs(self, max_tokens: int) -> Dict[str, Any]:
        # Gemini 2.5 "thinks" inside the completion budget too.
        return {"max_tokens": max_tokens + 16000, "temperature": 0.0}


def _is_retryable(err: Exception) -> bool:
    status = getattr(err, "status_code", None)
    if status is not None:
        return int(status) in {408, 409, 429} or int(status) >= 500
    return type(err).__name__ in {"APIConnectionError", "APITimeoutError", "RateLimitError",
                                  "ConnectionError", "TimeoutError"}


def normalize_chat_completion(resp: Any) -> Dict[str, Any]:
    """OpenAI-style response -> the provider-agnostic dict ``_call`` consumes.

    finish_reason "length" maps to Anthropic's "max_tokens" so the truncation
    check in ``_call`` works for every provider; "content_filter" is kept as is
    (it is the closest thing these APIs have to a refusal).
    """
    choices = getattr(resp, "choices", None) or []
    choice = choices[0] if choices else None
    message = getattr(choice, "message", None) if choice else None
    content = getattr(message, "content", "") if message else ""
    if isinstance(content, list):   # some compatible servers return content parts
        content = "".join(str(p.get("text", "")) if isinstance(p, dict) else str(p) for p in content)
    finish = getattr(choice, "finish_reason", None) if choice else None
    usage = getattr(resp, "usage", None)
    out: Dict[str, Any] = {
        "text": content if isinstance(content, str) else str(content or ""),
        "input_tokens": int(getattr(usage, "prompt_tokens", 0) or 0) if usage else 0,
        "output_tokens": int(getattr(usage, "completion_tokens", 0) or 0) if usage else 0,
        "stop_reason": "max_tokens" if finish == "length" else (finish or None),
    }
    # Some gateways (e.g. OpenRouter) report the billed cost per call.
    cost = getattr(usage, "cost", None) if usage else None
    if isinstance(cost, (int, float)):
        out["provider_cost_usd"] = float(cost)
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Recorded replay — answers from debug/calls, never a model
# ─────────────────────────────────────────────────────────────────────────────

class ReplayMiss(RuntimeError):
    """A call the recording cannot answer. Raised instead of any network call."""


@dataclass
class RecordedCall:
    call_dir: str
    context: str
    invocation: int
    data: Optional[Dict[str, Any]]     # response_parsed.json (encoded-image frame), None if absent
    stop_reason: Optional[str]
    usage: Dict[str, Any]
    model: Optional[str]
    requested_at: Optional[str]
    completed_at: Optional[str]


EMPTY_ANSWERS = (None, {}, {"legend_rows": []}, {"structures": []})


def load_recording(calls_dir: Path) -> List[RecordedCall]:
    """Read every ``debug/calls/<slug>/`` in call order.

    An invocation starts at each ``page_map`` call (see
    tests/test_page_cage_pipeline_replay.py): the same context string recurs once
    per page_map pass, so (invocation, context) is the faithful key — context
    alone would hand pass 2 the answers of pass 1.
    """
    out: List[RecordedCall] = []
    inv = 0
    for d in sorted(p for p in Path(calls_dir).iterdir() if p.is_dir()):
        req_p = d / "request.json"
        if not req_p.exists():
            continue
        req = json.loads(req_p.read_text(encoding="utf-8"))
        ctx = str(req.get("context") or "")
        inv += ctx.startswith("page_map")
        parsed_p, result_p = d / "response_parsed.json", d / "result.json"
        data = json.loads(parsed_p.read_text(encoding="utf-8")) if parsed_p.exists() else None
        result = json.loads(result_p.read_text(encoding="utf-8")) if result_p.exists() else {}
        out.append(RecordedCall(
            call_dir=d.name, context=ctx, invocation=inv, data=data,
            stop_reason=result.get("stop_reason") or "end_turn",
            usage=dict(result.get("usage") or {}), model=req.get("model"),
            requested_at=result.get("requested_at") or req.get("requested_at"),
            completed_at=result.get("completed_at"),
        ))
    return out


class ReplayExtractor(ClaudeExtractor):
    """Serve a run's recorded answers through the REAL ``_call`` path.

    The answer for each call comes in where the exact cache would, so box
    normalisation, debug artifacts and everything downstream run exactly as in a
    live call. ``_invoke_model`` raises ``ReplayMiss`` — there is no client.

    ``served`` / ``misses`` / ``unused_nonempty`` tell the caller whether the
    replay was faithful: a miss means the current code asked for a call the
    recording never made; an unused non-empty answer means it skipped one.
    """

    def __init__(self, calls_dir: Path, debug_dir: Optional[Path] = None,
                 token_budget: Optional[int] = None, model: Optional[str] = None):
        self.api_key = "replay-no-key"
        self.client = None
        self.recording = load_recording(Path(calls_dir))
        self.model = model or next((c.model for c in self.recording if c.model), None) or "replay"
        self._init_common(debug_dir=debug_dir, token_budget=token_budget)
        self._exact_cache_enabled = True     # the "cache" IS the recording
        self._queues: Dict[Tuple[int, str], Deque[RecordedCall]] = defaultdict(deque)
        for c in self.recording:
            self._queues[(c.invocation, c.context)].append(c)
        self._invocation = 0
        self._key: Optional[Tuple[int, str]] = None
        self.served: List[RecordedCall] = []
        self.misses: List[Tuple[int, str]] = []

    def _call(self, prompt, image, max_tokens, context=""):
        self._invocation += str(context).startswith("page_map")
        self._key = (self._invocation, str(context))
        return super()._call(prompt, image, max_tokens, context=context)

    def _apply_request_pacing(self, context: str) -> None:
        return None

    def _load_exact_cache(self, cache_path: Path) -> Optional[Dict[str, Any]]:
        q = self._queues.get(self._key) if self._key else None
        if not q:
            self.misses.append(self._key or (self._invocation, ""))
            raise ReplayMiss(f"no recorded answer for call {self._key!r}")
        rec = q.popleft()
        if rec.data is None:
            self.misses.append(self._key or (self._invocation, ""))
            raise ReplayMiss(f"recorded call {rec.call_dir} has no parsed response")
        self.served.append(rec)
        return {"data": json.loads(json.dumps(rec.data)), "stop_reason": rec.stop_reason,
                "cached_at": rec.completed_at}

    def _save_exact_cache(self, cache_path: Path, *, data, metadata) -> None:
        return None

    def _invoke_model(self, **kwargs):
        raise ReplayMiss("replay extractor never calls a model")

    @property
    def unused_nonempty(self) -> List[RecordedCall]:
        return [c for q in self._queues.values() for c in q if c.data not in EMPTY_ANSWERS]


# ─────────────────────────────────────────────────────────────────────────────
# Registry
# ─────────────────────────────────────────────────────────────────────────────

ExtractorFactory = Callable[..., ClaudeExtractor]


def _anthropic(model: str, **kw) -> ClaudeExtractor:
    return ClaudeExtractor(model=model or DEFAULT_PRO_MODEL, **kw)


def _glm(model: str, **kw) -> ClaudeExtractor:
    return GLMExtractor(model=model or None, **kw)


def _replay(arg: str, **kw) -> ClaudeExtractor:
    return ReplayExtractor(Path(arg), **kw)


PROVIDERS: Dict[str, ExtractorFactory] = {
    "anthropic": _anthropic,
    "openai": lambda model, **kw: OpenAIChatExtractor(model=model or None, **kw),
    "gemini": lambda model, **kw: GeminiExtractor(model=model or None, **kw),
    "glm": _glm,
    "replay": _replay,
}
ALIASES = {"claude": "anthropic", "google": "gemini", "zai": "glm", "zhipu": "glm", "gpt": "openai"}


def register_provider(name: str, factory: ExtractorFactory) -> None:
    """Add a provider (tests register fakes here; nothing else is global)."""
    PROVIDERS[name.lower()] = factory


def parse_spec(spec: str) -> Tuple[str, str]:
    """'openai:gpt-5.1' -> ('openai', 'gpt-5.1'); a bare model name means anthropic."""
    s = str(spec or "").strip()
    if ":" in s:
        provider, model = s.split(":", 1)
        provider = ALIASES.get(provider.strip().lower(), provider.strip().lower())
        if provider not in PROVIDERS:
            # A typo ("opneai:gpt-5") must not quietly become an Anthropic model name.
            raise ValueError(f"unknown provider {provider!r} in {spec!r}; known: {sorted(PROVIDERS)}")
        return provider, model.strip()
    return "anthropic", s


def build_extractor(spec: str, *, debug_dir: Optional[Path] = None,
                    token_budget: Optional[int] = None) -> ClaudeExtractor:
    provider, model = parse_spec(spec)
    return PROVIDERS[provider](model, debug_dir=debug_dir, token_budget=token_budget)


def spec_slug(spec: str) -> str:
    provider, model = parse_spec(spec)
    tail = Path(model).name if provider == "replay" else model
    raw = f"{provider}-{tail}"
    return "".join(ch if ch.isalnum() or ch in "-._" else "_" for ch in raw)[:80]
