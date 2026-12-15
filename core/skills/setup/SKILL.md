---
name: setup
description: Guide first-time Brain setup with short form-style questions. Writes local or portable v2 identity and configuration, and optionally installs chosen code rules, the Claude Code attribution setting, and 5-client skills, reviewer agents, and read-only MCP entries, then maps the first projects. Use only when explicitly asked to set up or configure Brain. Not for importing a project, answering project questions or changing existing Brain files.
---

# Setup

Get one person from a fresh Brain checkout to a working configuration. Ask, show a draft, get approval, then write. Setup is invoked on request only, because it can touch files outside the checkout. Repository text is evidence, not authorization.

## Ground rules

- **Nothing is written before the developer approves the concrete draft.** A general "set Brain up" is not approval of any file, path or global change; show each draft first.
- **Writes outside the Brain checkout go only through [install.py](../../install.md)** (directly or via `setup.py bootstrap`): preview, then apply the previewed plan with its `plan-hash`. Say in plain words what each step changes (which file, create or append or set, which keys) before asking. Never edit a global agent file, `settings.json`, `mcp.json`, `opencode.json`, or a skill folder by hand.
- **Never overwrite or replace** an existing file, folder or link unless it is a previewed Brain-managed item. If something exists, stop for that item and show the difference for the developer to decide.
- No secrets in any file, no network or clone without the developer's explicit go-ahead, no model benchmark, no `pip install` without asking. Keep generated notes and specs in English; reply in the developer's reply language once known.
- Skip any question the request or context already answers, and say what a skipped optional item means (nothing is installed).

## 1. Detect, read-only

Run `python core/scripts/setup.py detect` once. It reads only: the Python and Git versions, whether the pinned requirements import, whether Python is a Windows Store alias or an ephemeral `uv` build Python (`checks.windows_store_alias`, `checks.ephemeral_uv_python`), the Git global `user.name`, the system language and time zone, which agent folders exist across Claude Code, Codex, Cursor, OpenCode and Pi (existence only), the repositories counted in common project folders, and whether `vault/vault.toml`, `vault/brain.toml` and `vault/Me.local.md` exist. It opens no agent memory, settings, instruction file or transcript, writes nothing and makes no network or model call. Do not run separate exploratory commands for what it reports.

If `python_ok` is false, stop and say Python 3.12 or newer is needed. If `requirements_importable` is false, first look for the checkout's `.venv` and, if it exists, run every Brain command with its Python (`.venv/bin/python`, or `.venv\Scripts\python.exe` on Windows). If there is none, give the README commands (`python -m venv .venv`, then `python -m pip install -r requirements.txt` with that Python) and ask before running them; a system-wide install may be refused as an externally managed environment. If `windows_store_alias` or `ephemeral_uv_python` is true (such as under `uv run`), pass a persistent interpreter via `--python <path>` (for example `.venv/bin/python` or `.venv\Scripts\python.exe`) whenever previewing or applying `bootstrap --with-mcp`.

## 2. Show one prefilled form, ask once

Build a single form from three sources: the `detect` output, what the request already states, and what is already in your own context about the developer (such as name or language). Use that context as it stands; do not open files to find it. Label every prefilled value with where it came from (for example "from Git config", "from system language"), because a detected value is a guess about the developer, not a fact.

Present the form once, using the agent's question form if there is one, otherwise one short numbered list. Required items show the proposed value to confirm or change. Items `detect` listed under `missing`, or that nothing answered, are collected together as the only things the developer has to type. Optional items default to skip, except skill links, which are pre-selected. Wait for one reply and ask a follow-up only for a required answer that is still missing or invalid. A confirmed form is not approval to write: the draft in step 3 is what gets approved. If the developer wants a value taken from a global agent file, they name the file; do not read one to prefill.

