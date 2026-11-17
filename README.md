# Uzime Brain

Source-backed project memory for Claude Code and Codex. Brain keeps short notes about your projects (what a module does, how a flow works, what was decided), records which source files each note rests on, and tells you and your agent when those files changed so a note is not trusted blindly. Product planning lives in [UzimeStudio/roadmap](https://github.com/UzimeStudio/roadmap).

Brain is work in progress and has no tagged release yet. Its benefits are hypotheses until they are measured on a fixed task set (roadmap phase P5); nothing here claims saved tokens or better answers.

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

The virtual environment keeps the pinned packages out of your system Python. Many Linux distributions refuse a system-wide `pip install` ("externally managed environment"), so skip this only if you know your Python allows it. Run every later `python` command from the same activated environment, or call `.venv/bin/python` (`.venv\Scripts\python.exe` on Windows) directly. The `demo.py` command builds a fictional sandbox project in a **new** folder and runs every check on it, so you can see what the tools report before touching a real project.

**2. Tell Brain where your projects live.** Open the `uzime-brain` folder itself in your agent: in a terminal, run the agent after `cd uzime-brain`; in the Claude desktop app, choose that folder as the working folder. Do not open the folder above it. An agent loads `AGENTS.md` and `CLAUDE.md` only from its working folder and the folders above it, so from the parent it never sees Brain's instructions and no greeting appears. While `vault/vault.toml` does not exist, the checkout's instructions (`AGENTS.md`, loaded for Claude Code through `CLAUDE.md`) ask the agent to greet you and offer Setup; answer yes to start. You can also ask it directly to set Brain up (it follows the [Setup skill](core/skills/setup/SKILL.md): a few questions, a draft of each file, and nothing written until you approve). Or do it by hand: copy two templates into the ignored `vault/` folder and fill them in:

```bash
cp core/templates/vault.toml vault/vault.toml
cp core/templates/Me.local.md vault/Me.local.md
python core/scripts/config.py vault/vault.toml
```

In `vault/vault.toml`, `workspace.project_root` is the folder that holds your repositories (the template assumes a `projects` folder next to the Brain checkout), and each `[repos.<id>]` entry names one repository by a short stable id. `vault/` is excluded from Git, so your paths and notes stay on your machine. On Windows use `copy` instead of `cp`.

**3. Import a project with your agent.** Open the Brain checkout in your agent and ask it to read `AGENTS.md`, then say which repository to add and whether you want a light import (one project card) or a full one (card plus module, flow and decision notes). The agent follows [Add Project](core/skills/add-project/SKILL.md): it reads the repository, shows you the exact note drafts, and writes only after you approve them.

After that, the everyday loop is:

| You want to | Ask the agent to | Reference |
|---|---|---|
| Answer a question from your notes | Check the sources first | [Use Project Note](core/skills/use-project-note/SKILL.md) |
| See which notes may be out of date | Generate the pending-review list | [Pending-review report](core/pending-review.md) |
| Bring a changed note back in line | Update it from an approved draft | [Update Project Note](core/skills/update-project-note/SKILL.md), [controlled updates](core/note-updates.md) |
| Read a note or document in another language | Ask for a translation; nothing is saved unless you ask for a file | [Translate](core/skills/translate/SKILL.md) |
| Start a new project | Run the project interview: language, product, rules, stack, architecture, testing, security, working mode; then the documents and a report (no Brain notes needed) | [Project Start](core/skills/project-start/SKILL.md) |

### Building in a started project

A project set up by Project Start carries its own process in `docs/process.md`. These commands run it. You can type them, and your agent can also start the one that fits a request, as with Brain's other skills; each stage still stops at its gate:

| Command | Does |
|---|---|
| `/new-feature "<feature>"` | Lite mode: runs the stages below in order and stops at spec approval, plan approval, triage and ship |
| `/feature-analyze`, `/feature-plan`, `/feature-build`, `/feature-review`, `/feature-verify` | One stage each; strict mode runs them one role per session |
| `/change-request "<request>"` | Sorts a change into a defect, a specified change or a small change |
| `/fix-bug "<report>"` | A failing test first, then the smallest fix and an independent review |

In Codex the same skills start with `$`. In Claude Code the review runs in `brain-reviewer`, an agent with no editing tools, which Setup links into `~/.claude/agents`.

A change in a source file is a signal to look again, not proof that a note is wrong; no change is not proof that it is right.

### Reading your notes in Obsidian (optional)

Obsidian is not required; the notes are plain Markdown. If you use it, **open the `vault/` folder as the Obsidian vault, not the Brain checkout and not a folder above it.** The checkout also holds Brain's own documents, the note templates and the fictional measurement fixture, and Obsidian would list all of them next to your notes and draw them in the graph. `vault/` holds only your configuration, identity, project notes and pending-review report. Obsidian's own `.obsidian` folder is created inside `vault/`, which Git ignores, so nothing of it reaches the product repository.

## What is not there yet

- **A tried Setup.** The Setup skill exists but has not been run with a real agent by anyone yet; its checks are on the files and plans it produces, not on how an agent follows it. Step 2 by hand is the fallback.
- **Automatic installation.** Brain never puts itself into your agent's global files or skill folders on its own. Setup can do it for the items you choose, through the [safe-install engine](core/install.md) with a preview, backups and rollback, and `rules.py` can write a spec for the optional [code rules](core/code-rules.md); nothing is installed unless you choose it.
- **Evidence that new users succeed.** The steps above have not yet been tried by someone who did not write them.

## Staying up to date

See the [update guide](core/updating.md). In short: your notes, configuration and installed copies live outside the product files, so updating Brain does not touch them.

## Layout

| Path | Owner | Purpose |
|---|---|---|
| `core/` | Product | Rules, templates, tools and skills |
| `examples/` | Product | Fictional, reproducible sample data |
| `measurement/` | Product | Fictional fixture and deterministic checks for the [measurement design](measurement/README.md) |
| `vault/` | You | Local identity, settings, projects and notes; ignored by Git |

File ownership is described in [core/ownership.md](core/ownership.md).

## Tools

All tools are explicit about the paths they read, run without a network or model call, and are covered by `python -m unittest discover -s tests`.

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
| `core/scripts/demo.py` | Builds the [fictional example](examples/README.md) in a new folder |

[Project-note contract](core/project-notes.md) · [Working principles](core/working-principles.md) · [Releasing](core/releasing.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)
