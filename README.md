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
  <a href="#why-brain"><b>Why Brain</b></a> ·
  <a href="#how-it-works"><b>How it works</b></a> ·
  <a href="#start-in-three-steps"><b>Get started</b></a> ·
  <a href="#everyday-use"><b>Everyday use</b></a> ·
  <a href="#adaptive-delivery-and-review"><b>Adaptive delivery</b></a> ·
  <a href="#tools"><b>Tools</b></a> ·
  <a href="#verification-and-release"><b>Release</b></a>
</p>

**Uzime Brain** gives **Claude Code, Codex, Cursor, OpenCode, and Pi** verifiable project memory, cross-client session continuity, and human-gated software delivery.

Instead of trusting opaque chat summaries or stale repository docs, Brain keeps concise Markdown notes (`compiled`, `written`, and cross-project `wisdom/`) inside a portable, user-owned vault. Every source-backed note declares the exact files and Git commits it depends on—when code moves, Brain flags `review_needed` with the changed paths rather than letting an agent trust stale context blindly.

<p align="center"><b>▶ Watch the 68-second intro</b> · in Turkish, with sound · Setup and Project Start are shown as animations, not screen recordings</p>

https://github.com/user-attachments/assets/00c865ca-ee58-4d77-890c-fa9778735cc3

## Why Brain

| Without Brain | With Brain |
|---|---|
| Agents reread whole repositories or rely on docs that went stale silently | Compiled notes record exact files and Git commits; live checks report `review_needed` with changed paths (or `cannot_verify` when a repo is unmapped) |
| Architectural context stays siloed inside single repositories | Cross-repo `sources:` contracts, durable `wisdom/` (`supersedes`, `review_at`, archival), and Turkish-aware FTS5 `brain search` span your workspace |
| Switching clients mid-task drops branch state, open decisions, and next steps | `savepoint` and `resume-work` verify live Git drift, surface stale notes, and treat saved body text as untrusted data across all 5 clients |
| Delivery swings between ad-hoc prompts and heavyweight ceremony | `/project-start` defaults to a 4-file Quick Start (with opt-in Full Governance), `/build-feature` scales gates by size (`Trivial`, `Small`, `Large`), and `brain-reviewer` stays strictly read-only |
| Wiring skills, subagents, and MCP servers means hand-editing global dotfiles | `setup.py bootstrap` previews every write across all 5 clients with a `plan_hash`, tracks drift (`--check-drift`), and rolls back in one command |

## How it works

<p align="center">
  <img src="assets/architecture-v2.svg" alt="Uzime Brain v2 system architecture across 5 coding clients, zero-flag CLI and 5-tool read-only MCP, portable Markdown vault, Git source verification, cross-client savepoints, and read-only brain-reviewer" width="100%">
</p>

| Pillar | Guarantee |
|---|---|
| 🗂️ **Portable & user-owned** | Portable v2 vaults keep `brain.toml`, `projects/`, and `wisdom/` in an independent folder or Git repository (**0 executable scripts inside the vault**) while machine-local paths live in `~/.config/uzime-brain/machines.toml` (single-machine v1 `vault/vault.toml` remains supported; [configuration](core/configuration.md)). |
| 🔍 **Every claim tied to Git sources** | Single-repo and cross-repo (`sources:`) compiled notes declare file paths and commit baselines with **0 files added to your target Git repositories by default**; `sources.py` inspects commit history and working-tree changes on demand ([source checks](core/source-checks.md)). |
| ⚡ **Zero-flag CLI & read-only MCP** | Run `brain search` (**in-memory SQLite FTS5 with Turkish character folding — zero on-disk search cache**), `brain brief`, `brain check`, or `brain status` inside any mapped repository with zero flags, or attach the pure-stdlib 5-tool read-only MCP server (`mcp.py`) with strict vault containment and zero write tools. |
| 🛡️ **Preview-first & reversible** | Every skill shows a draft before writing. Global client wiring (`install.py` / `setup.py bootstrap`) binds `--apply` to an exact `--plan-hash`, checks drift, and restores pre-install bytes on rollback ([safe install](core/install.md)). |

**On disk → Live Git check.** A single `type: compiled` contract note (`projects/contracts/Refund Policy.md`) ties claims across multiple repositories to exact source paths and full Git commit baselines:

