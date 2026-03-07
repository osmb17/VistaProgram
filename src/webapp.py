from __future__ import annotations

import argparse
import cgi
import html
import json
import mimetypes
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
        if not pdf_field or not getattr(pdf_field, "file", None):
            self._send_text(HTTPStatus.BAD_REQUEST, "Missing uploaded PDF")
            return

        model = (form.getvalue("model", self.cfg.model_default) or self.cfg.model_default).strip()
        pages_raw = (form.getvalue("pages", "") or "").strip()
        dpi_raw = (form.getvalue("dpi", str(self.cfg.dpi_default)) or str(self.cfg.dpi_default)).strip()
        ocr_enabled = bool(form.getvalue("ocr"))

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

        status_path = job_dir / "web_status.json"
        self._write_status(
            status_path,
            {
                "job_id": job_id,
                "status": "running",
                "input_pdf": str(input_pdf.name),
                "model": model,
                "dpi": dpi,
                "pages": pages_raw,
                "ocr": ocr_enabled,
                "started_at": datetime.now().isoformat(timespec="seconds"),
            },
        )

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
                {
                    "job_id": job_id,
                    "status": "ok",
                    "input_pdf": str(input_pdf.name),
                    "model": model,
                    "dpi": dpi,
                    "pages": pages_raw,
                    "ocr": ocr_enabled,
                    "finished_at": datetime.now().isoformat(timespec="seconds"),
                },
            )
        except Exception as e:
            self._write_status(
                status_path,
                {
                    "job_id": job_id,
                    "status": "failed",
                    "error": str(e),
                    "input_pdf": str(input_pdf.name),
                    "model": model,
                    "dpi": dpi,
                    "pages": pages_raw,
                    "ocr": ocr_enabled,
                    "finished_at": datetime.now().isoformat(timespec="seconds"),
                },
            )

        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", f"/job?id={quote(job_id)}")
        self.end_headers()

    def _render_home(self) -> None:
        jobs = sorted(
            [p for p in self.cfg.out_root.iterdir() if p.is_dir()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:20]

        job_rows = []
        for d in jobs:
            status = self._read_status(d / "web_status.json")
            st = html.escape(status.get("status", "unknown"))
            jid = html.escape(d.name)
            job_rows.append(
                f"<tr><td><a href='/job?id={quote(d.name)}'>{jid}</a></td><td>{st}</td></tr>"
            )
        job_table = "\n".join(job_rows) if job_rows else "<tr><td colspan='2'>No jobs yet</td></tr>"

        body = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>Cnstruct Rebar Local</title>
  <style>
    :root {{ --bg:#f7f7f5; --card:#ffffff; --text:#1f2937; --muted:#6b7280; --line:#e5e7eb; --accent:#0f766e; }}
    body {{ margin:0; background:var(--bg); color:var(--text); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
    .wrap {{ max-width: 960px; margin: 24px auto; padding: 0 16px; }}
    .card {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:16px; margin-bottom:16px; }}
    h1 {{ margin:0 0 12px; font-size:24px; }}
    label {{ display:block; font-size:14px; margin:10px 0 6px; color:var(--muted); }}
    input[type=text], input[type=number], input[type=file] {{ width:100%; box-sizing:border-box; padding:10px; border:1px solid var(--line); border-radius:8px; }}
    .row {{ display:grid; grid-template-columns: 1fr 1fr 1fr; gap:12px; }}
    .btn {{ margin-top:14px; background:var(--accent); color:white; border:none; border-radius:8px; padding:10px 14px; cursor:pointer; }}
    table {{ width:100%; border-collapse: collapse; }}
    th, td {{ border-top:1px solid var(--line); padding:8px; text-align:left; font-size:14px; }}
    th {{ color:var(--muted); font-weight:600; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="card">
      <h1>Cnstruct Rebar Local Runner</h1>
      <form method="post" action="/run" enctype="multipart/form-data">
        <label>PDF</label>
        <input type="file" name="pdf" accept=".pdf" required />
        <div class="row">
          <div>
            <label>Model</label>
            <input type="text" name="model" value="{html.escape(self.cfg.model_default)}" />
          </div>
          <div>
            <label>DPI</label>
            <input type="number" name="dpi" value="{self.cfg.dpi_default}" />
          </div>
          <div>
            <label>Pages (optional)</label>
            <input type="text" name="pages" placeholder="1,3,5-7" />
          </div>
        </div>
        <label><input type="checkbox" name="ocr" value="1" /> Force OCR</label>
        <button class="btn" type="submit">Run</button>
      </form>
    </div>

    <div class="card">
      <h1>Recent Jobs</h1>
      <table>
        <thead><tr><th>Job</th><th>Status</th></tr></thead>
        <tbody>{job_table}</tbody>
      </table>
    </div>
  </div>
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
        status_txt = html.escape(status.get("status", "unknown"))
        error_txt = html.escape(status.get("error", ""))

        links = []
        for rel in ["barlist.csv", "structures.csv", "review_queue.csv", "interactive_report.html", "audit.json"]:
            p = job_dir / rel
            if p.exists():
                links.append(f"<li><a href='/file?id={quote(job_id)}&path={quote(rel)}'>{html.escape(rel)}</a></li>")
        links_html = "\n".join(links) if links else "<li>No output files yet.</li>"

        body = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>{html.escape(job_id)}</title>
  <style>
    body {{ margin:0; background:#f7f7f5; color:#1f2937; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
    .wrap {{ max-width: 900px; margin: 24px auto; padding: 0 16px; }}
    .card {{ background:white; border:1px solid #e5e7eb; border-radius:12px; padding:16px; }}
    a {{ color:#0f766e; text-decoration:none; }}
    .muted {{ color:#6b7280; font-size:14px; }}
    code {{ background:#f3f4f6; padding:2px 6px; border-radius:6px; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="card">
      <p><a href="/">Back</a></p>
      <h2 style="margin-top:0">{html.escape(job_id)}</h2>
      <p>Status: <code>{status_txt}</code></p>
      <p class="muted">{error_txt}</p>
      <h3>Outputs</h3>
      <ul>{links_html}</ul>
    </div>
  </div>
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
