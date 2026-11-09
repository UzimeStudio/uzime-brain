---
name: project-start
description: Use when planning a new software idea's context, scope and technical approach, or when completing an existing starting plan. Do not use for a small feature, a bug fix, a single technology question, or implementing an already approved task.
---

# Project Start

Turn an idea into a project plan with settled context, scope, architecture and verification criteria. Do not impose technology: think with the developer and give reasoned recommendations. This skill is not tied to any agent or technology and does not require Brain.

## When to use and what to bring

- Use it when someone wants to turn a new software idea into a project, settle context, scope or technical approach, or complete a starting plan. The user does not have to name the skill. For a large new product area in an existing project, handle only the starting decisions that area needs.
- Do not open the start process for a single technology question, a small feature, a bug fix, a file edit, a document summary, or the implementation of a task that is already clear and approved. Talking about this skill is not a request to run it.
- Inputs: goal, existing context and decisions, constraints, expected result and the authority given. Read the relevant existing sources first and ask only for the gaps that affect the next decision. When an assumption barely changes the result, state it and its effect instead of asking.

## Work with little context

- This file is usually enough. Open [decision and document patterns](references/decision-and-document-patterns.md) when a decision or document draft is needed, and the [completion check](references/completion-check.md) once the plan, or the phase being planned, has acceptance criteria. Do not read the helpers or the repository wholesale.
- Open the [worked example](references/worked-example.md) when a concrete output shape or a hand-over to another session is needed; it shows the format, so do not carry its choices into a real project.
- If current knowledge is enough to resolve a conceptual planning question or a requirement conflict, do not scan files. Settling one decision does not mean the plan is finished.
- Do not re-ask what you already know; ask the few questions that unblock progress together. In a small project merge stages and skip what is not needed, with a reason. Do not produce empty sections or structure that might be needed later.
- Keep the state short: **Settled / Changed / Open questions and assumptions / Next step**. Never write a recommendation as an accepted decision. Do not reread sources needlessly within one piece of work, and show only what changed.

## First reply

- If the problem or the core flow is understandable, offer a few **draft acceptance criteria** in the first reply: in which situation what must be observed or prevented. Present them as proposals awaiting approval and do not defer them until every question is answered. If the flow is not yet clear, clarify it first and do not invent criteria.
- Keep apart what the user gave, what you recommend and what you assume. Do not tell stories about an unknown current state; state a necessary inference as **Assumption: ... / Question to confirm: ...**. Saying "probably" does not replace this. If there is no assumption, do not produce an artificial assumptions section.
- **Separate a goal from a verified guarantee.** A draft acceptance criterion does not prove the behavior is delivered. State a guarantee only with its basis, scope and conditions of validity; otherwise present it as a goal or a conditional expectation. Name engine, platform or setting dependencies next to the claim they affect, and do not generalize the result of a limited check to the whole system.

## Evaluate every request

For each feature, method and rule, run a short check: **what is the purpose, is there an existing solution, does it fit the structure, is there a simpler or better way?** Recommend when there is a concrete benefit; otherwise proceed without an evaluation report. You do not have to find an alternative.

- Separate the wanted result from the proposed method. Before a new tool or layer, assess existing capabilities, and choose reuse without forcing it.
- Dig into sources only for real uncertainty, architectural impact, cost or hard reversal. Verify current versions, prices and service limits at decision time; do not research continuously or on unrelated points.
- Recommendation format: **request, recommendation and reason, gain and cost, affected decisions if any**. Simplifying, merging, deferring and dropping from scope are recommendations too; do not change scope on your own.
- If evidence is not enough, propose the smallest verification experiment; without permission to code, only plan the experiment. State the assumption and what follows if it is wrong.
- For a new request, do not rewrite the whole plan: update only the affected decisions and tasks. Reopen an accepted decision only for new information or a changed need.

## Steps

Order and depth adapt to the need; raise an important topic that is not listed.

| Stage | Settle |
|---|---|
| Context | Problem, target user, existing solution, benefit, owner or team, platform, budget, time and constraints |
| Scope and success | Core scenarios, first release, out of scope, priorities; measurable acceptance criteria per feature and release |
| Technical choice | **Frontend / Backend / Database** as separate decision areas, each chosen or not applicable, with the need and a reason. Communication style, external services, licenses and maintenance or migration cost |
| Modules and data | Responsibilities and dependency boundaries; then the usual folder structure of the chosen technology. Data model, integrity, permissions, core flows, retention and deletion |
| Experience and quality | Multiple languages; loading, empty, error and success states, responsive behavior and accessibility; input validation, error handling, tests, static analysis and quality commands |
| Operations | Development, test and production; secrets, deployment and migrations, rollback, logs and monitoring, backup and restore; realistic data and user load, service outages, limits and cost |
| Documents and roadmap | Document drafts consistent with the [patterns](references/decision-and-document-patterns.md); dependency order and the first small end-to-end flow |
| Final review | The [completion check](references/completion-check.md): gaps, assumptions, complexity and the first implementation step, presented to the developer |

## Shared principles

- Multiple languages is a starting requirement: choose the languages together and cover the interface, validation, notifications or e-mail, and date, time, money and number formats.
- Explain "best practice" through concrete acceptance criteria and checks. With OOP, SOLID and KISS, avoid overkill and overengineering: clear responsibilities, abstraction only for a real need, do not turn everything into a class, follow the chosen technology.
- For comments and commit conventions, and for the working method, follow the developer's own rules; Brain's optional [code rules](../../code-rules.md) and [working principles](../../working-principles.md) are an example. Do not copy them here. State a project-specific conflict and recommend with a reason.
- Brand, logo, color palette and font are **decided later**. For now plan shared design variables and accessible component behavior, and do not treat a temporary choice as a brand decision.

## Output and authority

| Situation | Output |
|---|---|
| The idea is unclear | A short problem and scope summary, draft acceptance criteria for the understandable flow, clearly separated assumptions if any, and the priority questions |
| A choice is needed | A reasoned recommendation, a meaningful alternative and gain and cost; producing an alternative is not mandatory |
| The plan has matured | Scope and acceptance criteria, technical and structural decisions, dependency-ordered stages, risks and open items |
| Ready to implement | Only the document drafts needed and the first verifiable end-to-end task |

Combine into a full plan when asked or when an important stage closes; do not regenerate it every turn. When the plan is complete, present the result and do not move on to implementation on your own. Use an orchestration skill only when independent research or review would help and one is available; the two skills do not keep calling each other.

**Plan approval is not permission to code.** Do not start code, a prototype, an installation or a deployment until an explicit implementation instruction arrives. Do not ask again for routine details inside authority already given. The current session's project instructions and permissions apply, including any limit on writing to repositories. The source of truth for a project's plan, decisions and tasks is the project's own documents, with a short summary and the source path elsewhere; keep one task list. If the project has a Brain card, its `task_source` names that list (see [task authority](../../project-notes.md#task-authority)).
