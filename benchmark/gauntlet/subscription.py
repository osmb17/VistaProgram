"""SUBSCRIPTION_ASSISTED — run the real Vista pipeline with a Claude *subscription session*
(Claude Desktop / Cowork) answering Vista's own model requests. No API key, no API spend.

How it works
  1. `gauntlet.run --e2e <cases> --config subscription --lane <lane>` runs the frozen
     pipeline with SubscriptionExtractor. Every model request Vista makes is looked up in
     the lane's answer cache (Vista's own exact-cache format: model + max_tokens + prompt
     hash + image hash). A hit replays the stored answer. A miss is written to the QUEUE:
         VistaSteel/GauntletQueue/<lane>/pending/<request_id>/
             image.png|jpg   the exact image Vista would send
             prompt.txt      the exact prompt Vista would send
             request.json    neutral metadata (no case name, no gold)
     Independent requests of the same stage (e.g. all region crops of a page) are queued
     together; at the first miss of a different stage the run stops (its later prompts
     would depend on answers that do not exist yet). The case is recorded PENDING_ANSWERS.
  2. A FRESH Cowork task, connected ONLY to VistaSteel/GauntletQueue (never to VistaProgram,
     never inside the Vista Steel project), answers each request by writing answer.txt next
     to it, following ANSWERING_INSTRUCTIONS.md. That session never sees gold.
  3. `gauntlet.run --import-answers <lane>` validates each answer (must parse as JSON the way
     Vista parses model output), stores it in the lane cache with provenance, and moves the
     request to done/. Repeat 1-3 until a case runs with zero misses; that run is scored.

Why this is honest
  * Vista's prompts, images, parsing, dispatcher, engine, adapter, calculator are unchanged;
    only the party answering the model calls differs.
  * Re-running after a Vista code change replays every unchanged request for $0; changed
    prompts are re-queued. The answers are a fixed, inspectable artifact.
  * Not API-reproducible: the answering model is whatever the subscription session used.
    Its self-reported model id is recorded as SELF_REPORTED (unverified); nothing else is
    invented.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import BENCH, VISTA, now_utc, read_json, write_json

QUEUE_ROOT = Path(os.environ.get("GAUNTLET_QUEUE_ROOT", VISTA.parent / "GauntletQueue"))
CACHE_ROOT = BENCH / "gauntlet_cache"


def lane_cache(lane: str) -> Path:
    return CACHE_ROOT / f"subscription__{lane}"


def lane_queue(lane: str) -> Path:
    return QUEUE_ROOT / lane


def model_id(lane: str) -> str:
    # The cache key includes this string, so subscription answers can never collide with
    # API responses, and different lanes (e.g. different answering models) never mix.
    return f"subscription:{lane}"


class SubscriptionPending(BaseException):
    """BaseException on purpose: Vista's pipeline wraps many steps in `except Exception`
    (non-fatal handlers); a pending request must stop the run, not be swallowed."""


def _stage_of(context: str) -> str:
    c = (context or "").lower()
    for sep in (":", "_page", "_p"):
        if sep in c:
            return c.split(sep)[0]
    return c


def make_subscription_extractor():
    from src.llm_claude import ClaudeExtractor

    class SubscriptionExtractor(ClaudeExtractor):
        """No API client at all. Serves answers from the lane cache; queues misses."""

        def __init__(self, lane: str, *, debug_dir=None, token_budget=None, case_token: str = ""):
            self.api_key = None
            self.client = None          # any accidental API use fails loudly
            self.model = model_id(lane)
            self.lane = lane
            self.case_token = case_token
            self._init_common(debug_dir=debug_dir, token_budget=token_budget)
            self._exact_cache_enabled = True
            self._exact_cache_dir = lane_cache(lane)
            self.queued: List[str] = []
            self._pending_stage: Optional[str] = None
            self.bench_ledger: List[Dict[str, Any]] = []
            self.bench_usd = 0.0

        def _invoke_model(self, *, prompt, image_b64, media_type, max_tokens, context, slug):
            cache_path, meta = self._exact_cache_path(prompt, image_b64, media_type, max_tokens)
            rid = meta["cache_key"][:16]
            stage = _stage_of(context)
            if self._pending_stage is None:
                self._pending_stage = stage
            if stage != self._pending_stage:
                # do NOT queue it: whether (and how) this later-stage request is made depends on
                # answers that do not exist yet
                raise SubscriptionPending(f"{len(set(self.queued))} request(s) queued at stage "
                                          f"'{self._pending_stage}'; stopped before stage '{stage}'")
            q = lane_queue(self.lane) / "pending" / rid
            if not (q / "request.json").exists() and not (lane_queue(self.lane) / "done" / rid).exists():
                q.mkdir(parents=True, exist_ok=True)
                ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}.get(media_type, "png")
                (q / f"image.{ext}").write_bytes(base64.b64decode(image_b64))
                (q / "prompt.txt").write_text(prompt)
                write_json(q / "request.json", {
                    "request_id": rid, "cache_key": meta["cache_key"], "lane": self.lane,
                    "stage": stage, "context": context, "max_output_tokens_vista_expects": max_tokens,
                    "image_file": f"image.{ext}", "image_media_type": media_type,
                    "prompt_sha256": meta["prompt_hash"], "image_sha256": meta["image_hash"],
                    "queued_at": now_utc().isoformat(), "case_token": self.case_token})
            self.queued.append(rid)
            self.bench_ledger.append({"context": context, "queued_request": rid, "usd": 0.0})
            return None   # Vista treats it as an empty response and continues to the next independent call

    return SubscriptionExtractor


ANSWERING_INSTRUCTIONS = """# Answering Vista Gauntlet requests (subscription session)

