# Safe installation

The safe-install engine writes Brain-provided content into a user's own files, such as a global agent instruction file, an MCP configuration file, or a skill discovery folder, without surprising them. It decides nothing about *what* to install: which [code rules](code-rules.md), skills, agents, and MCP entries are offered is [Setup](setup.md)'s job. This tool only makes any such write previewed, opt-in, backed up and reversible.

```bash
python core/scripts/install.py plan SPEC.toml [--state STATE_DIR]
python core/scripts/install.py apply SPEC.toml --state STATE_DIR --plan-hash HASH
python core/scripts/install.py status --state STATE_DIR [--check-drift] [--fail-on-drift]
python core/scripts/install.py rollback --state STATE_DIR [--run RUN_ID]
```

## The spec

A TOML file (`schema_version = 1` or `2`) the user (or Setup, with consent) writes. There are no default targets: nothing is touched that is not listed.

```toml
schema_version = 2

[[item]]
id = "code-rules"          # lowercase letters, digits, hyphens
kind = "block"             # a managed block inside a text or TOML file
target = "~/.claude/CLAUDE.md"
source = "rules/code-rules.md"   # relative to this spec; at most 64 KB
marker_style = "html"      # optional: "html" or "hash" (auto-picks "hash" for .toml/.yaml/.ini/.sh)

[[item]]
id = "update-project-note"
kind = "link"              # a symbolic link (or Windows NTFS junction for folders)
target = "~/.claude/skills/update-project-note"
source = "/path/to/uzime-brain/core/skills/update-project-note"

[[item]]
id = "agent-brain-reviewer-claude"
kind = "copy"              # schema_version = 2: managed file or directory copy with SHA-256 tracking
target = "~/.claude/agents/brain-reviewer.md"
source = "/path/to/uzime-brain/core/agents/brain-reviewer.md"
create_folder = true

[[item]]
id = "claude-attribution"
kind = "json"              # named keys inside a JSON settings or MCP file
target = "~/.claude/settings.json"

[item.set]
"attribution.commit" = ""  # v1: string/bool/int; v2 also allows list[str] and nested JSON objects
"attribution.pr" = ""
```

`target` is an absolute path or starts with `~`. For `kind = "block"`, `kind = "link"`, and `kind = "copy"` (`schema_version = 2`), `source` expands `~` and resolves relative paths from the spec file's directory (absolute paths are accepted); a `block` source must be an existing UTF-8 file of at most 64 KB without managed-block markers, a `link` source must exist as a file or folder, a `copy` source must be a non-link file (<= 64 KB) or directory tree (<= 2 MB total, no symlinks inside), and a `json` item omits `source` in favor of `[item.set]`. In `schema_version = 1`, `create_folder = true` is allowed only on `link`; in `schema_version = 2`, `create_folder = true` is allowed on `link`, `copy`, `block`, and `json` (creating at most one missing leaf parent folder when no ancestor is a symlink or junction). Keep the state folder in the ignored vault, for example `vault/.local/install`: it holds backups of modified files and must not be committed or published. The tool refuses a state folder inside the product's `core`, `examples` or `tests` folders, and refuses any state folder or subdirectory (`backups/`, `sources/`, `ledger.json`) that is a symbolic link or Windows NTFS junction.

## What happens

**Preview.** `plan` writes nothing, not even the state folder. Pass `--state STATE_DIR` when re-planning `copy` items so ownership of previously installed copies can be verified against the ledger. For each item it reports one action and a `plan_hash` over the whole plan, which includes the current hash of every file it would modify:

| Action | Meaning |
|---|---|
| `create_file` | The target does not exist and will be created with only the managed block or JSON object |
| `append_block` | The file exists; the block is added at the end and everything else stays byte for byte |
| `replace_block` | Brain's earlier block is replaced with new content; nothing outside it changes |
| `create_link` | The link does not exist and its folder does (or `create_folder = true` creates one missing folder and removes it on rollback if empty) |
| `replace_link` | The target is a link to the same skill or agent in another Brain checkout verified by its local Git origin; the plan shows where it points now, and the link is pointed at this checkout |
| `create_copy` | The target does not exist and will be copied from `source` with its SHA-256 recorded in the ledger |
| `replace_copy` | The existing copied file or directory matches the ledger's `installed_sha256` (`--state`) and will be backed up and updated to the new `source` |
| `set_json` | Named keys in a JSON file are added or changed; the plan lists each key with its old and new value |
| `unchanged` | Already installed exactly as specified |
| `refuse` | With a reason. The whole plan is blocked |

**Several items on one target.** Items are planned in the order of the spec, each against the file as the earlier items will have left it. Three blocks aimed at a file that does not exist yet therefore show `create_file` once and `append_block` for the other two, and all three end up in the file. A link target already planned by an earlier item is `unchanged` if the source is the same and refused if it differs. A `create_file` step also checks at apply time that the target still does not exist and refuses, with the run rolled back, rather than replace a file that appeared after the preview.

**Links from another checkout.** Brain checks that the existing link resolves to the matching skill or agent path and that the old checkout's local Git origin identifies `UzimeStudio/uzime-brain`. The plan shows the current target, and rollback restores it. A missing checkout, an unrecognized origin or an unrelated target blocks the plan. For a dangling link, inspect it and remove it yourself if you want Setup to create a fresh link.

