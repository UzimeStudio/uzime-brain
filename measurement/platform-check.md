# Platform check

A manual local or pre-release host check of Brain on one machine, complementing automated CI (`.github/workflows/checks.yml` runs Linux, macOS, and Windows on Python 3.12 and 3.14 for `main`, version tags, scheduled runs, and `workflow_dispatch`, while skipping Windows and macOS on pull requests). An agent or a person follows it from top to bottom and returns one report. It makes no model call, needs no network after the clone, and works only inside one new folder:

- Never touch the real agent folders (`~/.claude`, `~/.codex`, `~/.agents`, `~/.cursor`, `~/.config/opencode`, `~/.pi`) or any existing Brain checkout. Every link is made into a fake home inside the work folder.
- Change nothing in the clone, and create no commit, branch, pull request or issue.
- If a step fails, record the full error and continue with the next step. Fixes are made later, elsewhere.

The commands below are for Windows PowerShell. On macOS or Linux use `python3`, `.venv/bin/python` and `/` paths; the steps are the same.

## 0. Record the machine

```powershell
[System.Environment]::OSVersion.VersionString
python --version
git --version
git config --get core.autocrlf
(Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock' -ErrorAction SilentlyContinue).AllowDevelopmentWithoutDevLicense
```

The last line reads whether Developer Mode is on (`1`), which decides whether a normal user may create symbolic links. Python must be 3.12 or newer; if `python` is missing, try `py -3`.

## 1. Clone into a new folder

```powershell
$T = Join-Path $env:TEMP ("brain-platform-check-" + (Get-Date -Format yyyyMMdd-HHmmss))
git clone https://github.com/UzimeStudio/uzime-brain.git "$T\brain"
cd "$T\brain"
git log --oneline -1
```

If the clone asks you to sign in, sign in. Record the commit.

## 2. Environment and the test suite

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -e .
.\.venv\Scripts\python.exe -m unittest discover -s tests -v *> "$T\tests.txt"
Get-Content "$T\tests.txt" -Tail 5
Select-String -Path "$T\tests.txt" -Pattern "^(OK|FAILED)"
```

Record the number of tests run, failures, errors and skips; the last line gives them, for example `OK (skipped=26)`. On Windows every skip should be a symbolic-link test. For each failure or error, keep the test name and its traceback.

## 3. Tools on a fictional project

```powershell
.\.venv\Scripts\python.exe core\scripts\links.py .
.\.venv\Scripts\python.exe core\scripts\demo.py "$T\demo"
.\.venv\Scripts\python.exe core\scripts\setup.py detect
.\.venv\Scripts\python.exe measurement\detect.py
```

Record each exit code. From `detect` record only `languages`, `time_zone` and the `checks` block (`python_ok`, `requirements_importable`); do not paste the rest, it names folders and people on the machine. From `measurement\detect.py` record the `summary` object; on Linux it is `agree 45, disagree 0, false_alarms 13, misses 2, cannot_verify 9, rows 45`.

## 4. Skill and agent links in a fake home

Automated tests in `tests/test_install_windows_links.py` cover Windows NTFS directory junctions and managed file-copy fallbacks; this manual step checks the full PowerShell CLI flow in a disposable fake home and records the live `SymbolicLink` vs `Junction` behavior on the target machine.

```powershell
$H = "$T\home"
New-Item -ItemType Directory -Force "$H\.claude\skills", "$H\.agents\skills", "$H\.claude\agents" | Out-Null
.\.venv\Scripts\python.exe core\scripts\setup.py skills --folder "claude=$H\.claude\skills" --folder "codex=$H\.agents\skills" --output "$T\skills.toml"
.\.venv\Scripts\python.exe core\scripts\setup.py agents --folder "claude=$H\.claude\agents" --output "$T\agents.toml"
.\.venv\Scripts\python.exe core\scripts\install.py plan "$T\skills.toml"
```

Copy the `plan_hash` from the preview and apply it, then look at what was made:

```powershell
.\.venv\Scripts\python.exe core\scripts\install.py apply "$T\skills.toml" --state "$T\state" --plan-hash <plan_hash>
Get-ChildItem "$H\.claude\skills" | Select-Object Name, LinkType, Target
Get-Content "$H\.claude\skills\setup\SKILL.md" -TotalCount 3
.\.venv\Scripts\python.exe core\scripts\install.py status --state "$T\state"
.\.venv\Scripts\python.exe core\scripts\install.py plan "$T\skills.toml"
```

Expected: every item `create_link` before, links pointing into `$T\brain\core\skills`, the skill file readable through the link, `present_and_unmodified` true for every item, and the second preview all `unchanged`. `LinkType` is `SymbolicLink` with Developer Mode or an administrator terminal, and `Junction` without them; the run's `link_type` in `$T\state\ledger.json` says the same. If the apply fails, record the exact message, confirm with `Get-ChildItem` that nothing was left behind, and continue.

Repeat the plan and apply for `"$T\agents.toml"`. This link is a file: without Developer Mode or an administrator terminal, direct `install.py` file linking is expected to refuse with an instruction naming them and to leave nothing behind (whereas the 5-client `setup.py bootstrap` flow across Claude Code, Codex, Cursor, OpenCode, and Pi automatically falls back to managed `kind = "copy"` for single-file reviewer agents, or copies both skills and agents when `--copy` is passed). Then roll back what was applied and check that the fake folders are empty again (a rollback with nothing left to undo may say so):

```powershell
.\.venv\Scripts\python.exe core\scripts\install.py rollback --state "$T\state"
.\.venv\Scripts\python.exe core\scripts\install.py rollback --state "$T\state"
Get-ChildItem "$H\.claude\skills", "$H\.agents\skills", "$H\.claude\agents"
```

## 5. Clean state

```powershell
cd "$T\brain"
git status --short
```

Expected: no output. Then report, and delete `$T` only if the person agrees.

## Report

One block, in the language the person uses:

```text
Machine: <OS version> · Python <x.y.z> · Git <x.y> · core.autocrlf <value> · Developer Mode <0/1/unknown>
Commit: <short hash>
Tests: ran <n> · failures <n> · errors <n> · skipped <n>
  <for each failure or error: test name, then the traceback's last 15 lines>
links.py: exit <n> · demo.py: exit <n> · setup.py detect: exit <n>, languages <value>, time_zone <value>, checks <values> · detect.py: <summary>
Skill links: plan <counts> · apply exit <n> · LinkType <values> · link_type in ledger <values> · read through link <yes/no> · status <present/total> · replan <counts>
Agent link: <same>
Rollback: <exit codes> · fake folders empty <yes/no>
Clone clean: <yes/no>
Anything else seen: <free text>
```
