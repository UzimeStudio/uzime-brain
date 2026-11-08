# Project picker

Choosing which of your repositories Brain should know about. Two steps, then the import is the [Add Project](skills/add-project/SKILL.md) workflow.

```bash
python core/scripts/pick.py list vault/vault.toml
python core/scripts/pick.py map vault/vault.toml --id my-app --path /path/to/my-app
python core/scripts/pick.py map vault/vault.toml --id my-app --path /path/to/my-app --apply
```

## Local folder

`list` looks under `workspace.project_root` (two levels by default, up to four with `--depth`) and reports every folder that is a Git repository: its path, a suggested id, whether it is already mapped, and which well-known files it has (`package.json`, `composer.json`, `pyproject.toml`, `README.md`, `AGENTS.md` and a few more). It reads folder and file names only, never file contents, and writes nothing. It skips hidden folders, `node_modules`, `vendor`, build and virtual-environment folders and symbolic links, does not look inside a repository for more repositories, and stops at 200 results.

`map` adds one `[repos.<id>]` entry to the configuration. Without `--apply` it only prints the lines it would add. With `--apply` it appends them to the end of the file, so your comments and existing entries stay byte for byte, then loads the configuration again; if the new entry does not resolve to the chosen repository the original file is restored. The path is stored relative to `project_root` when the repository is inside it, otherwise absolute.

It refuses an id that is already mapped (an existing entry is never changed), a repository already mapped under another id, a path that is not the root of a Git working tree, and an id that is not lowercase letters, digits and hyphens.

## GitHub

Brain does not fetch repositories by itself. If the project exists only on GitHub, the agent asks your permission, shows the exact `git clone` command and target folder (inside `project_root`), and runs it only after you agree. Then pick the clone as above. A URL alone is not a mapping.

## After mapping

Mapping only tells Brain where a repository lives. It imports nothing and verifies nothing. Ask the agent to add the project with the id you chose; it shows the note drafts and writes only after you approve them.
