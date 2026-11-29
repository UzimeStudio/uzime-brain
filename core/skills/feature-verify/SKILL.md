---
name: feature-verify
description: VERIFY stage of a project's gated process - map every acceptance criterion to its proof after triage, before the human ship decision. Use when triage left no open real finding, in a session that did not build the change.
argument-hint: "<spec number>"
---

# Verify

Role: QA. Spec (the number given with the command, or taken from the request when the agent started this stage itself): $ARGUMENTS

## Independence first

Verification never runs in the session that built or fixed the change. If this session wrote any of
its code, stop and ask the person to run `/feature-verify` (in Codex `$feature-verify`) in a new
session. In a sensitive area always use a new session: breaking a criterion on purpose needs a writable
temporary copy, which the read-only `brain-reviewer` agent does not make.

Read `AGENTS.md`, `docs/process.md`, `docs/testing.md`, the spec and its plan. If `AGENTS.md` has no
`Mode:` line or `docs/process.md` is missing, stop and offer Project Start.

## Entry check

The last required review round is triaged and no real finding is open: every finding in the plan's
Triage table is real with a Fixed in commit, noise (with a written reason), defer (an entry in
`specs/backlog.md`). If the verdict is investigate, record the outcome and get the person’s final verdict before proceeding to the ship gate.

## Work

1. Fill the Proven by and Command columns of the plan's Criterion ↔ proof map: for every criterion, the test that proves it and the command that runs it. A criterion without a proof stays open. Do not tick the spec's boxes; the person ticks them at ship.
2. Use the latest full green run of the verification command for the last commit that changed code, or run it. A fast-only run is not proof.
3. A test that cannot fail proves nothing. For a spec with a sensitive area, break each criterion once on purpose in a temporary copy outside the working tree, confirm its test turns red, note it in the map's Broken on purpose column, and delete the copy.
4. For a criterion about a screen, capture a screenshot of each state the spec lists, outside the repository, and list them for the ship gate.
5. Run Brain's [workspace check](../../workspace-check.md), `python <Brain>/core/scripts/workspace.py <project>`, where `<Brain>` is the checkout this skill's folder links to. List its findings at the handoff for the ship gate; if Brain is not available, say the check was not run.
6. Write no production code. Write a failing reproduction test only when triage marked a finding investigate.

## Handoff

Commit the plan by name, show the table and the screenshots, and end with
`Next: SHIP — the person ticks the proven criteria, moves any unprovable one out (never in a sensitive area), sets Status: Shipped and moves the spec to specs/done/ in the pull request; marks any linked backlog work package done with its shipped spec link`
and stop.
