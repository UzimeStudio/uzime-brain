# Workspace check and review package

`workspace.py` validates a repository initialized by [Project Start](skills/project-start/SKILL.md) and builds bounded, read-only Git diff packages (via `_review_package.py`) for [Brain Review](skills/brain-review/SKILL.md) and [Build Feature](skills/build-feature/SKILL.md). It writes nothing, makes no network or model calls, and uses only the Python standard library plus `_common.py` and `_review_package.py`.

```bash
python core/scripts/workspace.py /path/to/project [--mode {auto,quick,full}] [--allow-id-gaps]
python core/scripts/workspace.py check /path/to/project [--mode {auto,quick,full}] [--allow-id-gaps]
python core/scripts/workspace.py review-package /path/to/project[/subdir] [--base <ref>] [--max-bytes 65536] [--spec <path>] [--json]
```

## Structure checks (`check`)

`--mode` selects `auto` (default), `quick`, or `full`. In `auto` mode, `detect_mode` chooses `"full"` only when at least one Brain-specific Full Governance marker exists (`docs/process.md`, `specs/plans/`, or a `Mode: lite` / `Mode: strict` line in `AGENTS.md`), and `"quick"` otherwise — keeping brownfield Quick Start repositories with pre-existing `docs/testing.md`, `docs/security.md`, `docs/conventions.md`, or `docs/decisions/` in `"quick"` mode while still catching partial Full Governance repositories. Pass `--mode quick` or `--mode full` to enforce a mode explicitly regardless of markers.

- **Quick Start (`"mode": "quick"`):**
  - **Layout:** verifies all four core files (`AGENTS.md`, `CLAUDE.md` containing `@AGENTS.md`, `docs/architecture.md`, `specs/backlog.md`) are non-empty UTF-8 regular files inside the repository without symlink/junction traversal, and both spec directories (`specs/active/`, `specs/done/`) exist as real directories.
  - **Placeholders & monorepo `AGENTS.md`:** checks `AGENTS.md`, `CLAUDE.md`, `docs/`, `specs/`, and non-ignored nested monorepo `*/AGENTS.md` files (1–2 levels deep, skipping `.git`, `node_modules`, `.venv`, gitignored folders, and symlinks) for unreplaced placeholders (`PROJECT_NAME`, `PROJECT_SUMMARY`, `CHAT_LANGUAGE`, `DOCS_LANGUAGE`, `VERIFY_COMMAND`, `COMMIT_RULE`, `TRIVIAL_POLICY`, `NEXT_COMMAND`, and `Mode: MODE` / `{{MODE}}` / `<MODE>` without false-flagging prose such as `WAL MODE`).
  - **Spec & backlog numbering:** active and shipped specs under `specs/active/` and `specs/done/` follow `NNNN-short-name.md` without duplicate numbers; `specs/backlog.md` `B-n` entries increase monotonically without duplicates.
- **Full Governance (`"mode": "full"`):**
  - **Files & AGENTS.md:** all 16 `REQUIRED` files/folders exist (`docs/project-start-report.md` is written after acceptance and is not required); `AGENTS.md` carries filled `Mode: lite|strict`, `Language: chat=… · docs=…`, and `Verification command:` lines.
  - **Domain & decisions:** `docs/domain.md` numbers `BR-n`, `INV-n`, and `SA-n` contiguously (`1, 2, 3 …`, where `- BR-2 — Retired: …` tombstones preserve contiguity) or monotonically without duplicates when `--allow-id-gaps` is passed after parallel branch merges, and lists `SA-n` lines or `- none` under `Sensitive areas`; decision records accept 3- or 4-digit brownfield ADR filenames (`NNN-short-name.md` or `NNNN-short-name.md`), have valid `Status` (`Proposed`, `Accepted`, or `Superseded by NNN[N]` pointing to an existing record), and appear in `docs/decisions/README.md`.
  - **Specs, plans & gates:** specs carry valid `Status`, `Mode`, `Self-check`, and `Sensitive area` values; specs past `Draft` have `Self-check: done`; `Shipped` specs live exclusively in `specs/done/`; `In progress` and `Shipped` specs reference either `specs/plans/NNNN-plan.md` or slug-paired `specs/plans/<spec-stem>-plan.md` (avoiding parallel feature-branch collisions) with `Status: Approved` and `Approved by / on: <name>, <YYYY-MM-DD>`; plan `## Triage` rows use verdicts `real | fix | noise | ignore | defer | investigate`, and shipped plans resolve every triage finding (`investigate` closed, `real` and `fix` findings paired with a non-empty `Fixed in` commit/evidence rather than `—`).
  - **Delivery planning:** when either `docs/roadmap.md` or `docs/implementation-plan.md` exists, both must be local files with sequential `P-1`..`P-n` phases, acyclic dependencies, required fields, non-empty implementation-plan sections, and matching `specs/backlog.md` `B-n` entries.

Bare `workspace.py /path/to/project` preserves the v0.1 `{"findings": [...]}` JSON schema in `"full"` mode; `workspace.py check /path/to/project` (and Quick Start checks) include `"mode"`. Markdown link resolution is checked separately via `core/scripts/links.py`. Exit `0`: no findings; `1`: findings JSON; `2`: missing, unreadable, or symlinked root.

## Bounded diff bundler (`review-package`)

`review-package` produces a deterministic Markdown (or `--json`) review bundle bounded by `--max-bytes` (default `65536`) using an `O(1)` single-pass `git diff -U10` stream:

- Auto-selects diff scope: `explicit-base` (`--base`), `branch` (`merge-base` against `origin/HEAD`, `main`, or `master`), `working-tree` (`HEAD`), or `unborn` (empty tree). Passing a monorepo subdirectory scopes `tracked_files`, `untracked_files`, and `diff` to that path (`scope_subdir`) while resolving active specs from `<subdir>/specs/active/` or root `specs/active/`.
- Disables external Git diff drivers and textconv filters (`--no-ext-diff --no-textconv --color=never`), normalizes prefixes and renames (`diff.renames=true`), and pre-skips symlinks/junctions, binaries, and oversized lockfiles.
- Resolves `specs/active/` smartly when `--spec` is omitted: attaches the sole active spec, or when multiple active specs exist auto-selects (1) the single active spec modified in `tracked_files`, else (2) the single active spec matching the current branch token/ID, else records an explicit `ambiguous active specs; pass --spec` entry in `overflow`.
- Packs diffs deterministically across 5 priority tiers (`Tier 0`: paths cited in the resolved active spec or `SA-n` -> `Tier 1`: production/security code -> `Tier 2`: tests -> `Tier 3`: `docs/` & `*.md` prose -> `Tier 4`: lockfiles), listing every omitted item in the overflow manifest.
