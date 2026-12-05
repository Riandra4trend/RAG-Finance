# RAG Finance: Indonesian Finance & Tax Regulatory Research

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
14. [Contributing](#contributing)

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
| LLM | Router over the providers with an API key: OpenAI, Anthropic, Google Gemini, DeepSeek, Qwen, OpenRouter, Mistral, xAI, Groq or any OpenAI-compatible API (keys added in **Settings** only); streaming, key rotation and model fallback, usage & cost |
| Embeddings | Configurable: OpenRouter / any OpenAI-compatible API / Gemini / local fastembed / offline hashing |
| Reranking | Configurable: none / LLM listwise / HTTP rerank API / local cross-encoder |
| OCR | Tesseract (`ind+eng`), only for pages without a text layer |
| Jobs | In-process background jobs with DB-persisted progress (resumable, one active job) |

### Knowledge sources

| Key | Source | Domain | What is collected |
|---|---|---|---|
| `bi_jdih` | [JDIH Bank Indonesia](https://jdih.bi.go.id/Web/DaftarPeraturan) | finance | PBI, PADG, SEBI and related laws, with the official status (Berlaku/Tidak Berlaku) and succession links (mengubah/mencabut/diubah/dicabut) |
| `ojk_regulasi` | [OJK Regulasi](https://ojk.go.id/id/regulasi/) | finance | POJK, SEOJK, PADK, Bapepam rules and laws from every listing page (ASP.NET postbacks), with attachments, FAQs and official abstracts |
| `sikepo` | [SIKePO OJK](https://sikepo.ojk.go.id/SIKEPO/) | finance | Codified applicable banking provisions per bank category (incl. BI rules still applicable to banks) |
| `djp_peraturan` | [DJP Peraturan](https://pajak.go.id/id/peraturan) | tax | UU, Perpu, PP, Perpres, PMK, KMK and PER/KEP Dirjen Pajak, with the status (Aktif/Dicabut) and tax categories (KUP, PPh, PPN, PBB, BPHTB, Bea Meterai) |
| `jdih_kemenkeu` | [JDIH Kementerian Keuangan](https://jdih.kemenkeu.go.id/search) | tax | The tax part of the Ministry of Finance catalogue: UU, Perpu, PP, Perpres, PMK, KMK and DJP rules whose title, themes or field labels name a tax, with the status (Berlaku/Dicabut), succession history (mencabut/mengubah/dicabut dengan) and the official full-text PDFs, plus rules numbered by DJP's unit (PMK.03, KMK.04 until 2000, KMK.03 from 2001). It overlaps `djp_peraturan`: rules both catalogues list are processed and embedded once per source (retrieval keeps one copy per article), and it adds the files DJP lists without text (e.g. PMK 81/2024, which revoked KMK 282/KMK.04/1997 on the share-sale tax). Enabled by default; remove it from `SOURCES_ENABLED` to skip the duplicate work |
| `upload_finance` / `upload_tax` | Admin uploads | both | PDF, DOCX, TXT, MD, HTML |

Crawlers identify themselves honestly, respect `robots.txt`, rate-limit per host, only talk
to each source's official hosts (also after redirects) and verify TLS strictly
(`backend/certs/extra-intermediates.pem` supplies a public intermediate that `ojk.go.id`
fails to send).

---

## Quick start

Prerequisites: Docker, Python 3.10+, Node.js 22.12+ (22 and 24 tested; Vitest 5 needs
22.12 or later) and GNU make. Optional: Tesseract with Indonesian language data for scanned
PDFs (`brew install tesseract tesseract-lang` or `apt install tesseract-ocr tesseract-ocr-ind`).
Every command runs from the repository root; `make help` lists the targets, and each one is a
single command that also works without make.

```bash
# 1. Database
make db                                   # docker compose up -d db

# 2. Backend
cp .env.example .env                      # then edit (see Configuration)
python -m venv .venv && source .venv/bin/activate    # or: conda activate RAG-Finance
make install                              # backend dev dependencies and npm --prefix frontend ci
make db-migrate                           # python -m alembic -c backend/alembic.ini upgrade head
make admin EMAIL=you@example.com          # first admin, when AUTH_ENABLED=true (asks for a password)
make api                                  # python -m uvicorn backend.main:app --reload --port 8000

# 3. Frontend (new terminal)
cp frontend/.env.example frontend/.env.local   # NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
make web                                  # http://localhost:3010 (the Docker frontend uses :3000)

# 4. Build the knowledge base (admin UI: Admin → "Initialize Vector DB", or CLI):
python -m backend.scripts.ingest initialize                 # full crawl of all sources (hours)
python -m backend.scripts.ingest initialize --limit 20      # quick trial: 20 docs per source
```

Chat API keys are **not** read from `.env`: after starting the app, add them in
**Settings → LLM providers & API keys** (see [Using the application](#using-the-application)). Without one, search
works but answers do not.

Minimum `.env` for local development (no API key at all):

```bash
AUTH_ENABLED=false
EMBEDDING_PROVIDER=hashing
EMBEDDING_DIMENSION=384
```

With OpenRouter embeddings (the key here is used for embeddings only):

```bash
OPENROUTER_API_KEY=sk-or-...
EMBEDDING_PROVIDER=openrouter
EMBEDDING_MODEL=qwen/qwen3-embedding-0.6b
EMBEDDING_DIMENSION=1024
```

Or with Gemini embeddings (again for embeddings only):

```bash
GEMINI_API_KEY=...                        # https://aistudio.google.com/apikey
EMBEDDING_PROVIDER=gemini
EMBEDDING_MODEL=gemini-embedding-2
EMBEDDING_DIMENSION=768
EMBEDDING_BATCH_SIZE=100
```

Gemini's free tier has per-minute and per-day quotas, and every *text* in a batch counts
as one request (about 1,000 texts a day, roughly 10 documents); see
[Embedding quota](#embedding-quota-gemini-free-tier) for the pacing settings and the
tax-first recipe. A full crawl on the free tier takes months, so enable billing on the key's
project for it.

Or embed **locally, free and without any quota** (fastembed / ONNX Runtime on the CPU,
included in the Docker image; the model, about 135 MB, is downloaded once into the
`backend_data` volume) - no API key in `.env` at all:

```bash
EMBEDDING_PROVIDER=fastembed
EMBEDDING_MODEL=Xenova/multilingual-e5-small   # int8 ONNX export; "query: "/"passage: " added automatically
EMBEDDING_DIMENSION=384
EMBEDDING_BATCH_SIZE=16
EMBEDDING_THREADS=8                            # physical CPU cores
RETRIEVAL_MIN_SIMILARITY=0.834                 # e5 similarities are compressed (0.77-0.91)
CHUNK_MAX_TOKENS=400                           # e5 reads at most 512 model tokens
```

The similarity floor sits in a narrow measured gap: relevant questions scored 0.835-0.909
(top chunk), off-topic ones 0.77-0.832; re-check it with `backend/evaluation` after indexing.
e5 models read at most 512 model tokens and fastembed silently cuts the rest, which is about
410 `CHUNK_*` tokens on this corpus (with the default 700, 2% of the chunks lost their end,
e.g. the last paragraphs of a long Pasal); a new chunk size applies to documents processed
after the change (`python -m backend.scripts.ingest update --reprocess`).

Measured on an 8-core laptop CPU (Ryzen 9 4900H, Docker) with 693 real chunks and 25
labelled questions: multilingual-e5-small int8 embeds about 9 chunks/s (hit@5 0.96,
MRR 0.84; a query takes about 5 ms), multilingual-e5-large about 0.9 chunks/s (too slow
for a full crawl), and minishlab/potion-multilingual-128M about 1,400 chunks/s but with
clearly weaker retrieval (hit@5 0.80, MRR 0.59). At about 9 chunks/s a full crawl takes
many hours, so the tax sources (processed UU → PP → PMK) are best loaded first. Inference is
serialised per process and a chat query is served before waiting document batches.

After switching embedding model, run **Admin → Update Vector DB** (or
`python -m backend.scripts.ingest reindex`): every stored chunk is embedded with the new
model; nothing is downloaded or re-parsed again. With fastembed the document prefix is part
of the model key (`fastembed:<model>:<dim>:p<hash>`), so changing it counts as a new model: an
index built without prefixes (before e5 prefixes were the default) keeps its key
`fastembed:<model>:<dim>` and is re-embedded instead of being mixed with prefixed vectors
(or keep using it unchanged with an empty `EMBEDDING_DOCUMENT_PREFIX=`).

---

## Configuration

All settings live in `backend/config/settings.py` and are read from environment variables /
`.env`. **`.env.example` documents every variable.** The most important groups:

| Group | Variables |
|---|---|
| Application | `APP_ENV` (`development`, `test` or `production`), `APP_VERSION` (only where the root `package.json` is not next to the code, such as the Docker image), `CORS_ORIGINS` |
| Observability | `LOG_LEVEL` (unset: `INFO` in production, `DEBUG` elsewhere), `LOG_RETRIEVAL_CONTEXT`; see [docs/operations/logging.md](docs/operations/logging.md) |
| Security | `SECRET_KEY` (required in production), `AUTH_ENABLED`, `BOOTSTRAP_ADMIN_EMAIL/PASSWORD`, `RATE_LIMIT_*` |
| Database | `DATABASE_URL`, `FTS_CONFIG` |
| LLM | API keys, chat models, default and fallback models: **Settings** only. `.env`: `GEMINI_REASONING_EFFORT`, `GEMINI_THINKING_TOKENS`, `LLM_FIRST_TOKEN_TIMEOUT_SECONDS`, `LLM_TEMPERATURE`, `LLM_MAX_OUTPUT_TOKENS`, `LLM_PRICING` |
| Embeddings | `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSION`, `EMBEDDING_BASE_URL`, `EMBEDDING_API_KEY`, `EMBEDDING_QUERY_PREFIX` |
| Reranking | `RERANKER_PROVIDER`, `RERANKER_MODEL`, `RERANKER_BASE_URL`, `RERANKER_TOP_N`, `RERANKER_WEIGHT` |
| Ranking | `RANKING_WEIGHT_{SEMANTIC,KEYWORD,AUTHORITY,STATUS,METADATA,RECENCY,TITLE,OFF_TOPIC}`, `RETRIEVAL_MIN_SIMILARITY`, `CONTEXT_MAX_TOKENS`, `CONTEXT_MAX_CHUNKS(_PER_DOCUMENT)`, `CONTEXT_MAX_AMENDMENT_CHUNKS` (latest amended wording of articles added to the evidence; 0 = off) |
| Chunking | `CHUNK_TARGET_TOKENS`, `CHUNK_MAX_TOKENS`, `CHUNK_MIN_TOKENS`, `CHUNK_OVERLAP_TOKENS` |
| Ingestion | `SOURCES_ENABLED`, `INGESTION_CONCURRENCY`, `INGESTION_PARALLEL_SOURCES`, `INGESTION_MIN_FREE_DISK_MB`, `STORAGE_RETAIN_DOWNLOADS`, `CRAWLER_*`, `DJP_DOCUMENT_TYPE_IDS`, `OCR_*`, `SUMMARIZER_PROVIDER` |
| Memory | `MEMORY_RECENT_MESSAGES`, `MEMORY_SUMMARIZE_AFTER_MESSAGES`, `MEMORY_SUMMARY_MODE`, `QUERY_REWRITE_MODE` |
| Answer policy | `GENERAL_KNOWLEDGE_FALLBACK` (false: explicit no-answer; true: labelled, uncited general-knowledge answer when the indexed sources do not answer) |

The application refuses to start with `APP_ENV=production` if authentication is disabled,
`SECRET_KEY` is missing or short, or `DEBUG` is true. API keys never reach the frontend.

---

## Database & vector index

* `docker compose up -d db` starts `pgvector/pgvector:pg17` (port `5432`, user/password/db
  `ragfinance`, override with `POSTGRES_*`)
* Schema changes are Alembic migrations: `alembic -c backend/alembic.ini upgrade head`
* **Documents vs versions vs regulation succession.** A `document` is the stable identity
  of a regulation record at one source. A new `document_version` is created only when the
  official file changes (combined SHA-256 of the files); chunks always belong to the
  latest version, older versions keep their hashes for audit. Amendments/revocations
  between regulations are `document_relations`; `status` (`active`/`inactive`/`revoked`/
  `unknown`) is only ever set from an explicit statement (the source's status field, or a
  full revocation clause in another regulation), never from a publication date
* **Vectors.** `chunk_embeddings(chunk_id, model_key, embedding)` stores one vector per
  chunk *per embedding model*. Each model gets a partial HNSW expression index
  (`embedding::vector(<dim>)`, or `halfvec` above 2,000 dimensions). Switching models needs
  no migration; old vectors keep serving until the new ones are complete, and identical
  chunk text is never embedded twice (reuse by content hash). `embedding_cache` keeps the
  vectors of a document that is not indexed yet (saved per embedding request, removed once
  the document's chunks are written), so a quota stop never wastes quota already spent
* **Keywords.** `document_chunks.search_vector` is a generated `tsvector` (heading weighted
  above body text) with a GIN index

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

Documents are processed by legal hierarchy (UU/Perpu, then PP, Perpres, PMK/POJK/PBI,
PER-DJP/PADG/PADK, circulars, decrees), in force before revoked and newest first within a
type, so the core laws are indexed first. *Retry failed* handles tax sources first.

### Embedding quota (Gemini free tier)

Gemini counts every **text** inside a batch request as one request (metric
`embed_content_free_tier_requests`). Google shows a project's limits only in
[AI Studio → Rate limits](https://ai.dev/rate-limit); community-reported free-tier values
for embeddings are about **100 texts/minute, 30,000 tokens/minute and 1,000 texts/day**,
and the daily quota resets at **midnight Pacific** (07:00/08:00 UTC). In practice that is
roughly **10 documents a day**: the 80-document trial crawl needs about 7,934 texts (about
2.3M estimated tokens), roughly 8 days of free quota, and a full crawl months. For a full
crawl enable billing (Gemini Embedding 2: $0.20 per 1M input tokens, $0.10 with the Batch
API; the trial is about $0.46).

How the backend copes:

- **One limiter per process** paces all workers by texts and estimated tokens per sliding
  minute (`EMBEDDING_REQUESTS_PER_MINUTE`, `EMBEDDING_TOKENS_PER_MINUTE`; 0 = unlimited)
  and splits requests that would not fit a minute. Free tier: `90` / `25000`, with
  `INGESTION_CONCURRENCY=2`, `INGESTION_PARALLEL_SOURCES=false` and `djp_peraturan` listed
  first in `SOURCES_ENABLED`
- **HTTP 429** pauses every worker for Google's `retryDelay` (with jitter) and is retried
  for up to `EMBEDDING_RATE_LIMIT_MAX_WAIT_SECONDS` (15 minutes)
- **Daily quota exhausted**: the job stops with *completed with errors* ("Embedding quota
  exhausted (resets …)"); the documents it did not finish stay **pending**, so the next
  *Update Vector DB* continues them. Uploads (and documents a *Retry failed* job did not
  reach) are marked or stay **failed** instead, and *Retry failed* resumes them after the
  reset; the job message names the action to run. `EMBEDDING_DAILY_QUOTA_ACTION=wait` (or the CLI flag
  `--wait-for-quota`) sleeps until the reset instead; the job keeps its heartbeat alive
- **Nothing paid for is lost**: vectors are saved after every successful request
  (`embedding_cache`) and reused when the document is processed again; files kept by
  `STORAGE_RETAIN_DOWNLOADS` are read back instead of downloaded again
- The **full provider error** (quota id, metric, limit, retry delay) is stored in
  `ingestion_errors.details`, so per-minute and per-day limits can be told apart
- **Chat** never waits more than `EMBEDDING_QUERY_MAX_WAIT_SECONDS` (10 s) for the quota: it
  answers from keyword, identifier and article search instead

Tax first on a free key (documents already `failed` need *Retry failed*; *Update* only
picks up `pending` ones):

```bash
python -m backend.scripts.ingest retry_failed
python -m backend.scripts.ingest initialize --sources djp_peraturan --wait-for-quota
python -m backend.scripts.ingest initialize --wait-for-quota
```

The limiter is per process: the API container (chat, UI-started jobs) and a CLI run each
have their own, so run one ingestion at a time and keep headroom below the real limit. A
1-text check such as a single chat question does not prove that batch quota is available.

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
            (+ concepts a calculation needs: PPh 21 on a salary → the Pasal 17 tariff layers)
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
                                   with GENERAL_KNOWLEDGE_FALLBACK=true instead: a separate
                                   general-knowledge prompt answers, labelled "Jawaban umum"
                                   (not verified), without citations, closest sources shown
         ─► amended articles: an article the evidence holds or cites ("tarif Pasal 17 UU PPh")
            that a later indexed regulation restates (UU HPP "Pasal 3 › Pasal 17") brings in
            the latest amended wording found (≤ CONTEXT_MAX_AMENDMENT_CHUNKS, one indexed
            query; lowest-ranked evidence displaced only above CONTEXT_MAX_TOKENS), linked both ways
         ─► prompt: rules + evidence as untrusted, delimited data ─► streamed answer
            (an answer that only says the evidence does not answer, without a citation,
            is a no-answer too - and gets the general answer when the fallback is on)
         ─► citation validation: invalid [n] removed; regulation/article numbers not present
            in the evidence flagged; missing citations flagged ─► persisted with a full trace
```

* **System prompt** (`backend/rag/prompts.py`): answer only from evidence; never invent
  regulations/articles/figures; cite with `[n]`; apply cited rates and formulas to the
  user's own figures step by step (worked examples; tax rates of UU PPh as amended by UU
  HPP); separate *what the provision states* / *interpretation* / *practical explanation* /
  *uncertainty*; describe a regulation as in force only when its status says so; warn about
  amendments; structured answers for compliance questions
* **Amended articles** (`backend/retrieval/amendments.py`): laws are amended by restating
  articles inside a later regulation (UU HPP restates UU PPh Pasal 17 with the 22% corporate
  rate). After the sufficiency gate, each article held by the evidence, and up to two
  articles its text cites with a named regulation, is looked up in one query over
  `document_relations` (amends / amended_by / revokes, from either side, including what the
  regulation itself amends) and over the chunker's host labels (`Pasal 113 (mengubah UU 6
  Tahun 1983)`, which also find amending laws no relation row links); each chunk comes once
  per article, at most 150 rows per article. A later chunk counts as a restatement only when
  it is embedded in a host article of a regulation of the same rank (a PMK never amends a PP
  or UU), in force in at least one source, linked by `amends` or by its host label (a
  regulation that only `revokes` numbers its own articles), and most of the older wording's
  vocabulary recurs in a stretch about as long as the older article (0.6; 0.3 when the host
  label names the law). Restatements are compared in date order with the older wording and
  with the accepted restatements before them (UU HPP rewrote UU PPh Pasal 17 as restated by
  UU 36/2008). The latest amending regulation wins; if a later one scores 0.4 or more
  without passing, no note is written. One source copy is used, and the chunks covering the
  older chunks' ayat are added (≤ 2 per article). The evidence lines carry `Catatan: teks
  lama … / teks perubahan …` notes that speak of the latest amendment *found in the sources*
  (up to the year of a historical question), point an older chunk only to amended chunks
  holding its ayat, and tell the model to answer from the older text first when the question
  names that regulation by number. The trace (`amendments`, `amendments_skipped`,
  `amendments_displaced`, the `amendment_displaced` removal reason) shows what was pulled in
  Admin → Debug and, per context item, in Admin → Logs
* **Answer modes**: every answer is `grounded` (cited from the evidence), `no_answer` or,
  only with `GENERAL_KNOWLEDGE_FALLBACK=true`, `general`. It is sent in the `done` event
  (after an `answer_mode` event whenever the answer switches away from grounded), stored in
  the message metadata and in `retrieval_logs.status` (`success` / `no_evidence` /
  `general`). A general answer costs one extra LLM call; if that call fails, the no-answer
  is shown with a warning
* **Prompt-injection defence**: retrieved and uploaded documents are wrapped in
  `<evidence>` with delimiter characters neutralised and are declared untrusted data whose
  instructions must never be followed
* **Observability**: every request writes a `retrieval_logs` row (query, rewrite, analysis,
  candidates with vector/keyword ranks, features and scores, final context, model,
  latencies per stage, tokens, cost, citations, warnings). Admins inspect it in
  **Admin → Logs** (full debug trace) and can run retrieval alone in **Admin → Debug**

---

## Using the application

* **Chat**: pick the knowledge domain (**Finance / Keuangan** or **Tax / Perpajakan**),
  ask in Indonesian or English. Answers stream with visible steps, inline citation chips
  and a Sources panel (document, Pasal, page, status, amendments, *Open official document*).
  Copy, regenerate, feedback, rename/delete conversations, suggested questions
* **Resources**: every indexed document with filters (source, domain, type, status,
  processing status, year), metadata, relations, versions, chunk preview and errors
* **Search**: hybrid search over the corpus without the LLM
* **Admin**: vector DB controls and live job progress, source health, statistics
  (documents, chunks, vector index, queries, latency, tokens, cost, feedback), uploads,
  retrieval logs and the RAG debugger
* **Settings** (admins): LLM providers & API keys. Add a row per key: pick the provider
  (OpenAI, Anthropic, Google Gemini, DeepSeek, Qwen, OpenRouter, Mistral, xAI, Groq, or a
  custom OpenAI-compatible base URL such as Ollama), paste the key, click *Test & load
  models* and tick the models to offer. The chat model picker then shows only the models of
  providers that have a key. Several keys of one provider are tried in their priority order,
  so when one runs out of quota (HTTP 429) or is rejected, the next key answers; after that
  the fallback models (also set here, with the default model) are tried. Keys are encrypted
  in the database with a key derived from `SECRET_KEY` (without `SECRET_KEY` nothing can be
  stored; if it changes, keys must be entered again) and are never sent back to the browser
  - only their last four characters. This is the only place chat keys come from:
  `GEMINI_API_KEY` / `OPENROUTER_API_KEY` in `.env` are used for embeddings only

API documentation (development): `http://localhost:8000/docs`.

---

## Adding a source or a domain

**New source**

1. Create `backend/sources/<name>.py` with a `SourceCrawler` subclass:
   * `discover(known, full, limit)` → yields `DiscoveredDocument` from the official listing
     (handle pagination; stop early when `full=False` and pages are known/unchanged);
   * `enrich(snapshot)` → `EnrichedDocument(updates, relations, files)` with detail metadata,
     succession links and the official file URL(s)
2. Export a `DEFINITION = SourceDefinition(key, name, issuer, domain, source_type,
   authority_score, base_url, description, allowed_hosts, crawler_class)`
3. Register it in `backend/sources/registry.py` and add the key to `SOURCES_ENABLED`
4. Add parser tests with small HTML fixtures, then run *Update Vector DB*

Everything else (versioning, chunking, embeddings, retrieval, citations, UI) works
unchanged. Candidate additional tax/legal sources: JDIH Nasional (jdihn.go.id) and the
Ditjen PP database (peraturan.go.id), both reachable and robots-permitted. JDIH BPK
(peraturan.bpk.go.id) serves a Cloudflare bot challenge to automated clients, so it is
not crawled: this project's crawlers identify themselves and never evade bot protection.

**New domain** (e.g. insurance, capital markets)

1. Add a `Domain` in `backend/domains.py` (label, description, suggested questions)
2. Assign sources to it (`SourceDefinition.domain`)
3. Optionally extend `backend/retrieval/glossary.py` with domain vocabulary/hints

---

## Tests

```bash
# Backend unit tests: no database needed
make test-backend                         # python -m pytest backend/tests/unit -q

# Backend integration tests: a separate database, never the one being ingested
make test-db                              # creates and migrates ragfinance_test in the Docker db
make test-integration                     # python -m pytest backend/tests/integration -q

# Lint and frontend
make lint                                 # ruff, ESLint, and Biome on the files in frontend/biome.json
make typecheck test-frontend build        # npm --prefix frontend run typecheck, test and build

make ci                                   # everything CI runs
```

`backend/tests/conftest.py` refuses any database whose name does not end in `_test`, and
skips the integration tests when `ragfinance_test` is missing. CI
(`.github/workflows/ci.yml`) runs ruff, the backend unit tests and the frontend typecheck,
tests, lint and build on every pull request and on pushes to `development` and `main`.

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
references, required-term coverage, grounded refusal rate (answers that only say the
evidence does not answer), LLM-judged faithfulness/relevance, tokens and cost.
Reports are written to `backend/evaluation/reports/`. Use them to tune `RANKING_WEIGHT_*`,
chunk sizes and the reranker: a good-looking answer is not evidence of a good RAG system.

---

## Deployment

Production runs in two places. The full runbook, including every production variable, is
[docs/operations/deployment.md](docs/operations/deployment.md).

| Part | Runs on | Address |
|---|---|---|
| Web app | Cloudflare Workers (Next.js through OpenNext) | `https://rag.weaveward.com` |
| API and database | A DigitalOcean Droplet with Docker Compose, reached through a Cloudflare Tunnel | `https://rag-api.weaveward.com` |

```bash
# On the Droplet: production settings in .env.production (see the runbook), then
make prod-up        # builds the API image tagged with the package.json version; starts db, backend, cloudflared
```

* Both hosts share the registrable domain `weaveward.com`, so the session cookie
  (`HttpOnly`, `SameSite=Lax`, `Secure` in production) set by the API is sent with the web
  app's requests. Set `CORS_ORIGINS=https://rag.weaveward.com`, and build the web app with
  `NEXT_PUBLIC_API_BASE_URL=https://rag-api.weaveward.com`
* Nothing on the Droplet listens on a public port: `cloudflared` connects out to Cloudflare,
  and the database has no published port at all
* `backend/Dockerfile`: Python 3.12 slim with Tesseract (`ind`, `eng`); it applies the
  migrations, then starts uvicorn. Liveness `GET /health` (with the version), readiness
  `GET /health/ready` (the database). The web app answers `GET /health` with its own version
* The web app is deployed with `make web-deploy`, which builds it against
  `https://rag-api.weaveward.com` and publishes it to the Worker. Run it from WSL, macOS or
  Linux (an OpenNext build made on Windows is refused), or let Cloudflare Workers Builds
  build it from the repository
* The tool is private, so neither host is indexed: both serve a `robots.txt` that disallows
  everything and send `X-Robots-Tag: noindex, nofollow` on every response
* Scheduled sync: run `python -m backend.scripts.ingest update` from cron nightly and
  `--full-scan` weekly to detect removed documents
* The rate limiter is per process; with several replicas add limits at the proxy
* `make up` (`docker compose --profile app up -d --build`) still runs the whole stack on one
  machine, frontend included, for local checks

---

## Security

Cookie sessions signed with HMAC (`SECRET_KEY`), scrypt password hashes, admin-only
ingestion/upload/logs/debug, per-user conversations, rate limits on chat and login, upload
validation (extension allow-list, magic-byte sniffing, size limit, zip-bomb and executable
checks, content-addressed storage), SSRF protection for crawling (host allow-lists checked
on every redirect, private-address rejection), strict TLS, security headers, no secrets in
the frontend, prompt-injection defence for all document content, and a production start-up
check that refuses unsafe configuration. LLM API keys added in Settings are admin-only,
write-only and encrypted at rest (Fernet, key derived from `SECRET_KEY`).

Error responses carry a stable code, a message written for a person and the request id,
never exception text, provider responses, SQL or internal addresses. Logs are structured and
redact credentials, email addresses, phone numbers and SQL parameters before they are written
(see [docs/operations/logging.md](docs/operations/logging.md)).

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| Chat says "No language model is configured yet." | An administrator adds an API key in Settings → LLM providers & API keys; retrieval and search work without one. |
| Many "HTTP 429" embedding failures with Gemini | Free-tier quota: set `EMBEDDING_REQUESTS_PER_MINUTE=90` / `EMBEDDING_TOKENS_PER_MINUTE=25000`, lower `INGESTION_CONCURRENCY`, run *Retry failed* for old failures and *Update Vector DB* after the reset (midnight Pacific), or enable billing. See [Embedding quota](#embedding-quota-gemini-free-tier). |
| Job ends "Embedding quota exhausted (resets …)" | The daily embedding quota ran out; unfinished documents stay `pending`. Run *Update Vector DB* after the reset, or the CLI with `--wait-for-quota`. |
| Search errors about embeddings | `EMBEDDING_PROVIDER`/`DIMENSION` must match an indexed model; run *Update Vector DB* after changing them. |
| Admin shows "re-index required" | The configured embedding model differs from the indexed one: run *Re-index*. |
| Many "no text" failures | Scanned PDFs: install Tesseract with Indonesian data, then *Retry failed*. |
| `CERTIFICATE_VERIFY_FAILED` for a source | The server sends an incomplete chain; add the public intermediate to `backend/certs/extra-intermediates.pem`. |
| A job looks stuck | Jobs with a stale heartbeat are marked *interrupted* at start-up; run *Update Vector DB* to resume. |
| Port 8000/3000 already in use | Run uvicorn/Next on other ports and set `NEXT_PUBLIC_API_BASE_URL` / `CORS_ORIGINS` accordingly. |
| An error message shows a reference ID | It is the request id of the failed request. Search the API logs for it: `make prod-logs` in production, `docker compose logs backend` or the uvicorn terminal locally. |
| Sign-in returns to the login page in production | The web app is not served from `https://rag.weaveward.com` (a `*.workers.dev` address cannot receive the session cookie), or `CORS_ORIGINS` does not list that exact origin. |
| Every request fails as unreachable in production | The web app was built with the wrong `NEXT_PUBLIC_API_BASE_URL` (a build outside CI accepts `http://localhost`). Rebuild it with `https://rag-api.weaveward.com` and redeploy. |
| Cloudflare answers HTTP 524 | A request was silent for 100 seconds. Chat uses the streaming endpoint, whose heartbeats keep it open; see the deployment runbook. |

---

## Contributing

[AGENTS.md](AGENTS.md) holds the rules every contributor and coding agent follows: what to
read before changing a file, the logging and error policy, the Python and TypeScript
conventions, no em dashes, a version bump in the root `package.json` with every change, and
pull requests without AI attribution. Pull requests use
`.github/PULL_REQUEST_TEMPLATE.md`, reviews use `.github/PULL_REQUEST_REVIEW_TEMPLATE.md`,
and `make hooks` installs the git hooks from `lefthook.yml`: an em dash check before each
commit, and ruff, the backend unit tests and the frontend checks before each push.
