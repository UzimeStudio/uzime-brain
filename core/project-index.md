# Projects list

`index.py` writes `vault/Projects.md`: one row per repository mapped or declared in `vault.toml` or `brain.toml` (with optional `--machines PATH`), so the vault shows at a glance what it holds.

```bash
brain index
python core/scripts/index.py vault/vault.toml vault/projects vault/Projects.md
python core/scripts/index.py /path/to/vault/brain.toml /path/to/vault/projects /path/to/vault/Projects.md [--machines /path/to/machines.toml]
```

| Column | Meaning |
|---|---|
| Project | A link to the project card, `"not mapped on this machine"` for unmapped v2 repositories without a card, or `"not imported yet"` |
| Source-backed notes | Notes found recursively in the project's `compiled/` folder plus cross-repo `sources:` contract notes referencing the repository (including under `projects/contracts/`) |
| Your notes | Notes found recursively in the project's `notes/` folder (`<n>` when all are active, or `<n> active, <m> archived` when `validity: rejected` notes exist; JSON summary reports `written` and `written_rejected`) |
| Oldest verification | The earliest `verified_on` among the card and its attributed compiled/contract notes, or `never` |
| Needs a look | How many attributed notes the [source checker](source-checks.md) reports as changed since they were checked, and how many it cannot verify |

When a non-link sibling `<projects.parent>/wisdom` folder exists, `index.py` appends a `## Wisdom` summary counting total, active, archived (`validity: rejected`), and scheduled-review-due wisdom notes, plus `; **<n>** review needed` and `; **<m>** cannot verify` whenever active source-backed wisdom notes have changed or unverifiable sources (omitted when zero). With no repository configured, the page says so and explains how a project is added. It is a snapshot: nothing refreshes it in the background (`brain index` resolves portable v2 `brain.toml` + `machines.toml` or v1 `vault.toml` automatically). Setup writes it once, and Add Project and Update Project Note refresh it after an approved write. The details of each changed note are in the [pending-review report](pending-review.md).

The output must be outside the project-note folder, and an existing file is replaced only when it is a previous Projects list (frontmatter `type: project-index`). The file is written to a temporary name and replaced in one step. Exit status: `0` written, `2` configuration, path or output problem. The tool reads notes and Git history only; it changes no note and makes no network or model call.
