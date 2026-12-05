# Frontend specification: Finance & Tax Regulatory Research

The frontend is the UI of an **Indonesian regulatory knowledge retrieval and research
system** (Bank Indonesia, OJK, SIKePO, DJP tax regulations). It is *not* a generic AI
chatbot: every screen must communicate **trust, evidence, professionalism and
transparency**. Answers are grounded in official documents and every claim links back to
the official source (document, article/Pasal, page).

## 1. Stack (keep; pin exact versions)

Next.js 16 App Router (`16.2.10`), React `19.2.x`, TypeScript strict, Tailwind CSS `3.4.x`
(stay on v3: `tailwind.config.ts` + `postcss.config.mjs` already exist), TanStack Query 5,
framer-motion 12, lucide-react, react-markdown 10 + remark-gfm 4 + rehype-highlight 7,
next-themes. `package.json` currently uses `"latest"` everywhere; replace it with the exact
installed versions (read them from `node_modules/<pkg>/package.json`) so builds are
reproducible. Small, well-known additions are allowed where they add real value
(e.g. `@radix-ui/react-dialog`, `@radix-ui/react-dropdown-menu`, `@radix-ui/react-tooltip`,
`sonner` for toasts). Tests: `vitest`, `@testing-library/react`, `@testing-library/user-event`,
`@testing-library/jest-dom`, `jsdom`, `@vitejs/plugin-react`.

No `rehype-raw`, no `dangerouslySetInnerHTML` with API content. Never put secrets in the
frontend; the env vars are `NEXT_PUBLIC_API_BASE_URL` (inlined at build time) and the optional
`NEXT_PUBLIC_LOG_LEVEL`.

## 2. API contract

* Machine-readable contract: `frontend/contracts/openapi.json` (generated from the backend).
  Generate/handwrite TypeScript types in `frontend/types/api.ts` that match it exactly.
* Base URL: `process.env.NEXT_PUBLIC_API_BASE_URL` (`http://localhost:8000` in development,
  `https://rag-api.weaveward.com` in production; a production build fails without an https URL); all
  endpoints are under `/api` (e.g. `GET {base}/api/config`).
* Every request: `credentials: "include"` (session is an HttpOnly cookie set by
  `POST /api/auth/login`). JSON bodies with `Content-Type: application/json`.
