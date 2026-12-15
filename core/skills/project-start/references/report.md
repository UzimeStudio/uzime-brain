# Report

Helper for [Project Start](../SKILL.md). The report closes the run. It is shown in the chat as one
page and, once the developer accepts it, written to `docs/project-start-report.md` from
[the template](../templates/docs/project-start-report.md), in the document language. It records the
answers given before the write gate; it asks nothing new except whether to accept the workspace.

## What it contains

1. **Decisions:** one line per interview step, with the file and section it was written to and the decision record, if any.
2. **Written files:** every file created or changed, one line each. Name any existing file that was left alone and why.
3. **Assumptions:** every value nobody stated, with what changes if it is wrong. Write "none" only if that is true.
4. **Open decisions:** each deferred item with its recommendation and its `B-n` entry in `specs/backlog.md`, written at the write gate.
5. **This machine:** for each need in `docs/architecture.md`, whether it is present, the command that checked it, and the decision taken for anything missing.
6. **Remote and CI:** the answer given before the write gate, and where the full green run comes from if there is no CI.
7. **First work:** link `docs/implementation-plan.md` and name the first work package and its backlog id; its spec is created later through ANALYZE. For an empty folder it starts the walking skeleton: a thin slice through every layer that sets up the tools and makes the planned verification steps real. For existing code it is the first change the developer named, or a question about it.
8. **Phases:** link `docs/roadmap.md` and list all accepted phase ids in dependency order, including the first work, each with its `B-n` entry in `specs/backlog.md`. Link significant decision records; do not duplicate the roadmap or implementation plan.
9. **Next:** one line with the command that starts that work in the chosen mode:
   - lite: `Next: /build-feature "<first work>"`
   - strict: `Next: /build-feature "<first work>"` in an Analyst session
   - Codex uses the same names with `$` instead of `/`.

## The report gate

The report is the last gate. Ask one decision: accept the workspace as written, or name what to
change. A change goes back to the step it belongs to, updates only the affected files, and the report
is shown again.

## After the report

If the project is not in Brain yet and Brain is available, offer to add it with Add Project, with the
task location set to `repo-file:specs/backlog.md`. Do not import it without a yes.
