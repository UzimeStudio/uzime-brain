# Install `uzime-brain`

From a cloned checkout, open this repository root in your coding agent and run one prompt:

> Read `install.md` and set up uzime-brain.

If you prefer a global CLI without keeping a source checkout (`uv` or `pipx`), install `brain` first (`uv tool install git+https://github.com/UzimeStudio/uzime-brain.git` or `pipx install git+https://github.com/UzimeStudio/uzime-brain.git`) and run the same steps via `brain setup ...` instead of `python -B core/scripts/setup.py ...`. Every command below is single-line so it runs unchanged in `bash`, `zsh`, and Windows PowerShell.

## Boundaries

- **Preview before write:** nothing is written anywhere until the developer explicitly approves a concrete preview.
- **Reversible global wiring:** every write outside this checkout goes through the hash-bound safe installer (`core/scripts/setup.py bootstrap` or `core/scripts/install.py`) with cross-OS file locking, automatic backups, and rollback.
- **Data ownership:** identity, notes, and local repository paths stay inside the user-owned vault (`brain.toml`, `Me.local.md`) and `~/.config/uzime-brain/machines.toml` — never in tracked product files.

## 1. Detect (read-only)

Run read-only machine detection first (`python3` on Linux/macOS before activating `.venv`, `python` inside `.venv` or on Windows; pure stdlib, works before installing `requirements.txt`):

```bash
python -B core/scripts/setup.py detect
```

Inspect the JSON output:
- `checks.python_ok`: Python 3.12+ is required.
- `checks.windows_store_alias`: if `true`, **do not** use `WindowsApps\python.exe` for MCP (it stalls Codex's 10-second MCP startup timeout) — create `.venv` (`python -m venv .venv`) or pass `--python <persistent-python>`.
- `checks.ephemeral_uv_python`: if `true` (transient `uv run` / `uvx` cache environments), pass `--python <persistent-python>` (such as `.venv/bin/python`, `.venv\Scripts\python.exe`, or a persistent `uv tool install` environment) to `bootstrap --with-mcp`.
- `checks.requirements_importable`: if `false`, propose creating `.venv` (`python3 -m venv .venv` on Linux/macOS, `python -m venv .venv` on Windows), activating it, and running `python -m pip install -r requirements.txt -e .` so pinned packages and the `brain` CLI are available.
- Check whether a vault already exists (`~/.config/uzime-brain/machines.toml`, `vault/brain.toml`, or `vault/vault.toml`) and which of the **5 supported agent clients** exist as real non-link directories:

| Client | Detected directory | Installed wiring (`bootstrap --with-mcp`) |
|---|---|---|
| **Claude Code** | `~/.claude` | Skills -> `~/.claude/skills/<name>`, agent -> `~/.claude/agents/brain-reviewer.md`, MCP -> `~/.claude.json` (`mcpServers.uzime-brain`) |
| **Codex** | `~/.codex` (`$CODEX_HOME`) + `~/.agents` | Skills -> `~/.agents/skills/<name>`, agent -> `~/.codex/agents/brain-reviewer.toml`, MCP -> `~/.codex/config.toml` (`# BEGIN uzime-brain:mcp-codex`) |
| **Cursor** | `~/.cursor` | Skills -> `~/.cursor/skills/<name>`, agent -> `~/.cursor/agents/brain-reviewer.md`, MCP -> `~/.cursor/mcp.json` (`mcpServers.uzime-brain`) |
| **OpenCode** | `~/.config/opencode` (`$XDG_CONFIG_HOME/opencode`) | Skills -> `<opencode>/skills/<name>`, MCP -> `<opencode>/opencode.json` (`mcp.servers.uzime-brain`; warns if `opencode.jsonc` exists) |
| **Pi** | `~/.pi/agent` | Skills -> `~/.pi/agent/skills/<name>` (CLI-first via `brain brief` or `python -B <Brain>/core/scripts/cli.py brief`; no MCP config needed) |

## 2. Preview once, ask once

If no vault is configured yet, run a dry-run v2 draft (no `--apply`). On `--format v2`, `init` reports `"create_folder": true|false` (creating `<vault-dir>` on `--apply` if missing) and previews `brain.toml`, `Me.local.md`, `Projects.base`, and `machines.toml`:

```bash
python -B core/scripts/setup.py init --vault <vault-dir> --format v2 --machines ~/.config/uzime-brain/machines.toml --name "<name>" --reading-language "<lang>" --reply-language "<lang>" --time-zone "<IANA-tz>" --project-root "<projects-dir>"
```

Generate a dry-run 5-client bootstrap preview (writes nothing; prints a deterministic `plan_hash`):

```bash
python -B core/scripts/setup.py bootstrap --vault <vault-dir> --machines ~/.config/uzime-brain/machines.toml --with-mcp
```

Wheel / `uv tool` / `pipx` installs default to managed copies (`--mode copy`); pass `--copy` from a source checkout if copies are preferred over links, and `--python <persistent-python>` when overriding the current interpreter. Present **one compact summary** covering missing fields, proposed vault files, planned skills/agents/MCP paths, exact `plan_hash`, and any `refuse` warnings. Ask **one approval question** and stop until confirmed.

## 3. Apply and verify

Only after approval, apply using the exact approved `plan_hash`:

```bash
python -B core/scripts/setup.py init --vault <vault-dir> --format v2 --machines ~/.config/uzime-brain/machines.toml --name "<name>" --reading-language "<lang>" --reply-language "<lang>" --time-zone "<IANA-tz>" --project-root "<projects-dir>" --apply
python -B core/scripts/setup.py scaffold --vault <vault-dir> --format v2 --apply
python -B core/scripts/setup.py bootstrap --vault <vault-dir> --machines ~/.config/uzime-brain/machines.toml --with-mcp --apply --plan-hash <HASH>
```

Verify zero drift and run self-service diagnostics (including an in-process MCP loopback check):

```bash
python -B core/scripts/install.py status --state <vault-dir>/.local/install --check-drift
brain doctor
```

After future updates (`git pull` or `uv tool upgrade uzime-brain`), preview and refresh all installed clients via `brain sync` (`setup.py sync`).

## Rollback & live sandbox demo

```bash
python -B core/scripts/install.py rollback --state <vault-dir>/.local/install
python -B core/scripts/demo.py --live-staleness --human
```

## Platform & Obsidian notes

- **Codex MCP (`~/.codex/config.toml`):** writes a `# BEGIN uzime-brain:mcp-codex sha256=...` managed block using single-quoted TOML literal strings (`'C:\...'`) so Windows backslashes are never mangled.
- **Claude Code (`~/.claude.json`), Cursor (`~/.cursor/mcp.json`), and OpenCode (`opencode.json`):** register real absolute Python and `mcp.py` paths (override Claude's target file with `--claude-mcp <path>` if needed).
- **Obsidian (optional):** open `<vault-dir>` as the vault and open `Projects.base` for built-in table views (`Projects`, `Compiled Notes`, `Review Due`, `Written, Wisdom & Savepoints`) with zero community plugins required.
