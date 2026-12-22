---
name: wiki-lint
description: Audit a Brain vault for structural and semantic health by running lint.py --graph, links.py, and review.py, then inspecting for contradictions, orphan notes, zombie links, duplicate aliases, expired review_at dates, and superseded decisions. Strictly read-only until the user approves edits. Use when auditing, maintaining, or cleaning up a vault.
argument-hint: "[<vault-path>]"
---

# Wiki lint

Vault target (given with the command, or resolved from the active Brain config when started implicitly): $ARGUMENTS

Audit a Brain vault in two passes — deterministic tooling first, semantic review second. This skill is **strictly read-only** until the user explicitly approves concrete edits.

## 1. Locate vault and config

Identify `<vault>` and `<config>` (`<vault>/brain.toml` for v2, or `<vault>/vault.toml` for v1), plus optional `<machines.toml>` (`~/.config/uzime-brain/machines.toml` or explicit path) when using `brain.toml`. Refuse to guess or modify symlinks pointing outside the vault.

## 2. Pass 1 — Deterministic checks (read-only)

Run the existing scripts and record exact counts and raw findings:

1. **Repo-map, metadata, lifecycle, and wiki-graph lint:**
   ```bash
   python <Brain>/core/scripts/lint.py <config> <vault>/projects --graph
   ```
   Pass `--machines <machines.toml>` when using `brain.toml`, and `--wisdom <vault>/wisdom` when `wisdom/` exists outside `<vault>/wisdom` (add `--fail-on-expired` or `--fail-on-superseded` only for strict CI checks). Record `findings` (including missing `#heading-slug` anchors, ambiguous multi-match `supersedes` targets, and `type: note` hints), `expired_review_at`, `superseded_active`, `orphans`, `zombie_links`, and `duplicate_aliases` from the JSON output.
2. **Whole-vault local Markdown, wikilink, and `#heading-slug` anchor check:**
   ```bash
   python <Brain>/core/scripts/links.py <vault>
   ```
3. **Source freshness queue (no file written):**
   ```bash
   python <Brain>/core/scripts/review.py <config> <vault>/projects --json-queue
   ```
   Pass `--machines <machines.toml>` when using `brain.toml`. Record `review_needed`, `cannot_verify`, and `expired_review_at`; treat `cannot_verify` (including unmapped repos on this machine) honestly — **never** report an unmapped repository as fresh.

## 3. Pass 2 — Semantic health audit (read-only)

Read active Markdown notes under `<vault>/projects/` and `<vault>/wisdom/` (skipping `.git/`, templates, and symlinks) and cross-check Pass 1 outputs against five classes of drift:

1. **Expired `review_at` dates:** verify Pass 1's `expired_review_at` list (`validity` not `rejected`, `review_at <= today` UTC) and inspect each due note to recommend bumping `review_at` or refreshing/archiving claims.
2. **Superseded decisions & alias collisions:** inspect Pass 1's `superseded_active`, `duplicate_aliases`, and `lint.py` `supersedes` findings (dangling targets, ambiguous multi-match targets, and cycles) to flag replaced notes still left active (`validity: current` without archival) or active notes colliding on the same normalized alias.
3. **Contradictions:** compare claims across active `compiled`, `written`, and `wisdom` notes covering the same repo or topic (ignore notes archived with `validity: rejected`). Quote both conflicting statements with exact note paths and headings.
4. **Orphan notes & zombie links:** review Pass 1's deterministic `orphans` (active non-index project/wisdom notes with zero incoming links from active notes, project cards, or `Vault Map.md`) and `zombie_links` (active notes still linking to `validity: rejected` notes without replacement context).
5. **Stale source-backed notes:** group `review_needed` and `cannot_verify` items from `review.py` (covering source-backed project cards, `compiled` notes, and source-backed `wisdom` notes, including `renamed_to` / `renamed_from` path moves) with affected paths and last verified commit/date.

## 4. Present the audit report

Produce one compact, scannable report:

- **Summary table:** counts for broken links/lint errors, duplicate aliases, zombie links, contradictions, expired `review_at`, superseded-chain issues, orphan notes, `review_needed`, and `cannot_verify`.
- **Prioritized findings:** group as `Broken` -> `Contradiction` -> `Zombie / Alias Collision` -> `Stale / Expired` -> `Superseded` -> `Orphan`. Each item names the file path(s), concrete evidence, and **one recommended action**:
  - Refresh stale source-backed note (and update renamed `source_paths`) via [update-project-note](../update-project-note/SKILL.md) (`/update-project-note`)
  - Record resolution or archive outdated note with `validity: rejected` via [save-note](../save-note/SKILL.md) (`/save-note`)
  - Add navigation link / update zombie link to replacement note / disambiguate duplicate alias / fix broken `#heading-slug` target / bump `review_at` / keep as-is
- Separate deterministic tool findings from semantic observations. `"Clean"` is a valid result — never invent issues.

## 5. Stop at the approval gate

- **Write nothing during the audit.** Ask which findings (if any) the user wants drafted as changes.
- Before applying any approved cleanup, show the exact diff per file and wait for approval.
- **Never silently delete notes** — archive obsolete or disproved notes with `validity: rejected`, `rejected_reason`, and `rejected_at`. Never rewrite user `written` notes without explicit approval.
- Only after approved edits finish, optionally ask to append `## [YYYY-MM-DD] cleanup | <scope>` to the end of `Log.md` and re-run the checks from Pass 1.
