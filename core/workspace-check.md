# Workspace check

`workspace.py` reads a project set up by [Project Start](skills/project-start/SKILL.md) and reports what
breaks its rules. It writes nothing, makes no network or model call, and needs only Python.

```bash
python core/scripts/workspace.py /path/to/project
```

It checks:

- **Files:** every file and folder Project Start writes exists (the report is written later and is not required).
- **Placeholders:** no template placeholder such as `PROJECT_NAME` or `VERIFY_COMMAND` is left in `AGENTS.md`, `CLAUDE.md`, `docs/` or `specs/`.
- **AGENTS.md:** a `Mode:` line with `lite` or `strict`, a `Language: chat=… · docs=…` line and a `Verification command:` line.
- **docs/domain.md:** `BR-n`, `INV-n` and `SA-n` ids run 1, 2, 3 … without gaps or repeats; Sensitive areas lists `SA-n` lines or is exactly `- none`.
- **Specs** in `specs/active/` and `specs/done/`: named `NNNN-short-name.md` with numbers used once; `Status`, `Mode`, `Self-check` and `Sensitive area` take only the values in `docs/process.md` (Fields); a spec past Draft has `Self-check: done`; a spec is `Shipped` exactly when it is in `specs/done/`.
- **Gates:** a spec that is `In progress` or `Shipped` references a regular Markdown file directly in the project’s `specs/plans/` with `Status: Approved`; an approved plan names who approved it and when; a plan awaiting approval keeps `Approved by / on: —`; a shipped spec's plan has a verdict for every finding and a fixing commit for every real one. Replace any `investigate` verdict with the final decision before shipping.
- **Triage tables:** each row has a known severity and an empty or known verdict.
- **Decision records:** named `NNNN-short-name.md`, with a known `Status`, a row in `docs/decisions/README.md`, and a `Superseded by NNNN` that points to a record that exists.

It does not judge content: a clear business rule, a testable criterion or a good plan is the person's
and the reviewer's call. Links between the files are checked by the Project Start skill, not here.

Exit `0`: no findings; `1`: findings, listed as JSON with the file and the reason; `2`: the folder cannot
be read.
