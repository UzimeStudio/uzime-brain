---
name: brain-review
description: Run an independent, strictly read-only two-stage code review in any Git repository using workspace.py review-package and the isolated brain-reviewer agent. Works in brownfield repositories with no specs or AGENTS.md. Use when reviewing a branch, working tree, feature, or bug fix.
argument-hint: "[<project>] [--base <ref>] [--spec <path>]"
---

# Brain review

Target (given with the command, or taken from the request when started implicitly): $ARGUMENTS

This skill is named `brain-review` (`/brain-review` in Claude Code and Cursor, `$brain-review` in Codex) to avoid colliding with built-in `/review` commands. It works in **any Git repository**, including brownfield checkouts with zero `specs/` or `AGENTS.md`.

## Non-negotiable boundaries

- **Strictly read-only.** Never edit files, apply fixes, create commits, stash changes, install packages, or redirect shell output into files.
- **Independent only.** Never self-approve or review code authored in this same session.
  - **Claude Code:** delegate the review to the isolated `brain-reviewer` agent (`~/.claude/agents/brain-reviewer.md`, write/edit tools blocked).
  - **Codex:** delegate to the `brain-reviewer` role (`~/.codex/agents/brain-reviewer.toml`, `sandbox_mode = "read-only"`).
  - **Cursor:** delegate to the isolated `brain-reviewer` agent (`~/.cursor/agents/brain-reviewer.md`, read-only instructions synced with Claude Code).
  - **Otherwise:** if this session wrote any of the code, **stop** and ask the human to run `/brain-review` (or `$brain-review`) in a new session.
- **Evidence from files only.** Base judgments on the generated review package and actual repository files, never on builder chat summaries.

## 1. Build the review package

Run the read-only diff packager (`--max-bytes` defaults to `65536`; raise only when needed, pass `--json` for structured output):

```bash
python <Brain>/core/scripts/workspace.py review-package <project> [--base <ref>] [--max-bytes 65536] [--spec <path>]
```

- On a feature branch, it auto-diffs against `merge-base` with the default branch (`origin/HEAD`, `main`, or `master`); passing a monorepo subdirectory (`<project>/<subdir>`) scopes the bundle (`scope_subdir`) while resolving local or root `specs/active/`.
- On the default branch or a single-commit repo, it diffs staged and unstaged changes against `HEAD` and includes non-ignored untracked file previews, packing files in 5 priority tiers (`SA-n`/spec-cited -> code -> tests -> `docs/` & `*.md` -> lockfiles).
- When `--spec` is omitted, it attaches the single active spec in `specs/active/` (or disambiguates multiple active specs by single modified spec in the diff, then branch token/ID, else records `ambiguous active specs; pass --spec` in the overflow manifest).
- Inspect the **overflow manifest**. Any file omitted for budget, binary content, or symlink safety is **not** silently considered reviewed — inspect critical overflow files read-only or report them explicitly as unreviewed.

## 2. Two-stage short-circuit review

Dispatch `brain-reviewer` with the review package and any existing context files (`AGENTS.md`, `docs/architecture.md`, `docs/domain.md`, `docs/security.md`, linked spec/plan when present):

### Stage 1 — Spec and scope compliance

Check whether the change matches its stated goal, acceptance criteria (or bug reproduction), locked scope, and repository boundaries.

- If Stage 1 **FAILS** (missing required criteria, unapproved scope creep, broken public contract, or wrong problem solved): report the Stage 1 blockers and **short-circuit Stage 2**. Do not pile on style or polish comments until scope is aligned.

### Stage 2 — Code quality, security, and Sensitive Areas (`SA-n`)

Run only when Stage 1 passes. Check:

- Correctness, error paths, edge cases, state/concurrency hazards, and regressions.
- Security boundaries: input validation, path traversal, symlink handling, injection, secret exposure.
- Sensitive Areas (`SA-n`), if present: verify upfront scope lock, invariants, and negative/breaking proof with verbatim command, exit code, and `HEAD` SHA.
- Tests: verify they fail for the right reason and were not weakened, skipped, or deleted.
- Maintainability: smallest clear change without unnecessary complexity.

## 3. Report and stop

Output:

1. **Header:** reviewed `branch`, `HEAD` SHA, `base` / `scope`, `Stage 1` status (`PASS` | `FAIL`), overall verdict (`Clean` | `Stage 1 FAIL` | `Findings`), and any unreviewed overflow files.
2. **Findings:** list each finding with `file:line`, severity (`Critical`, `High`, `Medium`, `Low`, `Info`), what is wrong, why it matters, and a recommended triage (`fix` | `defer` | `ignore`).
   - `"Clean"` is a valid verdict — never invent findings.
3. **Stop:** end by asking the human to triage each finding as `fix`, `defer`, or `ignore` (Full Governance `## Triage` tables also accept `real`, `noise`, and `investigate`). Do **not** edit code or claim the change is approved to ship.
