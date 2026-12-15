# Configuration (v1 and v2)

Read a configuration by explicit path or resolved runtime context. Brain supports two schema versions:

- **v1 (`vault.toml`)**: single-machine configuration that combines preferences and machine-local repository paths. See the fictional [example](../examples/vault.toml).
- **v2 (`brain.toml` + `machines.toml`)**: portable vault configuration designed to live in an independent Git repository or synced folder without machine-local paths. Machine-local checkout and vault paths stay outside the vault in `machines.toml` (`DEFAULT_MACHINES_PATH = Path("~/.config/uzime-brain/machines.toml")`, overridable via `--machines PATH` or `UZIME_BRAIN_MACHINES`). See the fictional [examples/vault/brain.toml](../examples/vault/brain.toml) and [machines.toml](../examples/machines.toml) examples.

When given a vault directory, `resolve_vault_config()` prefers `brain.toml` and falls back to `vault.toml`. Zero-flag runtime resolution (`resolve_runtime_context()`, used by `cli.py`, `search.py`, `mcp.py`, `savepoint.py`, and `setup.py`) honors explicit overrides (`--config` / `UZIME_BRAIN_CONFIG` for a configuration file path, `--vault` / `UZIME_BRAIN_VAULT` for a vault directory, and `--machines` / `UZIME_BRAIN_MACHINES` for `machines.toml`) before falling back to `default_vault` in `machines.toml` and the checkout's `vault/`. When loading a v2 `brain.toml` without `--machines`, `load_config()` checks `UZIME_BRAIN_MACHINES` and then `~/.config/uzime-brain/machines.toml` if it exists (`UZIME_BRAIN_MACHINES=""` or `machines_path=False` disables auto-discovery; v1 `vault.toml` never reads `machines.toml`). If no `machines.toml` is present, loading `brain.toml` still succeeds: declared repositories are listed in `unmapped_repos`, `repos` is empty, and `project_root` is `None`.

## Schema v1 (`vault.toml`)

| Field | Contract |
|---|---|
| `schema_version` | Integer `1` |
| `workspace.project_root` | Non-empty path; relative paths resolve from the configuration file's directory |
| `preferences.reading_language` | Non-empty language identifier for the user |
| `preferences.reply_language` | Non-empty language identifier for replies; canonical product sources remain English |
| `preferences.time_zone` | Non-empty time-zone identifier such as `UTC` |
| `repos` | Repository map keyed by a stable user-chosen id; may be empty before import |
| `repos.<id>.path` | Non-empty path; relative paths resolve from `workspace.project_root` |

## Schema v2 (`brain.toml`)

| Field | Contract |
|---|---|
| `schema_version` | Integer `2` |
| `vault.name` | Non-empty human-readable vault name |
| `vault.id` | Optional non-empty stable vault identifier used for per-vault overrides in `machines.toml` |
| `preferences.reading_language` | Non-empty language identifier for the user |
| `preferences.reply_language` | Non-empty language identifier for replies; canonical product sources remain English |
| `preferences.time_zone` | Non-empty time-zone identifier such as `UTC` |
| `repos` | Optional portable repository registry keyed by stable id |
| `repos.<id>.description` | Optional string describing the repository |
| `repos.<id>.default_branch` | Optional non-empty default branch name |
| `repos.<id>.remote` | Optional non-empty remote URL (portable reference, not fetched by Brain) |

To keep vaults portable across machines, `brain.toml` rejects `[workspace]` and rejects non-empty `repos.<id>.path` entries; place machine-local paths in `machines.toml` instead.

## Machine mappings (`machines.toml`)

Passed via `--machines PATH` (supported on `config.py`, `sources.py`, `lint.py`, `refresh.py`, `review.py`, `index.py`, `pick.py`, `migrate.py`, `cli.py`, `search.py`, `mcp.py`, `savepoint.py`, and `setup.py`) or auto-discovered for v2 `brain.toml` from `UZIME_BRAIN_MACHINES` / `~/.config/uzime-brain/machines.toml`:

| Field | Contract |
|---|---|
| `schema_version` | Integer `1` |
| `default_vault` | Optional non-empty path to the default Brain vault on this machine |
| `workspace.project_root` | Optional non-empty base folder; relative paths resolve from `machines.toml`'s directory |
| `repos.<id>.path` | Non-empty path; relative paths resolve from `workspace.project_root` if set, otherwise from `machines.toml`'s directory |
| `vaults.<vault-id>.path` | Optional non-empty path locating vault `<vault-id>` on this machine for zero-flag runtime resolution |
| `vaults.<vault-id>.workspace.project_root` | Optional per-vault `project_root` override applied when `brain.toml`'s `vault.id` matches |
| `vaults.<vault-id>.repos.<id>.path` | Optional per-vault repository path override applied when `brain.toml`'s `vault.id` matches |

Repositories declared in `brain.toml` without a mapping on the current machine remain in `unmapped_repos` (sorted list). They are excluded from `repos` and are never treated as fresh during source checks. Passing `--machines` with a v1 `vault.toml` is rejected.

`pick.py map` appends to `vault.toml` for v1 configurations; for v2 `brain.toml`, it writes machine-local paths to `--machines PATH` (or `UZIME_BRAIN_MACHINES` / `~/.config/uzime-brain/machines.toml` when `--machines` is omitted, recording `default_vault` and `[vaults.<id>].path` on new files) and ensures `[repos.<id>]` is declared in `brain.toml` with atomic dual-file rollback.

## Path resolution and validation

Absolute repository paths are allowed, so repositories need not be under a single project root. Home expansion uses the current platform's normal `~` behavior. There is no `${VAR}` environment-variable interpolation inside TOML values (process-level discovery overrides `UZIME_BRAIN_VAULT`, `UZIME_BRAIN_CONFIG`, and `UZIME_BRAIN_MACHINES` apply only to locating the vault, config, and `machines.toml` files).

`core/scripts/config.py` checks TOML, schema version, table/field types and required strings, then resolves paths without traversing repositories. It does not validate repository existence, Git history, language availability or the time-zone database. The separate [repo-map lint](repo-map-lint.md) checks the Git roots referenced by notes; [source-change checks](source-checks.md) inspect commit history and working-tree changes against note baselines. Failure returns a non-zero exit status and a short error. Nothing is written.

The checker does not install agent rules and reads no identity file except one narrow comparison: if `Me.local.md` sits next to the configuration, its three lines `Reading language`, `Reply language` and `Time zone` are compared with `preferences`. A difference is reported as a `warnings` entry (and on standard error) with exit status `0`, because the configuration is what Brain's tools read and `Me.local.md` is the human-facing copy; an empty line is ignored and nothing is changed. Add real values only to your user-owned configuration (`vault/vault.toml`, or your independent vault's `brain.toml` plus local `machines.toml`); the checked-in examples use fictional relative paths.
