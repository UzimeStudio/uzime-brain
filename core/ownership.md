# File ownership

| Paths | Owner | Update boundary |
|---|---|---|
| `core/**`, root agent entry, README, tests and CI | Product | Reviewed product changes through PRs |
| `examples/**` | Product | Fictional fixtures only; no user's projects |
| `assets/**` | Product | Images used by the README; generated from fictional examples only |
| `vault/README.md` | Product | Explains the local-data boundary |
| Other `vault/**` | User | Excluded from product Git tracking by default |

`vault/Me.local.md` holds user identity and preferences. `vault/vault.toml` holds machine-local project mapping. Project notes and logs will also live inside the ignored vault. No actual user data is shipped in this foundation.

The separation defines ownership; it does not guarantee conflict-free updates. A future updater must preview changes, preserve customizations, back up affected content and provide rollback. No updater, migration or personal-vault import is included in this slice. The [safe-install engine](install.md) previews, backs up and rolls back writes to user files, but it ships no rule content and installs nothing by default.

Examples and templates are product-owned scaffolds. Their presence does not authorize a future installer to overwrite a user's files. Secrets belong outside notes and product sources.

Project-note roles, source metadata and editing boundaries are defined in the [project-note contract](project-notes.md). Product-owned templates and fictional examples are scaffolds; real cards, compiled topics and written notes belong to the local user vault.