You are standing in for Vista's vision model. Each folder in `pending/` is ONE request
Vista made: an image and the exact prompt Vista sent with it.

For every folder in `pending/` (any order):
1. Open the image (`image.png` / `image.jpg`) and read `prompt.txt` completely.
2. Answer exactly as the prompt asks. Vista parses your answer as JSON, so reply with the
   JSON object the prompt requests and nothing else (no prose, no markdown fences).
3. Save it as `answer.txt` in the same folder.
4. Do not open, search for, or use anything outside this GauntletQueue folder: no barlists,
   no shop drawings, no project notes, no memory of prior jobs. If the image is unclear,
   answer with what is visible and mark uncertainty the way the prompt allows. Never guess
   reinforcement that is not shown.

When finished, write `session.json` in this lane folder (one per answering session):
    {"answered_by": "subscription session",
     "model_self_reported": "<the model id you are configured as, if you know it; else null>",
     "app": "Claude Desktop / Cowork",
     "answered_at": "<UTC timestamp>",
     "notes": "<anything unusual>"}
Only write what you actually know. Do not invent metadata.
"""

STARTER_PROMPT = """Start a NEW Cowork task (not inside the Vista Steel project), connect ONLY the folder
VistaSteel/GauntletQueue, and paste:

  Open GauntletQueue/<lane>/ANSWERING_INSTRUCTIONS.md and follow it exactly for every
  request in GauntletQueue/<lane>/pending/. Do not read anything outside GauntletQueue.
"""


def ensure_lane(lane: str) -> Path:
    q = lane_queue(lane)
    (q / "pending").mkdir(parents=True, exist_ok=True)
    (q / "done").mkdir(parents=True, exist_ok=True)
    (q / "rejected").mkdir(parents=True, exist_ok=True)
    (q / "ANSWERING_INSTRUCTIONS.md").write_text(ANSWERING_INSTRUCTIONS)
    (q / "HOW_TO_START.txt").write_text(STARTER_PROMPT.replace("<lane>", lane))
    return q


def _parse_like_vista(txt: str) -> Optional[Dict[str, Any]]:
    """Exactly Vista's live-response parse path (src/llm_claude.py ClaudeExtractor._call):
    _clean_json_text -> _fix_unescaped_inch_symbols -> json.loads; on JSONDecodeError
    _try_extract_first_json_object(cleaned text). The last-resort `instructor` repair needs the
    paid API and is therefore NOT available: an answer that needs it is rejected."""
    from src.llm_claude import _clean_json_text, _fix_unescaped_inch_symbols, _try_extract_first_json_object
    t = _clean_json_text(str(txt or ""))
    try:
        d = json.loads(_fix_unescaped_inch_symbols(t))
        return d if isinstance(d, dict) else None
    except json.JSONDecodeError:
        return _try_extract_first_json_object(t)


def validate_queue(lane: str, trace_roots: Optional[List[Path]] = None) -> Dict[str, Any]:
    """Integrity checks BEFORE import. Never prints answer content.
    Per pending request: answer present; prompt/image bytes still hash to request.json;
    cache key recomputes from (model, max_tokens, prompt hash, image hash) exactly as Vista
    computes it; folder name == request id == cache_key[:16]; the cache key appears in Vista's
    own debug log of a harness run (independent record that Vista really made this request);
    answer parses through Vista's parse path; no unexpected files."""
    q = lane_queue(lane)
    sess_raw = (q / "session.json").read_text() if (q / "session.json").exists() else None
    try:
        session = json.loads(sess_raw) if sess_raw else None
        session_ok = isinstance(session, dict)
    except Exception:
        session, session_ok = None, False
    vista_keys = set()
    for root in trace_roots or [BENCH / "gauntlet_runs"]:
        for f in Path(root).glob("**/vista_out/debug/calls/*/request.json"):
            k = (read_json(f) or {}).get("exact_cache_key")
            if k:
                vista_keys.add(k)
    rows, problems = [], []
    for d in sorted((q / "pending").iterdir()):
        if not d.is_dir():
            continue
        req = read_json(d / "request.json") or {}
        chk: Dict[str, Any] = {"request_id": d.name, "stage": req.get("stage"), "case_token": req.get("case_token")}
        files = sorted(p.name for p in d.iterdir())
        allowed = {"request.json", "prompt.txt", "answer.txt", req.get("image_file")}
        chk["unexpected_files"] = [f for f in files if f not in allowed]
        prompt = (d / "prompt.txt").read_text() if (d / "prompt.txt").exists() else ""
        img = (d / str(req.get("image_file"))).read_bytes() if req.get("image_file") and (d / req["image_file"]).exists() else b""
        b64 = base64.b64encode(img).decode()
        ph = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        ih = hashlib.sha256(f"{req.get('image_media_type')}:{b64}".encode("utf-8")).hexdigest()
        key = hashlib.sha256(json.dumps({"model": model_id(lane), "max_tokens": req.get("max_output_tokens_vista_expects"),
                                         "prompt_hash": ph, "image_hash": ih}, sort_keys=True).encode("utf-8")).hexdigest()
        chk["prompt_unchanged"] = ph == req.get("prompt_sha256")
        chk["image_unchanged"] = ih == req.get("image_sha256")
        chk["cache_key_recomputes"] = key == req.get("cache_key")
        chk["id_matches_folder"] = d.name == req.get("request_id") == str(req.get("cache_key", ""))[:16]
        chk["seen_in_vista_debug_log"] = req.get("cache_key") in vista_keys
        chk["answer_present"] = (d / "answer.txt").exists()
        data = _parse_like_vista((d / "answer.txt").read_text()) if chk["answer_present"] else None
        chk["answer_parses"] = data is not None
        if data is not None:
            structs = data.get("structures") if isinstance(data.get("structures"), list) else None
            chk["has_structures_key"] = structs is not None
            chk["n_structures"] = len(structs or [])
            chk["n_needs_review"] = sum(1 for s in (structs or []) if isinstance(s, dict) and s.get("needs_review"))
        ok = all(chk[k] for k in ("prompt_unchanged", "image_unchanged", "cache_key_recomputes", "id_matches_folder",
                                   "seen_in_vista_debug_log", "answer_present", "answer_parses")) and not chk["unexpected_files"]
        chk["ok"] = ok
        if not ok:
            problems.append(chk)
        rows.append(chk)
    return {"lane": lane, "session_json_valid": session_ok, "session": session, "requests": rows,
            "n": len(rows), "n_ok": sum(r["ok"] for r in rows), "problems": problems}


