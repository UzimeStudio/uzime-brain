---
name: new-feature
description: Run a new feature through the project's gated process in lite mode, stage by stage, stopping at the spec, plan, triage and ship gates. Use only when explicitly invoked as /new-feature (or $new-feature) in a project set up by Project Start.
disable-model-invocation: true
argument-hint: "<short description of the feature>"
---

# New feature

Chain the stages of the project's process for: $ARGUMENTS

## Before anything

1. Read `AGENTS.md` and `docs/process.md` in the project. They are the rules; this file only routes to them.
2. Read the `Mode:` line in `AGENTS.md`:
   - **missing, or `docs/process.md` absent:** stop. Say the project has no process yet and offer Project Start.
   - **strict:** stop with: "Mode is strict: each stage runs in its own session. Start with /feature-analyze." Do nothing else.
   - **lite:** continue.
3. Look in `specs/active/` for a spec that already covers this request. If one exists, report its `Status` and its plan's approval line, and resume from the next gate. Never open a second spec for the same work.

## The chain (lite)

Run each stage exactly as its own skill describes, with its entry check, and stop at every gate:

1. [ANALYZE](../feature-analyze/SKILL.md) → **gate: spec approval** (a quick yes or no, never skipped).
2. [PLAN](../feature-plan/SKILL.md) → **gate: plan approval**, recorded in the plan.
3. [BUILD](../feature-build/SKILL.md) → no gate; a deviation from the plan stops the chain.
4. [REVIEW](../feature-review/SKILL.md) by someone other than the builder: the `brain-reviewer` agent in Claude Code, otherwise ask the person to run `/feature-review` in a new session. Outside sensitive areas, when no criterion needs to be broken on purpose, that independent session may also verify after a clean verdict.
5. **Gate: triage.** The person marks each finding real, noise, defer or investigate; record it in the plan's Triage table. Real findings go through fix rounds with [BUILD](../feature-build/SKILL.md), followed by another review and triage when the round requires it (`docs/process.md`, Review, triage and fix rounds).
6. [VERIFY](../feature-verify/SKILL.md) → **gate: ship.** The person decides; the spec moves to `specs/done/` with `Status: Shipped`.

One decision per gate message. Never answer a gate on the person's behalf, and never continue past a gate on silence.
