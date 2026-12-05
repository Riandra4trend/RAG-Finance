# Deployment

## Topology

| Part | Runs on | Address |
|---|---|---|
| Web app (Next.js through OpenNext) | Cloudflare Workers | `https://rag.weaveward.com` |
| API (FastAPI, uvicorn) | A DigitalOcean Droplet, Docker Compose (`docker-compose.prod.yml`) | `https://rag-api.weaveward.com`, through a Cloudflare Tunnel |
| Database (PostgreSQL 17 with pgvector) | The same Droplet, a container with a named volume | Not reachable from outside the Droplet |

```
browser --> https://rag.weaveward.com -----> Cloudflare Worker (pages and static assets)
browser --> https://rag-api.weaveward.com -> Cloudflare edge --> Tunnel --> cloudflared --> backend:8000 --> db:5432
```

The browser talks to the API directly: pages are rendered by the Worker, and every data call is a `fetch` from the browser to `rag-api.weaveward.com` with the session cookie. The Worker never proxies API traffic, so the streamed chat answers do not pass through it.

The API cannot run on Workers, and Cloudflare Containers are not a good fit either. It needs PostgreSQL with pgvector, writes to local disk (`STORAGE_DIR`, the fastembed model cache, `lexeme_df.json`), runs ingestion jobs that last hours inside one long-lived process (with a heartbeat, a one-active-job lock and in-process rate limiters), and applies the migrations every time it starts. A container that sleeps when idle and loses its disk on every deploy breaks all of that. A Droplet keeps one process and one disk, and the tunnel means it needs no open inbound port at all.

## One site, two hosts: the session cookie

The API sets the session cookie on login: `HttpOnly`, `SameSite=Lax`, `Secure` in production, with no `Domain` attribute, so it belongs to `rag-api.weaveward.com` alone. The browser sends it with the web app's `fetch` calls because both hosts are under the registrable domain `weaveward.com`, which makes them the same site.

- Do not add a cookie domain such as `.weaveward.com`. It would send the session to every host in the zone, the public company site included, and the web app never reads the cookie anyway
- Serve the web app from `rag.weaveward.com` only. On a `*.workers.dev` address it is a different site, the cookie is not sent, and sign-in loops back to the login page
- `CORS_ORIGINS` lists the exact web origin, `https://rag.weaveward.com`: scheme and host, no path, no trailing slash. The API answers credentialed requests from that origin and no other

## Web app on Cloudflare Workers

`frontend/wrangler.jsonc` describes the Worker (`rag-finance-web`) and `frontend/open-next.config.ts` tells OpenNext how to turn the Next.js build into it, with prerendered pages served from the static assets.

```sh
npm --prefix frontend exec -- wrangler login   # once, in a browser signed in to the Cloudflare account that owns weaveward.com
make web-preview                               # the Worker build, served locally by wrangler on http://localhost:8787
make web-deploy                                # builds against https://rag-api.weaveward.com and deploys
```

Run these from WSL, macOS or Linux. The Worker cannot be built on Windows: OpenNext writes Windows paths into its server chunk table, so every server-rendered route would answer 500, and `frontend/open-next.config.ts` refuses to start the build there. The other way is Cloudflare Workers Builds, which builds from the repository on Cloudflare: connect the GitHub repository to the `rag-finance-web` Worker in the dashboard, with root directory `frontend`, build command `npx opennextjs-cloudflare build`, deploy command `npx opennextjs-cloudflare deploy`, production branch `main`, and the build variable `NEXT_PUBLIC_API_BASE_URL=https://rag-api.weaveward.com`. A local preview that calls a local API needs `http://localhost:8787` in that API's `CORS_ORIGINS`.