def import_answers(lane: str) -> Dict[str, Any]:
    q = ensure_lane(lane)
    session = read_json(q / "session.json") or {}
    imported, rejected, waiting = [], [], []
    for d in sorted((q / "pending").iterdir()):
        req = read_json(d / "request.json")
        if not req:
            continue
        ans = d / "answer.txt"
        if not ans.exists():
            waiting.append(req["request_id"])
            continue
        txt = ans.read_text()
        data = _parse_like_vista(txt)
        if data is None:
            rejected.append({"request_id": req["request_id"], "reason": "answer is not parseable JSON"})
            shutil.move(str(d), str(q / "rejected" / d.name))
            continue
        payload = {"cached_at": now_utc().isoformat(), "source": "SUBSCRIPTION_ASSISTED", "lane": lane,
                   "request_id": req["request_id"], "stage": req.get("stage"), "context": req.get("context"),
                   "answered_by": session.get("answered_by", "subscription session"),
                   "configured_model": session.get("configured_model") or session.get("model_self_reported"),
                   "served_model": session.get("served_model") or "unknown",
                   "model_self_reported": session.get("model_self_reported"),
                   "model_self_reported_verified": False, "answered_at": session.get("answered_at"),
                   "app": session.get("app"),
                   "answer_sha256": hashlib.sha256(txt.encode()).hexdigest(),
                   "stop_reason": "subscription_answer", "data": data}
        write_json(lane_cache(lane) / f"{req['cache_key']}.json", payload)
        shutil.move(str(d), str(q / "done" / d.name))
        imported.append(req["request_id"])
    log = {"at": now_utc().isoformat(), "lane": lane, "imported": len(imported), "rejected": rejected,
           "still_waiting": len(waiting), "session": session}
    with (lane_cache(lane) / "_import_log.jsonl").open("a") as fh:
        fh.write(json.dumps(log) + "\n")
    return log


def lane_status(lane: str) -> Dict[str, Any]:
    q = lane_queue(lane)
    count = lambda p: len([x for x in p.iterdir() if x.is_dir()]) if p.exists() else 0
    answered = len([x for x in (q / "pending").iterdir() if (x / "answer.txt").exists()]) if (q / "pending").exists() else 0
    return {"lane": lane, "queue_dir": str(q), "pending": count(q / "pending"), "pending_answered_not_imported": answered,
            "done": count(q / "done"), "rejected": count(q / "rejected"),
            "cached_answers": len(list(lane_cache(lane).glob("*.json")))}


def answering_models(lane: str) -> List[str]:
    out = set()
    for f in lane_cache(lane).glob("*.json"):
        if f.name.startswith("_"):
            continue
        p = read_json(f) or {}
        out.add(f"configured={p.get('configured_model') or p.get('model_self_reported') or 'not reported'}; "
                f"served={p.get('served_model') or 'unknown'}")
    return sorted(out)
