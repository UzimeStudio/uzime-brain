---
name: fix-bug
description: Fix a reported defect in any Git repository — reproduce it with a failing test first, apply the smallest fix, run full green verification, and request independent brain-review when non-trivial or touching a sensitive area. Use when a defect or bug is reported.
argument-hint: "<report or issue>"
---

# Fix bug

Report (given with the command, or taken from the request when started implicitly): $ARGUMENTS

Works in **any Git repository**, including brownfield projects without `specs/` or `docs/process.md`. Read `AGENTS.md`, `docs/testing.md`, `docs/git.md`, `docs/domain.md`, and `docs/process.md` **if they exist**; never refuse a bug fix because Project Start has not been run.

## Steps

1. **Reproduce first.** Work on a `fix/<id>-<short-name>` branch when the repo uses branches. Write a focused test that **fails for the reported reason** and run it before editing production code.
   - **No fix before this test is red.** Record the failing command and exit code.
   - If the repository has no test harness, run a minimal reproducible command first and state that clearly; add a regression test where practical.
   - If the issue cannot be reproduced, report exactly what you tried and ask the human. Do not guess a fix.

2. **Diagnose root cause.** Name the root cause and affected files. If the code matches an agreed spec or business rule and the request actually asks for new or altered behavior, stop and recommend [build-feature](../build-feature/SKILL.md) (`/build-feature`).

3. **Smallest fix.** Apply the smallest change that turns the reproduction test green:
   - Never weaken, skip, or delete an existing test to reach green.
   - Never silence errors with bare catches or dummy fallbacks.
   - Keep the new regression test permanently.
   - Commit using the repo's convention, staging **named paths only**.

4. **Full green verification.** Run the project's full verification command (from `AGENTS.md` / `docs/testing.md` or the repo's native test suite). Only its own exit code decides. Report verbatim command, exit code, and `HEAD` SHA.

5. **3-failure circuit breaker.** If **3** fix attempts fail to reach green (or keep failing on the same symptom), **stop editing code immediately**. Summarize the hypotheses tried and verbatim errors, and ask the human how to proceed.

6. **Independent review (when required).** Run [brain-review](../brain-review/SKILL.md) (`workspace.py review-package` + isolated read-only `brain-reviewer`) whenever the fix:
   - is **non-trivial** (multi-file, shared code, state/concurrency, security, or behavior subtleties), or
   - touches a **Sensitive Area (`SA-n`)** declared in `docs/domain.md` or `docs/architecture.md`.

   For `SA-n` fixes, preserve the pre-fix failing reproduction evidence (verbatim command + exit code + `HEAD` SHA) as the negative proof, lock scope upfront, and run a fresh `brain-reviewer` pass after every code fix round. Wait for human triage (`fix` / `defer` / `ignore`); never self-approve.

7. **Optional lesson.** After the fix is green (and triaged if reviewed), offer — without writing unasked — to record a short mistake note under `vault/wisdom/mistakes/` via [save-note](../save-note/SKILL.md) (`/save-note`) if the root cause is worth remembering across sessions.

## Output

Report root cause, changed files, pre-fix red proof, post-fix full green verification (command, exit code, `HEAD` SHA), whether `/brain-review` is required or completed, and the next step. Do not push or merge unless asked.
