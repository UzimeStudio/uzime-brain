---
name: feature-analyze
description: ANALYZE stage of a project's gated process - turn a request into an approved spec with testable acceptance criteria. Use when new or changed behavior in a project with docs/process.md needs a spec, or when new-feature or change-request reaches this stage. Not for planning or building an already approved spec.
argument-hint: "<request>"
---

# Analyze

Role: Analyst. Request (the text given with the command, or taken from the request when the agent started this stage itself): $ARGUMENTS

Read `AGENTS.md`, `docs/process.md`, `docs/product.md` and `docs/domain.md`. If `AGENTS.md` has no
`Mode:` line or `docs/process.md` is missing, stop and offer Project Start.

## Entry check

- Search `specs/active/` for a spec covering the same work. If one exists, offer to resume it; never open a twin.
- The new number is the highest number in `specs/active/`, `specs/done/` and `specs/plans/`, plus one, four digits.

## Work

1. Create the branch from `docs/git.md` (`feature/NNNN-<short-name>`, or `change/` for a change request) and work on it.
2. Write the intent in three to five sentences of business language, including what is deliberately not done.
3. Clarifying questions: at most about seven, ordered by impact, each with your recommendation. In strict mode, or when the work touches a sensitive area from `docs/domain.md`, ask them and wait for the answers before the spec. In lite mode outside sensitive areas, fold them into the draft as clearly marked assumptions.
4. Write `specs/active/NNNN-<short-name>.md` from `specs/TEMPLATE.md` (`specs/TEMPLATE-mini.md` for a change request, with `Source:` filled and at least two preserved behaviors). Keep `Status: Draft`, copy `Mode:` from `AGENTS.md`, and set `Sensitive area:` to the `SA-n` it touches or `none`. Requirements describe behavior only, no technology. Every state in User experience gets a criterion.
5. Self-check: read the spec as a hostile developer who must build it from this file alone. List the gaps with a recommendation each, let the person choose which to fold in, then set `Self-check: done`.
6. Size: more than about ten criteria, or more than one user capability, means propose a split and name the specs.

## Gate and handoff

Ask one decision: approve the spec. On approval set `Status: Approved` and commit the spec by name on
the branch. End with `Next: PLAN — Developer (/feature-plan NNNN)` and stop. Never write a plan or
code here. If this work comes from a `B-n` work package in `specs/backlog.md`, link that entry to the approved spec and mark it `active` in the same commit. Do not mark an entire phase active or done as a substitute for tracking its packages.
