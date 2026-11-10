import argparse
import json
import re
import sys
from pathlib import Path

REQUIRED = ("AGENTS.md", "CLAUDE.md", "docs/product.md", "docs/domain.md", "docs/architecture.md", "docs/conventions.md",
            "docs/testing.md", "docs/security.md", "docs/git.md", "docs/process.md", "docs/decisions/README.md",
            "specs/README.md", "specs/backlog.md", "specs/active", "specs/done", "specs/plans")
PLACEHOLDER = re.compile(r"\b(PROJECT_NAME|PROJECT_SUMMARY|MODE|CHAT_LANGUAGE|DOCS_LANGUAGE|VERIFY_COMMAND|COMMIT_RULE"
                         r"|TRIVIAL_POLICY|NEXT_COMMAND)\b")
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
AGENTS_LINES = {
    "Mode": re.compile(r"^Mode: (lite|strict)\b", re.MULTILINE),
    "Language": re.compile(r"^Language: chat=\S[^·\n]* · docs=\S", re.MULTILINE),
    "Verification command": re.compile(r"^Verification command: `[^`\n]+`", re.MULTILINE),
}
ID_LINE = re.compile(r"^- (BR|INV|SA)-(\d+) — ", re.MULTILINE)
SPEC_NAME = re.compile(r"(\d{4})-.+\.md")
SPEC_STATUS = ("Draft", "Approved", "In progress", "Shipped")
PLAN_STATUS = ("Awaiting approval", "Approved", "Superseded")
APPROVER = re.compile(r".*\S, \d{4}-\d{2}-\d{2}")
SEVERITY = ("Critical", "High", "Medium", "Low", "Info")
VERDICT = ("real", "noise", "defer", "investigate")
DECISION_STATUS = re.compile(r"Proposed|Accepted|Superseded by (\d{4})")


def read(path):
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")


def field(text, name):
    match = re.search(rf"^{re.escape(name)}: *(.*?) *$", text, re.MULTILINE)
    return match.group(1) if match else None


def section(text, heading):
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    return match.group(1) if match else ""


def markdown_files(root):
    files = [root / "AGENTS.md", root / "CLAUDE.md"]
    for folder in ("docs", "specs"):
        files += sorted((root / folder).rglob("*.md")) if (root / folder).is_dir() else []
    return [path for path in files if path.is_file() and path.resolve().is_relative_to(root)]


def check_placeholders(root, add):
    for path in markdown_files(root):
        for name in sorted(set(PLACEHOLDER.findall(read(path)))):
            add(path, f"placeholder {name} was never replaced")


def check_agents(root, add):
    path = root / "AGENTS.md"
    if path.is_file():
        text = read(path)
        for name, pattern in AGENTS_LINES.items():
            if not pattern.search(text):
                add(path, f"needs a filled `{name}:` line as written by Project Start")


def check_domain(root, add):
    path = root / "docs/domain.md"
    if not path.is_file():
        return set()
    text = COMMENT.sub("", read(path))
    numbers = {}
    for prefix, number in ID_LINE.findall(text):
        numbers.setdefault(prefix, []).append(int(number))
    for prefix, found in numbers.items():
        if found != list(range(1, len(found) + 1)):
            add(path, f"{prefix} ids must run 1, 2, 3 ... without gaps or repeats; found {found}")
    areas = section(text, "Sensitive areas")
    listed = re.findall(r"^- SA-\d+ — ", areas, re.MULTILINE)
    none = re.findall(r"^- none\s*$", areas, re.MULTILINE)
    if bool(listed) == bool(none) or len(none) > 1:
        add(path, "Sensitive areas must list SA-n lines or be exactly `- none`, not both and not empty")
    return {f"SA-{number}" for number in numbers.get("SA", [])}


def triage_rows(text):
    rows = []
    for line in COMMENT.sub("", section(text, "Triage")).splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if line.startswith("|") and cells[0] != "Finding" and not set("".join(cells)) <= set("-: "):
            rows.append(cells)
    return rows


def check_plan(path, add):
    text = read(path)
    status = field(text, "Status")
    approver = field(text, "Approved by / on")
    if status not in PLAN_STATUS:
        add(path, f"plan Status must be one of {', '.join(PLAN_STATUS)}; found {status!r}")
    elif status == "Approved" and not APPROVER.fullmatch(approver or ""):
        add(path, "an Approved plan needs `Approved by / on: <name>, <YYYY-MM-DD>`")
    elif status == "Awaiting approval" and approver != "—":
        add(path, "a plan awaiting approval keeps `Approved by / on: —`")
    for cells in triage_rows(text):
        if len(cells) != 5:
            add(path, f"triage row needs five cells: {' | '.join(cells)}")
        elif cells[1] not in SEVERITY or cells[2] not in VERDICT + ("",):
            add(path, f"triage row has an unknown severity or verdict: {' | '.join(cells)}")


