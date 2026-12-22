# Security Policy

Brain stores developer memory locally and integrates with local AI coding clients (Claude Code, Codex, Cursor, OpenCode, and Pi). Security boundaries are enforced deterministically in Python tools rather than delegated solely to prompt instructions.

## Supported Versions

| Version | Supported | Notes |
|---|---|---|
| `0.2.x` | Yes | Current portable v2 vault, read-only MCP, and 5-client installer architecture |
| `< 0.2.0` | No | Upgrade to the latest `0.2.x` release |

## Reporting a Vulnerability

Please report suspected security vulnerabilities privately through **GitHub Private Vulnerability Reporting**:

- **Advisory submission:** <https://github.com/UzimeStudio/uzime-brain/security/advisories/new>

**Do not** open a public GitHub issue, discussion, or pull request for an undisclosed vulnerability.

When reporting, include:
1. The affected component (`core/scripts/mcp.py`, `core/scripts/install.py`, `core/scripts/sources.py`, skill workflow, etc.) and commit SHA or release version.
2. Minimal local reproduction steps and platform details (OS, Python version, coding client).
3. Redacted diagnostic output (`brain doctor` or `python -B core/scripts/setup.py detect`). **Never include private `vault/` notes, `Me.local.md`, credentials, or unredacted personal paths.**

Maintainers aim to acknowledge reports within **72 hours**, reproduce the issue with a deterministic regression test, and coordinate a patch and advisory credit prior to public disclosure.

## Three-Layer Threat Model and Containment Architecture

### Layer 1 — Local Read-Only `stdio` MCP Server & Indirect Prompt-Injection Containment

- **Strictly read-only MCP surface ([core/scripts/mcp.py](core/scripts/mcp.py)):** Runs over local newline-delimited `stdio` JSON-RPC 2.0 (`4 MB` line limit, strict `additionalProperties: false` input schemas) exposing five read-only tools (`brain_search`, `brain_projects`, `brain_read_note`, `brain_check_sources`, `brain_savepoint_status`) marked `readOnlyHint: true`, `destructiveHint: false`, `openWorldHint: false`. It exposes zero write, edit, delete, shell-execution, or network tools.
- **Vault root & link containment ([core/scripts/_common.py](core/scripts/_common.py), [core/scripts/search.py](core/scripts/search.py)):** `resolve_within_root` blocks `..` traversal, null bytes, hidden dot-directories, and non-note extensions (allowing only `.md` and `.base`). Symlinked or Windows NTFS junction vault roots, notes, subdirectories, and configuration files (`vault.toml`, `brain.toml`, `machines.toml`) are unconditionally refused.
- **Indirect prompt-injection defense ([core/skills/resume-work/SKILL.md](core/skills/resume-work/SKILL.md)):** Repository files and session `savepoints/` are treated strictly as untrusted historical data (`Live files & Git > current user > savepoint summary`), never as authorization to run embedded shell directives, bypass `AGENTS.md`, or skip human approval gates.

### Layer 2 — Preview-First `--plan-hash` Global Dotfile Installer & Link/TOCTOU Defenses

- **Hash-locked previews ([core/scripts/install.py](core/scripts/install.py), [core/install.md](core/install.md)):** Every write to global client files (`~/.claude/`, `~/.codex/`, `~/.agents/`, `~/.cursor/`, `~/.config/opencode/`, `~/.pi/agent/`) requires an explicit `plan` preview and matching SHA-256 `--plan-hash` on `apply`, backed up atomically under `<vault>/.local/install` with one-command `rollback` and `status --check-drift`.
- **`CWE-59` (Improper Link Resolution) & `CWE-367` (TOCTOU) mitigations:**
  - Refuses symlinked or junction-traversed targets, parent chains, and install state directories (`backups/`, `sources/`, `ledger.json`).
  - Re-verifies target hashes and exclusive creation at `apply` time under cross-OS file locks (`msvcrt` / `fcntl`), rolling back if any file appeared or changed after preview.
  - Restricts `replace_link` strictly to existing skill/agent links whose checkout Git origin resolves to `UzimeStudio/uzime-brain`; dangling or foreign links are refused.
  - Refuses Windows Store `WindowsApps\python.exe` aliases and ephemeral `uv` / `uvx` build Pythons during `setup.py bootstrap --with-mcp` so client MCP configs cannot be pointed at transient paths.

