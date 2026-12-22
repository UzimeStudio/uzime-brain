---
name: project-start
description: Start a software project through a step-by-step interview — Quick Start by default (4 files, 2 folders, 4–5 decisions) or Full Governance (14 steps and full process docs), plus non-destructive Quick-to-Full upgrade. Use when starting a new project or adopting an existing repository into Brain's workflow. Do not use for a small feature, a bug fix, a single technology question, or implementing an already approved task.
---

# Project Start

Turn an idea or existing repository into a project with written context, rules, and an adaptive workflow. Interview one decision at a time, recommend every answer, write nothing until the draft is approved, and finish with a summary and the first command to run.

## When to use

- Starting a new software project, adopting an existing repository, or upgrading a Quick Start repo to Full Governance.
- Not for a single technology question, a small feature, a bug fix, a document summary, or an already approved task. Talking about this skill is not a request to run it.
- If the developer only wants one part (for example architecture), run that step alone and say which steps were not run.

## Modes (choose Quick Start by default)

Inspect the target folder first (read-only), then recommend one mode:

- **Quick Start (default):** writes **4 files + 2 directories** from [the Quick Start templates](templates/quick/AGENTS.md) — `AGENTS.md`, `CLAUDE.md` (containing `@AGENTS.md`), `docs/architecture.md`, `specs/backlog.md` (plus optional `specs/TEMPLATE.md`), `specs/active/`, and `specs/done/`. Best for most repositories, prototypes, and brownfield adoption. Uses 4–5 focused questions.
- **Full Governance:** opt-in 14-step interview using [the templates](templates/AGENTS.md) (`docs/product.md`, `docs/domain.md`, `docs/conventions.md`, `docs/testing.md`, `docs/security.md`, `docs/git.md`, `docs/process.md`, `docs/decisions/`, `docs/roadmap.md`, `docs/implementation-plan.md`, `specs/plans/`). Best for regulated, multi-team, or high-risk software.
- **Quick → Full upgrade (non-destructive):** triggered when `AGENTS.md`, `docs/architecture.md`, and `specs/backlog.md` already exist without `docs/process.md` and `docs/domain.md`. Carry forward existing answers (moving `BR-n` / `INV-n` / `SA-n` into `docs/domain.md` and `Known traps` into `docs/conventions.md`), ask only the missing Full Governance decisions, add missing files and directories, and propose previewed diffs for `AGENTS.md` (adding `Mode: lite|strict`), `docs/architecture.md`, and `specs/backlog.md` (adding `Phase:` / `Kind:` metadata) — **never overwrite existing docs without a previewed diff and per-file approval**.

## How the interview works

- **One decision per message.** Short reason, your recommendation first, one or two real alternatives with one-line consequences; use the agent's question form or a numbered list, then wait.
- **Always recommend.** Every option list carries one recommendation and why. The developer decides.
- **Do not ask what is known.** Prefill what the request, repository, or earlier answers already reveal; mark the source and ask only for confirmation.
- **Never interpret an unclear answer.** If an answer could mean two options, ask again.
- **Offer a shortcut from step 3 on:** "accept this and every remaining recommendation". Show all remaining recommendations in one message and ask for that single decision. Nothing is skipped silently.
- **Keep a running summary.** After the midpoint (or step 7 in Full Governance) and before any pause, show what is decided so far and confirm nothing has been written.
- **Separate a goal from a guarantee.** A written rule states a target, not proof the system meets it. Name what an assumption depends on.

## Steps

### Quick Start path (default — 4–5 questions)

Ask `Question n of 5` one at a time (skip any already answered by repo inspection, confirming them instead):

1. **Language & scope:** chat and docs language, plus a one-sentence product goal.
2. **Stack & runtime:** primary language, framework, versions, and machine prerequisites.
3. **Architecture & sensitive areas:** main modules/boundaries, forbidden dependencies, and any Sensitive Areas (`SA-n`, or `none`).
4. **Verification command:** the single command whose exit code proves tests and checks are green (or mark as planned for an empty repo).
5. **Git & backlog seed:** branch/commit rule and initial `B-1`..`B-n` work items for `specs/backlog.md`.

### Full Governance path (and Quick → Full upgrade)

Run [step 0 and steps 1–14](references/interview.md) in order, numbering messages "Step n of 14" (in an upgrade, skip steps already answered in existing Quick Start files and confirm their extracted values): language · product and goal · domain terms and business rules · sensitive areas · stack · versions and environment · architecture and boundaries · conventions · testing · known traps · security · operations · git and small changes · working mode.

