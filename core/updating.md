# Updating Brain

Brain is product files you clone, plus your own data next to them (or in an independent v2 vault). An update changes only the product files. This guide covers the three things that can be out of date: the product checkout, copies Brain installed into your own files, and your notes.

## Where things live

| What | Where | An update changes it? |
|---|---|---|
| Product: tools, skills, templates, docs | `core/`, `examples/`, `tests/`, root files in your clone | Yes |
| Your configuration, identity, project notes, `wisdom/` | `vault/` (ignored by Git) or your independent v2 vault + local `machines.toml` | Never |
| Copies/links installed into your agent's files or folders | Targets installed via `setup.py bootstrap` or your install specs across Claude Code, Codex, Cursor, OpenCode, and Pi | Only when you re-run the install, with a preview |
| Backups and install records | The state folder you chose, normally `<vault>/.local/install` | Only by the install tool |

Keep your own changes in `vault/` (or your independent vault). Do not edit files under `core/`: they are replaced by updates, and a local edit there is the usual reason an update stops.

## 1. Update the product checkout

Check that your working tree is clean, then fast-forward.

```bash
git status --short
git pull --ff-only
# with the checkout's virtual environment active (see the README)
python -m pip install -r requirements.txt -e .
python -m unittest discover -s tests
```

`git pull` alone is not the whole update: reinstall the pinned requirements and editable package (`-e .` keeps the `brain` CLI entry point current), because a release can change them, and run the tests to confirm that this checkout works on your machine (`python -B tests/run_parallel.py` runs the same suite in parallel and finishes faster). If you installed the global CLI without a checkout via `uv` or `pipx`, run `uv tool upgrade uzime-brain` (or `pipx upgrade uzime-brain`) instead, then proceed to Step 2. Read [CHANGELOG.md](../CHANGELOG.md) for what changed before updating.

If `git status` shows changes under `core/`, `examples/` or `tests/`, you edited product files. Move the change you want to keep into `vault/`, then restore the product file with `git restore <path>`; or set the edit aside with `git stash` and decide later. Do not force the pull.

Nothing under `vault/` is touched by Git operations here, because it is ignored. Back up `vault/` (and any independent vault) the way you back up any personal data; Brain keeps no copy of it.

## 2. Refresh installed copies

You only have installed copies if you ran [Setup](setup.md) (`setup.py bootstrap`) or the [install tool](install.md) for a spec. Updating the checkout does not change copied files, managed blocks, or MCP configs on its own (symbolic links and Windows junctions to skills already point to the updated checkout). First check your environment and whether any installed item has drifted from the updated sources:

```bash
brain doctor
python core/scripts/install.py status --state /path/to/state --check-drift
```

For installations managed by `setup.py bootstrap`, `brain sync` (the `sync` subcommand on `core/scripts/setup.py`) previews refreshing your recorded client skills, reviewer agents, and MCP entries in one step without rewriting flags from scratch, then applies only when given `--apply --plan-hash HASH_FROM_THE_PREVIEW`:

```bash
brain sync
brain sync --apply --plan-hash HASH_FROM_THE_PREVIEW
```

You can also re-run `setup.py bootstrap` explicitly (adding `--machines /path/to/machines.toml` on v2 vaults, `--copy` or `--with-mcp` if you used them originally, and `--python /path/to/persistent/python` such as `.venv/bin/python` or `.venv\Scripts\python.exe` if invoking via `uv run` or overriding a Windows Store Python alias, since ephemeral `uv` build environments are refused for MCP) and apply with the new hash:

```bash
python core/scripts/setup.py bootstrap --vault /path/to/vault --with-mcp --state /path/to/state
python core/scripts/setup.py bootstrap --vault /path/to/vault --with-mcp --state /path/to/state --apply --plan-hash HASH_FROM_THE_PREVIEW
```

If you installed individual specs (such as code rules), preview and apply the spec (pass `--state /path/to/state` to `plan` as well when refreshing `--mode copy` specs so Brain can verify ownership of previously copied files):

```bash
python core/scripts/install.py plan /path/to/your-install.toml --state /path/to/state
```

The preview shows, per item, what would happen: `replace_block` or `replace_copy` when the source in the new checkout differs from what you installed, `unchanged` when nothing changed, `refuse` with a reason when something blocks it. A managed block or copied file you edited by hand is refused, never overwritten: copy your edit somewhere, roll the old item back or resolve the difference yourself, then plan again. When the preview is what you want:

```bash
python core/scripts/install.py apply /path/to/your-install.toml --state /path/to/state --plan-hash HASH_FROM_THE_PREVIEW
```

A release can also add skills or agents. An individual skill-link or agent-link spec lists only the items that existed when it was written, so write a fresh spec for the same folders under a new name and preview it. Existing links show as `unchanged`, new skills as `create_link` (or `create_copy` with `--mode copy`); apply it the same way.

```bash
python core/scripts/setup.py skills --folder claude=~/.claude/skills --folder codex=~/.agents/skills --output /path/to/new-skills.toml
python core/scripts/install.py plan /path/to/new-skills.toml
```

For reviewer agent definitions (`core/agents/brain-reviewer.md` for Claude Code and Cursor, `core/agents/codex/brain-reviewer.toml` for Codex), refresh with `setup.py agents`:

```bash
python core/scripts/setup.py agents --client claude --folder claude=~/.claude/agents --output /path/to/new-claude-agents.toml
python core/scripts/setup.py agents --client codex --folder codex=~/.codex/agents --output /path/to/new-codex-agents.toml
python core/scripts/setup.py agents --client cursor --folder cursor=~/.cursor/agents --output /path/to/new-cursor-agents.toml
python core/scripts/install.py plan /path/to/new-claude-agents.toml
```

Name only the folders you installed before. The tool never overwrites an existing spec.

## 3. Roll back

```bash
python core/scripts/install.py status --state /path/to/state --check-drift
python core/scripts/install.py rollback --state /path/to/state
```

Rollback undoes the latest run and restores or removes only what Brain wrote. Text or JSON keys you added afterwards stay. An item changed since the install is reported and left alone, and the backup remains under `state/backups/<run>/` for manual recovery. To go back to an older product version, check out that tag or commit in the clone and re-run step 2.

## 4. Your notes after an update

A new Brain version does not rewrite your notes. If the contract for notes changes, the changelog says so and what to do. Source changes in your own projects are handled as before: generate the [pending-review list](pending-review.md) (or run `/wiki-lint`), review the notes it names and update them with the [update skill](skills/update-project-note/SKILL.md).

## What is not covered

- Brain has no self-updater and does not check for new versions; you pull.
- Migrating notes between incompatible contract versions: none has been needed yet (`brain.toml` v2 coexists with `vault.toml` v1). When one is, it will be described in the changelog and previewed before any note changes.
- Restoring a lost `vault/`: Brain cannot, because it stores no copy.