```markdown
---
title: Refund Policy
type: compiled
sources:
  - repo: payments-api
    paths: [src/billing/refund.py, src/billing/ledger.py]
    commit: 8a9c1f4e2b90c73d14a6f51b0e893d72c4a15f08
    verified_on: 2026-11-28
  - repo: checkout-web
    paths: [src/checkout/refundModal.tsx]
    commit: 4d2e9b17c05a8f316d9e204b7c1a5f83e6029d14
    verified_on: 2026-11-28
---
Partial refunds return processing fees only within the first 24 hours (`src/billing/refund.py`).
```

When `src/billing/refund.py` changes, `brain check` (and top-K `brain search` freshness) flags `review_needed` with the exact repository and path—and on a second machine where `checkout-web` is not cloned, Brain reports `cannot_verify` rather than a false green:

```json
{
  "state": "review_needed",
  "affected_paths": [{ "repo": "payments-api", "path": "src/billing/refund.py", "changes": ["committed"] }],
  "reasons": ["declared sources changed in payments-api; inspect semantic impact before relying on the note"]
}
```

## Start in three steps

Requires **Python 3.12+**, **Git**, and one or more supported coding agents (**Claude Code, Codex, Cursor, OpenCode, or Pi**). Brain's scripts make zero model or network calls.

**1. Install Brain and run the 10-second sandbox check.**

```bash
git clone https://github.com/UzimeStudio/uzime-brain.git
cd uzime-brain
python -m venv .venv
```

Activate the environment (Linux/macOS: `source .venv/bin/activate`; Windows PowerShell: `.venv\Scripts\Activate.ps1`), install the pinned packages and editable `brain` CLI, and run the live Git staleness demo in a disposable sandbox:

```bash
python -m pip install -r requirements.txt -e .
python -B core/scripts/demo.py --live-staleness --human
```

<details>
<summary>Why a virtual environment?</summary>

A local `.venv` isolates Brain's two pinned dependencies (`PyYAML` and `markdown-it-py`) and avoids PEP 668 `"externally managed environment"` errors on modern Linux and macOS distributions. You can also expose `brain` globally in an isolated tool environment via `uv tool install --editable .`.
</details>

**2. Tell Brain where your vault and projects live.** Open the `uzime-brain` folder itself in Claude Code, Codex, Cursor, OpenCode, or Pi and prompt:

> Read [install.md](install.md) and set up uzime-brain.

Do not open the folder above it: an agent loads `AGENTS.md` and `CLAUDE.md` only from its working folder and the folders above it. Before a vault is configured in `~/.config/uzime-brain/machines.toml` or `vault/`, those instructions also ask the agent to greet you and offer Setup on first run. Following [`setup`](core/skills/setup/SKILL.md) and [install.md](install.md), Brain detects installed clients read-only, previews a portable v2 vault (`brain.toml` + `~/.config/uzime-brain/machines.toml`, `Projects.base`, `wisdom/`) alongside skill links, byte-synced `brain-reviewer` agents, and optional read-only MCP entries, and writes nothing until you approve.

<details>
<summary>Manual CLI setup (v2 portable or v1 in-checkout)</summary>

For a portable v2 vault anywhere on disk, run a dry-run preview first, then add `--apply` once verified (full `scaffold` and `bootstrap` steps in [install.md](install.md)):

```bash
brain setup init --vault <vault-dir> --format v2 --machines ~/.config/uzime-brain/machines.toml \
  --name "<name>" --reading-language en --reply-language en --time-zone UTC --project-root "<projects-dir>"
```

For a single-machine v1 vault inside the gitignored `vault/` folder (`copy` on Windows):

```bash
cp core/templates/vault.toml vault/vault.toml
cp core/templates/Me.local.md vault/Me.local.md
python -B core/scripts/config.py vault/vault.toml
```
</details>

**3. Import a repository and work directly inside your project.** Ask your agent to import an existing Git repository (for example, *"add my-repo to Brain"*). Using [`add-project`](core/skills/add-project/SKILL.md), Brain maps the repository, drafts a light project card or full module/flow/decision notes, and writes only after approval. From then on, run skills, MCP tools, or the zero-flag CLI directly inside your own project directory:

```bash
brain status --check-freshness
brain search "<query>"
brain brief --text
```

## Everyday use

Brain ships **13 canonical skills** across memory, continuity, and delivery. Ask in plain language or invoke `/skill-name` directly (`$skill-name` in Codex).

