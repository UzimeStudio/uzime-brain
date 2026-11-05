import argparse
import json
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

import yaml

from config import load_config
from links import check_links


class UniqueSafeLoader(yaml.SafeLoader):
    pass


def unique_mapping(loader, node):
    loader.flatten_mapping(node)
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node)
        if not isinstance(key, str) or key in result:
            raise ValueError("frontmatter keys must be unique strings")
        result[key] = loader.construct_object(value_node)
    return result


UniqueSafeLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)


def read_frontmatter(path):
    with path.open(encoding="utf-8-sig") as stream:
        if stream.readline().strip() != "---":
            raise ValueError("missing YAML frontmatter")
        lines = []
        for line in stream:
            if line.strip() == "---":
                break
            lines.append(line)
        else:
            raise ValueError("unclosed YAML frontmatter")
    data = yaml.load("".join(lines), Loader=UniqueSafeLoader)
    if not isinstance(data, dict):
        raise ValueError("frontmatter must be a mapping")
    return data


def read_repo_id(path):
    data = read_frontmatter(path)
    repo = data.get("repo")
    if not isinstance(repo, str) or not repo.strip():
        raise ValueError("repo must be a non-empty string")
    return repo


def check_repository(path):
    if not path.is_dir():
        raise ValueError("mapped repository directory is missing or inaccessible")
    result = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
    )
    if result.returncode != 0:
        raise ValueError("mapped path is not an accessible Git working tree")
    if Path(result.stdout.strip()).resolve() != path:
        raise ValueError("mapped path must be the Git working-tree root, not a subdirectory")


CHECKLIST = re.compile(r"^\s*[-*+]\s+\[[ xX]\]", re.MULTILINE)
TASK_PREFIXES = ("issues:", "repo-file:", "vault-note:")


def safe_relative_path(value):
    path = PurePosixPath(value)
    return not (not value or "\0" in value or "\\" in value or path.is_absolute() or PureWindowsPath(value).drive
                or ".git" in path.parts or ".." in path.parts or any(char in value for char in "*?[]"))


def card_body(path):
    text = path.read_text(encoding="utf-8-sig")
    parts = text.split("---", 2)
    return parts[2] if len(parts) == 3 else ""


def inside_file(root, target):
    path = root / target
    return not path.is_symlink() and path.is_file() and path.resolve().is_relative_to(root.resolve())


def task_source_findings(note, data, repository):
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
    if CHECKLIST.search(card_body(note)):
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
    for note in sorted(projects.rglob("*.md")):
        record = {"note": note.relative_to(projects).as_posix()}
        try:
            if note.is_symlink():
                raise ValueError("symlinked notes are not inspected")
            repo = read_repo_id(note)
            if repo not in config["repos"]:
                raise ValueError(f"repo id {repo!r} is not configured")
            path = config["repos"][repo]
            record.update(repo=repo, repository=str(path))
            if repo not in checked:
                try:
                    check_repository(path)
                    checked[repo] = None
                except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                    checked[repo] = str(error)
            if checked[repo] is not None:
                raise ValueError(checked[repo])
            resolved.append(record)
            for reason in task_source_findings(note, read_frontmatter(note), path):
                findings.append({**record, "reason": reason})
        except (OSError, ValueError, yaml.YAMLError) as error:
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
