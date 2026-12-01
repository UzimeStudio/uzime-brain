# Configuration v1

Read a configuration by explicit path; never assume a user's home directory or current working folder. See the fictional [example](../examples/vault.toml).

| Field | Contract |
|---|---|
| `schema_version` | Integer `1` |
| `workspace.project_root` | Non-empty path; relative paths resolve from the configuration file's directory |
| `preferences.reading_language` | Non-empty language identifier for the user |
| `preferences.reply_language` | Non-empty language identifier for replies; canonical product sources remain English |
| `preferences.time_zone` | Non-empty time-zone identifier such as `UTC` |
| `repos` | Repository map keyed by a stable user-chosen id; may be empty before import |
| `repos.<id>.path` | Non-empty path; relative paths resolve from `workspace.project_root` |

Absolute repository paths are allowed, so repositories need not be under a single project root. Home expansion uses the current platform's normal `~` behavior. There is no environment-variable interpolation.

`core/scripts/config.py` checks TOML, schema version, table/field types and required strings, then resolves paths without traversing repositories. It does not validate repository existence, Git history, language availability or the time-zone database. The separate [repo-map lint](repo-map-lint.md) checks the Git roots referenced by notes; [source-change checks](source-checks.md) inspect commit history and working-tree changes against note baselines. Failure returns a non-zero exit status and a short error. Nothing is written.

The checker does not install agent rules and reads no identity file except one narrow comparison: if `Me.local.md` sits next to the configuration, its three lines `Reading language`, `Reply language` and `Time zone` are compared with `preferences`. A difference is reported as a `warnings` entry (and on standard error) with exit status `0`, because the configuration is what Brain's tools read and `Me.local.md` is the human-facing copy; an empty line is ignored and nothing is changed. Add real values only to the ignored `vault/vault.toml`; the checked-in example uses fictional relative paths.
