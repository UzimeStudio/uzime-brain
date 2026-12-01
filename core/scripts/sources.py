import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

import yaml

from _common import (
    check_repository,
    has_symlink_ancestor,
    is_link,
    iter_markdown_notes,
    read_frontmatter,
    run_git,
    safe_relative_path,
)
from config import load_config


class EvidenceError(ValueError):
    pass


def git(repo, *args):
    result = run_git(
        repo,
        *args,
        binary=True,
        timeout=20,
        literal_pathspecs=True,
        check=False,
        optional_locks=True,
        no_lazy_fetch=True,
    )
    if result.returncode:
        raise EvidenceError(f"Git evidence unavailable: {args[0]}")
    return result.stdout


def paths_from(data):
    return [os.fsdecode(path) for path in data.split(b"\0") if path]


def source_paths(data, repo):
    paths = data.get("source_paths")
    if not isinstance(paths, list) or not paths:
        raise EvidenceError("source_paths must be a non-empty list")
    result = []
    for value in paths:
        if not isinstance(value, str) or not value or "\0" in value:
            raise EvidenceError("each source path must be a non-empty string")
        if not safe_relative_path(value):
            raise EvidenceError(f"source path must be literal and repository-relative: {value!r}")
        path = PurePosixPath(value)
        target = repo / path
        if not target.resolve().is_relative_to(repo):
            raise EvidenceError(f"source path escapes the repository: {value!r}")
        if has_symlink_ancestor(target, repo):
            raise EvidenceError(f"symlinked source scope cannot be verified: {value!r}")
        result.append(path.as_posix())
    return sorted(set(result))


def in_scope(path, scope):
    return scope == "." or path == scope or path.startswith(scope.rstrip("/") + "/")


def _verify_baseline_ancestry(repo, baseline, head, entry):
    ancestry = entry.setdefault("ancestry", {}) if entry is not None else None
    if ancestry is not None and baseline in ancestry:
        if ancestry[baseline] is not None:
            raise EvidenceError(ancestry[baseline])
        return
    try:
        try:
            git(repo, "rev-parse", "--verify", f"{baseline}^{{commit}}")
        except EvidenceError as error:
            raise EvidenceError("baseline commit is unavailable in the mapped repository") from error
        try:
            git(repo, "merge-base", "--is-ancestor", baseline, head)
        except EvidenceError as error:
            raise EvidenceError("baseline ancestry cannot be established against HEAD") from error
    except EvidenceError as error:
        if ancestry is not None:
            ancestry[baseline] = str(error)
        raise
    if ancestry is not None:
        ancestry[baseline] = None


