import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

from _common import (
    check_repository,
    get_unique_safe_loader,
    is_link,
    iter_markdown_notes,
    parse_frontmatter,
    read_frontmatter,
    safe_relative_path,
    split_frontmatter_raw,
)
from config import load_config
from links import check_links

UniqueSafeLoader = get_unique_safe_loader()


def read_repo_id(path):
    data = read_frontmatter(path)
    repo = data.get("repo")
    if not isinstance(repo, str) or not repo.strip():
        raise ValueError("repo must be a non-empty string")
    return repo


CHECKLIST = re.compile(r"^\s*[-*+]\s+\[[ xX]\]", re.MULTILINE)
TASK_PREFIXES = ("issues:", "repo-file:", "vault-note:")


def card_body(path):
    text = path.read_text(encoding="utf-8-sig")
    raw_yaml, body, _ = split_frontmatter_raw(text, strict=False)
    return body if raw_yaml is not None else ""


def inside_file(root, target):
    path = root / target
    return not is_link(path) and path.is_file() and path.resolve().is_relative_to(root.resolve())


def task_source_findings(note, data, repository, body=None):
    if data.get("type") != "project":
        return []
    findings = []
    value = data.get("task_source")
    if value is not None and value != "none":
        kind = next((prefix for prefix in TASK_PREFIXES if isinstance(value, str) and value.startswith(prefix)), None)
        target = value[len(kind):] if kind else ""
        if not isinstance(value, str):
            findings.append("task_source must be one string or null: a project has one authoritative task location")
        elif kind is None:
            findings.append("task_source must be null, none, issues:<https URL>, repo-file:<path> or vault-note:<path>")
        elif kind == "issues:":
            if not re.fullmatch(r"https://\S+", target):
                findings.append("task_source issues: needs an https URL without spaces")
        elif not safe_relative_path(target):
            findings.append(f"task_source {kind} needs a literal relative path without traversal, globs or Git metadata")
        elif kind == "repo-file:":
            if not inside_file(repository, target):
                findings.append("task_source repo-file: does not exist in the mapped working tree")
        elif not target.startswith("notes/"):
            findings.append("task_source vault-note: must point inside the project's notes/ folder")
        elif not inside_file(note.parent, target):
            findings.append("task_source vault-note: does not exist inside the project folder")
    if CHECKLIST.search(card_body(note) if body is None else body):
        findings.append("project card must not carry a task checklist; link to the authoritative task location instead")
    return findings


def lint_projects(config_path, projects_path):
    config = load_config(config_path)
    projects = Path(projects_path).resolve()
    if not projects.is_dir():
        raise ValueError("projects directory is missing or inaccessible")
    findings = []
    resolved = []
    checked = {}
    for note in iter_markdown_notes(projects):
        record = {"note": note.relative_to(projects).as_posix()}
        try:
            if is_link(note):
                raise ValueError("symlinked notes are not inspected")
            text = note.read_text(encoding="utf-8-sig")
            raw_yaml, body, _ = split_frontmatter_raw(text, strict=True)
            if raw_yaml is None:
                raise ValueError("missing YAML frontmatter")
            data = parse_frontmatter(raw_yaml)
            repo = data.get("repo")
            if not isinstance(repo, str) or not repo.strip():
                raise ValueError("repo must be a non-empty string")
            if repo not in config["repos"]:
                raise ValueError(f"repo id {repo!r} is not configured")
            path = config["repos"][repo]
            record.update(repo=repo, repository=str(path))
            check_repository(path, cache=checked)
            resolved.append(record)
            for reason in task_source_findings(note, data, path, body=body):
                findings.append({**record, "reason": reason})
        except (OSError, ValueError, yaml.YAMLError, subprocess.TimeoutExpired) as error:
            findings.append({**record, "reason": str(error)})
    findings.extend(check_links(projects)["findings"])
    return {"resolved": resolved, "findings": findings}


def main():
    parser = argparse.ArgumentParser(description="Resolve project notes through an explicit local repository map")
    parser.add_argument("config", type=Path)
    parser.add_argument("projects", type=Path, help="Project-note directory; only its Markdown files are inspected")
    args = parser.parse_args()
    try:
        report = lint_projects(args.config, args.projects)
    except (OSError, ValueError) as error:
        print(f"Cannot lint repository mappings: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
