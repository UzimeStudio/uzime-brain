---
name: save-note
description: Save a valuable synthesis, architectural decision, reusable pattern, or mistake lesson as a new written or wisdom note in the Brain vault after explicit draft approval. Supports supersedes, review_at, and validity rejected archival without silent deletion. Use when capturing durable knowledge or recording an outdated note as rejected.
argument-hint: "<topic, decision, pattern, or mistake>"
---

# Save note

Subject (given with the command, or taken from the request when started implicitly): $ARGUMENTS

Capture durable knowledge as a user-owned `written` note or cross-project `wisdom` note. Never write or edit any vault file until the user approves the exact draft. Do not use this skill to update source-backed `compiled` notes — use [update-project-note](../update-project-note/SKILL.md) instead.

## 1. Choose the note layer and location

Locate the active Brain vault (`brain.toml` v2 or `vault.toml` v1) and check for existing related notes so knowledge compounds instead of duplicating:

| Note kind | Frontmatter `type` | Default vault path |
|---|---|---|
| Project idea, observation, synthesis | `written` | `<vault>/projects/<repo-id>/notes/<Project> - <Topic>.md` |
| Architectural or design decision | `wisdom` | `<vault>/wisdom/decisions/<YYYY-MM-DD>-<slug>.md` |
| Reusable engineering pattern | `wisdom` | `<vault>/wisdom/patterns/<slug>.md` |
| Root cause / mistake lesson | `wisdom` | `<vault>/wisdom/mistakes/<YYYY-MM-DD>-<slug>.md` |

- Reuse `core/templates/wisdom/{decision,mistake,pattern}.md` (or `core/templates/project-notes/written-note.md`) when present in the Brain checkout.
- For `written` notes inside `projects/<repo-id>/notes/`, `repo` **must** match the stable repo id declared in `brain.toml` / `vault.toml`.
- Keep filenames portable (no OS-reserved characters, forward slashes in links) and distinct across projects.

## 2. Supported YAML frontmatter

```yaml
---
title: "Clear, searchable title"
type: wisdom          # written | wisdom
repo: "repo-id"       # required for project written notes; optional for wisdom
created: 2026-12-07   # ISO YYYY-MM-DD
tags: [architecture]  # optional list of non-empty strings
aliases: []           # optional list of alternative titles
validity: current     # current | rejected
supersedes:           # optional string or list of replaced note paths/titles
  - "wisdom/decisions/2026-01-10-old-choice.md"
review_at: 2027-06-01 # optional ISO YYYY-MM-DD revisit date for wiki-lint
---
```

When archiving a disproved, superseded, or abandoned note instead of deleting it, set:

```yaml
validity: rejected
rejected_reason: "Superseded by <new note>; explain briefly why."
rejected_at: 2026-12-07
```

**Never silently delete** an existing note to remove a wrong or outdated idea — archive it with `validity: rejected`, preserving institutional memory so the same mistake is not repeated.

## 3. Draft first (strict approval gate)

Keep notes short, pointer-first (`file:symbol` and commit SHAs rather than large code dumps), and honest:

- Separate verified facts (with source links) from hypotheses, trade-offs, and personal judgments.
- Never write secrets, tokens, credentials, private keys, or raw chat transcripts.
- Show the user **before writing**:
  1. Exact target file path (and whether it creates a new file or updates an existing one).
  2. Full proposed frontmatter and Markdown body.
  3. If `supersedes` names an earlier note, the proposed minimal diff on that earlier note (back-link or `validity: rejected` metadata).
  4. Optional one-line `Log.md` entry (`## [YYYY-MM-DD] decision | <subject>` or `update`).
- Ask for explicit approval. A prompt saying "save a note about X" or silence is **not** approval of the draft.

## 4. Write, log, and check

1. Only after approval, write the new note (never overwrite an existing file without a previewed diff and per-file consent).
2. If the user approved updating a superseded note, apply only the approved metadata/link change without rewriting the author's original reasoning.
3. If the vault has `Log.md` and the user approved logging, append one entry at the **end** of `Log.md` (never edit or remove earlier entries).
4. Run deterministic checks on the touched area when scripts are available and report any findings honestly:
   - `python <Brain>/core/scripts/links.py <vault>`
   - `python <Brain>/core/scripts/lint.py <config> <vault>/projects` (plus `--machines <machines.toml>` and `--wisdom <vault>/wisdom` when applicable)
   - When `<vault>/Projects.md` exists, optionally refresh it with `brain index` (or `python <Brain>/core/scripts/index.py <config> <vault>/projects <vault>/Projects.md`, adding `--machines <machines.toml>` on v2) so active/archived `Your notes` and `## Wisdom` counts stay current.
5. Return the saved path(s), metadata set (`supersedes`, `review_at`, `validity`), whether `Log.md` was appended, and check results.
