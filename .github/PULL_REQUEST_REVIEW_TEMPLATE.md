## Severity Legend

- **P0**: Blocker, must fix before merge
- **P1**: High, fix or explicitly track before merge
- **P2**: Medium, fix in this PR or a quick follow-up
- **P3**: Low, optional cleanup

Keep all four sections. Replace example rows, order findings P0 to P3, and write "None." if empty. Scope is `This PR` for changes introduced here or `Existing feature` for pre-existing behavior.

## 1. Functional

Check correctness, changelog coverage, security, performance, and tests. Check that logs stay structured and redacted, and that no client response carries raw exception text, provider bodies, SQL or internal URLs.

| Severity | Scope | File | Finding | Fix |
|----------|-------|------|---------|-----|
| P1 | This PR | `path:line` | ... | ... |

## 2. Clean Code

Follow the conventions in `AGENTS.md` (Python, TypeScript, logging and error policy); use clean code best practices where no repo rule applies.

| Severity | Scope | File | Finding | Fix |
|----------|-------|------|---------|-----|
| P3 | Existing feature | `path:line` | ... | ... |

## 3. Feature Suggestions

Non-blocking ideas for UX, accessibility, and feature gaps.

| Scope | Suggestion | Why |
|-------|------------|-----|
| This PR | ... | ... |

## 4. Confirmation

List each change, its intent, and its risk / impact. Check only confirmed changes; leave unintended changes or unresolved risks unchecked.

- [x] 1. `path:line`: ...; Intent: ...; Risk / impact: ...
- [x] 2. `path:line`: ...; Intent: ...; Risk / impact: ...
- [x] 3. `path:line`: ...; Intent: ...; Risk / impact: ...
