# Report

Helper for [Project Start](../SKILL.md). The report closes the run. It is shown in the chat as one
page and, once the developer accepts it, written to `docs/project-start-report.md` from
[the template](../templates/docs/project-start-report.md), in the document language.

## What it contains

1. **Decisions:** one line per interview step, with the file and section it was written to and the decision record, if any.
2. **Written files:** every file created or changed, one line each. Name any existing file that was left alone and why.
3. **Assumptions:** every value nobody stated, with what changes if it is wrong. Write "none" only if that is true.
4. **Open decisions:** each with your recommendation. Every item the developer defers is written to `specs/backlog.md` as `B-n` with `Source: project-start <date>`; the report names the entry.
5. **This machine:** for each need in `docs/architecture.md`, whether it is present, with the command that checked it. A missing need comes with options and a recommendation; the developer decides now, not at the first build.
6. **Remote and CI:** ask if the project has a remote repository and CI. Without them, say where the full green run will come from (a full local run) and how the `chore/project-start` branch gets merged.
7. **First work:** name the first spec. For an empty folder it is the walking skeleton: a thin slice through every layer that sets up the tools and makes the planned verification steps real. For existing code it is the first change the developer named, or a question about it.
8. **Next:** one line with the command that starts that work in the chosen mode:
   - lite: `Next: /new-feature "<first work>"`
   - strict: `Next: /feature-analyze "<first work>"` in an Analyst session
   - Codex uses the same names with `$` instead of `/`.

## The report gate

The report is the last gate. Ask one decision: accept the workspace as written, or name what to
change. A change goes back to the step it belongs to, updates only the affected files, and the report
is shown again.

## After the report

If the project is not in Brain yet and Brain is available, offer to add it with Add Project, with the
task location set to `specs/backlog.md`. Do not import it without a yes.
