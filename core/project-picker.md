# Project picker

Choosing which of your repositories Brain should know about. Two steps, then the import is the [Add Project](skills/add-project/SKILL.md) workflow.

```bash
python core/scripts/pick.py list vault/vault.toml [--depth 1-4]
python core/scripts/pick.py map vault/vault.toml --id my-app --path /path/to/my-app [--apply]
python core/scripts/pick.py map /path/to/vault/brain.toml [--machines /path/to/machines.toml] --id my-app --path /path/to/my-app [--apply]
python core/scripts/pick.py resolve /path/to/vault/brain.toml [--machines /path/to/machines.toml] (--id my-app | --cwd .)
```

## Local folder

`list` (supports `--machines PATH` for v2 `brain.toml`) looks under `workspace.project_root` (two levels by default, up to four with `--depth`) and reports every folder that is a Git repository: its path, a suggested id, whether it is already mapped, and which well-known files it has (`package.json`, `composer.json`, `pyproject.toml`, `README.md`, `AGENTS.md`, `docs/process.md` and a few more). It reads folder and file names only, never file contents, and writes nothing. It skips hidden folders, `node_modules`, `vendor`, build and virtual-environment folders and symbolic links, does not look inside a repository for more repositories, and stops at 200 results.

`map` adds one `[repos.<id>]` entry. For v1 `vault.toml`, it appends to `vault.toml`. For v2 `brain.toml`, it writes machine-local paths to `--machines PATH` (defaulting to `UZIME_BRAIN_MACHINES` or `~/.config/uzime-brain/machines.toml`, recording `default_vault` and `[vaults.<id>].path` when creating a new file) and also declares `[repos.<id>]` in `brain.toml` if not yet listed (`would_append_brain` in dry-run). Without `--apply` it writes nothing and creates no folder. With `--apply` it appends atomically so comments and existing entries stay intact, reloads the configuration, and restores both files if validation fails. The path is stored relative to `project_root` (or `machines.toml`'s folder when `project_root` is unset) when inside it, otherwise absolute.

`resolve` is read-only: given `--id ID` or `--cwd DIR` (defaulting to `.`), it resolves the mapped repository root and reports whether `docs/process.md` exists (reporting declared-but-unmapped v2 repositories clearly).

It refuses an id that is already mapped (an existing entry is never changed), a repository already mapped under another id, a path that is not the root of a Git working tree, and an id that is not lowercase letters, digits and hyphens.

## GitHub

Brain does not fetch repositories by itself. If the project exists only on GitHub, the agent asks your permission, shows the exact `git clone` command and target folder (inside `project_root`), and runs it only after you agree. Then pick the clone as above. A URL alone is not a mapping.

## After mapping

Mapping only tells Brain where a repository lives. It imports nothing and verifies nothing. Ask the agent to add the project with the id you chose; it shows the note drafts and writes only after you approve them.
