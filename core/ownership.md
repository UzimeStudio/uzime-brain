# File ownership

| Paths | Owner | Update boundary |
|---|---|---|
| `core/**`, `AGENTS.md`, `CLAUDE.md`, README, tests and CI | Product | Reviewed product changes through PRs |
| `examples/**` | Product | Fictional fixtures only; no user's projects |
| `measurement/**` | Product | Fictional fixtures, deterministic checks and trial guides; no user data |
| `assets/**` | Product | Images used by the README; generated from fictional examples only |
| `vault/README.md` | Product | Explains the local-data boundary |
| Other `vault/**` | User | Excluded from product Git tracking by default |

`vault/Me.local.md` holds user identity and preferences. In single-machine v1 vaults, `vault/vault.toml` holds preferences and machine-local project mappings; in portable v2 vaults (inside `vault/` or an independent vault folder), `brain.toml` holds portable settings and the repository registry while machine-local checkout paths stay outside the vault in `machines.toml` (`~/.config/uzime-brain/machines.toml`). Project notes (`projects/`), durable cross-project lessons (`wisdom/`), session handoffs (`projects/<id>/savepoints/`), and logs live inside the user-owned vault. No actual user data is shipped in the product repository.

The separation defines ownership; it does not guarantee conflict-free updates. Updating the product checkout and refreshing installed copies follow the [update guide](updating.md); the [safe-install engine](install.md) previews, backs up and rolls back every write to user files and installs nothing by default. Optional [shared code rules](code-rules.md) and [Obsidian note conversion](migrate.md) are opt-in and previewed before writing.

Examples and templates are product-owned scaffolds. Their presence does not authorize any installer or tool to overwrite a user's files. Secrets belong outside notes and product sources.

Project-note roles, source metadata and editing boundaries are defined in the [project-note contract](project-notes.md). Product-owned templates and fictional examples are scaffolds; real cards, compiled topics and written notes belong to the local user vault.
