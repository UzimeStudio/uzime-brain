# User-owned vault

In v2, a Brain vault typically lives in its own portable directory or Git repository anywhere on disk, pairing a path-free `brain.toml` with local repository path mappings in `~/.config/uzime-brain/machines.toml`. You can also keep your vault right here inside this checkout's `vault/` folder (using `brain.toml` or single-machine `vault.toml`), where everything except this README is gitignored. Nothing is written without explicit approval of a Setup preview, and existing files are never overwritten:

- **`setup.py init`:** creates `brain.toml`, `Me.local.md`, `Projects.base`, and external `machines.toml` on `--format v2` (or `vault.toml` and `Me.local.md` on `--format v1`).
- **`setup.py scaffold`:** adds `Vault Map.md`, `Projects.md`, `Projects.base` (v2), `Log.md`, `projects/`, `wisdom/`, `inbox/`, `areas/`, `templates/`, and an optional fictional `example/` (`--example`).

If you browse notes in Obsidian, open your independent vault directory — or this `vault/` folder for an in-checkout setup — directly as the Obsidian vault (not the Brain checkout) so Brain's own docs and templates stay out of your graph, and open `Projects.base` for built-in table views (`Projects`, `Compiled Notes`, `Review Due`, and `Written, Wisdom & Savepoints`) across `projects/` and `wisdom/`.
