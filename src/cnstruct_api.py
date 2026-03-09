from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from .cnstruct_diff import build_addendum_diff
from .cnstruct_queue import enqueue_pipeline_job
from .cnstruct_store import JobStore
from .llm_claude import ClaudeExtractor


class JobOut(BaseModel):
    job_id: str
    status: str
    message: Optional[str] = None
    filename: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    model: Optional[str] = None
    ocr: Optional[bool] = None


class AddendumIn(BaseModel):
    old_job_id: str
    new_job_id: str


class ChatIn(BaseModel):
    job_id: str
    question: str


def _parse_pages_arg(pages: str) -> Optional[List[int]]:
    if not pages:
        return None
    out: List[int] = []
    for part in str(pages).split(","):
        p = part.strip()
        if not p:
            continue
        if "-" in p:
            a, b = p.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(p))
    return sorted(set(out)) if out else None


def _job_to_out(job: Dict[str, Any]) -> JobOut:
    return JobOut(
        job_id=str(job["job_id"]),
        status=str(job["status"]),
        message=job.get("message"),
        filename=job.get("filename"),
        created_at=job.get("created_at"),
        updated_at=job.get("updated_at"),
        model=job.get("model"),
        ocr=bool(job.get("ocr", False)),
    )


def _load_barlist(job: Dict[str, Any]) -> pd.DataFrame:
    p = Path(job["out_dir"]) / "barlist.csv"
    if not p.exists():
        raise FileNotFoundError(str(p))
    return pd.read_csv(p)


