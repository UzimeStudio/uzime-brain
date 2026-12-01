# Setup tools

The [Setup skill](skills/setup/SKILL.md) asks the questions and keeps the approval boundary. `setup.py` is the deterministic part: it writes only what you approved and never overwrites.

```bash
python core/scripts/setup.py detect
python core/scripts/setup.py init --vault vault --name "Ada" --reading-language en --reply-language tr --time-zone Europe/Istanbul --project-root ~/Projects
python core/scripts/setup.py init ... --apply
python core/scripts/setup.py attribution --target claude=~/.claude/settings.json --output vault/.local/specs/attribution.toml
python core/scripts/setup.py skills --folder claude=~/.claude/skills --folder codex=~/.agents/skills --output vault/.local/specs/skills.toml
python core/scripts/setup.py agents --folder claude=~/.claude/agents --output vault/.local/specs/agents.toml
```

## detect

Read-only. Prints JSON with what Setup can propose from this machine so the agent can show one prefilled form instead of asking each question: `checks` (Python and Git versions, whether the pinned requirements import), `identity.name` (the Git global `user.name`), `languages` (from `LC_ALL`, `LC_MESSAGES`, `LANG` or `LANGUAGE`, or the Windows display language), `time_zone` (from `TZ`, `/etc/localtime` or `/etc/timezone`; empty where the system gives no IANA name, such as Windows), `project_root_candidates` (common project folders and Brain's parent folder with their repository counts, at most five), `agents` (whether each agent's folders and files exist, and for Codex whether a non-empty `AGENTS.override.md` exists), `existing_files` and `missing` (the fields nothing was found for). Every detected value carries its `source`. It does not open any agent memory, settings, instruction file or transcript, writes nothing and makes no network or model call. A detected value is a proposal for the developer to confirm, not an approval to write.

## init

Fills the two templates ([vault.toml](templates/vault.toml) and [Me.local.md](templates/Me.local.md)) with your answers and writes `vault/vault.toml` and `vault/Me.local.md`. Without `--apply` it only prints both drafts. It checks each answer (one line, language identifiers like `en`), renders values through TOML-safe quoting, loads the result with the [configuration checker](configuration.md) before writing anything, and removes the files again if the final check fails. It refuses if either file already exists: edit an existing file by hand. Both files are local and excluded from Git. It prints a short explanation of how translation works: shared files stay English, replies use your reply language, and a translation is produced on request and not kept as a second copy unless a file is asked for.

## scaffold

Adds what a new vault is missing and never replaces a file: `Vault Map.md` (the vault's table of contents), `Log.md` (an append-only history), a placeholder `Projects.md` that [index.py](project-index.md) later fills, the `inbox/` and `areas/` folders, and four note templates in `templates/` for Obsidian's Templates plugin. With `--example` it also copies the fictional Shelf project under `example/`, outside `projects/`, so Brain's tools do not check it and deleting the folder removes it. It needs `vault/vault.toml` to exist. Without `--apply` it lists what it would create and what it keeps; with `--apply` it creates the missing files with exclusive creation and removes what it made if a write fails. Running it again on a complete vault creates nothing.

## attribution, skills and agents

Each writes an install spec and nothing else; preview and apply it with [install.py](install.md). `attribution` writes the optional Claude Code setting that hides the commit trailer and pull request line. `skills` writes links from your agent's skill folder to all of Brain's skills (or only those named with `--skill`). Setup pre-selects this step, because skills that are not linked cannot be found from other projects; it is still previewed and approved like every other write. An existing spec is never overwritten. Claude Code documents personal skills at `~/.claude/skills/<name>/SKILL.md`, including symbolic links; Codex documents `$HOME/.agents/skills` for skills and, for global instructions, `~/.codex/AGENTS.md` (the folder is `CODEX_HOME` when set). Codex reads `AGENTS.override.md` there first when it exists and is not empty and ignores `AGENTS.md` then, so target the override file in that case.

`agents` writes links from Claude Code's personal agents folder (`~/.claude/agents/<name>.md`) to Brain's agent definitions in `core/agents/`. Today that is `brain-reviewer`, the read-only reviewer the review stage of the project process delegates to; it has no editing tools. Codex has no equivalent, so there the review runs in a new session.
