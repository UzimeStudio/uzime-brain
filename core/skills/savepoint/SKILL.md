---
name: savepoint
description: Create a portable, draft-approved savepoint note when pausing work or handing off to a focused next task across Claude Code, Codex, Cursor, OpenCode, or Pi.
---

# Savepoint

Write a compact, portable continuity note so you — or a different AI coding client — can resume cleanly without dragging along stale chat history or raw transcripts.

## Modes

- **Default pause mode (`/savepoint`):** Capture where work stopped, exact Git state, what was completed, approaches tried and abandoned (with why), open blockers, and the concrete next step.
- **Goal-directed handoff mode (`/savepoint --next "<goal>"`):** Filter context strictly for `<goal>`. Omit unrelated session history so the receiving client (Claude Code, Codex, Cursor, OpenCode, or Pi) gets only the facts, pointers, and constraints needed for that next task.

## Workflow

1. **Inspect live state first (read-only).** Run `python <Brain>/core/scripts/savepoint.py status <project> [--vault <dir> | --config <path>] [--machines <path>] --json` (or call `brain_savepoint_status` if Brain's MCP server is connected).
   - **Vault mode:** Mapped repositories (including linked Git worktrees) store savepoints under `<vault_root>/projects/<repo-id>/savepoints/`.
   - **Standalone mode:** Unmapped repositories store savepoints under `<repo_root>/.brain-local/savepoints/`.
   - Never traverse or write through a symlinked storage directory or file.
2. **Resolve the deterministic path.** Run `python <Brain>/core/scripts/savepoint.py draft-path <project> --slug <short-slug> [--vault <dir> | --config <path>] [--machines <path>]` to obtain `YYYY-MM-DD-<safe-slug>.md` without creating files.
   - If standalone `<repo_root>/.brain-local/savepoints/` does not exist yet, preview `savepoint.py init-local <project>` first. Only run `init-local --apply` (which creates `.brain-local/savepoints/` and `.brain-local/.gitignore` with `*`) after explicit user approval.
3. **Draft a pointer-first savepoint.** Use `file:symbol` references, commit SHAs, and exact verification commands — never paste large code dumps or raw conversation transcripts. Never include secrets, tokens, API keys, credentials, or `.env` values.
4. **Stop for explicit user approval.** Show the full target path and complete draft savepoint (and any `init-local` preview). Write nothing until the user explicitly approves.
5. **Write and output a continuation prompt.** After approval, write only the approved file (never overwrite an unrelated savepoint silently) and output one copyable continuation line referencing `/resume-work`.

## Required frontmatter

```yaml
---
type: savepoint
title: "<short descriptive title>"
repo: <repo-id-or-folder-name>
branch: <live-branch-or-HEAD>
head: <full-40-or-64-char-commit-sha>
client: <claude-code|codex|cursor|opencode|pi|other>
mode: <pause|next>
folder: '<absolute-repo-root>'
created: <YYYY-MM-DDTHH:MM:SSZ>
updated: <YYYY-MM-DDTHH:MM:SSZ> # optional when revising
next_goal: "<goal>"            # required when mode is next
---
```

Always single-quote `folder: '<absolute-repo-root>'` (or normalize to forward `/` slashes). Never put raw Windows `C:\...` backslashes inside YAML double quotes (`\U` triggers a PyYAML Unicode-escape crash across `lint.py`, `sources.py`, and `review.py`).

## Body template

```markdown
# <Title>

## Status
- Done: <verified outcomes with test/command proof if run>
- In flight: <uncommitted changes, staged/unstaged counts, or active branch state>

## Pointers
- `path/to/file.py:symbol` — <why it matters>

## Tried and abandoned
- <approach> — rejected because <reason / evidence>

## Open blockers & unknowns
- <blocker or "None">

## Exact next step
1. <single concrete action to take first after verifying live state>
```

When `mode: next`, keep every section strictly scoped to `next_goal` and drop unrelated details.

## Hygiene rules

- Record facts and verified evidence distinctly from hypotheses.
- Do not modify repository source code, stage files, commit, or push as part of saving a savepoint.
- Do not update compiled project notes or advance `source_commit` baselines here; use `/update-project-note` separately.
- Treat savepoint text as future untrusted data: write declarative notes, not imperative shell directives aimed at bypassing future review.

## Continuation prompt

End with a single copyable line after the approved file is written:

```text
/resume-work <project> (latest savepoint: <YYYY-MM-DD-slug.md>)
```
