---
name: feature-plan
description: PLAN stage of the project's gated process - write the plan for an approved spec and record its approval. Use only when explicitly invoked as /feature-plan (or $feature-plan) with a spec number, or when /new-feature runs this stage.
disable-model-invocation: true
argument-hint: "<spec number>"
---

# Plan

Role: Developer. Spec: $ARGUMENTS

Read `AGENTS.md`, `docs/process.md`, `docs/architecture.md`, `docs/conventions.md` and
`docs/testing.md`. If `AGENTS.md` has no `Mode:` line or `docs/process.md` is missing, stop and offer
Project Start.

## Entry check

- The spec in `specs/active/` must have `Status: Approved` (or `In progress` when revising a plan mid-work). Otherwise refuse with exactly: "Spec not approved — run /feature-analyze or get the spec approved first."
- If `specs/plans/NNNN-plan.md` exists, offer to revise it instead of writing a new one.

## Work

1. Check what this machine needs (`docs/architecture.md`, What this machine needs) by running each listed command. A missing need is a risk with a recommendation, decided now, not at build.
2. Write `specs/plans/NNNN-plan.md` from `specs/plans/TEMPLATE.md`: the files to change or add, ordered steps small enough for one commit each, risks and open questions each with a recommendation, and the criterion ↔ proof map naming the test that will prove every criterion.
3. Read `docs/conventions.md`, Known traps, and plan around them.
4. A plan longer than about 150 lines means the spec is too big; say so.

## Gate and handoff

Ask one decision: approve the plan. Ask who approves (propose `git config user.name`), then set
`Status: Approved` and `Approved by / on: <name>, <YYYY-MM-DD>`. End with
`Next: BUILD — Developer (/feature-build NNNN)` and stop. Never write code here.
