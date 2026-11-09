---
name: feature-review
description: REVIEW stage of the project's gated process - an independent, read-only review of a built spec or a defect fix, reporting findings for human triage. Use only when explicitly invoked as /feature-review (or $feature-review) with a spec number or a fix branch, or when /new-feature or /fix-bug runs this stage.
disable-model-invocation: true
argument-hint: "<spec number or fix/<report id> branch>"
---

# Review

Role: Reviewer. What to review (the text given with the command): $ARGUMENTS

## Independence first

The reviewer is never the session that built the change.

- **Claude Code:** delegate the whole review to the `brain-reviewer` agent, which can read and run commands but has no editing tools. If that agent is not installed, say so and continue only in a session that did not build this change.
- **Elsewhere:** if this session wrote any of the code, stop and ask the person to run `/feature-review` (in Codex `$feature-review`) in a new session.

## Entry check

If the project's `AGENTS.md` has no `Mode:` line or `docs/process.md` is missing, stop and offer
Project Start. Then:

- **A spec number:** commits for the spec exist on its branch and the spec is `In progress`.
- **A `fix/` branch:** a report and a reproduction test exist on it.

If not, say what is missing and ask whether to continue.

## Review

Read from files only: `AGENTS.md`, `docs/process.md`, `docs/security.md`, `docs/architecture.md`, and
either the spec, its plan and the branch's diff against the default branch, or for a defect the report,
the reproduction test and the diff of the `fix/` branch. Cite the plan's Build evidence instead of
re-running it, unless it is missing or older than the last commit that changed code.

Check correctness against every criterion (for a defect: that the test fails for the reported reason
without the fix and passes with it), plan conformance, security, edge cases, performance where the
spec names it, tests (do they fail for the right reason), and maintainability. Report each finding
with file and line, severity (Critical, High, Medium, Low, Info), what is wrong and why it matters,
quoted as it is. "Clean" is a valid verdict; never invent findings.

When `/new-feature` asks for a one-pass review in lite mode outside sensitive areas, and the verdict is
clean, add the criterion ↔ proof table to the report (`docs/process.md`, Review, triage and fix rounds).

Change nothing: no file edits, no commits, no shell redirection into files.

## Handoff

End with the count of fix rounds so far and
`Next: TRIAGE — the person marks each finding real, noise, defer or investigate` and stop. The findings
go into the plan's Triage table under a new review round, or for a defect into the pull request
description.
