# Versioning and releasing

## Versions

Brain uses [Semantic Versioning](https://semver.org/) with the Git tag `vMAJOR.MINOR.PATCH` matching all version-bearing product files in lockstep:

- `core/scripts/_common.py` / `core/scripts/mcp.py` (`SERVER_INFO["version"]` and `brain --version`)
- `pyproject.toml` (`[project].version`)
- `.claude-plugin/plugin.json` (`version`)
- `.claude-plugin/marketplace.json` (`metadata.version` and `plugins[0].version`)
- [README.md](../README.md) (release badge, version note, and status table)
- [CHANGELOG.md](../CHANGELOG.md) (`## [MAJOR.MINOR.PATCH] - YYYY-MM-DD`)

`tests/test_docs_release.py` checks cross-file version parity on every test run. While the major version is `0` (`0.x`), anything can change, and the changelog says what. The first release was `0.1.0`.

What counts as a breaking change after `1.0.0` (and is called out in the changelog before it):

- a new `schema_version` for workspace/vault configuration (`vault.toml`, `brain.toml`, `machines.toml`), the install spec, or note frontmatter (`projects/`, `wisdom/`, `savepoints/`);
- a removed or renamed command, subcommand, flag, or output field of the `brain` CLI (`core/scripts/cli.py`), a tool in `core/scripts/`, or a read-only MCP tool/parameter (`core/scripts/mcp.py`);
- a changed meaning of a source-check state, savepoint drift status, or install action;
- a requirement that needs a newer Python or a different tool.

Data formats carry their own `schema_version`; the product version does not stand in for it.

## Changelog

[CHANGELOG.md](../CHANGELOG.md) follows [Keep a Changelog](https://keepachangelog.com/): an `Unreleased` section on top, then `## [x.y.z] - YYYY-MM-DD` sections, newest first, grouped as Added, Changed, Fixed, Removed. Each entry names the pull request. Notes that need user action (a contract change, a manual step) go under the heading **Upgrade notes** in that release. Add entries in the pull request that makes the change.

## Release checklist

A release is a publication, so it needs the owner's explicit go-ahead.

1. Update all version-bearing files (`core/scripts/_common.py` / `core/scripts/mcp.py`, `pyproject.toml`, `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, [README.md](../README.md)) to `X.Y.Z`, and move `Unreleased` entries in [CHANGELOG.md](../CHANGELOG.md) under a new `## [X.Y.Z] - YYYY-MM-DD` heading while leaving an empty `Unreleased`.
2. Build an isolated wheel (`uv build --wheel` or `python -m pip wheel --no-deps .`), install it into a fresh virtual environment outside the checkout, and verify `brain --version`, `brain setup detect`, `brain setup init --vault <dir> --format v2 --machines <machines.toml> --name "Release Smoke" --reading-language en --reply-language en --time-zone UTC --apply`, `brain setup scaffold --example --apply`, and `brain demo --live-staleness`, plus `python -B tests/run_parallel.py`.
3. `main` is green on all CI platforms and the working tree is clean. Windows and macOS run after Linux passes on a non-doc push to `main`, on a `v*` version tag, weekly and on demand (`workflow_dispatch`), not on pull requests; check the latest run on `main` or start one.
4. Release readiness criteria hold for this release: README steps tried by someone who did not write them, the update guide followed once end to end, and the changelog current.
5. Merge that change, then tag the merge commit: `git tag -a vX.Y.Z -m "Brain X.Y.Z"` and push the tag.
6. Create the release notes from the changelog section; do not attach private data or local files.

Nothing in this repository creates a tag or publishes a release automatically.
