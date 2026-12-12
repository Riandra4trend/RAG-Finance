# Backend image: FastAPI + ingestion (with Tesseract OCR for scanned regulations).
# Build context is the repository root:  docker build -f backend/Dockerfile .
FROM python:3.13-slim AS base

# The image has no root package.json: pass its version, e.g.
#   docker build -f backend/Dockerfile --build-arg APP_VERSION="$(node -p "require('./package.json').version")" .
# so /health and every log line name the build (Settings.app_version falls back to APP_VERSION).
ARG APP_VERSION=dev

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HUB_DISABLE_SHARED_BLOBS=1 \
    APP_VERSION=${APP_VERSION}

RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-ind tesseract-ocr-eng ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# requirements-local-ml.txt: local embeddings (fastembed / ONNX Runtime, CPU). Models are
# downloaded at run time into EMBEDDING_CACHE_DIR (/app/data/models in docker-compose.yml).
COPY backend/requirements.txt backend/requirements-local-ml.txt backend/
RUN pip install -r backend/requirements.txt -r backend/requirements-local-ml.txt

COPY backend backend
RUN useradd --create-home --uid 10001 app && mkdir -p /app/data/files /app/data/models && chown -R app:app /app
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"
# Apply migrations, then serve. Both write JSON lines to stdout with APP_ENV=production (migrations/env.py,
# backend/logging/uvicorn.json); the app logs its own request_completed line, so uvicorn's access log is off.
# Behind a reverse proxy or a Cloudflare Tunnel, set FORWARDED_ALLOW_IPS to the proxy's address.
CMD ["sh", "-c", "alembic -c backend/alembic.ini upgrade head && exec uvicorn backend.main:app --host 0.0.0.0 --port 8000 --proxy-headers --no-access-log --log-config backend/logging/uvicorn.json"]
