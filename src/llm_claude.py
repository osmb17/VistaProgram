from __future__ import annotations
from typing import Optional, Dict, Any
import os, json, base64
from io import BytesIO
from PIL import Image
import anthropic
from dotenv import load_dotenv
from . import prompts

load_dotenv()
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
    def __init__(self, api_key: Optional[str]=None, model: str="claude-3-5-sonnet-latest"):
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY")
        if not self.api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set (env or .env).")
        self.client = anthropic.Anthropic(api_key=self.api_key)
        self.model = model

    def _call(self, prompt: str, image: Image.Image, max_tokens: int) -> Dict[str, Any]:
        img = _b64_png(image)
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            messages=[{
                "role":"user",
                "content":[
                    {"type":"image","source":{"type":"base64","media_type":"image/png","data":img}},
                    {"type":"text","text":prompt}
                ]
            }]
        )
        return json.loads(_clean_json_text(resp.content[0].text))

    def extract_region(self, crop: Image.Image) -> Dict[str, Any]:
        return self._call(prompts.REGION_EXTRACTION_PROMPT, crop, max_tokens=1400)

    def extract_page(self, page: Image.Image) -> Dict[str, Any]:
        return self._call(prompts.WHOLE_PAGE_EXTRACTION_PROMPT, page, max_tokens=1800)