1. `NEXT_PUBLIC_API_BASE_URL` has to be present when the app is built, because Next.js inlines it into the browser bundle; a Worker runtime variable is too late. `make web-deploy` sets it to `https://rag-api.weaveward.com`, so a `frontend/.env.local` that points at `localhost` cannot leak into the production bundle. A production build stops with an explanation when the value is missing or not a URL, and, in CI (`CI` or `WORKERS_CI` set), when it is not `https`; outside CI an `http://localhost` address is accepted for a local full-stack run
2. Run the first deploy from an interactive terminal and check the DNS records of `rag.weaveward.com` before it. Without a terminal, wrangler replaces a conflicting DNS record or custom domain without asking. A deploy from CI uses `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` instead of the login
3. The custom domain `rag.weaveward.com` is the only route: `workers_dev` and `preview_urls` are off, which keeps a second, cookie-less copy of the app off the internet
4. `observability` is on, so the Worker's log lines are kept in Workers Logs in the dashboard, with query strings redacted; `wrangler tail` follows them live

The web app is private, so it is never indexed. `frontend/public/robots.txt` disallows everything, and every response carries `X-Robots-Tag: noindex, nofollow`: the pages through the headers in `frontend/next.config.ts`, the static files through `frontend/public/_headers`. The API does the same on its own host: `GET /robots.txt` disallows everything and every response carries the same header. The zone `weaveward.com` allows AI crawlers for the public company site; that setting is zone-wide, so these two hosts rely on their own answers. A response header transform rule in the Cloudflare dashboard (Rules, Transform Rules, modify response header) that sets `X-Robots-Tag: noindex, nofollow` when `http.host in {"rag.weaveward.com" "rag-api.weaveward.com"}` adds a second layer that holds even if an application header is lost in a later change.

The Workers Free plan allows 10 ms of CPU per request. The pages here are thin shells around client components, but if Cloudflare reports error 1102, move the account to Workers Paid.

## API on a DigitalOcean Droplet

### Provision the host

1. Create a Droplet with Ubuntu 24.04 LTS, 2 vCPU and 4 GB of memory at least (8 GB when `EMBEDDING_PROVIDER=fastembed` embeds documents on the same machine), plus a block storage volume for Docker's data if the corpus is large
2. Install Docker Engine with the Compose plugin, create a non-root user for deployments, and allow only SSH in the DigitalOcean firewall. The tunnel is an outbound connection, so ports 80, 443, 8000 and 5432 stay closed
3. Clone the repository as that user

### Create the tunnel

1. In the Cloudflare dashboard, open Zero Trust, then Networks, then Tunnels, and create a `cloudflared` tunnel named `rag-finance`
2. Copy the tunnel token from the install command it shows; it goes into `CLOUDFLARE_TUNNEL_TOKEN`
3. Add a public hostname to the tunnel: `rag-api.weaveward.com`, service type `HTTP`, URL `backend:8000`. `cloudflared` runs in the same Compose network as the API, so the service name resolves. Cloudflare creates the proxied DNS record itself

### Configure and start

Create `.env.production` next to `docker-compose.prod.yml`, readable only by the deploy user (`chmod 600 .env.production`). It is ignored by git and by the Docker build context. Compose reads it twice: to fill in `docker-compose.prod.yml`, and as the API container's environment. The minimum, with every other setting at its default (the full list is under Production environment below):

```sh
SECRET_KEY=<python -c "import secrets; print(secrets.token_urlsafe(48))">
AUTH_ENABLED=true
CORS_ORIGINS=https://rag.weaveward.com
OPENROUTER_SITE_URL=https://rag.weaveward.com
BOOTSTRAP_ADMIN_EMAIL=<the first administrator>
BOOTSTRAP_ADMIN_PASSWORD=<removed again after the first start>
POSTGRES_PASSWORD=<openssl rand -hex 32>
CLOUDFLARE_TUNNEL_TOKEN=<from the tunnel>
EMBEDDING_PROVIDER=openrouter
EMBEDDING_MODEL=qwen/qwen3-embedding-0.6b
EMBEDDING_DIMENSION=1024
OPENROUTER_API_KEY=<the embedding key>
```

```sh
make prod-config        # validates docker-compose.prod.yml against .env.production
make prod-up            # builds the API image tagged with the package.json version and starts db, backend, cloudflared
curl -fsS http://127.0.0.1:8000/health            # on the Droplet
curl -fsS https://rag-api.weaveward.com/health    # through the tunnel
```

