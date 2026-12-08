from __future__ import annotations

from typing import Optional, Dict, Any
import os
import json
import re
import base64
import hashlib
from io import BytesIO
import logging
from datetime import datetime
import time
from pathlib import Path

from PIL import Image
import anthropic
from dotenv import load_dotenv
import importlib

load_dotenv()

# Prompt profile switch:
# - stable (default): proven high-accuracy structure prompts
# - latest: current experimental prompt set
#
# This lets us preserve new prompt work without forcing it onto accuracy-critical
# runs. Use env var VISTA_PROMPT_PROFILE=latest to opt into newer behavior.
_prompt_profile = str(os.getenv("VISTA_PROMPT_PROFILE", "stable")).strip().lower()
_prompt_module_name = ".prompts_stable" if _prompt_profile in {"stable", "accuracy", "baseline"} else ".prompts"
try:
    prompts = importlib.import_module(_prompt_module_name, package=__package__)
except Exception:
    # Safety fallback: never break extraction due to profile import issues.
    prompts = importlib.import_module(".prompts", package=__package__)

logger = logging.getLogger(__name__)
RESAMPLE_LANCZOS = Image.Resampling.LANCZOS


# The model answers in the pixel frame of the image AS THE API PRESENTS IT.
# Measured 2026-10-26 (claude-opus-5-5, benchmark/... frame probe): images up to
# 2560 px on the long edge and ~3.7 MP reach the model unchanged and boxes come
# back in sent-image pixels (scale 1.000); larger images are downscaled by the
# API (7900x5266 -> ~2370x1574, 4000x1000 -> 2560x640) and boxes come back in
# THAT frame, which the old code read as the 7900 px frame (SB3126 Detail 1
# crop landed in the top-left corner). Encoding within the budget makes the
# encoded frame and the model's frame the same image, so every box transform
# below stays exact. Override per deployment with the env vars.
MODEL_IMAGE_MAX_EDGE = int(os.getenv("VISTA_MODEL_IMAGE_MAX_EDGE", "2560"))
MODEL_IMAGE_MAX_PIXELS = int(os.getenv("VISTA_MODEL_IMAGE_MAX_PIXELS", "3600000"))


def model_view_size(w: int, h: int, max_dim: Optional[int] = None,
                    max_pixels: Optional[int] = None) -> tuple[int, int]:
    """Largest size <= (w, h), same aspect ratio, inside the model image budget."""
    max_dim = MODEL_IMAGE_MAX_EDGE if max_dim is None else max_dim
    max_pixels = MODEL_IMAGE_MAX_PIXELS if max_pixels is None else max_pixels
    if w <= 0 or h <= 0:
        raise ValueError(f"invalid image size {w}x{h}")
    scale = min(1.0, max_dim / float(max(w, h)), (max_pixels / float(w * h)) ** 0.5)
    if scale >= 1.0:
        return w, h
    return max(1, int(w * scale)), max(1, int(h * scale))


def _shrink_if_needed(img: Image.Image, max_dim: Optional[int] = None,
                      max_pixels: Optional[int] = None) -> Image.Image:
    w, h = img.size
    new_w, new_h = model_view_size(w, h, max_dim, max_pixels)
    if (new_w, new_h) == (w, h):
        return img
    return img.resize((new_w, new_h), RESAMPLE_LANCZOS)


def _b64_png(img: Image.Image) -> str:
    """
    Backwards-compatible helper retained for older callers.
    """
    img = _shrink_if_needed(img)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def _encode_image_for_api(
    img: Image.Image,
    max_bytes: int = 5 * 1024 * 1024 - 8192,
) -> tuple[str, str, int]:
    """
    Encode an image for Anthropic messages API with hard size guardrails.

    Returns:
    - media_type: "image/png" or "image/jpeg"
    - b64_data: base64-encoded bytes
    - raw_size_bytes: encoded raw image byte size before base64

    Why this exists:
    - Some rendered plan pages exceed Anthropic's 5MB image limit.
    - A hard limit prevents deterministic run failures like:
      "image exceeds 5 MB maximum".
    """
    # Start with downscaled PNG for best OCR fidelity.
    work = _shrink_if_needed(img)

    def _try_png(im: Image.Image) -> Optional[tuple[str, str, int]]:
        b = BytesIO()
        im.save(b, format="PNG")
        raw = b.getvalue()
        if len(raw) <= max_bytes:
            return ("image/png", base64.b64encode(raw).decode("utf-8"), len(raw))
        return None

    png = _try_png(work)
    # Keep a safety buffer below Anthropic's 5MB limit to avoid edge-case rejects.
    # If PNG is close to the limit, use JPEG instead.
    if png is not None and png[2] <= 4_000_000:
        return png

    # If PNG is too large, switch to JPEG with progressive quality + downscale.
    # Keep deterministic sequence for repeatability.
    if work.mode not in ("RGB", "L"):
        work = work.convert("RGB")

    jpeg_qualities = [85, 75, 65, 55, 45]
    scale = 1.0
    for _ in range(5):
        if scale < 0.999:
            new_w = max(256, int(work.size[0] * scale))
            new_h = max(256, int(work.size[1] * scale))
            resized = work.resize((new_w, new_h), RESAMPLE_LANCZOS)
        else:
            resized = work

        for q in jpeg_qualities:
            b = BytesIO()
            resized.save(b, format="JPEG", quality=q, optimize=True)
            raw = b.getvalue()
            if len(raw) <= max_bytes:
                return ("image/jpeg", base64.b64encode(raw).decode("utf-8"), len(raw))
        scale *= 0.85

    # Final fallback: highly compressed JPEG at 0.5× scale.
    # NOTE: We do NOT assert len(raw) <= max_bytes here — for very large drawings
    # even quality=35 at 0.5× may exceed the limit.  Log a warning so the caller
    # can handle the API rejection rather than getting a silent bad payload.
    final = work.resize(
        (max(256, int(work.size[0] * 0.5)), max(256, int(work.size[1] * 0.5))),
        RESAMPLE_LANCZOS,
    )
    b = BytesIO()
    final.save(b, format="JPEG", quality=35, optimize=True)
    raw = b.getvalue()
    if len(raw) > max_bytes:
        import logging as _logging
        _logging.getLogger(__name__).warning(
            "_encode_image_for_api: final fallback still exceeds max_bytes "
            "(%d > %d); API call may be rejected — consider reducing DPI or "
            "enabling region-split to process smaller image tiles.",
            len(raw), max_bytes,
        )
    return ("image/jpeg", base64.b64encode(raw).decode("utf-8"), len(raw))


