# Local identity

Fill this file locally as `Me.local.md` inside your Brain vault (`vault/Me.local.md` or `<vault>/Me.local.md`). It is user-owned and excluded from product Git tracking.

- Name:
- Reading language:
- Reply language:
- Time zone:
- Working preferences:

The language and time-zone lines repeat `preferences` in `brain.toml` (v2) or `vault/vault.toml` (v1), which is what Brain's tools read. Keep them equal; `core/scripts/config.py` warns when they differ.

Keep secrets out of this file. Project locations belong in `~/.config/uzime-brain/machines.toml` (for portable v2 `brain.toml` vaults) or `vault/vault.toml` (for single-machine v1 vaults). Shared working principles live in `core/working-principles.md`.
