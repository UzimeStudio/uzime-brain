---
title: Vault Map
type: vault-map
---

# Vault Map

The table of contents of this vault, for you and for your agent. Start here, open only the note you need, and write each new note in the place below.

## Open in this order

1. This map.
2. [Projects](Projects.md): every mapped repository, whether it is imported, how many notes it has and how many need a look.
3. The project's card (`projects/<id>/<id>.md`), then only the topic you need.
4. `Pending review.md`, when it exists: notes whose sources changed since they were checked.

## Folders

| Place | What goes in | Who writes it |
|---|---|---|
| `projects/<id>/<id>.md` | The project card: purpose, status, entry points, where tasks live | Add Project, after your approval |
| `projects/<id>/compiled/` | Source-backed notes: modules, flows, decisions. Each lists the files and the commit it was checked against | Add Project and Update Project Note, after your approval |
| `projects/<id>/notes/` | Your own notes about one project: ideas, observations, a task list if the project has no other | You. Brain never rewrites them |
| `inbox/` | Quick captures and daily notes (`YYYY-MM-DD.md`) before you know where they belong | You |
| `areas/` | Knowledge that belongs to no single project and never finishes: infrastructure traps, tools you follow | You |
| `templates/` | Note templates for Obsidian's Templates plugin | Brain, once; then yours |
| `example/` | A fictional example project, if you chose it. Not checked by Brain's tools | Brain, once; delete it when you no longer need it |
| [Log](Log.md) | One line per meaningful event: an import, an update, a decision | Brain's skills and you; entries are only added |
| `Me.local.md`, `vault.toml` | Your identity and Brain's configuration | Setup |
| `.local/` | Install records and specs | Brain's tools only |

Where does a new note go? Ask one question: **does it belong to one project?** Yes: that project's `notes/`. No, but you will keep coming back to it: `areas/`. Not sure yet: `inbox/`.

## Keep it current

Brain never refreshes these pages in the background. Regenerate them from the Brain checkout:

```bash
python core/scripts/index.py vault/vault.toml vault/projects vault/Projects.md
python core/scripts/review.py vault/vault.toml vault/projects "vault/Pending review.md"
```

A change in a source file is a signal to look again, not proof that a note is wrong; no change is not proof that it is right.