def _fix_unescaped_inch_symbols(t: str) -> str:
    """
    Escape unescaped inch-mark characters (") that appear inside JSON string values.

    The LLM occasionally uses ASCII double-quote as an inches symbol, e.g.:
        "structure_ref": "TYP. BOLLARD FOOTING 1'-1" / 17"

    That unescaped " immediately closes the JSON string and breaks json.loads().

    Safe heuristic: replace  digit + " + (space/letter/slash)  with  digit + \" + same.
    This targets patterns like  1" CLR, 1'-1" / 17, 2" cover  while NOT touching
    string-closing quotes that are followed by  ,  }  ]  :  or end-of-line.
    """
    return re.sub(r'(\d)"(?=\s*[A-Za-z/|])', r'\1\\"', t)


def _clean_json_text(t: str) -> str:
    t = t.strip()
    if t.startswith("```json"):
        t = t[7:]
    elif t.startswith("```"):
        t = t[3:]
    if t.endswith("```"):
        t = t[:-3]
    return t.strip()


def _try_extract_first_json_object(text: str) -> Optional[Dict[str, Any]]:
    """
    Recover first JSON object from mixed model output.

    Typical failure this fixes:
    - model returns valid JSON and then appends explanation prose
    - strict json.loads() fails with "Extra data"

    Strategy (in order):
    1. Scan for first '{' that yields a dict WITH a 'structures' key — avoids
       accidentally returning a nested sub-dict (e.g. a dimensions object).
    2. Pre-process the text to escape unescaped inch symbols (e.g. 1'-1" / 17)
       then retry the structures-aware scan.
    3. Last resort: return the first parseable dict regardless of keys
       (original behaviour, preserves backward compatibility).
    """
    if not text:
        return None
    decoder = json.JSONDecoder()

    # Pass 1: prefer objects that contain 'structures' key
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            obj, _end = decoder.raw_decode(text[i:])
            if isinstance(obj, dict) and "structures" in obj:
                return obj
        except Exception:
            continue

    # Pass 2: fix unescaped inch symbols then retry with structures preference
    fixed = _fix_unescaped_inch_symbols(text)
    if fixed != text:
        try:
            obj = json.loads(fixed)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        for i, ch in enumerate(fixed):
            if ch != "{":
                continue
            try:
                obj, _end = decoder.raw_decode(fixed[i:])
                if isinstance(obj, dict) and "structures" in obj:
                    return obj
            except Exception:
                continue

    # Pass 3: last resort — return any parseable dict (original behaviour)
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            obj, _end = decoder.raw_decode(text[i:])
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue

    return None


# Models that reject any non-default sampling parameter (temperature/top_p/top_k)
# with a 400: Claude Opus 4.7 and later (Opus 5.5) and the Sonnet 5 line (Sonnet
# 5.5). Matched by prefix so dated/undated IDs of the same model agree.
_NO_SAMPLING_PARAM_MODEL_PREFIXES = ("claude-opus-4-7", "claude-opus-5", "claude-sonnet-5")


def accepts_temperature(model: Optional[str]) -> bool:
    """False for models that reject a non-default temperature."""
    m = str(model or "").strip().lower()
    return not any(m.startswith(p) for p in _NO_SAMPLING_PARAM_MODEL_PREFIXES)


def sampling_kwargs(model: Optional[str]) -> Dict[str, Any]:
    """temperature=0.0 where the model accepts it (unchanged Sonnet behavior); omitted otherwise."""
    return {"temperature": 0.0} if accepts_temperature(model) else {}


# Model for NEW CNStruct PRO jobs (API upload default and the fallback for any
# job row without a stored model). Also the library/CLI default.
# There is no automatic fallback to another model: a failed Opus call fails the
# job with its error.
DEFAULT_PRO_MODEL = "claude-opus-5-5"

# Models Anthropic has retired: a call to one fails. Job rows may still name
# them (history is kept); live_model() picks what a NEW call on such a row uses.
RETIRED_MODELS = frozenset({
    "claude-sonnet-4-5-20250929",   # retired 2026-11-30
})


def live_model(model: Optional[str]) -> str:
    """``model`` when it can still be called, else DEFAULT_PRO_MODEL (blank too)."""
    name = str(model or "").strip()
    return DEFAULT_PRO_MODEL if not name or name in RETIRED_MODELS else name


# Opus 5.x request shape, as validated live on G06/G07 (2026-10-13, benchmark
# client opus55_high): effort "high" and a fixed thinking headroom added to each
# call's max_tokens, so reasoning cannot truncate the JSON answer. 7000 (largest
# pipeline call) + 14000 = 21000 stays under the SDK's non-streaming limit.
# Applies to Opus 5.x and Sonnet 5.x (both think by default and reject
# temperature); every other model's request is unchanged.
OPUS5_THINKING_HEADROOM = 14000
OPUS5_EFFORT = "high"


def model_request_kwargs(model: Optional[str], max_tokens: int) -> Dict[str, Any]:
    """messages.create kwargs that depend on the model (max_tokens, sampling, effort)."""
    m = str(model or "").strip().lower()
    if m.startswith(("claude-opus-5", "claude-sonnet-5")):
        return {"max_tokens": int(max_tokens) + OPUS5_THINKING_HEADROOM,
                "output_config": {"effort": OPUS5_EFFORT}}
    return {"max_tokens": int(max_tokens), **sampling_kwargs(model)}


def thinking_kwargs(model: Optional[str]) -> Dict[str, Any]:
    """Ask Opus/Sonnet 5.x extraction calls to return a summary of their thinking.

    These models always think; by default the API returns the thinking text empty.
    display "summarized" changes only what comes back (billing and the answer are the
    same), so the summary can be saved as calls/<slug>/thinking.txt for review.
    VISTA_THINKING_SUMMARY=0 turns it off. Not part of the exact-cache key.
    """
    m = str(model or "").strip().lower()
    if os.getenv("VISTA_THINKING_SUMMARY", "1").strip() == "0":
        return {}
    if m.startswith(("claude-opus-5", "claude-sonnet-5")):
        return {"thinking": {"type": "adaptive", "display": "summarized"}}
    return {}


