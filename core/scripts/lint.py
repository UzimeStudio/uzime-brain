import argparse
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

import yaml

from _common import (
    check_repository,
    get_unique_safe_loader,
    has_symlink_ancestor,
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
ALLOWED_TYPES = ("project", "compiled", "written", "savepoint", "wisdom")
ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _unmapped_message(repo_id):
    return f"repository {repo_id!r} is declared in brain.toml but not mapped/cloned on this machine"


def _is_iso_date(value):
    if isinstance(value, datetime.datetime) or not isinstance(value, (str, datetime.date)):
        return False
    text = str(value)
    if not ISO_DATE_RE.fullmatch(text):
        return False
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        return False
    return True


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


def metadata_findings(data):
    findings = []
    if "type" in data and data["type"] is not None:
        kind = data["type"]
        if not isinstance(kind, str) or kind not in ALLOWED_TYPES:
            findings.append("type must be compiled, project, written, savepoint or wisdom")
    if "validity" in data:
        validity = data["validity"]
        if validity not in ("current", "rejected"):
            findings.append("validity must be 'current' or 'rejected'")
        elif validity == "rejected":
            reason = data.get("rejected_reason")
            if not isinstance(reason, str) or not reason.strip():
                findings.append("rejected_reason must be a non-empty string when validity is 'rejected'")
            if not _is_iso_date(data.get("rejected_at")):
                findings.append("rejected_at must be a valid ISO date (YYYY-MM-DD) when validity is 'rejected'")
        else:
            if data.get("rejected_reason") is not None or data.get("rejected_at") is not None:
                findings.append("rejected_reason and rejected_at require validity to be 'rejected'")
    elif data.get("rejected_reason") is not None or data.get("rejected_at") is not None:
        findings.append("rejected_reason and rejected_at require validity to be 'rejected'")
    if "review_at" in data and data["review_at"] is not None:
        if not _is_iso_date(data["review_at"]):
            findings.append("review_at must be a valid ISO date (YYYY-MM-DD)")
    if "supersedes" in data and data["supersedes"] is not None:
        sup = data["supersedes"]
        valid_str = isinstance(sup, str) and bool(sup.strip())
        valid_list = isinstance(sup, list) and bool(sup) and all(isinstance(item, str) and bool(item.strip()) for item in sup)
        if not (valid_str or valid_list):
            findings.append("supersedes must be a non-empty string or a non-empty list of non-empty strings")
    for field in ("aliases", "tags"):
        if field in data and data[field] is not None:
            items = data[field]
            if not isinstance(items, list) or not all(isinstance(item, str) and bool(item.strip()) for item in items):
                findings.append(f"{field} must be a list of non-empty strings")
    return findings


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
            if repository is not None and not inside_file(repository, target):
                findings.append("task_source repo-file: does not exist in the mapped working tree")
        elif not target.startswith("notes/"):
            findings.append("task_source vault-note: must point inside the project's notes/ folder")
        elif not inside_file(note.parent, target):
            findings.append("task_source vault-note: does not exist inside the project folder")
    if CHECKLIST.search(card_body(note) if body is None else body):
        findings.append("project card must not carry a task checklist; link to the authoritative task location instead")
    return findings


def _lint_multi_repo_sources(record, data, config, checked, resolved, findings, unmapped):
    if "source_paths" in data or "source_commit" in data:
        findings.append({**record, "reason": "cannot mix multi-repo 'sources' with single-repo 'source_paths' or 'source_commit'"})
        return
    if data.get("type") not in ("compiled", "wisdom"):
        findings.append({**record, "reason": "sources list is only supported for compiled or wisdom notes"})
        return
    raw_sources = data.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        findings.append({**record, "reason": "sources must be a non-empty list"})
        return
    seen_repos = set()
    unmapped_set = set(config.get("unmapped_repos", []))
    mapped = {}
    note_unmapped = []
    for entry in raw_sources:
        if not isinstance(entry, dict):
            findings.append({**record, "reason": "each entry in sources must be a mapping"})
            continue
        repo_id = entry.get("repo")
        if not isinstance(repo_id, str) or not repo_id.strip():
            findings.append({**record, "reason": "each entry in sources needs a non-empty repo id"})
            continue
        if repo_id in seen_repos:
            findings.append({**record, "repo": repo_id, "reason": f"duplicate repository {repo_id!r} in sources"})
            continue
        seen_repos.add(repo_id)
        paths = entry.get("paths")
        if not isinstance(paths, list) or not paths:
            findings.append({**record, "repo": repo_id, "reason": "paths in sources entry must be a non-empty list"})
        else:
            for item_path in paths:
                if not safe_relative_path(item_path):
                    findings.append({
                        **record,
                        "repo": repo_id,
                        "reason": f"source path must be literal and repository-relative: {item_path!r}",
                    })
        if repo_id in unmapped_set:
            note_unmapped.append(repo_id)
            unmapped.append({**record, "repo": repo_id, "reason": _unmapped_message(repo_id)})
        elif repo_id not in config["repos"]:
            findings.append({**record, "repo": repo_id, "reason": f"repo id {repo_id!r} is not configured"})
        else:
            repo_path = config["repos"][repo_id]
            try:
                check_repository(repo_path, cache=checked)
                mapped[repo_id] = str(repo_path)
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                findings.append({**record, "repo": repo_id, "repository": str(repo_path), "reason": str(error)})
    if mapped:
        entry_record = {**record, "repos": sorted(mapped), "repositories": mapped}
        if note_unmapped:
            entry_record["unmapped_repos"] = sorted(note_unmapped)
        resolved.append(entry_record)


def _lint_note(note, label, config, checked, resolved, findings, unmapped, *, require_repo):
    record = {"note": label}
    try:
        if is_link(note):
            raise ValueError("symlinked notes are not inspected")
        text = note.read_text(encoding="utf-8-sig")
        raw_yaml, body, _ = split_frontmatter_raw(text, strict=True)
        if raw_yaml is None:
            raise ValueError("missing YAML frontmatter")
        data = parse_frontmatter(raw_yaml, raw_string_keys=("source_commit", "commit"))
    except (OSError, ValueError, yaml.YAMLError, subprocess.TimeoutExpired) as error:
        findings.append({**record, "reason": str(error)})
        return
    meta_issues = metadata_findings(data)
    kind = data.get("type")
    if "sources" in data and data["sources"] is not None:
        _lint_multi_repo_sources(record, data, config, checked, resolved, findings, unmapped)
        for reason in meta_issues:
            findings.append({**record, "reason": reason})
        return
    if "sources" in data and data["sources"] is None:
        if "source_paths" in data or "source_commit" in data:
            findings.append({**record, "reason": "cannot mix multi-repo 'sources' with single-repo 'source_paths' or 'source_commit'"})
            for reason in meta_issues:
                findings.append({**record, "reason": reason})
            return
        if kind != "wisdom":
            findings.append({**record, "reason": "sources must be a non-empty list"})
            for reason in meta_issues:
                findings.append({**record, "reason": reason})
            return
    has_single_sources = data.get("source_paths") is not None
    repo_optional = (
        ((not require_repo) or kind in ("savepoint", "wisdom"))
        and not has_single_sources
        and kind not in ("compiled", "project")
    )
    if repo_optional and ("repo" not in data or data.get("repo") is None):
        entry = {**record}
        if isinstance(kind, str):
            entry["type"] = kind
        resolved.append(entry)
        for reason in meta_issues:
            findings.append({**record, "reason": reason})
        return
    try:
        repo = data.get("repo")
        if not isinstance(repo, str) or not repo.strip():
            raise ValueError("repo must be a non-empty string")
        if repo in config.get("unmapped_repos", []):
            unmapped.append({**record, "repo": repo, "reason": _unmapped_message(repo)})
            for reason in task_source_findings(note, data, None, body=body):
                findings.append({**record, "repo": repo, "reason": reason})
            for reason in meta_issues:
                findings.append({**record, "repo": repo, "reason": reason})
            return
        if repo not in config["repos"]:
            raise ValueError(f"repo id {repo!r} is not configured")
        path = config["repos"][repo]
        record.update(repo=repo, repository=str(path))
        check_repository(path, cache=checked)
        resolved.append(record)
        for reason in task_source_findings(note, data, path, body=body):
            findings.append({**record, "reason": reason})
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        findings.append({**record, "reason": str(error)})
    for reason in meta_issues:
        findings.append({**record, "reason": reason})


def _cross_link_into_root(source_root, target_root, finding):
    if finding.get("reason") != "local link escapes the selected root":
        return False
    target = finding.get("target")
    if not isinstance(target, str) or not target:
        return False
    rel_target = unquote(urlsplit(target).path)
    if not rel_target or rel_target.startswith("/") or "\\" in rel_target or "\0" in rel_target:
        return False
    note_path = source_root / finding["note"]
    if has_symlink_ancestor(note_path, source_root):
        return False
    current = note_path.parent
    if is_link(current):
        return False
    for part in PurePosixPath(rel_target).parts:
        if part in ("", "."):
            continue
        if part == "..":
            parent = current.parent
            if parent == current or is_link(parent):
                return False
            current = parent
        else:
            current = current / part
            if is_link(current) or not current.exists():
                return False
    if not current.is_relative_to(target_root):
        return False
    if has_symlink_ancestor(current, target_root) or is_link(current):
        return False
    candidate = current.resolve()
    return candidate.is_relative_to(target_root) and candidate.exists()


def lint_projects(config_path, projects_path, *, wisdom_path=None, machines_path=None):
    config = load_config(config_path) if machines_path is None else load_config(config_path, machines_path=machines_path)
    projects = Path(projects_path).resolve()
    if not projects.is_dir():
        raise ValueError("projects directory is missing or inaccessible")
    wisdom = None
    if wisdom_path is not None:
        wisdom = Path(wisdom_path).resolve()
        if not wisdom.is_dir():
            raise ValueError("wisdom directory is missing or inaccessible")
    findings = []
    resolved = []
    unmapped = []
    checked = {}
    for note in iter_markdown_notes(projects):
        _lint_note(note, note.relative_to(projects).as_posix(), config, checked, resolved, findings, unmapped, require_repo=True)
    for finding in check_links(projects)["findings"]:
        if wisdom is not None and _cross_link_into_root(projects, wisdom, finding):
            continue
        findings.append(finding)
    if wisdom is not None:
        for note in iter_markdown_notes(wisdom):
            label = f"wisdom/{note.relative_to(wisdom).as_posix()}"
            _lint_note(note, label, config, checked, resolved, findings, unmapped, require_repo=False)
        for finding in check_links(wisdom)["findings"]:
            if _cross_link_into_root(wisdom, projects, finding):
                continue
            findings.append({**finding, "note": f"wisdom/{finding['note']}"})
    report = {"resolved": resolved, "findings": findings}
    if unmapped:
        report["unmapped"] = unmapped
    return report


def main():
    parser = argparse.ArgumentParser(description="Resolve project notes through an explicit local or portable repository map")
    parser.add_argument("config", type=Path)
    parser.add_argument("projects", type=Path, help="Project-note directory; only its Markdown files are inspected")
    parser.add_argument("--machines", type=Path, default=None, help="Optional machines.toml mapping file for brain.toml")
    parser.add_argument("--wisdom", type=Path, default=None, help="Optional wisdom-note directory to lint alongside projects")
    args = parser.parse_args()
    try:
        report = lint_projects(args.config, args.projects, wisdom_path=args.wisdom, machines_path=args.machines)
    except (OSError, ValueError) as error:
        print(f"Cannot lint repository mappings: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
