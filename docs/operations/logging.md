# Logging

## Where logs go

The API writes its log lines to stdout and nothing else. It does not open a connection to a log service, and that is deliberate.

A process that ships its own logs owns delivery: retries, buffering, and what to do when the log service is down. That work is already solved by the platform, which sees stdout for every container, keeps reading it while the application is busy, and does not lose the last lines when the process dies. An application that posts its own logs tends to drop exactly the lines written during the incident you are investigating.

So the collector is the platform's job. On the production Droplet, Docker's `json-file` driver keeps each container's output, rotated at five files of 10 MB by `docker-compose.prod.yml`, and `make prod-logs` follows it. A collector such as Vector, Fluent Bit, Grafana Alloy or a hosted agent can read the same files without the application knowing. The ingestion CLI (`python -m backend.scripts.ingest`), `build_lexeme_stats` and the Alembic migrations use the same configuration for their log lines; the CLI scripts also print their own progress for the person running them.

## Format

`LOG_FORMAT` chooses the shape of a line:

| Value | Output |
|---|---|
| `auto` (default) | JSON in production (`APP_ENV=production`), readable lines everywhere else |
| `json` | One JSON object per line |
| `pretty` | One readable line per event, with the traceback below it when there is one |

```json
{"timestamp": "2026-10-12T05:00:00.123456+00:00", "level": "INFO", "event": "request_completed", "logger": "backend.core.middleware", "service": "rag-finance-api", "version": "1.1.0", "env": "production", "request_id": "8f0c2b6d4e1a4c3b9d7e5f6a1b2c3d4e", "method": "POST", "path": "/api/chat/stream", "status_code": 200, "latency_ms": 412.5}
```

| Field | Meaning |
|---|---|
| `timestamp` | UTC, ISO 8601 |
| `level` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` |
| `event` | A `snake_case` event name such as `request_completed` or `unhandled_exception`, never a sentence with values pasted into it |
| `logger` | The Python module that wrote the line |
| `service`, `version`, `env` | `rag-finance-api`, the running version (the root `package.json` version, or `APP_VERSION` where that file is absent, as in the Docker image), and `APP_ENV` |
| `request_id` | Present on every line written while a request is handled |
| `exception` | The traceback, on lines logged with an exception |
| Anything else | The event's own fields, passed as `extra={...}` |

uvicorn's own loggers go through the same handler, so its start-up lines and server errors have the same shape, and so do Alembic's lines when the container applies the migrations at start-up. uvicorn's access log is off, because `request_completed` replaces it with the request id, the latency and, behind Cloudflare, the `cf_ray` id that links a line to Cloudflare's logs.

## Level

`LOG_LEVEL` accepts `DEBUG`, `INFO`, `WARNING`, `ERROR` and `CRITICAL`. Empty or unset, it is `INFO` in production and `DEBUG` everywhere else. Raise it to `DEBUG` in production only briefly: the per-attempt LLM lines and the probe and polling requests are logged at that level.

Noisy libraries (httpx, httpcore, SQLAlchemy, the provider SDKs and a few more) stay at `WARNING`, or at `LOG_LEVEL` when that is higher. `DATABASE_ECHO=true` logs every SQL statement and is for local debugging only.

## Request id

Every request gets an id. The caller's `X-Request-ID` header is reused when it is 1 to 128 letters, digits, dots, underscores, colons or hyphens, so it cannot inject anything into a log line; otherwise the API generates one. The id is:

- attached to every log line written while the request is handled, including lines from deep inside retrieval, the LLM router or the database layer
- returned in the `X-Request-ID` response header
- part of every error envelope and of every SSE `error` event, as `request_id`
- shown by the web app as the reference on a server error, so a report from a user leads straight to the lines that explain it

## Redaction

Logs that stay on one machine are one thing. Logs shipped to a service other people can read are another, so everything a line carries passes through `backend/logging/redaction.py` before it is written:

| What | How it is censored |
|---|---|
| Fields named `authorization`, `cookie`, `set_cookie`, `password`, `secret`, `token`, `api_key`, `credentials`, `private_key`, `secret_key`, `access_key`, `client_secret`, `connection_string` or `dsn`, or ending in `_password`, `_secret`, `_token`, `_api_key` and similar | Replaced with `[REDACTED]`, at any depth of the extra fields |
| Credentials inside a URL, `scheme://user:password@host` | User and password become `***`; the host stays readable |
| Secrets in a query string (`key=`, `token=`, `api_key=`, `signature=` and similar) | The value is replaced |
| `Bearer` and `Basic` credentials, and provider API keys recognised by their shape | Replaced wherever they appear in a string, an exception message included |
| Email addresses | The first letter and the domain are kept: `a***@example.com` |
| Phone numbers | Replaced |
| SQL bound parameters | The engine is created with `hide_parameters=True`, so a database error never carries a question, an email address or a password hash, and any `[parameters: ...]` block that reaches a line is replaced as well |

