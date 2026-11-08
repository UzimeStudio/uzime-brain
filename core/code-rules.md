# Shared code rules

Brain can offer a few short working rules for your coding agent. Which rules exist and which are pre-selected follows [decision 0015](https://github.com/UzimeStudio/roadmap/blob/main/docs/decisions/0015-shared-code-rules.md), which rests on a [review of the evidence](https://github.com/UzimeStudio/roadmap/blob/main/docs/research/code-rules.md). Nothing is installed unless you choose it.

```bash
python core/scripts/rules.py list
python core/scripts/rules.py spec --defaults --target claude=~/.claude/CLAUDE.md --output /path/to/new-install.toml
python core/scripts/install.py plan /path/to/new-install.toml
```

## The rules

| Id | Pre-selected | What it asks of the agent |
|---|---|---|
| `working-principles` | Yes | State assumptions, write the least code, change only what the task needs, define the check first |
| `no-code-comments` | No | Write no code comments. A project choice: correct, informative comments are not harmful, this is for people who prefer none |
| `conventional-commits` | No | Conventional Commits 1.0.0 messages. Useful when release tooling reads the format |

The fragments are plain Markdown in `core/rules/`, each short on purpose: long instruction files add cost and did not significantly change task success in the one rigorous study found. The benefit of `working-principles` is unmeasured; the only measurement is small and not independent. Attribution of AI work in commits is **not** a rule here; it is a separate setting you choose (see [install](install.md)).

## How a choice becomes a change

1. `rules.py spec` writes an install spec for the rules you name (`--rule ID`, repeatable) or for the pre-selected ones (`--defaults`), for each agent file you name as `--target label=path`. It refuses to overwrite an existing spec, an unknown rule or a relative path, and it installs nothing.
2. `install.py plan` previews every change; `install.py apply` writes only the previewed plan, backs up each file it modifies and can be rolled back. See [safe installation](install.md).

To remove a rule later, roll back the run, or delete its managed block between the `BEGIN` and `END` comments.