**Apply.** `apply` needs the hash from the preview. If a file changed after the preview, or the plan was never previewed, it refuses and nothing is written. One refused item blocks every item. Each modified file or replaced copy is first backed up to `STATE/backups/<run>/<id>.bak`; writes go through a temporary file and an atomic replace. If anything fails midway, items already done in the run are undone and the command fails. Running apply again on an installed spec does nothing.

**Managed blocks** use either HTML comments (`<!-- BEGIN uzime-brain:<id> sha256=... -->` / `<!-- END uzime-brain:<id> -->`, default for Markdown) or hash comments (`# BEGIN uzime-brain:<id> sha256=...` / `# END uzime-brain:<id>`, default for `.toml`, `.yaml`, `.yml`, `.ini`, `.cfg`, `.conf`, `.sh`, or explicit `marker_style = "hash"`). The hash covers the block's content, so a hand edit or duplicate/stray marker is detectable and refused. CRLF files keep their line endings; a file that mixes endings, is not UTF-8 or is a symbolic link is refused.

**Rollback and drift checks.** `rollback` undoes the latest run (or `--run`) in reverse order and removes or restores only what Brain installed: text or JSON keys the user added afterwards stay. A file or folder that this run created is deleted only if nothing else remains in it. Anything edited since install is reported as a failure and left alone; the backup remains under `state/backups/<run>/` for manual recovery. `status` shows each recorded item and whether it is still `present_and_unmodified`; passing `--check-drift` exits `0` and reports `"has_drift": true|false` along with per-item drift diagnostics (`target_modified`, `source_changed`, `broken_link`, and `superseded` for earlier runs replaced by a newer active run); passing `--fail-on-drift` (as `status --check-drift --fail-on-drift` or `status --fail-on-drift`, which automatically enables `--check-drift`) exits `1` when drift is detected (`"has_drift": true`) and `0` when `"has_drift": false`.

**JSON settings** (`kind = "json"`) change only the dotted keys you name, in a file that must be strict JSON (comments, trailing commas, duplicate keys and non-object roots are refused). In `schema_version = 1`, values may be strings, booleans or integers; `schema_version = 2` also accepts string arrays (`list[str]`, e.g. MCP `args`) and nested JSON objects (e.g. OpenCode `mcp.servers.uzime-brain`). The file is rewritten with its own indentation and key order; rollback restores each key's previous value or removes keys and empty parent objects created by the run.

## Claude Code attribution

Claude Code adds a co-author trailer to commits and an attribution line to pull request text by default. The `attribution` setting changes or hides them: an empty string hides the trailer (`attribution.commit`) or the line (`attribution.pr`) ([settings reference](https://code.claude.com/docs/en/settings-reference.md)). It is **off by default**: Brain changes this only when you ask. Some communities expect AI use to be disclosed, so check the policy of anything you contribute to. Brain never adds a `Signed-off-by` line for you.

## What it does not do

- It does not choose what to install, install skills on its own, or ask the user anything. Those are [Setup](setup.md)'s separate, consented steps. Which optional code rules exist is defined in [shared code rules](code-rules.md).
- It never replaces an existing file, folder or link that it did not create, never writes through a symbolic link or junction, and creates at most one missing leaf parent folder only when `create_folder = true` is set.
- It does not prove an agent follows an installed rule, and the plan hash binds *what will be written*, not the user's intent.
- Updating Brain does not change installed copies by itself. After an update, run `brain doctor` (read-only Python, vault, MCP, and install-ledger health diagnostics) or `status --state STATE_DIR --check-drift`, then preview a refresh with `brain sync` (`python core/scripts/setup.py sync` on a checkout) or re-plan your spec: changed sources show as `replace_block` or `replace_copy` and apply only with `--apply --plan-hash HASH`.
- Symbolic links need the privilege to create them on Windows: Developer Mode (Settings > System > For developers) or an administrator terminal. Where that is missing, a link to a folder (every skill) is made as a directory junction instead (`link_type = "junction"`). A link to a single file cannot be a junction: `install.py` refuses file links without privilege, while `setup.py bootstrap` automatically falls back to `kind = "copy"` for single-file reviewer agents.

Exit status: `0` success (preview with no refusals, apply, `status` and `status --check-drift` regardless of `"has_drift"`, `status --check-drift --fail-on-drift` when `"has_drift": false`, rollback), `1` refused, partly rolled back, or `status --check-drift --fail-on-drift` when drift is detected (`"has_drift": true`), `2` usage or file error.

## File writes and recovery

Updates use unique temporary files in the target directory and preserve existing file permissions; pre-existing `.tmp` and `.uzime-tmp` paths are left alone. `apply` and `rollback` acquire an exclusive cross-OS file lock (`state/ledger.lock`) so concurrent installer runs serialize rather than corrupting the ledger or backups. The ledger and state subdirectories are verified before targets are changed. A failure saving the final ledger triggers rollback; an incomplete rollback is reported explicitly. A partial manual rollback records completed items so resolving a conflict and retrying continues with the remaining items.
