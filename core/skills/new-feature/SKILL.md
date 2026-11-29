---
name: new-feature
description: Run new behavior through a project's gated process in lite mode, stage by stage, stopping at the spec, plan, triage and ship gates. Use when the developer asks for a new feature in a project whose AGENTS.md has a Mode line (set up by Project Start). Not for changing existing behavior (change-request) or a defect (fix-bug).
argument-hint: "<short description of the feature>"
---

# New feature

Chain the stages of the project's process for the request (the text given with the command, or taken from the request when the agent started this skill itself): $ARGUMENTS

## Before anything

1. Read `AGENTS.md` and `docs/process.md` in the project. They are the rules; this file only routes to them.
2. Read the `Mode:` line in `AGENTS.md`:
   - **missing, or `docs/process.md` absent:** stop. Say the project has no process yet and offer Project Start.
   - **strict:** stop with: "Mode is strict: each stage runs in its own session. Start with /feature-analyze." Do nothing else.
   - **lite:** continue.
3. Look in `specs/active/` for a spec that already covers this request. If one exists, show where it stands (the spec's `Status`, whether the plan is approved) and pick up at the gate it has reached. A request already covered by a spec never gets a twin.

## The chain (lite)

Run each stage as its own skill describes, with its entry check. When a stage reaches its gate, ask
that gate's one decision; once the person approves, continue with the next stage in this same run.
The command names below are written with `/`; in Codex they start with `$`.

1. [ANALYZE](../feature-analyze/SKILL.md) → **gate: spec approval** (a quick yes or no, never skipped).
2. [PLAN](../feature-plan/SKILL.md) → **gate: plan approval**, recorded in the plan.
3. [BUILD](../feature-build/SKILL.md) → no gate; a deviation from the plan stops the chain.
4. [REVIEW](../feature-review/SKILL.md) by someone other than the builder: the `brain-reviewer` agent in Claude Code, otherwise ask the person to run `/feature-review` in a new session. Outside sensitive areas, ask the reviewer to add the criterion ↔ proof table if its verdict is clean (one-pass review).
5. **Gate: triage.** Copy the findings into the plan's Triage table under a new review round and ask the person for each verdict (or one decision accepting every listed recommendation). Real findings go through fix rounds with [BUILD](../feature-build/SKILL.md), followed by another review and triage when the round requires it (`docs/process.md`, Review, triage and fix rounds).
6. **Verification by someone other than the builder.** After a clean one-pass review whose verdict the person confirmed, copy its table into the plan's Criterion ↔ proof map. Otherwise, and always in a sensitive area, ask the person to run [VERIFY](../feature-verify/SKILL.md) in a new session. This session never verifies its own build.
7. **Gate: ship.** Before asking, run Brain's [workspace check](../../workspace-check.md), `python <Brain>/core/scripts/workspace.py <project>`, where `<Brain>` is the checkout this skill's folder links to, and show its findings. The person ticks the proven criteria and decides; the spec moves to `specs/done/` with `Status: Shipped` in the pull request. If the spec came from a backlog work package, mark that entry `done` with its shipped spec link in the same change; phase completion still requires its roadmap exit criteria.

One decision per gate message. Never answer a gate on the person's behalf, and never continue past a gate on silence.
