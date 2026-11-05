# Uzime Brain

A working foundation for source-backed project memory in Claude Code and Codex. Product planning lives in [UzimeStudio/roadmap](https://github.com/UzimeStudio/roadmap).

## Current scope

This first slice defines file ownership, English working principles, user-local templates, a versioned configuration contract and a read-only configuration checker. The [project-note contract](core/project-notes.md) and its fictional card/compiled/written examples define the next data layer. A read-only [repo-map lint](core/repo-map-lint.md) resolves note ids to configured Git roots. The [link checker](core/link-checks.md) makes broken local navigation fail CI. A read-only [source-change checker](core/source-checks.md) reports review signals for explicitly selected notes. A [pending-review report](core/pending-review.md) turns that checker's results into a Markdown list for Obsidian. Project import and automatic on-use integration are not implemented here. General skill workflows and orchestration belong to separate repositories under the roadmap’s three-repository decision.

## Layout

| Path | Owner | Purpose |
|---|---|---|
| `core/` | Product | Shared rules, templates and tools |
| `examples/` | Product | Fictional, reproducible sample data |
| `vault/` | User | Local identity, settings, projects and notes |

Real vault content is ignored by Git. Copy templates only when you choose to configure a local workspace; never commit identity or local repository paths into product sources. File ownership is described in [core/ownership.md](core/ownership.md).

## Try the foundation

Use Python 3.12+ and Git. The configuration checker uses only the standard library; the repo-map lint uses PyYAML and the link checker uses markdown-it-py. No model calls are required.

```bash
python -m pip install -r requirements.txt
python core/scripts/config.py examples/vault.toml
python core/scripts/links.py .
python -m unittest discover -s tests -v
```

For local settings, copy `core/templates/vault.toml` to `vault/vault.toml` and `core/templates/Me.local.md` to `vault/Me.local.md`, then fill the local values. Existing files must be reviewed before replacement. These are manual instructions, not an installer.

[Project-note contract](core/project-notes.md) · [Configuration contract](core/configuration.md) · [Working principles](core/working-principles.md) · [MIT license](LICENSE)
