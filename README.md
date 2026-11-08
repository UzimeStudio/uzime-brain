# Uzime Brain

A working foundation for source-backed project memory in Claude Code and Codex. Product planning lives in [UzimeStudio/roadmap](https://github.com/UzimeStudio/roadmap).

## Current scope

This first slice defines file ownership, English working principles, user-local templates, a versioned configuration contract and a read-only configuration checker. The [project-note contract](core/project-notes.md) and its fictional card/compiled/written examples define the next data layer. A read-only [repo-map lint](core/repo-map-lint.md) resolves note ids to configured Git roots. The [link checker](core/link-checks.md) makes broken local navigation fail CI. A read-only [source-change checker](core/source-checks.md) reports review signals for explicitly selected notes. Import is provided as the Add Project agent workflow below; no standalone importer, client-wide installation or review-report generator is implemented here.

## First release and repository boundaries

The first release targets a complete project-memory loop in **Brain**: a new user clones `UzimeStudio/uzime-brain`. The workflows needed for that loop belong here, alongside the memory tools:

- Setup and project selection.
- Add Project, with light/full import and one authoritative task location.
- On-use source verification.
- Controlled updates of compiled notes after source inspection.

The [Add Project skill](core/skills/add-project/SKILL.md) now defines a draft-first light/full import workflow using the existing tools. It is an agent procedure, not a standalone importer or an installed client integration. The [Use Project Note skill](core/skills/use-project-note/SKILL.md) supplies on-use source verification through the repository entry. Setup, client-wide discovery/installation and controlled refresh remain planned. The commands below exercise the tools currently available.

The three-repository split remains: **Skills** owns general workflows such as Project Start/Brief, requested-language translation, daily briefing and note capture; **Orchestration** owns delegation and agent/model/effort policy. Neither repository is required for Brain's first release. Their repository names and delivery are still pending. These boundaries are approved in [roadmap PR #21 / decision 0014](https://github.com/UzimeStudio/roadmap/pull/21).

Brain will also manage installation of shared code rules and the optional Claude Code attribution setting. Global changes must be explicitly authorized, previewed, backed up and reversible. Default rules await the [research in roadmap issue #22](https://github.com/UzimeStudio/roadmap/issues/22); no installer, global settings or rule defaults are changed here.

## Add an existing project

Ask the agent to read [Add Project](core/skills/add-project/SKILL.md), providing the Brain checkout, local config, target vault, selected repository and light/full depth. It will inspect relevant sources and propose concrete drafts before requesting write approval. The repository agent entry routes import requests to the same package; installing it into Claude Code or Codex discovery directories remains Setup work.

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

Try the [runnable fictional example](examples/README.md) to exercise repo mapping, local links and source checks with an independent sandbox Git repository. Its setup refuses existing destinations and leaves real projects untouched.

For local settings, copy `core/templates/vault.toml` to `vault/vault.toml` and `core/templates/Me.local.md` to `vault/Me.local.md`, then fill the local values. Existing files must be reviewed before replacement. These are manual instructions, not an installer.

[Project-note contract](core/project-notes.md) · [Configuration contract](core/configuration.md) · [Working principles](core/working-principles.md) · [MIT license](LICENSE)
