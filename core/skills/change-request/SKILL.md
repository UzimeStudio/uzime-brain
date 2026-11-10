---
name: change-request
description: Sort a request to change existing behavior into a defect, a specified change or a small change, then run the matching lane of a project's gated process. Use when someone asks to change behavior that already exists in a project with docs/process.md.
argument-hint: "<request and its work item>"
---

# Change request

Request (the text given with the command, or taken from the request when the agent started this stage itself): $ARGUMENTS

Read `AGENTS.md`, `docs/process.md` (Change requests) and `docs/git.md`. If `AGENTS.md` has no `Mode:`
line or `docs/process.md` is missing, stop and offer Project Start.

## Triage, in this order

1. Does it describe behavior that differs from what a shipped spec or a business rule agreed? It is a **defect**: continue with [fix-bug](../fix-bug/SKILL.md).
2. Does an acceptance criterion change or a new one appear? It is a **change**.
3. Does it touch code that other features share? It is a **change**.
4. Otherwise it is a **small change**.

Show the answer to each question with the file that decided it, recommend the verdict, and ask one
decision. How small the request sounds decides nothing.

## Lanes

- **Change:** run [ANALYZE](../feature-analyze/SKILL.md) with `specs/TEMPLATE-mini.md` (`Source:` filled, changed and at least two preserved behaviors, `Supersedes:` when it replaces a shipped criterion), then the same stages and gates as a feature. In lite mode `/new-feature` may chain them.
- **Small change:** follow the policy in `docs/git.md`, Small changes: one narrow commit with the verification command green. If more than one file or a new test proves necessary, it was not small: triage again.
- **Defect:** hand over to fix-bug with the request as the report.
