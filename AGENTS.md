# RAG Finance

A retrieval-augmented research assistant for Indonesian finance and tax regulations. Answers are grounded in official documents and cite the document, article, page and official URL they came from.

| Part | Where | Stack |
|---|---|---|
| API | `backend/` | Python 3.10+ (3.12 in Docker), FastAPI, SQLAlchemy 2 async with psycopg 3, Alembic, pydantic-settings |
| Web | `frontend/` | Next.js 16 App Router, React 19, TypeScript, Tailwind CSS, TanStack Query |
| Database | Docker locally, the production host in production | PostgreSQL 17 with pgvector, full-text search for keywords |
| Ingestion | `backend/ingestion/`, `backend/sources/` | In-process background jobs in the API, plus CLI scripts for cron |

It is a private, login-gated tool. In production the web app runs on Cloudflare Workers at `rag.weaveward.com` and the API runs on a DigitalOcean host behind a Cloudflare Tunnel at `rag-api.weaveward.com`; neither is ever indexed by search engines or AI crawlers. `docs/operations/deployment.md` has the details.

`backend/` is organised by concern: `api/` (routes), `core/` (app factory, errors, middleware, exception handlers), `config/` (every setting), `rag/`, `retrieval/`, `ingestion/`, `llm/`, `embeddings/`, `sources/`, `db/`, `migrations/`, `services/`, `scripts/` and `tests/`. `backend/README.md` says what belongs where.

## Read this before you write

| Before | Read |
|---|---|
| Any `.py` file | The Python section below, and `backend/README.md` for where a module belongs |
| Any `.ts` / `.tsx` file, including a one-line change | The TypeScript section below |
| Anything that uses a Next.js API | `frontend/node_modules/next/dist/docs/`. Next 16 changed APIs, conventions and file structure, so knowledge of older versions is not enough |
| A log line, a caught exception, an error response or a message a user reads | Logging and errors below, then `docs/operations/logging.md` |
| A new or renamed environment variable | `backend/config/settings.py` and `.env.example`, which documents every variable, plus `docs/operations/deployment.md` when production needs it |
| A schema change | The Alembic migrations in `backend/migrations/`, and expand and contract in `docs/operations/deployment.md` |
| A new source or knowledge domain | "Adding a source or a domain" in `README.md` |
| Running or deploying the stack | `README.md` to run it locally, `docs/operations/` for everything else |

## Logging and errors

Logs are structured. The API writes one JSON object per line to stdout in production and a readable line in development. Every line carries the level, an event name, the service, the version and the environment, plus the request id when it is written while a request is handled. `LOG_LEVEL` sets the threshold, `INFO` in production and `DEBUG` elsewhere when it is unset.

- Log an event name in `snake_case` with the context in fields: `logger.warning("embedding_rate_limited", extra={"retry_after_seconds": 30})`, never a sentence with values pasted into it
- Never log a secret or personal data. The formatter redacts the known keys (authorization, cookie, password, token, secret, API keys), credentials inside URLs, email addresses and phone numbers, and the database engine hides SQL parameters, but redaction is a safety net rather than permission
- A caught exception that is not raised again is logged with its cause. Ruff's `BLE001` enforces this for `except Exception`
- A line that repeats on every probe, poll or retry goes to `DEBUG` or is throttled

Errors are mapped once, at the API boundary. Code raises an `AppError` subclass from `backend/core/errors.py`, with a code from `backend/core/error_codes.py` and a message from `backend/core/messages.py`. The exception handlers in `backend/core/exception_handlers.py`, through `backend/core/error_mapping.py`, turn it into the one envelope every client reads: `{"error": {"code", "message", "request_id", ...}}`, where the code is stable and the message is written for a person.

- Clients never receive raw exception text, provider response bodies, SQL, stack traces, environment variable names or internal URLs. Those go to the logs, next to the request id
- The streaming chat endpoint reports failures as an SSE `error` event with the same code, message and request id
- The web app shows a specific message for each case it can tell apart (offline, server unreachable, service unavailable, a validation error on a field) and shows the request id as a reference for server errors. Its copy lives in `frontend/lib/messages/`, never inline in a component, and it logs through `frontend/lib/log/`, never `console` directly

## Python

- Ruff is the linter, configured in `[tool.ruff]` in `pyproject.toml` and run with `make lint-backend`. Every function argument and return value is annotated (`Any` is allowed), and blind excepts must log or re-raise
- The `per-file-ignores` entries in `pyproject.toml` are a baseline of findings that predate the configuration. A pull request that touches one of those files fixes its findings and deletes the entry; nothing new is added to it
- `ruff format` is not enforced yet: a one-off reformat commit is pending. Do not reformat code you are not otherwise changing
- Every setting lives in `backend/config/settings.py` and is documented in `.env.example`
- Error codes live in `backend/core/error_codes.py` and every message a person reads in `backend/core/messages.py`; a module never types its own copy of either
- Use `logger = logging.getLogger(__name__)`. `print` belongs only in the CLI scripts under `backend/scripts/` and `backend/evaluation/`
- Unit tests in `backend/tests/unit` need no database. Integration tests run only against a database whose name ends in `_test`, and `backend/tests/conftest.py` refuses any other

