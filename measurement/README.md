# Measurement fixture

Deterministic source-check evaluation (**Part A**) built around a fictional Python lending service, **Shelf**. Every check runs locally with zero model, network, or paid API calls; model-assisted benchmarks (**Part B**) live outside this directory and require separate approval.

## What is here

| Path | Purpose |
|---|---|
| `repo/` | Baseline sources for **Shelf**, an in-memory lending service: `README.md`, `settings.py`, and seven modules under `shelf/` (eight Python files total) |
| `vault/projects/shelf/` | Project card, three compiled notes, and one written note |
| `vault.toml` | Sandbox configuration mapping repository id `shelf` |
| `cases.json` | Twenty pre-labeled Part A change scenarios (`D01`–`D20`, covering v1 and v2 vaults, cross-repo contracts, renames, gitignored caches, and unmapped repos) |
| `fixture.py` | Creates an isolated Git sandbox and optionally applies a single case's scripted change |
| `detect.py` | Runs `sources.py` across selected cases and compares actual states against `cases.json` labels |
| `retrieval.py` | Deterministic bilingual (EN + TR) and code-identifier (`camelCase`, `snake_case`, `SA-1`, `NOT` exclusions, `superseded_by`, `validity: rejected`) FTS5 IR benchmark in an auto-cleaned `$TEMP` sandbox |
| `scale.py` | Algorithmic ceiling and scale benchmark (`--profile {quick,full} [--enforce-budgets] [--json]`) verifying `O(Repos)` Git DAG batching, `O(1)` 5-tier `review-package`, and warm `VaultSearchIndex` `0`-reparse invariance |
| `pilot/` | [Setup trial guide](pilot/README.md) and observation form for evaluating first-time human or agent onboarding without automated model runs |
| `platform-check.md` | [Manual platform check](platform-check.md) for pre-release host verification alongside CI (Linux, macOS, and Windows on Python 3.12 & 3.14): test suite, CLI tools, and 5-client `setup.py bootstrap` in a disposable home |

**Shelf** models two cross-file flows: **checkout** (`cli` → `loans` → `members`, `catalog`, `models`) and **return and fee** (`cli` → `returns` → `loans`, `fees`, `catalog`). Lending rules (loan length, loan limit, fee rate, and fee cap) live in `settings.py`, which **no note lists** in `source_paths` — creating an intentional hidden dependency where rules can change while every note reports `no_tracked_source_change_detected`.

The three compiled notes also carry distinct path scopes: the overview tracks `README.md` and the entire `shelf/` directory, whereas the checkout and return notes list specific module files so a single change can invalidate one note while leaving another clean.

## Build a sandbox

```bash
python -B measurement/fixture.py /absolute/path/to/new-shelf-sandbox
python -B measurement/fixture.py /absolute/path/to/another-sandbox --case D11
```

The destination must be a new path outside the Brain checkout. `fixture.py` copies the baseline with LF line endings, commits it to an independent Git repository using a fixture-only identity (no GPG signing, hooks, or global Git writes), verifies the three-line `python -m shelf.cli` smoke check, and stamps the real baseline commit SHA and UTC date into the three compiled notes. Passing `--case <ID>` applies that case's scripted change on top.

## Run Part A

```bash
python -B measurement/detect.py
python -B measurement/detect.py --case D03 --case D11
```

Each case runs inside its own temporary sandbox and cleans up afterward. Output JSON emits one `rows` object per `(case, note)` pair (`expected_state`, `actual_state`, `reasons`, `affected_paths`, `true_impact`) plus `summary` counts (`rows`, `agree`, `disagree`, `false_alarms`, `misses`, `cannot_verify`). Exit status `0` means every actual state matched its expected label; `1` indicates a mismatch or runtime failure.

| Case group | Cases | What it verifies |
|---|---|---|
| Outside scope | `D01` | Changes outside every note's `source_paths` stay quiet |
| In scope, no behavior change | `D02`, `D03`, `D08` | Documentation edits, formatting edits, and reverted commits still flag `review_needed` (false alarms by design) |
| In scope, behavior change | `D04`–`D07`, `D09`, `D10` | Committed, unstaged, staged, untracked, moved, and deleted tracked sources flag `review_needed` |
| Hidden dependency | `D11`, `D12` | Rule changes in untracked `settings.py` stay quiet (misses by design) |
| Cannot verify | `D13`–`D15`, `D20` | Missing baseline commit, missing repository, baseline not an ancestor of `HEAD`, or an unmapped sibling repository on a secondary machine reports `cannot_verify` |
| Portable v2, cross-repo & Git resilience | `D16`–`D19` | Portable `brain.toml` + `machines.toml`, cross-repo `sources:` contracts, gitignored cache artifacts (`__pycache__`) inside directory scopes, and `git mv` rename tracking |

Part A verifies both what Brain's Git path checker detects and its intentional path-scope limits on this fixture.

## Retrieval IR and scale benchmarks

```bash
python -B measurement/retrieval.py [--json]
python -B measurement/scale.py --profile quick --enforce-budgets [--json]
python -B measurement/scale.py --profile full --enforce-budgets [--json]
```

Both runners construct isolated temporary sandboxes outside the product checkout (`not dest.resolve().is_relative_to(PRODUCT)`) and delete them automatically on exit:

- **`retrieval.py`** evaluates 24 queries against a 22-note bilingual (English + Turkish diacritics/agglutinative stems) and code-identifier corpus (`camelCase`, `snake_case`, `SA-1`, boolean `NOT` / `-term` exclusions, `superseded_by` decay, and `validity: rejected` trap notes), exiting `0` when `MRR@5 >= 0.90`, `Recall@8 >= 0.95`, and `rejected_leak_rate == 0.0` (`1` on regression).
- **`scale.py --profile quick`** (`< 2.5s`) asserts `sources.py` `O(Repos)` Git subprocess ceiling (`<= 8` calls across 25 drifted notes), `workspace.py review-package` `O(1)` Git subprocess ceiling (`<= 10` calls with `SA-1` `Tier 0` inclusion ahead of alphabetical `aaa_docs/*`), and warm `VaultSearchIndex` `0`-reparse invariance. **`--profile full`** runs the 1,600-note polyrepo/monorepo + 50-call warm MCP + 250-file `review-package` benchmark on demand (or via GitHub Actions `workflow_dispatch` with `run_scale_benchmark: true`).

## Changing the fixture

Update `cases.json` labels first, then update the scripted mutation in `fixture.py`. Adding a file under `repo/` requires updating the note scopes it belongs to, and changing the baseline commit shifts every downstream comparison. `tests/test_measurement.py` fails whenever fixture behavior drifts from `cases.json`.
