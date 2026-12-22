# Project-note contract (v1 and v2)

Brain organizes vault memory into three distinct layers:

1. **Source-backed project memory** (`type: project`, `type: compiled`): project cards, single-repo compiled notes, and cross-repo contract notes tied to explicit Git baselines.
2. **Developer-authored notes & session state** (`type: written`, `type: savepoint`): human ideas, observations, questions, and short handoff savepoints without code-based expiry rules.
3. **Durable wisdom** (`type: wisdom` under `vault/wisdom/`): reusable architectural decisions, mistake postmortems, and engineering patterns across projects. Unbacked wisdom notes have no source-expiry rule; a wisdom note may optionally attach `source_paths` or `sources` when it depends directly on specific source files.

Repository ids must match an entry declared or mapped in the supplied configuration (`vault.toml` or `brain.toml` + `machines.toml`); a display title does not locate a repository.

```text
vault/
  projects/<repo-id>/
    <repo-id>.md
    compiled/
      <Project> - <Topic>.md
    notes/
      <Project> - <Idea>.md
    savepoints/
      YYYY-MM-DD-<slug>.md
  projects/contracts/
    <Contract>.md
  wisdom/
    decisions/
      <Decision>.md
    patterns/
      <Pattern>.md
    mistakes/
      <Mistake>.md
```

The product ships blank project-note [templates](templates/project-notes/project-card.md), wisdom templates under `core/templates/wisdom/` ([decision](templates/wisdom/decision.md), [mistake](templates/wisdom/mistake.md), [pattern](templates/wisdom/pattern.md)), and [fictional examples](../examples/vault/projects/demo/demo.md). Real project notes remain in the user-owned vault. The [repo-map lint](repo-map-lint.md) reads frontmatter to resolve repository ids (with optional `--wisdom PATH` and `--machines PATH`); the [source checker](source-checks.md) compares declared scope and baselines. [Link checks](link-checks.md) validate supported local navigation. The [Add Project skill](skills/add-project/SKILL.md) uses these contracts for draft-first imports, while [pending-review reports](pending-review.md) and [controlled note updates](note-updates.md) build on them. Full note-body schema validation is not enforced by a single tool.

## Common properties

Use YAML frontmatter with `title` and `type`, plus `repo` for single-repo notes or `sources` for cross-repo contract notes. Supported note types checked by `lint.py` and `sources.py` are `project`, `compiled`, `written`, `savepoint` and `wisdom`. `savepoint` and `wisdom` notes may omit `repo` when they apply across repositories or to the vault as a whole. Outside `vault/projects/` and `vault/wisdom/`, Brain's generated and scaffolded vault files also use `pending-review`, `project-index`, `vault-map`, `log` and `example`. Optional `created` and `updated` dates, when present, record when the note file itself was authored or edited (tools such as `refresh.py` never modify them, and they do not represent source verification). Keep file names distinct across projects by including the project name in topic titles. Links and references must identify the source rather than silently copying it.

## Optional v2 lifecycle and discovery metadata

Any note may include these optional frontmatter fields; when present, `core/scripts/lint.py` validates them:

| Property | Contract |
|---|---|
| `validity` | `"current"` or `"rejected"` |
| `rejected_reason` | Non-empty string; required when `validity` is `"rejected"`, rejected otherwise (unless `null`) |
| `rejected_at` | Valid ISO calendar date `YYYY-MM-DD`; required when `validity` is `"rejected"`, rejected otherwise (unless `null`) |
| `review_at` | Optional valid ISO calendar date `YYYY-MM-DD` (or `null`) marking a reminder date for human review; active notes (`validity != "rejected"`) with `review_at <= today` surface in `lint.py` and `review.py` |
| `supersedes` | Optional non-empty string or non-empty list of non-empty strings (or `null`) identifying replaced note(s); `lint.py` flags missing local note targets and `supersedes` cycles, and reports active notes superseded by another current note |
| `aliases` | Optional list of non-empty strings (may be empty `[]`) |
| `tags` | Optional list of non-empty strings (may be empty `[]`) |

## Project card

