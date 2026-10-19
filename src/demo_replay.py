"""
DEMO / RECORDED REPLAY mode for local demonstrations (never production).

Runs the real pipeline (render -> parse -> dispatcher -> Classic engine -> review ->
export) on a drawing, but every model request is answered from a previously recorded
live Opus 5.5 run of that same PDF. Nothing is sent to Anthropic: the SDK client is
replaced by one that only serves recorded responses, and a request that does not match
a recorded one (model, max_tokens, prompt text, image pixels) fails the job.

Classic calculations, dimension authority and engineering review are computed fresh,
by the current code, from the recorded model output; nothing downstream of the model
is replayed.

Enable:   CNSTRUCT_DEMO_REPLAY=1   (local API only)
Refused:  when CNSTRUCT_API_KEY is set, CNSTRUCT_PREVIEW_MODE=0, or FLY_APP_NAME is set
          (any production deployment). In demo mode a PDF with no recording FAILS with a
          clear message; it never falls back to a paid live call.

Every replayed job writes demo_replay.json (mode RECORDED_REPLAY, source run, original
recording date and cost, live_api_calls 0) and the API reports it on the job.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import threading
import types
from pathlib import Path
from typing import Any, Dict, Optional

VISTA = Path(__file__).resolve().parents[1]
RECORDINGS_ROOT = VISTA / "out" / "live_comparison"
# Recorded live Opus 5.5 runs (2026-10-13). Each must carry run_manifest.json with the
# drawing's sha256 and the model; both are checked before anything is replayed.
RECORDINGS = {
    "G06": "G06/opus55_r2",
    "G07": "G07/opus55",
}
MARKER = "demo_replay.json"
_lock = threading.Lock()          # env + client swaps are process-wide: one replay at a time


class DemoReplayError(RuntimeError):
    pass


def enabled() -> bool:
    if str(os.getenv("CNSTRUCT_DEMO_REPLAY", "")).strip() != "1":
        return False
    return production_reason() is None


def production_reason() -> Optional[str]:
    """Why demo replay must stay off here, or None if this looks like a local run."""
    if os.getenv("CNSTRUCT_API_KEY", "").strip():
        return "CNSTRUCT_API_KEY is set (authenticated deployment)"
    if str(os.getenv("CNSTRUCT_PREVIEW_MODE", "1")).strip().lower() in {"0", "false", "no"}:
        return "CNSTRUCT_PREVIEW_MODE=0 (queued production mode)"
    if os.getenv("FLY_APP_NAME"):
        return "running on Fly"
    return None


def status() -> Dict[str, Any]:
    requested = str(os.getenv("CNSTRUCT_DEMO_REPLAY", "")).strip() == "1"
    return {"requested": requested, "enabled": enabled(),
            "blocked_reason": production_reason() if requested else None,
            "recordings": sorted(k for k, v in RECORDINGS.items() if (RECORDINGS_ROOT / v / "llm_cache").is_dir())}


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def find_recording(pdf: Path) -> Optional[Dict[str, Any]]:
    sha = _sha256(pdf)
    for name, rel in RECORDINGS.items():
        run = RECORDINGS_ROOT / rel
        mp = run / "run_manifest.json"
        if not mp.exists() or not (run / "vista_out" / "debug" / "calls").is_dir():
            continue
        m = json.loads(mp.read_text())
        if m.get("pdf_sha256") == sha:
            return {"name": name, "run": run, "manifest": m}
    return None


def _pixel_sha(png_bytes: bytes) -> str:
    from PIL import Image
    im = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    return hashlib.sha256(f"{im.size}".encode() + im.tobytes()).hexdigest()


def _load_recorded(run: Path) -> Dict[tuple, Dict[str, Any]]:
    """(model, max_tokens, prompt sha, pixel sha) -> recorded raw response text."""
    debug = run / "vista_out" / "debug"
    ledger = json.loads((run / "ledger.json").read_text()) if (run / "ledger.json").exists() else []
    stop = {r.get("context"): r.get("stop_reason") for r in ledger}
    out: Dict[tuple, Dict[str, Any]] = {}
    for d in sorted((debug / "calls").iterdir()):
        req_p, raw_p = d / "request.json", d / "response_raw.txt"
        if not (req_p.exists() and raw_p.exists()):
            continue
        req = json.loads(req_p.read_text())
        from src.llm_claude import model_request_kwargs   # what the production client sends
        key = (req["model"], model_request_kwargs(req["model"], int(req["max_tokens"]))["max_tokens"],
               hashlib.sha256((d / "prompt.txt").read_bytes()).hexdigest(),
               _pixel_sha((debug / req["image_path"]).read_bytes()))
        out[key] = {"call": d.name, "context": req.get("context"), "text": raw_p.read_text(),
                    "stop_reason": stop.get(req.get("context"), "end_turn")}
    return out


class _ReplayMessages:
    def __init__(self, recorded):
        self.recorded, self.served, self.misses = recorded, [], []

    def create(self, **kw):
        content = kw["messages"][0]["content"]
        img = next(c for c in content if c.get("type") == "image")["source"]["data"]
        prompt = next(c for c in content if c.get("type") == "text")["text"]
        key = (kw["model"], int(kw["max_tokens"]), hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
               _pixel_sha(base64.b64decode(img)))
        hit = self.recorded.get(key)
        if hit is None:
            self.misses.append({"model": kw["model"], "max_tokens": kw["max_tokens"], "prompt_sha": key[2][:16]})
            raise DemoReplayError("demo replay: no recorded response for this request (no API call made)")
        self.served.append({"call": hit["call"], "context": hit["context"]})
        usage = {"input_tokens": 0, "output_tokens": 0}
        return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=hit["text"])],
                                     usage=types.SimpleNamespace(**usage, model_dump=lambda: dict(usage)),
                                     stop_reason=hit["stop_reason"], model=kw["model"])


class _ReplayClient:
    def __init__(self, recorded):
        self.messages = _ReplayMessages(recorded)


def run_replay(pdf: Path, out_dir: Path, job_id: str, progress_cb=None) -> Dict[str, Any]:
    """Run the full pipeline for `pdf` with recorded model responses. Raises DemoReplayError."""
    if not enabled():
        raise DemoReplayError(f"demo replay is not enabled here ({production_reason() or 'CNSTRUCT_DEMO_REPLAY!=1'})")
    rec = find_recording(pdf)
    if rec is None:
        raise DemoReplayError(
            "Demo replay mode: no recorded Opus run for this drawing. Live extraction is disabled "
            f"in demo mode (no API calls). Recorded drawings: {', '.join(sorted(RECORDINGS))}.")
    m = rec["manifest"]
    model = m["model"]
    client = _ReplayClient(_load_recorded(rec["run"]))

    import src.pipeline as P
    from src.llm_claude import ClaudeExtractor

    keys = ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "VISTA_LLM_CACHE_DIR", "VISTA_MEMORY_CORPUS_PATH",
            "VISTA_CAPTURE_DIR", "VISTA_ANTHROPIC_CLIENT_RETRIES")
    iso = out_dir / "demo_isolation"
    (iso / "capture").mkdir(parents=True, exist_ok=True)
    (iso / "llm_cache").mkdir(parents=True, exist_ok=True)
    (iso / "empty_corpus.jsonl").write_text("")
    holder: Dict[str, Any] = {}

    def factory(model=None, debug_dir=None, token_budget=None):
        ex = ClaudeExtractor(api_key="demo-replay-no-key", model=model_name, debug_dir=debug_dir,
                             token_budget=token_budget)
        ex.client = client                     # recorded responses only; no network client exists
        ex._apply_request_pacing = lambda ctx: None
        holder["ex"] = ex
        return ex

    model_name = model
    with _lock:
        saved = {k: os.environ.get(k) for k in keys}
        orig_factory = P.make_extractor
        try:
            os.environ.update({
                "ANTHROPIC_API_KEY": "demo-replay-no-key",
                "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",      # any stray client fails locally
                "VISTA_LLM_CACHE_DIR": str(iso / "llm_cache"),   # fresh, empty: every call goes to replay
                "VISTA_MEMORY_CORPUS_PATH": str(iso / "empty_corpus.jsonl"),
                "VISTA_CAPTURE_DIR": str(iso / "capture"),
                "VISTA_ANTHROPIC_CLIENT_RETRIES": "0",
            })
            P.make_extractor = factory
            P.run(pdf, out_dir, job_id, dpi=int(m.get("dpi") or 300), model=model, progress_cb=progress_cb)
        finally:
            P.make_extractor = orig_factory
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    msgs = client.messages
    marker = {
        "mode": "RECORDED_REPLAY",
        "label": "Recorded Opus 5.5 responses replayed — not a live extraction",
        "recording": rec["name"], "recording_run": str(rec["run"].relative_to(VISTA)),
        "model": model, "recorded_vista_head": m.get("vista_head"),
        "recorded_cost_usd": m.get("usd"), "replay_cost_usd": 0.0, "live_api_calls": 0,
        "model_requests_served": len(msgs.served), "misses": len(msgs.misses),
        "classic": "computed fresh by the current Classic engine from the recorded model output",
    }
    (out_dir / MARKER).write_text(json.dumps(marker, indent=2))
    if msgs.misses:
        raise DemoReplayError(f"demo replay: {len(msgs.misses)} model request(s) had no recording; "
                              "result withheld (no API call made)")
    return marker


def read_marker(out_dir: Optional[str]) -> Optional[Dict[str, Any]]:
    if not out_dir:
        return None
    p = Path(str(out_dir)) / MARKER
    try:
        return json.loads(p.read_text()) if p.exists() else None
    except (OSError, ValueError):
        return None