* Error envelope for every non-2xx response:
  `{"error": {"code": str, "message": str, "stage"?: str, "suggested_action"?: str, "details"?: object, "request_id"?: str}}`.
  Show `message`, and when present `stage` and `suggested_action` (e.g. "Stage: PDF text
  extraction · Suggested action: Retry processing or enable OCR"), the field list of a `422`
  validation error, and for a `5xx` the `request_id` as "Reference: <id>" so it can be quoted to an
  administrator. Never show a bare "500", a raw exception or the API base URL. A request that gets no
  response says whether the browser is offline or the server cannot be reached.
* `401` → go to `/login?next=<path>` unless `GET /api/config` returns `auth_enabled: false`
  (local development: every request is a local admin; hide login/logout UI).
* `403` on admin endpoints → "Administrator access required" state.
* Current user: `GET /api/auth/me` → `{id, email, name, role: "admin" | "user"}`. Admin-only
  navigation (Admin dashboard, ingestion controls, upload, logs, debug, settings) is shown only for
  `role === "admin"`.
* App config: `GET /api/config` → domains (with labels and suggested questions), `model_options`
  (`{id: "<provider>:<model>", model, provider, provider_label}`, only models of providers that have
  an API key) + `models` (their ids) + `default_model` (qualified id or null), `llm_configured`
  (false when `model_options` is empty), `embedding_model`, `reranker`, `ocr_available`,
  `max_upload_mb`, `allowed_upload_extensions`, `auth_enabled`, `general_knowledge_fallback`
  (the setting: unanswerable questions get a labelled general answer when it is true *and*
  `llm_configured` is true, see "Answer modes").

### Endpoints

```
GET  /api/config
POST /api/auth/login {email,password}   POST /api/auth/logout   GET /api/auth/me
POST /api/chat/stream (SSE)             POST /api/chat (JSON, same pipeline)
GET  /api/conversations                 POST /api/conversations {title?, domain}
GET  /api/conversations/{id}            PATCH /api/conversations/{id} {title?, domain?}
DELETE /api/conversations/{id}          POST /api/messages/{id}/feedback {rating: 1|-1, comment?}
GET  /api/resources?q&domain&source[]&document_type[]&status[]&crawl_status[]&year_from&year_to&page&page_size&sort
GET  /api/resources/facets?domain       GET /api/resources/{id}
GET  /api/resources/{id}/chunks?page&page_size&q
GET  /api/resources/{id}/file?index=0   (stored copy; 404 when not stored → use official URL)
GET  /api/sources
GET  /api/search?q&domain?&source[]&document_type[]&status[]&limit   (no domain: the query's words choose it; response.domain names it)
POST /api/ingestion/initialize {sources?, max_documents_per_source?, full_scan?, force?, reprocess?}   (admin, 202, 409 if already initialized)
POST /api/ingestion/update {...same}    POST /api/ingestion/retry-failed    POST /api/ingestion/reindex
GET  /api/ingestion/jobs?limit          GET /api/ingestion/status/{job_id}  POST /api/ingestion/jobs/{id}/cancel
GET  /api/ingestion/errors?job_id&limit
POST /api/documents/upload  multipart: file, domain, title?, document_number?, document_type?, issuer?, official_url?, is_official_copy?, status?, effective_date?  (admin)
GET  /api/admin/stats                   GET /api/admin/logs?page&page_size&domain&status&q
GET  /api/admin/logs/{id}               POST /api/admin/debug/retrieve {query, domain?, sources?, use_reranker?, include_prompt?, use_planner?}
GET  /api/settings/llm                  (admin) providers, connections, default/fallback models, model_options, can_store_keys
POST /api/settings/llm/connections {provider, api_key, label?, base_url?, models, enabled?, priority?}   (admin, 201)
PATCH /api/settings/llm/connections/{id} {label?, api_key?, base_url?, models?, enabled?, priority?}   (admin; no api_key = keep the stored key)
DELETE /api/settings/llm/connections/{id}   (admin, 204)
POST /api/settings/llm/discover {provider, api_key?, base_url?, connection_id?} → {ok, status, error, models: [{id, recommended}]}   (admin, up to ~20 s)
PUT  /api/settings/llm/preferences {default_model, fallback_models}   (admin; qualified ids, unknown → 422)
```

Array query params repeat the key: `source=bi_jdih&source=sikepo`.

### Chat streaming protocol (`POST /api/chat/stream`)

Request body: `{message, domain?: "finance"|"tax", conversation_id?, model?, regenerate?: bool, sources?: string[], document_types?: string[], statuses?: string[]}`.
**Omit `domain` (or send null) for automatic routing**, the default ("Otomatis"): the server
searches the domain the question's words point to (on a tie it searches both and keeps the
better result; a follow-up in a conversation with earlier turns keeps its conversation's
domain) and names it in the `domain` event. A domain the request names is honoured unless it
has no evidence while the question clearly belongs to the other domain (then `reason:
"rerouted"`).
For **regenerate** send `{conversation_id, domain?, regenerate: true, message: ""}`: the
server deletes the last assistant message and answers the last user message again.

Response: `text/event-stream`. Use `fetch` + `ReadableStream` (EventSource cannot POST) with
an `AbortController` for **Stop generating**. Events (each `event: <name>` + one `data: <json>`):