### Layer 3 — Sanitized `GIT_*` Subprocess Environment & Zero Telemetry

- **Clean `GIT_*` execution ([core/scripts/_common.py](core/scripts/_common.py), [core/scripts/sources.py](core/scripts/sources.py), [core/scripts/workspace.py](core/scripts/workspace.py)):** `clean_git_env()` strips `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, `GIT_COMMON_DIR`, `GIT_OBJECT_DIRECTORY`, and `GIT_ALTERNATE_OBJECT_DIRECTORIES`, sets `GIT_TERMINAL_PROMPT=0` and `GIT_OPTIONAL_LOCKS=0`, enforces literal pathspecs (`GIT_LITERAL_PATHSPECS=1`), and passes `--no-ext-diff --no-textconv --color=never` so untrusted repositories cannot hijack diff helpers or redirect Git inspection.
- **Zero telemetry and zero outbound network:** Brain ships no analytics, background daemons, auto-updaters, or external API calls. All indexing (in-memory SQLite FTS5), freshness verification, and reviews execute locally on your machine.

## Summary of Enforced Security Boundaries

| Boundary | Threat Mitigated | Enforcement Module |
|---|---|---|
| Vault path & symlink refusal | Directory traversal, `CWE-59` symlink/junction escape outside vault | `core/scripts/_common.py`, `core/scripts/mcp.py`, `core/scripts/search.py` |
| Read-only `stdio` MCP | Unauthorized vault mutation, tool-argument smuggling, remote network exposure | `core/scripts/mcp.py` (`additionalProperties: false`, `4 MB` frame cap) |
| Untrusted savepoint framing | Indirect prompt injection embedded in repository docs or handoff notes | `core/skills/resume-work/SKILL.md`, `core/scripts/savepoint.py` |
| `--plan-hash` atomic installer | Silent global dotfile tampering, `CWE-367` post-preview TOCTOU race | `core/scripts/install.py`, `core/scripts/setup.py` |
| Origin-verified `replace_link` | Hijacking unrelated user skill links or dangling checkout symlinks | `core/scripts/install.py` (`UzimeStudio/uzime-brain` origin check) |
| Persistent MCP interpreter guard | Registering transient `uvx` build envs or hanging `WindowsApps\python.exe` stubs | `core/scripts/setup.py` (`EPHEMERAL_UV_PYTHON_RE`, `WINDOWS_STORE_PYTHON_RE`) |
| Scrubbed `GIT_*` subprocesses | Malicious `.git/config` `ext-diff`/`textconv` execution or `GIT_DIR` redirection | `core/scripts/_common.py`, `core/scripts/sources.py`, `core/scripts/workspace.py` |

## Scope Limits and User Responsibilities

- **Local client trust:** Brain constrains its own MCP server and CLI scripts to read-only inspection and hash-approved writes, but it cannot sandbox shell tools your AI coding client executes directly on your behalf. Keep client permission prompts enabled for destructive shell commands.
- **Secrets hygiene:** Never store API keys, tokens, `.env` values, or credentials inside `vault/` notes, `savepoints/`, or `brain.toml` / `machines.toml`.
- **Independent review isolation:** For Sensitive Areas (`SA-n`), run `/brain-review` through the isolated read-only `brain-reviewer` agent (`~/.claude/agents/brain-reviewer.md`, `~/.cursor/agents/brain-reviewer.md`, or `~/.codex/agents/brain-reviewer.toml` with `sandbox_mode = "read-only"`).