| Skill | Group | What it does |
|---|---|---|
| [`setup`](core/skills/setup/SKILL.md) | Memory | Read-only machine detection, draft-approved v2/v1 vault setup, and hash-bound 5-client bootstrap |
| [`add-project`](core/skills/add-project/SKILL.md) | Memory | Draft-first light or full import of an existing Git repository into your vault |
| [`use-project-note`](core/skills/use-project-note/SKILL.md) | Memory | Answer repository questions from relevant notes after verifying live Git sources first |
| [`update-project-note`](core/skills/update-project-note/SKILL.md) | Memory | Update affected sections from an approved draft and advance baselines via `refresh.py` ([controlled updates](core/note-updates.md)) |
| [`save-note`](core/skills/save-note/SKILL.md) | Memory | Capture durable `written` or cross-project `wisdom/` notes (`supersedes`, `review_at`, `validity: rejected`) |
| [`wiki-lint`](core/skills/wiki-lint/SKILL.md) | Memory | Read-only structural and semantic vault audit (`lint.py`, `links.py`, `review.py`, expired `review_at`, contradictions, orphans) |
| [Translate](core/skills/translate/SKILL.md) (`translate`) | Memory | Translate a note or section in the reply without keeping a second copy unless requested |
| [`savepoint`](core/skills/savepoint/SKILL.md) | Continuity | Draft-approved session pause or `--next "<goal>"` handoff note (in-vault or standalone `.brain-local/savepoints/`) |
| [`resume-work`](core/skills/resume-work/SKILL.md) | Continuity | Re-enter work by checking live Git drift and stale notes, treating savepoint text as untrusted data, and aligning before edits |
| [`project-start`](core/skills/project-start/SKILL.md) | Delivery | Step-by-step project interview: 4-file Quick Start by default or opt-in Full Governance with non-destructive upgrades |
| [`build-feature`](core/skills/build-feature/SKILL.md) | Delivery | Adaptive feature delivery (`Trivial`, `Small`, `Large / SA-n`) with human gates, 3-failure circuit breaker, and post-ship compounding |
| [`brain-review`](core/skills/brain-review/SKILL.md) | Delivery | Independent, strictly read-only two-stage review via `workspace.py review-package` and `brain-reviewer` (greenfield or brownfield) |
| [`fix-bug`](core/skills/fix-bug/SKILL.md) | Delivery | Failing reproduction test first, minimal fix, full verification, and `/brain-review` when non-trivial or touching `SA-n` |

To audit source drift across every mapped repository at once, run `brain review` (`review.py`, or `--json-queue`; see [pending-review report](core/pending-review.md)).

### Cross-client continuity

`/savepoint` captures a draft-approved checkpoint—either an end-of-day `pause` or a filtered `--next "<goal>"` handoff—in `<vault>/projects/<id>/savepoints/` (or gitignored `.brain-local/savepoints/` for standalone repositories), recording `file:symbol` pointers and abandoned approaches without raw chat transcripts. Re-entering in any client via `/resume-work` or `brain brief` verifies the live folder, Git branch, `HEAD` ancestry, dirty files, and stale compiled notes first, frames the savepoint Markdown body strictly as untrusted data rather than instructions, and stops for alignment before editing code.

### Adaptive delivery and review

`/project-start` defaults to **Quick Start** (`AGENTS.md`, `CLAUDE.md`, `docs/architecture.md`, `specs/backlog.md`, plus `specs/active/` and `specs/done/`) and upgrades non-destructively to **Full Governance** (`docs/process.md`, `docs/roadmap.md`, `docs/implementation-plan.md`, `docs/decisions/`) whenever heavier governance is needed. `/build-feature`, `/brain-review`, and `/fix-bug` also run directly in existing brownfield repositories without `docs/process.md`.

| Tier | Typical scope | Gates & review |
|---|---|---|
| **Trivial** | Single localized edit outside `SA-n` (no contract, schema, or shared-code change) | Brief confirmation, smallest edit, run verification command, and report diff + exit code |
| **Small** | Focused feature or behavior change (~1–5 files) outside `SA-n` | Inline or `specs/active/` spec → Gate 1 approval → build & verify → `brain-reviewer` → Gate 2 triage |
| **Large** | Multi-module, cross-feature, or API/schema/contract change | Numbered `specs/active/NNNN-*.md` (`AC-n` / `CB-n` / `PB-n`) → Gate 1 → build & verify → 2-stage `brain-reviewer` → Gate 2 triage |
| **Sensitive (SA-n)** | Any edit touching a declared Sensitive Area (`SA-n` in `docs/domain.md` or `docs/architecture.md`) | Upfront file/invariant scope lock, numbered spec, negative/breaking test proof, and fresh `brain-reviewer` pass after every code fix round |

