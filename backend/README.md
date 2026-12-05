# Backend

FastAPI backend: API, RAG orchestration, retrieval, ingestion (crawlers, parsing, OCR,
legal-aware chunking, embeddings) and PostgreSQL/pgvector persistence. See the root
`README.md` for setup, configuration and architecture.

```
api/          routes (REST + SSE) and dependencies
auth/         passwords (scrypt), signed session tokens, user service, guards
config/       settings (all configuration, see .env.example) and the app version (root package.json, else APP_VERSION)
core/         app factory, service container, errors, error codes, user-facing messages, error mapping,
              request middleware, exception handlers
db/           ORM models, session, full-text search expression
embeddings/   providers: OpenRouter / OpenAI-compatible / fastembed / hashing
evaluation/   labelled dataset, metrics, runner
ingestion/    ETL: http client, validation, parsing/OCR, metadata, chunking, summaries, pipeline, jobs
llm/          LLM router over the providers added in Settings (streaming, retries, fallbacks, usage/cost)
logging/      structured logs (JSON in production), request id, redaction, throttling
migrations/   Alembic
rag/          prompts, citation validation, conversation memory, chat orchestration
retrieval/    query understanding, glossary, hybrid search, ranking, reranking, context, amended articles
scripts/      ingest, create_user, maintenance, smoke tests
security/     rate limiting
services/     conversations, resources, admin statistics
sources/      official source crawlers (BI JDIH, OJK, SIKePO, DJP) and registry
tests/        pytest suite
```

Run: `uvicorn backend.main:app --reload --port 8000` (from the repository root).

Log format and fields, redaction, the error envelope and its codes: `docs/operations/logging.md`.
Copy a user sees lives in `core/messages.py` and error codes in `core/error_codes.py`; an
exception becomes a response in one place, `core/error_mapping.py`, for JSON and the chat stream alike.