def _try_repair_with_instructor(client: anthropic.Anthropic, bad_text: str, model: str, context: str) -> Optional[Dict[str, Any]]:
    """
    Last-resort JSON repair using instructor + Anthropic.

    Called only when ALL of our own JSON fixers have already failed.
    Makes one extra API call (cheap — text only, no image) asking Claude to
    reformat the malformed output into valid JSON.

    Why instructor here:
    - instructor.from_anthropic() uses tool_use under the hood, which forces
      the model to return structured output matching the Pydantic schema.
    - We get a guaranteed-valid dict back, never another JSONDecodeError.

    Returns the repaired dict on success, None if instructor is unavailable
    or the repair call itself fails.
    """
    try:
        import instructor
        from pydantic import BaseModel, Field

        class _Repaired(BaseModel):
            structures: list = Field(default_factory=list)

        ic = instructor.from_anthropic(client)
        result = ic.messages.create(
            model=model,
            max_tokens=4096,
            **sampling_kwargs(model),
            messages=[{
                "role": "user",
                "content": (
                    "The text below is a malformed JSON response from a rebar extraction step. "
                    "It failed to parse. Please extract any valid rebar structure data from it "
                    "and return it as a properly formatted JSON object with a 'structures' array. "
                    "If no valid data can be recovered, return an empty structures list.\n\n"
                    f"MALFORMED TEXT:\n{bad_text[:3000]}"
                ),
            }],
            response_model=_Repaired,
        )
        return {"structures": result.structures}
    except ImportError:
        logger.debug("instructor not available — skipping JSON repair attempt.")
        return None
    except Exception as repair_err:
        logger.debug("%s: instructor JSON repair failed: %s", context, repair_err)
        return None


def _is_likely_dns_or_network_resolution_error(err: Exception) -> bool:
    """
    Detect infrastructure-level connectivity failures that retries cannot fix.

    Why this exists:
    - We observed repeated Anthropic APIConnectionError failures such as:
      "nodename nor servname provided, or not known"
    - Retrying these errors multiple times only wastes runtime and credits.
    - A fast deterministic check lets callers fail quickly with a clear signal.
    """
    # Walk error chain because Anthropic often wraps low-level httpx/httpcore
    # errors as a generic "Connection error." top-level message.
    chain_text_parts = []
    cur: Optional[BaseException] = err
    visited = 0
    while cur is not None and visited < 8:
        chain_text_parts.append(str(cur))
        chain_text_parts.append(repr(cur))
        cur = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
        visited += 1
    text = " | ".join(chain_text_parts).lower()
    hard_fail_tokens = [
        "nodename nor servname",
        "name or service not known",
        "temporary failure in name resolution",
        "failed to resolve",
        "dns",
    ]
    return any(tok in text for tok in hard_fail_tokens)


