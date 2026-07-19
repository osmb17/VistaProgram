# CNSTRUCT PRO API — production container (Fly.io).
#
# Serves the FastAPI extraction backend (src/cnstruct_api.py, port 8081 locally
# / $PORT here) as a SINGLE-process web server. PDF-pipeline jobs run in-process
# in background threads (--redis-url local://inproc), so there is no separate
# Redis or worker to run. The barlist DB, job artifacts, and retrieval corpus
# live on a mounted volume at /data so corrections / feedback / bug-triage
# survive redeploys.
FROM python:3.12-slim

# System deps: tesseract (OCR on weak-text pages), OpenCV runtime libs
# (libGL + glib), OpenMP (numpy/opencv), and fonts for rendered text. PDF
# rendering is PyMuPDF (bundled wheels), so poppler is NOT needed.
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        libgl1 \
        libglib2.0-0 \
        libgomp1 \
        fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MPLBACKEND=Agg \
    PORT=8080

WORKDIR /app

# Dependencies first so this layer caches across code changes.
COPY requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Only what the API imports at runtime (see .dockerignore for exclusions).
COPY src/ src/
COPY vistadetail/ vistadetail/
COPY data/ data/

EXPOSE 8080

# Single process on purpose: the in-process job queue and the SQLite store are
# per-process state, so multiple workers would fragment them. Bind 0.0.0.0,
# read $PORT, keep the DB + artifacts on the /data volume. ANTHROPIC_API_KEY
# (Vision) is read lazily per job, so the app still boots + health-checks
# without it — but uploads fail until it is set as a Fly secret.
CMD ["sh", "-c", "python -m src.cli api --host 0.0.0.0 --port ${PORT} --redis-url local://inproc --db /data/cnstruct.db --out-root /data/jobs"]
