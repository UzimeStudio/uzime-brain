---
name: build-feature
description: Build a new feature or change existing behavior using adaptive sizing (Trivial, Small, or Large/SA-n) with human gates, independent brain-reviewer checks, and post-ship knowledge compounding. Use when adding new behavior or changing existing behavior in a repository. Do not use for a reported defect that breaks agreed rules (use fix-bug).
argument-hint: "<short description or spec path>"
---

# Build feature

Request (given with the command, or taken from the request when started implicitly): $ARGUMENTS

Adapt process weight to the change instead of running a fixed multi-command chain. Work with whatever project files exist (`AGENTS.md`, `docs/architecture.md`, `docs/domain.md`, `docs/process.md`, `docs/testing.md`, `docs/git.md`, `specs/backlog.md`). Missing `docs/process.md` does **not** block work in Quick Start or brownfield repositories.

## 1. Classify and size first

First check whether the request contradicts an existing spec or business rule; if so, it is a **defect** — switch to [fix-bug](../fix-bug/SKILL.md). Next check `specs/active/` so an already open spec never gets a duplicate. Then pick the smallest fitting lane, state your reason, and recommend it:

- **Trivial** — single localized edit, no contract or schema change, no shared code, no new test layer, outside Sensitive Areas (`SA-n`). Confirm briefly, apply the smallest edit, run the verification command, and report the diff and exit code. If it grows beyond one file or needs new tests, escalate to **Small**.
- **Small** — focused feature or behavior change (roughly 1–5 files), outside `SA-n`. Write a concise spec and step list inline (or in `specs/active/NNNN-short-name.md` when the repo tracks specs), pass Gate 1, build, run independent review, triage at Gate 2, and ship.
- **Large / `SA-n`** — multi-module change, API/schema/contract change, cross-feature edit, or anything touching a Sensitive Area (`SA-n` in `docs/domain.md` or `docs/architecture.md`). Always write a numbered spec `specs/active/NNNN-short-name.md` (with `AC-n`, or `CB-n` / `PB-n` changed and preserved behaviors when changing existing behavior).
- **Full Governance headers (`docs/process.md` present):** any spec written in `specs/active/NNNN-short-name.md` (**Small** or **Large / `SA-n`**) carries `Status: Draft` -> `Status: Approved`, `Mode`, `Plan: specs/plans/NNNN-plan.md` (or slug-paired `specs/plans/<spec-stem>-plan.md` on parallel branches), `Sensitive area`, and `Self-check: done`, paired with that plan file (`Spec:`, `Status: Awaiting approval` -> `Status: Approved`, and `Approved by / on:`).

## 2. Sensitive Area (`SA-n`) rules

Whenever the change touches a declared `SA-n`, enforce these four rules without extra ceremony:

1. **Upfront scope lock:** list touched `SA-n` ids, exact target files, invariants, and acceptance criteria before editing code. Any expansion outside the locked scope stops for human approval first.
2. **Independent `brain-reviewer` per code fix round:** every fix round that changes code requires a fresh isolated read-only `brain-reviewer` pass on `workspace.py review-package`. Never self-review or self-approve.
3. **Negative / breaking proof:** prove each `SA-n` criterion's test fails when the guarantee is broken (negative test or temporary out-of-tree copy removed afterward). Record verbatim command, exit code, and `HEAD` SHA.
4. **No silent dropping:** never weaken, skip, delete, or move out an `SA-n` criterion; only explicit human sign-off changes scope.

## 3. Gate 1 — Scope and plan approval

Show the proposed lane, acceptance criteria, target files, risks, and planned verification check. Ask **one decision** to approve before writing application code. Silence is not approval.

- If revising an approved plan, clear `Approved by / on: —` and re-approve before resuming.
- In Full Governance workspaces, record `Status: Approved` and `Approved by / on: <name>, <YYYY-MM-DD>` once accepted.

## 4. Build and verify

1. Work on a feature branch when the repo uses branches (`feat/<short-name>` or `docs/git.md`). In Full Governance, mark the spec `Status: In progress` before the first code commit.
2. Implement incrementally in small commits, staging **named paths only** (never blind `git add -A`).
3. Never weaken, skip, or delete an existing test to turn the suite green.
4. Run the full verification command from `AGENTS.md` / `docs/testing.md` (or the repo's test runner). Only its own exit code decides. Record verbatim command, exit code, and `HEAD` SHA.
5. **3-failure circuit breaker:** after **3** failed verification attempts or **3** review fix rounds without converging, **stop editing code immediately**. Summarize each attempt with verbatim errors and ask the human whether the code, plan, or spec is wrong.

## 5. Independent review

For **Small** and **Large / `SA-n`** changes, build a budgeted review package (read-only):

```bash
python <Brain>/core/scripts/workspace.py review-package <project> [--base <ref>] [--spec <path>]
```

Then run [brain-review](../brain-review/SKILL.md) via the isolated read-only `brain-reviewer` agent (never self-review; if no isolated reviewer role is installed, stop and ask the human to run `/brain-review` in a fresh session). Mention any files in the overflow manifest.

## 6. Gate 2 — Human triage

Present every reviewer finding verbatim with `file:line`, severity (`Critical`, `High`, `Medium`, `Low`, `Info`), and a recommendation. Wait for the human's decision on each finding (or one approval accepting all listed recommendations):

- **`fix`** — apply the smallest fix in a named commit and re-run full verification. Re-run `brain-reviewer` after every code fix round touching `SA-n` or fixing `Medium+` findings.
- **`defer`** — add a tracked `B-n` entry to `specs/backlog.md` with source, reason, and owner (never drop an `SA-n` invariant silently).
- **`ignore`** — record the written reason in the PR summary or plan.

In Full Governance workspaces, record verdicts in the plan's `## Triage` table (`workspace.py` accepts `fix` or `real` with the `Fixed in` commit SHA, `defer`, `ignore` or `noise`, and `investigate`).

## 7. Ship and compound

1. When the repo has a Brain workspace layout, run the workspace check:
   `python <Brain>/core/scripts/workspace.py <project>` (pass `--allow-id-gaps` if parallel branch merges retired domain IDs without tombstones; in monorepos pass `<project>/<subdir>` to `review-package` to scope diffs).
   Show any findings before asking to ship.
2. Ask one human ship decision with proof mapped to each criterion (plus negative proof for `SA-n`).
3. After approval, move any active spec from `specs/active/` to `specs/done/` (setting `Status: Shipped` in Full Governance) and mark any linked `specs/backlog.md` entry done. Do not push or merge unless asked.
4. **Compound step:** briefly ask whether to save a durable decision, pattern, or lesson with `/save-note` ([save-note](../save-note/SKILL.md)) or refresh affected source-backed vault notes with `/update-project-note` ([update-project-note](../update-project-note/SKILL.md)). Write nothing to the vault without explicit draft approval.
