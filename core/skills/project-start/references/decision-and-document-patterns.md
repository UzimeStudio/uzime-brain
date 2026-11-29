# Decision and document patterns

Helper for [Project Start](../SKILL.md). The files themselves come from [templates](../templates/AGENTS.md);
these are the patterns for filling them. Use only what the project needs: an empty section is left
with its comment, not padded.

## One home for each fact

Each fact is written once and linked from elsewhere: terms and rules in `docs/domain.md`, stack and
boundaries in `docs/architecture.md`, how to build and prove in `docs/testing.md`, the process in
`docs/process.md`, phases in `docs/roadmap.md`, the approach in `docs/implementation-plan.md`, task
status in `specs/backlog.md`. `AGENTS.md` points to them and stays short; it never copies them.

## Technical decision

**Need and constraint → meaningful options → recommendation → reason with gain and cost → status.**
A record's status is Proposed, Accepted or Superseded by NNNN; a decision put off goes to `specs/backlog.md` instead. No fixed number of alternatives. Under
uncertainty write **unknown → smallest experiment → what success looks like → the decision it
affects**. A decision that is hard to reverse gets a record from `docs/decisions/TEMPLATE.md` with the next free number, and a row in `docs/decisions/README.md`.

## Business rule

`BR-n — <one testable statement in business language>`. It names behavior, not technology. If a test
cannot fail against it, rewrite it or move it to the product description.

## Requirement to work

**Need → user scenario → acceptance criterion → module or flow → spec → proof.** Prefer a small slice
that works end to end over tasks split by technical layer.

## Decision record and task

**Record:** title, status, context and constraints, decision, consequences (both sides), alternatives
considered, the trigger to revisit it.

**Backlog entry:** `B-n`, what, source, recommendation, who deferred it, when and why. Do not invent an
owner or a date nobody gave, and do not state a duration without a reliable basis.
