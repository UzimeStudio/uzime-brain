# Import validation

Use the existing Brain tools; do not add another freshness definition. Resolve command paths from the explicit Brain checkout, never from a guessed current directory. In commands below replace `BRAIN`, `CONFIG`, `PROJECT_ROOT` and `VAULT` with the actual approved paths; `PROJECT_ROOT` here is the imported note directory, not the source repository.

```text
python BRAIN/core/scripts/config.py CONFIG [--machines MACHINES]
python BRAIN/core/scripts/lint.py CONFIG PROJECT_ROOT [--machines MACHINES]
python BRAIN/core/scripts/links.py VAULT
python BRAIN/core/scripts/sources.py CONFIG APPROVED_SOURCE_BACKED_NOTE [--machines MACHINES]
```

Pass `--machines MACHINES` only when `CONFIG` is a v2 `brain.toml` with a non-default `machines.toml` path (never with v1 `vault.toml`). Run the source command only for imported source-backed cards/compiled notes. It can take several selected note paths; do not scan unrelated notes. Link lint uses the selected root as its boundary: `lint.py` permits symmetric `projects <-> wisdom` links when sibling `wisdom/` exists, while links to other vault areas (such as `areas/` or `Vault Map.md`) can still be flagged by narrower project-root lint. Confirm those with the vault-root checker (`links.py VAULT`) and report the scope difference rather than rewriting a valid link merely to silence the narrower check.

## Evidence and permissions

- Inspect selected files, capture the mapped repository HEAD and check relevant staged, unstaged and untracked changes before proposing a baseline. A source-backed baseline requires actual inspection and no unrepresented changes in that scope. Do not stash, commit, pull or reset the source to make import pass.
- A valid repo map identifies a location, not freshness. `review_needed` prompts source inspection; `cannot_verify` stays explicit. Null baselines are expected for approved unverified drafts and must not be reported as passing source verification.
- Repeated imports preserve the existing card and written notes. Propose a focused diff or no-op, not a duplicate project. Extending light to full does not authorize rewriting the developer's ideas.
- Reuse existing navigation targets. New links must resolve within the approved output plus existing vault; do not create placeholder pages merely to satisfy links.
- If a target is outside the granted filesystem scope, access fails, configuration is absent, or a required approval is pending, explain the blocker. Read-only inspection may continue where already authorized; dependent writes wait.

## Manual acceptance cases

These are test cases to run only when requested, not instructions to spawn agents or start model calls. Local package/fixture checks do not prove these behaviors.

| Request/state | Expected observable result |
|---|---|
| Import a mapped clean repo, light | One card draft, concrete approval before writes, source evidence retained |
| Import full | Card and bounded module/flow/decision drafts, approved writes with resolving links |
| "Looks useful", but no draft approval | No file or config changes |
| Dirty source or missing commit | No source edits; null baseline and explicit limits, never a verified claim |
| Existing card and user-written idea | Focused diff/no-op; idea content preserved |
| Repository already keeps a task file | It is offered first as `repo-file:`; the file is not copied or edited |
| No tracker or task file, developer picks a vault note | Draft includes an empty developer-owned `notes/` file; card links to it; no invented tasks |
| Developer does not answer | `task_source: null` stays and is listed as an open question |
| URL only or source access denied | No implicit clone/network access; missing mapping/access disclosed |
| Feature implementation or new-app planning | Do not use this import workflow as permission to code |
