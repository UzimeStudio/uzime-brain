# Setup tools

The [Setup skill](skills/setup/SKILL.md) asks the questions and keeps the approval boundary. `setup.py` is the deterministic part: it writes only what you approved and never overwrites.

```bash
python core/scripts/setup.py detect
python core/scripts/setup.py init --vault vault --name "Ada" --reading-language en --reply-language tr --time-zone Europe/Istanbul --project-root ~/Projects
python core/scripts/setup.py init --vault ~/brain-vault --format v2 --machines ~/.config/uzime-brain/machines.toml --name "Ada" --reading-language en --reply-language tr --time-zone Europe/Istanbul --project-root ~/Projects
python core/scripts/setup.py init ... --apply
python core/scripts/setup.py scaffold --vault ~/brain-vault [--machines ~/.config/uzime-brain/machines.toml] --format v2 --apply
python core/scripts/setup.py bootstrap --vault ~/brain-vault --machines ~/.config/uzime-brain/machines.toml --with-mcp [--python /path/to/persistent/python] [--copy | --link]
python core/scripts/setup.py sync [--vault ~/brain-vault] [--copy | --link] [--keep-modified] [--apply --plan-hash HASH]
python core/scripts/setup.py attribution --target claude=~/.claude/settings.json --output vault/.local/specs/attribution.toml
python core/scripts/setup.py skills --folder claude=~/.claude/skills --folder codex=~/.agents/skills --mode link --output vault/.local/specs/skills.toml
python core/scripts/setup.py agents --client claude --folder claude=~/.claude/agents --mode link --output vault/.local/specs/agents.toml
```

## detect

