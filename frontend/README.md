# Frontend

Next.js App Router frontend for the RAG Finance application. Pages are thin server components around client components, and every data call goes from the browser straight to the FastAPI backend with the session cookie.

## Run

```bash
npm install
npm run dev
```

The frontend expects the FastAPI backend at `NEXT_PUBLIC_API_BASE_URL` (see `.env.example`). In development it falls back to `http://localhost:8000`.

## Environment

| Variable | When | Value |
|---|---|---|
| `NEXT_PUBLIC_API_BASE_URL` | Build time, inlined into the browser bundle | `http://localhost:8000` locally, `https://rag-api.weaveward.com` in production |
| `NEXT_PUBLIC_LOG_LEVEL` | Build time, optional | Browser log level: `debug`, `info`, `warn` or `error`. Defaults to `info` in production builds and `debug` otherwise |
| `LOG_LEVEL` | Run time on the server, optional | Same levels for server-side log lines |

A production build (`next build`, and therefore `npm run deploy`) fails when `NEXT_PUBLIC_API_BASE_URL` is unset, is not a URL, or is not https. Outside CI an http URL on `localhost`, `127.0.0.1` or `[::1]` is accepted, so the stack can still be built and run on one machine. Any CI job that runs `npm run build` sets it, for example to `https://rag-api.weaveward.com`.

OpenNext copies the values of the `.env*` files in this folder into the Worker bundle, so keep only public values there.

## Checks

```bash
npm run typecheck
npm run test
npm run lint        # ESLint with the Next.js rules
npm run lint:biome  # Biome with the standard settings, on the files that already follow the standard
npm run build
```

`biome.json` lists the files written to the shared standard (tabs, arrow functions, explicit return types, prefixed types, copy in message modules). Add a file to `files.includes` when it is converted, rather than reformatting the whole folder at once.

## Errors and logging

- User-facing copy for errors lives in `lib/messages/<feature>.ts`, never inline in components
- `lib/api/client.ts` turns every failure into an `ApiError`. A request that gets no response is reported as offline or as the server being unreachable, a 502, 503 or Cloudflare 52x as the service being unavailable, and a 422 lists the invalid fields. The API base URL and raw exception text are never shown
- Server errors (5xx) and failed chat streams show the request id as "Reference", taken from the error envelope, the SSE `error` event or the `X-Request-ID` response header, so it matches the API logs
- `app/error.tsx` and `app/global-error.tsx` catch rendering errors, show a fixed message with the error digest as the reference, and log the failure
- `lib/log/logger.ts` writes structured lines with level, event, service, version and env. On the server in production each line is one JSON object on stdout (Workers Logs on Cloudflare); in the browser and in development it is a readable console line. Secrets, emails, phone numbers and credentials inside URLs are redacted, and failures the user already sees as a message are logged at `debug` so polling cannot flood the console
- `instrumentation.ts` logs server-side request errors with the request id (`X-Request-ID` or Cloudflare's `cf-ray`), the route and the error digest

## Health and indexing

- `GET /health` answers `{"status":"ok","version":"<version>"}` with `Cache-Control: no-store`. The version is read from the root `package.json` at build time and is `dev` when that file is not available, as in the Docker build context
- This is a private, login-gated app: `public/robots.txt` disallows everything, every page sends `X-Robots-Tag: noindex, nofollow` (`next.config.ts`), static assets on Cloudflare get the same header from `public/_headers`, and the root layout adds a `noindex, nofollow` robots meta tag

## Deploy to Cloudflare Workers

The app runs on Cloudflare Workers through OpenNext (`wrangler.jsonc`, `open-next.config.ts`). The Worker is served only from the custom domain `rag.weaveward.com`: the `workers.dev` address and preview URLs are off, because the session cookie of `rag-api.weaveward.com` is only sent to a page on the same site. Prerendered pages are served from the Worker's static assets, so no R2 bucket or KV namespace is needed. Workers Logs are on, with query strings removed from the logged URLs.

Build the Worker on Linux or macOS, in WSL, or in CI. OpenNext 1.20 writes Windows paths into its server chunk table, so a Worker built on Windows answers 500 on every server-rendered route; `open-next.config.ts` therefore stops a Windows build with an explanation.

From a terminal (WSL, Linux or macOS):

```bash
npx wrangler login
NEXT_PUBLIC_API_BASE_URL=https://rag-api.weaveward.com npm run preview   # local Workers runtime on http://localhost:8787
NEXT_PUBLIC_API_BASE_URL=https://rag-api.weaveward.com npm run deploy
curl -fsS https://rag.weaveward.com/health
```

`npm run upload` builds and uploads a new version without deploying it, for a gradual rollout from the dashboard.

With Cloudflare Workers Builds, connect the repository and set:

- Root directory: `frontend`
- Build command: `npx opennextjs-cloudflare build`
- Deploy command: `npx opennextjs-cloudflare deploy`
- Build variable: `NEXT_PUBLIC_API_BASE_URL=https://rag-api.weaveward.com`

The API must list `https://rag.weaveward.com` in `CORS_ORIGINS`. See `docs/operations/deployment.md` for the API host, the tunnel and the zone settings.

## Docker

`next.config.ts` sets `output: "standalone"`, which the `Dockerfile` copies into a small Node.js image. Pass `NEXT_PUBLIC_API_BASE_URL` as a build argument; the image serves the app on port 3000.
