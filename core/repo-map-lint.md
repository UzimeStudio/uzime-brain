# Repository-map lint

Repository-map lint resolves a note's `repo` id through the explicit [configuration](configuration.md), never by its title, folder name, current directory or a fixed home path.

```bash
python -m pip install -r requirements.txt
python core/scripts/lint.py /path/to/vault/vault.toml /path/to/vault/projects
python core/scripts/lint.py /path/to/vault/brain.toml /path/to/vault/projects [--machines /path/to/machines.toml] [--wisdom /path/to/vault/wisdom]
```

Both positional arguments are explicit (`config` may be `vault.toml`, `brain.toml`, or a vault directory). When `--wisdom` is omitted and a non-link sibling `<projects.parent>/wisdom` directory exists, `lint.py` auto-discovers it so symmetric `projects <-> wisdom` links resolve without false escaping errors. Identity, other vault areas and repository contents are not scanned. The command inspects YAML frontmatter and local links, and asks Git for each mapped working-tree root. It never changes notes, config, source files, verification dates or the Git index.

The config-relative project root and per-repo relative/absolute paths have the same meaning as in the configuration checker. Separate repository locations and Git worktrees are supported. The mapped path must be the working-tree root; a directory inside a larger Git repository is rejected. Missing, inaccessible or non-Git paths are findings, not silently replaced by another repository. Only repositories referenced by notes are checked, once per id per invocation. No cross-run cache is used. Symlinked note files are reported rather than read; linked directories are not traversed.

Output is local JSON with `resolved` note/repo/path records and `findings` with reasons, plus optional non-empty `unmapped` (repositories declared in `brain.toml` without a local mapping), `expired_review_at` (active notes with `review_at <= today` UTC), and `superseded_active` (active notes superseded by another current note). Broken local `supersedes` targets and `supersedes` cycles (`A -> B -> A`) are reported in `findings`, along with invalid `type`, `validity`, `rejected_reason`, `rejected_at`, `review_at`, `aliases`, `tags`, or multi-repo `sources` metadata. Exit status: `0` zero `findings`, `1` note/mapping/link/lifecycle findings, `2` configuration or directory failure. An empty project directory without wisdom notes yields `{"findings": [], "resolved": []}`: it does not demonstrate an import. Local output can contain private repository paths; it is not automatically uploaded or committed.

For project cards (`type: project`) it also checks the [task authority](project-notes.md#task-authority): `task_source` form and target, and that the card holds no task checklist. These findings are reported next to a still-resolved mapping. Other note types are not checked for it.

A resolved mapping is **not a freshness result**. This tool does not validate the full note schema, commits, source paths or claims. [Link checks](link-checks.md) add broken local navigation findings to this lint; the standalone checker can inspect a broader root. The separate [source checker](source-checks.md) compares declared scope and baselines, and the [pending-review report](pending-review.md) lists notes that need inspection. The fictional example repository is intentionally not initialized as a separate Git repository, so linting its notes reports an invalid root until used with a real mapped repository; it is not a verified sample. The [runnable example](../examples/README.md) creates a separate sandbox Git repository and validates that generated copy.

PyYAML parses YAML using its safe loader; no object construction or agent/model calls are performed. Tests create isolated temporary Git repositories, including an external path and a linked worktree, rather than reading a user's real projects.
