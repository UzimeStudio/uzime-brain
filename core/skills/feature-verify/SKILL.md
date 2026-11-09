---
name: feature-verify
description: VERIFY stage of the project's gated process - map every acceptance criterion to its proof after triage, before the human ship decision. Use only when explicitly invoked as /feature-verify (or $feature-verify) with a spec number, or when /new-feature runs this stage.
disable-model-invocation: true
argument-hint: "<spec number>"
---

# Verify

Role: QA. Spec: $ARGUMENTS

Read `AGENTS.md`, `docs/process.md`, `docs/testing.md`, the spec and its plan. If `AGENTS.md` has no
`Mode:` line or `docs/process.md` is missing, stop and offer Project Start.

## Entry check

The last required review round is triaged and no real finding is open: every finding in the plan's
Triage table is real and fixed, noise (with a written reason), defer (an entry in `specs/backlog.md`)
or investigate (resolved). If not, say which and ask whether to continue.

## Work

1. Fill the plan's Criterion ↔ proof map: for every criterion, the test that proves it and the command that runs it. A criterion without a proof stays open. Do not tick the spec's boxes; the person ticks them at ship.
2. Use the latest full green run of the verification command for the last commit, or run it. A fast-only run is not proof.
3. A test that cannot fail proves nothing. For a spec with a sensitive area, break each criterion once on purpose in a temporary copy outside the working tree, confirm its test turns red, note it in the map's Broken on purpose column, and delete the copy.
4. For a criterion about a screen, capture a screenshot of each state the spec lists, outside the repository, and list them for the ship gate.
5. Write no production code. Write a failing reproduction test only when triage marked a finding investigate.

## Handoff

Show the table and the screenshots, and end with
`Next: SHIP — the person ticks the proven criteria, moves any unprovable one out (never in a sensitive area), sets Status: Shipped and moves the spec to specs/done/ in the pull request`
and stop.
