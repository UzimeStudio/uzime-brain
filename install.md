# Install `uzime-brain`

Run one prompt from this repository root in your coding agent:

> Read `install.md` and set up uzime-brain.

## Boundaries

- **Preview before write:** nothing is written anywhere until the developer explicitly approves a concrete preview.
- **Reversible global wiring:** every write outside this checkout goes through the hash-bound safe installer (`core/scripts/setup.py bootstrap` or `core/scripts/install.py`) with automatic backups and rollback.
- **Data ownership:** identity, notes, and local repository paths stay inside the user-owned vault (`brain.toml`, `Me.local.md`) and `~/.config/uzime-brain/machines.toml` — never in tracked product files.

## 1. Detect (read-only)

Run read-only machine detection first (pure stdlib; works before installing `requirements.txt`):

```bash
python -B core/scripts/setup.py detect
```

Inspect the JSON output:
- `checks.python_ok`: Python 3.12+ is required.
- `checks.windows_store_alias`: if `true`, **do not** use `WindowsApps\python.exe` for MCP (it stalls Codex's 10-second MCP startup timeout) — create a `.venv` or pass `--python <persistent-python>`.
- `checks.ephemeral_uv_python`: if `true` (e.g. `uv run` temporary `builds-v0/.tmp*` environments), pass `--python <persistent-python>` (such as `.venv/bin/python` or `.venv\Scripts\python.exe`) to `bootstrap --with-mcp`; ephemeral `uv` Pythons are refused so MCP configs and `--plan-hash` never point to deleted temp directories.
- `checks.requirements_importable`: if `false`, propose creating `.venv` and running `python -m pip install -r requirements.txt -e .` (or `uv tool install --editable .`) so pinned packages and the `brain` CLI are available.
- Check whether a vault already exists (`~/.config/uzime-brain/machines.toml`, `vault/brain.toml`, or `vault/vault.toml`) and which of the **5 supported agent clients** exist as real non-link directories:

| Client | Detected directory | Installed wiring (`bootstrap --with-mcp`) |
|---|---|---|
| **Claude Code** | `~/.claude` | Skills -> `~/.claude/skills/<name>`, agent -> `~/.claude/agents/brain-reviewer.md`, MCP -> `~/.claude.json` (`mcpServers.uzime-brain`) |
| **Codex** | `~/.codex` (`$CODEX_HOME`) + `~/.agents` | Skills -> `~/.agents/skills/<name>`, agent -> `~/.codex/agents/brain-reviewer.toml`, MCP -> `~/.codex/config.toml` (`# BEGIN uzime-brain:mcp-codex`) |
| **Cursor** | `~/.cursor` | Skills -> `~/.cursor/skills/<name>`, agent -> `~/.cursor/agents/brain-reviewer.md`, MCP -> `~/.cursor/mcp.json` (`mcpServers.uzime-brain`) |
| **OpenCode** | `~/.config/opencode` (`$XDG_CONFIG_HOME/opencode`) | Skills -> `<opencode>/skills/<name>`, MCP -> `<opencode>/opencode.json` (`mcp.uzime-brain`) |
| **Pi** | `~/.pi/agent` | Skills -> `~/.pi/agent/skills/<name>` (CLI-first via `brain brief` or `python -B <Brain>/core/scripts/cli.py brief`; no MCP config needed) |

## 2. Preview once, ask once

If no vault is configured yet, run a dry-run v2 draft (no `--apply`). On `--format v2`, `init` reports `"create_folder": true|false` (creating `<vault-dir>` on `--apply` if missing) and previews `brain.toml`, `Me.local.md`, `Projects.base`, and `machines.toml`:

```bash
python -B core/scripts/setup.py init \
  --vault <vault-dir> \
  --format v2 \
  --machines ~/.config/uzime-brain/machines.toml \
  --name "<name>" \
  --reading-language "<lang>" \
  --reply-language "<lang>" \
  --time-zone "<IANA-tz>" \
  --project-root "<projects-dir>"
```

Generate a dry-run 5-client bootstrap preview (writes nothing; prints a deterministic `plan_hash`; pass `--claude-dir`, `--codex-dir`, `--agents-dir`, `--cursor-dir`, `--opencode-dir`, or `--pi-dir` only when overriding auto-detection):

```bash
python -B core/scripts/setup.py bootstrap \
  --vault <vault-dir> \
  --machines ~/.config/uzime-brain/machines.toml \
  --with-mcp
```

Add `--copy` if the developer prefers managed file copies over links, and `--python <persistent-python>` when running under `uv run` or bypassing `WindowsApps\python.exe` (pass the same flags on `--apply`). On Windows without Developer Mode, skill directories use NTFS junctions and single-file reviewer agents automatically fall back to managed copies (`kind = "copy"`).

Present **one compact summary** covering:
1. Missing fields (if any) and proposed vault files (`brain.toml`, `Me.local.md`, `Projects.base`, and `machines.toml` with `default_vault`).
2. Planned skills, reviewer agents (`brain-reviewer.md` for Claude Code and Cursor, `brain-reviewer.toml` for Codex), and MCP entries (real absolute paths — never `${CLAUDE_PLUGIN_ROOT}`).
3. Exact `plan_hash` and install state path (`--state`, default `<vault-dir>/.local/install`).
4. Any `refuse` steps or warnings.

Ask **one approval question** and stop until the developer confirms.

## 3. Apply and verify

Only after approval, apply using the exact approved `plan_hash`:

```bash
python -B core/scripts/setup.py init --vault <vault-dir> --format v2 --machines ~/.config/uzime-brain/machines.toml \
  --name "<name>" --reading-language "<lang>" --reply-language "<lang>" --time-zone "<IANA-tz>" --project-root "<projects-dir>" --apply

python -B core/scripts/setup.py scaffold --vault <vault-dir> --format v2 --apply

python -B core/scripts/setup.py bootstrap \
  --vault <vault-dir> \
  --machines ~/.config/uzime-brain/machines.toml \
  --with-mcp \
  --apply \
  --plan-hash <HASH>
```

Verify the installed state before reporting completion:

```bash
python -B core/scripts/install.py status --state <vault-dir>/.local/install --check-drift
```

Confirm every installed item reports `"present_and_unmodified": true` and `"drifted": false`.

## Rollback

Undo the last bootstrap run and restore exact pre-install file bytes without overwriting hand-edited entries:

```bash
python -B core/scripts/install.py rollback --state <vault-dir>/.local/install
```

## Optional: 10-second live staleness demo

Verify end-to-end Git staleness detection inside a disposable sandbox outside this checkout:

```bash
python -B core/scripts/demo.py --live-staleness --human
```

## Platform & Obsidian notes

- **Codex MCP (`~/.codex/config.toml`):** writes a `# BEGIN uzime-brain:mcp-codex sha256=...` managed block using single-quoted TOML literal strings (`'C:\...'`) so Windows backslashes are never mangled.
- **Claude Code (`~/.claude.json`), Cursor (`~/.cursor/mcp.json`), and OpenCode (`opencode.json`):** register real absolute Python and `mcp.py` paths (override Claude's target file with `--claude-mcp <path>` if needed).
- **Obsidian (optional):** open `<vault-dir>` as the vault and open `Projects.base` for built-in table views (`Projects`, `Compiled Notes`, `Written, Wisdom & Savepoints`) with zero community plugins required.
