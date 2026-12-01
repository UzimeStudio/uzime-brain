# Safe installation

The safe-install engine writes Brain-provided content into a user's own files, such as a global agent instruction file or a skill discovery folder, without surprising them. It decides nothing about *what* to install: which [code rules](code-rules.md), skills and agents are offered is [Setup](setup.md)'s job. This tool only makes any such write previewed, opt-in, backed up and reversible.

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

[[item]]
id = "claude-attribution"
kind = "json"              # named keys inside a JSON settings file
target = "~/.claude/settings.json"

[item.set]
"attribution.commit" = ""  # dotted keys; values are strings, booleans or integers
"attribution.pr" = ""
```

`target` is an absolute path or starts with `~`. For both `kind = "block"` and `kind = "link"`, `source` expands `~` and resolves relative paths from the spec file's directory (absolute paths are accepted for either kind); a `block` source must be an existing UTF-8 file of at most 64 KB without managed-block markers, a `link` source must exist as a file or folder, and a `json` item omits `source` in favor of `[item.set]`. Keep the state folder in the ignored vault, for example `vault/.local/install`: it holds copies of the user's files and must not be committed or published. The tool refuses a state folder inside the product's `core`, `examples` or `tests` folders.

## What happens

**Preview.** `plan` writes nothing, not even the state folder. For each item it reports one action and a `plan_hash` over the whole plan, which includes the current hash of every file it would modify:

| Action | Meaning |
|---|---|
| `create_file` | The target does not exist and will be created with only the managed block |
| `append_block` | The file exists; the block is added at the end and everything else stays byte for byte |
| `replace_block` | Brain's earlier block is replaced with new content; nothing outside it changes |
| `create_link` | The link does not exist and its folder does. If the item sets `create_folder = true`, only the folder is missing and its parent exists (a fresh `~/.claude/agents`), the plan says `create_folder`; the folder is created with the link and removed again on rollback if it is empty |
| `replace_link` | The target is a link to the same skill or agent in another Brain checkout verified by its local Git origin; the plan shows where it points now, and the link is pointed at this checkout |
| `set_json` | Named keys in a JSON file are added or changed; the plan lists each key with its old and new value |
| `unchanged` | Already installed exactly as specified |
| `refuse` | With a reason. The whole plan is blocked |

**Several items on one target.** Items are planned in the order of the spec, each against the file as the earlier items will have left it. Three blocks aimed at a file that does not exist yet therefore show `create_file` once and `append_block` for the other two, and all three end up in the file. A link target already planned by an earlier item is `unchanged` if the source is the same and refused if it differs. A `create_file` step also checks at apply time that the target still does not exist and refuses, with the run rolled back, rather than replace a file that appeared after the preview.

**Links from another checkout.** Brain checks that the existing link resolves to the matching skill or agent path and that the old checkout's local Git origin identifies `UzimeStudio/uzime-brain`. The plan shows the current target, and rollback restores it. A missing checkout, an unrecognized origin or an unrelated target blocks the plan. For a dangling link, inspect it and remove it yourself if you want Setup to create a fresh link.

**Apply.** `apply` needs the hash from the preview. If a file changed after the preview, or the plan was never previewed, it refuses and nothing is written. One refused item blocks every item. Each modified file is first copied to `STATE/backups/<run>/<id>.bak`; writes go through a temporary file and an atomic replace. If anything fails midway, items already done in the run are undone and the command fails. Running apply again on an installed spec does nothing.

**Managed blocks** are bracketed by `<!-- BEGIN uzime-brain:<id> sha256=... -->` and `<!-- END uzime-brain:<id> -->`. The hash covers the block's content, so a hand edit is detectable. An edited block is never overwritten or removed: the plan refuses and the user decides. CRLF files keep their line endings; a file that mixes endings, is not UTF-8 or is a symbolic link is refused.

**Rollback** undoes the latest run (or `--run`) in reverse order and removes or restores only the managed block: text the user added to the file afterwards stays. A file that this run created is deleted only if nothing else remains in it. A link is removed only if it still points where it was installed. Anything changed since the install is reported as a failure and left alone; the full-file backup remains for manual recovery. `status` shows each recorded item and whether it is still present and unmodified.

**JSON settings** (`kind = "json"`) change only the keys you name, in a file that must be strict JSON (comments, trailing commas, duplicate keys and non-object roots are refused, because they cannot be edited without guessing). The file is rewritten with its own indentation and key order; every other key is kept. A key you already set to a different value is replaced only if the spec says so, and the plan shows the old and new value first. Rollback restores each key's previous value, or removes the key and any object the install created, and leaves keys you changed since; a key whose installed value was changed is reported and left alone.

## Claude Code attribution

Claude Code adds a co-author trailer to commits and an attribution line to pull request text by default. The `attribution` setting changes or hides them: an empty string hides the trailer (`attribution.commit`) or the line (`attribution.pr`) ([settings reference](https://code.claude.com/docs/en/settings-reference.md)). The item above hides both. It is **off by default**: Brain changes this only when you ask, and the choice is yours or your project's, not a quality rule. Some communities expect AI use to be disclosed, so check the policy of anything you contribute to. Brain never adds a `Signed-off-by` line for you. Codex has no documented equivalent in its official configuration reference, so nothing is offered for it.

## What it does not do

- It does not choose what to install, install skills on its own, or ask the user anything. Those are [Setup](setup.md)'s separate, consented steps. Which optional code rules exist is defined in [shared code rules](code-rules.md).
- It never replaces an existing file, folder or link that it did not create, never writes through a symbolic link, and never creates missing parent folders (a missing `~/.claude` means the agent is not set up).
- It does not prove an agent follows an installed rule, and the plan hash binds *what will be written*, not the user's intent.
- Updating Brain does not change installed copies by itself. After an update, preview the spec again: a changed source shows as `replace_block`.
- Symbolic links need the privilege to create them on Windows: Developer Mode (Settings > System > For developers) or an administrator terminal. Where that is missing, a link to a folder (every skill) is made as a directory junction instead, which needs no privilege; the run records `link_type` as `junction`, and preview, status and rollback treat it like a link. A link to a file (the `brain-reviewer` agent) cannot be a junction: the apply refuses with that instruction and rolls back everything it did. Replacing a link that points to another Brain checkout always needs a symbolic link.

Exit status: `0` success (preview with no refusals, apply, rollback), `1` refused or partly rolled back, `2` usage or file error.

## File writes and recovery

Updates use unique temporary files in the target directory and preserve existing file permissions;
pre-existing `.tmp` and `.uzime-tmp` paths are left alone. The ledger is checked before targets are
changed. A failure saving the final ledger triggers rollback; an incomplete rollback is reported
explicitly. A partial manual rollback records completed items so resolving a conflict and retrying
continues with the remaining items. Keep the state directory and backups until recovery is complete.
This does not provide locking between simultaneous installer processes; run installs and rollbacks
one at a time.
