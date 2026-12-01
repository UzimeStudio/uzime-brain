# Pending-review report

The pending-review report gives the developer a plain Markdown list of notes whose sources may have changed, readable in Obsidian or any editor (open the `vault/` folder as the Obsidian vault, not the whole checkout). It needs no plugin and no Dataview.

```bash
python core/scripts/review.py /path/to/vault/vault.toml /path/to/vault/projects "/path/to/vault/Pending review.md"
```

All three paths are explicit. The report path must be outside the project-note folder, so a report is never mistaken for a project note, and its folder must already exist. The command refuses to overwrite a symbolic link or any existing file that is not a previous pending-review report (frontmatter `type: pending-review`); the file is written to a temporary name and replaced in one step. Exit status: `0` report written, `2` configuration, path or output problem. A report that lists pending notes is still a success; the list is the result.

## What it does

It runs the [source checker](source-checks.md) on every Markdown file under the project folder and lists the notes whose state is `review_needed` or `cannot_verify`. It does not define staleness itself, so it agrees with the check an agent runs before relying on a note. Each row has a link to the note, the state, the reason, the affected source paths with their change kinds (committed, staged, unstaged, untracked), and the last verification date with a shortened baseline commit, or "never". Long path lists are cut after eight entries.

The summary counts review needed, cannot verify, no tracked-source change detected and skipped. Written notes (including any translation kept as a written note) and navigation-only cards are skipped, so they never raise the count. Notes with no detected change are only counted, not listed. If the folder holds no source-backed notes the report says so instead of calling the project clean.

## What it does not do

- It is a **snapshot**. It records when it was generated and says it can be out of date at once. Regenerate it with the same command; there is no background refresh. An agent still checks a note on use.
- It does not verify, update, re-date or rewrite any note, and it never changes the source repositories or the Git index.
- A listed note is a signal to inspect the code, not proof of an error. A note that is not listed is not proven correct.
- It does not read written notes and does not judge their content.

The report contains note names and repository-relative source paths, not machine paths. It still describes private projects: keep it in the ignored vault and do not commit it to the product repository.
