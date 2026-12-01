<p align="center">
  <img src="assets/banner.svg" alt="Uzime Brain: source-backed project memory for Claude Code and Codex" width="100%">
</p>

<p align="center">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-2f6bff">
  <img alt="Python 3.12 or newer" src="https://img.shields.io/badge/python-3.12%2B-3776ab">
  <img alt="Works with Claude Code and Codex" src="https://img.shields.io/badge/agents-Claude%20Code%20%C2%B7%20Codex-ff5a36">
  <img alt="Linux, macOS and Windows" src="https://img.shields.io/badge/platforms-Linux%20%C2%B7%20macOS%20%C2%B7%20Windows-555">
  <img alt="Release: 0.1.0" src="https://img.shields.io/badge/release-0.1.0-f6c448">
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
> Brain 0.1.0 is its first release and early software. Its benefits are hypotheses until they are measured on a fixed task set; nothing here claims saved tokens or better answers.

## How to use

1. **Install:** clone Brain, open its folder in Claude Code or Codex and say *set up Brain*. Setup asks a few questions, previews every write and links the skills ([details](#start-in-three-steps)).
2. **Remember a project:** ask *add my-repo to Brain*. Later questions about it are answered from notes whose sources are checked first.
3. **Start a new project:** open an empty folder and run `/project-start` (`$project-start` in Codex).
4. **Build in it:** run `/new-feature "<what you want>"`; it stops for your approval at each gate.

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
| 🗂️ **Your data stays yours** | Configuration, identity and notes live in `vault/`, which Git ignores. Updating Brain never touches them. |
| 🔍 **Every claim has sources** | A compiled note lists the files and the commit it was checked against; `sources.py` says when they moved. |
| 🛡️ **Nothing is written unasked** | Every skill shows a draft or a preview and waits for your approval. Installs keep backups and can be rolled back. |
| 🚦 **Gates, not guesses** | In a project set up by Project Start, work runs spec → plan → build → review → verify, stopping at each gate for you. |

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

You need Python 3.12 or newer, Git, and an agent such as Claude Code or Codex. No model call is made by the tools below.

**1. Get Brain and check that it works.**

```bash
git clone https://github.com/UzimeStudio/uzime-brain.git
cd uzime-brain
python -m venv .venv
```

Activate the environment (Linux and macOS: `source .venv/bin/activate`; Windows PowerShell: `.venv\Scripts\Activate.ps1`), then:

```bash
python -m pip install -r requirements.txt
python core/scripts/demo.py /absolute/path/to/a-new-folder
```

`demo.py` builds a fictional sandbox project in a **new** folder and runs the configuration, repo-map/link, vault-link and source checks on it, so you can see what the tools report before touching a real project.

<details>
<summary>Why a virtual environment?</summary>

The virtual environment keeps the pinned packages out of your system Python. Many Linux distributions refuse a system-wide `pip install` ("externally managed environment"), so skip this only if you know your Python allows it. Run every later `python` command from the same activated environment, or call `.venv/bin/python` (`.venv\Scripts\python.exe` on Windows) directly.
</details>

**2. Tell Brain where your projects live.** Open the `uzime-brain` folder itself in your agent: in a terminal, run the agent after `cd uzime-brain`; in the Claude desktop app, choose that folder as the working folder. Do not open the folder above it. An agent loads `AGENTS.md` and `CLAUDE.md` only from its working folder and the folders above it, so from the parent it never sees Brain's instructions and no greeting appears.

While `vault/vault.toml` does not exist, the checkout's instructions (`AGENTS.md`, loaded for Claude Code through `CLAUDE.md`) ask the agent to greet you and offer Setup; answer yes to start. You can also ask it directly to set Brain up. It follows the [Setup skill](core/skills/setup/SKILL.md): it reads your machine without changing anything, shows **one prefilled form** that says where each value came from, then a draft of each file, and writes nothing until you approve. On Windows the skills are linked even without Developer Mode (as folder junctions); only the review agent link needs Developer Mode (Settings > System > For developers) or an administrator terminal, and Setup tells you if it is missing.

<details>
<summary>Prefer to set it up by hand?</summary>

Copy two templates into the ignored `vault/` folder and fill them in:

```bash
cp core/templates/vault.toml vault/vault.toml
cp core/templates/Me.local.md vault/Me.local.md
python core/scripts/config.py vault/vault.toml
```

In `vault/vault.toml`, `workspace.project_root` is the folder that holds your repositories (the template assumes a `projects` folder next to the Brain checkout), and each `[repos.<id>]` entry names one repository by a short stable id. `vault/` is excluded from Git, so your paths and notes stay on your machine. On Windows use `copy` instead of `cp`.
</details>

**3. Import a project with your agent.** Open the Brain checkout in your agent and ask it to read `AGENTS.md`, then say which repository to add and whether you want a light import (one project card) or a full one (card plus module, flow and decision notes). The agent follows [Add Project](core/skills/add-project/SKILL.md): it reads the repository, shows you the exact note drafts, and writes only after you approve them. Setup offers this as its last step.

## Everyday use

You do not need to remember commands: ask in plain words, and the agent can pick the skill that fits.

| You want to | Ask the agent to | Skill or reference |
|---|---|---|
| Answer a question from your notes | Check the sources first | [Use Project Note](core/skills/use-project-note/SKILL.md) |
| See which notes may be out of date | Generate the pending-review list | [Pending-review report](core/pending-review.md) |
| Bring a changed note back in line | Update it from an approved draft | [Update Project Note](core/skills/update-project-note/SKILL.md), [controlled updates](core/note-updates.md) |
| Read a note or document in another language | Ask for a translation; nothing is saved unless you ask for a file | [Translate](core/skills/translate/SKILL.md) |
| Start a new project | Run the project interview: language, product, rules, stack, architecture, interface, testing, security, operations, working mode; then phased delivery planning, the documents and a report (no Brain notes needed) | [Project Start](core/skills/project-start/SKILL.md) |

A change in a source file is a signal to look again, not proof that a note is wrong; no change is not proof that it is right.

### Building in a started project

A project set up by Project Start carries its own process in `docs/process.md`, along with `docs/roadmap.md` (delivery phases, dependencies and exit criteria), `docs/implementation-plan.md` (approach, first-phase work packages, planned checks and risks) and linked entries in `specs/backlog.md`. Significant decisions use `docs/decisions/`; detailed per-spec plans still follow spec approval.

These commands run the process. You can type them, and your agent can also start the one that fits a request, as with Brain's other skills; each stage still stops at its gate:

```mermaid
flowchart LR
    A[Analyze] -->|spec approved| P[Plan]
    P -->|plan approved| B[Build]
    B --> R[Review]
    R -->|findings triaged| V[Verify]
    V -->|you decide| S[Ship]
```

| Command | Does |
|---|---|
| `/new-feature "<feature>"` | Lite mode: runs the stages below in order and stops at spec approval, plan approval, triage and ship |
| `/feature-analyze`, `/feature-plan`, `/feature-build`, `/feature-review`, `/feature-verify` | One stage each; strict mode runs them one role per session |
| `/change-request "<request>"` | Sorts a change into a defect, a specified change or a small change |
| `/fix-bug "<report>"` | A failing test first, then the smallest fix and an independent review |

In Codex the same skills start with `$`. In Claude Code the review runs in `brain-reviewer`, an agent with no editing tools, which Setup links into `~/.claude/agents`. `python core/scripts/workspace.py <project>` checks the project's documents and gate fields at any time.

### Reading your notes in Obsidian (optional)

Obsidian is not required; the notes are plain Markdown. If you use it, **open the `vault/` folder as the Obsidian vault, not the Brain checkout and not a folder above it.** The checkout also holds Brain's own documents, the note templates and the fictional measurement fixture, and Obsidian would list all of them next to your notes and draw them in the graph. `vault/` holds only your configuration, identity, project notes and pending-review report. Setup lays it out for you: open **Vault Map** first; it says what each folder is for, links the **Projects** list (every mapped repository and what needs a look) and the **Log**, and points to `inbox/`, `areas/` and the note templates. If you chose the example, a fictional project under `example/` shows what imported notes look like. Obsidian's own `.obsidian` folder is created inside `vault/`, which Git ignores, so nothing of it reaches the product repository.

<details>
<summary>Colour the graph like the picture above</summary>

Every note carries a `type` field. In the graph view, open **Groups**, add one group per line and pick a colour (these are Obsidian property searches; check them in your Obsidian version):

| Group | Query |
|---|---|
| Project cards | `[type:project]` |
| Source-backed notes | `[type:compiled]` |
| Your own notes | `[type:written]` |
| Pending-review list | `[type:pending-review]` |

Brain never changes Obsidian's settings itself.
</details>

## Status

| State | Details |
|---|---|
| ✅ **Built and tested** | Project memory loop, source checks, pending-review list, safe install with rollback, Setup, Project Start, the gated process and the workspace check. Every check is deterministic, and CI is set up for Linux, macOS (Intel) and Windows |
| ✅ **Tried by its authors** | Setup run with a real agent; the [update guide](core/updating.md) followed end to end on a real installation |
| ⏳ **Not yet shown** | That someone new can install it without help; any measured benefit; that agents follow every skill as written |
| 🏷️ **Released** | 0.1.0, the first release; see the [changelog](CHANGELOG.md) and [releasing](core/releasing.md) |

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
| `core/scripts/config.py` | Checks the workspace configuration ([contract](core/configuration.md)) |
| `core/scripts/lint.py` | Resolves each note's repository id and checks task location and links ([repo-map lint](core/repo-map-lint.md)) |
| `core/scripts/links.py` | Fails on broken local Markdown links ([link checks](core/link-checks.md)) |
| `core/scripts/sources.py` | Reports whether a note's declared sources changed ([source checks](core/source-checks.md)) |
| `core/scripts/review.py` | Writes the pending-review Markdown list ([report](core/pending-review.md)) |
| `core/scripts/refresh.py` | Advances a note's verification baseline after inspection ([controlled updates](core/note-updates.md)) |
| `core/scripts/rules.py` | Lists the optional [code rules](core/code-rules.md) and writes an install spec for the ones you choose |
| `core/scripts/setup.py` | Writes `vault/vault.toml` and `vault/Me.local.md` from your answers, and install specs for attribution and skill links ([setup tools](core/setup.md)) |
| `core/scripts/pick.py` | Lists Git repositories under your project root and maps the one you choose in `vault/vault.toml` ([project picker](core/project-picker.md)) |
| `core/scripts/install.py` | Previews, applies and rolls back writes to your own files ([safe install](core/install.md)) |
| `core/scripts/workspace.py` | Checks a started project's files and the gate fields of its specs, plans and decisions ([workspace check](core/workspace-check.md)) |
| `core/scripts/index.py` | Writes the Projects list: every mapped repository, its notes and what needs a look ([projects list](core/project-index.md)) |
| `core/scripts/migrate.py` | Converts one project's notes from an existing Obsidian vault into Brain's format, previewed first ([note conversion](core/migrate.md)) |
| `core/scripts/demo.py` | Builds the [fictional example](examples/README.md) in a new folder |

---

<p align="center">
  <a href="core/project-notes.md">Project-note contract</a> ·
  <a href="core/working-principles.md">Working principles</a> ·
  <a href="core/releasing.md">Releasing</a> ·
  <a href="CHANGELOG.md">Changelog</a> ·
  <a href="LICENSE">MIT license</a> ·
  <a href="NOTICE">Notices</a>
</p>
