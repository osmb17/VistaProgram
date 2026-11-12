"""
Hard spending cap for live benchmark runs (bench only; production never imports this).

Every billable request in the process goes through ``Messages.create`` (anthropic)
or ``Completions.create`` (openai, used for OpenAI / Gemini / GLM). While
``SpendGuard.installed()`` is active both are patched at the CLASS, so every
client is covered: extractor clients, the instructor JSON-repair client, and any
stray client the pipeline builds.

Before each request the guard reserves its WORST-CASE cost:

    input  <= text chars / 2  +  per image ceil(w*h / 512) + 512  +  1000 overhead
    output <= the request's own max_tokens / max_completion_tokens

(each provider's real tokenisation is lower: Claude ~w*h/750 per image, OpenAI
~170 per 512 px tile, Gemini 258 per 768 px tile; English prompts run ~4 chars
per token). The request is refused BEFORE it is sent when

    spent + outstanding reservations + this worst case > cap.

After the response the reservation is replaced by the billed usage. A request
that raises keeps its full reservation (it may have been billed). Fail-closed:
a model with no verified price, or a request with no output limit, is refused.

No retries: the SDK's own retries are set to 0 on the calling client, and only
one request is allowed per ``attempt_scope`` (one ``_invoke_model`` call), so the
extractors' retry loops and the instructor repair call cannot send a second
request. Once the cap trips, every later request is refused (``tripped``), so a
pipeline that swallows extractor errors still cannot spend.

Every request (allowed or refused) is appended to a JSONL ledger. ``spent`` is
read back from that ledger at start, so restarting a benchmark with the same
ledger cannot reset the budget.
"""
from __future__ import annotations

import base64
import contextlib
import contextvars
import io
import json
import math
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, NoReturn, Optional, Tuple

_IMAGE_TOKENS_PER_PIXEL = 1 / 512
_IMAGE_TOKEN_PAD = 512
_CHARS_PER_TOKEN = 2
_REQUEST_OVERHEAD = 1000
_CACHE_WRITE_FACTOR = 1.25      # anthropic cache writes bill 1.25x input

# Inside an _invoke_model call: a one-element list counting requests sent.
_ATTEMPTS: contextvars.ContextVar[Optional[List[int]]] = contextvars.ContextVar("_spend_attempts", default=None)


class BudgetExceeded(RuntimeError):
    """A request was refused before it was sent. Not retryable."""


def _image_tokens(b64: str) -> int:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(base64.b64decode(b64))) as im:
            w, h = im.size
    except Exception:
        # Undecodable: bound by bytes (no tokenizer gives more than 1 token / 3 bytes).
        return math.ceil(len(b64) * 3 / 4 / 3) + _IMAGE_TOKEN_PAD
    return math.ceil(w * h * _IMAGE_TOKENS_PER_PIXEL) + _IMAGE_TOKEN_PAD


def input_upper_bound(kwargs: Dict[str, Any]) -> int:
    """Conservative input-token bound for an anthropic or openai-chat request."""
    tokens = _REQUEST_OVERHEAD
    texts: List[str] = []
    system = kwargs.get("system")
    if isinstance(system, str):
        texts.append(system)
    for k in ("tools", "response_format"):
        if kwargs.get(k):
            texts.append(json.dumps(kwargs[k], default=str))
    for msg in kwargs.get("messages") or []:
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, str):
            texts.append(content)
            continue
        for part in content or []:
            if not isinstance(part, dict):
                texts.append(str(part))
                continue
            t = part.get("type")
            if t == "text":
                texts.append(str(part.get("text") or ""))
            elif t == "image":                                     # anthropic
                tokens += _image_tokens(str((part.get("source") or {}).get("data") or ""))
            elif t == "image_url":                                 # openai-compatible
                url = str((part.get("image_url") or {}).get("url") or "")
                tokens += _image_tokens(url.split(",", 1)[1] if url.startswith("data:") else "")
            else:
                texts.append(json.dumps(part, default=str))
    tokens += math.ceil(sum(len(t) for t in texts) / _CHARS_PER_TOKEN)
    return tokens


def output_limit(kwargs: Dict[str, Any]) -> Optional[int]:
    v = kwargs.get("max_tokens") or kwargs.get("max_completion_tokens")
    return int(v) if v else None


def billed_tokens(resp: Any) -> Tuple[int, int]:
    """(input, output) tokens billed for a response from either SDK."""
    u = getattr(resp, "usage", None)
    if u is None:
        return 0, 0
    if hasattr(u, "prompt_tokens"):                              # openai-compatible
        return int(getattr(u, "prompt_tokens", 0) or 0), int(getattr(u, "completion_tokens", 0) or 0)
    tin = int(getattr(u, "input_tokens", 0) or 0)
    tin += math.ceil(int(getattr(u, "cache_creation_input_tokens", 0) or 0) * _CACHE_WRITE_FACTOR)
    tin += int(getattr(u, "cache_read_input_tokens", 0) or 0)  # billed lower; counted at full price
    return tin, int(getattr(u, "output_tokens", 0) or 0)


