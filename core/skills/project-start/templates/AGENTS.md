# AGENTS.md — PROJECT_NAME

PROJECT_SUMMARY

## Working mode

Mode: MODE — the process and its gates are in [docs/process.md](docs/process.md).
Start new behavior with `/new-feature` (lite) or `/feature-analyze` (strict); change existing behavior with `/change-request`; repair a defect with `/fix-bug`. In Codex the same skills start with `$`.
Language: chat=CHAT_LANGUAGE · docs=DOCS_LANGUAGE — headings, field names and Status values stay English.

## Rules that always hold

1. Code starts only from a spec: open one in `specs/active/` first. The exceptions are a small change under [docs/git.md](docs/git.md) and a defect, which starts from a failing test ([docs/process.md](docs/process.md), Defects).
2. Before the first line of code for a spec, a person signs off its plan.
3. Whoever produced a change does not review or verify it.
4. Done means the verification command is green and every acceptance criterion points to its proof.
5. Tests are never weakened, skipped or deleted to reach green.
6. Every question, option or finding carries a recommendation and its reason; nothing changes until it is approved.
7. Shipped specs in `specs/done/` are not edited; a later change gets its own spec.
8. On ambiguity, or when documents and code disagree, stop and ask ([docs/process.md](docs/process.md), When things go wrong).

## Where things live

| What | Where |
|---|---|
| Product, goal, first release | [docs/product.md](docs/product.md) |
| Terms, business rules, sensitive areas | [docs/domain.md](docs/domain.md) |
| Architecture and module boundaries | [docs/architecture.md](docs/architecture.md) |
| Conventions and known traps | [docs/conventions.md](docs/conventions.md) |
| Testing and the verification command | [docs/testing.md](docs/testing.md) |
| Security | [docs/security.md](docs/security.md) |
| Branches, commits, small changes | [docs/git.md](docs/git.md) |
| Roadmap and implementation approach | [docs/roadmap.md](docs/roadmap.md), [docs/implementation-plan.md](docs/implementation-plan.md) |
| Decisions | [docs/decisions/](docs/decisions/README.md) |
| Specs, plans, backlog | [specs/](specs/README.md) |

Verification command: `VERIFY_COMMAND`
