# Source-change checks

Check only the notes needed for the current task. This command does not crawl the vault or rewrite notes:

```bash
python core/scripts/sources.py /path/to/vault/vault.toml /path/to/selected-note.md
python core/scripts/sources.py /path/to/vault/brain.toml [--machines /path/to/machines.toml] /path/to/selected-note.md
```

More explicit note paths may follow the first, or pass `--projects DIR` (optionally narrowed with `--repo ID`, which uses `note_repo_ids()` to match single-repo `repo` notes, cross-repo `sources` notes, and malformed notes inside `projects/<id>/`). For v2 `brain.toml`, `--machines` is optional when `UZIME_BRAIN_MACHINES` or `~/.config/uzime-brain/machines.toml` exists. JSON output has a UTC `checked_at` timestamp, `results` and `skipped` notes. Each result records the state, reason, available repository/baseline/HEAD evidence, declared scope and affected paths grouped by change kind. Exit `0`: all checked notes have no detected change (or only skipped notes); `1`: at least one review-needed/unverifiable note; `2`: unusable configuration. Missing or malformed notes become individual unverifiable results rather than hiding the other selected notes.

| State | Meaning |
|---|---|
| `no_tracked_source_change_detected` | No Git change signal within the declared scope; not proof of correctness |
| `review_needed` | Relevant paths changed; inspect current code/diffs before relying on affected claims |
| `cannot_verify` | Source scope, baseline, mapping, access or supported Git evidence is insufficient |

## Comparison

Resolve `repo` (or each item's `repo` in `sources`) through the same explicit configuration as the repo-map lint. Require literal POSIX repository-relative `source_paths` (or `paths`), a full 40- or 64-character hex commit id available as an ancestor of HEAD in that mapped repository and a paired ISO `verified_on` inspection date. Absolute paths, traversal, Git metadata, globs and ambiguous duplicate YAML keys are rejected. A date records prior inspection; the checker does not substantiate that inspection or advance its date.

For portable v2 vaults (`brain.toml`), a repository declared in `brain.toml` but absent from `machines.toml` (in `unmapped_repos`) is reported as `cannot_verify` (`repository '<id>' is declared in brain.toml but not mapped/cloned on this machine`). An unmapped repository is **never** reported as fresh.

### Cross-repo contract notes (`sources`)

When a `compiled` or `wisdom` note declares a `sources` list (each item having unique `repo`, `paths`, `commit`, and `verified_on`), every repository entry is checked independently and recorded under `result["sources"]`. Top-level `result["repos"]` lists the sorted repository ids, and `result["affected_paths"]` tags every changed entry with `"repo"` (`{"repo": "<id>", "path": "<path>", "changes": [...]}`). Aggregate `state` follows strict precedence:

1. `review_needed` if **any** entry is `review_needed` (with an additional reason line if another entry is `cannot_verify`).
2. `cannot_verify` if no entry is `review_needed` and **any** entry is `cannot_verify` (including unmapped repositories).
3. `no_tracked_source_change_detected` only when **every** entry has no detected change.

Mixing `sources` with single-repo `source_paths` or `source_commit` is rejected as `cannot_verify`. To advance a cross-repo note's baseline after inspection, pass `--repo <id>` to `core/scripts/refresh.py` so one repository baseline is refreshed at a time (with atomic write and rollback verification that also ensures other entries stay unchanged).

### Git signals

Collect relevant commit-history paths since the baseline, plus staged, unstaged and non-ignored untracked paths. Commit-history signals remain even if a later commit restores the original content. This deliberately prompts review for formatting-only and reverted changes; the checker does not infer semantic error. Renames are treated as deletion/addition, retaining the old path when it leaves the declared scope. Unrelated paths do not trigger review.

There is no persistent cache, so a working-tree edit is considered even if HEAD has not moved. Git commands disable optional index locks and lazy fetching; the checker neither changes the index nor fetches missing objects. Git failures/timeouts yield `cannot_verify`. In batch checks, `finalize_repo_cache` detects a moving HEAD across all checked repositories and invalidates both single-repo and multi-repo results if **any** participating repository's HEAD changed during execution. This is an observation during execution, not an atomic snapshot of concurrent filesystem edits; re-run after concurrent editing settles.

## Evidence limits

- A missing/null/invalid baseline, unmapped repository, or unavailable checkout is unverifiable. Never use the product repository's commit as a substitute.
- Deleted/moved sources present in the baseline prompt review. A scope missing from both baseline and current evidence is unverifiable. Empty directories are not source evidence.
- Symlink/submodule sources, conflicted index entries, assume-unchanged/skip-worktree paths and ignored files inside declared scope are conservatively unverifiable; their contents are not followed or treated as clean.
- Written notes (`type: written`), savepoint notes (`type: savepoint`), and wisdom notes (`type: wisdom`) without `source_paths` or `sources` are skipped, without code-based expiry. Empty, unverified project cards are skipped as navigation only. Source-backed cards and source-backed wisdom notes are checked like compiled notes; this does not verify other claims in the note.
- External dependencies, undeclared files, deployment settings and live services may affect behavior without changes to declared sources. No score or correctness guarantee is produced.

This is the reusable source-change signal. The [Use Project Note skill](skills/use-project-note/SKILL.md) provides the agent procedure and the repository entry routes relevant memory use to it. Client-wide discovery and installation are handled by [Setup](setup.md) and [safe installation](install.md). Markdown review lists are generated by the [pending-review report](pending-review.md) and [Projects list](project-index.md); [controlled note updates](note-updates.md) advance verified baselines after inspection. The checker can be called without Skills or Orchestration. It does not choose agents, read their identity settings or make model/API calls. Output may contain local private paths; it is not automatically published.
