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

The product ships blank [templates](templates/project-notes/project-card.md) and [fictional examples](../examples/vault/projects/demo/demo.md). Real project notes remain in the ignored user vault. The [repo-map lint](repo-map-lint.md) reads frontmatter to resolve repository ids; the [source checker](source-checks.md) compares declared scope and baselines. [Link checks](link-checks.md) validate supported local navigation. The [Add Project skill](skills/add-project/SKILL.md) uses these contracts for draft-first imports. Full schema validation remains later work.

## Common properties

Use YAML frontmatter with `title`, `type` and `repo`. Types are `project`, `compiled` and `written`; `repo` is the stable configuration id. `created` and `updated`, when present, describe the note itself, not source verification. Keep file names distinct across projects by including the project name in topic titles. Links and references must identify the source rather than silently copying it.

## Project card

The card is the entry point: purpose, recorded status, entry points, links to compiled and written notes and the authoritative task location. Keep navigation short instead of copying every topic into the card. `task_source: null` means the task authority has not been selected; ask at import rather than inventing one. Future P2-9 chooses the source of truth; do not maintain a duplicate checkbox list here.

A card may carry `source_paths`, `source_commit` and `verified_on` for source-derived claims. An unverified card is navigation/proposed context, not authority for factual claims. The blank card starts without a baseline.

## Compiled notes

A compiled note has three additional properties:

| Property | Meaning |
|---|---|
| `source_paths` | Non-empty list of literal files/directories relative to the configured repository root; no glob syntax, absolute paths or traversal outside the repository |
| `source_commit` | Full commit object id resolved in that source repository during verification, or null before verification |
| `verified_on` | ISO date of actual source inspection, or null before verification |

The commit/date form one baseline: both are null initially and both are populated only after inspection. Never use the product repository's commit as evidence for an unrelated mapped repository. Source references in the body can point to a file/function/section and must agree with the declared scope.

A body states the flow or behavior, the evidence, and any code/document discrepancies or unresolved questions. Update source-backed content only within granted write authority. Do not advance a verification date just because a file was reformatted, a template was copied or a translation was produced.

These properties are inputs to the source checker, not a freshness result by themselves. A missing baseline means verification is unavailable. A source change is a review signal, not proof of semantic error. Relevant working-tree changes and untracked dependencies remain considerations for P2-3/P2-6.

## Written notes

Written notes preserve the developer's ideas, choices, questions and observations. They have no source-commit expiry rule. An agent may suggest edits or append with permission; it must not regenerate the user's writing as if it were compiled output. Label hypotheses and personal judgments and link to supporting sources where useful.

## Language and boundaries

Shared agent-facing templates and generated compiled knowledge use English. User-authored originals keep their language. A requested translation preserves meaning without a maintained paired file or a second task authority.

Add Project supplies an agent-guided import procedure, not an automatic importer. Full note-schema validation, review reports and controlled updates remain later roadmap tasks. Acceptance of this schema does not mark example notes or future imports as verified.