The card is the entry point: purpose, recorded status, entry points, links to compiled and written notes and the authoritative task location. Keep navigation short instead of copying every topic into the card. `task_source` names the one authoritative task location (see [Task authority](#task-authority)). `null` means it has not been selected; ask at import rather than inventing one. Do not maintain a duplicate checkbox list in the card.

A card may carry `source_paths`, `source_commit` and `verified_on` for source-derived claims. An unverified card is navigation/proposed context, not authority for factual claims. The blank card starts without a baseline. Project cards use single-repo fields, not multi-repo `sources`.

## Task authority

A project has one place where its tasks live. The card links to it and never copies its tasks; every other note refers to the card's `task_source` instead of keeping a second list. `task_source` holds a single string:

| Value | Meaning |
|---|---|
| `null` | Not selected yet. Ask at import; do not guess |
| `"none"` | Decided: the project has no authoritative task list (literal string, distinct from YAML `null`) |
| `"issues:<https URL>"` | The repository's issue tracker |
| `"repo-file:<path>"` | A literal file in the mapped repository, relative to its root, for example a roadmap or task file the project already keeps |
| `"vault-note:notes/<name>.md"` | A developer-written note in the project's `notes/` folder, for projects with no tracker or task file |

Suggested default when nothing else exists: the vault note. A project that already keeps tasks in its repository or tracker keeps them there. Brain never creates a tracker or edits the source repository to hold tasks. A vault note is a written note: the developer owns it, and an agent adds tasks only with permission.

Answering a question about open work means reading the authority, not the card. Lint rejects a list or an unknown form, a path that is absolute, uses `..`, globs or Git metadata, a `repo-file:` or `vault-note:` target that does not exist (symlinks do not count; `repo-file:` existence is deferred when the repository is declared in `brain.toml` but unmapped on the current machine), and a task checklist inside the card. It does not read the tasks and does not judge whether they are current.

## Compiled notes (single-repo)

All `type: compiled` notes must live exclusively inside `projects/<repo-id>/compiled/` or `projects/contracts/` (for shared cross-repo contracts), and every note inside `projects/<repo-id>/compiled/` or `projects/contracts/` must declare `type: compiled` (`lint.py` rejects `compiled` notes placed elsewhere under `projects/`, `wisdom/`, or the vault root). The legacy/typo key `source_files` is rejected; every `type: compiled` note must declare either a non-empty `source_paths` list (single-repo) or a non-empty `sources` list (cross-repo).

A single-repo compiled note has three additional properties:

| Property | Meaning |
|---|---|
| `source_paths` | Non-empty list of literal files/directories relative to the configured repository root; no glob syntax, absolute paths or traversal outside the repository |
| `source_commit` | Full commit object id resolved in that source repository during verification, or null before verification |
| `verified_on` | ISO date of actual source inspection, or null before verification |

The commit/date form one baseline: both are null initially and both are populated only after inspection. Never use the product repository's commit as evidence for an unrelated mapped repository. Source references in the body can point to a file/function/section and must agree with the declared scope.

## Cross-repo contract notes (`sources`)

A `compiled` note (typically placed under `projects/contracts/<Contract>.md` or `projects/<repo-id>/compiled/`) or source-backed `wisdom` note that documents an interface spanning multiple repositories replaces `source_paths`, `source_commit` and `verified_on` with a non-empty `sources` list. Mixing `sources` with `source_paths` or `source_commit` is rejected as ambiguous.

Each item in `sources` is a mapping with a unique `repo` id within that note:

| Property | Meaning |
|---|---|
| `repo` | Stable repository id from the configuration; duplicates inside one note are rejected for deterministic baseline refresh |
| `paths` | Non-empty list of literal POSIX paths relative to that repository's root |
| `commit` | Full 40- or 64-character hex commit id from that repository (all-digit SHAs are preserved as strings) |
| `verified_on` | ISO inspection date `YYYY-MM-DD` for that repository's baseline |

A body states the flow or behavior, the evidence, and any code/document discrepancies or unresolved questions. Update source-backed content only within granted write authority. Do not advance a verification date just because a file was reformatted, a template was copied or a translation was produced.

These properties are inputs to the source checker, not a freshness result by themselves. A missing baseline or an unmapped repository means verification is unavailable. A source change is a review signal, not proof of semantic error. Committed history, working-tree changes and non-ignored untracked files within declared scope are checked by the [source checker](source-checks.md) and handled through the [Use Project Note skill](skills/use-project-note/SKILL.md).

## Written notes, savepoints, and wisdom notes

- **Written notes** (`type: written`) preserve the developer's ideas, choices, questions and observations. They have no source-commit expiry rule. An agent may suggest edits or append with permission; it must not regenerate the user's writing as if it were compiled output.
- **Savepoint notes** (`type: savepoint`) capture session checkpoints and handoff state. They have no source-commit expiry rule.
- **Wisdom notes** (`type: wisdom`) capture durable lessons — decisions, mistakes to avoid, and reusable patterns — typically under `vault/wisdom/`. When neither `source_paths` nor `sources` is declared, they have no source-commit expiry rule; when a wisdom note does declare `source_paths` or `sources`, the source checker inspects it like a compiled note.

Label hypotheses and personal judgments and link to supporting sources where useful.

## Language and boundaries

Shared agent-facing templates and generated compiled knowledge use English. User-authored originals keep their language. A requested translation preserves meaning without a maintained paired file or a second task authority.

Add Project supplies an agent-guided import procedure, not an automatic importer. [Pending-review reports](pending-review.md) and [controlled note updates](note-updates.md) handle change detection and baseline refreshes; full note-body schema validation remains outside current tooling. Acceptance of this schema does not mark example notes or future imports as verified.
