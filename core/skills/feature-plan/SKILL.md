---
name: feature-plan
description: PLAN stage of a project's gated process - write the plan for an approved spec and record its approval. Use when a spec in specs/active/ is Approved and has no approved plan yet, or its plan must be revised. Not for writing code.
argument-hint: "<spec number>"
---

# Plan

Role: Developer. Spec (the number given with the command, or taken from the request when the agent started this stage itself): $ARGUMENTS

Read `AGENTS.md`, `docs/process.md`, `docs/architecture.md`, `docs/conventions.md` and
`docs/testing.md`. If `AGENTS.md` has no `Mode:` line or `docs/process.md` is missing, stop and offer
Project Start.

## Entry check

- The spec in `specs/active/` must have `Status: Approved` (or `In progress` when revising a plan mid-work) and `Self-check: done`. Otherwise refuse with exactly: "Spec not approved — run /feature-analyze or get the spec approved first."
- Work on the spec's branch from `docs/git.md`.
- If `specs/plans/NNNN-plan.md` exists, offer to revise it. A revision sets `Status: Awaiting approval` and `Approved by / on: —` until the person approves again. A change needed while building is an amendment in the plan instead.

## Work

1. Check what this machine needs (`docs/architecture.md`, What this machine needs) by running each listed command. A missing need is a risk with a recommendation, decided now, not at build.
2. Write `specs/plans/NNNN-plan.md` from `specs/plans/TEMPLATE.md`: the files to change or add, ordered steps small enough for one commit each, risks and open questions each with a recommendation, and in the Criterion ↔ proof map the Planned test for every criterion. Leave Proven by empty; VERIFY fills it.
3. Read `docs/conventions.md`, Known traps, and plan around them.
4. A plan longer than about 150 lines means the spec is too big; say so.

## Gate and handoff

Ask one decision that also names the approver: "Approve this plan as <name>?", proposing the name
from `git config user.name`. On approval set `Status: Approved` and
`Approved by / on: <name>, <YYYY-MM-DD>`, and commit the plan by name on the branch. End with
`Next: BUILD — Developer (/feature-build NNNN)` and stop. Never write code here.
