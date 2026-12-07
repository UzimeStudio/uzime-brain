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
- `checks.python_ok`: Python 3.12+ recommended.
- `checks.windows_store_alias`: if `true`, **do not** use `WindowsApps\python.exe` for MCP — create a `.venv` or pass `--python <real-python>` (the Windows Store alias hangs Codex's 10-second MCP startup timeout).
- `checks.requirements_importable`: if `false`, propose creating a local virtual environment (`python -m venv .venv` + `pip install -r requirements.txt`, or running with `uv`).
- Note which agent directories exist (`~/.claude`, `~/.codex` / `$CODEX_HOME`, `~/.agents`) and whether `vault/brain.toml` or `vault/vault.toml` already exists.

## 2. Preview once, ask once

If the vault is not initialized yet, generate a dry-run draft (no `--apply`):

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

Generate a dry-run agent bootstrap preview (writes nothing; prints deterministic `plan_hash`):

```bash
python -B core/scripts/setup.py bootstrap \
  --vault <vault-dir> \
  --machines ~/.config/uzime-brain/machines.toml \
  --with-mcp
```

Add `--copy` if the developer prefers managed file copies instead of links. On Windows without Developer Mode, skill folders use NTFS junctions and single-file agent definitions automatically fall back to managed copies (`kind = "copy"`).

Present **one compact summary** to the developer showing:
1. Missing fields (if any) and proposed vault files (`brain.toml`, `Me.local.md`, `Projects.base`, optional `machines.toml`).
2. Planned skills, agent definitions (`brain-reviewer.md` for Claude Code, `brain-reviewer.toml` for Codex when present), and MCP entries (real absolute paths — never `${CLAUDE_PLUGIN_ROOT}`).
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

## Windows notes

- **Codex MCP (`~/.codex/config.toml`)** is written inside a managed `# BEGIN uzime-brain:mcp-codex sha256=...` / `# END uzime-brain:mcp-codex` comment block using **single-quoted TOML literal strings (`'C:\...'`)** so backslashes are never mangled and existing user settings stay untouched.
- **Claude Code MCP** uses real absolute executable and script paths (override the target JSON path with `--claude-mcp <path>` if needed).
- **Obsidian (optional):** open `<vault-dir>` as the vault and open `Projects.base` for built-in table views (`Projects`, `Compiled Notes`, `Written, Wisdom & Savepoints`) with zero community plugins required.