The API applies the Alembic migrations each time its container starts, then serves. The first administrator comes from `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD` when the users table is empty; remove the password from `.env.production` after the first start, or create the administrator interactively with `make prod-admin EMAIL=you@example.com` instead. Chat model API keys are added afterwards in the app, under Settings, and are stored encrypted with a key derived from `SECRET_KEY`.

### Ingestion and schedules

Build the corpus from Admin, Vector DB in the app, or from the host:

```sh
docker compose -f docker-compose.prod.yml --env-file .env.production exec backend python -m backend.scripts.ingest initialize
```

Schedule `python -m backend.scripts.ingest update` nightly and `update --full-scan` weekly with the deploy user's crontab, through the same `docker compose ... exec backend` prefix. Run one ingestion at a time: the limiter that paces the embedding provider is per process.

### App Platform instead of a Droplet

App Platform can run the API image from `backend/Dockerfile` with DigitalOcean Managed PostgreSQL 17 (enable the `vector` extension, and add `sslmode=require` to `DATABASE_URL`). Its containers have no persistent disk, though: stored downloads, uploads, the fastembed model cache and `lexeme_df.json` are lost on every deploy, so set `STORAGE_RETAIN_DOWNLOADS=false` and prefer an embedding API to fastembed. `cloudflared` can then run as a worker component with the same token, with the public hostname pointing at the API component's internal address. Until storage moves to object storage, the Droplet is the supported path.

## Production environment

These are the variables production sets. Every other variable in `.env.example` keeps its default unless tuning calls for a change.

| Variable | Value | Notes |
|---|---|---|
| `APP_ENV` | `production` | Set by `docker-compose.prod.yml`. Turns on the start-up safety checks, the `Secure` cookie and JSON logs, and hides `/docs` |
| `APP_VERSION` | The root `package.json` version | Set by `make prod-up`. Served at `/health` and used as the image tag |
| `SECRET_KEY` | 32 or more random characters | Signs sessions and derives the key that encrypts the LLM API keys stored in the database. Changing it signs everyone out and makes the stored keys unreadable. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `AUTH_ENABLED` | `true` | The API refuses to start in production without it |
| `BOOTSTRAP_ADMIN_EMAIL`, `BOOTSTRAP_ADMIN_PASSWORD` | The first administrator | Used only while the users table is empty |
| `CORS_ORIGINS` | `https://rag.weaveward.com` | The exact web origin |
| `POSTGRES_PASSWORD` | A long random value | Read by Compose for the database and for `DATABASE_URL`. Keep it URL-safe, for example `openssl rand -hex 32` |
| `POSTGRES_USER`, `POSTGRES_DB` | Optional | Default `ragfinance` |
| `CLOUDFLARE_TUNNEL_TOKEN` | The tunnel token | Read by Compose for `cloudflared` |
| `FORWARDED_ALLOW_IPS` | Optional | Default `172.30.0.0/24`, the Compose network, so uvicorn takes the client address from `X-Forwarded-For` only when the request came through `cloudflared`. Without it, every visitor shares the tunnel's address and the per-address login limit throttles them together |
| `LOG_LEVEL` | Optional | `INFO` when unset in production. See [logging.md](logging.md) |
| `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSION` | As indexed | Must match the vectors in the database; changing them needs a re-index |
| `OPENROUTER_API_KEY`, `GEMINI_API_KEY` or `EMBEDDING_API_KEY` | The embedding provider's key | Only for embeddings; chat keys live in Settings |
| `OPENROUTER_SITE_URL` | `https://rag.weaveward.com` | Sent to OpenRouter as the calling site |
| `RATE_LIMIT_CHAT_PER_MINUTE`, `RATE_LIMIT_LOGIN_PER_MINUTE` | Optional | Per user for chat, per client address for login |
| `MAX_UPLOAD_MB` | Optional, at most 100 | Cloudflare refuses request bodies above 100 MB on the Free and Pro plans |

