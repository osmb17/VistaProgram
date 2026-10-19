"""Minimal compatibility probe for a benchmark model config. Verifies, does not assume:
accepted model id, effort parameter, temperature=0 acceptance, max-token behaviour,
thinking vs visible text blocks, usage accounting, latency, cost.

Calls (per model): A = image + effort=high + temperature=0 (falls back without temperature
only if the API rejects it, and records that); B = same with a deliberately small
max_tokens (256, smaller than several Vista call sites) to observe whether thinking can
exhaust the budget and leave no visible text.
"""
from __future__ import annotations

import base64
import io
import json
import time
from typing import Any, Dict

from .common import VISTA, now_utc
from .models import PRICING, _blocks, _usage_dict, cost_usd

PROMPT = ('Read the rebar callout in this image. Reply with ONLY compact JSON: '
          '{"bar_size": "...", "spacing_in": number, "direction": "..."}')


def _image_b64() -> str:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (360, 90), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([4, 4, 355, 85], outline="black", width=2)
    d.text((20, 32), "#5 @ 12\" O.C. EACH WAY", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _client():
    import anthropic
    from dotenv import load_dotenv
    load_dotenv(VISTA / ".env")
    return anthropic.Anthropic(max_retries=0)


def _call(client, model, effort, temperature, max_tokens) -> Dict[str, Any]:
    msg = [{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _image_b64()}},
        {"type": "text", "text": PROMPT}]}]
    kw = dict(model=model, max_tokens=max_tokens, messages=msg)
    if effort:
        kw["output_config"] = {"effort": effort}
    if temperature is not None:
        # anthropic SDK >= 1.x removed the `temperature` keyword client-side; send it in the
        # body so the probe measures what the API accepts, not what the SDK allows.
        kw["extra_body"] = {"temperature": temperature}
    t0 = time.time()
    try:
        r = client.messages.create(**kw)
    except Exception as e:
        return {"ok": False, "error_type": type(e).__name__, "error": str(e)[:600],
                "seconds": round(time.time() - t0, 2), "sent": {k: v for k, v in kw.items() if k != "messages"}}
    u = _usage_dict(r)
    text = "".join(getattr(b, "text", "") or "" for b in r.content if getattr(b, "type", "") == "text")
    it, ot = int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0)
    return {"ok": True, "seconds": round(time.time() - t0, 2), "response_model": getattr(r, "model", None),
            "stop_reason": r.stop_reason, "blocks": _blocks(r), "visible_text": text[:400],
            "usage": u, "usd": cost_usd(model, it, ot),
            "sent": {k: v for k, v in kw.items() if k != "messages"}}


def probe(model: str, effort: str = "high") -> Dict[str, Any]:
    c = _client()
    out: Dict[str, Any] = {"model_requested": model, "effort_requested": effort, "at_utc": now_utc().isoformat(),
                           "pricing_per_mtok": PRICING.get(model)}
    a = _call(c, model, effort, 0.0, 2048)
    out["A_effort_temp0"] = a
    temperature_ok = bool(a.get("ok"))
    if not a.get("ok") and a.get("error_type") not in ("AuthenticationError", "PermissionDeniedError", "APIConnectionError") \
            and "temperature" in (a.get("error") or "").lower():
        out["A2_effort_no_temp"] = _call(c, model, effort, None, 2048)
        temperature_ok = False
    base_ok = a.get("ok") or (out.get("A2_effort_no_temp") or {}).get("ok")
    if base_ok:
        out["B_small_max_tokens"] = _call(c, model, effort, 0.0 if temperature_ok else None, 256)
    calls = [v for k, v in out.items() if isinstance(v, dict) and "seconds" in v]
    auth_fail = any((v.get("error_type") in ("AuthenticationError", "PermissionDeniedError")) for v in calls)
    out["summary"] = {
        "auth_failed": auth_fail,
        "sdk_version": __import__("anthropic").__version__,
        "accepted_model_id": base_ok and (a.get("response_model") or (out.get("A2_effort_no_temp") or {}).get("response_model")),
        "effort_param_accepted": bool(base_ok),
        "temperature0_accepted": temperature_ok,
        "thinking_blocks_seen": any(b["type"] in ("thinking", "redacted_thinking") for v in calls for b in v.get("blocks", [])),
        "visible_text_ok": bool(base_ok) and bool((a if a.get("ok") else out.get("A2_effort_no_temp", {})).get("visible_text")),
        "small_max_tokens_stop_reason": (out.get("B_small_max_tokens") or {}).get("stop_reason"),
        "small_max_tokens_visible_text": bool((out.get("B_small_max_tokens") or {}).get("visible_text")),
        "total_usd": round(sum(v.get("usd") or 0 for v in calls), 6),
        "calls": len(calls),
    }
    s = out["summary"]
    unexpected = []
    if s["auth_failed"]:
        unexpected.append("API key rejected (authentication_error) — probe could not reach the model; nothing about the model was verified")
    elif not s["effort_param_accepted"]:
        unexpected.append("model/effort call failed")
    if not s["visible_text_ok"]:
        unexpected.append("no visible text block in the normal call")
    if base_ok:
        try:
            json.loads((a if a.get("ok") else out["A2_effort_no_temp"])["visible_text"].strip().strip("`").replace("json", "", 1))
        except Exception:
            unexpected.append("visible text is not bare JSON (Vista JSON recovery may still cope)")
    s["unexpected"] = unexpected
    s["clean"] = not [u for u in unexpected if not u.startswith("visible text is not bare JSON")]
    return out