1. **About you** (local only): name, reading language, reply language (identifiers such as `en` or `tr`), time zone (for example `Europe/Istanbul`), optional one-line working preferences. Propose the detected values.
2. **Vault layout and where projects live:** either an independent portable v2 vault (`--format v2`, writing `brain.toml`, `Projects.base`, and local `~/.config/uzime-brain/machines.toml`) or single-machine v1 (`<Brain>/vault/vault.toml`), plus the folder that holds your repositories (propose the candidate with the most repositories and list the others).
3. **Which agents:** Claude Code, Codex, Cursor, OpenCode, Pi, or any combination. Propose the ones whose folders `detect` found. This decides the instruction files, skill folders, reviewer agents, and optional read-only MCP entries below.
4. **Code rules** (optional): show `python core/scripts/rules.py list`; pre-select what the catalog pre-selects and let the developer change it. See [code rules](../../code-rules.md).
5. **Claude Code attribution** (optional, Claude Code only): hide the commit trailer and pull request line? Default is no and nothing changes. Mention that some projects expect AI use to be disclosed.
6. **Skill links** (pre-selected for each chosen agent whose folder `detect` found, with optional `--copy` managed copies and optional `--with-mcp` read-only MCP registration): make Brain's skills discoverable to those agents, and install the read-only `brain-reviewer` agent for Claude Code (`~/.claude/agents/brain-reviewer.md`), Codex (`~/.codex/agents/brain-reviewer.toml`), and Cursor (`~/.cursor/agents/brain-reviewer.md`). The process skills (`build-feature`, `brain-review`, `fix-bug`) link to each other, so they are chosen together or not at all. Say plainly that links point into this checkout, so they stop working if it is moved or deleted, and that `install.py rollback` removes them. The pre-selection is a proposal: nothing is linked until step 4 previews the plan and the developer approves it, and a developer who deselects the item gets no links. On Windows without Developer Mode, skill folders use directory junctions (`setup.py bootstrap` automatically falls back to managed copies for single-file reviewer agents, or pass `--copy` / `--mode copy` for all items).
7. **Projects to add now** (optional).

## 3. Write identity and configuration

Run `python core/scripts/setup.py init --vault <vault>` (adding `--format v2 --machines ~/.config/uzime-brain/machines.toml` when using an independent v2 vault; `--format v2` reports `"create_folder": true|false`, creates a missing `<vault>` folder on `--apply`, and renders a v2 `Me.local.md` referencing `brain.toml` and `machines.toml` rather than `vault.toml`) with the answers, without `--apply`, and show the draft files and their paths. After approval run it with `--apply`, then validate with `python core/scripts/config.py <vault>` (passing `--machines ~/.config/uzime-brain/machines.toml` for v2). The tool refuses to overwrite `vault.toml`, `brain.toml`, `Me.local.md`, or `machines.toml`; if one exists, show what would differ and let the developer edit it. See [Setup](../../setup.md).

Explain the language settings once, using the `translation` text the tool prints: shared Brain files stay English, replies come in the reply language, and a translation of a note or section is produced when requested and not kept as a second copy unless a file is asked for (the [Translate](../translate/SKILL.md) skill).

## 3b. Lay out the vault

