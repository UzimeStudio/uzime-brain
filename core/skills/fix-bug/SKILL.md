---
name: fix-bug
description: Fix a defect in a project that uses the gated process - reproduce it with a failing test first, then make the smallest fix and get it reviewed. Use only when explicitly invoked as /fix-bug (or $fix-bug) with a report.
disable-model-invocation: true
argument-hint: "<report or issue>"
---

# Fix bug

Report: $ARGUMENTS

Read `AGENTS.md`, `docs/process.md` (Defects), `docs/testing.md` and `docs/git.md`. If `AGENTS.md`
has no `Mode:` line or `docs/process.md` is missing, stop and offer Project Start.

## Steps

1. **Reproduce.** Write a test that fails for the reported reason, on a `fix/<report id>-<short name>` branch. No fix before this test is red. If it cannot be reproduced, say what was tried and ask; do not guess a fix.
2. **Diagnose.** Name the root cause. If the code does what a spec or business rule says and the report asks for something else, it is a change request: stop and recommend `/change-request`.
3. **Fix.** The smallest change that turns the test green, without weakening, skipping or deleting any test and without silencing the error.
4. **Prove.** Run the full verification command; the new test stays for good.
5. **Review.** Someone other than the fixer reviews it, as in [REVIEW](../feature-review/SKILL.md), and the person triages the findings.

End with `Next: REVIEW — someone other than the fixer` and stop.
