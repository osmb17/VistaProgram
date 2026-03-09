from __future__ import annotations

import argparse
import cgi
import html
import json
import mimetypes
import threading
import traceback
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, quote, unquote, urlparse

from dotenv import load_dotenv

from .pipeline import run as run_pipeline


def _parse_pages(pages_raw: str) -> Optional[list[int]]:
    """
    Parse page expression syntax accepted by the CLI.

    Examples:
    - "" -> None (all pages)
    - "1,3,5-7" -> [1, 3, 5, 6, 7]
    """
    s = (pages_raw or "").strip()
    if not s:
        return None
    out: list[int] = []
    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return sorted(set(out))


def _safe_job_name(seed: str) -> str:
    """
    Keep job names deterministic and filesystem-safe.
    """
    cleaned = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in (seed or "job"))
    cleaned = cleaned.strip("-_")
    if not cleaned:
        cleaned = "job"
    return cleaned[:80]


@dataclass
class ServerConfig:
    out_root: Path
    model_default: str
    dpi_default: int


class VistaWebHandler(BaseHTTPRequestHandler):
    """
    Minimal local UI around the existing pipeline.

    Design goals:
    - Zero architecture changes to extraction code.
    - Keep all outputs in the same format/location style you already use.
    - Make manual testing easier for non-terminal users.
    """

    server_version = "CnstructWeb/0.1"

    @property
    def cfg(self) -> ServerConfig:
        return self.server.config  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args) -> None:  # noqa: D401
        # Keep stdout logs concise during local usage.
        super().log_message(fmt, *args)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/":
            self._render_home()
            return
        if path == "/job":
            qs = parse_qs(parsed.query)
            job_id = (qs.get("id") or [""])[0].strip()
            self._render_job(job_id)
            return
        if path == "/file":
            qs = parse_qs(parsed.query)
            job_id = (qs.get("id") or [""])[0].strip()
            rel = (qs.get("path") or [""])[0].strip()
            self._serve_file(job_id, rel)
            return
        if path == "/api/status":
            qs = parse_qs(parsed.query)
            job_id = (qs.get("id") or [""])[0].strip()
            self._api_status(job_id)
            return

        self._send_text(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/run":
            self._send_text(HTTPStatus.NOT_FOUND, "Not found")
            return

        form = cgi.FieldStorage(
            fp=self.rfile,
            headers=self.headers,
            environ={
                "REQUEST_METHOD": "POST",
                "CONTENT_TYPE": self.headers.get("Content-Type", ""),
            },
            keep_blank_values=True,
        )

        # We require a PDF upload every run to keep the flow explicit.
        pdf_field = form["pdf"] if "pdf" in form else None
        if pdf_field is None or not getattr(pdf_field, "file", None):
            self._send_text(HTTPStatus.BAD_REQUEST, "Missing uploaded PDF")
            return

        model = (form.getvalue("model", self.cfg.model_default) or self.cfg.model_default).strip()
        pages_raw = (form.getvalue("pages", "") or "").strip()
        dpi_raw = (form.getvalue("dpi", str(self.cfg.dpi_default)) or str(self.cfg.dpi_default)).strip()
        ocr_val = form.getvalue("ocr")
        ocr_enabled = ocr_val is not None and ocr_val not in ("", "false", "0")

        try:
            dpi = int(dpi_raw)
        except ValueError:
            self._send_text(HTTPStatus.BAD_REQUEST, "Invalid DPI")
            return

        try:
            pages = _parse_pages(pages_raw)
        except Exception:
            self._send_text(HTTPStatus.BAD_REQUEST, "Invalid pages format (use e.g. 1,3,5-7)")
            return

        original_name = Path(getattr(pdf_field, "filename", "") or "upload.pdf").name
        stem = _safe_job_name(Path(original_name).stem)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        job_id = f"WEB_{timestamp}_{stem}"
        job_dir = self.cfg.out_root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        input_pdf = job_dir / original_name
        # Write upload to disk first so the run is reproducible from artifacts.
        with open(input_pdf, "wb") as f:
            f.write(pdf_field.file.read())

        base_status = {
            "job_id": job_id,
            "input_pdf": str(input_pdf.name),
            "model": model,
            "dpi": dpi,
            "pages": pages_raw,
            "ocr": ocr_enabled,
        }
        status_path = job_dir / "web_status.json"
        self._write_status(
            status_path,
            {**base_status, "status": "running", "started_at": datetime.now().isoformat(timespec="seconds")},
        )

        # Run the pipeline in a background thread so the HTTP response
        # returns immediately and the browser can show a live status page.
        def _bg():
            try:
                run_pipeline(
                    pdf=input_pdf,
                    out_dir=job_dir,
                    job_id=job_id,
                    pages=pages,
                    dpi=dpi,
                    model=model,
                    ocr=ocr_enabled,
                )
                self._write_status(
                    status_path,
                    {**base_status, "status": "ok", "finished_at": datetime.now().isoformat(timespec="seconds")},
                )
            except Exception as exc:
                self._write_status(
                    status_path,
                    {
                        **base_status,
                        "status": "failed",
                        "error": str(exc),
                        "traceback": traceback.format_exc(),
                        "finished_at": datetime.now().isoformat(timespec="seconds"),
                    },
                )

        t = threading.Thread(target=_bg, daemon=True, name=f"job-{job_id}")
        t.start()

        # Redirect immediately — the job page polls for completion.
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", f"/job?id={quote(job_id)}")
        self.end_headers()

    def _api_status(self, job_id: str) -> None:
        """Return job status as JSON for the polling client."""
        if not job_id:
            self._send_json({"error": "missing id"}, HTTPStatus.BAD_REQUEST)
            return
        job_dir = self.cfg.out_root / job_id
        status = self._read_status(job_dir / "web_status.json")
        # Only expose safe fields to the client
        payload = {
            "status":      status.get("status", "unknown"),
            "finished_at": status.get("finished_at", ""),
            "error":       status.get("error", ""),
        }
        self._send_json(payload)

    def _send_json(self, payload: dict, status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _render_home(self) -> None:
        jobs = sorted(
            [p for p in self.cfg.out_root.iterdir() if p.is_dir()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:30]

        job_items = []
        for d in jobs:
            status = self._read_status(d / "web_status.json")
            st = status.get("status", "unknown")
            jid = html.escape(d.name)
            # Strip WEB_ prefix + timestamp for cleaner display name
            display = jid
            if display.startswith("WEB_") and len(display) > 20:
                parts = display.split("_", 2)
                display = parts[2] if len(parts) == 3 else display
            status_class = "status-ok" if st == "ok" else ("status-running" if st == "running" else "status-fail")
            job_items.append(
                f"<a class='job-item' href='/job?id={quote(d.name)}'>"
                f"<span class='job-name' title='{jid}'>{html.escape(display)}</span>"
                f"<span class='job-badge {status_class}'>{html.escape(st)}</span>"
                f"</a>"
            )
        sidebar_jobs = "\n".join(job_items) if job_items else "<p class='empty-state'>No jobs yet</p>"

        body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>Cnstruct — Rebar Estimator</title>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    :root {{
      --bg: #f9f9f9;
      --card: #ffffff;
      --sidebar: #0a0a0a;
      --text: #0a0a0a;
      --text-dim: #737373;
      --text-muted: #a3a3a3;
      --border: #e5e5e5;
      --border-strong: #d4d4d4;
      --hover: #f5f5f5;
      --active: #efefef;
      --radius: 10px;
    }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif;
      background: var(--bg);
      color: var(--text);
      height: 100vh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
      font-size: 14px;
      line-height: 1.5;
    }}

    /* ── Top header ── */
    .top-bar {{
      background: var(--sidebar);
      padding: 0 24px;
      height: 52px;
      display: flex;
      align-items: center;
      gap: 12px;
      flex-shrink: 0;
      border-bottom: 1px solid #1a1a1a;
    }}
    .logo-mark {{
      width: 28px; height: 28px;
      background: #ffffff;
      border-radius: 6px;
      display: flex; align-items: center; justify-content: center;
      font-weight: 900; font-size: 11px;
      color: #0a0a0a;
      letter-spacing: -0.5px;
      flex-shrink: 0;
    }}
    .logo-text {{
      font-size: 15px; font-weight: 700;
      color: #ffffff; letter-spacing: -0.3px;
    }}
    .logo-sub {{
      font-size: 12px; color: #737373; margin-left: 4px;
    }}

    /* ── Body layout ── */
    .layout {{
      display: flex;
      flex: 1;
      overflow: hidden;
    }}

    /* ── Sidebar ── */
    .sidebar {{
      width: 260px;
      background: #111111;
      border-right: 1px solid #1f1f1f;
      display: flex;
      flex-direction: column;
      flex-shrink: 0;
      overflow: hidden;
    }}
    .sidebar-header {{
      padding: 16px 16px 10px;
      font-size: 10px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: #555;
    }}
    .sidebar-list {{
      overflow-y: auto;
      flex: 1;
      padding: 0 8px 12px;
    }}
    .job-item {{
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 7px 10px;
      border-radius: 7px;
      text-decoration: none;
      color: #c8c8c8;
      font-size: 12.5px;
      transition: background 0.1s;
    }}
    .job-item:hover {{ background: #1e1e1e; color: #fff; }}
    .job-name {{
      overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
      flex: 1; font-weight: 500;
    }}
    .job-badge {{
      font-size: 10px; font-weight: 600;
      padding: 1px 6px; border-radius: 3px;
      flex-shrink: 0; white-space: nowrap;
    }}
    .status-ok      {{ background: #1f2e1f; color: #6fcf6f; }}
    .status-running {{ background: #1e2330; color: #7aabf0; }}
    .status-fail    {{ background: #2e1f1f; color: #f07a7a; }}
    .empty-state {{ font-size: 12px; color: #444; padding: 12px 18px; }}
    ::-webkit-scrollbar {{ width: 4px; }}
    ::-webkit-scrollbar-track {{ background: transparent; }}
    ::-webkit-scrollbar-thumb {{ background: #333; border-radius: 2px; }}

    /* ── Main content ── */
    .main {{
      flex: 1;
      overflow-y: auto;
      padding: 36px;
      display: flex;
      justify-content: center;
      align-items: flex-start;
    }}
    .main-inner {{ width: 100%; max-width: 620px; }}
    .page-title {{
      font-size: 22px; font-weight: 700;
      letter-spacing: -0.5px;
      margin-bottom: 4px;
    }}
    .page-sub {{
      font-size: 13px; color: var(--text-dim);
      margin-bottom: 28px;
    }}

    /* ── Upload card ── */
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 28px;
    }}

    /* Drop zone */
    .drop-zone {{
      border: 1.5px dashed var(--border-strong);
      border-radius: 8px;
      padding: 36px 20px;
      text-align: center;
      cursor: pointer;
      transition: border-color 0.15s, background 0.15s;
      margin-bottom: 22px;
      background: var(--bg);
    }}
    .drop-zone:hover {{ border-color: #0a0a0a; background: #f0f0f0; }}
    .drop-zone.dragover {{ border-color: #0a0a0a; background: #ebebeb; }}
    .drop-icon {{ font-size: 28px; margin-bottom: 8px; opacity: 0.5; }}
    .drop-text {{ font-size: 13px; color: var(--text-dim); }}
    .drop-text strong {{ color: var(--text); font-weight: 600; }}
    .drop-file {{ font-size: 13px; font-weight: 600; color: var(--text); margin-top: 8px; display: none; }}
    input[type=file] {{ display: none; }}

    /* Fields */
    .fields-grid {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 12px; margin-bottom: 14px; }}
    .field-label {{
      font-size: 11px; font-weight: 700;
      text-transform: uppercase; letter-spacing: 0.05em;
      color: var(--text-dim); margin-bottom: 5px;
      display: block;
    }}
    input[type=text], input[type=number] {{
      width: 100%; padding: 8px 10px;
      border: 1px solid var(--border);
      border-radius: 7px;
      font-size: 13px; color: var(--text);
      background: #fff; outline: none;
      transition: border-color 0.15s;
    }}
    input[type=text]:focus, input[type=number]:focus {{ border-color: #0a0a0a; }}

    .check-row {{
      display: flex; align-items: center; gap: 8px;
      font-size: 13px; color: var(--text-dim);
      margin-bottom: 20px;
    }}
    .check-row input[type=checkbox] {{
      width: 15px; height: 15px; cursor: pointer; accent-color: #0a0a0a;
    }}
    .btn-run {{
      width: 100%; padding: 11px;
      background: #0a0a0a; color: #fff;
      border: none; border-radius: 8px;
      font-size: 14px; font-weight: 600;
      cursor: pointer; letter-spacing: -0.1px;
      transition: opacity 0.15s;
    }}
    .btn-run:hover {{ opacity: 0.82; }}
  </style>
</head>
<body>

<div class="top-bar">
  <div class="logo-mark">CN</div>
  <span class="logo-text">cnstruct</span>
  <span class="logo-sub">/ rebar estimator</span>
</div>

<div class="layout">

  <!-- Sidebar: recent jobs -->
  <div class="sidebar">
    <div class="sidebar-header">Recent Jobs</div>
    <div class="sidebar-list">
      {sidebar_jobs}
    </div>
  </div>

  <!-- Main: upload form -->
  <div class="main">
    <div class="main-inner">
      <div class="page-title">New Estimation</div>
      <div class="page-sub">Upload a structural drawing PDF to extract the rebar schedule.</div>

      <div class="card">
        <form id="upload-form" method="post" action="/run" enctype="multipart/form-data">

          <div class="drop-zone" id="drop-zone"
               onclick="document.getElementById('pdf-input').click()">
            <div class="drop-icon">&#128196;</div>
            <div class="drop-text"><strong>Click to upload</strong> or drag &amp; drop</div>
            <div class="drop-text" style="margin-top:2px;font-size:12px">PDF files only</div>
            <div class="drop-file" id="drop-file"></div>
          </div>
          <input type="file" id="pdf-input" name="pdf" accept=".pdf" required>

          <div class="fields-grid">
            <div>
              <span class="field-label">Model</span>
              <input type="text" name="model" value="{html.escape(self.cfg.model_default)}" />
            </div>
            <div>
              <span class="field-label">DPI</span>
              <input type="number" name="dpi" value="{self.cfg.dpi_default}" min="72" max="600" />
            </div>
            <div>
              <span class="field-label">Pages</span>
              <input type="text" name="pages" placeholder="e.g. 1, 3-5" />
            </div>
          </div>

          <div class="check-row">
            <input type="checkbox" name="ocr" value="1" id="ocr-check">
            <label for="ocr-check" style="cursor:pointer">Force OCR</label>
          </div>

          <button class="btn-run" type="submit">Run Estimation</button>
        </form>
      </div>

    </div>
  </div>

</div>

<script>
// Drop zone
const dz = document.getElementById('drop-zone');
const fi = document.getElementById('pdf-input');
const fn = document.getElementById('drop-file');
fi.addEventListener('change', () => {{
  if (fi.files[0]) {{
    fn.textContent = '&#128196; ' + fi.files[0].name;
    fn.style.display = 'block';
    dz.style.borderStyle = 'solid';
    dz.style.borderColor = '#0a0a0a';
  }}
}});
dz.addEventListener('dragover', e => {{ e.preventDefault(); dz.classList.add('dragover'); }});
dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
dz.addEventListener('drop', e => {{
  e.preventDefault();
  dz.classList.remove('dragover');
  const f = e.dataTransfer.files[0];
  if (f && f.name.endsWith('.pdf')) {{
    const dt = new DataTransfer();
    dt.items.add(f);
    fi.files = dt.files;
    fn.textContent = '&#128196; ' + f.name;
    fn.style.display = 'block';
    dz.style.borderStyle = 'solid';
    dz.style.borderColor = '#0a0a0a';
  }}
}});
</script>
</body>
</html>"""
        self._send_html(body)

    def _render_job(self, job_id: str) -> None:
        if not job_id:
            self._send_text(HTTPStatus.BAD_REQUEST, "Missing job id")
            return
        job_dir = self.cfg.out_root / job_id
        if not job_dir.exists():
            self._send_text(HTTPStatus.NOT_FOUND, "Job not found")
            return

        status = self._read_status(job_dir / "web_status.json")
        st = status.get("status", "unknown")
        status_txt = html.escape(st)
        error_txt = html.escape(status.get("error", ""))
        started  = html.escape(status.get("started_at", ""))
        finished = html.escape(status.get("finished_at", ""))
        model    = html.escape(status.get("model", ""))
        dpi      = html.escape(str(status.get("dpi", "")))
        pages    = html.escape(status.get("pages", "") or "All")

        # Display-friendly job name
        display_id = html.escape(job_id)
        display_name = display_id
        if display_name.startswith("WEB_") and len(display_name) > 20:
            parts = display_name.split("_", 2)
            display_name = parts[2] if len(parts) == 3 else display_name

        # File cards
        FILE_META = {
            "barlist_interactive.html": ("&#128196;", "Interactive Barlist", "Open the interactive viewer — click any bar mark to highlight it in the drawing."),
            "barlist.csv":              ("&#128202;", "Barlist CSV",          "Raw barlist data, importable into Excel or any spreadsheet tool."),
            "structures.csv":           ("&#128204;", "Structures CSV",       "Per-structure breakdown of extracted callouts."),
            "review_queue.csv":         ("&#9888;",   "Review Queue",         "Bars flagged for manual review."),
            "interactive_report.html":  ("&#128196;", "Full Report",          "Detailed extraction report with all structures."),
            "audit.json":               ("&#128196;", "Audit JSON",           "Raw LLM responses and pipeline debug data."),
        }
        file_cards = []
        for rel, (icon, label, desc) in FILE_META.items():
            p = job_dir / rel
            if p.exists():
                size_kb = p.stat().st_size // 1024
                file_cards.append(
                    f"<a class='file-card' href='/file?id={quote(job_id)}&path={quote(rel)}' target='_blank'>"
                    f"  <span class='file-icon'>{icon}</span>"
                    f"  <div class='file-info'>"
                    f"    <div class='file-name'>{html.escape(label)}</div>"
                    f"    <div class='file-desc'>{html.escape(desc)}</div>"
                    f"  </div>"
                    f"  <span class='file-size'>{size_kb} KB</span>"
                    f"  <span class='file-arrow'>&#8599;</span>"
                    f"</a>"
                )
        files_html = "\n".join(file_cards) if file_cards else "<p class='no-files'>No output files yet — job may still be running.</p>"

        status_badge_class = "badge-ok" if st == "ok" else ("badge-running" if st == "running" else "badge-fail")

        meta_items = []
        if model:   meta_items.append(f"<span>Model <strong>{model}</strong></span>")
        if dpi:     meta_items.append(f"<span>DPI <strong>{dpi}</strong></span>")
        if pages:   meta_items.append(f"<span>Pages <strong>{pages}</strong></span>")
        if started: meta_items.append(f"<span>Started <strong>{started}</strong></span>")
        if finished:meta_items.append(f"<span>Finished <strong>{finished}</strong></span>")
        meta_html = "  ".join(meta_items)

        error_block = f'<div class="error-block">&#9888; {error_txt}</div>' if error_txt else ""

        # Running card: shown only while job is in progress (JS hides it when done)
        is_running = (st == "running")
        running_section = ""
        if is_running:
            running_section = """
  <div class="running-card" id="running-card">
    <div class="spinner-ring"></div>
    <div class="running-text">
      <div class="running-title">Extracting rebar schedule&hellip;</div>
      <div class="running-sub" id="elapsed-label">Running &mdash; this usually takes 1&ndash;3 minutes</div>
    </div>
  </div>"""

        files_section = "" if is_running else f"""
  <div class="section-title">Output Files</div>
  {files_html}"""

        poll_script = ""
        if is_running:
            poll_script = f"""
<script>
(function() {{
  const JOB_ID = {json.dumps(job_id)};
  const startTs = Date.now();
  const elapsedEl = document.getElementById('elapsed-label');

  function fmt(ms) {{
    const s = Math.floor(ms / 1000);
    if (s < 60) return s + 's elapsed';
    return Math.floor(s / 60) + 'm ' + (s % 60) + 's elapsed';
  }}

  const ticker = setInterval(() => {{
    if (elapsedEl) elapsedEl.textContent = fmt(Date.now() - startTs);
  }}, 1000);

  function poll() {{
    fetch('/api/status?id=' + encodeURIComponent(JOB_ID))
      .then(r => r.json())
      .then(d => {{
        if (d.status === 'running') {{
          setTimeout(poll, 2000);
        }} else {{
          clearInterval(ticker);
          // Job finished — reload the page to show outputs
          window.location.reload();
        }}
      }})
      .catch(() => setTimeout(poll, 4000));
  }}

  setTimeout(poll, 2000);
}})();
</script>"""

        body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>{html.escape(display_name)} — Cnstruct</title>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    :root {{
      --bg: #f9f9f9; --card: #fff;
      --text: #0a0a0a; --text-dim: #737373; --text-muted: #a3a3a3;
      --border: #e5e5e5; --border-strong: #d4d4d4;
      --hover: #f5f5f5; --radius: 10px;
    }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif;
            background: var(--bg); color: var(--text); font-size: 14px; line-height: 1.5; }}
    .top-bar {{ background: #0a0a0a; padding: 0 24px; height: 52px; display: flex;
               align-items: center; gap: 12px; }}
    .logo-mark {{ width:28px;height:28px;background:#fff;border-radius:6px;
                  display:flex;align-items:center;justify-content:center;
                  font-weight:900;font-size:11px;color:#0a0a0a;letter-spacing:-0.5px; }}
    .logo-text {{ font-size:15px;font-weight:700;color:#fff;letter-spacing:-0.3px; }}
    .back-link {{ margin-left:auto;font-size:12px;color:#888;text-decoration:none; }}
    .back-link:hover {{ color:#fff; }}
    .wrap {{ max-width: 700px; margin: 36px auto; padding: 0 24px; }}
    .job-header {{ margin-bottom: 24px; }}
    .job-header h1 {{ font-size: 20px; font-weight: 700; letter-spacing: -0.4px; margin-bottom: 8px; }}
    .job-meta {{ font-size: 12px; color: var(--text-dim); display: flex; flex-wrap: wrap; gap: 14px; align-items: center; }}
    .job-meta strong {{ color: var(--text); font-weight: 600; }}
    .badge {{ display:inline-flex;align-items:center;gap:5px;
              font-size:11px;font-weight:700;padding:3px 9px;border-radius:4px; }}
    .badge-ok      {{ background:#f0fdf0;color:#166534;border:1px solid #bbf7d0; }}
    .badge-running {{ background:#f5f5f5;color:#404040;border:1px solid #d4d4d4; }}
    .badge-fail    {{ background:#fef2f2;color:#991b1b;border:1px solid #fecaca; }}
    .dot {{ width:6px;height:6px;border-radius:50%;background:currentColor;flex-shrink:0; }}
    .error-block {{ background:#fef2f2;border:1px solid #fecaca;border-radius:8px;
                   padding:12px 16px;font-size:13px;color:#7f1d1d;margin-bottom:20px; }}
    .section-title {{ font-size:11px;font-weight:700;text-transform:uppercase;
                     letter-spacing:0.06em;color:var(--text-dim);margin-bottom:12px; }}
    .file-card {{ display:flex;align-items:center;gap:14px;background:var(--card);
                 border:1px solid var(--border);border-radius:var(--radius);
                 padding:14px 16px;margin-bottom:8px;text-decoration:none;
                 color:var(--text);transition:border-color 0.15s,box-shadow 0.15s; }}
    .file-card:hover {{ border-color:var(--border-strong);box-shadow:0 1px 4px rgba(0,0,0,0.06); }}
    .file-icon {{ font-size:20px;flex-shrink:0; }}
    .file-info {{ flex:1;min-width:0; }}
    .file-name {{ font-size:13px;font-weight:600; }}
    .file-desc {{ font-size:12px;color:var(--text-dim);margin-top:1px;
                 white-space:nowrap;overflow:hidden;text-overflow:ellipsis; }}
    .file-size {{ font-size:11px;color:var(--text-muted);white-space:nowrap;flex-shrink:0; }}
    .file-arrow {{ font-size:16px;color:var(--text-muted);flex-shrink:0; }}
    .no-files {{ font-size:13px;color:var(--text-dim);padding:14px 0; }}

    /* Running state */
    .running-card {{
      background: var(--card); border: 1px solid var(--border);
      border-radius: var(--radius); padding: 28px 24px;
      display: flex; align-items: center; gap: 20px;
      margin-bottom: 24px;
    }}
    @keyframes spin {{ to {{ transform: rotate(360deg); }} }}
    .spinner-ring {{
      width: 36px; height: 36px; flex-shrink: 0;
      border: 3px solid var(--border);
      border-top-color: #0a0a0a;
      border-radius: 50%;
      animation: spin 0.8s linear infinite;
    }}
    .running-title {{ font-size: 15px; font-weight: 600; margin-bottom: 3px; }}
    .running-sub {{ font-size: 12px; color: var(--text-dim); font-variant-numeric: tabular-nums; }}
  </style>
</head>
<body>

<div class="top-bar">
  <div class="logo-mark">CN</div>
  <span class="logo-text">cnstruct</span>
  <a class="back-link" href="/">&#8592; All Jobs</a>
</div>

<div class="wrap">
  <div class="job-header">
    <h1>{html.escape(display_name)}</h1>
    <div class="job-meta">
      <span class="badge {status_badge_class}"><span class="dot"></span>{status_txt}</span>
      {meta_html}
    </div>
  </div>

  {error_block}
  {running_section}
  {files_section}
</div>

{poll_script}
</body>
</html>"""
        self._send_html(body)

    def _serve_file(self, job_id: str, rel_path: str) -> None:
        if not job_id or not rel_path:
            self._send_text(HTTPStatus.BAD_REQUEST, "Missing parameters")
            return
        job_dir = self.cfg.out_root / job_id
        target = (job_dir / unquote(rel_path)).resolve()
        # Path traversal guardrail: file must stay inside job directory.
        if not str(target).startswith(str(job_dir.resolve())):
            self._send_text(HTTPStatus.BAD_REQUEST, "Invalid path")
            return
        if not target.exists() or not target.is_file():
            self._send_text(HTTPStatus.NOT_FOUND, "File not found")
            return

        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_html(self, body: str) -> None:
        data = body.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_text(self, status: HTTPStatus, body: str) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    @staticmethod
    def _write_status(path: Path, payload: dict) -> None:
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @staticmethod
    def _read_status(path: Path) -> dict:
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}


def run_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    out_root: Path = Path("out/web_jobs"),
    model_default: str = "claude-sonnet-4-5-20250929",
    dpi_default: int = 300,
) -> None:
    load_dotenv()
    out_root.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((host, port), VistaWebHandler)
    server.config = ServerConfig(  # type: ignore[attr-defined]
        out_root=out_root,
        model_default=model_default,
        dpi_default=dpi_default,
    )
    print(f"Cnstruct web app running: http://{host}:{port}")
    print(f"Output root: {out_root}")
    server.serve_forever()


def main() -> None:
    ap = argparse.ArgumentParser(description="Run local Cnstruct web UI")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--out-root", default="out/web_jobs")
    ap.add_argument("--model", default="claude-sonnet-4-5-20250929")
    ap.add_argument("--dpi", type=int, default=300)
    args = ap.parse_args()
    run_server(
        host=args.host,
        port=args.port,
        out_root=Path(args.out_root),
        model_default=args.model,
        dpi_default=args.dpi,
    )


if __name__ == "__main__":
    main()
