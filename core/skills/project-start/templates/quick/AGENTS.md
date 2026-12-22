# AGENTS.md — PROJECT_NAME

PROJECT_SUMMARY

## Working rules

Language: chat=CHAT_LANGUAGE · docs=DOCS_LANGUAGE — headings, field names and Status values stay English.
Commits and branches: COMMIT_RULE
Small direct changes: TRIVIAL_POLICY

1. Inspect live files before proposing edits; state facts, assumptions and recommendations separately.
2. Start features with `/build-feature` (sizing Trivial, Small or Large / `SA-n`), review changes independently with `/brain-review`, and start defects from a failing reproduction test with `/fix-bug`. In Codex the same skills start with `$`.
3. Touching any Sensitive area (`SA-n`) listed in [docs/architecture.md](docs/architecture.md) requires an upfront plan approval before writing code and an independent review before shipping.
4. Done means the verification command exits `0`; never weaken, skip or delete a test to reach green.
5. Keep active feature specs in `specs/active/`, move shipped specs to `specs/done/`, and track queued work in [specs/backlog.md](specs/backlog.md).

## Project map

| What | Where |
|---|---|
| Stack, boundaries, rules, sensitive areas, traps | [docs/architecture.md](docs/architecture.md) |
| Task authority and open backlog (`B-n`) | [specs/backlog.md](specs/backlog.md) |

Verification command: `VERIFY_COMMAND`
