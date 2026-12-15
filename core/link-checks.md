# Link checks and CI

Deterministic, read-only link checks validate local Markdown and Obsidian navigation. No model calls or remote URL requests are made.

```bash
python -m pip install -r requirements.txt -e .
python core/scripts/links.py .
python core/scripts/lint.py /path/to/vault/vault.toml /path/to/vault/projects
python core/scripts/lint.py /path/to/vault/brain.toml /path/to/vault/projects [--machines ~/.config/uzime-brain/machines.toml]
```

The first check examines Markdown under the explicit root, including product documentation, templates and fictional examples. The project lint also includes link findings within its explicit project-note root (plus sibling `wisdom/` or `--wisdom PATH`, permitting symmetric `projects <-> wisdom` links), alongside repository mapping and v2 lifecycle metadata findings. A resolved mapping is not a claim that the note has no broken links. Links outside the inspected project/wisdom roots are rejected; select the vault root with the standalone `links.py` checker when notes link across other vault areas (such as `Vault Map.md`, `areas/`, or `inbox/`).

## Supported targets

- CommonMark inline/reference links and images, including encoded spaces and angle-bracket destinations.
- Obsidian wikilinks/embeds, aliases and paths, with `.md` inference for notes. Short names must resolve uniquely; use a qualified path when ambiguous.
- Relative Markdown targets resolve from their note directory. Leading `/` means the selected root; it never grants access to the machine root. Qualified wikilinks try the root and note directory and reject ambiguous results.

Code fences, indented/inline code and YAML frontmatter are not navigation links. Existing files/directories are checked; fragments and Obsidian block ids are not validated. Remote/custom-scheme destinations are not fetched or checked for availability. Machine-absolute Windows paths, file URIs and targets resolving outside the selected root are findings. Raw HTML attributes and undefined CommonMark reference syntax are outside this check's scope.

Hidden directories, node_modules, Python bytecode directories and symlink directories are excluded from traversal. Symlinked Markdown notes are findings instead of being read. A linked file resolving outside the root is rejected. The command never repairs, removes, rewrites or publishes files.

JSON findings identify the note, target and block-start line when available, plus a reason. Exit `0`: no findings; `1`: findings; `2`: the root cannot be inspected. Empty roots produce zero checked notes, not evidence of a valid imported project. Project lint retains its existing mapping findings/exit conventions. Schema completeness and source freshness remain separate checks.

## CI evidence

The Linux job (every pull request, push to `main` and `v*` release tag) and the Windows and macOS jobs (after Linux passes, on a non-doc push to `main`, a `v*` release tag, a weekly schedule or a manual run) install the pinned parser dependencies and run `links.py .` as a normal failing CI step. A newly broken supported local link makes that command return `1` and the job fail; it is not swallowed as an expected failure. Unit tests separately demonstrate failing and repaired fixtures, Markdown/reference/image and Obsidian navigation, ambiguity, scope escape, ignored code and read-only behavior. Real private vault data is not used in CI.