class ClaudeExtractor:
    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = DEFAULT_PRO_MODEL,
        debug_dir: Optional[Path] = None,
        token_budget: Optional[int] = None,
    ):
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY")
        if not self.api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set (env or .env).")
        # Keep SDK retries explicit and low so we can apply our own deterministic
        # backoff policy below. This avoids compounding hidden retries with our
        # wrapper retries, which can otherwise produce long wait spikes.
        client_retries = int(os.getenv("VISTA_ANTHROPIC_CLIENT_RETRIES", "0"))
        self.client = anthropic.Anthropic(api_key=self.api_key, max_retries=max(0, client_retries))
        self.model = model
        self._init_common(debug_dir=debug_dir, token_budget=token_budget)

    def _init_common(self, *, debug_dir: Optional[Path] = None, token_budget: Optional[int] = None) -> None:
        """
        Provider-agnostic extractor state: counters, request pacing, token
        budget, exact-response cache, and debug location.

        Shared by ClaudeExtractor and any subclass (e.g. GLMExtractor) so that
        swapping the model provider never duplicates this bookkeeping — only the
        client construction and _invoke_model differ between providers.
        """
        self.debug_dir = Path(debug_dir) if debug_dir else None
        self._call_counter = 0
        # Global per-extractor pacing:
        # - min_request_interval_s smooths normal traffic to reduce burst 429s.
        # - cooldown_until_s applies adaptive cool-off after actual 429 responses.
        # Both are deterministic and safe for batch regressions.
        self._min_request_interval_s = max(0.0, float(os.getenv("VISTA_MIN_REQUEST_INTERVAL_SECONDS", "0.65")))
        self._next_allowed_request_ts = 0.0
        self._cooldown_until_ts = 0.0
        self._rate_limit_hits = 0
        self._last_rate_limit_ts = 0.0

        # ── Truncation tracking ──────────────────────────────────────────────
        # After every _call(), this is set to the Anthropic stop_reason string
        # ("end_turn" | "max_tokens" | "stop_sequence" | None).
        # Callers can check this to detect responses that were cut short.
        self._last_stop_reason: Optional[str] = None

        # ── Token budget (item 4) ────────────────────────────────────────────
        # Per-job budget read from env; overridden by constructor arg.
        _env_budget = os.getenv("CNSTRUCT_TOKEN_BUDGET_PER_JOB", "")
        _default_budget = int(_env_budget) if _env_budget.strip().isdigit() else None
        self._token_budget: Optional[int] = token_budget or _default_budget
        self._tokens_used: int = 0          # cumulative input+output tokens this extractor
        self._budget_warn_pct = 0.80        # warn at 80% of budget
        self._budget_warned: bool = False
        self.token_usage_log: list[Dict[str, Any]] = []  # per-call usage records
        self._exact_cache_enabled = str(os.getenv("VISTA_LLM_EXACT_CACHE", "1")).strip().lower() not in {"0", "false", "no"}
        self._exact_cache_dir = Path(os.getenv("VISTA_LLM_CACHE_DIR", "out/llm_exact_cache"))
        # Persist the exact image bytes sent to the API alongside each call so a
        # run can be replayed/evaluated offline. Content-addressed, so repeated
        # sends of one page image cost a single file. VISTA_DEBUG_SAVE_IMAGES=0
        # keeps every metadata field (digest included) but skips the payload.
        self._debug_save_images = str(
            os.getenv("VISTA_DEBUG_SAVE_IMAGES", "1")
        ).strip().lower() not in {"0", "false", "no"}

    def _exact_cache_path(self, prompt: str, image_b64: str, media_type: str, max_tokens: int) -> tuple[Path, Dict[str, str]]:
        prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        image_hash = hashlib.sha256(f"{media_type}:{image_b64}".encode("utf-8")).hexdigest()
        key_material = json.dumps(
            {
                "model": self.model,
                "max_tokens": max_tokens,
                "prompt_hash": prompt_hash,
                "image_hash": image_hash,
            },
            sort_keys=True,
        )
        cache_key = hashlib.sha256(key_material.encode("utf-8")).hexdigest()
        return self._exact_cache_dir / f"{cache_key}.json", {
            "cache_key": cache_key,
            "prompt_hash": prompt_hash,
            "image_hash": image_hash,
        }

    def _load_exact_cache(self, cache_path: Path) -> Optional[Dict[str, Any]]:
        if not self._exact_cache_enabled or not cache_path.exists():
            return None
        try:
            with open(cache_path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        data = payload.get("data")
        if not isinstance(data, dict):
            return None
        return payload

    def _save_exact_cache(self, cache_path: Path, *, data: Dict[str, Any], metadata: Dict[str, Any]) -> None:
        if not self._exact_cache_enabled:
            return
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            with open(cache_path, "w", encoding="utf-8") as handle:
                json.dump(
                    {
                        "cached_at": datetime.now().isoformat(),
                        **metadata,
                        "data": data,
                    },
                    handle,
                    indent=2,
                )
        except Exception as exc:
            logger.debug("Could not write exact LLM cache %s: %s", cache_path, exc)

    def _extract_retry_after_seconds(self, err: Exception) -> Optional[float]:
        """
        Try to read Retry-After from API error response headers.

        Returns None when unavailable/invalid.
        """
        resp = getattr(err, "response", None)
        headers = getattr(resp, "headers", None)
        if not headers:
            return None
        raw = headers.get("retry-after") if hasattr(headers, "get") else None
        if raw is None:
            return None
        try:
            val = float(raw)
            if val >= 0:
                return val
        except Exception:
            return None
        return None

    def _apply_request_pacing(self, context: str) -> None:
        """
        Apply deterministic pacing before each API call.

        Why this helps:
        - Batch runs can emit back-to-back calls with no spacing.
        - Small spacing usually reduces 429 bursts significantly while keeping
          throughput acceptable.
        """
        now = time.time()
        wait_s = max(0.0, self._next_allowed_request_ts - now, self._cooldown_until_ts - now)
        if wait_s > 0:
            logger.info("%s: pacing sleep %.2fs before Claude call.", context, wait_s)
            time.sleep(wait_s)
        # Reserve the next slot immediately to avoid micro-bursts.
        self._next_allowed_request_ts = max(time.time(), self._next_allowed_request_ts) + self._min_request_interval_s

    def _record_rate_limit_and_get_backoff(self, err: Exception, attempt: int) -> float:
        """
        Compute adaptive backoff after 429/rate-limit errors.
        """
        now = time.time()
        if (now - self._last_rate_limit_ts) <= 120:
            self._rate_limit_hits += 1
        else:
            self._rate_limit_hits = 1
        self._last_rate_limit_ts = now

        retry_after = self._extract_retry_after_seconds(err)
        # Progressive cool-off so repeated 429s quickly de-burst subsequent calls.
        adaptive = min(45.0, 2.0 + (self._rate_limit_hits * 2.0) + (attempt - 1) * 2.0)
        sleep_s = max(retry_after or 0.0, adaptive)
        self._cooldown_until_ts = max(self._cooldown_until_ts, now + sleep_s)
        return sleep_s

    def _safe_name(self, s: str) -> str:
        # Keep file names portable and deterministic for easy grep/diff.
        allowed = []
        for ch in (s or "unknown"):
            if ch.isalnum() or ch in {"-", "_"}:
                allowed.append(ch)
            else:
                allowed.append("_")
        return "".join(allowed)[:120]

    def _call_slug(self, context: str) -> str:
        self._call_counter += 1
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"{ts}_{self._call_counter:04d}_{self._safe_name(context)}"

    def _write_debug_file(self, rel_path: str, content: str) -> None:
        if self.debug_dir is None:
            return
        p = self.debug_dir / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)

    def _write_debug_bytes(self, rel_path: str, payload: bytes) -> None:
        if self.debug_dir is None:
            return
        p = self.debug_dir / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "wb") as f:
            f.write(payload)

    # Media type -> file extension for the saved image payload.
    _MEDIA_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}

    def _save_call_image(self, image_b64: str, media_type: str) -> Optional[Dict[str, Any]]:
        """
        Persist the EXACT bytes handed to the API, content-addressed.

        The same page image is sent by several calls on a page (page map, bar
        takeoff, remediation, legend), so the payload is written once to
        debug/images/<sha256>.<ext> and every call's request.json references it
        by digest. That keeps a replay bit-exact without storing the same
        250KB page ten times.

        Set VISTA_DEBUG_SAVE_IMAGES=0 to skip writing the bytes; the digest and
        every other field are still recorded, so calls stay identifiable.

        Returns the reference dict, or None when there is no debug dir.
        """
        if self.debug_dir is None:
            return None
        try:
            raw = base64.b64decode(image_b64)
        except Exception as exc:
            logger.warning("Could not decode image payload for debug capture: %s", exc)
            return None

        digest = hashlib.sha256(raw).hexdigest()
        ext = self._MEDIA_EXT.get(media_type, "bin")
        rel = f"images/{digest}.{ext}"
        ref: Dict[str, Any] = {
            "path": rel,
            "sha256": digest,
            "bytes": len(raw),
            "media_type": media_type,
            "saved": False,
        }
        if not self._debug_save_images:
            return ref
        target = self.debug_dir / rel
        # Content-addressed: identical bytes produce an identical path, so an
        # existing file is already the correct payload.
        if not target.exists():
            try:
                self._write_debug_bytes(rel, raw)
            except Exception as exc:
                logger.warning("Could not write debug image %s: %s", rel, exc)
                return ref
        ref["saved"] = True
        return ref

    def _write_call_result(
        self,
        slug: str,
        *,
        context: str,
        cache_hit: bool,
        stop_reason: Optional[str],
        usage: Optional[Dict[str, Any]] = None,
        requested_at: Optional[str] = None,
        outcome: str = "ok",
    ) -> None:
        """
        Write calls/<slug>/result.json — the outcome half of the call record.

        Kept separate from request.json so that a call which dies mid-flight
        still leaves a complete, already-written request behind.
        """
        self._write_debug_file(
            f"calls/{slug}/result.json",
            json.dumps(
                {
                    "context": context,
                    "slug": slug,
                    "outcome": outcome,
                    "cache_hit": cache_hit,
                    "stop_reason": stop_reason,
                    "usage": usage or {},
                    "requested_at": requested_at,
                    "completed_at": datetime.now().isoformat(),
                },
                indent=2,
            ),
        )

    def _append_error_csv(self, row: Dict[str, Any]) -> None:
        """
        Append one line to debug/errors.csv for quick triage across all calls.
        """
        if self.debug_dir is None:
            return
        p = self.debug_dir / "errors.csv"
        p.parent.mkdir(parents=True, exist_ok=True)
        header = "timestamp,context,stage,error_type,error_message\n"
        line = (
            f"{row.get('timestamp','')},"
            f"{str(row.get('context','')).replace(',', ';')},"
            f"{str(row.get('stage','')).replace(',', ';')},"
            f"{str(row.get('error_type','')).replace(',', ';')},"
            f"{str(row.get('error_message','')).replace(',', ';')}\n"
        )
        if not p.exists():
            with open(p, "w", encoding="utf-8") as f:
                f.write(header)
                f.write(line)
        else:
            with open(p, "a", encoding="utf-8") as f:
                f.write(line)

    def _call(self, prompt: str, image: Image.Image, max_tokens: int, context: str = "") -> Dict[str, Any]:
        from .coordinate_frames import Frame, image_frame, transform_payload
        caller_frame = image_frame(image)
        media_type, img, img_bytes = _encode_image_for_api(image)
        slug = self._call_slug(context)
        cache_path, cache_meta = self._exact_cache_path(prompt, img, media_type, max_tokens)
        requested_at = datetime.now().isoformat()

        # ── Replayable call capture ────────────────────────────────────────
        # Everything needed to reconstruct this exact request offline:
        #   prompt.txt        the COMPLETE prompt (request.json keeps a preview
        #                     only; the prompt is assembled at runtime from the
        #                     archetype planner and can run tens of KB)
        #   images/<sha>.<ext>  the EXACT bytes handed to the API
        #   request.json      model / max_tokens / temperature / media type /
        #                     image w,h,bytes / digests / timestamp
        # No credential is written here — the client holds the API key and it
        # never enters these artifacts.
        self._write_debug_file(f"calls/{slug}/prompt.txt", prompt)
        image_ref = self._save_call_image(img, media_type)

        # image.size is the PIL image handed in; _encode_image_for_api may have
        # downscaled it, so record BOTH — the encoded size is what the model saw.
        encoded_w, encoded_h = image.size[0], image.size[1]
        try:
            with Image.open(BytesIO(base64.b64decode(img))) as _enc:
                encoded_w, encoded_h = _enc.size
        except Exception as exc:
            raise ValueError("Cannot establish encoded image coordinate frame") from exc
        if model_view_size(encoded_w, encoded_h) != (encoded_w, encoded_h):
            # The API would rescale this image and answer in a frame we cannot
            # see: refuse rather than map boxes through the wrong scale.
            raise ValueError(f"encoded image {encoded_w}x{encoded_h} exceeds the model image budget "
                             f"({MODEL_IMAGE_MAX_EDGE}px, {MODEL_IMAGE_MAX_PIXELS}px^2)")

        encoded_frame = Frame(
            f"{slug}:encoded", encoded_w, encoded_h, "API_ENCODED_PIXELS", caller_frame,
            image.width / encoded_w, image.height / encoded_h, source=slug,
        )

        def normalize_boxes(payload):
            events = []
            normalized = transform_payload(payload, encoded_frame, caller_frame,
                                           strict=True, diagnostics=events)
            self._write_debug_file(f"calls/{slug}/coordinate_boxes.json", json.dumps({
                "assumption": ("model pixel boxes refer to the exact encoded image; the encoder keeps "
                               f"images within {MODEL_IMAGE_MAX_EDGE}px / {MODEL_IMAGE_MAX_PIXELS}px^2 so the "
                               "API does not rescale them"),
                "encoded_frame": encoded_frame.to_dict(), "boxes": events,
            }, indent=2))
            self._write_debug_file(f"calls/{slug}/response_normalized.json",
                                   json.dumps(normalized, indent=2))
            return normalized

        self._write_debug_file(
            f"calls/{slug}/request.json",
            json.dumps(
                {
                    "context": context,
                    "slug": slug,
                    "requested_at": requested_at,
                    "model": self.model,
                    "max_tokens": max_tokens,
                    # None = omitted (model rejects a non-default temperature)
                    "temperature": sampling_kwargs(self.model).get("temperature"),
                    # What was actually sent (Opus 5.x adds thinking headroom + effort).
                    "sent_max_tokens": model_request_kwargs(self.model, max_tokens)["max_tokens"],
                    "effort": (model_request_kwargs(self.model, max_tokens).get("output_config") or {}).get("effort"),
                    "thinking_display": (thinking_kwargs(self.model).get("thinking") or {}).get("display"),
                    # Size of the PIL image passed in by the caller.
                    "source_image_size": {"w": image.size[0], "h": image.size[1]},
                    "coordinate_frame": encoded_frame.to_dict(),
                    # Size actually encoded and sent (post any downscale).
                    "image_size": {"w": encoded_w, "h": encoded_h},
                    "image_media_type": media_type,
                    "image_bytes": img_bytes,
                    "image_sha256": (image_ref or {}).get("sha256"),
                    "image_path": (image_ref or {}).get("path"),
                    "image_saved": (image_ref or {}).get("saved", False),
                    "prompt_chars": len(prompt),
                    "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                    "prompt_path": "prompt.txt",
                    "prompt_preview": prompt[:2000],
                    "exact_cache_enabled": self._exact_cache_enabled,
                    "exact_cache_key": cache_meta["cache_key"],
                },
                indent=2,
            ),
        )

        cached_payload = self._load_exact_cache(cache_path)
        if cached_payload is not None:
            self._last_stop_reason = str(cached_payload.get("stop_reason") or "cache_hit")
            usage_record = {
                "context": context,
                "input_tokens": 0,
                "output_tokens": 0,
                "total": 0,
                "running_total": self._tokens_used,
                "stop_reason": self._last_stop_reason,
                "cached": True,
                "ts": datetime.now().isoformat(),
            }
            self.token_usage_log.append(usage_record)
            self._write_debug_file(
                f"calls/{slug}/cache_hit.json",
                json.dumps(
                    {
                        "context": context,
                        "cache_key": cache_meta["cache_key"],
                        "cache_path": str(cache_path),
                        "cached_at": cached_payload.get("cached_at"),
                    },
                    indent=2,
                ),
            )
            self._write_call_result(
                slug,
                context=context,
                cache_hit=True,
                stop_reason=self._last_stop_reason,
                usage={"input_tokens": 0, "output_tokens": 0, "total": 0, "cached": True},
                requested_at=requested_at,
            )
            logger.info("%s: exact cache hit (%s).", context, cache_meta["cache_key"][:12])
            return normalize_boxes(cached_payload["data"])
        # Provider call seam.
        # The model invocation + retry/backoff + response-field extraction live
        # in _invoke_model so a subclass (e.g. GLMExtractor) can swap the model
        # while reusing every other line of _call — image encoding, exact cache,
        # JSON recovery, token accounting, and debug artifacts. A head-to-head
        # bake-off therefore varies ONLY the model, not the harness around it.
        invoked = self._invoke_model(
            prompt=prompt,
            image_b64=img,
            media_type=media_type,
            max_tokens=max_tokens,
            context=context,
            slug=slug,
        )

        if invoked is None:
            # Defensive guard: should never happen — terminal failures raise.
            # Returning a structured empty payload avoids cascading crashes.
            logger.error("%s: model response missing after retries.", context)
            self._append_error_csv(
                {
                    "timestamp": datetime.now().isoformat(),
                    "context": context,
                    "stage": "api_none_response",
                    "error_type": "NoResponse",
                    "error_message": "",
                }
            )
            self._write_call_result(
                slug,
                context=context,
                cache_hit=False,
                stop_reason=None,
                requested_at=requested_at,
                outcome="no_response",
            )
            return {"structures": []}

        # ── Stop reason (truncation detection) ──────────────────────────────
        # _invoke_model normalizes provider finish reasons to Anthropic-style
        # values so this check ("max_tokens") works uniformly across providers.
        self._last_stop_reason = invoked.get("stop_reason")
        if self._last_stop_reason == "max_tokens":
            logger.warning(
                "%s: response TRUNCATED by max_tokens limit — extraction may be incomplete.",
                context,
            )

        # ── Token tracking (item 4) ───────────────────────────────────────────
        _in_toks  = int(invoked.get("input_tokens")  or 0)
        _out_toks = int(invoked.get("output_tokens") or 0)
        _call_tokens = _in_toks + _out_toks
        self._tokens_used += _call_tokens
        _usage_record = {
            "context": context,
            "input_tokens": _in_toks,
            "output_tokens": _out_toks,
            "total": _call_tokens,
            "running_total": self._tokens_used,
            "stop_reason": self._last_stop_reason,
            "ts": datetime.now().isoformat(),
        }
        self.token_usage_log.append(_usage_record)
        self._write_debug_file(
            f"calls/{slug}/usage.json",
            json.dumps(_usage_record, indent=2),
        )
        self._write_call_result(
            slug,
            context=context,
            cache_hit=False,
            stop_reason=self._last_stop_reason,
            usage={
                "input_tokens": _in_toks,
                "output_tokens": _out_toks,
                "total": _call_tokens,
                "running_total": self._tokens_used,
                "cached": False,
            },
            requested_at=requested_at,
        )
        logger.debug(
            "%s: tokens this call=%d (in=%d out=%d), running total=%d",
            context, _call_tokens, _in_toks, _out_toks, self._tokens_used,
        )

        # Budget check
        if self._token_budget:
            _used_pct = self._tokens_used / self._token_budget
            if not self._budget_warned and _used_pct >= self._budget_warn_pct:
                self._budget_warned = True
                logger.warning(
                    "Token budget WARNING: used %d / %d tokens (%.0f%%) for context=%s",
                    self._tokens_used, self._token_budget, _used_pct * 100, context,
                )
            if self._tokens_used >= self._token_budget:
                logger.error(
                    "Token budget EXCEEDED: %d >= %d — aborting further LLM calls.",
                    self._tokens_used, self._token_budget,
                )
                raise RuntimeError(
                    f"Token budget exhausted ({self._tokens_used} >= {self._token_budget} tokens). "
                    "Partial results have been saved. Increase CNSTRUCT_TOKEN_BUDGET_PER_JOB to process this job."
                )

        txt = _clean_json_text(str(invoked.get("text") or ""))
        logger.debug(f"{context}: model returned {len(txt)} chars")
        self._write_debug_file(f"calls/{slug}/response_raw.txt", txt)
        if invoked.get("thinking"):
            # Summary of the model's reasoning (never the raw chain of thought); review only.
            self._write_debug_file(f"calls/{slug}/thinking.txt", str(invoked["thinking"]))

        # Pre-process: escape unescaped inch symbols before first parse attempt.
        # The LLM sometimes writes  1'-1" / 17  inside a JSON string, which
        # breaks json.loads() because the " closes the string prematurely.
        txt_fixed = _fix_unescaped_inch_symbols(txt)

        try:
            data = json.loads(txt_fixed)
            self._save_exact_cache(
                cache_path,
                data=data,
                metadata={
                    "context": context,
                    "model": self.model,
                    "max_tokens": max_tokens,
                    "stop_reason": self._last_stop_reason,
                    **cache_meta,
                },
            )
            self._write_debug_file(
                f"calls/{slug}/response_parsed.json",
                json.dumps(data, indent=2),
            )
            return normalize_boxes(data)
        except json.JSONDecodeError as e:
            recovered = _try_extract_first_json_object(txt)
            if recovered is not None:
                self._save_exact_cache(
                    cache_path,
                    data=recovered,
                    metadata={
                        "context": context,
                        "model": self.model,
                        "max_tokens": max_tokens,
                        "stop_reason": self._last_stop_reason,
                        **cache_meta,
                    },
                )
                self._append_error_csv(
                    {
                        "timestamp": datetime.now().isoformat(),
                        "context": context,
                        "stage": "json_parse_recovered",
                        "error_type": "JSONDecodeErrorRecovered",
                        "error_message": str(e)[:400],
                    }
                )
                self._write_debug_file(
                    f"calls/{slug}/response_parsed.json",
                    json.dumps(recovered, indent=2),
                )
                logger.warning(
                    "%s: JSON parse had trailing text; recovered first JSON object.",
                    context,
                )
                return normalize_boxes(recovered)

            # Save the bad output for debugging with timestamp and context.
            # Write to the job's debug dir so bad-JSON files are co-located with
            # the rest of the run artifacts and don't litter the CWD.
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            error_msg = f"\n\n=== JSON PARSE ERROR {timestamp} ===\n"
            error_msg += f"Context: {context}\n"
            error_msg += f"Error: {e}\n"
            error_msg += f"Raw response length: {len(txt)} chars\n"
            error_msg += f"First 500 chars: {txt[:500]}\n"
            error_msg += f"Last 500 chars: {txt[-500:]}\n"
            error_msg += "=== END ERROR ===\n"

            bad_json_path = (
                self.debug_dir / "bad_json.txt"
                if self.debug_dir is not None
                else Path("out_bad_json.txt")
            )
            bad_json_path.parent.mkdir(parents=True, exist_ok=True)
            with open(bad_json_path, "a", encoding="utf-8") as f:
                f.write(error_msg)

            self._append_error_csv(
                {
                    "timestamp": datetime.now().isoformat(),
                    "context": context,
                    "stage": "json_parse",
                    "error_type": "JSONDecodeError",
                    "error_message": str(e)[:400],
                }
            )
            self._write_debug_file(
                f"calls/{slug}/error.json",
                json.dumps(
                    {
                        "context": context,
                        "stage": "json_parse",
                        "error_type": "JSONDecodeError",
                        "error_message": str(e),
                        "raw_response_chars": len(txt),
                    },
                    indent=2,
                ),
            )
            logger.warning(f"{context}: JSON decode failed: {e}. Saved to out_bad_json.txt. Trying instructor repair...")

            # Last-resort: use instructor to repair malformed JSON.
            # Only fires when both json.loads() and _try_extract_first_json_object() have failed.
            repaired = _try_repair_with_instructor(self.client, txt, self.model, context)
            if repaired is not None:
                self._save_exact_cache(
                    cache_path,
                    data=repaired,
                    metadata={
                        "context": context,
                        "model": self.model,
                        "max_tokens": max_tokens,
                        "stop_reason": self._last_stop_reason,
                        **cache_meta,
                    },
                )
                self._write_debug_file(
                    f"calls/{slug}/response_parsed.json",
                    json.dumps(repaired, indent=2),
                )
                self._append_error_csv(
                    {
                        "timestamp": datetime.now().isoformat(),
                        "context": context,
                        "stage": "json_parse_instructor_repaired",
                        "error_type": "JSONDecodeErrorInstructorRepaired",
                        "error_message": str(e)[:400],
                    }
                )
                logger.warning("%s: JSON parse failed but instructor repair succeeded.", context)
                return normalize_boxes(repaired)

            logger.warning(f"{context}: All JSON recovery attempts failed. Returning empty structures.")
            return {"structures": []}

    def _invoke_model(
        self,
        *,
        prompt: str,
        image_b64: str,
        media_type: str,
        max_tokens: int,
        context: str,
        slug: str,
    ) -> Optional[Dict[str, Any]]:
        """
        Provider call + retry/backoff + response normalization (Anthropic).

        Returns a provider-agnostic dict that _call consumes:
            {"text": str, "input_tokens": int, "output_tokens": int, "stop_reason": str|None}
        or None when no response was obtained (terminal failures raise instead).

        Subclasses override THIS method only — everything else in _call (image
        encoding, exact cache, JSON recovery, token accounting, debug) is shared,
        so a head-to-head bake-off varies the model and nothing else.
        """
        max_attempts = 4
        backoff_seconds = [2.0, 5.0, 10.0]
        last_err: Optional[Exception] = None
        resp = None

        for attempt in range(1, max_attempts + 1):
            try:
                self._apply_request_pacing(context)
                message_payload: Any = [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": media_type,
                                    "data": image_b64,
                                },
                            },
                            {"type": "text", "text": prompt},
                        ],
                    }
                ]
                resp = self.client.messages.create(
                    model=self.model,
                    messages=message_payload,
                    **model_request_kwargs(self.model, max_tokens),
                    **thinking_kwargs(self.model),
                )
                break
            except (anthropic.RateLimitError, anthropic.APIConnectionError, anthropic.APITimeoutError) as e:
                last_err = e
                self._append_error_csv(
                    {
                        "timestamp": datetime.now().isoformat(),
                        "context": context,
                        "stage": "api_retryable",
                        "error_type": type(e).__name__,
                        "error_message": str(e)[:400],
                    }
                )
                # Fast-fail on DNS/name-resolution errors:
                # repeated retries are non-productive until environment/network is fixed.
                if isinstance(e, anthropic.APIConnectionError) and _is_likely_dns_or_network_resolution_error(e):
                    self._write_debug_file(
                        f"calls/{slug}/error.json",
                        json.dumps(
                            {
                                "context": context,
                                "attempt": attempt,
                                "error_type": type(e).__name__,
                                "error_message": str(e),
                                "fail_fast_reason": "dns_or_name_resolution_error",
                            },
                            indent=2,
                        ),
                    )
                    logger.error(
                        "%s: fail-fast on APIConnectionError (likely DNS/name resolution): %s",
                        context,
                        str(e)[:220],
                    )
                    raise
                # Final attempt: re-raise so caller can surface a real failure.
                if attempt == max_attempts:
                    self._write_debug_file(
                        f"calls/{slug}/error.json",
                        json.dumps(
                            {
                                "context": context,
                                "attempt": attempt,
                                "error_type": type(e).__name__,
                                "error_message": str(e),
                            },
                            indent=2,
                        ),
                    )
                    raise
                if isinstance(e, anthropic.RateLimitError):
                    sleep_s = self._record_rate_limit_and_get_backoff(e, attempt)
                else:
                    sleep_s = backoff_seconds[min(attempt - 1, len(backoff_seconds) - 1)]
                logger.warning(
                    "%s: transient Claude error (%s) on attempt %d/%d. Retrying in %.1fs.",
                    context,
                    type(e).__name__,
                    attempt,
                    max_attempts,
                    sleep_s,
                )
                time.sleep(sleep_s)
            except anthropic.APIStatusError as e:
                self._append_error_csv(
                    {
                        "timestamp": datetime.now().isoformat(),
                        "context": context,
                        "stage": "api_status",
                        "error_type": type(e).__name__,
                        "error_message": f"status={getattr(e, 'status_code', '?')} {str(e)[:300]}",
                    }
                )
                # Status 5xx is typically retryable; other status codes are not.
                status = int(getattr(e, "status_code", 0) or 0)
                if status == 429 and attempt < max_attempts:
                    last_err = e
                    sleep_s = self._record_rate_limit_and_get_backoff(e, attempt)
                    logger.warning(
                        "%s: Claude 429 on attempt %d/%d. Retrying in %.1fs.",
                        context,
                        attempt,
                        max_attempts,
                        sleep_s,
                    )
                    time.sleep(sleep_s)
                    continue
                if 500 <= status < 600 and attempt < max_attempts:
                    last_err = e
                    sleep_s = backoff_seconds[min(attempt - 1, len(backoff_seconds) - 1)]
                    logger.warning(
                        "%s: Claude %s on attempt %d/%d. Retrying in %.1fs.",
                        context,
                        status,
                        attempt,
                        max_attempts,
                        sleep_s,
                    )
                    time.sleep(sleep_s)
                    continue
                self._write_debug_file(
                    f"calls/{slug}/error.json",
                    json.dumps(
                        {
                            "context": context,
                            "attempt": attempt,
                            "error_type": type(e).__name__,
                            "status_code": status,
                            "error_message": str(e),
                        },
                        indent=2,
                    ),
                )
                raise

        if resp is None:
            logger.error("%s: Claude response missing after retries: %s", context, last_err)
            return None

        text_parts, thinking_parts = [], []
        for block in resp.content:
            text = getattr(block, "text", None)
            if isinstance(text, str) and text:
                text_parts.append(text)
            if getattr(block, "type", None) == "thinking":
                summary = getattr(block, "thinking", None)
                if isinstance(summary, str) and summary.strip():
                    thinking_parts.append(summary.strip())
        usage = getattr(resp, "usage", None)
        return {
            "text": "".join(text_parts),
            "thinking": "\n\n".join(thinking_parts),
            "input_tokens": int(getattr(usage, "input_tokens", 0) or 0) if usage else 0,
            "output_tokens": int(getattr(usage, "output_tokens", 0) or 0) if usage else 0,
            "stop_reason": getattr(resp, "stop_reason", None),
        }

    def extract_region(self, crop: Image.Image, region_id: str = "unknown") -> Dict[str, Any]:
        return self._call(prompts.REGION_EXTRACTION_PROMPT, crop, max_tokens=1400, context=f"region:{region_id}")

    def extract_page(self, page: Image.Image, page_number: int = 0) -> Dict[str, Any]:
        return self._call(prompts.WHOLE_PAGE_EXTRACTION_PROMPT, page, max_tokens=1800, context=f"page:{page_number}")


