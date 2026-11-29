---
name: project-start
description: Start a software project through a step-by-step interview (language, product, domain rules, sensitive areas, stack, versions, architecture, conventions, testing, known traps, security, operations, git, working mode), then write its project documents, roadmap, implementation approach, first-phase work packages and a report after approval. Use when starting a new project or adopting an existing repository into this way of working. Do not use for a small feature, a bug fix, a single technology question, or implementing an already approved task.
---

# Project Start

Turn an idea, or an existing repository, into a project with written context, rules and a working
process. Interview the developer one decision at a time, recommend every answer, write nothing until
the full picture is approved, and finish with a report and the first command to run. The interview
needs no particular agent or stack. The process commands the written project points to come with
Brain; where they are not installed, the project's `docs/process.md` is followed by hand.

## When to use

- Starting a new software project, or bringing an existing repository into this process.
- Not for a single technology question, a small feature, a bug fix, a document summary, or work that is already specified and approved. Talking about this skill is not a request to run it.
- If the developer only wants one part (for example the architecture of an existing plan), run that step alone and say which steps were not run.

## How the interview works

- **One decision per message.** Each message is one step: a short reason, your recommendation first, one or two real alternatives, each with its consequence in one line. Use the agent's question form when there is one, otherwise a numbered list, and then wait.
- **Always recommend.** Every option list carries one recommendation and why. The developer decides.
- **Do not ask what is known.** Fill in what the request, the folder or earlier answers already say, mark where it came from, and ask only for confirmation.
- **Never interpret an unclear answer.** If an answer could mean two options, ask again.
- **Offer a shortcut from step 3 on:** "accept this and every remaining recommendation". When chosen, show all remaining recommendations in one message and ask for that single decision. Nothing is skipped silently.
- **Keep a running summary.** After step 7, and whenever the session may pause, show what is decided so far and that nothing has been written. A new session continues from it.
- **Separate a goal from a guarantee.** A rule or a criterion written now states a target; it does not prove the system meets it. Name what an assumption depends on.

## Steps

Run [step 0 and steps 1–14](references/interview.md) in order, numbering messages "Step n of 14"
(step 0 asks nothing unless it finds something): language · product and goal · domain terms and
business rules · sensitive areas · stack · versions and environment · architecture and boundaries ·
conventions · testing · known traps · security · operations · git and small changes · working mode.

## Before the write gate

Each of these is its own decision message, asked in this order, only when it applies:

1. **Gaps.** Run the [completion check](references/completion-check.md) and ask about each gap that needs a decision.
2. **This machine.** For each need in the architecture answers, run its check command. Each missing need is a decision with options and a recommendation: fix the machine, run that part only in CI, or change the step.
3. **Remote and CI.** Ask whether a remote repository and CI exist; without them, where the full green run will come from and how the `chore/project-start` branch gets merged.
4. **Phases.** Follow the [delivery planning contract](references/delivery-planning.md): propose all phases in dependency order, including the first work, with an outcome and completion criteria for each. For an empty folder, start with a walking skeleton. Show the roadmap, implementation approach and first-phase work packages as one coherent draft; ask one decision to accept or revise it. The developer may change, merge or drop phases. Each accepted phase and first-phase work package becomes a `B-n` entry for `specs/backlog.md` with `Source: project-start <date>`, written at the write gate. A work package becomes a spec when its work starts; roadmap approval never approves a spec or its detailed implementation plan.
5. **Deferred items.** Anything the developer chose to decide later becomes a `B-n` entry for `specs/backlog.md` with `Source: project-start <date>`; list them, they are written at the write gate.

## Write gate

1. List every file you will write from [the templates](templates/AGENTS.md) (`AGENTS.md`, `CLAUDE.md`, `docs/` including `docs/roadmap.md` and `docs/implementation-plan.md`, `specs/`, the decision records and the backlog entries), one line each, and ask one decision: write them. The report file is not on this list; it is written after the report gate.
2. Never overwrite an existing file. For a file that exists, show the difference you propose and let the developer decide per file.
3. Work on a `chore/project-start` branch when the folder is a Git repository; create a repository only if the developer asks. After writing, commit the written files by name, not the whole tree.
4. Replace every placeholder (`PROJECT_NAME`, `PROJECT_SUMMARY`, `MODE`, `CHAT_LANGUAGE`, `DOCS_LANGUAGE`, `VERIFY_COMMAND`, `COMMIT_RULE`, `TRIVIAL_POLICY`) and every comment that an answer covers. The interview's answers are written in the document language. The fixed text stays as written, in English: the "Rules that always hold" block of `AGENTS.md`, `docs/process.md`, headings, field names and Status values. `AGENTS.md` stays a short signpost of about forty lines that points to the documents and never copies them.
5. Use the [patterns](references/decision-and-document-patterns.md) for decision records and rules.

## After writing

- Run Brain's workspace check, `python <Brain>/core/scripts/workspace.py <project>`, where `<Brain>` is the checkout this skill's folder links to. Fix every finding in a file this run wrote; a finding in a file that already existed goes into the report as a gap. If Brain is not available, check by hand that no placeholder is left.
- Check the roadmap, implementation plan and backlog against the [delivery planning contract](references/delivery-planning.md), including dependencies, completion criteria and first-phase work packages. The workspace check validates structure and references; judge whether the outcomes and checks are useful yourself.
- No answer-covered comment is left, and every link between the written files resolves.
- Run the verification command only if its steps exist; for an empty folder say that it is planned, not passed.
- Context check: answer one project question only the files can answer (for example "what type holds money?") from the written files alone. If you cannot, the files are not teaching; fix them before the report.

## Report

Show the [report](references/report.md) as one page. It records the answers given above; it asks
nothing new except the single decision to accept the workspace. After acceptance, write it to
`docs/project-start-report.md` with `NEXT_COMMAND` replaced by the command for the chosen mode (the
template already says `Next:`), and commit it. Then offer to add the project to Brain if Brain is available.

## Boundaries

- Accepting the workspace is not permission to write application code. The first code comes through the process the project now has (`docs/process.md`), starting with the command in the report.
- Do not install tools, create remotes, push or open pull requests unless the developer asks.
- Verify current versions, prices and service limits at decision time and say where you checked; do not rely on memory for them.
- The [worked example](references/worked-example.md) shows the shape of a step message and a hand-over; do not carry its choices into a real project.
