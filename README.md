# RAG Finance — Indonesian Finance & Tax Regulatory Research

A retrieval-augmented research assistant for Indonesian **finance** (Bank Indonesia, OJK,
SIKePO) and **tax** (Direktorat Jenderal Pajak) regulations. Answers are grounded in
official documents only: every regulatory statement is cited to the document, article
(Pasal), page and official URL it came from, and the assistant says so explicitly when the
indexed sources do not contain enough evidence.

> Evidence → Retrieval → Traceability → Correctness → Explanation.
> The LLM is only the final explanation layer; the regulations are the source of truth.

---

## Contents

1. [Architecture](#architecture)
2. [Quick start](#quick-start)
3. [Configuration](#configuration)
4. [Database & vector index](#database--vector-index)
5. [Ingesting official sources](#ingesting-official-sources)
6. [The RAG pipeline](#the-rag-pipeline)
7. [Using the application](#using-the-application)
8. [Adding a source or a domain](#adding-a-source-or-a-domain)
9. [Tests](#tests)
10. [Evaluation](#evaluation)
11. [Deployment](#deployment)
12. [Security](#security)
13. [Troubleshooting](#troubleshooting)

---

## Architecture

A modular monolith: one FastAPI backend, one Next.js frontend, one PostgreSQL database
(with `pgvector` for vectors and built-in full-text search for keywords).

```
Frontend (Next.js)                chat · resources · search · admin · RAG debug
    │  REST + Server-Sent Events (cookie session)
API layer (FastAPI, backend/api)  auth · validation · rate limiting · error envelope
    │
Services (backend/services, backend/rag)
    │  RAG orchestration: memory → query understanding → retrieval → prompt → LLM → citation check
Retrieval (backend/retrieval)
    │  vector (HNSW) + keyword (FTS cascade) + identifier lookup → fusion → ranking → rerank → context
PostgreSQL + pgvector (backend/db)
       sources · documents · document_versions · document_chunks · chunk_embeddings
       document_relations · conversations · messages · retrieval_logs · ingestion_jobs/errors · users
```

Ingestion (ETL), fully separate from the UI:

```
Official source ─► crawler.discover (listing + pagination) ─► upsert documents (new/changed/unchanged)
   ─► crawler.enrich (detail metadata, succession links, official file URLs)
   ─► download ─► validate (magic bytes, size, zip-bomb) ─► hash (skip if unchanged)
   ─► parse (PDF text / OCR / DOCX / HTML / TXT) ─► metadata extraction (deterministic)
   ─► legal-aware chunking ─► summary ─► embed (reuse vectors by content hash) ─► index (one transaction)
   ─► reconcile relations & statuses
```

| Concern | Implementation |
|---|---|
| Backend | FastAPI, SQLAlchemy 2 (async, psycopg 3), Alembic, Pydantic settings |
| Frontend | Next.js 16 App Router, React 19, TypeScript, Tailwind CSS, TanStack Query |
| Database / vectors | PostgreSQL 17 + pgvector 0.8 (per-model partial HNSW indexes) |
| Keyword search | PostgreSQL full-text search (`indonesian` config) with a precision-first cascade |
| LLM | OpenRouter (default `deepseek/deepseek-v4-flash`, streaming, usage & cost) |
| Embeddings | Configurable: OpenRouter / any OpenAI-compatible API / local fastembed / offline hashing |
| Reranking | Configurable: none / LLM listwise / HTTP rerank API / local cross-encoder |
| OCR | Tesseract (`ind+eng`), only for pages without a text layer |
| Jobs | In-process background jobs with DB-persisted progress (resumable, one active job) |

### Knowledge sources

| Key | Source | Domain | What is collected |
|---|---|---|---|
| `bi_jdih` | [JDIH Bank Indonesia](https://jdih.bi.go.id/Web/DaftarPeraturan) | finance | PBI, PADG, SEBI, related laws — official status (Berlaku/Tidak Berlaku) and succession links (mengubah/mencabut/diubah/dicabut) |
| `ojk_regulasi` | [OJK Regulasi](https://ojk.go.id/id/regulasi/) | finance | POJK, SEOJK, PADK, Bapepam rules, laws — all pages via ASP.NET postbacks; attachments, FAQs and official abstracts |
| `sikepo` | [SIKePO OJK](https://sikepo.ojk.go.id/SIKEPO/) | finance | Codified applicable banking provisions per bank category (incl. BI rules still applicable to banks) |
| `djp_peraturan` | [DJP Peraturan](https://pajak.go.id/id/peraturan) | tax | UU, Perpu, PP, Perpres, PMK, KMK, PER/KEP Dirjen Pajak — status (Aktif/Dicabut) and tax categories (KUP, PPh, PPN, PBB, BPHTB, Bea Meterai) |
| `upload_finance` / `upload_tax` | Admin uploads | both | PDF, DOCX, TXT, MD, HTML |

Crawlers identify themselves honestly, respect `robots.txt`, rate-limit per host, only talk
to each source's official hosts (also after redirects) and verify TLS strictly
(`backend/certs/extra-intermediates.pem` supplies a public intermediate that `ojk.go.id`
fails to send).

---

## Quick start

Prerequisites: Docker, Python 3.10+, Node.js 20+ (22/24 tested). Optional: Tesseract with
Indonesian language data for scanned PDFs (`brew install tesseract tesseract-lang` or
`apt install tesseract-ocr tesseract-ocr-ind`).

```bash
# 1. Database
docker compose up -d db

# 2. Backend
cp .env.example .env                      # then edit (see Configuration)
python -m venv .venv && source .venv/bin/activate    # or: conda activate RAG-Finance
pip install -r backend/requirements-dev.txt
alembic -c backend/alembic.ini upgrade head
python -m backend.scripts.create_user --email you@example.com --role admin   # when AUTH_ENABLED=true
uvicorn backend.main:app --reload --port 8000

# 3. Frontend (new terminal)
cd frontend
cp .env.example .env.local                # NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
npm install
npm run dev                               # http://localhost:3000

# 4. Build the knowledge base (admin UI: Admin → "Initialize Vector DB", or CLI):
python -m backend.scripts.ingest initialize                 # full crawl of all sources (hours)
python -m backend.scripts.ingest initialize --limit 20      # quick trial: 20 docs per source
```

Minimum `.env` for local development **without any API key** (search works, answers need a key):

```bash
AUTH_ENABLED=false
EMBEDDING_PROVIDER=hashing
EMBEDDING_DIMENSION=384
```

With an OpenRouter key (full experience):

```bash
OPENROUTER_API_KEY=sk-or-...
EMBEDDING_PROVIDER=openrouter
EMBEDDING_MODEL=qwen/qwen3-embedding-0.6b
EMBEDDING_DIMENSION=1024
```

After switching embedding model, run **Admin → Update Vector DB** (or
`python -m backend.scripts.ingest reindex`): every stored chunk is embedded with the new
model; nothing is downloaded or re-parsed again.

---

## Configuration

All settings live in `backend/config/settings.py` and are read from environment variables /
`.env`. **`.env.example` documents every variable.** The most important groups:

| Group | Variables |
|---|---|
| Security | `SECRET_KEY` (required in production), `AUTH_ENABLED`, `BOOTSTRAP_ADMIN_EMAIL/PASSWORD`, `RATE_LIMIT_*` |
| Database | `DATABASE_URL`, `FTS_CONFIG` |
| LLM | `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `LLM_MODELS` (UI selector), `LLM_PRICING` |
| Embeddings | `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSION`, `EMBEDDING_BASE_URL`, `EMBEDDING_API_KEY`, `EMBEDDING_QUERY_PREFIX` |
| Reranking | `RERANKER_PROVIDER`, `RERANKER_MODEL`, `RERANKER_BASE_URL`, `RERANKER_TOP_N`, `RERANKER_WEIGHT` |
| Ranking | `RANKING_WEIGHT_{SEMANTIC,KEYWORD,AUTHORITY,STATUS,METADATA,RECENCY,TITLE}`, `RETRIEVAL_MIN_SIMILARITY`, `CONTEXT_MAX_TOKENS`, `CONTEXT_MAX_CHUNKS(_PER_DOCUMENT)` |
| Chunking | `CHUNK_TARGET_TOKENS`, `CHUNK_MAX_TOKENS`, `CHUNK_MIN_TOKENS`, `CHUNK_OVERLAP_TOKENS` |
| Ingestion | `SOURCES_ENABLED`, `INGESTION_CONCURRENCY`, `INGESTION_PARALLEL_SOURCES`, `INGESTION_MIN_FREE_DISK_MB`, `STORAGE_RETAIN_DOWNLOADS`, `CRAWLER_*`, `DJP_DOCUMENT_TYPE_IDS`, `OCR_*`, `SUMMARIZER_PROVIDER` |
| Memory | `MEMORY_RECENT_MESSAGES`, `MEMORY_SUMMARIZE_AFTER_MESSAGES`, `MEMORY_SUMMARY_MODE`, `QUERY_REWRITE_MODE` |

The application refuses to start with `APP_ENV=production` if authentication is disabled
or `SECRET_KEY` is missing/short. API keys never reach the frontend.

---

## Database & vector index

* `docker compose up -d db` starts `pgvector/pgvector:pg17` (port `5432`, user/password/db
  `ragfinance`, override with `POSTGRES_*`).
* Schema changes are Alembic migrations: `alembic -c backend/alembic.ini upgrade head`.
* **Documents vs versions vs regulation succession.** A `document` is the stable identity
  of a regulation record at one source. A new `document_version` is created only when the
  official file changes (combined SHA-256 of the files); chunks always belong to the
  latest version, older versions keep their hashes for audit. Amendments/revocations
  between regulations are `document_relations`; `status` (`active`/`inactive`/`revoked`/
  `unknown`) is only ever set from an explicit statement (the source's status field, or a
  full revocation clause in another regulation) — never from a publication date.
* **Vectors.** `chunk_embeddings(chunk_id, model_key, embedding)` stores one vector per
  chunk *per embedding model*. Each model gets a partial HNSW expression index
  (`embedding::vector(<dim>)`, or `halfvec` above 2,000 dimensions). Switching models needs
  no migration; old vectors keep serving until the new ones are complete, and identical
  chunk text is never embedded twice (reuse by content hash).
* **Keywords.** `document_chunks.search_vector` is a generated `tsvector` (heading weighted
  above body text) with a GIN index.

---

## Ingesting official sources

From the UI (**Admin → Vector DB**): *Initialize Vector DB* (first run, full crawl),
*Update Vector DB* (incremental), *Retry failed*, *Re-index* (after an embedding model
change). Progress, per-source stages, counters and errors (stage + reason + suggested
action) update live.

From the CLI (same engine; suitable for cron):

```bash
python -m backend.scripts.ingest initialize                  # full crawl
python -m backend.scripts.ingest update                      # new/changed documents only
python -m backend.scripts.ingest update --full-scan          # walk every listing page; flag removed documents
python -m backend.scripts.ingest update --sources djp_peraturan --limit 50
python -m backend.scripts.ingest retry_failed
python -m backend.scripts.ingest update --reprocess          # re-chunk after parser/chunker upgrades
python -m backend.scripts.maintenance recompute-identities   # re-derive regulation keys (no downloads)
python -m backend.scripts.maintenance reclassify-failures    # unpublished files -> "skipped"
```

Guarantees: **idempotent** (unchanged files are skipped by hash; unchanged listings by
listing hash), **incremental** (paginated listings stop after a few pages of known
documents), **resumable** (each document carries its own status; an interrupted job leaves
the rest `pending`), **fault tolerant** (one failure never stops the job; every failure is
recorded with its stage), **observable** (progress JSON on `ingestion_jobs`, errors in
`ingestion_errors`), **safe** (host allow-lists, size limits, low-disk guard).

Documents the official source lists but does not publish (HTTP 404, non-public pages, or
metadata-only pages) are marked **skipped** with their metadata kept. Scanned PDFs need
Tesseract; install it and click *Retry failed*.

### Legal-aware chunking

`backend/ingestion/chunking.py` segments along **BAB → Bagian → Paragraf → Pasal**
(Diktum for *Keputusan*, Roman sections for *Surat Edaran*), with separate zones for the
preamble (Menimbang/Mengingat), closing, **Penjelasan** (elucidation; "Cukup jelas." filler
removed) and **Lampiran**. Long articles split at ayat, then huruf/angka, then sentences;
only leftover long text uses token windows (with configurable overlap). Amendment and
omnibus regulations keep their host article, e.g. `Pasal 2 (mengubah UU 6 Tahun 1983) ›
Pasal 8`. Every chunk stores chapter/section/article/ayat/clause, page range and a
contextual heading that is embedded with the text. PDF artefacts (page numbers, running
headers, the catch-word at the bottom of each page, e-signature disclaimers) are removed.

---

## The RAG pipeline

```
question ─► conversation memory (summary + recent turns; follow-ups rewritten into standalone queries)
         ─► query understanding: domain, intent, current vs historical, regulation numbers,
            articles, institutions, tax types, glossary expansion (e.g. "pinjol" → LPBBTI)
         ─► hybrid retrieval (domain-filtered):
              · vector search (HNSW + iterative scan with metadata filters)
              · keyword search: all concepts → all-but-one → any distinctive term
              · identifier lookup for named regulations/articles
         ─► fusion (weighted RRF) + ranking features: authority, status (time-aware),
            metadata match, title match, recency, chunk type ─► optional reranker
         ─► context: dedupe (same text / same article at another source), per-document cap,
            token budget, grouped by document with status, dates and succession links
         ─► sufficiency gate ── no evidence ─► explicit "Saya belum menemukan dasar hukum yang cukup…"
                                                (no LLM call; closest sources shown)
         ─► prompt: rules + evidence as untrusted, delimited data ─► streamed answer
         ─► citation validation: invalid [n] removed; regulation/article numbers not present
            in the evidence flagged; missing citations flagged ─► persisted with a full trace
```

* **System prompt** (`backend/rag/prompts.py`): answer only from evidence; never invent
  regulations/articles/figures; cite with `[n]`; separate *what the provision states* /
  *interpretation* / *practical explanation* / *uncertainty*; describe a regulation as in
  force only when its status says so; warn about amendments; structured answers for
  compliance questions.
* **Prompt-injection defence**: retrieved and uploaded documents are wrapped in
  `<evidence>` with delimiter characters neutralised and are declared untrusted data whose
  instructions must never be followed.
* **Observability**: every request writes a `retrieval_logs` row (query, rewrite, analysis,
  candidates with vector/keyword ranks, features and scores, final context, model,
  latencies per stage, tokens, cost, citations, warnings). Admins inspect it in
  **Admin → Logs** (full debug trace) and can run retrieval alone in **Admin → Debug**.

---

## Using the application

* **Chat** — pick the knowledge domain (**Finance / Keuangan** or **Tax / Perpajakan**),
  ask in Indonesian or English. Answers stream with visible steps, inline citation chips
  and a Sources panel (document, Pasal, page, status, amendments, *Open official document*).
  Copy, regenerate, feedback, rename/delete conversations, suggested questions.
* **Resources** — every indexed document with filters (source, domain, type, status,
  processing status, year), metadata, relations, versions, chunk preview and errors.
* **Search** — hybrid search over the corpus without the LLM.
* **Admin** — vector DB controls and live job progress, source health, statistics
  (documents, chunks, vector index, queries, latency, tokens, cost, feedback), uploads,
  retrieval logs and the RAG debugger.

API documentation (development): `http://localhost:8000/docs`.

---

## Adding a source or a domain

**New source**

1. Create `backend/sources/<name>.py` with a `SourceCrawler` subclass:
   * `discover(known, full, limit)` → yields `DiscoveredDocument` from the official listing
     (handle pagination; stop early when `full=False` and pages are known/unchanged);
   * `enrich(snapshot)` → `EnrichedDocument(updates, relations, files)` with detail metadata,
     succession links and the official file URL(s).
2. Export a `DEFINITION = SourceDefinition(key, name, issuer, domain, source_type,
   authority_score, base_url, description, allowed_hosts, crawler_class)`.
3. Register it in `backend/sources/registry.py` and add the key to `SOURCES_ENABLED`.
4. Add parser tests with small HTML fixtures, then run *Update Vector DB*.

Everything else — versioning, chunking, embeddings, retrieval, citations, UI — works
unchanged. Candidate additional tax/legal sources: JDIH Kemenkeu, JDIH BPK, JDIH Nasional
(some block non-Indonesian IPs; `backend/mcp` contains an optional Mrscraper transport).

**New domain** (e.g. insurance, capital markets)

1. Add a `Domain` in `backend/domains.py` (label, description, suggested questions).
2. Assign sources to it (`SourceDefinition.domain`).
3. Optionally extend `backend/retrieval/glossary.py` with domain vocabulary/hints.

---

## Tests

```bash
# Backend (uses a separate database; never the one being ingested)
docker exec rag-finance-db-1 psql -U ragfinance -d ragfinance -c "CREATE DATABASE ragfinance_test"
DATABASE_URL=postgresql+psycopg://ragfinance:ragfinance@localhost:5432/ragfinance_test \
  alembic -c backend/alembic.ini upgrade head
python -m pytest backend/tests -q

# Frontend
cd frontend && npm run typecheck && npm run lint && npm test && npm run build
```

---

## Evaluation

`backend/evaluation/dataset.jsonl` holds labelled questions across categories (simple
lookup, article lookup, multi-document, comparison, current and historical regulation,
ambiguous, no-answer / fictitious regulation, wrong domain, finance, tax).

```bash
python -m backend.evaluation.run                         # retrieval metrics (free)
python -m backend.evaluation.run --mode full             # + answers, citation checks, cost
python -m backend.evaluation.run --mode full --judge-model deepseek/deepseek-v4-flash
```

Reported: hit@k, recall@k, MRR, article hit, evidence precision, source-authority share,
status correctness, sufficiency on answerable questions, no-answer accuracy, domain-hint
accuracy, latency p50/p95; in full mode also citation validity/correctness, unverified
references, required-term coverage, LLM-judged faithfulness/relevance, tokens and cost.
Reports are written to `backend/evaluation/reports/`. Use them to tune `RANKING_WEIGHT_*`,
chunk sizes and the reranker — a good-looking answer is not evidence of a good RAG system.

---

## Deployment

```bash
# Set SECRET_KEY, AUTH_ENABLED=true, OPENROUTER_API_KEY, BOOTSTRAP_ADMIN_* in .env, then:
docker compose --profile app up -d --build
```

* `backend/Dockerfile`: Python 3.12 slim + Tesseract (`ind`, `eng`); runs migrations, then
  uvicorn. Health: `GET /health`; readiness (DB): `GET /health/ready`.
* `frontend/Dockerfile`: Next.js standalone build (`NEXT_PUBLIC_API_BASE_URL` build arg).
* Put both behind HTTPS on the same registrable domain (e.g. `app.example.com` and
  `api.example.com`) so the session cookie (`HttpOnly`, `SameSite=Lax`, `Secure` in
  production) works; set `CORS_ORIGINS` to the frontend origin.
* Scheduled sync: run `python -m backend.scripts.ingest update` from cron (e.g. nightly)
  and `--full-scan` weekly to detect removed documents.
* The rate limiter is per process; with several replicas add limits at the proxy.

---

## Security

Cookie sessions signed with HMAC (`SECRET_KEY`), scrypt password hashes, admin-only
ingestion/upload/logs/debug, per-user conversations, rate limits on chat and login, upload
validation (extension allow-list, magic-byte sniffing, size limit, zip-bomb and executable
checks, content-addressed storage), SSRF protection for crawling (host allow-lists checked
on every redirect, private-address rejection), strict TLS, security headers, no secrets in
the frontend, prompt-injection defence for all document content, and a production start-up
check that refuses unsafe configuration.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| Chat shows "Missing OPENROUTER_API_KEY" | Set `OPENROUTER_API_KEY`; retrieval and search work without it. |
| Search errors about embeddings | `EMBEDDING_PROVIDER`/`DIMENSION` must match an indexed model; run *Update Vector DB* after changing them. |
| Admin shows "re-index required" | The configured embedding model differs from the indexed one — run *Re-index*. |
| Many "no text" failures | Scanned PDFs: install Tesseract with Indonesian data, then *Retry failed*. |
| `CERTIFICATE_VERIFY_FAILED` for a source | The server sends an incomplete chain; add the public intermediate to `backend/certs/extra-intermediates.pem`. |
| A job looks stuck | Jobs with a stale heartbeat are marked *interrupted* at start-up; run *Update Vector DB* to resume. |
| Port 8000/3000 already in use | Run uvicorn/Next on other ports and set `NEXT_PUBLIC_API_BASE_URL` / `CORS_ORIGINS` accordingly. |
