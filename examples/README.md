# Runnable fictional example

From a Brain checkout, install the pinned requirements, then choose a **new directory outside the product checkout**:

```text
python -m pip install -r requirements.txt -e .
python core/scripts/demo.py /absolute/path/to/new-brain-demo
```

To run an end-to-end live Git staleness demonstration inside an automatic temporary sandbox (commits a 1-line greeting edit in `app.py` and shows `sources.py` flip from `no_tracked_source_change_detected` to `review_needed`), run:

```text
python -B core/scripts/demo.py --live-staleness --human
```

Use a path appropriate to your OS; the same command works on Linux, macOS and Windows. The destination must not already exist, including an empty directory or dangling symlink. The command never resets/reuses an existing sandbox. Use a different new directory for another run. This is an explicit example setup, not a real project importer or product installer.

The command copies only fictional fixtures, initializes `repos/demo` as its own Git repository, commits the sample files using fixture-only identity, runs the greeting/blank-input checks, and records that actual commit and the UTC check date in the sandbox's compiled note. It does not use Brain's commit or populate the checked-in null baseline. Git signing/hooks are disabled for the fixture commit; line-ending normalization is pinned in the sandbox repo only. No global Git settings are written.

It then runs the existing configuration, repo-map/link, vault-link and source checks. Successful JSON includes the actual `config`, `machines`, `repository`, `note`, `source_commit` and check results. All paths and timestamps belong to this local sandbox. No network/model calls, credentials or personal repositories are used. A failure preserves partial output for inspection rather than deleting it.

```text
new-brain-demo/
  vault.toml
  machines.toml           local v2 machine mappings fixture (default_vault = "vault")
  repos/demo/             independent Git repository with README.md and app.py
  vault/brain.toml        portable v2 vault configuration fixture
  vault/projects/demo/    card, compiled overview and fictional written idea
  vault/wisdom/decisions/ fictional cross-project decision note (type: wisdom)
```

Run the application using the repository path from the JSON:

```text
python /absolute/path/to/new-brain-demo/repos/demo/app.py " Ada "
```

Expected output: `Hello, Ada!`. Blank names exit with status `2`.

For a review signal, edit the sandbox's `repos/demo/app.py`, then run Brain's `sources.py` with the JSON `config` and `note` paths. It should return `review_needed`/exit `1`; do not regenerate the sandbox or advance the baseline to hide that change. The product checker remains read-only. Written notes are not automatically rewritten.

## Checked-in v1 and v2 configuration fixtures

- **Schema v1 (`examples/vault.toml`):** single-file configuration combining preferences and relative local repository paths (`python -B core/scripts/config.py examples/vault.toml`).
- **Schema v2 (`examples/vault/brain.toml` and `examples/machines.toml`):** portable vault configuration paired with machine-local `default_vault = "vault"` and repository path mappings (`demo` mapped locally, `ledger` intentionally unmapped — reported as `unmapped_repositories` by `config.py` and as `unmapped_repos` by `brain status` / `cli.py status`):

```text
python -B core/scripts/config.py examples/vault --machines examples/machines.toml
python -B core/scripts/cli.py --machines examples/machines.toml status
```

The checked-in configs, source directory, project notes, and `examples/vault/wisdom/decisions/Demo - Blank Name Rule.md` remain static unverified fixtures. Directly treating `examples/repos/demo` inside the product checkout as an independent repository remains invalid. Use the generated sandbox for a real Git baseline. Scripted fixture checks demonstrate the plumbing, not semantic correctness for real projects, successful agent import, or token savings.
