# Converting notes from an existing Obsidian vault

`migrate.py` turns one project's notes from another Obsidian vault into Brain's [project-note format](project-notes.md). It only reads the old vault and writes only into `vault/projects/<id>/`, which Git ignores.

```bash
python core/scripts/migrate.py vault/vault.toml "/path/to/old vault/Projects/My App" --repo my-app --projects vault/projects
python core/scripts/migrate.py /path/to/vault/brain.toml "/path/to/old vault/Projects/My App" [--machines /path/to/machines.toml] --repo my-app --projects /path/to/vault/projects
```

Run it without `--apply` first: it prints where each note goes. With `--apply` it creates the files with exclusive creation and removes what it made if a write fails. The repository must already be mapped in the configuration (`vault.toml` or `brain.toml` + `machines.toml`), and the project folder must not exist yet; nothing is merged into an existing project. Symbolic links and Windows NTFS junctions inside the old vault are skipped and never traversed.

- **Card:** the note named like the folder, or the one given with `--card`, becomes `<id>.md`. Its `task_source` stays `null` for Add Project to ask.
- **Source-backed notes:** a note that lists source paths (`source_paths`, `kaynak_yollar`, `sources`) goes to `compiled/`. Its commit (`source_commit`, `kaynak_commit`, `commit`) is resolved to a full id in the mapped repository, and its date (`verified_on`, `dogrulandi`, `verified`) is kept. If either cannot be confirmed, the note keeps its paths but stays unverified.
- **Your notes:** every other note goes to `notes/` as a written note. Other frontmatter fields are kept.
- **Links:** wikilinks and Markdown links between the converted notes keep working, including links to the renamed card. Links and embeds that point outside the converted folder become plain text and are listed in the report.

Afterwards run `lint.py`, `links.py` and the [pending-review report](pending-review.md): a converted note whose sources changed since its old check shows up there. Exit status: `0` previewed or written, `2` refused or failed.
