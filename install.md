# Install `uzime-brain`

Give your coding agent one prompt from this repository root:

> Read `install.md` and set up uzime-brain.

## Boundaries

- **Nothing is written before the developer explicitly approves a concrete preview.**
- Every global write outside this checkout goes through the previewed, hash-bound safe installer (`core/scripts/install.py` or `core/scripts/setup.py bootstrap`) with automatic backups and rollback.
- User identity, local repository paths, and notes belong inside the user-owned vault and local `machines.toml`, never inside tracked product files.

## 1. Detect (read-only)

Run read-only machine detection first (works even before installing `requirements.txt`):

```bash
python -B core/scripts/setup.py detect
```

Check the output:
- `checks.python_ok`: Python 3.12+ required.
- `checks.windows_store_alias`: if `true`, **do not** use `WindowsApps\python.exe` for MCP — create a `.venv` or pass `--python <persistent-python>` (the Windows Store alias hangs Codex's 10-second MCP startup timeout).
- `checks.ephemeral_uv_python`: if `true` (e.g. inside `uv run` temporary `builds-v0/.tmp*` environments), pass `--python <persistent-python>` (such as `.venv/bin/python` or `.venv\Scripts\python.exe`) to `bootstrap --with-mcp`; ephemeral `uv` build Pythons are refused so MCP configs and `--plan-hash` never point to deleted temp folders.
- `checks.requirements_importable`: if `false`, propose creating a local virtual environment (`python -m venv .venv` + `python -m pip install -r requirements.txt -e .`, or `uv tool install --editable .`) so pinned packages and the `brain` CLI are installed on `PATH`.
- Note which of the **5 supported agent clients** exist as real non-link directories and whether `vault/brain.toml`, `vault/vault.toml`, or an independent v2 vault in `~/.config/uzime-brain/machines.toml` already exists:
  1. **Claude Code (`~/.claude`):** skills -> `~/.claude/skills/<name>`, agent -> `~/.claude/agents/brain-reviewer.md`, MCP -> `~/.claude.json` (`mcpServers.uzime-brain`).
  2. **Codex (`~/.codex` / `$CODEX_HOME` + `~/.agents`):** skills -> `~/.agents/skills/<name>`, agent -> `~/.codex/agents/brain-reviewer.toml`, MCP -> `~/.codex/config.toml` (`# BEGIN uzime-brain:mcp-codex`).
  3. **Cursor (`~/.cursor`):** skills -> `~/.cursor/skills/<name>`, agent -> `~/.cursor/agents/brain-reviewer.md`, MCP -> `~/.cursor/mcp.json` (`mcpServers.uzime-brain`).
  4. **OpenCode (`~/.config/opencode` or `$XDG_CONFIG_HOME/opencode`):** skills -> `<opencode>/skills/<name>`, MCP -> `<opencode>/opencode.json` (`mcp.uzime-brain`).
  5. **Pi (`~/.pi/agent`):** skills -> `~/.pi/agent/skills/<name>` (CLI-first via `brain brief` when installed on `PATH`, or `python -B <Brain>/core/scripts/cli.py brief`; zero MCP config needed).

## 2. Preview once, ask once

If the vault is not initialized yet, generate a dry-run draft (no `--apply`). On `--format v2`, `init` reports `"create_folder": true|false` (creating a missing `<vault-dir>` on `--apply`) and renders a v2 `Me.local.md` referencing `brain.toml` and `machines.toml` (no `vault.toml`):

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

Generate a dry-run 5-client bootstrap preview (writes nothing; prints deterministic `plan_hash`; pass `--claude-dir`, `--codex-dir`, `--agents-dir`, `--cursor-dir`, `--opencode-dir`, or `--pi-dir` only when overriding auto-detection):

```bash
python -B core/scripts/setup.py bootstrap \
  --vault <vault-dir> \
  --machines ~/.config/uzime-brain/machines.toml \
  --with-mcp
```

Add `--copy` if the developer prefers managed file copies instead of links, and `--python <persistent-python>` when running under `uv run` or overriding `WindowsApps\python.exe` (pass the same `--python` on `--apply`). On Windows without Developer Mode, skill folders use NTFS junctions and single-file agent definitions automatically fall back to managed copies (`kind = "copy"`).

Present **one compact summary** to the developer showing:
1. Missing fields (if any) and proposed vault files (`brain.toml`, `Me.local.md`, `Projects.base`, and `machines.toml` with `default_vault`).
2. Planned skills, reviewer agents (`brain-reviewer.md` for Claude Code and Cursor, `brain-reviewer.toml` for Codex), and MCP entries (real absolute paths — never `${CLAUDE_PLUGIN_ROOT}`).
3. Exact `plan_hash` and install state path (`--state`, default `<vault>/.local/install`).
4. Any `refuse` steps or warnings.

Ask **one approval question** and stop until the developer replies yes.

## 3. Apply and verify

Only after approval, run `--apply` with the exact approved `plan_hash`:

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

Verify the installed state before reporting success:

```bash
python -B core/scripts/install.py status --state <vault-dir>/.local/install --check-drift
```

Confirm every installed item reports `"present_and_unmodified": true` and `"drifted": false`.

## Rollback

To cleanly undo the last bootstrap run and restore exact pre-install file bytes (without overwriting hand-edited entries):

```bash
python -B core/scripts/install.py rollback --state <vault-dir>/.local/install
```

## Optional: 10-second live staleness demo

Verify end-to-end Git staleness detection inside a disposable sandbox outside this checkout:

```bash
python -B core/scripts/demo.py --live-staleness --human
```

## Windows & Obsidian notes

- **Codex MCP (`~/.codex/config.toml`)** uses a `# BEGIN uzime-brain:mcp-codex sha256=...` managed block with **single-quoted TOML literal strings (`'C:\...'`)** so backslashes are never mangled.
- **Claude Code (`~/.claude.json`), Cursor (`~/.cursor/mcp.json`), and OpenCode (`opencode.json`)** use real absolute executable and script paths (override Claude's JSON target with `--claude-mcp <path>` if needed).
- **Obsidian (optional):** open `<vault-dir>` as the vault and open `Projects.base` for built-in table views (`Projects`, `Compiled Notes`, `Written, Wisdom & Savepoints`) with zero community plugins required.
