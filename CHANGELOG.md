# Changelog

All notable changes to Brain are recorded here, newest first. The format follows [Keep a Changelog](https://keepachangelog.com/); versioning is described in [core/releasing.md](core/releasing.md).

## [Unreleased]

### Added

- Portable v2 vault configuration (`brain.toml` + explicit local `machines.toml` via `--machines`), durable `wisdom/` note layer with optional lifecycle metadata (`validity`, `rejected_reason`, `rejected_at`, `review_at`, `supersedes`, `aliases`, `tags`), and cross-repo contract freshness (`sources:`) where unmapped repositories report `cannot_verify`.
- Pure-stdlib retrieval and interface layer: Turkish-folded in-memory SQLite FTS5 search (`core/scripts/search.py`) with top-K live Git freshness, 5-tool strictly read-only stdio JSON-RPC 2.0 MCP server (`core/scripts/mcp.py`), and unified `brain` CLI (`core/scripts/cli.py`, `pyproject.toml`) including `brain brief` for zero-MCP clients.
- Cross-client continuity and dual-client review: `core/scripts/savepoint.py`, `/savepoint` and `/resume-work` skills (named to avoid colliding with built-in `/resume`), and byte-synced read-only `brain-reviewer` definitions for Claude Code (`core/agents/brain-reviewer.md`) and Codex (`core/agents/codex/brain-reviewer.toml`).
- Adaptive delivery and wiki skills: `/build-feature` (Trivial, Small, Large / `SA-n` lanes with 3-failure circuit breaker), `/brain-review` (two-stage short-circuit review, named to avoid built-in `/review`), `/save-note`, and `/wiki-lint`, plus Quick Start / Full Governance modes and `workspace.py review-package`.
- Safe installer v2 (`kind = "copy"`, `--check-drift`, managed TOML comment blocks for Codex MCP), `setup.py bootstrap`, one-prompt root `install.md`, `.claude-plugin` manifest, Obsidian `Projects.base` views (v2 scaffold), and `demo.py --live-staleness`.
- Shared stdlib helper module (`core/scripts/_common.py`) and per-repository Git check caching in `core/scripts/sources.py`.

### Changed

- Intentionally consolidated the `v0.1.0` 8-skill gated delivery workflow (removing the 7 fixed micro-step stage, chain, and change-request skills while keeping `/fix-bug`) together with `/project-start` into 4 adaptive delivery skills (`/project-start`, `/build-feature`, `/brain-review`, `/fix-bug`), establishing the canonical 13-skill v2 catalog and updating `setup.py`'s linked process-skill group (`build-feature`, `brain-review`, `fix-bug`), `AGENTS.md`, `README.md`, and `project-start` templates.
- Cleaned up stale pre-implementation clauses, undefined internal roadmap references, link targets and changelog ordering across `CHANGELOG.md`, `README.md` and `core/*.md` so published documentation matches shipped tools and behavior.
- Hardened CI triggers so `v*` release tags and Markdown/documentation updates run link and test checks, upgraded `tests/run_parallel.py`, and added real Windows NTFS junction test coverage.

## [0.1.0] - 2026-11-30

The first release.

### Added

- `NOTICE` with the MIT notice of ANEW, from which Project Start's interview order and the gated process are adapted, and a four-line How to use section in the README ([#56](https://github.com/UzimeStudio/uzime-brain/pull/56)).
- `migrate.py`: converts one project's notes from an existing Obsidian vault into Brain's format, previewed first, never changing the old vault; Add Project offers it ([#52](https://github.com/UzimeStudio/uzime-brain/pull/52)).
- A laid-out vault: `setup.py scaffold` adds the Vault Map, an append-only Log, the Projects list, `inbox/`, `areas/` and note templates, and optionally a fictional example project, never replacing a file; `index.py` writes the Projects list; Setup explains an empty vault and recommends adding one project; Add Project and Update Project Note log their writes and refresh the list ([#51](https://github.com/UzimeStudio/uzime-brain/pull/51)).
- `tests/run_parallel.py` runs the test modules side by side: on Windows the 362 tests take about 44 seconds instead of 156. Each test already uses its own temporary folder, and the CI command is unchanged ([#49](https://github.com/UzimeStudio/uzime-brain/pull/49)).
- Manual platform check (`measurement/platform-check.md`) for Windows or macOS while CI cannot run them: the test suite, the tools and skill links in a fake home, returned as one report ([#47](https://github.com/UzimeStudio/uzime-brain/pull/47)).
- Translate skill: translates a requested document, note or section into the requested language in the reply; keeps code, paths, link targets, frontmatter, identifiers and Status values; writes a file only on request, as a written note in the project's `notes/` folder inside the vault; never edits the original or changes verification fields ([#42](https://github.com/UzimeStudio/uzime-brain/pull/42)).
- Setup ends with one closing question that recommends the next step: Add Project for a project mapped during Setup, otherwise Project Start, run in the project's own folder rather than the Brain checkout ([#38](https://github.com/UzimeStudio/uzime-brain/pull/38)).
- `workspace.py`: a read-only check of a started project's files, placeholders, `AGENTS.md` mode and language lines, domain ids, sensitive areas and the gate fields of specs, plans and decision records, run by Project Start after writing and before the ship gate ([#37](https://github.com/UzimeStudio/uzime-brain/pull/37)).
- Project Start interviews the developer in thirteen steps, one decision per message with a recommendation, and after approval writes the project's `AGENTS.md`, `docs/` (product, domain, architecture, conventions, testing, security, git, process), `specs/` templates and a report. The interview order, the written process and several pilot lessons are adapted from ANEW, the AI Native Engineering Workspace (MIT) ([#36](https://github.com/UzimeStudio/uzime-brain/pull/36)).
- The gated build process for started projects: `/new-feature` (lite chain), the stage skills `/feature-analyze`, `/feature-plan`, `/feature-build`, `/feature-review`, `/feature-verify`, plus `/change-request` and `/fix-bug`, which the agent may also start when a request fits, each stage still stopping at its gate; the read-only `brain-reviewer` agent for Claude Code, linked by `setup.py agents` ([#36](https://github.com/UzimeStudio/uzime-brain/pull/36)).
- First-run welcome: while `vault/vault.toml` does not exist, the agent greets the developer and offers Setup in one question; `CLAUDE.md` imports `AGENTS.md` so Claude Code loads it in every version, and Setup tells Obsidian users to open `vault/` ([#31](https://github.com/UzimeStudio/uzime-brain/pull/31)).
- `config.py` warns when the language or time-zone lines of `Me.local.md` disagree with `vault.toml`; the configuration stays authoritative and the check never fails ([#29](https://github.com/UzimeStudio/uzime-brain/pull/29)).
- Setup trial guide and observation form for watching a first-time user without helping, with assist levels, success steps S1 to S5 and a safety check ([#27](https://github.com/UzimeStudio/uzime-brain/pull/27)).
- `setup.py detect`: a read-only scan that proposes name, languages, time zone, project folder and installed agents from the machine, so Setup shows one prefilled form and asks only for what is missing ([#25](https://github.com/UzimeStudio/uzime-brain/pull/25)).
- Project Start skill: a portable, English package that turns an idea into a plan with settled scope, acceptance criteria and reasoned technical decisions, with three helper references and six unrun scenarios ([#24](https://github.com/UzimeStudio/uzime-brain/pull/24)).
- Measurement fixture: a fictional eight-file lending project with two cross-file flows and one setting outside every note's sources, a build script, and a deterministic runner that compares the source checker with 15 pre-written cases (no model calls) ([#23](https://github.com/UzimeStudio/uzime-brain/pull/23)).
- Setup skill and `setup.py`: form-style first-time setup that writes local identity and configuration and, only where chosen, code rules, the Claude Code attribution setting and skill links, always through approved previews ([#20](https://github.com/UzimeStudio/uzime-brain/pull/20)).
- Project picker (`pick.py`): lists local Git repositories under the project root and appends the chosen one to the configuration after a dry run ([#19](https://github.com/UzimeStudio/uzime-brain/pull/19)).
- The install engine can set named keys in a JSON settings file (`kind = "json"`), used for the optional Claude Code attribution setting ([#18](https://github.com/UzimeStudio/uzime-brain/pull/18)).
- Optional shared code rules: a short catalog (working principles pre-selected; no-code-comments and Conventional Commits optional) and `rules.py`, which writes an install spec for the rules you choose ([#17](https://github.com/UzimeStudio/uzime-brain/pull/17)).
- README start-in-three-steps, update guide and release process ([#16](https://github.com/UzimeStudio/uzime-brain/pull/16)).
- Safe-install engine: preview, plan-hash approval, backups and rollback for writes to the user's own files ([#15](https://github.com/UzimeStudio/uzime-brain/pull/15)).
- Update Project Note skill and `refresh.py`, which advances a note's verification baseline only after the changed sources were listed as inspected ([#12](https://github.com/UzimeStudio/uzime-brain/pull/12)).
- Pending-review report: a Markdown list of notes whose sources changed, for Obsidian or any editor ([#11](https://github.com/UzimeStudio/uzime-brain/pull/11)).
- One authoritative task location per project, recorded as `task_source` and checked by lint ([#10](https://github.com/UzimeStudio/uzime-brain/pull/10)).
- Runnable fictional example in an independent sandbox Git repository ([#9](https://github.com/UzimeStudio/uzime-brain/pull/9)).
- Use Project Note skill: check sources before relying on a compiled note ([#8](https://github.com/UzimeStudio/uzime-brain/pull/8)).
- Add Project skill: draft-first light and full import of an existing repository ([#7](https://github.com/UzimeStudio/uzime-brain/pull/7)).
- Link checker; broken local Markdown links fail lint and CI ([#5](https://github.com/UzimeStudio/uzime-brain/pull/5)).
- Source-change checker with three states (no tracked-source change detected, review needed, cannot verify), covering committed, staged, unstaged and untracked changes ([#4](https://github.com/UzimeStudio/uzime-brain/pull/4)).
- Repo-map lint that resolves a note's repository id through the explicit configuration ([#3](https://github.com/UzimeStudio/uzime-brain/pull/3)).
- Project-note contract: project card, compiled notes with source scope and baseline, and developer-written notes ([#2](https://github.com/UzimeStudio/uzime-brain/pull/2)).
- Product foundation: `core/` and `vault/` ownership split, English working principles, user-local templates, workspace configuration contract and checker, cross-platform CI ([#1](https://github.com/UzimeStudio/uzime-brain/pull/1)).

### Changed

- Links to the private planning repository are removed so the public documentation has no dead links; a test keeps them out ([#56](https://github.com/UzimeStudio/uzime-brain/pull/56)).
- Installation, note refresh and generated reports use exclusive temporary files; invalid install ledgers fail before writing targets, ledger-save failures roll targets back, and partial rollback records completed items so it can resume ([#55](https://github.com/UzimeStudio/uzime-brain/pull/55)).
- Project Start now delivers a roadmap with phase exit criteria (`docs/roadmap.md`) and a project-level implementation plan (`docs/implementation-plan.md`) with first-phase work packages. Linked backlog entries own task status; detailed spec plans retain their approval gate. The workspace check validates planning structure and references when either new planning document is present; older workspaces remain supported ([#54](https://github.com/UzimeStudio/uzime-brain/pull/54)).
- Project Start asks fourteen steps instead of thirteen and covers what a first plan needs beyond the code: the product's languages and locales (step 2, `docs/product.md` Languages), the interface's screen states, screen sizes, accessibility target and when the visual identity is decided (step 8, `docs/conventions.md` User interface), and a new Operations step for environments, deploy and migration with their way back, monitoring, backup and restore, retention, load targets and outside services' limits and cost (step 12, `docs/architecture.md` Operations). Before the write gate it proposes the phases after the first work in dependency order and writes the accepted ones to `specs/backlog.md`; the report lists them. No new required file was added, so workspaces set up earlier still pass `workspace.py` ([#53](https://github.com/UzimeStudio/uzime-brain/pull/53)).
- On Windows without Developer Mode or an administrator terminal, skill links are made as directory junctions, which need no privilege; preview, status and rollback recognize them, and the run records `link_type`. The agent link, a file, still needs one of them, and its refusal now says so instead of only the system error; nothing is left behind, as before. Found by the manual platform check on Windows 11 ([#50](https://github.com/UzimeStudio/uzime-brain/pull/50)).
- CI runs Linux only on pull requests. Windows and macOS run after Linux passes, on a push to `main`, a version tag, a weekly schedule and manual runs; pushes that change only Markdown or `docs/` skip the workflow. Of 400 jobs between 4 and 18 November, macOS used 78% of the cost (10 times the Linux rate on a private repository) and exhausted the monthly allowance ([#48](https://github.com/UzimeStudio/uzime-brain/pull/48)).
- README shows the 68-second intro video (Turkish, with sound) under the introduction ([#46](https://github.com/UzimeStudio/uzime-brain/pull/46)).
- README redesigned: banner, badges, how-it-works and gated-process diagrams, real check output and an example Obsidian graph; the status section now separates what is shown from what is not ([#45](https://github.com/UzimeStudio/uzime-brain/pull/45)).
- The workspace check confines spec plans to local files under `specs/plans/` and flags investigations still open at ship ([#40](https://github.com/UzimeStudio/uzime-brain/pull/40)).
- Skill and agent relinking preserves neighboring files and requires an existing checkout whose local Git origin matches Brain; dangling links are refused and require manual cleanup before installation ([#39](https://github.com/UzimeStudio/uzime-brain/pull/39)).
- A skill or agent link left by another Brain checkout is no longer a dead end: the install plan shows it as `replace_link` with its current target, applies it only after approval, and rollback restores it (hardened in `#39` to require an existing Brain checkout rather than dangling links). A link item with `create_folder = true` creates its one missing folder (a fresh `~/.claude/agents`) and removes it again on rollback ([#35](https://github.com/UzimeStudio/uzime-brain/pull/35)).
- Setup pre-selects the skill links (previewed and approved like every write, and removable with `install.py rollback`), because unlinked skills cannot be found from any project other than the Brain checkout ([#34](https://github.com/UzimeStudio/uzime-brain/pull/34)).
- The README says to open the `uzime-brain` folder itself in the agent, because instruction files load only from the working folder and above; the trial form records the folder ([#33](https://github.com/UzimeStudio/uzime-brain/pull/33)).
- Fixed the install engine overwriting its own work: several blocks aimed at one new file were all planned as `create_file`, so each replaced the one before and only the last survived. Items are now planned in order against the result of the earlier ones, `create_file` refuses to replace a file that exists at apply time, and Setup verifies with `status` before it reports ([#32](https://github.com/UzimeStudio/uzime-brain/pull/32)).
- The setup trial guide separates `human` sessions from `agent-run` rehearsals, which never count toward P6-1, and records approval behavior and the Setup-or-by-hand path ([#30](https://github.com/UzimeStudio/uzime-brain/pull/30)).
- The README, the vault README and the pending-review guide say to open `vault/`, not the checkout, as the Obsidian vault, so Brain's own documents and fixtures stay out of the graph ([#28](https://github.com/UzimeStudio/uzime-brain/pull/28)).
- First-run instructions create and use a virtual environment: a system-wide `pip install` is refused on many Linux distributions, so the README's first step failed there ([#26](https://github.com/UzimeStudio/uzime-brain/pull/26)).
- Setup documents the verified Codex global-instruction rules: `~/.codex` (or `CODEX_HOME`), `AGENTS.override.md` first when present, then `AGENTS.md` ([#22](https://github.com/UzimeStudio/uzime-brain/pull/22)).
- Use Project Note skill: a question about open work reads the authority named by the card's `task_source`, not the card ([#21](https://github.com/UzimeStudio/uzime-brain/pull/21)).
- macOS CI runs on the Intel runner after the previous ARM pool failed to assign runners ([#6](https://github.com/UzimeStudio/uzime-brain/pull/6)).

### Upgrade notes

None: there is no earlier release to upgrade from.
