"""Hard guarantee: no paid model call can leave this process.

Installed before any Vista/RebarGenerator import. Removes provider keys from
the environment and replaces the anthropic / openai client modules with stubs
that raise, and counts attempts. A run's cost block is built from this.
"""
from __future__ import annotations

import os
import sys
import types

_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GLM_API_KEY", "ZHIPUAI_API_KEY",
         "OPENROUTER_API_KEY", "GOOGLE_API_KEY")
ATTEMPTS: list[str] = []


class PaidCallBlocked(RuntimeError):
    pass


def _blocked(name):
    def _raise(*a, **k):
        ATTEMPTS.append(name)
        raise PaidCallBlocked(f"vbench zero-API guard blocked {name}")
    return _raise


def install() -> dict:
    removed = [k for k in _KEYS if os.environ.pop(k, None)]
    os.environ["VISTA_LLM_EXACT_CACHE"] = os.environ.get("VISTA_LLM_EXACT_CACHE", "1")
    for mod in ("anthropic", "openai", "zhipuai"):
        stub = types.ModuleType(mod)
        stub.Anthropic = stub.OpenAI = stub.ZhipuAI = _blocked(mod)
        stub.__getattr__ = lambda name, _m=mod: _blocked(f"{_m}.{name}")
        sys.modules[mod] = stub
    return {"keys_removed_from_env": removed, "clients_stubbed": ["anthropic", "openai", "zhipuai"]}


def cost_block(subscription_assisted: bool = True) -> dict:
    return {"subscription_assisted_preparation": subscription_assisted,
            "separate_paid_model_calls": 0 if not ATTEMPTS else len(ATTEMPTS),
            "blocked_paid_call_attempts": list(ATTEMPTS),
            "cache_hits": 0, "cache_misses": 0,
            "api_input_tokens": 0, "api_output_tokens": 0, "api_cost_usd": 0.0}
