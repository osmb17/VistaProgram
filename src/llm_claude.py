from __future__ import annotations

from typing import Optional, Dict, Any
import os
import json
import base64
from io import BytesIO
import logging
from datetime import datetime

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
    def __init__(self, api_key: Optional[str] = None, model: str = "claude-3-5-sonnet-latest"):
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY")
        if not self.api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set (env or .env).")
        self.client = anthropic.Anthropic(api_key=self.api_key)
        self.model = model

    def _call(self, prompt: str, image: Image.Image, max_tokens: int, context: str = "") -> Dict[str, Any]:
        img = _b64_png(image)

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

        txt = _clean_json_text(resp.content[0].text)
        logger.debug(f"{context}: Claude returned {len(txt)} chars")

        try:
            return json.loads(txt)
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

            logger.warning(f"{context}: JSON decode failed: {e}. Saved to out_bad_json.txt. Returning empty structures.")
            return {"structures": []}

    def extract_region(self, crop: Image.Image, region_id: str = "unknown") -> Dict[str, Any]:
        return self._call(prompts.REGION_EXTRACTION_PROMPT, crop, max_tokens=1400, context=f"region:{region_id}")

    def extract_page(self, page: Image.Image, page_number: int = 0) -> Dict[str, Any]:
        return self._call(prompts.WHOLE_PAGE_EXTRACTION_PROMPT, page, max_tokens=1800, context=f"page:{page_number}")