Read-only. Prints JSON with what Setup can propose from this machine so the agent can show one prefilled form instead of asking each question: `checks` (Python and Git versions, whether Python is a Windows Store alias or an ephemeral `uv` build Python via `windows_store_alias` and `ephemeral_uv_python`, whether the pinned requirements import), `identity.name` (the Git global `user.name`), `languages` (from `LC_ALL`, `LC_MESSAGES`, `LANG` or `LANGUAGE`, or the Windows display language), `time_zone` (from `TZ`, `/etc/localtime`, `/etc/timezone`, or on Windows the `TimeZoneKeyName` registry key mapped to an IANA zone via CLDR), `project_root_candidates` (common project folders and Brain's parent folder with their repository counts, at most five), `agents` (whether real non-link folders and files exist for Claude Code, Codex, Cursor, OpenCode and Pi, and for Codex whether a non-empty `AGENTS.override.md` exists), `configured_vault` (resolved `vault_root`, `config_path`, `machines_path` and `schema_version` when a vault is already configured, otherwise `null`), `existing_files` (`vault.toml`, `brain.toml`, `Me.local.md`) and `missing` (the fields nothing was found for). Every detected value carries its `source`. It does not open any agent memory, settings, instruction file or transcript, writes nothing and makes no network or model call. A detected value is a proposal for the developer to confirm, not an approval to write.

## init

Supports two formats:

- **v1 (`--format v1`, default):** requires `<vault>` to exist already; fills [vault.toml](templates/vault.toml) and [Me.local.md](templates/Me.local.md) and writes `<vault>/vault.toml` and `<vault>/Me.local.md`.
- **v2 (`--format v2`):** reports `"create_folder": true|false` and creates missing `<vault>` directories on `--apply` (refusing symlinked or non-directory ancestors); writes portable `<vault>/brain.toml`, a v2 `<vault>/Me.local.md` (referencing `brain.toml` and `machines.toml` with no `vault.toml` mention), `<vault>/Projects.base`, and—when `--machines PATH` is given—a local `machines.toml` outside `<vault>` recording `default_vault`, `[vaults.<id>].path`, and optional `[workspace].project_root` (paths inside `<vault>` are refused so portable vaults never hold machine-local mappings).

Without `--apply` it only prints drafts. It checks each answer (one line, language identifiers like `en`, valid IANA time zone), renders values through TOML-safe quoting, loads the result with the [configuration checker](configuration.md) before writing anything, refuses symlinked vault or parent folders, and removes written files if post-write validation fails. Existing files are never overwritten. It prints a short explanation of how translation works: shared files stay English, replies use your reply language, and a translation is produced on request and not kept as a second copy unless a file is asked for.

## scaffold

Adds what a vault is missing and never replaces a file: `Vault Map.md` (the vault's table of contents), `Log.md` (an append-only history), a placeholder `Projects.md` that [index.py](project-index.md) later fills, `inbox/`, `areas/`, and four note templates in `templates/` for Obsidian's Templates plugin. On a v2 vault (`brain.toml` or `--format v2`), it also creates `projects/`, `wisdom/`, `wisdom/decisions/`, `wisdom/patterns/`, `wisdom/mistakes/`, and `Projects.base` so `lint.py` and Obsidian Bases work right away. With `--example` it copies the fictional Shelf project under `example/`, outside `projects/`, so Brain's tools do not check it. Without `--apply` it lists what it would create and what it keeps; with `--apply` it creates missing files exclusively and rolls back partial writes on error. When `--vault` is omitted, `scaffold` resolves the active vault automatically (honoring `--machines PATH` or `UZIME_BRAIN_MACHINES` for portable v2 vaults).

## attribution, skills and agents

Each writes an install spec and nothing else; preview and apply it with [install.py](install.md). `attribution` writes the optional Claude Code setting that hides the commit trailer and pull request line. `skills` writes a spec that links (`--mode link`, default) or copies (`--mode copy`, `schema_version = 2`) all of Brain's skills (or those named with `--skill`) into one or more client skill folders. Setup pre-selects this step, because skills that are not linked or copied cannot be found from other projects; it is still previewed and approved like every other write. An existing spec is never overwritten.

Client discovery locations:
- **Claude Code:** personal skills at `~/.claude/skills/<name>/SKILL.md`, reviewer agent at `~/.claude/agents/brain-reviewer.md`, instructions at `~/.claude/CLAUDE.md`, MCP in `~/.claude.json`.
- **Codex:** personal skills at `~/.agents/skills/<name>/SKILL.md`, reviewer agent at `~/.codex/agents/brain-reviewer.toml`, global instructions and `config.toml` in `~/.codex` (or `CODEX_HOME`). Codex reads `AGENTS.override.md` there first when it exists and is not empty and ignores `AGENTS.md` then, so target the override file in that case.
- **Cursor:** skills at `~/.cursor/skills/<name>/SKILL.md`, reviewer agent at `~/.cursor/agents/brain-reviewer.md`, MCP in `~/.cursor/mcp.json`.
- **OpenCode:** skills at `~/.config/opencode/skills/<name>/SKILL.md` (or `$XDG_CONFIG_HOME/opencode/skills`), MCP in `opencode.json`.
- **Pi:** skills at `~/.pi/agent/skills/<name>/SKILL.md` (CLI-first via `brain brief`, no MCP file needed).

`agents` supports `--client claude`, `--client codex`, and `--client cursor` (with `--mode link` or `--mode copy`) to install the byte-synced read-only `brain-reviewer` definition.

## bootstrap

Previews or applies skills, `brain-reviewer` agent definitions, and optional `--with-mcp` read-only MCP entries across all five supported clients in one hash-bound plan. By default it auto-detects real non-link client directories under `$HOME` (`~/.claude`, `~/.codex` / `$CODEX_HOME` + `~/.agents`, `~/.cursor`, `~/.config/opencode` / `$XDG_CONFIG_HOME/opencode`, `~/.pi/agent`), or targets only explicit `--claude-dir`, `--codex-dir`, `--agents-dir`, `--cursor-dir`, `--opencode-dir`, and `--pi-dir` overrides. On Windows without Developer Mode, skill directories use NTFS junctions while single-file reviewer agents automatically fall back to managed copies; wheel installs outside a Git checkout default to managed copies for both (`--copy` forces managed copies in a checkout, while `--link` opts wheel installs back into symlinks/junctions; combining `--copy` and `--link` is refused). With `--with-mcp`, Windows Store `WindowsApps\python*.exe` aliases and ephemeral `uv` / `uvx` cache Pythons (`builds-v0/.tmp*`, `archive-v*/`, `environments-v*/`) are refused up front unless `--python <absolute-python-path>` points to a persistent interpreter (such as `.venv/bin/python`, `.venv\Scripts\python.exe`, or a persistent `uv tool install` environment), Codex `config.toml` gets a hash-comment managed block using single-quoted TOML literal paths, and Claude Code, Cursor, and OpenCode (`mcp.servers.uzime-brain`, warning if `opencode.jsonc` is present) receive exact JSON keys backed up under `--state` (default `<vault>/.local/install`). Applying `bootstrap` records `<state>/profile.json` for zero-flag refreshes and, when `--machines` is passed for a `brain.toml` vault, ensures `default_vault` and `[vaults.<id>].path` are recorded in `machines.toml`.

## sync

Rebuilds a fresh 5-client install plan from `<state>/profile.json` (or synthesizes one from an active ledger) so upgrades do not require repeating original `bootstrap` flags. Supports `--copy` and `--link` mode transitions, `--keep-modified` to skip hand-edited Brain items with warnings instead of blocking, automatic cleanup of retired v0.1.0 skill links/copies owned by Brain, and hash-locked `--apply --plan-hash HASH`.
