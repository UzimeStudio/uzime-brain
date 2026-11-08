# Safe installation

P3-4 is the engine that writes Brain-provided content into a user's own files, such as a global agent instruction file or a skill discovery folder, without surprising them. It decides nothing about *what* to install: which rules and skills are offered is Setup's job (P3-1 to P3-3, [decision 0015](https://github.com/UzimeStudio/roadmap/blob/main/docs/decisions/0015-shared-code-rules.md)). This tool only makes any such write previewed, opt-in, backed up and reversible ([0009](https://github.com/UzimeStudio/roadmap/blob/main/docs/decisions/0009-first-release.md)).

```bash
python core/scripts/install.py plan SPEC.toml
python core/scripts/install.py apply SPEC.toml --state STATE_DIR --plan-hash HASH
python core/scripts/install.py status --state STATE_DIR
python core/scripts/install.py rollback --state STATE_DIR [--run RUN_ID]
```

## The spec

A TOML file the user (or Setup, with consent) writes. There are no default targets: nothing is touched that is not listed.

```toml
schema_version = 1

[[item]]
id = "code-rules"          # lowercase letters, digits, hyphens
kind = "block"             # a managed block inside a text file
target = "~/.claude/CLAUDE.md"
source = "rules/code-rules.md"   # relative to this spec; at most 64 KB

[[item]]
id = "update-project-note"
kind = "link"              # a symbolic link, for skill discovery
target = "~/.claude/skills/update-project-note"
source = "/path/to/uzime-brain/core/skills/update-project-note"
```

`target` is an absolute path or starts with `~`. Keep the state folder in the ignored vault, for example `vault/.local/install`: it holds copies of the user's files and must not be committed or published. The tool refuses a state folder inside the product's `core`, `examples` or `tests` folders.

## What happens

**Preview.** `plan` writes nothing, not even the state folder. For each item it reports one action and a `plan_hash` over the whole plan, which includes the current hash of every file it would modify:

| Action | Meaning |
|---|---|
| `create_file` | The target does not exist and will be created with only the managed block |
| `append_block` | The file exists; the block is added at the end and everything else stays byte for byte |
| `replace_block` | Brain's earlier block is replaced with new content; nothing outside it changes |
| `create_link` | The link does not exist and its folder does |
| `unchanged` | Already installed exactly as specified |
| `refuse` | With a reason. The whole plan is blocked |

**Apply.** `apply` needs the hash from the preview. If a file changed after the preview, or the plan was never previewed, it refuses and nothing is written. One refused item blocks every item. Each modified file is first copied to `STATE/backups/<run>/<id>.bak`; writes go through a temporary file and an atomic replace. If anything fails midway, items already done in the run are undone and the command fails. Running apply again on an installed spec does nothing.

**Managed blocks** are bracketed by `<!-- BEGIN uzime-brain:<id> sha256=... -->` and `<!-- END uzime-brain:<id> -->`. The hash covers the block's content, so a hand edit is detectable. An edited block is never overwritten or removed: the plan refuses and the user decides. CRLF files keep their line endings; a file that mixes endings, is not UTF-8 or is a symbolic link is refused.

**Rollback** undoes the latest run (or `--run`) in reverse order and removes or restores only the managed block: text the user added to the file afterwards stays. A file that this run created is deleted only if nothing else remains in it. A link is removed only if it still points where it was installed. Anything changed since the install is reported as a failure and left alone; the full-file backup remains for manual recovery. `status` shows each recorded item and whether it is still present and unmodified.

## What it does not do

- It does not choose or ship rule content, install skills on its own, edit JSON settings such as the Claude Code `attribution` setting, or ask the user anything. Those are Setup's separate, consented steps.
- It never replaces an existing file, folder or link that it did not create, never writes through a symbolic link, and never creates missing parent folders (a missing `~/.claude` means the agent is not set up).
- It does not prove an agent follows an installed rule, and the plan hash binds *what will be written*, not the user's intent.
- Updating Brain does not change installed copies by itself. After an update, preview the spec again: a changed source shows as `replace_block`.
- Symbolic links need the privilege to create them on Windows; where that is missing the link item fails cleanly and is rolled back.

Exit status: `0` success (preview with no refusals, apply, rollback), `1` refused or partly rolled back, `2` usage or file error.