def compare_sources(repo, paths, baseline, *, repo_cache=None):
    entry = repo_cache.setdefault(repo, {}) if repo_cache is not None else None
    if entry is not None and "start_head" in entry:
        head = entry["start_head"]
    else:
        head = git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
        if entry is not None:
            entry["start_head"] = head
    _verify_baseline_ancestry(repo, baseline, head, entry)
    tree = paths_from(git(repo, "ls-tree", "-r", "-z", baseline, "--", *paths))
    baseline_paths = []
    for record in tree:
        meta, path = record.split("\t", 1)
        if meta.split()[0] in ("120000", "160000"):
            raise EvidenceError("symlink or submodule in baseline scope is unsupported")
        baseline_paths.append(path)
    for scope in paths:
        if not (repo / scope).exists() and not any(in_scope(path, scope) for path in baseline_paths):
            raise EvidenceError(f"source scope absent from baseline and working tree: {scope!r}")
    index = paths_from(git(repo, "ls-files", "--stage", "-z", "--", *paths))
    indexed_paths = []
    for record in index:
        meta, indexed_path = record.split("\t", 1)
        indexed_paths.append(indexed_path)
        mode, _, stage = meta.split()
        if mode in ("120000", "160000") or stage != "0":
            raise EvidenceError("symlink, submodule or unresolved index conflict in scope")
    flags = paths_from(git(repo, "ls-files", "-v", "-z", "--", *paths))
    if any(record[0].islower() or record[0] == "S" for record in flags):
        raise EvidenceError("assume-unchanged or skip-worktree source cannot be verified")
    ignored = paths_from(git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "-z", "--", *paths))
    if ignored:
        raise EvidenceError("ignored files in declared scope are not covered by Git comparison")
    affected = {}
    if baseline != head:
        for path in paths_from(git(repo, "log", "--no-renames", "--format=", "--name-only", "-z", "--full-history", "-m",
                                   f"{baseline}..{head}", "--", *paths)):
            affected.setdefault(path, set()).add("committed")
    if entry is not None:
        if "staged" not in entry:
            entry["staged"] = paths_from(git(repo, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-renames",
                                             "--name-only", "-z", head))
        for path in entry["staged"]:
            if any(in_scope(path, scope) for scope in paths):
                affected.setdefault(path, set()).add("staged")
        if "unstaged" not in entry:
            entry["unstaged"] = paths_from(git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                                               "--name-only", "-z"))
        for path in entry["unstaged"]:
            if any(in_scope(path, scope) for scope in paths):
                affected.setdefault(path, set()).add("unstaged")
    else:
        for path in paths_from(git(repo, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-renames",
                                   "--name-only", "-z", head, "--", *paths)):
            affected.setdefault(path, set()).add("staged")
        for path in paths_from(git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                                   "--name-only", "-z", "--", *paths)):
            affected.setdefault(path, set()).add("unstaged")
    for path in paths_from(git(repo, "ls-files", "--others", "--exclude-standard", "-z", "--", *paths)):
        affected.setdefault(path, set()).add("untracked")
    for path in affected:
        target = repo / path
        if has_symlink_ancestor(target, repo):
            raise EvidenceError(f"symlinked changed source cannot be verified: {path!r}")
    known_paths = baseline_paths + indexed_paths + list(affected)
    for scope in paths:
        if not any(in_scope(path, scope) for path in known_paths):
            raise EvidenceError(f"no Git-visible source evidence for scope: {scope!r}")
    if entry is None:
        if git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip() != head:
            raise EvidenceError("HEAD changed during the check; retry against a stable repository")
    return head, [{"path": path, "changes": sorted(kinds)} for path, kinds in sorted(affected.items())]


def finalize_repo_cache(repo_cache, results):
    for repo, entry in repo_cache.items():
        start_head = entry.get("start_head")
        if start_head is None:
            continue
        try:
            end_head = git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
        except (OSError, ValueError, subprocess.TimeoutExpired):
            end_head = None
        if end_head != start_head:
            repo_str = str(repo)
            for result in results:
                if result.get("repository") == repo_str and result.get("state") != "cannot_verify":
                    result["state"] = "cannot_verify"
                    result["reasons"] = ["HEAD changed during the check; retry against a stable repository"]
                    result["affected_paths"] = []
                    result.pop("head", None)