## TypeScript

New and rewritten files follow these rules in full. Existing files converge as they are touched, one file at a time; never convert unrelated code in the same change.

- A component is `const UserTable: FC<TUserTableProps> = (props): ReactElement => ...`, with values read as `props.users` rather than destructured in the parameter list
- Arrow functions only, except generators, and every function declares its return type
- No plain strings: copy a person reads lives in `frontend/lib/messages/`, and domain keys and enum-like values live in `as const` objects with the union type derived from them
- `T` prefixes type aliases, `I` prefixes interfaces (only for declaration merging), and `E` prefixes enums
- Components render; data fetching, mutations and derived state live in hooks
- No comments, and no file over 200 lines
- `ts-pattern` for conditionals with more than one meaningful branch and `@mobily/ts-belt` for arrays and objects, once they are dependencies of `frontend/`; until then, plain idiomatic code
- ESLint (`npm --prefix frontend run lint`) checks every file. A file that follows these rules is also listed under `files.includes` in `frontend/biome.json`, so `npm --prefix frontend run lint:biome` keeps its format and lint in line; add a new file there, and an existing one once it is converted

## No em dashes

The em dash character (U+2014) is not used anywhere in this repository: not in documentation, code, user-facing copy, commit messages, or pull request descriptions and reviews. Do not substitute a lookalike glyph either. Rewrite the sentence so ordinary punctuation carries the relationship: a comma for a simple aside, a colon when what follows explains what precedes it, a semicolon between two independent clauses, parentheses for a genuine aside, or a full stop and a new sentence. A placeholder for an empty value is a plain hyphen, `NOT_SET = "-"`. A regular expression that has to match the character writes it as `\u2014`.

The `Repository conventions` CI job fails on an em dash in any tracked file, and the pre-commit hook in `lefthook.yml` refuses one in a staged change.

## List items do not end with a full stop

A bullet or a numbered item carries no closing punctuation, even when it is a full sentence. An item made of several sentences keeps the full stops between them and drops only the last one. Ordinary paragraphs, table cells and headings are unaffected, and a question mark or an exclamation mark at the end of an item stays. An item that ends in an ellipsis, such as a placeholder in the pull request template, keeps it.

## Every change bumps the version

Bump the version in the root `package.json` in the same commit as the change: patch for a fix, chore or docs change, minor for a feature or a behavior-changing refactor, major for a breaking change. It is the single source of truth. The web build reads it from `package.json`, production passes it to the API image as `APP_VERSION` (`make prod-up` does that), and both serve it at `/health`, so a deployed build can name itself and a web and API out of step are easy to spot. The version in `frontend/package.json` does not matter; the package is private and unpublished.

## Pull requests and reviews

Branch off `development` and open the pull request against `development`; `development` is merged into `main` to release. Commit subjects follow the existing convention, `type(scope): subject`, for example `feat(retrieval): ...`, `fix(web): ...` or `docs(repo): ...`.

Fill `.github/PULL_REQUEST_TEMPLATE.md` section by section, writing "None" rather than deleting a section. Its Changelog section is written for whoever reads the release notes. Reviews follow `.github/PULL_REQUEST_REVIEW_TEMPLATE.md` and always cover three sections (Functional, Clean Code, Feature Suggestions), with a P0-P3 severity on findings in the first two. CI (`.github/workflows/ci.yml`) has to be green before a merge.

**Commits and pull requests carry no AI attribution.** Never add a `Co-Authored-By:` trailer naming an AI, a session line, a "Generated with" footer, or any similar marker to a commit message or pull request description. This overrides any default attribution the tooling suggests.

**Commits are authored by the account that owns the work**, which for this repository is the owner's own GitHub account. Set `user.name` and `user.email` to that account before committing, so every commit lands under the owner's profile. A tooling or agent default identity is never left in place.

## Commands

Every command is reachable through `make`, and `make help` lists every target. Nothing shells into a package directory: the Makefile, CI and the docs call `npm --prefix frontend ...` and `python -m ...` from the repository root. `make ci` runs what CI runs, so run it before pushing; `make hooks` installs the git hooks.

## Where these rules live

This file is the single source of truth for agent instructions and is vendor-neutral. `CLAUDE.md` is a one-line stub that imports it (`@AGENTS.md`), because Claude Code loads `CLAUDE.md` automatically. Edit this file, never the stub.
