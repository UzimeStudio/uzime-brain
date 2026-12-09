# Controlled note updates

Controlled note updates keep a compiled note aligned with its sources without rewriting more than needed and without claiming verification that did not happen. Two parts:

- the [update-project-note skill](skills/update-project-note/SKILL.md) is the agent procedure: check, inspect, show a draft, edit only affected sections after approval;
- `refresh.py` is the one deterministic step that moves a note's verification baseline.

```bash
python core/scripts/refresh.py /path/to/vault/vault.toml /path/to/note.md --inspected path/one path/two [--apply]
python core/scripts/refresh.py /path/to/vault/brain.toml /path/to/contract.md [--machines /path/to/machines.toml] --repo alpha --inspected path/one [--apply]
```

Without `--apply` nothing is written; the command prints the change it would make. `--date` sets the inspection date (ISO, not in the future); the default is today in UTC. For multi-repo `sources:` contract or wisdom notes, `--repo <id>` is required and refreshes one repository baseline at a time (even when other repositories in `sources:` are unmapped on the current machine).

## What the baseline step requires

It runs the [source checker](source-checks.md) on the note, so it agrees with the definition used elsewhere, and acts only on the result:

| Checker result | Outcome |
|---|---|
| `no_tracked_source_change_detected` | Nothing to refresh; the note is not changed |
| `cannot_verify`, or a written note, or a navigation-only card | Refused; there is no comparison or no baseline to advance |
| `review_needed`, all changes committed, every affected path listed after `--inspected` | New `source_commit` (the repository HEAD) and `verified_on` |
| `review_needed`, but a staged, unstaged or untracked change is in scope | Refused: a baseline records a commit, so such changes must be committed or discarded first. The tool does neither |
| `review_needed`, an affected path not listed as inspected | Refused, naming the missing paths |

Listing the paths is the caller's statement that they were inspected; the tool cannot read a mind or a model's trace, so it can only force the caller to say which files. It does not prove understanding.

## What it writes

Only the `source_commit` and `verified_on` lines of a single-repo frontmatter (or the selected repository's `commit` and `verified_on` lines inside a plain block `sources:` list when `--repo` is passed), each of which must be one plain `key: value` line; any other shape is refused. Quotes, trailing spaces, line endings, other `sources:` entries, the body and every other note are left byte for byte. Writing uses a temporary file replaced in one step. After writing, the checker runs again; if it does not confirm the refreshed baseline (or if any sibling `sources:` entry changed), the original bytes are restored and the command fails. It never commits, stashes, fetches or changes a source repository or the Git index, and it does not touch `updated`.

Exit status: `0` success (including dry run and nothing to refresh), `1` refused with a reason, `2` usage or configuration error.

## Limits

A refreshed baseline says the listed sources were inspected at that commit; it does not say the note is correct. Editing the note's sections is the agent's reviewed work, not this tool's. Translating a note never calls this tool. Tests use temporary Git repositories; no model call is part of it.