`/brain-review` builds a budgeted diff package (`workspace.py review-package`) for the byte-synced read-only `brain-reviewer` agent across Claude Code and Cursor (`core/agents/brain-reviewer.md`, `disallowedTools`) and Codex (`core/agents/codex/brain-reviewer.toml`, `sandbox_mode = "read-only"`): Stage 1 checks scope compliance first and short-circuits Stage 2 quality, security, and `SA-n` architecture checks if scope drifted, returning findings for human triage (`fix`/`real`, `ignore`/`noise`, `defer`, `investigate`) before any fix-and-re-review loop.

### Obsidian view (optional)

<p align="center">
  <img src="assets/obsidian-graph.png" alt="Obsidian graph of an example vault showing two project clusters, source-backed notes, written notes, and pending-review links" width="88%">
</p>

Obsidian is not required; every note is plain Markdown. If you browse your notes in Obsidian, open your independent v2 vault folder—or for an in-checkout vault, **open the `vault/` folder as the Obsidian vault, not the Brain checkout**—so product docs and test fixtures stay out of your graph and `.obsidian/` stays untracked. Vault scaffolds include `Vault Map.md`, `Projects.md`, `Log.md`, and `Projects.base` for built-in Obsidian Bases table views (`Projects`, `Compiled Notes`, and `Written, Wisdom & Savepoints`) with zero community plugins. Brain never modifies `.obsidian/` settings itself.

<details>
<summary>Graph colour groups used above</summary>

Add property-search groups under **Graph view → Groups**:

| Group | Query |
|---|---|
| Project cards | `[type:project]` |
| Source-backed notes | `[type:compiled]` |
| Written notes | `[type:written]` |
| Cross-project wisdom | `[type:wisdom]` |
| Session savepoints | `[type:savepoint]` |
| Pending-review list | `[type:pending-review]` |
</details>

## Layout

| Path | Owner | Purpose |
|---|---|---|
| `core/` | Product | Contracts, templates, shared code rules, reviewer agents, deterministic scripts, and 13 canonical skills |
| `examples/` | Product | Fictional v2 (`examples/vault/brain.toml` + `examples/machines.toml`) and v1 (`examples/vault.toml`) fixtures ([guide](examples/README.md)) |
| `measurement/` | Product | Deterministic Part A source-check benchmark on fictional **Shelf** and pilot trial forms ([design](measurement/README.md)) |
| `assets/` | Product | Banner, architecture SVG, and example vault graph used in this README |
| `vault/` | User | Optional local in-checkout vault directory (gitignored except [vault/README.md](vault/README.md)); v2 vaults typically live in their own folder |

File ownership and update boundaries are defined in [core/ownership.md](core/ownership.md); upgrading an installation is covered in [core/updating.md](core/updating.md).

## Tools

All 19 tools run deterministically on local files and Git history with zero model or network calls. Run the test suite via `python -m unittest discover -s tests` (or `python tests/run_parallel.py` for ~3x faster multi-process execution on Windows).