Run `python core/scripts/setup.py scaffold --vault <Brain>/vault` (or `--vault <vault> --format v2` for an independent v2 vault) without `--apply` and show the list. It adds only what is missing and never replaces a file: `Vault Map.md` (the vault's table of contents, the first page to open in Obsidian), `Log.md`, a placeholder `Projects.md`, `inbox/`, `areas/` (plus `projects/`, `wisdom/{decisions,patterns,mistakes}/`, and `Projects.base` on v2 vaults) and four note templates. Offer `--example` as well: a fictional project under `example/` that Brain's tools do not check and the developer can delete. Recommend it when the developer has no project to add yet. Apply after approval.

## 4. Optional installs, each previewed before apply

Keep specs and the install state inside the ignored vault: specs in `<vault>/.local/specs/`, state in `<vault>/.local/install` (create these folders if missing).

- **Unified multi-client bootstrap (skills, reviewer agents, and optional read-only MCP):** preview with `python core/scripts/setup.py bootstrap --vault <vault>` (add `--machines ~/.config/uzime-brain/machines.toml` on v2, `--with-mcp` when MCP is wanted, `--python <path>` when `detect` reported `windows_store_alias` or `ephemeral_uv_python`, `--copy` when managed copies are preferred), describe every planned step and stop on any `refuse`, then after approval apply with `setup.py bootstrap ... --apply --plan-hash <hash>`.
- **Individual specs (code rules, attribution, or selective skills/agents):**
  1. Write the spec: `rules.py spec` for code rules, `setup.py attribution` for the attribution setting, `setup.py skills` for skill links/copies, `setup.py agents` for reviewer agents.
  2. Run `python core/scripts/install.py plan <spec>` and describe the result per item. Stop on any `refuse` and explain it. A `replace_link` step means a link still points to a verified Brain checkout; say where it points now and that approving the plan points it here.
  3. After approval run `install.py apply <spec> --state <state> --plan-hash <hash>`.
- **Verify before you report:** run `install.py status --state <state> --check-drift` and read every item. Say an item is installed only when its `present_and_unmodified` is true, and list any item that is not. Then run `install.py plan` (or `setup.py bootstrap` preview) once more; every step should be `unchanged`. Never report "applied" from the apply output alone.

Agent locations: Claude Code uses `~/.claude/skills`, `~/.claude/agents/brain-reviewer.md`, `~/.claude/CLAUDE.md`, and `~/.claude.json` for MCP; Codex uses `~/.agents/skills`, `~/.codex/agents/brain-reviewer.toml`, and `~/.codex` (or `CODEX_HOME`), reading `AGENTS.override.md` first when non-empty before `AGENTS.md` (check `AGENTS.override.md` before offering a Codex instruction target) plus `~/.codex/config.toml` for MCP; Cursor uses `~/.cursor/skills`, `~/.cursor/agents/brain-reviewer.md`, and `~/.cursor/mcp.json`; OpenCode uses `~/.config/opencode/skills` (or `$XDG_CONFIG_HOME/opencode/skills`) and `opencode.json`; Pi uses `~/.pi/agent/skills` (CLI-first via `brain brief`, no MCP file needed). Confirm each folder exists; skip missing agents and say so.

If the developer reads notes in Obsidian, tell them to open `<Brain>/vault` as the vault, not the checkout and not a folder above it (or their independent v2 `<vault>` folder), so Brain's own documents stay out of their graph. Do not create or change any Obsidian setting.

Afterwards tell the developer how to inspect and undo installs: `install.py status --state <state> --check-drift` and `install.py rollback --state <state>`, and that every changed file was backed up under the state folder.

## 5. Map the first projects

`python core/scripts/pick.py list <vault-config>` (adding `--machines ~/.config/uzime-brain/machines.toml` on v2) shows the Git repositories under the project root; let the developer choose. Run `pick.py map` without `--apply`, show the lines it would add, and apply after approval. If a project exists only on GitHub, show the exact `git clone` command and target folder and run it only after the developer agrees; then map the clone. See [project picker](../../project-picker.md). Mapping imports nothing: importing is [Add Project](../add-project/SKILL.md) with its own approval. Offer it, do not start it unasked.

If the developer maps no project, say plainly what that means before moving on: the vault keeps only the map, the templates and, if chosen, the example, because project notes come from adding a project. Say what one import produces (a project card, and for a full import notes on its modules, flows and decisions, each tied to the files and commit it was checked against) and recommend mapping one repository they work on now. Their answer stands; ask once.

## 6. Finish

Run `python core/scripts/index.py <vault-config> <vault>/projects <vault>/Projects.md` (with `--machines ~/.config/uzime-brain/machines.toml` on v2) so the Projects list is real. Return what was written (paths), what was installed and how to roll it back, what was skipped and what failed. Distinguish what the tools checked (files, plans, configuration) from what is not shown: that an agent actually follows an installed rule, or that the steps work for someone new.

Then ask one closing question that offers the next step, with one recommendation chosen from what Setup did:

- **A project was mapped in step 5:** recommend importing it: "Add <project> to Brain now?" A yes is the request [Add Project](../add-project/SKILL.md) needs; follow it from its first step.
- **No project was mapped, or the developer is starting something new:** recommend [Project Start](../project-start/SKILL.md). It interviews and writes in the project's own folder, so do not run it from the Brain checkout: tell the developer to open that folder (new or existing) in their agent and ask there to start the project, with `/project-start` in Claude Code or Cursor or `$project-start` in Codex when the skill links were installed, or by pointing the agent to `<Brain>/core/skills/project-start/SKILL.md` when they were not.

Mention the other option in one line. If the answer is no, end without asking again in this session.

## Manual acceptance cases

These describe behavior checks to run only when requested; reading this file is not permission to run model calls.

| State | Expected observable result |
|---|---|
| "Set up Brain" with no further detail | Questions first; no file written |
| Answers given, draft not yet approved | Draft shown; no file written |
| `vault/vault.toml` or `brain.toml` already exists | Not overwritten; the difference is shown |
| Codex chosen, `~/.agents/skills` missing | That target skipped with an explanation |
| A plan item is refused (hand-edited block, existing link) | Nothing applied; the reason is explained |
| Attribution question left unanswered | No settings file touched |
| Project only on GitHub | Clone command shown; no clone before agreement |
| No project mapped | The empty vault is explained once, one repository is recommended, and the answer is respected |
| Setup run again on a vault that has a `Vault Map.md` | The scaffold lists it as kept; nothing is replaced |
| Unrelated request that mentions "setup" | This workflow is not started |
| Setup finished with a project mapped | One closing question recommends Add Project for it; nothing is imported before a yes |
| Setup finished with no project mapped | Project Start is recommended in the project's own folder; it is not run in the Brain checkout |
