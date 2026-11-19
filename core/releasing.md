# Versioning and releasing

## Versions

Brain uses [Semantic Versioning](https://semver.org/) with the Git tag `vMAJOR.MINOR.PATCH` as the single source of the version. Until the first tagged release the version is `0.x`: anything can change, and the changelog says what. The first release is `0.1.0`.

What counts as a breaking change after `1.0.0` (and is called out in the changelog before it):

- a new `schema_version` for the workspace configuration, the install spec or the note frontmatter;
- a removed or renamed command, flag or output field of a tool in `core/scripts/`;
- a changed meaning of a source-check state or an install action;
- a requirement that needs a newer Python or a different tool.

Data formats carry their own `schema_version`; the product version does not stand in for it.

## Changelog

[CHANGELOG.md](../CHANGELOG.md) follows [Keep a Changelog](https://keepachangelog.com/): an `Unreleased` section on top, then `## [x.y.z] - YYYY-MM-DD` sections, newest first, grouped as Added, Changed, Fixed, Removed. Each entry names the pull request. Notes that need user action (a contract change, a manual step) go under the heading **Upgrade notes** in that release. Add entries in the pull request that makes the change.

## Release checklist

A release is a publication, so it needs the owner's explicit go-ahead.

1. `main` is green on all CI platforms and the working tree is clean. Windows and macOS run after Linux passes on a push to `main`, on a version tag, weekly and on demand (`workflow_dispatch`), not on pull requests; check the latest run on `main` or start one.
2. Roadmap phase P6 exit criteria hold for this release: README steps tried by someone who did not write them, the update guide followed once end to end, and the changelog current.
3. Move `Unreleased` entries under a new `## [x.y.z] - date` heading and leave an empty `Unreleased`.
4. Merge that change, then tag the merge commit: `git tag -a vX.Y.Z -m "Brain X.Y.Z"` and push the tag.
5. Create the release notes from the changelog section; do not attach private data or local files.

Nothing in this repository creates a tag or publishes a release automatically.
