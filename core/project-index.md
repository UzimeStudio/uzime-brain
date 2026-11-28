# Projects list

`index.py` writes `vault/Projects.md`: one row per repository mapped in `vault/vault.toml`, so the vault shows at a glance what it holds.

```bash
python core/scripts/index.py vault/vault.toml vault/projects vault/Projects.md
```

| Column | Meaning |
|---|---|
| Project | A link to the project card, or "not imported yet" for a mapped repository that has no card |
| Source-backed notes | Files in the project's `compiled/` folder |
| Your notes | Files in the project's `notes/` folder |
| Oldest verification | The earliest `verified_on` among the card and its compiled notes, or `never` |
| Needs a look | How many of them the [source checker](source-checks.md) reports as changed since they were checked, and how many it cannot verify |

With no repository mapped, the page says so and explains how a project is added. It is a snapshot: nothing refreshes it in the background. Setup writes it once, and Add Project and Update Project Note refresh it after an approved write. The details of each changed note are in the [pending-review report](pending-review.md).

The output must be outside the project-note folder, and an existing file is replaced only when it is a previous Projects list (frontmatter `type: project-index`). The file is written to a temporary name and replaced in one step. Exit status: `0` written, `2` configuration, path or output problem. The tool reads notes and Git history only; it changes no note and makes no network or model call.