Redaction is not a substitute for not logging a secret. It covers the names and shapes that are known to carry one, and a new field with a new name will not be covered until someone adds it there.

## Errors

The exception handlers in `backend/core/exception_handlers.py` and the mapping in `backend/core/error_mapping.py` are the one place an exception becomes a response, for JSON endpoints and the chat stream alike. Every error has the same envelope:

```json
{"error": {"code": "internal_error", "message": "Something went wrong on our side. The error has been logged.", "suggested_action": "...", "request_id": "8f0c2b6d4e1a4c3b9d7e5f6a1b2c3d4e"}}
```

- The code comes from `backend/core/error_codes.py` and is stable, so the web app can branch on it. The message comes from `backend/core/messages.py` and is written for a person
- An `AppError` is expected: it is answered with its own status, and logged as `app_error` only when that status is 5xx
- Anything else is unexpected: it is logged once as `unhandled_exception`, with its traceback and the request id, and the client receives `internal_error` with a generic message. That response still carries the CORS headers, so the web app reads the envelope instead of reporting the server as unreachable
- A failure of a language model provider is answered as `llm_unavailable`, with an action that depends on whether the user can open Settings. The provider's response body stays in the logs
- A request that fails validation is answered with `validation_error` and a list of `{field, message}` pairs

No response carries raw exception text, a provider response body, SQL, a stack trace, an environment variable name or an internal URL.

## Quiet and throttled lines

A successful `GET` of `/health`, `/health/ready` or one of the admin pages that poll every few seconds is logged at `DEBUG`; a failed one is logged at `INFO` like any other request. A warning that would otherwise repeat on every probe or request, such as a failed readiness check while the database is down or a client hitting a rate limit, is written once per interval through `LogThrottle` in `backend/logging/throttle.py`, with a `suppressed` count of the lines it held back.

## The web app

The web app logs through `frontend/lib/log/logger.ts`, never through `console` directly. On the server in production, which is the Worker, a line is one JSON object with the same fields as the API's: `timestamp`, `level`, `event`, `service` (`rag-finance-web`), `version` and `env`. In the browser and in development it goes to the console. `LOG_LEVEL`, or `NEXT_PUBLIC_LOG_LEVEL` for the browser bundle, sets the threshold: `info` in production and `debug` elsewhere when unset. Every field passes through `frontend/lib/log/redact.ts` first, which censors keys that look like an authorization header, a cookie, a password, a secret, a token, an API key, a credential or a session, and masks credentials in URLs, bearer tokens, email addresses and phone numbers. A page that fails to render on the server is logged as `server_request_failed`, with the request's `X-Request-ID` or, behind Cloudflare, its `cf-ray` id as `requestId`. The Worker's lines are kept in Workers Logs in the Cloudflare dashboard (`observability` is on in `frontend/wrangler.jsonc`, with query strings redacted), and `wrangler tail` follows them live.

## What is not here

Metrics and tracing. There is no `/metrics` endpoint and no trace propagation; the request id and `cf_ray` are the correlation that exists. OpenTelemetry is the vendor-neutral way in when it is time.

The `retrieval_logs` table is not a log in this sense. It stores each question, its retrieval trace and its answer in the database for the Admin pages, and it is governed by the database's backups rather than by anything on this page.
