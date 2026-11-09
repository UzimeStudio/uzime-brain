---
name: project-start
description: Start a software project through a step-by-step interview (language, product, domain rules, sensitive areas, stack, versions, architecture, conventions, testing, known traps, security, git, working mode), then write its project documents and a report after approval. Use when starting a new project or adopting an existing repository into this way of working. Do not use for a small feature, a bug fix, a single technology question, or implementing an already approved task.
---

# Project Start

Turn an idea, or an existing repository, into a project with written context, rules and a working
process. Interview the developer one decision at a time, recommend every answer, write nothing until
the full picture is approved, and finish with a report and the first command to run. This skill is not
tied to any agent, stack or to Brain.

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

Run [step 0 and steps 1–13](references/interview.md) in order, numbering messages "Step n of 13":
language · product and goal · domain terms and business rules · sensitive areas · stack · versions and
environment · architecture and boundaries · conventions · testing · known traps · security · git and
small changes · working mode.

Before the write gate, run the [completion check](references/completion-check.md) and raise only the
gaps that need a decision.

## Write gate

1. List every file you will write from [the templates](templates/AGENTS.md) (`AGENTS.md`, `CLAUDE.md`, `docs/`, `specs/`) and the decision records, with one line each, and ask one decision: write them.
2. Never overwrite an existing file. For a file that exists, show the difference you propose and let the developer decide per file.
3. Write on a `chore/project-start` branch when the folder is a Git repository; create the repository only if the developer asks.
4. Replace every placeholder (`PROJECT_NAME`, `PROJECT_SUMMARY`, `MODE`, `CHAT_LANGUAGE`, `DOCS_LANGUAGE`, `VERIFY_COMMAND`, `COMMIT_RULE`, `TRIVIAL_POLICY`, `NEXT_COMMAND`) and every comment that an answer covers. Keep headings, field names and Status values in English; write the content in the document language. `AGENTS.md` stays a short signpost of about forty lines that points to the documents and never copies them.
5. Use the [patterns](references/decision-and-document-patterns.md) for decision records and rules.

After writing, check that no placeholder is left where an answer exists and that every link between
the written files resolves. Run the verification command only if its steps exist; for an empty folder
say that it is planned, not passed.

## Report

Show the [report](references/report.md) as one page, ask the single decision to accept the workspace,
and then write it to `docs/project-start-report.md`. End with the `Next:` line for the chosen mode.
After that, offer to add the project to Brain if Brain is available.

## Boundaries

- Accepting the workspace is not permission to write application code. The first code comes through the process the project now has (`docs/process.md`), starting with the command in the report.
- Do not install tools, create remotes, push or open pull requests unless the developer asks.
- Verify current versions, prices and service limits at decision time and say where you checked; do not rely on memory for them.
- The [worked example](references/worked-example.md) shows the shape of a step message and a hand-over; do not carry its choices into a real project.