def create_app(
    out_root: Path = Path("out/cnstruct_jobs"),
    db_path: Path = Path("out/cnstruct/cnstruct.db"),
    redis_url: str = "redis://127.0.0.1:6379/0",
    queue_name: str = "cnstruct",
) -> FastAPI:
    load_dotenv()
    out_root = Path(out_root)
    db_path = Path(db_path)
    out_root.mkdir(parents=True, exist_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    store = JobStore(db_path)
    app = FastAPI(title="Cnstruct API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _dashboard_html() -> str:
        return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Cnstruct</title>
  <style>
    :root {
      --bg: #f3f5f7;
      --card: #ffffff;
      --ink: #1f2a33;
      --muted: #6d7a86;
      --line: #d7dee5;
      --accent: #0f766e;
      --danger: #b42318;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font: 14px/1.4 "Avenir Next", "Segoe UI", sans-serif;
      color: var(--ink);
      background: linear-gradient(180deg, #f8fafb, var(--bg));
    }
    .wrap { max-width: 1200px; margin: 20px auto; padding: 0 16px; }
    .top { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; }
    .brand { font-weight: 700; letter-spacing: 0.3px; font-size: 22px; }
    .muted { color: var(--muted); }
    .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
    .card {
      background: var(--card);
      border: 1px solid var(--line);
      border-radius: 12px;
      padding: 14px;
      box-shadow: 0 1px 2px rgba(16,24,40,.04);
    }
    h3 { margin: 0 0 10px; font-size: 15px; }
    input, select, button, textarea {
      width: 100%; padding: 8px 10px; border: 1px solid var(--line); border-radius: 8px;
      background: #fff; color: var(--ink);
    }
    textarea { min-height: 70px; resize: vertical; }
    button {
      background: var(--accent);
      color: #fff;
      border: none;
      font-weight: 600;
      cursor: pointer;
    }
    button.secondary { background: #475467; }
    .row { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 8px; }
    .row3 { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px; margin-bottom: 8px; }
    .table-wrap { max-height: 360px; overflow: auto; border: 1px solid var(--line); border-radius: 8px; }
    table { width: 100%; border-collapse: collapse; background: #fff; }
    th, td { padding: 8px; border-bottom: 1px solid #edf1f5; text-align: left; font-size: 12px; vertical-align: top; }
    th { position: sticky; top: 0; background: #f8fafc; z-index: 1; }
    .status { font-weight: 600; }
    .s-completed { color: #067647; }
    .s-failed { color: var(--danger); }
    .pill {
      display: inline-block; padding: 2px 8px; border-radius: 999px; background: #f2f4f7; border: 1px solid #e4e7ec; font-size: 11px;
    }
    pre {
      white-space: pre-wrap; word-break: break-word; margin: 0;
      background: #f8fafc; border: 1px solid var(--line); border-radius: 8px; padding: 10px;
      max-height: 280px; overflow: auto;
    }
    .full { grid-column: 1 / -1; }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="top">
      <div>
        <div class="brand">Cnstruct</div>
        <div class="muted">Upload plans, process rebar takeoff, chat, and run addendum diffs.</div>
      </div>
      <div><button class="secondary" onclick="refreshJobs()">Refresh Jobs</button></div>
    </div>

    <div class="grid">
      <section class="card">
        <h3>Upload Job</h3>
        <form id="uploadForm">
          <div class="row">
            <input type="file" id="file" name="file" accept=".pdf" required />
            <input id="pages" name="pages" placeholder="Pages (optional), e.g. 1-5,8" />
          </div>
          <div class="row">
            <input id="model" name="model" value="claude-sonnet-4-5-20250929" />
            <label class="pill"><input id="ocr" name="ocr" type="checkbox" style="width:auto; margin-right:8px;" />Force OCR</label>
          </div>
          <button type="submit">Upload + Queue</button>
        </form>
        <div id="uploadResult" class="muted" style="margin-top:8px;"></div>
      </section>

      <section class="card">
        <h3>Addendum Diff</h3>
        <div class="row">
          <input id="oldJob" placeholder="Old job id" />
          <input id="newJob" placeholder="New job id" />
        </div>
        <button onclick="runDiff()">Compare</button>
        <pre id="diffOut" style="margin-top:8px;"></pre>
      </section>

      <section class="card full">
        <h3>Jobs</h3>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Job ID</th><th>Status</th><th>Message</th><th>Updated</th><th>Artifacts</th>
              </tr>
            </thead>
            <tbody id="jobsBody"></tbody>
          </table>
        </div>
      </section>

      <section class="card full">
        <h3>AI Support Chat</h3>
        <div class="row3">
          <input id="chatJobId" placeholder="Job id" />
          <textarea id="chatQ" placeholder="Ask about bars, structures, review flags, changes..."></textarea>
          <button onclick="askChat()">Ask</button>
        </div>
        <pre id="chatOut"></pre>
      </section>
    </div>
  </div>

  <script>
    async function api(url, opts={}) {
      const res = await fetch(url, opts);
      const ct = res.headers.get('content-type') || '';
      const body = ct.includes('application/json') ? await res.json() : await res.text();
      if (!res.ok) {
        const msg = (body && body.detail) ? body.detail : body;
        throw new Error(msg || ('HTTP ' + res.status));
      }
      return body;
    }

    function esc(s) {
      return String(s ?? '')
        .replaceAll('&', '&amp;')
        .replaceAll('<', '&lt;')
        .replaceAll('>', '&gt;')
        .replaceAll('"', '&quot;')
        .replaceAll("'", '&#39;');
    }

    async function refreshJobs() {
      const body = document.getElementById('jobsBody');
      body.innerHTML = '<tr><td colspan="5" class="muted">Loading...</td></tr>';
      try {
        const jobs = await api('/api/v1/jobs?limit=200');
        if (!jobs.length) {
          body.innerHTML = '<tr><td colspan="5" class="muted">No jobs yet.</td></tr>';
          return;
        }
        body.innerHTML = jobs.map(j => {
          const statusClass = 's-' + String(j.status || '').toLowerCase();
          const art = [
            ['barlist.csv', `/api/v1/jobs/${encodeURIComponent(j.job_id)}/download/barlist.csv`],
            ['structures.csv', `/api/v1/jobs/${encodeURIComponent(j.job_id)}/download/structures.csv`],
            ['review_queue.csv', `/api/v1/jobs/${encodeURIComponent(j.job_id)}/download/review_queue.csv`],
            ['interactive_report.html', `/api/v1/jobs/${encodeURIComponent(j.job_id)}/download/interactive_report.html`],
          ];
          const links = art.map(([n, u]) => `<a href="${u}" target="_blank">${n}</a>`).join(' | ');
          return `<tr>
            <td><code>${esc(j.job_id)}</code></td>
            <td class="status ${statusClass}">${esc(j.status)}</td>
            <td>${esc(j.message || '')}</td>
            <td>${esc(j.updated_at || '')}</td>
            <td>${links}</td>
          </tr>`;
        }).join('');
      } catch (e) {
        body.innerHTML = `<tr><td colspan="5" style="color:#b42318;">${esc(e.message)}</td></tr>`;
      }
    }

    document.getElementById('uploadForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      const out = document.getElementById('uploadResult');
      out.textContent = 'Uploading...';
      try {
        const fd = new FormData();
        const file = document.getElementById('file').files[0];
        if (!file) throw new Error('Choose a PDF first');
        fd.append('file', file);
        fd.append('model', document.getElementById('model').value || 'claude-sonnet-4-5-20250929');
        fd.append('pages', document.getElementById('pages').value || '');
        fd.append('ocr', document.getElementById('ocr').checked ? 'true' : 'false');
        const job = await api('/api/v1/jobs/upload', { method: 'POST', body: fd });
        out.innerHTML = `Queued: <code>${esc(job.job_id)}</code> (${esc(job.status)})`;
        document.getElementById('chatJobId').value = job.job_id;
        document.getElementById('newJob').value = job.job_id;
        await refreshJobs();
      } catch (e2) {
        out.innerHTML = `<span style="color:#b42318;">${esc(e2.message)}</span>`;
      }
    });

    async function runDiff() {
      const out = document.getElementById('diffOut');
      out.textContent = 'Comparing...';
      try {
        const old_job_id = document.getElementById('oldJob').value.trim();
        const new_job_id = document.getElementById('newJob').value.trim();
        const data = await api('/api/v1/addendum/diff', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ old_job_id, new_job_id })
        });
        out.textContent = JSON.stringify(data, null, 2);
      } catch (e) {
        out.textContent = 'Error: ' + e.message;
      }
    }

    async function askChat() {
      const out = document.getElementById('chatOut');
      out.textContent = 'Thinking...';
      try {
        const job_id = document.getElementById('chatJobId').value.trim();
        const question = document.getElementById('chatQ').value.trim();
        const data = await api('/api/v1/chat', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ job_id, question })
        });
        out.textContent = data.answer || '';
      } catch (e) {
        out.textContent = 'Error: ' + e.message;
      }
    }

    refreshJobs();
    setInterval(refreshJobs, 12000);
  </script>
</body>
</html>"""

    @app.get("/", response_class=HTMLResponse)
    def dashboard() -> str:
        return _dashboard_html()

    @app.get("/api/v1/health")
    def health() -> Dict[str, Any]:
        return {"ok": True, "name": "Cnstruct"}

    @app.get("/api/v1/jobs", response_model=List[JobOut])
    def list_jobs(limit: int = 100) -> List[JobOut]:
        rows = store.list_jobs(limit=max(1, min(int(limit), 500)))
        return [_job_to_out(r) for r in rows]

    @app.post("/api/v1/jobs/upload", response_model=JobOut)
    async def upload_job(
        file: UploadFile = File(...),
        model: str = Form("claude-sonnet-4-5-20250929"),
        ocr: bool = Form(False),
        pages: str = Form(""),
    ) -> JobOut:
        if not file.filename or not file.filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=400, detail="Only PDF files are supported")

        ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        stem = Path(file.filename).stem.replace(" ", "_")
        job_id = f"CN_{ts}_{stem}"[:96]
        job_dir = out_root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        input_pdf = job_dir / file.filename
        with open(input_pdf, "wb") as f:
            shutil.copyfileobj(file.file, f)

        page_list = _parse_pages_arg(pages)
        job = store.create_job(
            job_id=job_id,
            filename=file.filename,
            pdf_path=str(input_pdf),
            out_dir=str(job_dir),
            model=model,
            ocr=ocr,
            pages=page_list,
        )

        try:
            rq_id = enqueue_pipeline_job(
                job_id=job_id,
                db_path=str(db_path),
                out_root=str(out_root),
                model=model,
                redis_url=redis_url,
                queue_name=queue_name,
            )
            store.update_job_status(job_id, "queued", message=f"Queued on {queue_name} ({rq_id})")
        except Exception as exc:
            # Keep failure explicit so users do not think processing started.
            store.update_job_status(job_id, "failed", message="Queue enqueue failed", error=str(exc))
            raise HTTPException(status_code=500, detail=f"Queue enqueue failed: {exc}")

        fresh = store.get_job(job_id)
        if not fresh:
            raise HTTPException(status_code=500, detail="Job created but metadata read failed")
        return _job_to_out(fresh)

    @app.get("/api/v1/jobs/{job_id}", response_model=JobOut)
    def get_job(job_id: str) -> JobOut:
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        return _job_to_out(row)

    @app.get("/api/v1/jobs/{job_id}/artifacts")
    def get_artifacts(job_id: str) -> Dict[str, Any]:
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        out_dir = Path(row["out_dir"])
        artifacts = [
            "barlist.csv",
            "structures.csv",
            "review_queue.csv",
            "interactive_report.html",
            "audit.json",
        ]
        return {
            "job_id": job_id,
            "status": row["status"],
            "artifacts": [
                {
                    "name": name,
                    "exists": (out_dir / name).exists(),
                    "download_url": f"/api/v1/jobs/{job_id}/download/{name}",
                }
                for name in artifacts
            ],
        }

    @app.get("/api/v1/jobs/{job_id}/download/{name}")
    def download_artifact(job_id: str, name: str) -> FileResponse:
        allowed = {
            "barlist.csv",
            "structures.csv",
            "review_queue.csv",
            "interactive_report.html",
            "audit.json",
            "summary.csv",
            "accuracy_report.csv",
        }
        if name not in allowed:
            raise HTTPException(status_code=400, detail="Unsupported artifact")
        row = store.get_job(job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        p = Path(row["out_dir"]) / name
        if not p.exists():
            raise HTTPException(status_code=404, detail="Artifact not found")
        return FileResponse(str(p), filename=name)

    @app.post("/api/v1/addendum/diff")
    def addendum_diff(payload: AddendumIn) -> Dict[str, Any]:
        old_job = store.get_job(payload.old_job_id)
        new_job = store.get_job(payload.new_job_id)
        if not old_job or not new_job:
            raise HTTPException(status_code=404, detail="One or both jobs not found")
        try:
            old_df = _load_barlist(old_job)
            new_df = _load_barlist(new_job)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=400, detail=f"Missing barlist: {exc}")

        diff = build_addendum_diff(old_df, new_df)
        store.save_addendum_summary(payload.old_job_id, payload.new_job_id, diff)
        return diff

    @app.post("/api/v1/chat")
    def chat(payload: ChatIn) -> Dict[str, str]:
        row = store.get_job(payload.job_id)
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        try:
            df = _load_barlist(row)
        except FileNotFoundError:
            raise HTTPException(status_code=400, detail="Job not completed or barlist missing")

        sample = df.head(40).fillna("").to_dict(orient="records")
        summary = {
            "rows": int(len(df)),
            "structures": int(df.get("StructureLabel", pd.Series(dtype=str)).astype(str).nunique()),
            "review_rows": int(
                (
                    df.get("NeedsReview", pd.Series(dtype=bool))
                    .astype(str)
                    .str.lower()
                    .isin({"true", "1", "yes"})
                ).sum()
            ),
        }

        recent_chat = store.get_recent_chat(payload.job_id, limit=8)
        conv_lines = [f"{m['role']}: {m['content']}" for m in recent_chat]
        context = (
            "You are Cnstruct AI support for rebar estimators.\n"
            "Answer only from the provided extracted job data.\n"
            "If data is missing, say what is missing and what file/page to review.\n\n"
            f"Job summary: {summary}\n"
            f"Sample rows (first 40 max): {sample}\n"
            f"Recent conversation: {conv_lines}\n"
            f"Question: {payload.question}\n"
        )

        try:
            ext = ClaudeExtractor(model=str(row.get("model") or "claude-sonnet-4-5-20250929"))
            resp = ext.client.messages.create(
                model=str(row.get("model") or "claude-sonnet-4-5-20250929"),
                max_tokens=800,
                temperature=0,
                messages=[{"role": "user", "content": context}],
            )
            answer = ""
            for block in getattr(resp, "content", []):
                txt = getattr(block, "text", None)
                if txt:
                    answer += txt
            answer = answer.strip() or "No answer returned."
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Chat failed: {exc}")

        store.append_chat(payload.job_id, "user", payload.question)
        store.append_chat(payload.job_id, "assistant", answer)
        return {"answer": answer}

    return app


def run_api_server(
    host: str = "127.0.0.1",
    port: int = 8081,
    out_root: Path = Path("out/cnstruct_jobs"),
    db_path: Path = Path("out/cnstruct/cnstruct.db"),
    redis_url: str = "redis://127.0.0.1:6379/0",
    queue_name: str = "cnstruct",
) -> None:
    import uvicorn

    app = create_app(
        out_root=out_root,
        db_path=db_path,
        redis_url=redis_url,
        queue_name=queue_name,
    )
    uvicorn.run(app, host=host, port=int(port))
