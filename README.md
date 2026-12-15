<p align="center">
  <img src="assets/banner.svg" alt="Uzime Brain: source-backed project memory for Claude Code, Codex, Cursor, OpenCode, and Pi" width="100%">
</p>

<p align="center">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-2f6bff">
  <img alt="Python 3.12 or newer" src="https://img.shields.io/badge/python-3.12%2B-3776ab">
  <img alt="Works with Claude Code, Codex, Cursor, OpenCode and Pi" src="https://img.shields.io/badge/agents-Claude%20Code%20%C2%B7%20Codex%20%C2%B7%20Cursor%20%C2%B7%20OpenCode%20%C2%B7%20Pi-ff5a36">
  <img alt="Linux, macOS and Windows" src="https://img.shields.io/badge/platforms-Linux%20%C2%B7%20macOS%20%C2%B7%20Windows-555">
  <img alt="Release: 0.2.0" src="https://img.shields.io/badge/release-0.2.0-f6c448">
</p>

<p align="center">
  <a href="#start-in-three-steps"><b>Get started</b></a> ·
  <a href="#how-it-works"><b>How it works</b></a> ·
  <a href="#everyday-use"><b>Everyday use</b></a> ·
  <a href="#building-in-a-started-project"><b>Gated process</b></a> ·
  <a href="#status"><b>Status</b></a> ·
  <a href="#tools"><b>Tools</b></a>
</p>

**Uzime Brain** gives your coding agent a memory it can check. It keeps short notes about your projects (what a module does, how a flow works, what was decided), records which source files each note rests on, and tells you and your agent when those files changed, so a note is never trusted blindly.

<p align="center"><b>▶ Watch the 68-second intro</b> · in Turkish, with sound · Setup and Project Start are shown as animations, not screen recordings</p>

https://github.com/user-attachments/assets/00c865ca-ee58-4d77-890c-fa9778735cc3

> [!NOTE]
> Brain 0.2.0 is early software. Its benefits are hypotheses until they are measured on a fixed task set; nothing here claims saved tokens or better answers.

## How to use

