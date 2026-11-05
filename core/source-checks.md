# Source-change checks

Check only the notes needed for the current task. This command does not crawl the vault or rewrite notes:

```bash
python core/scripts/sources.py /path/to/vault/vault.toml /path/to/selected-note.md
```

More explicit note paths may follow the first. JSON output has a UTC `checked_at` timestamp, `results` and `skipped` notes. Each result records the state, reason, available repository/baseline/HEAD evidence, declared scope and affected paths grouped by change kind. Exit `0`: all checked notes have no detected change (or only skipped notes); `1`: at least one review-needed/unverifiable note; `2`: unusable configuration. Missing or malformed notes become individual unverifiable results rather than hiding the other selected notes.

| State | Meaning |
|---|---|
| `no_tracked_source_change_detected` | No Git change signal within the declared scope; not proof of correctness |
| `review_needed` | Relevant paths changed; inspect current code/diffs before relying on affected claims |
| `cannot_verify` | Source scope, baseline, access or supported Git evidence is insufficient |

## Comparison

Resolve `repo` through the same explicit configuration as the repo-map lint. Require literal POSIX repository-relative `source_paths`, a full commit id available as an ancestor of HEAD in that mapped repository and a paired ISO `verified_on` inspection date. Absolute paths, traversal, Git metadata, globs and ambiguous duplicate YAML keys are rejected. A date records prior inspection; the checker does not substantiate that inspection or advance its date.

Collect relevant commit-history paths since the baseline, plus staged, unstaged and non-ignored untracked paths. Commit-history signals remain even if a later commit restores the original content. This deliberately prompts review for formatting-only and reverted changes; the checker does not infer semantic error. Renames are treated as deletion/addition, retaining the old path when it leaves the declared scope. Unrelated paths do not trigger review.

There is no persistent cache, so a working-tree edit is considered even if HEAD has not moved. Git commands disable optional index locks and lazy fetching; the checker neither changes the index nor fetches missing objects. Git failures/timeouts yield `cannot_verify`. It detects a moving HEAD, but this is an observation during execution, not an atomic snapshot of concurrent filesystem edits. Re-run after concurrent editing settles. Avoid running checks while the source checkout is being changed.

## Evidence limits

- A missing/null/invalid baseline or unavailable repository is unverifiable. Never use the product repository's commit as a substitute.
- Deleted/moved sources present in the baseline prompt review. A scope missing from both baseline and current evidence is unverifiable. Empty directories are not source evidence.
- Symlink/submodule sources, conflicted index entries, assume-unchanged/skip-worktree paths and ignored files inside declared scope are conservatively unverifiable; their contents are not followed or treated as clean.
- Written notes are skipped, without code-based expiry. Empty, unverified project cards are skipped as navigation only. Source-backed cards are checked like compiled notes; this does not verify the card's other claims.
- External dependencies, undeclared files, deployment settings and live services may affect behavior without changes to declared sources. No score or correctness guarantee is produced.

This is the reusable P2-3 signal. The [Use Project Note skill](skills/use-project-note/SKILL.md) provides the P2-6 agent procedure and the repository entry routes relevant memory use to it. Client-wide discovery/installation remains Setup work. Markdown pending-review reports (P2-10) are not implemented here; controlled note updates (P2-11) are in [controlled note updates](note-updates.md). The checker can be called without Skills or Orchestration. It does not choose agents, read their identity settings or make model/API calls. Output may contain local private paths; it is not automatically published.
