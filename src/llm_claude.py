from __future__ import annotations

from typing import Optional, Dict, Any
import os
import json
import base64
from io import BytesIO
import logging
from datetime import datetime
import time
from pathlib import Path

from PIL import Image
import anthropic
from dotenv import load_dotenv

from . import prompts

load_dotenv()

logger = logging.getLogger(__name__)


def _shrink_if_needed(img: Image.Image, max_dim: int = 7900) -> Image.Image:
    w, h = img.size
    m = max(w, h)
    if m <= max_dim:
        return img
    scale = max_dim / float(m)
    new_w = int(w * scale)
    new_h = int(h * scale)
    return img.resize((new_w, new_h), Image.LANCZOS)


def _b64_png(img: Image.Image) -> str:
    img = _shrink_if_needed(img)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def _clean_json_text(t: str) -> str:
    t = t.strip()
    if t.startswith("```json"):
        t = t[7:]
    elif t.startswith("```"):
        t = t[3:]
    if t.endswith("```"):
        t = t[:-3]
    return t.strip()


class ClaudeExtractor:
    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "claude-sonnet-4-5-20250929",
        debug_dir: Optional[Path] = None,
    ):
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY")
        if not self.api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set (env or .env).")
        self.client = anthropic.Anthropic(api_key=self.api_key)
        self.model = model
        self.debug_dir = Path(debug_dir) if debug_dir else None
        self._call_counter = 0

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
        img = _b64_png(image)
        slug = self._call_slug(context)
        # Save request metadata (not base64 image bytes to keep files small).
        self._write_debug_file(
            f"calls/{slug}/request.json",
            json.dumps(
                {
                    "context": context,
                    "model": self.model,
                    "max_tokens": max_tokens,
                    "temperature": 0.0,
                    "image_size": {"w": image.size[0], "h": image.size[1]},
                    "prompt_chars": len(prompt),
                    "prompt_preview": prompt[:2000],
                },
                indent=2,
            ),
        )
        # Retry policy for production robustness:
        # - 429/rate-limit bursts are expected in batch runs.
        # - Temporary transport failures also happen in long jobs.
        # - We keep the same deterministic prompt + temperature=0.0 each retry.
        # - Backoff is bounded so a single call cannot block the whole pipeline forever.
        max_attempts = 4
        backoff_seconds = [2.0, 5.0, 10.0]
        last_err: Optional[Exception] = None
        resp = None

        for attempt in range(1, max_attempts + 1):
            try:
                resp = self.client.messages.create(
                    model=self.model,
                    max_tokens=max_tokens,
                    temperature=0.0,
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": "image/png",
                                        "data": img,
                                    },
                                },
                                {"type": "text", "text": prompt},
                            ],
                        }
                    ],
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
            # Defensive guard: should never happen because we either break or raise.
            # Returning a structured empty payload avoids cascading crashes in callers.
            logger.error("%s: Claude response missing after retries: %s", context, last_err)
            self._append_error_csv(
                {
                    "timestamp": datetime.now().isoformat(),
                    "context": context,
                    "stage": "api_none_response",
                    "error_type": "NoResponse",
                    "error_message": str(last_err)[:400] if last_err else "",
                }
            )
            return {"structures": []}

        txt = _clean_json_text(resp.content[0].text)
        logger.debug(f"{context}: Claude returned {len(txt)} chars")
        self._write_debug_file(f"calls/{slug}/response_raw.txt", txt)

        try:
            data = json.loads(txt)
            self._write_debug_file(
                f"calls/{slug}/response_parsed.json",
                json.dumps(data, indent=2),
            )
            return data
        except json.JSONDecodeError as e:
            # Save the bad output for debugging with timestamp and context
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            error_msg = f"\n\n=== JSON PARSE ERROR {timestamp} ===\n"
            error_msg += f"Context: {context}\n"
            error_msg += f"Error: {e}\n"
            error_msg += f"Raw response length: {len(txt)} chars\n"
            error_msg += f"First 500 chars: {txt[:500]}\n"
            error_msg += f"Last 500 chars: {txt[-500:]}\n"
            error_msg += "=== END ERROR ===\n"

            with open("out_bad_json.txt", "a", encoding="utf-8") as f:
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
            logger.warning(f"{context}: JSON decode failed: {e}. Saved to out_bad_json.txt. Returning empty structures.")
            return {"structures": []}

    def extract_region(self, crop: Image.Image, region_id: str = "unknown") -> Dict[str, Any]:
        return self._call(prompts.REGION_EXTRACTION_PROMPT, crop, max_tokens=1400, context=f"region:{region_id}")

    def extract_page(self, page: Image.Image, page_number: int = 0) -> Dict[str, Any]:
        return self._call(prompts.WHOLE_PAGE_EXTRACTION_PROMPT, page, max_tokens=1800, context=f"page:{page_number}")
