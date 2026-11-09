# Decision and document patterns

Helper for [Project Start](../SKILL.md). Use only the pattern you need. Do not open empty files or headings, and do not fill every field for every decision.

## Context and session state

**Problem / User / Expected benefit / First release / Out of scope / Constraints.** Then **Stage / Settled / Open questions / Assumption and its effect / Next step**. Reference an existing note if there is one; a new state file is not required.

## Feature

**Need, user scenario, acceptance criterion, related module or flow, phase or task, verification.** Add the error, permission, offline or repeated-operation behavior when it matters. Do not split tasks only along technical layers; first consider verifying a small end-to-end result.

## Technical decision

**Need and constraint, meaningful options, recommendation, reason with gain and cost, decision status.** Frontend, backend and database technology are not prefilled. Status: proposed, accepted, deferred or superseded. A fixed number of alternatives is not required. Under uncertainty use **unknown, smallest experiment, success criterion, the decision it will affect**.

## What each document is for

| Document | Contents |
|---|---|
| `implementation-plan.md` | Context, scope, architecture, modules, data model, flows, folder structure, quality and operations approach |
| `roadmap.md` | Phases, dependencies, the exit or transition condition of each phase |
| `decisions.md` | A short index of current decisions; a link to an ADR for important ones |
| `adr/` | The reasoning for decisions with meaningful architecture, data, security or maintenance impact or cost of reversal; do not open an ADR for every small choice |
| `tasks.md` | Concrete work related to a phase, with status and verification criteria; the single task source |

Keep the detail of a piece of information in one document and link from the others. A new decision is updated together with the documents it changes; an old ADR is never deleted, and the decision that replaces it is named. For a small project, suggest the developer merge the contents.

## ADR and task

**ADR:** identity or title, status, context and constraints, decision, alternatives considered, consequences and trade-offs, and the decision it replaces if any. Add the basis and the verification date for a technology claim when needed.

**Task:** identity, linked need or phase, expected result, acceptance criterion, verification method, dependency, status. Do not invent an unassigned owner or a date that was not given. Do not state a duration as certain without a reliable basis.
