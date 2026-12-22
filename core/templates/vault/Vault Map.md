---
title: Vault Map
type: vault-map
---

# Vault Map

The table of contents of this vault, for you and for your agent. Start here, open only the note you need, and write each new note in the place below.

## Open in this order

1. This map.
2. [Projects](Projects.md) (or `Projects.base` in Obsidian Bases on v2 vaults): every mapped repository, whether it is imported, how many notes it has and how many need a look.
3. The project's card (`projects/<id>/<id>.md`), then only the topic you need.
4. `Pending review.md`, when it exists: notes whose sources changed since they were checked.

## Folders

| Place | What goes in | Who writes it |
|---|---|---|
| `projects/<id>/<id>.md` | The project card: purpose, status, entry points, where tasks live | Add Project, after your approval |
| `projects/<id>/compiled/` | Source-backed notes: modules, flows, decisions. Each lists the files and the commit it was checked against | Add Project and Update Project Note, after your approval |
| `projects/contracts/` | Cross-repo source-backed contract notes (`type: compiled` with `sources:`) shared across multiple repositories | Add Project and Update Project Note, after your approval |
| `projects/<id>/notes/` | Your own notes about one project: ideas, observations, a task list if the project has no other | You. Brain never rewrites them |
| `wisdom/` | Durable cross-project knowledge (`decisions/`, `patterns/`, `mistakes/`) with optional `supersedes`, `review_at`, and `validity` metadata | Save Note, after your approval |
| `projects/<id>/savepoints/` | Cross-client pause and handoff notes (`type: savepoint`) verified against live Git state on resume | Savepoint, after your approval |
| `inbox/` | Quick captures and daily notes (`YYYY-MM-DD.md`) before you know where they belong | You |
| `areas/` | Knowledge that belongs to no single project and never finishes: infrastructure traps, tools you follow | You |
| `templates/` | Note templates for Obsidian's Templates plugin | Brain, once; then yours |
| `example/` | A fictional example project, if you chose it. Not checked by Brain's tools | Brain, once; delete it when you no longer need it |
| `Projects.base` | Built-in Obsidian Bases table views (`Projects`, `Compiled Notes`, `Written, Wisdom & Savepoints`) on v2 vaults | Setup and Scaffold |
| [Log](Log.md) | One line per meaningful event: an import, an update, a decision | Brain's skills and you; entries are only added |
| `Me.local.md`, `brain.toml` / `vault.toml` | Your identity and Brain's portable (`brain.toml` + local `machines.toml`) or single-machine (`vault.toml`) configuration | Setup |
| `.local/` | Install records and specs | Brain's tools only |

Where does a new note go? Ask one question: **does it belong to one project?** Yes: that project's `notes/`. No, and it is a reusable decision, pattern, or mistake across projects: `wisdom/`. No, and it is an ongoing topic you keep coming back to: `areas/`. Not sure yet: `inbox/`.

## Keep it current

Brain never refreshes these pages in the background. Regenerate them with the `brain` CLI (resolving portable v2 `brain.toml` + `machines.toml` or v1 `vault.toml` automatically) or from the Brain checkout:

```bash
brain index
brain review

# Or directly from the Brain checkout (pass <vault>/brain.toml --machines ~/.config/uzime-brain/machines.toml on v2):
python core/scripts/index.py vault/vault.toml vault/projects vault/Projects.md
python core/scripts/review.py vault/vault.toml vault/projects "vault/Pending review.md"
```

A change in a source file is a signal to look again, not proof that a note is wrong; no change is not proof that it is right.
