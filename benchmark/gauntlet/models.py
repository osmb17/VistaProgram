"""Model configurations, pricing, and the two extractor wrappers.

DEPLOYED  -> LedgerExtractor: the unmodified production ClaudeExtractor; the wrapper
             only *records* usage after the real call returns (no behaviour change).
EXPERIMENTAL -> BenchmarkModelExtractor: benchmark-only. Overrides ONLY the provider
             call (_invoke_model) to send a different model, `output_config.effort`,
             thinking headroom in max_tokens, and temperature only if the API accepts it.
             Everything else in Vista (prompts, image encoding, caching, JSON recovery,
             dispatcher, adapter, calculator) is the frozen production code.

Pricing (USD per million tokens; thinking is billed as output). Verified 2026-10-04
against platform.claude.com model pages. Update here if Anthropic changes prices.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

PRICING = {
    "claude-fable-5-1": {"in": 10.0, "out": 50.0},
    "claude-opus-5-5": {"in": 4.0, "out": 20.0},
    "claude-sonnet-4-5-20250929": {"in": 3.0, "out": 15.0},
}

def _deployed_model() -> str:
    """The model production actually gives a new PRO job.

    Read from src.llm_claude.DEFAULT_PRO_MODEL rather than pinned here: this
    config claims to be "Vista as deployed", so a hardcoded id silently stops
    being true the moment production moves. It did -- this said
    claude-sonnet-4-5 after production defaulted to Opus 5.5.
    """
    try:
        from src.llm_claude import DEFAULT_PRO_MODEL
        return DEFAULT_PRO_MODEL
    except Exception:
        return "claude-opus-5-5"


CONFIGS = {
    "deployed": {"label": "deployed", "model": _deployed_model(), "effort": None,
                 "temperature": 0.0, "thinking_headroom": 0, "client": "LedgerExtractor(ClaudeExtractor)"},
    "fable51_high": {"label": "fable51_high", "model": "claude-fable-5-1", "effort": "high",
                     "temperature": "probe", "thinking_headroom": 16000,
                     "client": "BenchmarkModelExtractor (benchmark-only)"},
    "opus55_high": {"label": "opus55_high", "model": "claude-opus-5-5", "effort": "high",
                    "temperature": "probe", "thinking_headroom": 16000,
                    "client": "BenchmarkModelExtractor (benchmark-only)"},
}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> Optional[float]:
    p = PRICING.get(model)
    if not p:
        return None
    return round(input_tokens / 1e6 * p["in"] + output_tokens / 1e6 * p["out"], 6)


class BudgetExceeded(RuntimeError):
    pass


def _usage_dict(resp) -> Dict[str, Any]:
    u = getattr(resp, "usage", None)
    if u is None:
        return {}
    try:
        d = u.model_dump()
    except Exception:
        d = {k: getattr(u, k) for k in dir(u) if not k.startswith("_") and isinstance(getattr(u, k, None), (int, float, str, dict))}
    return d


def _blocks(resp) -> List[Dict[str, Any]]:
    out = []
    for b in getattr(resp, "content", []) or []:
        t = getattr(b, "type", "?")
        rec = {"type": t}
        if t == "text":
            rec["chars"] = len(getattr(b, "text", "") or "")
        elif t in ("thinking", "redacted_thinking"):
            rec["chars"] = len(getattr(b, "thinking", "") or getattr(b, "data", "") or "")
        out.append(rec)
    return out


def make_ledger_classes():
    """Import production lazily so this module is importable without the pipeline."""
    import anthropic
    from src.llm_claude import ClaudeExtractor

    class LedgerMixin:
        def _ledger_init(self, cfg, usd_cap):
            self.bench_cfg = cfg
            self.bench_ledger: List[Dict[str, Any]] = []
            self.bench_usd_cap = usd_cap
            self.bench_usd = 0.0

        def _ledger_record(self, context, resp, t0, extra=None):
            usage = _usage_dict(resp) if resp is not None else {}
            it, ot = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
            usd = cost_usd(self.model, it, ot) or 0.0
            self.bench_usd += usd
            rec = {"context": context, "model": self.model, "seconds": round(time.time() - t0, 2),
                   "usage": usage, "usd": usd, "stop_reason": getattr(resp, "stop_reason", None),
                   "blocks": _blocks(resp) if resp is not None else []}
            if extra:
                rec.update(extra)
            self.bench_ledger.append(rec)

    class LedgerExtractor(LedgerMixin, ClaudeExtractor):
        """Deployed client, unmodified; usage recorded after each real call."""
        def __init__(self, *a, usd_cap: float = 25.0, **k):
            super().__init__(*a, **k)
            self._ledger_init(CONFIGS["deployed"], usd_cap)

        def _invoke_model(self, **kw):
            if self.bench_usd >= self.bench_usd_cap:
                raise BudgetExceeded(f"benchmark USD cap {self.bench_usd_cap} reached")
            t0 = time.time()
            out = super()._invoke_model(**kw)
            if out is not None:
                it, ot = int(out.get("input_tokens") or 0), int(out.get("output_tokens") or 0)
                usd = cost_usd(self.model, it, ot) or 0.0
                self.bench_usd += usd
                self.bench_ledger.append({"context": kw.get("context"), "model": self.model,
                                          "seconds": round(time.time() - t0, 2),
                                          "usage": {"input_tokens": it, "output_tokens": ot}, "usd": usd,
                                          "stop_reason": out.get("stop_reason"), "blocks": []})
            return out

    class BenchmarkModelExtractor(LedgerMixin, ClaudeExtractor):
        """BENCHMARK-ONLY. Never used by production code paths."""
        def __init__(self, cfg: Dict[str, Any], *, temperature_ok: bool, debug_dir=None,
                     token_budget=None, usd_cap: float = 25.0):
            super().__init__(model=cfg["model"], debug_dir=debug_dir, token_budget=token_budget)
            self._ledger_init(cfg, usd_cap)
            self.temperature_ok = temperature_ok

        def _invoke_model(self, *, prompt, image_b64, media_type, max_tokens, context, slug):
            if self.bench_usd >= self.bench_usd_cap:
                raise BudgetExceeded(f"benchmark USD cap {self.bench_usd_cap} reached")
            payload = [{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": image_b64}},
                {"type": "text", "text": prompt}]}]
            mt = int(max_tokens) + int(self.bench_cfg.get("thinking_headroom") or 0)
            kwargs = dict(model=self.model, max_tokens=mt, messages=payload)
            if self.bench_cfg.get("effort"):
                kwargs["output_config"] = {"effort": self.bench_cfg["effort"]}
            if self.temperature_ok:
                kwargs["extra_body"] = {"temperature": 0.0}   # SDK>=1.x has no temperature kwarg
            resp, last = None, None
            for attempt, wait in enumerate((0, 5, 15, 40)):
                if wait:
                    time.sleep(wait)
                t0 = time.time()
                try:
                    self._apply_request_pacing(context)
                    resp = self.client.messages.create(**kwargs)
                    break
                except (anthropic.RateLimitError, anthropic.APIConnectionError, anthropic.APITimeoutError,
                        anthropic.InternalServerError) as e:
                    last = e
                    continue
            if resp is None:
                self.bench_ledger.append({"context": context, "error": repr(last)})
                return None
            self._ledger_record(context, resp, t0, {"requested_max_tokens": int(max_tokens), "sent_max_tokens": mt})
            text = "".join(getattr(b, "text", "") or "" for b in resp.content if getattr(b, "type", "") == "text")
            u = _usage_dict(resp)
            return {"text": text, "input_tokens": int(u.get("input_tokens") or 0),
                    "output_tokens": int(u.get("output_tokens") or 0), "stop_reason": resp.stop_reason}

    return LedgerExtractor, BenchmarkModelExtractor