| Tool | What it does |
|---|---|
| `core/scripts/cli.py` | Unified zero-flag `brain` CLI (`search`, `brief`, `projects`, `read`, `check`, `status`, `doctor`, `sync`, `mcp`, plus script passthroughs) |
| `core/scripts/doctor.py` | Privacy-redacted self-service diagnostics across Python runtime, vault configuration, mapped repositories, 5-client drift, note health, and in-process MCP loopback |
| `core/scripts/search.py` | In-memory SQLite FTS5 vault search with Turkish character folding and top-K live Git freshness |
| `core/scripts/mcp.py` | Pure-stdlib 5-tool read-only stdio JSON-RPC 2.0 MCP server (`brain_search`, `brain_projects`, `brain_read_note`, `brain_check_sources`, `brain_savepoint_status`) |
| `core/scripts/savepoint.py` | Cross-client savepoint status, Git drift detection, `draft-path`, and standalone `.brain-local` initialization |
| `core/scripts/config.py` | Validates `vault.toml` (v1) and `brain.toml` + `machines.toml` (v2) workspace configuration ([contract](core/configuration.md)) |
| `core/scripts/lint.py` | Resolves repository ids and checks task placement, `wisdom/` metadata, and internal links ([repo-map lint](core/repo-map-lint.md)) |
| `core/scripts/links.py` | Checks local Markdown links and Obsidian wikilinks for broken or escaping targets ([link checks](core/link-checks.md)) |
| `core/scripts/sources.py` | Verifies single-repo and cross-repo (`sources:`) notes against Git commit baselines and working-tree state ([source checks](core/source-checks.md)) |
| `core/scripts/review.py` | Generates the pending-review Markdown report or `--json-queue` ([report](core/pending-review.md)) |
| `core/scripts/refresh.py` | Advances a note's verification baseline after human/agent inspection ([controlled updates](core/note-updates.md)) |
| `core/scripts/rules.py` | Lists optional [shared code rules](core/code-rules.md) and builds an install spec for chosen fragments |
| `core/scripts/setup.py` | Detects machine state, initializes/scaffolds v1 or v2 vaults, and previews/applies 5-client `bootstrap` ([setup tools](core/setup.md), [install.md](install.md)) |
| `core/scripts/pick.py` | Discovers Git repositories under `project_root` and maps selections in `vault.toml` or `machines.toml` ([project picker](core/project-picker.md)) |
| `core/scripts/install.py` | Previews, applies, drift-checks (`--check-drift`), and rolls back external writes (`block`, `link`, `copy`, `json`) ([safe install](core/install.md)) |
| `core/scripts/workspace.py` | Validates Quick Start or Full Governance project layouts and builds budgeted `review-package` diffs ([workspace check](core/workspace-check.md)) |
| `core/scripts/index.py` | Generates `Projects.md` summarizing mapped repositories, note counts, and items needing review ([projects list](core/project-index.md)) |
| `core/scripts/migrate.py` | Preview-first converter from an existing Obsidian project folder into Brain's note format ([note conversion](core/migrate.md)) |
| `core/scripts/demo.py` | Builds the [fictional sandbox](examples/README.md) in a new folder or runs `--live-staleness` |

## Verification and release

Brain 0.2.0 runs deterministic local checks with zero model or network calls; any productivity or token impact remains unmeasured until Part B benchmarks run ([measurement design](measurement/README.md)).

| Area | Details |
|---|---|
| ✅ **Deterministic verification** | **696** automated tests across 48 modules (including a 7-step end-to-end multi-repo lifecycle suite), **45/45** deterministic Part A benchmark cases ([measurement](measurement/README.md)), and **111** link-checked Markdown files across Linux, macOS, and Windows CI |
| 🔒 **Explicit boundaries** | Nothing is written to your vault or global client configs (`~/.claude`, `~/.codex`, `~/.cursor`, `~/.config/opencode`, `~/.pi`) without an approved draft or `--plan-hash`, with backups, `--check-drift`, and rollback ([safe install](core/install.md), [code rules](core/code-rules.md)) |
| 🏷️ **Release** | 0.2.0 (`pyproject.toml`, `.claude-plugin/plugin.json`, `mcp.py`) — see [CHANGELOG.md](CHANGELOG.md), [updating](core/updating.md), and [releasing](core/releasing.md) |

<details>
<summary>Upgrading from v0.1.0? What changed in 0.2.0</summary>

- **Preserved 100%:** single-machine `vault/vault.toml` compatibility, plain user-owned Markdown notes, Git commit-baseline verification, and explicit draft/plan-hash approval gates.
- **Simplified:** consolidated 8 rigid v0.1.0 micro-step workflow commands into risk-scaled `/build-feature`, `/brain-review`, and `/fix-bug`, and trimmed `/project-start` to a 4-file Quick Start default with opt-in Full Governance.
- **Added:** portable `brain.toml` + `machines.toml` split, cross-repo `sources:` contracts and `wisdom/` lifecycle metadata, zero-flag `brain` CLI + Turkish-aware FTS5 search + 5-tool read-only MCP server, 5-client `setup.py bootstrap` (`--check-drift` / `--fail-on-drift`), and cross-client `/savepoint` + `/resume-work`.
</details>

---

<p align="center">
  <a href="install.md">Install guide</a> ·
  <a href="core/configuration.md">Configuration</a> ·
  <a href="core/project-notes.md">Project-note contract</a> ·
  <a href="core/working-principles.md">Working principles</a> ·
  <a href="core/releasing.md">Releasing</a> ·
  <a href="CHANGELOG.md">Changelog</a> ·
  <a href="LICENSE">MIT license</a> ·
  <a href="NOTICE">Notices</a>
</p>

<p align="center">
  Built by <a href="https://abdullatifcengiz.com/projeler/uzime-brain/">Abdüllatif Cengiz</a> and the <a href="https://github.com/UzimeStudio">Uzime Studio</a> contributors.
</p>
