# Project-note contract v1

Each project has one card, source-backed compiled notes and separate user-written notes. The repository id must match an entry under `repos` in the supplied workspace configuration; a display title does not locate a repository.

```text
vault/projects/<repo-id>/
  <repo-id>.md
  compiled/
    <Project> - <Topic>.md
  notes/
    <Project> - <Idea>.md
```

The product ships blank [templates](templates/project-notes/project-card.md) and [fictional examples](../examples/vault/projects/demo/demo.md). Real project notes remain in the ignored user vault. The [repo-map lint](repo-map-lint.md) reads frontmatter to resolve repository ids; the [source checker](source-checks.md) compares declared scope and baselines. [Link checks](link-checks.md) validate supported local navigation. The [Add Project skill](skills/add-project/SKILL.md) uses these contracts for draft-first imports, while [pending-review reports](pending-review.md) and [controlled note updates](note-updates.md) build on them. Full note-body schema validation is not enforced by a single tool.

## Common properties

Use YAML frontmatter with `title`, `type` and `repo`. Project-note types are `project`, `compiled` and `written`; `repo` is the stable configuration id. Outside `vault/projects/`, Brain's generated and scaffolded vault files also use `pending-review`, `project-index`, `vault-map`, `log` and `example`. Optional `created` and `updated` dates, when present, record when the note file itself was authored or edited (tools such as `refresh.py` never modify them, and they do not represent source verification). Keep file names distinct across projects by including the project name in topic titles. Links and references must identify the source rather than silently copying it.

## Project card

The card is the entry point: purpose, recorded status, entry points, links to compiled and written notes and the authoritative task location. Keep navigation short instead of copying every topic into the card. `task_source` names the one authoritative task location (see [Task authority](#task-authority)). `null` means it has not been selected; ask at import rather than inventing one. Do not maintain a duplicate checkbox list in the card.

A card may carry `source_paths`, `source_commit` and `verified_on` for source-derived claims. An unverified card is navigation/proposed context, not authority for factual claims. The blank card starts without a baseline.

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

Answering a question about open work means reading the authority, not the card. Lint rejects a list or an unknown form, a path that is absolute, uses `..`, globs or Git metadata, a `repo-file:` or `vault-note:` target that does not exist (symlinks do not count), and a task checklist inside the card. It does not read the tasks and does not judge whether they are current.

## Compiled notes

A compiled note has three additional properties:

| Property | Meaning |
|---|---|
| `source_paths` | Non-empty list of literal files/directories relative to the configured repository root; no glob syntax, absolute paths or traversal outside the repository |
| `source_commit` | Full commit object id resolved in that source repository during verification, or null before verification |
| `verified_on` | ISO date of actual source inspection, or null before verification |

The commit/date form one baseline: both are null initially and both are populated only after inspection. Never use the product repository's commit as evidence for an unrelated mapped repository. Source references in the body can point to a file/function/section and must agree with the declared scope.

A body states the flow or behavior, the evidence, and any code/document discrepancies or unresolved questions. Update source-backed content only within granted write authority. Do not advance a verification date just because a file was reformatted, a template was copied or a translation was produced.

These properties are inputs to the source checker, not a freshness result by themselves. A missing baseline means verification is unavailable. A source change is a review signal, not proof of semantic error. Committed history, working-tree changes and non-ignored untracked files within declared scope are checked by the [source checker](source-checks.md) and handled through the [Use Project Note skill](skills/use-project-note/SKILL.md).

## Written notes

Written notes preserve the developer's ideas, choices, questions and observations. They have no source-commit expiry rule. An agent may suggest edits or append with permission; it must not regenerate the user's writing as if it were compiled output. Label hypotheses and personal judgments and link to supporting sources where useful.

## Language and boundaries

Shared agent-facing templates and generated compiled knowledge use English. User-authored originals keep their language. A requested translation preserves meaning without a maintained paired file or a second task authority.

Add Project supplies an agent-guided import procedure, not an automatic importer. [Pending-review reports](pending-review.md) and [controlled note updates](note-updates.md) handle change detection and baseline refreshes; full note-body schema validation remains outside current tooling. Acceptance of this schema does not mark example notes or future imports as verified.