class SpendGuard:
    def __init__(self, cap_usd: float, prices: Dict[str, tuple], ledger: Path, *, no_retry: bool = True):
        if cap_usd <= 0:
            raise ValueError("cap_usd must be positive")
        self.cap = float(cap_usd)
        self.prices = dict(prices)
        self.ledger = Path(ledger)
        self.no_retry = no_retry
        self.outstanding = 0.0
        self.tripped: Optional[str] = None
        self.underestimates = 0
        self._lock = threading.Lock()
        self.spent = 0.0
        if self.ledger.exists():
            for line in self.ledger.read_text().splitlines():
                if line.strip():
                    self.spent += float(json.loads(line).get("charged_usd") or 0.0)

    # ── accounting ──────────────────────────────────────────────────────────
    @property
    def remaining(self) -> float:
        return self.cap - self.spent - self.outstanding

    def _price(self, model: str) -> tuple:
        p = self.prices.get(model)
        if not p:
            raise BudgetExceeded(f"no verified price for model {model!r}; refusing (fail closed)")
        return p

    def worst_case(self, model: str, kwargs: Dict[str, Any]) -> Tuple[float, int, int]:
        pin, pout = self._price(model)
        out = output_limit(kwargs)
        if not out:
            raise BudgetExceeded(f"request to {model!r} has no output limit; refusing (unbounded)")
        tin = input_upper_bound(kwargs)
        return (tin * pin + out * pout) / 1e6, tin, out

    def _log(self, rec: Dict[str, Any]) -> None:
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger.open("a") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")

    def _refuse(self, model: str, why: str, worst: Optional[float] = None) -> NoReturn:
        self._log({"t": time.time(), "model": model, "status": "refused", "why": why,
                   "worst_usd": worst, "charged_usd": 0.0, "spent_usd": round(self.spent, 6)})
        raise BudgetExceeded(why)

    # ── the patched call ────────────────────────────────────────────────────
    def guarded(self, orig, resource, args, kwargs):
        model = str(kwargs.get("model") or "")
        with self._lock:
            if self.tripped:
                self._refuse(model, f"budget guard tripped earlier: {self.tripped}")
            attempts = _ATTEMPTS.get()
            if self.no_retry:
                if attempts is None:
                    self._refuse(model, "request outside a metered model call (e.g. JSON repair); blocked")
                if attempts[0] >= 1:
                    self._refuse(model, "retry blocked (no-retry mode)")
            try:
                worst, tin_max, out_max = self.worst_case(model, kwargs)
            except BudgetExceeded as e:
                self._refuse(model, str(e))
                raise
            if worst > self.remaining:
                self.tripped = (f"next request worst case ${worst:.4f} > remaining ${self.remaining:.4f} "
                                f"of ${self.cap:.2f}")
                self._refuse(model, self.tripped, worst)
            self.outstanding += worst
            if attempts is not None:
                attempts[0] += 1
        client = getattr(resource, "_client", None)
        if client is not None and self.no_retry:
            client.max_retries = 0                     # no hidden SDK retries
        t0 = time.time()
        try:
            resp = orig(resource, *args, **kwargs)
        except BaseException as exc:
            with self._lock:
                self.outstanding -= worst
                self.spent += worst                    # may have been billed: keep it charged
                self._log({"t": t0, "model": model, "status": "error", "error": type(exc).__name__,
                           "worst_usd": round(worst, 6), "charged_usd": round(worst, 6),
                           "spent_usd": round(self.spent, 6)})
            raise
        tin, tout = billed_tokens(resp)
        pin, pout = self._price(model)
        actual = (tin * pin + tout * pout) / 1e6
        with self._lock:
            self.outstanding -= worst
            charged = max(actual, 0.0) if (tin or tout) else worst   # no usage reported: keep worst
            if tin > tin_max or tout > out_max:
                self.underestimates += 1
            self.spent += charged
            self._log({"t": t0, "model": model, "status": "ok", "input_tokens": tin, "output_tokens": tout,
                       "input_bound": tin_max, "output_bound": out_max, "worst_usd": round(worst, 6),
                       "charged_usd": round(charged, 6), "spent_usd": round(self.spent, 6),
                       "latency_s": round(time.time() - t0, 3)})
        return resp

    @contextlib.contextmanager
    def installed(self) -> Iterator["SpendGuard"]:
        from anthropic.resources.messages import Messages
        from openai.resources.chat.completions import Completions
        guard = self
        saved = []
        for cls in (Messages, Completions):
            orig: Any = getattr(cls, "create")

            def patched(resource, *args, _orig=orig, **kwargs):
                return guard.guarded(_orig, resource, args, kwargs)
            saved.append((cls, orig))
            setattr(cls, "create", patched)
        try:
            yield self
        finally:
            for cls, orig in saved:
                setattr(cls, "create", orig)


@contextlib.contextmanager
def attempt_scope() -> Iterator[None]:
    """One logical model call (one ``_invoke_model``): allows exactly one request."""
    token = _ATTEMPTS.set([0])
    try:
        yield
    finally:
        _ATTEMPTS.reset(token)
