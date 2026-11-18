# Measurement fixture

A fictional project, **Shelf**, and the deterministic half (Part A) of the measurement design in [roadmap `docs/measurement/task-set.md`](https://github.com/UzimeStudio/roadmap/blob/main/docs/measurement/task-set.md). Nothing here calls a model, a network service or a paid API. The model half (Part B) needs a separate written approval and is not part of this directory.

## What is here

| Path | Purpose |
|---|---|
| `repo/` | Baseline sources of Shelf, a small in-memory lending service: eight Python files (`settings.py` and seven modules in `shelf/`) and a README |
| `vault/projects/shelf/` | Project card, three compiled notes, one written note |
| `vault.toml` | Maps the repository id `shelf` for the sandbox |
| `cases.json` | The fifteen Part A cases with their labels, written before any run |
| `fixture.py` | Builds an isolated sandbox and applies one case's scripted change |
| `detect.py` | Runs the source checker over every case and compares it with the labels |
| `pilot/` | [Setup trial guide](pilot/README.md) and observation form for watching a first-time user, without a model run |
| `platform-check.md` | [Manual platform check](platform-check.md) for Windows or macOS while CI cannot run them: test suite, tools and skill links in a fake home, one report |

The fixture has two flows that cross files: **checkout** (`cli` → `loans` → `members`, `catalog`, `models`) and **return and fee** (`cli` → `returns` → `loans`, `fees`, `catalog`). The lending rules (loan length, loan limit, fee rate and cap) live in `settings.py`, which **no note lists** as a source. That is the hidden dependency the design calls for: a rule can change while every note still reports no tracked source change.

The three compiled notes have different scopes on purpose. The overview covers `README.md` and the whole `shelf/` folder; the checkout and return notes list files. One change can therefore affect one note and leave another alone.

## Build a sandbox

```bash
python measurement/fixture.py /absolute/path/to/new-shelf-sandbox
python measurement/fixture.py /absolute/path/to/another-sandbox --case D11
```

The destination must be new and outside the product checkout. The command copies the baseline with LF line endings, commits it in an independent Git repository with a fixture-only identity (no signing, hooks or global settings), runs the scripted scenario (`python -m shelf.cli`) and checks its three output lines, then records the real baseline commit and the UTC date in the three compiled notes. With `--case` it then applies that case's change on top. Part B can build every case state from the same command.

## Run Part A

```bash
python measurement/detect.py
python measurement/detect.py --case D03 --case D11
```

Each case gets its own sandbox in a temporary folder that is removed afterwards. The JSON has one row per case and note: expected and actual state, the checker's reasons, affected paths and the true-impact label. The summary gives raw counts: rows, agreements, disagreements, false alarms (flag without impact), misses (clean with impact) and `cannot_verify`. Exit status `0` means every actual state matched its label; `1` means at least one did not, or the run failed.

| Case group | Cases | What it shows |
|---|---|---|
| Outside scope | D01 | A change nobody depends on stays quiet |
| In scope, no behavior change | D02, D03, D08 | Documentation, formatting and a reverted commit still prompt review (false alarms by design) |
| In scope, behavior change | D04 to D07, D09, D10 | Committed, unstaged, staged, untracked, moved and deleted sources are all caught |
| Hidden dependency | D11, D12 | A rule changed in `settings.py` is not caught (misses by design) |
| Cannot verify | D13 to D15 | Missing baseline, missing repository, baseline not an ancestor of HEAD |

Part A confirms what the checker is designed to do and where it is designed to be blind. The counts describe this one fixture; they say nothing about real projects and carry no benefit claim.

## Changing the fixture

Labels belong to the cases, not to the code that produces them: edit `cases.json` first, then the change. A new source file in `repo/` must be added to the note scopes it belongs to, and a different baseline changes what every later run is compared against. `tests/test_measurement.py` fails if the fixture drifts from its labels, so a change to either side is visible in review.