## Before the write gate

For **Quick Start**, confirm the missing-tool check and any deferred `B-n` items before the draft list. For **Full Governance** (and **Quick → Full upgrade**), ask each applicable item as its own decision in this order:

1. **Gaps.** Run the [completion check](references/completion-check.md) and ask about each gap needing a decision.
2. **This machine.** Run the check command for each runtime/tool need; for any missing tool offer fix machine, CI-only, or change stack.
3. **Remote and CI.** Ask whether a remote repository and CI exist and how the `chore/project-start` branch merges.
4. **Phases.** Follow the [delivery planning contract](references/delivery-planning.md): propose phases in dependency order (walking skeleton first for empty folders) with outcome and exit criteria. Show roadmap, implementation approach, and first-phase work packages as one draft; ask one decision. Accepted phases and first-phase work packages become `B-n` entries in `specs/backlog.md` with `Source: project-start <date>`. Roadmap approval never approves a spec or code plan.
5. **Deferred items.** List choices deferred for later as `B-n` entries for `specs/backlog.md` with `Source: project-start <date>`.

## Write gate

1. List every file and directory to create (for Quick Start: `AGENTS.md`, `CLAUDE.md`, `docs/architecture.md`, `specs/backlog.md`, and optional `specs/TEMPLATE.md` from [the Quick Start templates](templates/quick/AGENTS.md), plus `specs/active/`, `specs/done/`; for Full Governance: the full set from [the templates](templates/AGENTS.md) including `docs/roadmap.md`, `docs/implementation-plan.md`, decision records, and backlog entries), one line each, and ask one decision: write them. The report file is not on this list; it is written only after the report gate.
2. **Never overwrite an existing file.** For every file that already exists (including during Quick → Full upgrade), show the exact proposed diff and let the developer approve, skip, or adjust per file.
3. Work on a `chore/project-start` branch in a Git repository; initialize Git only if asked. Stage and commit written files by name.
4. Replace every placeholder (`PROJECT_NAME`, `PROJECT_SUMMARY`, `MODE`, `CHAT_LANGUAGE`, `DOCS_LANGUAGE`, `VERIFY_COMMAND`, `COMMIT_RULE`, `TRIVIAL_POLICY`) and every answer-covered comment. In Quick Start, keep `AGENTS.md` concise (~30–40 lines) with `CLAUDE.md` containing `@AGENTS.md`. In Full Governance, keep fixed English text verbatim: the "Rules that always hold" block of `AGENTS.md`, `docs/process.md`, headings, field names, and Status values.
5. Use the [patterns](references/decision-and-document-patterns.md) for decision records and rules.

## After writing

- Run Brain's workspace check, `python <Brain>/core/scripts/workspace.py <project>` (automatically validates `"mode": "quick"` or `"mode": "full"`, including 3- or 4-digit brownfield ADRs in `docs/decisions/` and non-ignored nested monorepo `*/AGENTS.md` placeholders 1–2 levels deep; `--allow-id-gaps` permits monotonic domain ID gaps). Fix every finding in newly written files; report any finding in pre-existing files as a gap.
- In Full Governance, verify roadmap, implementation plan, and backlog against the [delivery planning contract](references/delivery-planning.md).
- Confirm no unreplaced placeholder or answer-covered comment remains and every internal link resolves.
- Run the verification command only if its runnable steps already exist; for an empty folder state that it is planned, not passed.
- Context check: answer one project-specific question from the written files alone; fix gaps before presenting the report.

## Report

- **Quick Start:** show a one-page summary of decisions, written files, assumptions, open `B-n` items, workspace check output, and the suggested first command (`/build-feature` or `/fix-bug`, plus note that re-running `/project-start` upgrades non-destructively to Full Governance). Ask one decision to accept the workspace.
- **Full Governance:** show the [report](references/report.md) as one page; it asks nothing new except the single decision to accept the workspace. After acceptance, write `docs/project-start-report.md` with `NEXT_COMMAND` replaced by the next command and commit it. Offer to import the repo into Brain if available.

## Boundaries

- **Accepting the workspace is not permission to write application code.** Code starts only after a separate request through `/build-feature` or `/fix-bug`.
- Do not install tools, create remotes, push, or open pull requests unless the developer asks.
- Verify current versions, prices, and service limits at decision time and state where you checked.
- The [worked example](references/worked-example.md) shows step shape only; never copy its choices into a real project.
