# Workspace check and review package

`workspace.py` validates a repository initialized by [Project Start](skills/project-start/SKILL.md) and builds bounded, read-only Git diff packages for [Brain Review](skills/brain-review/SKILL.md) and [Build Feature](skills/build-feature/SKILL.md). It writes nothing, makes no network or model calls, and uses only the Python standard library plus `_common.py`.

```bash
python core/scripts/workspace.py /path/to/project [--mode {auto,quick,full}]
python core/scripts/workspace.py check /path/to/project [--mode {auto,quick,full}]
python core/scripts/workspace.py review-package /path/to/project [--base <ref>] [--max-bytes 65536] [--spec <path>] [--json]
```

## Structure checks (`check`)

`--mode` selects `auto` (default), `quick`, or `full`. In `auto` mode, `detect_mode` chooses `"full"` only when at least one Brain-specific Full Governance marker exists (`docs/process.md`, `specs/plans/`, or a `Mode: lite` / `Mode: strict` line in `AGENTS.md`), and `"quick"` otherwise — keeping brownfield Quick Start repositories with pre-existing `docs/testing.md`, `docs/security.md`, `docs/conventions.md`, or `docs/decisions/` in `"quick"` mode while still catching partial Full Governance repositories. Pass `--mode quick` or `--mode full` to enforce a mode explicitly regardless of markers.

- **Quick Start (`"mode": "quick"`):**
  - **Layout:** verifies all four core files (`AGENTS.md`, `CLAUDE.md` containing `@AGENTS.md`, `docs/architecture.md`, `specs/backlog.md`) are non-empty UTF-8 regular files inside the repository without symlink/junction traversal, and both spec directories (`specs/active/`, `specs/done/`) exist as real directories.
  - **Placeholders:** checks `AGENTS.md`, `CLAUDE.md`, `docs/`, and `specs/` for unreplaced placeholders (`PROJECT_NAME`, `PROJECT_SUMMARY`, `CHAT_LANGUAGE`, `DOCS_LANGUAGE`, `VERIFY_COMMAND`, `COMMIT_RULE`, `TRIVIAL_POLICY`, `NEXT_COMMAND`, and `Mode: MODE` on `Mode:` lines without false-flagging prose such as `WAL MODE`).
  - **Spec numbering:** active and shipped specs under `specs/active/` and `specs/done/` follow `NNNN-short-name.md` without duplicate numbers.
- **Full Governance (`"mode": "full"`):**
  - **Files & AGENTS.md:** all 16 `REQUIRED` files/folders exist (`docs/project-start-report.md` is written after acceptance and is not required); `AGENTS.md` carries filled `Mode: lite|strict`, `Language: chat=… · docs=…`, and `Verification command:` lines.
  - **Domain & decisions:** `docs/domain.md` numbers `BR-n`, `INV-n`, and `SA-n` sequentially without gaps or repeats and lists `SA-n` lines or `- none` under `Sensitive areas`; decision records follow `NNNN-short-name.md`, have valid `Status` (`Proposed`, `Accepted`, or `Superseded by NNNN` pointing to an existing record), and appear in `docs/decisions/README.md`.
  - **Specs, plans & gates:** specs carry valid `Status`, `Mode`, `Self-check`, and `Sensitive area` values; specs past `Draft` have `Self-check: done`; `Shipped` specs live exclusively in `specs/done/`; `In progress` and `Shipped` specs reference a local `specs/plans/*.md` file with `Status: Approved` and `Approved by / on: <name>, <YYYY-MM-DD>`; plan `## Triage` rows use verdicts `real | fix | noise | ignore | defer | investigate` (`fix` aliases `real`; `ignore` aliases `noise`), and shipped plans resolve every triage finding (`investigate` closed, `real` and `fix` findings paired with a non-empty `Fixed in` commit/evidence rather than `—`).
  - **Delivery planning:** when either `docs/roadmap.md` or `docs/implementation-plan.md` exists, both must be local files with sequential `P-1`..`P-n` phases, acyclic dependencies, required fields, non-empty implementation-plan sections, and matching `specs/backlog.md` `B-n` entries.

Bare `workspace.py /path/to/project` preserves the v0.1 `{"findings": [...]}` JSON schema in `"full"` mode; `workspace.py check /path/to/project` (and Quick Start checks) include `"mode"`. Markdown link resolution is checked separately via `core/scripts/links.py`. Exit `0`: no findings; `1`: findings JSON; `2`: missing, unreadable, or symlinked root.

## Bounded diff bundler (`review-package`)

`review-package` produces a deterministic Markdown (or `--json`) review bundle bounded by `--max-bytes` (default `65536`):

- Auto-selects diff scope: `explicit-base` (`--base`), `branch` (`merge-base` against `origin/HEAD`, `main`, or `master`), `working-tree` (`HEAD`), or `unborn` (empty tree).
- Disables external Git diff drivers and textconv filters (`--no-ext-diff --no-textconv --color=never`), normalizes prefixes and renames (`diff.renames=true`), and uses `-U10` context.
- Auto-attaches an excerpt of the single active spec in `specs/active/` (or `--spec <path>`), prioritizes regular source files ahead of lockfiles, rejects symlinks/junctions and binary files, and lists every omitted item in an explicit overflow manifest.
