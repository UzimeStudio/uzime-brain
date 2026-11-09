# Setup tools

The [Setup skill](skills/setup/SKILL.md) asks the questions and keeps the approval boundary. `setup.py` is the deterministic part: it writes only what you approved and never overwrites.

```bash
python core/scripts/setup.py init --vault vault --name "Ada" --reading-language en --reply-language tr --time-zone Europe/Istanbul --project-root ~/Projects
python core/scripts/setup.py init ... --apply
python core/scripts/setup.py attribution --target claude=~/.claude/settings.json --output vault/.local/specs/attribution.toml
python core/scripts/setup.py skills --folder claude=~/.claude/skills --folder codex=~/.agents/skills --output vault/.local/specs/skills.toml
```

## init

Fills the two [templates](../core/templates/vault.toml) with your answers and writes `vault/vault.toml` and `vault/Me.local.md`. Without `--apply` it only prints both drafts. It checks each answer (one line, language identifiers like `en`), renders values through TOML-safe quoting, loads the result with the [configuration checker](configuration.md) before writing anything, and removes the files again if the final check fails. It refuses if either file already exists: edit an existing file by hand. Both files are local and excluded from Git. It prints a short explanation of how translation works: shared files stay English, replies use your reply language, and a translation is produced on request and not kept as a second copy.

## attribution and skills

Both write an install spec and nothing else; preview and apply it with [install.py](install.md). `attribution` writes the optional Claude Code setting that hides the commit trailer and pull request line. `skills` writes links from your agent's skill folder to Brain's skills (all of them, or the ones named with `--skill`). An existing spec is never overwritten. Claude Code documents personal skills at `~/.claude/skills/<name>/SKILL.md`, including symbolic links; Codex documents `$HOME/.agents/skills` for skills and, for global instructions, `~/.codex/AGENTS.md` (the folder is `CODEX_HOME` when set). Codex reads `AGENTS.override.md` there first when it exists and is not empty and ignores `AGENTS.md` then, so target the override file in that case.
