# Contributing to Brain

Brain is a local-first, source-verified developer memory and read-only retrieval toolkit. Every change must preserve explicit user authority, preview-before-write safety, and deterministic local verification.

## 1. Environment Setup (PEP 668 Safe)

Many Linux distributions and managed Python installs reject system-wide `pip install` (PEP 668). Always create and activate a virtual environment inside your checkout first:

```bash
# Linux / macOS:
python3 -m venv .venv
source .venv/bin/activate

# Windows PowerShell:
python -m venv .venv
.venv\Scripts\Activate.ps1

python -m pip install -r requirements.txt -e .
```

If you use `uv`, run commands via `uv run python -B ...` without committing a `uv.lock` file.

## 2. Local Verification Before Opening a PR

Run the full deterministic verification suite locally — zero model, network, or paid API calls are required:

```bash
# 1. Zero-dependency entrypoint check (must work even without PyYAML / markdown-it-py)
python -B core/scripts/setup.py detect
python -B core/scripts/cli.py --version

# 2. Parallel deterministic test suite
python -B tests/run_parallel.py

# 3. Repository Markdown, wikilink, and #heading-slug link validation
python -B core/scripts/links.py .

# 4. Deterministic source-check, bilingual IR, and quick scale benchmarks
python -B measurement/detect.py
python -B measurement/retrieval.py
python -B measurement/scale.py --profile quick --enforce-budgets
```

## 3. Architecture and Hygiene Invariants

- **Stdlib-first & zero-dep entrypoints:** Keep runtime dependencies limited to `PyYAML` and `markdown-it-py` ([pyproject.toml](pyproject.toml) and pinned [requirements.txt](requirements.txt) must stay in sync). `core/scripts/setup.py detect` and `core/scripts/cli.py --version` must run on pure Python 3.12+ stdlib before `pip install -r requirements.txt`.
- **Line endings and encoding:** Every tracked text file (`.py`, `.md`, `.toml`, `.json`, `.yml`, `.yaml`, `.base`) must use strict LF (`\n`) line endings ([.gitattributes](.gitattributes)) with **zero** UTF-8 or UTF-16 BOM bytes.
- **Skill contract (`<= 140` lines):** Canonical agent-facing files under `core/skills/<name>/SKILL.md` stay in English, within `140` lines, free of hardcoded home paths or escaping `../../` links, and paired with `agents/openai.yaml` and `evals/evals.json` (`evals/` directories are pruned from wheels and sdists).
- **Ownership boundary:** Keep personal identity, machine paths, and real project notes inside `vault/` (or an independent v2 vault + `~/.config/uzime-brain/machines.toml`), never in product commits ([core/ownership.md](core/ownership.md)). Use fictional fixtures only in `examples/` and `measurement/`.

## 4. Workflow, Safety Gates, and Changelog

- **Function-named branches and PRs:** Propose changes on descriptive branches (`feat/<topic>`, `fix/<issue>`, `perf/<area>`, `docs/<scope>`) following [core/working-principles.md](core/working-principles.md). Stage named file paths only.
- **RED-first bug fixes:** Reproduce reported defects with a failing test before changing production code. Never weaken, skip, or delete existing assertions to turn the suite green.
- **Preserve human gates and containment:** Never bypass `--plan-hash` previews in [core/scripts/install.py](core/scripts/install.py), strict read-only annotations in [core/scripts/mcp.py](core/scripts/mcp.py), symlink/junction refusals, or explicit draft approvals across skills.
- **Changelog policy:** Record user-visible changes under `## [Unreleased]` (`### Added`, `### Changed`, `### Fixed`) at the top of [CHANGELOG.md](CHANGELOG.md). Do not bump version numbers or alter released sections outside a dedicated release PR ([core/releasing.md](core/releasing.md)).

## 5. Repository Layout

| Path | Role |
|---|---|
| `core/scripts/` | Pure-Python CLI, in-memory FTS5 search, read-only MCP server, source checker, and safe installer |
| `core/skills/` | Canonical 13 skills (`SKILL.md` `<= 140` lines, `agents/openai.yaml`, `evals/evals.json`) |
| `core/agents/` | Read-only `brain-reviewer` definitions for Claude Code, Cursor, and Codex |
| `core/templates/` | Scaffold templates for v1/v2 vaults, wisdom notes, project notes, and `Projects.base` |
| `examples/` | Checked-in fictional v1 and v2 vault configurations and example notes |
| `measurement/` | Deterministic Shelf fixture (`detect.py`), bilingual IR (`retrieval.py`), and scale (`scale.py`) |
| `tests/` | Self-contained `unittest` modules run in parallel via `tests/run_parallel.py` |
| `vault/` | User-owned local vault boundary (`vault/README.md` only is tracked in Git) |

Please review our [Code of Conduct](CODE_OF_CONDUCT.md) and report security issues privately via [SECURITY.md](SECURITY.md).
