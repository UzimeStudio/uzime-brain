# Delivery planning

Helper for [Project Start](../SKILL.md), after the fourteen interview steps and before the write gate.
Use the accepted product scope, architecture and testing answers; do not invent commitments to fill a plan.

## Roadmap: what and in which order

Write `docs/roadmap.md` from [the template](../templates/docs/roadmap.md). Include all accepted phases,
starting with `P-1`, in dependency order. Keep ids stable after writing; do not renumber later phases.
Each phase is a `## P-n — name` section with these nonempty, single-line fields (continued explanation
may follow):

- `Goal:` the user or engineering outcome.
- `Scope:` what this phase includes.
- `Deliverable:` something inspectable or runnable.
- `Depends on:` earlier phase ids separated by commas, or `none`.
- `Done when:` observable exit criteria, not just "implemented".
- `Out of scope:` explicit exclusions, or `none`.
- `Backlog:` one unique `B-n` phase entry in `specs/backlog.md`.

For an empty folder, P-1 is a walking skeleton: one thin path through the required layers, with the
build and verification commands working. For existing code, start with the agreed next change;
do not invent completed history or rebuild a skeleton that already exists. Parallel phases may have
the same prerequisites; list them in a valid dependency order, not as a claim that all work is serial.
Do not invent dates, durations, owners or extra phases. Record uncertain outcomes as assumptions and
open decisions. A later phase is deliberately less detailed than the first.

## Implementation plan: how to begin

Write `docs/implementation-plan.md` from [the template](../templates/docs/implementation-plan.md).
Explain the overall approach and how the first phase will be delivered. Set `Phase: P-1` in
`## Current phase`. In `## Work packages`, use a table with `Backlog`, `Outcome`, `Planned check` columns:
each row references a unique `B-n` work package from the backlog, states a result and how to check it.
Order packages by their dependencies, prefer end-to-end slices and do not duplicate the parent
phase entry as a work package. Later phases stay at roadmap detail until they become the next work. After completing a phase,
update Current phase and the work-package table to the next accepted phase through an approved
difference; completed task history stays in the backlog and specs.

`## Risks and open questions` lists risks and assumptions with a recommendation, the smallest
experiment when needed, and what decision the result affects; `none` is valid when justified.
`## Verification and replanning` says which existing testing strategy will prove the first phase,
what is planned versus actually run, and when to revisit the plan: after a phase, an experiment,
a scope change or a new dependency. Replanning needs an approved difference; no silent scope change.

This project-level plan is not `specs/plans/NNNN-plan.md`. Do not create detailed per-file plans,
approved specs, proof claims or all future tasks at Project Start. The existing ANALYZE and PLAN
gates still precede implementation. Before starting an individual work package, check whether it
needs splitting; a phase may contain several specs, so a phase is not automatically one spec.

## One home for each fact

- Roadmap owns phase scope, dependencies and exit criteria.
- Implementation plan owns the approach and planned first-phase checks.
- `specs/backlog.md` owns task status and the link to the spec once started. Create phase entries and
  work-package entries with `Phase: P-n`, `Kind: phase` or `Kind: work package`, `Status: planned`,
  and `Source: project-start <date>`. Mark a package `active` with its spec link when started, and
  `done` with its shipped spec link when finished. Derive phase completion from its exit criteria;
  checking off all tasks alone is insufficient. Keep ids after completion.
- Deferred decisions use `Kind: deferred decision` and retain who deferred them, when and why;
  `Phase: none` is allowed when no phase applies. Do not invent these values.
- `docs/decisions/README.md` indexes significant decision records, including architectural decisions
  (ADRs). The report summarizes other interview decisions by linking their authoritative document;
  a separate duplicate Decisions document is unnecessary.
- The final report links these documents and names the first work package. Copy no entire plan into it.

## Review before writing

Show every phase and its completion criteria, all first-phase work packages, risks, and open decisions
before approval. Check that every phase and package has its own backlog entry, every dependency
exists earlier in the roadmap, and each first-phase package points back to that phase. No empty table
or template-only section counts as a delivered plan. Apply the existing write gate to all these files;
existing projects get proposed differences per file, never a blind replacement.

## Example shape (fictional)

P-1 — Walking skeleton: one request passes through the interface, service and data layer; done when
its smoke test and the verification command pass. No feature-complete user account system yet.
P-2 — Safe user access: depends on P-1; done when the agreed authorization scenarios pass.
P-3 — First business journey: depends on P-2; done when the first-release journey satisfies its rules.
The actual phases, dependencies and checks come from the interview, not this example.
