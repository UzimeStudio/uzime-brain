# Updating Brain

Brain is product files you clone, plus your own data next to them. An update changes only the product files. This guide covers the three things that can be out of date: the product checkout, copies Brain installed into your own files, and your notes.

## Where things live

| What | Where | An update changes it? |
|---|---|---|
| Product: tools, skills, templates, docs | `core/`, `examples/`, `tests/`, root files in your clone | Yes |
| Your configuration, identity, project notes | `vault/` (ignored by Git) | Never |
| Copies installed into your agent's files or folders | Targets named in your install spec, for example a block in `~/.claude/CLAUDE.md` | Only when you re-run the install, with a preview |
| Backups and install records | The state folder you chose, normally `vault/.local/install` | Only by the install tool |

Keep your own changes in `vault/`. Do not edit files under `core/`: they are replaced by updates, and a local edit there is the usual reason an update stops.

## 1. Update the product checkout

Check that your working tree is clean, then fast-forward.

```bash
git status --short
git pull --ff-only
# with the checkout's virtual environment active (see the README)
python -m pip install -r requirements.txt
python -m unittest discover -s tests
```

`git pull` alone is not the whole update: reinstall the pinned requirements, because a release can change them, and run the tests to confirm that this checkout works on your machine (`python tests/run_parallel.py` runs the same suite in parallel and finishes faster on Windows). Read [CHANGELOG.md](../CHANGELOG.md) for what changed before you pull.

If `git status` shows changes under `core/`, `examples/` or `tests/`, you edited product files. Move the change you want to keep into `vault/`, then restore the product file with `git restore <path>`; or set the edit aside with `git stash` and decide later. Do not force the pull.

Nothing under `vault/` is touched by Git operations here, because it is ignored. Back up `vault/` the way you back up any personal data; Brain keeps no copy of it.

## 2. Refresh installed copies

You only have installed copies if you ran [Setup](setup.md) or the [install tool](install.md) for a spec. Updating the checkout does not change them. To bring them up to date:

```bash
python core/scripts/install.py plan /path/to/your-install.toml
```

The preview shows, per item, what would happen: `replace_block` when the source in the new checkout differs from what you installed, `unchanged` when nothing changed, `refuse` with a reason when something blocks it. A managed block you edited by hand is refused, never overwritten: copy your edit somewhere, roll the old block back or resolve the difference yourself, then plan again. When the preview is what you want:

```bash
python core/scripts/install.py apply /path/to/your-install.toml --state /path/to/state --plan-hash HASH_FROM_THE_PREVIEW
```

The hash ties the apply to the preview; if a file changed in between, the apply refuses and you preview again. Every file it modifies is first copied under the state folder.

A release can also add skills or agents. A skill-link or agent-link spec lists only the items that existed when it was written, so after an update its preview shows every existing link as `unchanged` and says nothing about new ones; the [changelog](../CHANGELOG.md) does. Write a fresh spec for the same folders under a new name and preview it. Existing links show as `unchanged`, new skills as `create_link`; apply it the same way.

```bash
python core/scripts/setup.py skills --folder claude=~/.claude/skills --folder codex=~/.agents/skills --output /path/to/new-skills.toml
python core/scripts/install.py plan /path/to/new-skills.toml
```

For Claude Code agent links (under `core/agents/`), refresh with `setup.py agents` — existing links show as `unchanged` and new agents as `create_link`:

```bash
python core/scripts/setup.py agents --folder claude=~/.claude/agents --output /path/to/new-agents.toml
python core/scripts/install.py plan /path/to/new-agents.toml
```

Name only the folders you linked before (Setup's specs show them as `target` lines). The tool never overwrites an existing spec.

## 3. Roll back

```bash
python core/scripts/install.py status --state /path/to/state
python core/scripts/install.py rollback --state /path/to/state
```

Rollback undoes the latest run and restores or removes only the block Brain wrote. Text you added to the file afterwards stays. An item changed since the install is reported and left alone, and the full-file backup remains under `state/backups/<run>/` for manual recovery. To go back to an older product version, check out that tag or commit in the clone and re-run the preview in step 2.

## 4. Your notes after an update

A new Brain version does not rewrite your notes. If the contract for notes changes, the changelog says so and what to do. Source changes in your own projects are handled as before: generate the [pending-review list](pending-review.md), review the notes it names and update them with the [update skill](skills/update-project-note/SKILL.md).

## What is not covered

- Brain has no self-updater and does not check for new versions; you pull.
- Migrating notes between incompatible contract versions: none has been needed yet. When one is, it will be described in the changelog and previewed before any note changes.
- Restoring a lost `vault/`: Brain cannot, because it stores no copy.
