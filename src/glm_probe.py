"""
GLM-4.6V probe — the cheap step-1 "can it even read a drawing?" eyeball test.

Sends one or more drawing images to Z.ai's GLM-4.6V (OpenAI-compatible API) with
a plain prompt and prints what the model reads back. This is the gate BEFORE any
pipeline integration or local-deployment work: if GLM can't read a rebar
schedule or callouts off a sample sheet, we stop here.

Usage:
    export GLM_API_KEY=...            # or ZAI_API_KEY
    # optional overrides:
    export GLM_MODEL=glm-4.6v
    export GLM_BASE_URL=https://api.z.ai/api/paas/v4
    python -m src.glm_probe /tmp/gold_render/cage_example_*.png [more.png ...]

Privacy: this hits Z.ai's HOSTED API — your images leave the machine. Use SAMPLE
/ non-confidential drawings only. The privacy win (local weights) comes later.

Requires: pip install openai
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PIL import Image

from .llm_claude import _encode_image_for_api

DEFAULT_BASE_URL = "https://api.z.ai/api/paas/v4"
DEFAULT_MODEL = "glm-4.6v"

PROBE_PROMPT = (
    "You are reading a structural/rebar construction drawing. "
    "Report exactly what you can read, as plainly as possible:\n"
    "1. Any rebar callouts (e.g. '4 #5', '#4 @ 12\" o.c.', bar marks).\n"
    "2. Any bar schedule / bar list table rows (mark, size, qty, length).\n"
    "3. Any bend shapes you can identify (U-bar, L-bar, hook, ring/hoop, etc.).\n"
    "4. Overall: what structure is this (pad, cage, headwall, slab, ...)?\n"
    "If you cannot read something, say so. Do not invent values."
)


def _client():
    api_key = os.getenv("GLM_API_KEY") or os.getenv("ZAI_API_KEY")
    if not api_key:
        sys.exit("ERROR: set GLM_API_KEY (or ZAI_API_KEY) in env or .env first.")
    try:
        from openai import OpenAI  # type: ignore
    except ImportError:
        sys.exit("ERROR: pip install openai  (Z.ai uses the OpenAI-compatible API).")
    base_url = os.getenv("GLM_BASE_URL", DEFAULT_BASE_URL)
    return OpenAI(api_key=api_key, base_url=base_url)


def probe_image(client, model: str, image_path: Path) -> None:
    img = Image.open(image_path).convert("RGB")
    media_type, b64, raw_bytes = _encode_image_for_api(img)
    data_url = f"data:{media_type};base64,{b64}"
    print("=" * 78)
    print(f"IMAGE: {image_path.name}  ({img.size[0]}x{img.size[1]}px, {raw_bytes} bytes {media_type})")
    print("-" * 78)
    resp = client.chat.completions.create(
        model=model,
        max_tokens=1500,
        temperature=0.0,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": data_url}},
                    {"type": "text", "text": PROBE_PROMPT},
                ],
            }
        ],
    )
    choice = resp.choices[0] if resp.choices else None
    text = (choice.message.content if choice and choice.message else "") or ""
    usage = getattr(resp, "usage", None)
    print(text.strip() or "(empty response)")
    if usage:
        print("-" * 78)
        print(
            f"[tokens: in={getattr(usage, 'prompt_tokens', '?')} "
            f"out={getattr(usage, 'completion_tokens', '?')} | "
            f"finish={getattr(choice, 'finish_reason', '?')}]"
        )


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    model = os.getenv("GLM_MODEL", DEFAULT_MODEL)
    client = _client()
    print(f"Probing GLM model '{model}' on {len(argv)} image(s)...\n")
    for arg in argv:
        path = Path(arg)
        if not path.exists():
            print(f"!! skip (not found): {path}")
            continue
        try:
            probe_image(client, model, path)
        except Exception as exc:  # noqa: BLE001 — probe should report, not crash
            print(f"!! GLM call failed for {path.name}: {type(exc).__name__}: {exc}")
    print("=" * 78)
    print("Done. Eyeball the output: does GLM read the callouts/schedules/shapes?")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