1. **Install:** clone Brain, open its folder in Claude Code, Codex, Cursor, OpenCode, or Pi and say *set up Brain* (or *"Read `install.md` and set up uzime-brain"*). Setup asks a few questions, previews every write and links or copies the skills ([details](#start-in-three-steps)).
2. **Remember a project:** ask *add my-repo to Brain*. Later questions about it are answered from notes whose sources are checked first.
3. **Start a new project:** open an empty folder and run `/project-start` (`$project-start` in Codex).
4. **Build in it:** run `/build-feature "<what you want>"` (with `/brain-review` for independent review and `/fix-bug` for defects); it sizes the work adaptively and stops for your approval at each gate.

## Why Brain

| Without it | With Brain |
|---|---|
| Your agent rereads the project, or answers from what it remembers | It reads a short note and checks the note's sources first |
| A note goes stale silently when the code moves on | The changed files are named, and the note is marked for review |
| Setting up rules, skills and links means editing global files by hand | Setup shows one prefilled form and a preview of every write, and can roll it back |
| A new project starts with whatever the first prompt said | Project Start interviews you one decision at a time and writes the project's documents |

## How it works

```mermaid
flowchart LR
    R[("Your repository")] -->|Add Project| N["Notes in vault/<br/>each lists its sources"]
    N -->|Use Project Note| C{"Sources changed<br/>since the note?"}
    C -->|no| A["Answer from the note"]
    C -->|yes| I["Inspect the code first"]
    R -.->|you commit| P["Pending-review list"]
    P -->|Update Project Note| N
```

| Principle | What it means |
|---|---|
| 🗂️ **Your data stays yours** | Configuration (`vault/vault.toml` v1, or portable `brain.toml` + local `machines.toml` v2), identity, notes and durable `wisdom/` stay outside tracked product files. Updating Brain never touches them. |
| 🔍 **Every claim has sources** | Single-repo and cross-repo (`sources:`) compiled notes list the files and commits they were checked against; `sources.py` reports `review_needed` when they move and `cannot_verify` when a repo is unmapped. |
| 🛡️ **Nothing is written unasked** | Every skill shows a draft or a preview and waits for your approval. Installs keep backups, support drift checks and can be rolled back. |
| 🚦 **Adaptive gates, not guesses** | `/build-feature` scales from Trivial to Small to Large / `SA-n`, stopping at human gates with independent read-only `/brain-review` across Claude Code, Codex, and Cursor. |

### What it looks like

When a source behind a note changes, the check names the file and stops the note from being trusted as it is (real output, shortened):

```json
{
  "state": "review_needed",
  "affected_paths": [{ "path": "app.py", "changes": ["committed"] }],
  "reasons": ["declared sources changed; inspect semantic impact before relying on the note"]
}
```

Opened in Obsidian, each project becomes its own small cluster: the project card in the middle, the source-backed notes around it, your own notes beside them, and the pending-review list pointing at what needs a look.

<p align="center">
  <img src="assets/obsidian-graph.png" alt="Obsidian graph of an example vault: two projects, each a card with its notes, and the pending-review list linked to the one note whose source changed" width="88%">
</p>
<p align="center"><sub>An example vault built with Brain's own tools. Obsidian shows every node grey; the colours come from four graph groups, see <a href="#reading-your-notes-in-obsidian-optional">Obsidian</a>.</sub></p>

## Start in three steps

You need Python 3.12 or newer, Git, and an agent such as Claude Code, Codex, Cursor, OpenCode, or Pi. No model call is made by the tools below.

**1. Get Brain and check that it works.**

```bash
git clone https://github.com/UzimeStudio/uzime-brain.git
cd uzime-brain
python -m venv .venv
```

Activate the environment (Linux and macOS: `source .venv/bin/activate`; Windows PowerShell: `.venv\Scripts\Activate.ps1`), then:

```bash
python -m pip install -r requirements.txt -e .
python core/scripts/demo.py /absolute/path/to/a-new-folder
```

`demo.py` builds a fictional sandbox project in a **new** folder and runs the configuration, repo-map/link, vault-link and source checks on it, so you can see what the tools report before touching a real project. To watch live Git staleness detection in a disposable sandbox, run `python core/scripts/demo.py --live-staleness --human`.

For one-prompt 5-client installation across **Claude Code, Codex, Cursor, OpenCode, and Pi** (v2 `brain.toml` + `machines.toml`, skill/agent linking or managed copies, and optional read-only MCP setup), tell your agent: *"Read [install.md](install.md) and set up uzime-brain."* Installing with `-e .` (or `uv tool install --editable .`) puts the unified zero-flag `brain` CLI on `PATH` (`brain --help`, or fallback `python -B core/scripts/cli.py --help`).

<details>
<summary>Why a virtual environment?</summary>

The virtual environment keeps the pinned packages out of your system Python. Many Linux distributions refuse a system-wide `pip install` ("externally managed environment"), so skip this only if you know your Python allows it. Run every later `python` command from the same activated environment, or call `.venv/bin/python` (`.venv\Scripts\python.exe` on Windows) directly.
</details>

**2. Tell Brain where your projects live.** Open the `uzime-brain` folder itself in your agent: in a terminal, run the agent after `cd uzime-brain`; in the Claude desktop app, choose that folder as the working folder. Do not open the folder above it. An agent loads `AGENTS.md` and `CLAUDE.md` only from its working folder and the folders above it, so from the parent it never sees Brain's instructions and no greeting appears.

While `vault/vault.toml` (or `vault/brain.toml`, or an independent v2 vault configured in `~/.config/uzime-brain/machines.toml`) does not exist, the checkout's instructions (`AGENTS.md`, loaded for Claude Code through `CLAUDE.md`) ask the agent to greet you and offer Setup; answer yes to start. You can also ask it directly to set Brain up. It follows the [Setup skill](core/skills/setup/SKILL.md): it reads your machine without changing anything, shows **one prefilled form** that says where each value came from, then a draft of each file, and writes nothing until you approve. On Windows the skills are linked even without Developer Mode (as folder junctions); only the review agent link needs Developer Mode (Settings > System > For developers) or an administrator terminal, and Setup tells you if it is missing (`setup.py bootstrap` also supports managed copies).

<details>
<summary>Prefer to set it up by hand?</summary>

Copy two templates into the ignored `vault/` folder and fill them in:

```bash
cp core/templates/vault.toml vault/vault.toml
cp core/templates/Me.local.md vault/Me.local.md
python core/scripts/config.py vault/vault.toml
```

In `vault/vault.toml`, `workspace.project_root` is the folder that holds your repositories (the template assumes a `projects` folder next to the Brain checkout), and each `[repos.<id>]` entry names one repository by a short stable id. `vault/` is excluded from Git, so your paths and notes stay on your machine. On Windows use `copy` instead of `cp`.

For a portable v2 vault (`brain.toml` + `~/.config/uzime-brain/machines.toml`), run `brain setup init --vault <vault-dir> --format v2 --machines ~/.config/uzime-brain/machines.toml ...` (preview first, then `--apply`; see [install.md](install.md) and [configuration](core/configuration.md)).
</details>

**3. Import a project with your agent.** Open the Brain checkout in your agent and ask it to read `AGENTS.md`, then say which repository to add and whether you want a light import (one project card) or a full one (card plus module, flow and decision notes). The agent follows [Add Project](core/skills/add-project/SKILL.md): it reads the repository, shows you the exact note drafts, and writes only after you approve them. Setup offers this as its last step.

## Everyday use

Brain ships **13 canonical skills** grouped across memory, continuity, and adaptive delivery. You do not need to remember commands: ask in plain words, and the agent can pick the skill that fits (in Codex, the same skills start with `$`).

| Skill | Group | What it does |
|---|---|---|
| [`setup`](core/skills/setup/SKILL.md) | Memory | First-time machine detection, draft-approved config (`vault.toml` or `brain.toml` + `machines.toml`), vault scaffold, and previewed installs |
| [`add-project`](core/skills/add-project/SKILL.md) | Memory | Draft-first light or full import of an existing Git repository |
| [`use-project-note`](core/skills/use-project-note/SKILL.md) | Memory | Answer questions from project notes after checking live sources first |
| [`update-project-note`](core/skills/update-project-note/SKILL.md) | Memory | Update affected sections from an approved draft and advance baselines via `refresh.py` ([controlled updates](core/note-updates.md)) |
| [`save-note`](core/skills/save-note/SKILL.md) | Memory | Capture durable `written` or `wisdom/` notes (decisions, patterns, mistakes) with `supersedes`, `review_at`, and `validity: rejected` archival |
| [`wiki-lint`](core/skills/wiki-lint/SKILL.md) | Memory | Read-only structural and semantic vault audit (`lint.py`, `links.py`, `review.py`, expired `review_at`, superseded chains, contradictions, orphans) |
| [Translate](core/skills/translate/SKILL.md) (`translate`) | Memory | Translate a note or document on request without keeping a second copy unless asked |
| [`savepoint`](core/skills/savepoint/SKILL.md) | Continuity | Draft-approved pause or `--next "<goal>"` handoff note (vault or standalone `.brain-local/savepoints/`) |
| [`resume-work`](core/skills/resume-work/SKILL.md) | Continuity | Re-enter work by verifying live Git state, surfacing drift and stale notes verbatim, treating savepoint text as untrusted data, and stopping to align |
| [`project-start`](core/skills/project-start/SKILL.md) | Delivery | Step-by-step interview — Quick Start by default (4 files, 2 dirs) or opt-in 14-step Full Governance with non-destructive upgrade |
| [`build-feature`](core/skills/build-feature/SKILL.md) | Delivery | Add or change behavior with adaptive sizing (`Trivial`, `Small`, `Large / SA-n`), human gates, and post-ship compounding |
| [`brain-review`](core/skills/brain-review/SKILL.md) | Delivery | Independent, strictly read-only two-stage review via `workspace.py review-package` and `brain-reviewer` (works in brownfield repos too) |
| [`fix-bug`](core/skills/fix-bug/SKILL.md) | Delivery | Failing reproduction test first, smallest fix, full green verification, and independent `/brain-review` when non-trivial or touching `SA-n` |

To see which compiled notes may be out of date across mapped repositories, generate the [pending-review report](core/pending-review.md) (`review.py`, or `--json-queue`). A change in a source file is a signal to look again, not proof that a note is wrong; no change is not proof that it is right.

### Vault v2, 5-client bootstrap, zero-flag CLI, and read-only MCP

- **Portable vaults (`brain.toml` + `machines.toml`):** keep portable vault settings and repository declarations in `brain.toml` while machine-local checkout paths and `default_vault` live in `~/.config/uzime-brain/machines.toml` (auto-discovered for v2 vaults or passed explicitly via `--machines`). Unmapped repositories always report `cannot_verify` rather than fresh ([configuration contract](core/configuration.md)).
- **5-client setup (`setup.py detect` & `setup.py bootstrap`):** auto-detects and installs skills, byte-synced read-only `brain-reviewer` agents, and `--with-mcp` configurations across **Claude Code** (`~/.claude` + `~/.claude.json`), **Codex** (`~/.agents/skills` + `~/.codex/config.toml`), **Cursor** (`~/.cursor` + `~/.cursor/mcp.json`), **OpenCode** (`~/.config/opencode` + `opencode.json`), and **Pi** (`~/.pi/agent/skills` + CLI `brain brief`), with hash-bound previews and one-command rollback ([install.md](install.md)).
- **Cross-repo freshness and `wisdom/`:** compiled and source-backed wisdom notes can track multiple repositories in one note via `sources:`. Durable cross-project decisions, patterns, and mistakes live under `vault/wisdom/` with optional `validity`, `rejected_reason`, `rejected_at`, `review_at`, `supersedes`, `aliases`, and `tags` ([project-note contract](core/project-notes.md)).
- **Unified zero-flag `brain` CLI:** run `brain search`, `brain brief` (search + stale warnings + live savepoint state for CLI-first clients like Pi), `brain projects`, `brain read`, `brain check`, `brain status`, `brain mcp`, or script passthroughs directly from inside any mapped Git repository—automatically resolving the vault, `machines.toml`, and active repository without `--vault` or `--machines` flags.
- **5-tool read-only MCP server (`core/scripts/mcp.py`):** pure-stdlib stdio JSON-RPC 2.0 server exposing `brain_search`, `brain_projects`, `brain_read_note`, `brain_check_sources`, and `brain_savepoint_status` — strict vault-root containment, symlink rejection, and zero write tools.

### Building in a started project

`/project-start` defaults to **Quick Start** (`AGENTS.md`, `CLAUDE.md`, `docs/architecture.md`, `specs/backlog.md`, `specs/active/`, `specs/done/`) and offers opt-in **Full Governance** (`docs/process.md`, `docs/roadmap.md`, `docs/implementation-plan.md`, `docs/decisions/`, and spec plans) with non-destructive upgrades. `/build-feature`, `/brain-review`, and `/fix-bug` also work in brownfield repositories without `docs/process.md`.

```mermaid
flowchart LR
    C[Classify & Size] -->|Trivial / Small / Large| G1[Gate 1: Approve]
    G1 --> B[Build & Verify]
    B --> R[Independent Review]
    R -->|Gate 2: Triage| S[Ship & Compound]
```

| Command | Does |
|---|---|
| `/build-feature "<request>"` | Adaptive sizing (`Trivial`, `Small`, `Large / SA-n`) for new or changed behavior, human gates, 3-failure circuit breaker, and post-ship compounding |
| `/brain-review` | Independent, strictly read-only two-stage review (Stage 1 scope compliance short-circuits Stage 2 quality/security/`SA-n`) using `workspace.py review-package` |
| `/fix-bug "<report>"` | Failing test first, smallest fix, full green verification, and independent `/brain-review` when required |

In Codex the same skills start with `$`. Claude Code and Cursor (`core/agents/brain-reviewer.md`) and Codex (`core/agents/codex/brain-reviewer.toml`, `sandbox_mode = "read-only"`) share byte-synced read-only `brain-reviewer` instructions. `python core/scripts/workspace.py <project>` checks both Quick Start and Full Governance layouts at any time.

### Reading your notes in Obsidian (optional)

Obsidian is not required; the notes are plain Markdown. If you use it, **open the `vault/` folder as the Obsidian vault, not the Brain checkout and not a folder above it.** The checkout also holds Brain's own documents, the note templates and the fictional measurement fixture, and Obsidian would list all of them next to your notes and draw them in the graph. `vault/` holds only your configuration, identity, project notes and pending-review report. Setup lays it out for you: open **Vault Map** first; it says what each folder is for, links the **Projects** list (every mapped repository and what needs a look) and the **Log**, and points to `inbox/`, `areas/`, `wisdom/` (in v2 scaffolds), and the note templates. V2 scaffolds also add `Projects.base` for built-in Obsidian Bases table views (`Projects`, `Compiled Notes`, `Written, Wisdom & Savepoints`) with zero community plugins required. If you chose the example, a fictional project under `example/` shows what imported notes look like. Obsidian's own `.obsidian` folder is created inside `vault/`, which Git ignores, so nothing of it reaches the product repository.

<details>
<summary>Colour the graph like the picture above</summary>

Every note carries a `type` field. In the graph view, open **Groups**, add one group per line and pick a colour (these are Obsidian property searches; check them in your Obsidian version):

| Group | Query |
|---|---|
| Project cards | `[type:project]` |
| Source-backed notes | `[type:compiled]` |
| Your own notes | `[type:written]` |
| Cross-project wisdom | `[type:wisdom]` |
| Session savepoints | `[type:savepoint]` |
| Pending-review list | `[type:pending-review]` |

Brain never changes Obsidian's settings itself.
</details>

## Status

| State | Details |
|---|---|
| ✅ **Built and tested** | Project memory loop, source checks, pending-review list, safe install with rollback, Setup, Project Start, the gated process and the workspace check. Every check is deterministic, and CI is set up for Linux, macOS (Intel) and Windows |
| ✅ **Tried by its authors** | Setup run with a real agent; the [update guide](core/updating.md) followed end to end on a real installation |
| ⏳ **Not yet shown** | That someone new can install it without help; any measured benefit; that agents follow every skill as written |
| 🏷️ **Version** | 0.2.0 (`pyproject.toml`, `.claude-plugin/plugin.json`, `mcp.py`); 0.1.0 was the initial release — see the [changelog](CHANGELOG.md) and [releasing](core/releasing.md) |

Brain never puts itself into your agent's global files or skill folders on its own. Setup does it only for the items you choose, through the [safe-install engine](core/install.md) with a preview, backups and rollback, and `rules.py` can write a spec for the optional [code rules](core/code-rules.md).

## Staying up to date

See the [update guide](core/updating.md). In short: your notes, configuration and installed copies live outside the product files, so updating Brain does not touch them; a release that adds skills or agents tells you how to link them.

## Layout

| Path | Owner | Purpose |
|---|---|---|
| `core/` | Product | Contracts, rules, templates, agents, tools and skills |
| `examples/` | Product | Fictional, reproducible sample data |
| `measurement/` | Product | Fictional fixture and deterministic checks for the [measurement design](measurement/README.md) |
| `assets/` | Product | Images used by this README |
| `vault/` | You | Local identity, settings, projects and notes; ignored by Git |

File ownership is described in [core/ownership.md](core/ownership.md).

## Tools

All tools are explicit about the paths they read, run without a network or model call, and are covered by `python -m unittest discover -s tests`. `python tests/run_parallel.py` runs the same tests with one process per module and finishes about three times faster on Windows.

| Tool | What it does |
|---|---|
| `core/scripts/cli.py` | Unified `brain` CLI (`search`, `brief`, `projects`, `read`, `check`, `status`, `mcp`, plus script passthroughs) |
| `core/scripts/search.py` | In-memory SQLite FTS5 vault search with Turkish character folding and top-K live Git freshness |
| `core/scripts/mcp.py` | Pure-stdlib 5-tool read-only stdio JSON-RPC 2.0 MCP server (`brain_search`, `brain_projects`, `brain_read_note`, `brain_check_sources`, `brain_savepoint_status`) |
| `core/scripts/savepoint.py` | Cross-client savepoint status, drift detection, `draft-path`, and standalone `.brain-local` initialization |
| `core/scripts/config.py` | Checks `vault.toml` (v1) and `brain.toml` + `machines.toml` (v2) workspace configuration ([contract](core/configuration.md)) |
| `core/scripts/lint.py` | Resolves each note's repository id and checks task location, `wisdom/` metadata, and links ([repo-map lint](core/repo-map-lint.md)) |
| `core/scripts/links.py` | Fails on broken local Markdown links ([link checks](core/link-checks.md)) |
| `core/scripts/sources.py` | Reports whether a single-repo or cross-repo (`sources:`) note's declared sources changed ([source checks](core/source-checks.md)) |
| `core/scripts/review.py` | Writes the pending-review Markdown list or `--json-queue` ([report](core/pending-review.md)) |
| `core/scripts/refresh.py` | Advances a note's verification baseline after inspection ([controlled updates](core/note-updates.md)) |
| `core/scripts/rules.py` | Lists the optional [code rules](core/code-rules.md) and writes an install spec for the ones you choose |
| `core/scripts/setup.py` | Detects machine settings, initializes/scaffolds v1 or v2 vaults, builds install specs, and previews/applies `bootstrap` ([setup tools](core/setup.md), [install.md](install.md)) |
| `core/scripts/pick.py` | Lists Git repositories under your project root and maps the one you choose in `vault.toml` or `machines.toml` ([project picker](core/project-picker.md)) |
| `core/scripts/install.py` | Previews, applies, drift-checks (`--check-drift`), and rolls back writes (`block`, `link`, `copy`, `json`) to your own files ([safe install](core/install.md)) |
| `core/scripts/workspace.py` | Checks Quick Start or Full Governance project layouts and builds budgeted `review-package` diffs ([workspace check](core/workspace-check.md)) |
| `core/scripts/index.py` | Writes the Projects list: every mapped repository, its notes and what needs a look ([projects list](core/project-index.md)) |
| `core/scripts/migrate.py` | Converts one project's notes from an existing Obsidian vault into Brain's format, previewed first ([note conversion](core/migrate.md)) |
| `core/scripts/demo.py` | Builds the [fictional example](examples/README.md) in a new folder or runs `--live-staleness` |

---

<p align="center">
  <a href="core/project-notes.md">Project-note contract</a> ·
  <a href="core/working-principles.md">Working principles</a> ·
  <a href="core/releasing.md">Releasing</a> ·
  <a href="CHANGELOG.md">Changelog</a> ·
  <a href="LICENSE">MIT license</a> ·
  <a href="NOTICE">Notices</a>
</p>
