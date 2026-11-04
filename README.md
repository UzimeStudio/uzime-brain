# Uzime Brain

A working foundation for project memory and working methods in Claude Code and Codex. Product planning lives in [UzimeStudio/roadmap](https://github.com/UzimeStudio/roadmap).

## Current scope

This first slice defines file ownership, English working principles, user-local templates, a versioned configuration contract and a read-only configuration checker. The [project-note contract](core/project-notes.md) and its fictional card/compiled/written examples define the next data layer. Project import, source freshness, translation and agent installation are planned; they are not implemented here.

## Layout

| Path | Owner | Purpose |
|---|---|---|
| `core/` | Product | Shared rules, templates and tools |
| `examples/` | Product | Fictional, reproducible sample data |
| `vault/` | User | Local identity, settings, projects and notes |

Real vault content is ignored by Git. Copy templates only when you choose to configure a local workspace; never commit identity or local repository paths into product sources. File ownership is described in [core/ownership.md](core/ownership.md).

## Try the foundation

Python 3.12+ and Git are sufficient; no third-party Python packages or model calls are required.

```bash
python core/scripts/config.py examples/vault.toml
python -m unittest discover -s tests -v
```

For local settings, copy `core/templates/vault.toml` to `vault/vault.toml` and `core/templates/Me.local.md` to `vault/Me.local.md`, then fill the local values. Existing files must be reviewed before replacement. These are manual instructions, not an installer.

[Project-note contract](core/project-notes.md) · [Configuration contract](core/configuration.md) · [Working principles](core/working-principles.md) · [MIT license](LICENSE)