def check_note(config, note, *, repo_cache=None):
    result = {"note": str(note), "state": "cannot_verify", "reasons": [], "affected_paths": []}
    try:
        if is_link(note):
            raise EvidenceError("symlinked notes are not inspected")
        data = read_frontmatter(note, raw_string_keys=("source_commit",))
        kind = data.get("type")
        if kind == "written":
            return None, {"note": str(note), "reason": "written note; no source-expiry rule"}
        if kind not in ("compiled", "project"):
            raise EvidenceError("type must be compiled, project or written")
        if kind == "project" and data.get("source_paths") == [] and data.get("source_commit") is None and data.get("verified_on") is None:
            return None, {"note": str(note), "reason": "navigation-only project card; no source claims checked"}
        repo_id = data.get("repo")
        if not isinstance(repo_id, str) or repo_id not in config["repos"]:
            raise EvidenceError("repo id is missing or not configured")
        repo = config["repos"][repo_id]
        result.update(repo=repo_id, repository=str(repo))
        if repo_cache is not None:
            entry = repo_cache.setdefault(repo, {})
            if "repo_checked" in entry:
                if entry["repo_error"] is not None:
                    raise ValueError(entry["repo_error"])
            else:
                try:
                    check_repository(repo)
                    entry["repo_checked"] = True
                    entry["repo_error"] = None
                except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                    entry["repo_checked"] = True
                    entry["repo_error"] = str(error)
                    raise
        else:
            check_repository(repo)
        paths = source_paths(data, repo)
        baseline = data.get("source_commit")
        verified = data.get("verified_on")
        result.update(
            source_paths=paths,
            source_commit=baseline if isinstance(baseline, str) else None,
            verified_on=str(verified) if verified is not None else None,
        )
        if not isinstance(baseline, str) or not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", baseline):
            raise EvidenceError("source_commit must be a full commit id from the mapped repository")
        if isinstance(verified, datetime.datetime) or not isinstance(verified, (str, datetime.date)):
            raise EvidenceError("verified_on must be an ISO inspection date paired with source_commit")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(verified)):
            raise EvidenceError("verified_on must be an ISO inspection date")
        datetime.date.fromisoformat(str(verified))
        head, affected = compare_sources(repo, paths, baseline, repo_cache=repo_cache)
        result.update(head=head, affected_paths=affected)
        if affected:
            result.update(state="review_needed", reasons=["declared sources changed; inspect semantic impact before relying on the note"])
        else:
            result.update(state="no_tracked_source_change_detected", reasons=["no Git change detected within declared sources; not a correctness guarantee"])
    except (OSError, ValueError, yaml.YAMLError, subprocess.TimeoutExpired) as error:
        result["reasons"] = [str(error)]
    return result, None


def _select_notes(config, explicit_notes, projects_path, repo_filter):
    selected = []
    seen = set()
    for note in explicit_notes:
        resolved = note.absolute()
        if resolved not in seen:
            seen.add(resolved)
            selected.append(resolved)
    projects = None
    if projects_path is not None:
        projects = Path(projects_path).resolve()
        if not projects.is_dir():
            raise ValueError("projects directory is missing or inaccessible")
        for note in iter_markdown_notes(projects):
            resolved = note.absolute()
            if resolved not in seen:
                seen.add(resolved)
                selected.append(resolved)
    if not selected and projects_path is None:
        raise ValueError("provide one or more note paths or --projects")
    if repo_filter is None:
        return selected
    if repo_filter not in config["repos"]:
        raise ValueError(f"repository id {repo_filter!r} is not configured")
    repo_folder = (projects / repo_filter) if projects is not None else None
    filtered = []
    for note in selected:
        if not is_link(note):
            try:
                repo_value = read_frontmatter(note).get("repo")
            except (OSError, ValueError, yaml.YAMLError):
                repo_value = None
            if isinstance(repo_value, str) and repo_value.strip():
                if repo_value == repo_filter:
                    filtered.append(note)
                continue
        if repo_folder is not None and note.is_relative_to(repo_folder):
            filtered.append(note)
    return filtered


def main():
    parser = argparse.ArgumentParser(description="Read-only source-change check for explicitly selected notes")
    parser.add_argument("config", type=Path)
    parser.add_argument("notes", type=Path, nargs="*")
    parser.add_argument("--projects", type=Path, help="Project-note folder to inspect")
    parser.add_argument("--repo", help="Check only notes for this repository id from vault.toml")
    args = parser.parse_args()
    try:
        config = load_config(args.config)
        notes = _select_notes(config, args.notes, args.projects, args.repo)
    except (OSError, ValueError) as error:
        print(f"Cannot read configuration: {error}", file=sys.stderr)
        return 2
    repo_cache = {}
    report = {"checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "results": [], "skipped": []}
    for note in notes:
        result, skipped = check_note(config, note, repo_cache=repo_cache)
        report["results" if result is not None else "skipped"].append(result if result is not None else skipped)
    finalize_repo_cache(repo_cache, report["results"])
    print(json.dumps(report, indent=2, sort_keys=True))
    return int(any(item["state"] != "no_tracked_source_change_detected" for item in report["results"]))


if __name__ == "__main__":
    sys.exit(main())