`DATABASE_URL`, `STORAGE_DIR` and `EMBEDDING_CACHE_DIR` are set by `docker-compose.prod.yml` and point inside the Compose network and the `backend_data` volume, so values copied from `.env.example` are overridden. The web app has one variable of its own, `NEXT_PUBLIC_API_BASE_URL=https://rag-api.weaveward.com`, needed at build time.

## Cloudflare in front of the API

- **The 100 second limit.** Cloudflare closes a proxied request with HTTP 524 when the origin sends nothing for 100 seconds, and that limit cannot be raised below the Enterprise plan. The chat stream can be silent for longer while a model stalls and the router falls back to another one (`LLM_FIRST_TOKEN_TIMEOUT_SECONDS` is 60 by default), so the API writes an SSE comment line, `: keep-alive`, after every 15 seconds of silence while a stream is open (`SSE_KEEP_ALIVE_SECONDS` in `backend/api/routes/chat.py`); browsers ignore it, and Cloudflare sees bytes. Requests that are not streamed, such as `POST /api/chat` and the admin RAG debugger, must answer within 100 seconds; the web app uses the streaming endpoint for chat
- **Buffering.** The stream is sent with `Cache-Control: no-cache, no-transform` and `X-Accel-Buffering: no`, and Cloudflare passes `text/event-stream` through as it arrives
- **Caching.** Add a cache rule that bypasses the cache for `rag-api.weaveward.com`. Cloudflare does not cache JSON by default, but the rule makes it explicit for the session-bearing responses
- **Request size.** 100 MB on the Free and Pro plans, above the default `MAX_UPLOAD_MB=50`
- **Bot Fight Mode.** When it is on for the zone it can challenge clients that are not browsers, such as an uptime monitor calling `/health`, and on the Free plan it cannot be skipped per host

## Probes

| Probe | Endpoint | Meaning |
|---|---|---|
| API liveness | `GET https://rag-api.weaveward.com/health` | The process answers, with its version and environment. It probes nothing; the Docker `HEALTHCHECK` uses it |
| API readiness | `GET https://rag-api.weaveward.com/health/ready` | The database answers. It returns 503 with a fixed message when it does not, and the cause goes to the logs |
| Web | `GET https://rag.weaveward.com/health` | The Worker answers, with the version it was built from |

Point an uptime monitor at the API's `/health/ready`. The web and API versions differing means the two were deployed out of step.

## Releases and rollback

Every change bumps the root `package.json` version, and `make prod-up` builds the API image as `rag-finance-backend:<version>` and passes the same value as `APP_VERSION`, so `/health` names the build that is running. To deploy, pull the release on the Droplet and run `make prod-up`. To roll back, check out the previous release and run `make prod-up` again, or start the previous image that is still on the host:

```sh
APP_VERSION=<previous version> docker compose -f docker-compose.prod.yml --env-file .env.production up -d backend
```

The web app is deployed separately with `make web-deploy`, and rolled back from the Worker's deployments in the Cloudflare dashboard or with `npm --prefix frontend exec -- wrangler rollback`.

## Expand and contract

The migrations run when the API container starts, and a rollback starts the older code against the newer schema. A migration may therefore never break the code that ran before it. Split a breaking change across two releases: the first adds the new column or table (nullable or with a default) and writes to both shapes, and the second removes the old one once nothing reads it. Renaming a column is never one migration, and neither is tightening a column to `NOT NULL`. Adding a table, an index or a nullable column is safe in one release.

## Backups

The `pgdata` volume holds the users, conversations, feedback, retrieval logs and the encrypted LLM keys, which cannot be recreated, next to the index, which can be rebuilt from the official sources at the cost of a full crawl. Turn on Droplet backups, and take a nightly `pg_dump` to storage outside the Droplet:

```sh
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T db pg_dump -U ragfinance -Fc ragfinance > ragfinance-$(date +%F).dump
```

A backup that has never been restored is not yet a backup: restore one into a scratch database before relying on it.
