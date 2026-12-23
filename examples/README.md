# Runnable fictional examples

Fictional repository, portable v2 vault, and configuration fixtures for testing Brain's Git staleness checks locally with zero model or network calls.

## 10-second live staleness demo

Run an end-to-end check in an automatic temporary sandbox (initializes an isolated `repos/demo` Git repo, stamps the baseline commit into the compiled overview note, commits a one-line greeting edit in `app.py`, and verifies `sources.py` flips from `no_tracked_source_change_detected` to `review_needed`):

```bash
python -B core/scripts/demo.py --live-staleness --human
# or, after installing `brain` (`python -m pip install -r requirements.txt -e .` or `uv tool install`):
brain demo --live-staleness --human
```

## Build a full disposable sandbox

Install the pinned dependencies and generate an inspectable sandbox at a **new path outside this checkout** (the destination must not already exist; `demo.py` never reuses or resets an existing folder and touches no global Git settings):

```bash
python -m pip install -r requirements.txt -e .
python -B core/scripts/demo.py /absolute/path/to/new-brain-demo
```

Generated layout:

```text
new-brain-demo/
  vault.toml              single-machine v1 configuration fixture
  machines.toml           local v2 machine mappings (default_vault = "vault")
  repos/demo/             independent Git repository (README.md and app.py)
  vault/brain.toml        portable v2 vault configuration
  vault/projects/demo/    project card, compiled overview, and written note
  vault/wisdom/decisions/ cross-project decision note (type: wisdom)
```

Run the sample CLI (`Hello, Ada!`; blank input exits with status `2`), then edit `repos/demo/app.py` to watch `brain check` or `sources.py` report `review_needed` (read-only — notes are never rewritten automatically):

```bash
python /absolute/path/to/new-brain-demo/repos/demo/app.py " Ada "

# After editing repos/demo/app.py:
brain --machines /absolute/path/to/new-brain-demo/machines.toml check
python -B core/scripts/sources.py /absolute/path/to/new-brain-demo/vault.toml \
  "/absolute/path/to/new-brain-demo/vault/projects/demo/compiled/Demo - Overview.md"
```

## Checked-in configuration fixtures

- **Schema v2 (`examples/vault/brain.toml` and `examples/machines.toml`):** portable vault configuration paired with machine-local `default_vault = "vault"` and repository path mappings (`demo` mapped locally; `ledger` intentionally unmapped — reported as `unmapped_repositories` by `config.py` and `unmapped_repos` by `cli.py status` / `brain status`):

```bash
python -B core/scripts/config.py examples/vault --machines examples/machines.toml
python -B core/scripts/cli.py --machines examples/machines.toml status
```

- **Schema v1 (`examples/vault.toml`):** single-file configuration combining preferences and relative local repository paths:

```bash
python -B core/scripts/config.py examples/vault.toml
```

Checked-in `examples/repos/demo` is a static source folder inside the Brain checkout with no `.git` history or recorded commit baseline. Generate a `demo.py` sandbox outside the checkout whenever you want to run live Git commit-baseline checks.