class GLMExtractor(ClaudeExtractor):
    """
    GLM-4.6V (Z.ai / Zhipu) extractor — for a head-to-head bake-off against Claude.

    Subclasses ClaudeExtractor and overrides ONLY the provider call
    (`_invoke_model`) plus client construction. It reuses the identical prompts,
    image encoding, exact-response cache, JSON recovery, token accounting, and
    debug logging — so a comparison varies the *model* and nothing else.

    Calls Z.ai's OpenAI-compatible Chat Completions endpoint via the `openai`
    SDK pointed at the GLM base URL.

    Config (constructor arg or env):
      GLM_API_KEY / ZAI_API_KEY   — required (no key → clear RuntimeError)
      GLM_BASE_URL                — default Z.ai OpenAI-compatible base
      GLM_MODEL                   — default "glm-4.6v"

    Privacy note: this hits Z.ai's HOSTED API, so use it on sample / non-
    confidential drawings only. Running the open weights locally (the real
    privacy win) is a later step.
    """

    DEFAULT_BASE_URL = "https://api.z.ai/api/paas/v4"
    DEFAULT_MODEL = "glm-4.6v"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        debug_dir: Optional[Path] = None,
        token_budget: Optional[int] = None,
    ):
        # NOTE: intentionally does NOT call super().__init__ — that path requires
        # ANTHROPIC_API_KEY and builds an Anthropic client. We build the GLM
        # client, then reuse the shared state via _init_common.
        self.api_key = api_key or os.getenv("GLM_API_KEY") or os.getenv("ZAI_API_KEY")
        if not self.api_key:
            raise RuntimeError(
                "GLM_API_KEY (or ZAI_API_KEY) is not set (env or .env). "
                "Set it to run the GLM extractor."
            )
        try:
            from openai import OpenAI  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "GLMExtractor requires the 'openai' package for Z.ai's "
                "OpenAI-compatible API. Install it with: pip install openai"
            ) from exc
        self._base_url = base_url or os.getenv("GLM_BASE_URL", self.DEFAULT_BASE_URL)
        self.client = OpenAI(api_key=self.api_key, base_url=self._base_url)
        self.model = model or os.getenv("GLM_MODEL", self.DEFAULT_MODEL)
        self._init_common(debug_dir=debug_dir, token_budget=token_budget)

    def _invoke_model(
        self,
        *,
        prompt: str,
        image_b64: str,
        media_type: str,
        max_tokens: int,
        context: str,
        slug: str,
    ) -> Optional[Dict[str, Any]]:
        """GLM provider call via Z.ai's OpenAI-compatible Chat Completions."""
        max_attempts = 4
        backoff_seconds = [2.0, 5.0, 10.0]
        last_err: Optional[Exception] = None
        resp = None
        data_url = f"data:{media_type};base64,{image_b64}"

        for attempt in range(1, max_attempts + 1):
            try:
                self._apply_request_pacing(context)
                resp = self.client.chat.completions.create(
                    model=self.model,
                    max_tokens=max_tokens,
                    temperature=0.0,
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {"type": "image_url", "image_url": {"url": data_url}},
                                {"type": "text", "text": prompt},
                            ],
                        }
                    ],
                )
                break
            except Exception as e:  # openai raises its own exception hierarchy
                last_err = e
                self._append_error_csv(
                    {
                        "timestamp": datetime.now().isoformat(),
                        "context": context,
                        "stage": "glm_api_retryable",
                        "error_type": type(e).__name__,
                        "error_message": str(e)[:400],
                    }
                )
                if attempt == max_attempts:
                    self._write_debug_file(
                        f"calls/{slug}/error.json",
                        json.dumps(
                            {
                                "context": context,
                                "attempt": attempt,
                                "error_type": type(e).__name__,
                                "error_message": str(e),
                                "provider": "glm",
                            },
                            indent=2,
                        ),
                    )
                    raise
                sleep_s = backoff_seconds[min(attempt - 1, len(backoff_seconds) - 1)]
                logger.warning(
                    "%s: transient GLM error (%s) on attempt %d/%d. Retrying in %.1fs.",
                    context, type(e).__name__, attempt, max_attempts, sleep_s,
                )
                time.sleep(sleep_s)

        if resp is None:
            logger.error("%s: GLM response missing after retries: %s", context, last_err)
            return None

        choices = getattr(resp, "choices", None) or []
        choice = choices[0] if choices else None
        message = getattr(choice, "message", None) if choice else None
        content = getattr(message, "content", "") if message else ""
        # OpenAI-compatible content is normally a string; coerce defensively.
        text = content if isinstance(content, str) else str(content or "")

        # Normalize finish_reason → Anthropic-style stop_reason so the truncation
        # check in _call (== "max_tokens") works uniformly across providers.
        finish = getattr(choice, "finish_reason", None) if choice else None
        stop_reason = "max_tokens" if finish == "length" else (finish or None)

        usage = getattr(resp, "usage", None)
        return {
            "text": text,
            "input_tokens": int(getattr(usage, "prompt_tokens", 0) or 0) if usage else 0,
            "output_tokens": int(getattr(usage, "completion_tokens", 0) or 0) if usage else 0,
            "stop_reason": stop_reason,
        }


def make_extractor(
    model: Optional[str] = None,
    debug_dir: Optional[Path] = None,
    token_budget: Optional[int] = None,
) -> ClaudeExtractor:
    """
    Build the extractor for the configured provider.

    Selected by env var VISTA_LLM_PROVIDER:
      - unset / "claude" / "anthropic"  → ClaudeExtractor (default; unchanged behavior)
      - "glm" / "zai" / "zhipu"         → GLMExtractor (Z.ai GLM-4.6V)

    Defaulting to Claude means existing runs are byte-for-byte unaffected unless
    a user explicitly opts into GLM. The GLM branch ignores any Claude-shaped
    `model` string and resolves its model from GLM_MODEL.
    """
    provider = str(os.getenv("VISTA_LLM_PROVIDER", "claude")).strip().lower()
    if provider in {"glm", "zai", "zhipu", "glm-4.6v", "glm4v", "glmv"}:
        logger.info("make_extractor: using GLM provider (Z.ai GLM-4.6V).")
        return GLMExtractor(debug_dir=debug_dir, token_budget=token_budget)
    return ClaudeExtractor(
        model=model or DEFAULT_PRO_MODEL,
        debug_dir=debug_dir,
        token_budget=token_budget,
    )
