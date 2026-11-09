# Git

<!-- Filled by Project Start, step 12. Safe defaults; loosen them consciously. -->

## Branches

- New behavior: `feature/<spec number>-<short name>`; there is no branch without a spec. ANALYZE creates it when the spec gets its number, and the spec, the plan and every gate record are committed there.
- Changed behavior: `change/<spec number>-<short name>`, from a mini-spec.
- Defects: `fix/<report id>-<short name>`.
- Small changes: `trivial/<short name>` (see below).
- The output of Project Start: `chore/project-start`.

## Commits

- Commit message rule: COMMIT_RULE
- A commit that carries out a plan step names it: `[plan <spec number>/<step>]`; a review fix names its round: `[plan <spec number>/fix-<round>]`.
- An approved plan covers the commits of its own steps; they need no separate approval.
- Only the verification command's own exit code decides whether a commit may follow. Do not pipe its output inside the chain that decides the commit; the pipe's exit code would win.
- Stage named paths only. Never stage everything at once; another session may have files in the same tree.

## Never

- Commit directly to the default branch.
- Force-push or rewrite shared history. Undo with a revert.

## Small changes

Policy: TRIVIAL_POLICY

<!-- Applies only to a change that alters no acceptance criterion and touches no shared code
(docs/process.md, Change requests). It is always one narrow commit with the verification command
green; if it needs another file or a new test, it was not a small change. -->

## Pull requests

- The verification command is green in CI, or in a full local run where there is no CI; the description names the spec and plan; gate records are copied from the files.
