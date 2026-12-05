## Type

<!-- one: new feat | refactor | fix | chore -->

- [ ] New feature / Refactor / Bug fix / Chore

## Summary

<!-- One short paragraph: what this PR does and why. Keep it concise; this is what appears in reports. -->

## Changelog

<!-- Human-readable, one verb-leading bullet per line, no closing full stop. No implementation detail. For reporting. -->

- Added ...
- Refactored ...
- Fixed ...

## Migration / Env

<!-- Schema, env vars, or infra changes required. Write "None" if not applicable. -->

- [ ] Alembic migration in `backend/migrations/versions`
  - [ ] It is additive, or it is the contract phase of an expand and contract whose expand phase is already deployed (see [expand and contract](../docs/operations/deployment.md#expand-and-contract))
- [ ] New or renamed env vars (documented in `.env.example`, and in `docs/operations/deployment.md` when production needs them)
- [ ] Infra / config change (Docker, Cloudflare, DigitalOcean)
- [ ] None

Notes: ...

## Breaking Changes / Feature Impact

<!-- Behavior that changes for existing users/callers, or a new capability unlocked. Write "None" if not applicable. -->

- None

## Version

<!-- Every PR bumps the root package.json version: patch for fix/chore/docs, minor for feature/refactor, major for breaking. It is what /health serves on the API and the web. -->

- [ ] Root `package.json` version bumped: `0.0.0` -> `0.0.0`

## Verification

- [ ] `python -m ruff check .` passes
- [ ] `python -m pytest backend/tests/unit -q` passes
- [ ] `python -m pytest backend/tests/integration -q` passes against `ragfinance_test` (when the change touches the database)
- [ ] `npm --prefix frontend run typecheck` passes
- [ ] `npm --prefix frontend run lint` and `npm --prefix frontend run lint:biome` pass
- [ ] `npm --prefix frontend test` passes
- [ ] `npm --prefix frontend run build` passes
- [ ] No em dash in the diff, and new log lines and error messages follow [logging.md](../docs/operations/logging.md)

## Follow-up

<!-- Anything intentionally out of scope. Write "None" if not applicable. -->
