# User-owned vault

Place real identity, configuration (`vault.toml` for single-machine v1, or portable `brain.toml` paired with `~/.config/uzime-brain/machines.toml` for v2), project notes and logs here. Everything below this directory except this README is ignored by product Git tracking. Start from the generic templates in `core/templates` and choose your own values. Nothing is created here until you run Setup or its tools. Setup's scaffold step adds `Vault Map.md`, `Log.md`, `Projects.md`, `inbox/`, `areas/` and `templates/` (plus `Projects.base`, `projects/`, and `wisdom/` on `--format v2`), and optionally a fictional `example/`; it never replaces a file you already have.

If you read your notes in Obsidian, open this `vault/` folder as the vault (not the Brain checkout), so Brain's own documents and templates stay out of your graph.
