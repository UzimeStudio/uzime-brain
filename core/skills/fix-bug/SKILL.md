---
name: fix-bug
description: Fix a defect in a project that uses the gated process - reproduce it with a failing test first, then make the smallest fix and get it reviewed. Use when a defect is reported in a project with docs/process.md.
argument-hint: "<report or issue>"
---

# Fix bug

Report (the text given with the command, or taken from the request when the agent started this stage itself): $ARGUMENTS

Read `AGENTS.md`, `docs/process.md` (Defects), `docs/testing.md` and `docs/git.md`. If `AGENTS.md`
has no `Mode:` line or `docs/process.md` is missing, stop and offer Project Start.

## Steps

1. **Reproduce.** On a `fix/<report id>-<short name>` branch, write a test that fails for the reported reason, and commit the report reference with it. No fix before this test is red. If it cannot be reproduced, say what was tried and ask; do not guess a fix.
2. **Diagnose.** Name the root cause. If the code does what a spec or business rule says and the report asks for something else, it is a change request: stop and recommend `/change-request`.
3. **Fix.** The smallest change that turns the test green, without weakening, skipping or deleting any test and without silencing the error. Commit it by name.
4. **Prove.** Run the full verification command; only its own exit code decides. The new test stays for good.
5. **Review.** Someone other than the fixer runs [REVIEW](../feature-review/SKILL.md) on the `fix/` branch. Its findings and the person's verdicts go into the pull request description; real findings are fixed the same way, and the merge ships the fix.

End with `Next: REVIEW — someone other than the fixer (/feature-review fix/<report id>)` and stop.
