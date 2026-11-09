---
name: feature-build
description: BUILD stage of the project's gated process - implement an approved plan step by step and record build evidence. Use only when explicitly invoked as /feature-build (or $feature-build) with a spec number, or when /new-feature runs this stage.
disable-model-invocation: true
argument-hint: "<spec number>"
---

# Build

Role: Developer. Spec: $ARGUMENTS

Read `AGENTS.md`, `docs/process.md`, `docs/conventions.md`, `docs/testing.md`, `docs/git.md`, the
spec and its plan. If `AGENTS.md` has no `Mode:` line or `docs/process.md` is missing, stop and offer
Project Start.

## Entry check

- The plan's `Approved by / on:` line must hold a name and a date. Empty, `—` or a comment means not approved: refuse with exactly "Plan not approved — run /feature-plan and get the approval recorded first."
- Run the commands in `docs/architecture.md`, What this machine needs. If the result differs from what the plan's risks assumed, stop and ask (`docs/process.md`, When things go wrong).

## Work

1. Work on the branch from `docs/git.md` (`feature/NNNN-<short-name>`, or `change/` for a mini-spec). Set the spec to `Status: In progress` before the first change. If it already is, continue from the plan's next unfinished step.
2. Carry out the steps in order. Commit each one with the message rule from `docs/git.md`, tagged `[plan NNNN/<step>]`, staging named paths only.
3. Never weaken, skip or delete a test to reach green. A red test or an error goes to `docs/process.md`, When things go wrong.
4. A change outside the plan's file list, or a step that cannot be done as written, stops the build: propose an amendment `A-n` and wait for its approval, or revert.
5. Run the full verification command. Only its own exit code decides; record the pointer line in the plan's Build evidence.

## Fix rounds

When the plan's Triage table holds real findings that are not fixed yet, this skill runs a fix round
instead of the plan's steps: one commit per finding, tagged `[plan NNNN/fix-<round>]`, then the full
verification command and a new Build evidence line. After the third fix round, stop changing code and
decide with the person whether the code, the plan or the spec is wrong (`docs/process.md`).

## Handoff

List the changed files against the plan's file list and show the verification output. After the build,
or after a fix round that dealt with a finding rated Medium or above, or any fix round in a sensitive
area that changed more than documentation, end with
`Next: REVIEW — someone other than the builder (/feature-review NNNN)`. After a fix round with only
Low findings, or one that changed documentation only, end with `Next: VERIFY — QA (/feature-verify NNNN)`.
Then stop. Never review your own work.