def check_specs(root, areas, add):
    seen = {}
    for folder in ("active", "done"):
        for path in sorted((root / "specs" / folder).glob("*.md")):
            if path.name == "README.md":
                continue
            name = SPEC_NAME.fullmatch(path.name)
            if not name:
                add(path, "spec file names look like NNNN-short-name.md")
                continue
            if name.group(1) in seen:
                add(path, f"spec number {name.group(1)} is also used by {seen[name.group(1)]}")
            seen[name.group(1)] = path.relative_to(root).as_posix()
            check_spec(root, path, folder, areas, add)


def check_spec(root, path, folder, areas, add):
    text = read(path)
    status = field(text, "Status")
    if status not in SPEC_STATUS:
        add(path, f"spec Status must be one of {', '.join(SPEC_STATUS)}; found {status!r}")
    elif (folder == "done") != (status == "Shipped"):
        add(path, "a spec is Shipped exactly when it is in specs/done/")
    if field(text, "Mode") not in ("lite", "strict"):
        add(path, "spec Mode must be lite or strict")
    if field(text, "Self-check") not in ("pending", "done"):
        add(path, "spec Self-check must be pending or done")
    elif status in SPEC_STATUS[1:] and field(text, "Self-check") != "done":
        add(path, "a spec past Draft needs `Self-check: done`")
    touched = field(text, "Sensitive area") or ""
    if touched != "none" and (not touched or not set(re.split(r",\s*", touched)) <= areas):
        add(path, f"Sensitive area must be none or SA-n ids listed in docs/domain.md; found {touched!r}")
    if status not in ("In progress", "Shipped"):
        return
    reference = Path(field(text, "Plan") or "")
    plans = root / "specs/plans"
    plan = root / reference
    if (reference.parent != Path("specs/plans") or reference.suffix != ".md" or reference.name == "TEMPLATE.md"
            or plans.resolve() != plans or plan.is_symlink()):
        add(path, "Plan must point to a local Markdown file directly in specs/plans/")
        return
    if not plan.is_file():
        add(path, f"a spec that is {status} needs its Plan file with `Status: Approved`")
        return
    plan_text = read(plan)
    if field(plan_text, "Status") != "Approved":
        add(path, f"a spec that is {status} needs its Plan file with `Status: Approved`")
    elif status == "Shipped":
        rows = [row for row in triage_rows(plan_text) if len(row) == 5]
        if any(not row[2] or row[2] == "real" and not row[3] for row in rows):
            add(path, "a Shipped spec's plan has a finding without a verdict, or a real one without Fixed in")
        if any(row[2] == "investigate" for row in rows):
            add(path, "a Shipped spec cannot have a finding still marked investigate; record its final verdict")


def check_decisions(root, add):
    folder = root / "docs/decisions"
    if not folder.is_dir():
        return
    index = read(folder / "README.md") if (folder / "README.md").is_file() else ""
    records = [path for path in sorted(folder.glob("*.md")) if path.name not in ("README.md", "TEMPLATE.md")]
    numbers = {path.name[:4] for path in records}
    for path in records:
        status = DECISION_STATUS.fullmatch(field(read(path), "Status") or "")
        if not re.fullmatch(r"\d{4}-.+\.md", path.name):
            add(path, "decision file names look like NNNN-short-name.md")
        elif not status:
            add(path, "decision Status must be Proposed, Accepted or Superseded by NNNN")
        elif status.group(1) and status.group(1) not in numbers:
            add(path, f"superseding record {status.group(1)} does not exist")
        if not re.search(rf"^\|\s*\[?{re.escape(path.name[:4])}\b", index, re.MULTILINE):
            add(path, "decision has no row in docs/decisions/README.md")


def check_workspace(root):
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError("project folder is missing or inaccessible")
    findings = []

    def add(path, reason):
        findings.append({"file": Path(path).relative_to(root).as_posix(), "reason": reason})

    for name in REQUIRED:
        if not (root / name).exists():
            add(root / name, "missing; Project Start writes it")
    check_placeholders(root, add)
    check_agents(root, add)
    areas = check_domain(root, add)
    plans = root / "specs/plans"
    if plans.is_dir() and plans.resolve() == plans:
        for path in sorted(plans.glob("*.md")):
            if path.name != "TEMPLATE.md" and not path.is_symlink() and path.is_file():
                check_plan(path, add)
    check_specs(root, areas, add)
    check_decisions(root, add)
    return {"findings": findings}


def main():
    parser = argparse.ArgumentParser(description="Check the files Project Start writes and the gate fields of specs, plans and decisions")
    parser.add_argument("project", type=Path, help="the started project's folder; nothing is written")
    args = parser.parse_args()
    try:
        report = check_workspace(args.project)
    except (OSError, ValueError) as error:
        print(f"Cannot check the workspace: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
