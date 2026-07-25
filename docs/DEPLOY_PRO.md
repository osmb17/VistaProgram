# Deploying the CNSTRUCT PRO API (Fly.io)

The PRO extraction backend (`src/cnstruct_api.py`) is what the desktop/web PRO
mode calls via `VITE_PRO_API_BASE`. It is a **separate** service from the classic
`cnstruct-api`. Artifacts: [`Dockerfile`](../Dockerfile), [`fly.toml`](../fly.toml).

It is a single container: PDF-pipeline jobs run in-process (threads), so there is
**no separate Redis or worker**. State (barlist DB, job artifacts, retrieval
corpus) lives on a Fly **volume** at `/data` so the weekly-review corrections,
job sentiment, and bug triage survive redeploys.

## ⚠️ Auth decision — read before exposing publicly

This backend has **no user auth**. Hosted open, anyone can hit
`/api/v1/jobs/upload` (burns Anthropic credits) and read `/api/v1/feedback/*`,
`/api/v1/bugs`, and job data (customer corrections). CORS restricts *browsers* to
the app origin but is **not** a security boundary (non-browser clients ignore it).

Before real traffic, do one of:

- **Shared key (fast):** `fly secrets set CNSTRUCT_API_KEY=<random>` — the backend
  then requires the key on every `/api/v1/*` route (except `/health`), as an
  `X-API-Key` header or an `?api_key=` query param (the param exists because
  `<a href>` artifact downloads and `<img src>` page renders can't send headers).
  The client side is already wired: set `VITE_PRO_API_KEY` in the frontend env
  (Vercel / `.env.production`) and `proApi.ts` attaches it everywhere
  (a client-bundled key is not truly secret, but stops trivial abuse).
- **Real auth (durable):** put it behind Clerk like the classic backend. Larger
  change; recommended before onboarding customers.

## One-time setup

```sh
# from the VistaProgram repo root
fly apps create cnstruct-pro-api                     # or your chosen name (match fly.toml `app`)
fly volumes create cnstruct_pro_data --region sjc --size 3   # persists /data
fly secrets set ANTHROPIC_API_KEY=sk-ant-...         # REQUIRED — uploads fail without it
fly secrets set CNSTRUCT_API_KEY=$(openssl rand -hex 24)     # recommended — see auth note
```

## Deploy

```sh
fly deploy                                           # builds Dockerfile, releases
fly logs                                             # watch boot
curl https://cnstruct-pro-api.fly.dev/api/v1/health  # {"ok":true,...}
```

Auto-deploy from `main` is optional — mirror `.github/workflows/fly-deploy.yml`
from the RebarGenerator repo (needs a `FLY_API_TOKEN` GitHub secret).

## Point the app at it

Set `VITE_PRO_API_BASE=https://cnstruct-pro-api.fly.dev` in the desktop build
(`desktop/.env.production`, already wired on the hosting branch) and in the
Vercel project env for the web app. Confirm `CNSTRUCT_ALLOWED_ORIGINS` in
`fly.toml` matches the real webview origin (`fly.toml` seeds `app.cnstruct.io`
plus `tauri://localhost`).

## Notes

- **Single machine only.** SQLite + the in-process queue are per-machine; do not
  scale past one machine on one volume. For multi-machine scale, move to Postgres
  + Redis/RQ first.
- DB schema **auto-migrates on boot** (`note` column, `job_feedback`,
  `bug_reports` are `ADD COLUMN` / `CREATE TABLE IF NOT EXISTS`), so redeploys
  upgrade an existing volume with no manual step.
- Bump `[[vm]] memory` if large PDFs OOM (2 GB default).