| event | data |
|---|---|
| `conversation` | `{conversation_id, title, user_message_id, assistant_message_id, domain, model}`: first event; for a new chat, put the id in the URL (`/c/{id}`) **without interrupting the stream**. `domain` is provisional (the conversation's, or for a new chat the likely one) |
| `status` | `{stage: "understanding"\|"retrieving"\|"generating"\|"validating", message}` (Indonesian labels) |
| `domain` | `{requested: string\|null, used, reason: "requested"\|"conversation"\|"hints"\|"compared"\|"default"\|"rerouted"}`. After retrieval: the domain actually searched; show it on the answer ("Searched Tax / Perpajakan") |
| `analysis` | `{intent, temporal_mode: "current"\|"historical", retrieval_query, rewritten, regulations[], articles[], suggested_domain}`: the analysis in the domain used (sent after `domain`) |
| `sources` | `{sources: Citation[], is_sufficient: bool, near_misses: Citation[]}`: evidence before generation |
| `answer_mode` | `{mode: "hybrid"\|"general"\|"no_answer", reason: "insufficient_evidence"\|"evidence_not_relevant"\|"partial_evidence"}`: **discard any text streamed so far**, then append the following tokens (a general answer can replace a streamed refusal). Usually before the text; may be repeated (e.g. a general answer retried on a fallback model after its stream broke off). A hybrid answer may be announced only by `done` |
| `token` | `{text}`: append to the answer |
| `done` | `{conversation_id, message_id, domain, answer, answer_mode: "grounded"\|"hybrid"\|"general"\|"no_answer", citations: Citation[], warnings: string[], unverified_references: string[], is_sufficient, near_misses, model, usage, cost, latency_ms, retrieval_log_id}`: **replace** the streamed text with `answer` (the server removes invalid citation markers); `answer_mode` is final |
| `error` | `{code, message, stage?, suggested_action?, request_id}`: ends the stream, e.g. `llm_not_configured` when no provider has an API key (keys are entered only in Settings) or `llm_unavailable` when the providers fail. Show `request_id` as the reference; when it is missing, use the stream response's `X-Request-ID` header |

**Answer modes**: `done.answer_mode` (stored as `meta.answer_mode` + `meta.answer_mode_reason`
on assistant messages; for older messages without it, derive `no_answer` from
`is_sufficient: false` and `grounded` from `true`) decides how an answer is presented.
`is_sufficient` keeps its retrieval meaning (did the evidence pass the gate). Assistant
messages also carry `meta.domain` + `meta.domain_reason` (the domain searched), `meta.notice`
(the server's notice of a general answer, else null), `meta.part_coverage` and `meta.gaps`
(the parts of the question the evidence did not support).

* `grounded`, the default rendering: cited answer, citation chips, Sources panel
* `hybrid`, only when `GENERAL_KNOWLEDGE_FALLBACK=true` (and `ANSWER_HYBRID_MODE`, on by
  default): a cited answer for the parts the evidence supports, ending with a
  "### Pengetahuan umum (belum diverifikasi)" section for the rest (no `[n]` there;
  `unverified_references` lists the regulations it names). Render like `grounded` (citation
  chips, Sources panel) plus a badge "Sebagian dari sumber resmi, sebagian pengetahuan umum"
  and a short note that the labelled section is unverified general knowledge
* `no_answer`: the answer starts with "Saya belum menemukan dasar hukum yang cukup…", either
  the deterministic no-evidence answer (no LLM call) or the model's own refusal while
  `is_sufficient` is true. Render it distinctly (not as an error, no missing-citation warning)
  and show `near_misses` as "Closest sources found (may not answer the question)"
* `general`: only when `GENERAL_KNOWLEDGE_FALLBACK=true` (`/api/config`
  `general_knowledge_fallback`). The answer starts with a server-added blockquote whose first
  line is "**Jawaban umum: belum diverifikasi dengan dokumen resmi yang terindeks.**"; it has
  no `[n]` markers, `citations` is empty and `unverified_references` lists the regulations it
  names. Show an amber banner "General answer, not verified against the indexed official
  documents" (with the regulations to check), a "General answer · unverified" badge, and
  `near_misses` as "Closest sources found (not used by the general answer)". Never style the
  missing citations as a warning

### Citation object

```
number, chunk_id, document_id, title, document_number, document_type, regulation_key,
issuer, source, source_name, source_type ("official_regulator"|"official_codification"|"upload"),
status ("active"|"inactive"|"revoked"|"unknown"), status_label (Indonesian), status_basis,
is_historical, effective_date, enactment_date, location (e.g. "Pasal 13 ayat (1)–(4)"),
parent_context (e.g. "Pasal I (mengubah PADG 21 Tahun 2025)" or null), hierarchy, article,
paragraph, chunk_type, page_start, page_end, url (official page), document_url (official file),
file_url, open_url (best official link; may include #page=N for direct PDFs), excerpt,
text (full chunk text for the source preview), relations: [{relation, reference}]
(e.g. {relation: "Diubah oleh", reference: "PADG Nomor 28 Tahun 2026"}), score, cited
```

The answer text contains markers like `[1]`, `[2][3]`. Render each as an interactive
citation chip (keyboard focusable; hover/focus shows document + location + page; click
selects/highlights the matching card in the Sources panel). Cited sources first
(`cited: true`), then "Other retrieved sources". **Never invent URLs**: open only
`open_url` / `document_url` / `url` from the API (`target="_blank" rel="noopener noreferrer"`),
or `{base}/api/resources/{document_id}/file` for uploaded documents without an official URL.

Status badges: `active` → "Berlaku" (green), `inactive` → "Tidak berlaku" (neutral/amber,
labelled historical), `revoked` → "Dicabut" (red), `unknown` → "Status belum terverifikasi"
(muted). Historical sources must be visibly labelled in citations. Show `status_basis` in
tooltips/previews. Show `relations` ("Diubah oleh …") on cards and previews.

## 3. Routes

```
/login                       sign in (hidden when auth disabled)
/                            new chat (empty state with domain selector + suggested questions)
/c/[id]                      conversation
/resources                   resource management: table + filters + facet counts
/resources/[id]              resource detail: metadata, status, relations, versions, chunks preview, errors
/search                      resource search (hybrid search over chunks, grouped by document)
/admin                       admin dashboard: stats, vector DB panel (Initialize / Update / Retry failed / Re-index), jobs + live progress, failed documents, upload
/admin/logs                  retrieval logs (RAG observability)
/admin/logs/[id]             RAG debug trace: query → analysis/rewrite → candidates (vector, keyword, fused, features) → selected context → answer → citations
/admin/debug                 run retrieval only (POST /api/admin/debug/retrieve) and inspect the trace/prompt
                             (no domain = routed as in the chat; use_planner=true also runs the LLM query
                             planner and spends quota; the trace has `domain` {requested, used, reason,
                             scores, also_searched}, `plan` and `part_coverage`; candidates carry `keyword_tier`)
/settings                    (admin) LLM providers & API keys, default model and fallback models
```

A persistent **workspace shell** (`app/(workspace)/layout.tsx`): left sidebar with brand,
"New chat", conversation history (rename / delete via menu, grouped Today/Previous 7
days/Older), primary nav (Chat, Resources, Search, Admin for admins), user menu + theme
toggle; mobile: sidebar becomes a drawer. Chat state (including an in-flight stream) must
survive the URL change from `/` to `/c/{id}`: keep the streaming controller in a React
context/store provided by the workspace layout (not inside the page component).

## 4. Chat UX requirements

Streaming with visible pipeline steps ("Memahami pertanyaan → Mencari sumber resmi →
Menyusun jawaban → Memvalidasi rujukan"), markdown + code highlighting, citation chips,
Sources panel (right side on desktop, sheet/drawer on mobile) with citation cards and a
source preview (full chunk text, location, page, status, relations, open-official-document
button), conversation history, rename/delete/new, loading skeletons, retry on error,
regenerate, copy (see below), feedback (thumbs up/down + optional comment), suggested questions
per domain (from `/api/config`; with "Otomatis" a mix of every domain's), **domain selector**
("Otomatis", the default that sends no domain, vs Finance / Keuangan vs Tax / Perpajakan; show
clearly which domain an answer searched, from the `domain` event / `meta.domain`; opening a
conversation resets it to "Otomatis", which keeps follow-ups in the conversation's domain;
picking a domain mid-conversation is allowed and applies to the next question),
**model selector** (see below),
warnings from `done.warnings` (e.g. unverified references) shown as a subtle notice
under the answer, "Stop generating" (Esc), Enter to send / Shift+Enter newline,
Cmd/Ctrl+K new chat. When `llm_configured` is false show a clear banner: answers need an LLM
API key (admins get a link to `/settings`, the only place API keys are entered);
retrieval still works (sources are shown).

**Model selector**: built from `config.model_options` only, so it lists just the providers that
have an API key (only Gemini models when only a Gemini key exists). A native select with one
`<optgroup>` per `provider_label`, showing `model` and sending the qualified `id` as
`ChatRequest.model`; shown when there is more than one option. With no options, a short hint
replaces it: "No chat model configured" with an "Add an API key" link to `/settings` for admins
(other users are told to ask an administrator). The chosen model is kept while it is offered;
when its key is removed or disabled the chat falls back to `default_model` (else the first
option). Older messages may carry unqualified model names; they are displayed as-is.

**Copy**: every answer with text (including stopped or failed partial answers) has Copy; each
question has an icon Copy; the conversation header has "Copy conversation". Copied text is
plain text that keeps the answer's markdown and `[n]` markers and appends a numbered
"Sumber:" list (document, location, page, status, official link) for the cited sources; the
conversation copy writes the title, then "Pertanyaan:" / "Jawaban (domain · model):" blocks
separated by `---` (labels in Indonesian, like the content). Copy must work on plain-http
origins (Clipboard API with a `document.execCommand("copy")` fallback), show "Copied"
feedback, and on failure tell the user to select the text and press Ctrl+C. Manual
selection must stay clean and visible: citation chips paste as `[n]`; button labels, the
answer header, pipeline steps and screen-reader-only helper text are `user-select: none`;
the selection highlight is visible on every surface, including the primary-colored
question bubble; auto-scroll pauses while the reader selects text in the transcript.

## 5. Admin UX requirements

* Vector DB panel: **Initialize Vector DB** when `vector_index.initialized` is false,
  otherwise **Update Vector DB**; plus Retry failed, Re-index (when `reindex_required`), and an
  advanced section (sources selection, max documents per source, full scan). Confirmation
  dialogs for expensive/destructive actions. While a job runs, poll
  `GET /api/ingestion/status/{id}` every 2 s and show a stepper
  (Discovering resources → Checking changes → Processing (download/parse/chunk/embed/index)
  → Embedding → Reconciling → Completed) with counters: discovered, new, changed, unchanged,
  processed / to_process, new_versions, skipped, failed, chunks_created,
  embeddings_generated, embeddings_reused, per-source stages (`progress.source_stages`),
  warnings, and errors (stage, reason, suggested action, document link, official URL).
  Cancel button.
* Stat cards: documents (by domain / status / crawl status), chunks, sources (with last
  sync, counts, errors), vector index (model, dimension, embedded/total, reindex required),
  failed documents, LLM model + configured, reranker, storage, database size, query volume,
  average latency, tokens, estimated cost, feedback.
* Upload: dialog/page with drag-and-drop, client-side validation (extension, size from
  config), metadata fields, then show the resulting job progress.
* Logs table + detail/debug view as described in the routes.

## 5a. Settings: LLM providers & API keys (`/settings`, admin)

* **LLM providers & API keys**: API keys are entered only here (the server never reads them from
  .env). One card per stored key, then unsaved rows. Each card: Provider
  select (fixed once saved), optional Label, API key (password input with show/hide; a saved key
  shows the placeholder "Saved key ••••{hint}" and an empty field keeps it), Base URL only when
  `base_url_required || base_url_editable` (placeholder = `default_base_url`), "Test & load
  models" (`POST /discover`, spinner, up to ~20 s; a saved key without a new key is tested via
  `connection_id`), a model picker (filterable checkbox list of the listed models, recommended
  ones marked and preselected when nothing is selected yet, manual model id input, removable
  chips), Enabled, Priority (keys of the same provider are tried in this order when one runs out
  of quota), a status badge (Working / Invalid key / Quota exceeded / Error / Not verified /
  Cannot decrypt – re-enter key) with `status_message`, "Get an API key" (`key_url`), Save and
  Delete (confirmation). "Add provider" appends an unsaved row for the first provider without a
  key; several keys per provider are allowed (key rotation). Unsaved rows can be discarded.
  When `can_store_keys` is false, saving is disabled and the page asks the operator to configure the
  server's secret key (the UI never names environment variables)
* **Default model & fallbacks**: default chat model (grouped select, or automatic) and an
  ordered fallback list (add from a grouped select, move up/down, remove), saved with
  `PUT /preferences`.
* Every change refreshes both the settings and `/api/config`, so the chat model selector
  updates at once. Toasts confirm saves and deletions and report errors.

## 6. Resources & search UX

Resources table columns: Title (+ number), Source, Document type, Domain, Status badge,
Publication/Issuance date, Effective date, Last updated, Chunks, Processing status, Official
URL. Filters: search box, source, domain, document type, status, processing status, year
range (facet counts from `/api/resources/facets`); pagination; sort. Detail page: all
metadata, summary + key topics + important articles, relations (link to target document when
`target_document_id` present), versions (hashes, extraction method, OCR pages), chunk preview
with search, recent processing errors.

Search page: query box + domain + filters; results grouped by document with status, date,
relevant article/location, snippet, page, official link.

## 7. Design direction

Serious, calm, editorial. Light and dark themes via CSS variables in `app/globals.css`
(Tailwind `hsl(var(--token))` pattern already set up). Suggested palette: ink/slate
neutrals, a deep teal primary (trust), an indigo accent for citations/evidence, amber for
historical/unverified warnings, red for revoked, green for "Berlaku". Typography: a clean
sans for UI (Inter via `next/font`), optionally a serif (e.g. Source Serif 4) for document
titles and answer headings. Generous spacing, clear hierarchy, subtle motion (framer-motion),
skeleton loaders, meaningful empty states, accessible focus rings, WCAG AA contrast,
`aria-*` labels, full keyboard support, responsive down to 360 px. UI chrome in English;
Indonesian labels for domains, statuses and pipeline steps as provided by the API.

## 8. Code quality

TypeScript strict, no `any` unless unavoidable, small components, colocated hooks, a single
`lib/api/client.ts` (fetch wrapper: base URL, credentials, JSON, error envelope → `ApiError`
class with code/message/stage/suggestedAction/status), `lib/api/sse.ts` (robust SSE parser
handling chunk boundaries, multi-line data, CRLF), React Query for server state, no
duplicated fetch logic, no TODOs, no dead code from the old "Internet RAG" UI (the old
`components/chat/*`, `components/sources/*`, `services/*`, `types/api.ts` are obsolete and
must be replaced). `npm run typecheck`, `npm run lint`, `npm run build` and `npm test` must
pass.
