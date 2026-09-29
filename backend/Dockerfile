# Backend image: FastAPI + ingestion (with Tesseract OCR for scanned regulations).
# Build context is the repository root:  docker build -f backend/Dockerfile .
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HUB_DISABLE_SHARED_BLOBS=1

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
# Apply migrations, then serve.
CMD ["sh", "-c", "alembic -c backend/alembic.ini upgrade head && uvicorn backend.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]
