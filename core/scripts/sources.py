import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

import yaml

from config import load_config
from lint import check_repository, read_frontmatter


class EvidenceError(ValueError):
    pass


def git(repo, *args):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(key, None)
    result = subprocess.run(["git", "--literal-pathspecs", "-C", str(repo), *args],
                            capture_output=True, env=env, timeout=20)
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
        path = PurePosixPath(value)
        if (path.is_absolute() or PureWindowsPath(value).drive or "\\" in value
                or ".git" in path.parts or ".." in path.parts or any(char in value for char in "*?[]")):
            raise EvidenceError(f"source path must be literal and repository-relative: {value!r}")
        target = repo / path
        if not target.resolve().is_relative_to(repo):
            raise EvidenceError(f"source path escapes the repository: {value!r}")
        if any(part.is_symlink() for part in (target, *target.parents) if part != repo and part.is_relative_to(repo)):
            raise EvidenceError(f"symlinked source scope cannot be verified: {value!r}")
        result.append(path.as_posix())
    return sorted(set(result))


def in_scope(path, scope):
    return scope == "." or path == scope or path.startswith(scope.rstrip("/") + "/")


def compare_sources(repo, paths, baseline):
    head = git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    try:
        git(repo, "rev-parse", "--verify", f"{baseline}^{{commit}}")
    except EvidenceError as error:
        raise EvidenceError("baseline commit is unavailable in the mapped repository") from error
    try:
        git(repo, "merge-base", "--is-ancestor", baseline, head)
    except EvidenceError as error:
        raise EvidenceError("baseline ancestry cannot be established against HEAD") from error
    tree = paths_from(git(repo, "ls-tree", "-r", "-z", baseline, "--", *paths))
    baseline_paths = []
    for entry in tree:
        meta, path = entry.split("\t", 1)
        if meta.split()[0] in ("120000", "160000"):
            raise EvidenceError("symlink or submodule in baseline scope is unsupported")
        baseline_paths.append(path)
    for scope in paths:
        if not (repo / scope).exists() and not any(in_scope(path, scope) for path in baseline_paths):
            raise EvidenceError(f"source scope absent from baseline and working tree: {scope!r}")
    index = paths_from(git(repo, "ls-files", "--stage", "-z", "--", *paths))
    indexed_paths = []
    for entry in index:
        meta, indexed_path = entry.split("\t", 1)
        indexed_paths.append(indexed_path)
        mode, _, stage = meta.split()
        if mode in ("120000", "160000") or stage != "0":
            raise EvidenceError("symlink, submodule or unresolved index conflict in scope")
    flags = paths_from(git(repo, "ls-files", "-v", "-z", "--", *paths))
    if any(entry[0].islower() or entry[0] == "S" for entry in flags):
        raise EvidenceError("assume-unchanged or skip-worktree source cannot be verified")
    ignored = paths_from(git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "-z", "--", *paths))
    if ignored:
        raise EvidenceError("ignored files in declared scope are not covered by Git comparison")
    commands = {
        "committed": ("log", "--no-renames", "--format=", "--name-only", "-z", "--full-history", "-m", f"{baseline}..{head}"),
        "staged": ("diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z", head),
        "unstaged": ("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z"),
        "untracked": ("ls-files", "--others", "--exclude-standard", "-z"),
    }
    affected = {}
    for kind, args in commands.items():
        for path in paths_from(git(repo, *args, "--", *paths)):
            affected.setdefault(path, set()).add(kind)
    for path in affected:
        target = repo / path
        if any(part.is_symlink() for part in (target, *target.parents) if part != repo and part.is_relative_to(repo)):
            raise EvidenceError(f"symlinked changed source cannot be verified: {path!r}")
    known_paths = baseline_paths + indexed_paths + list(affected)
    for scope in paths:
        if not any(in_scope(path, scope) for path in known_paths):
            raise EvidenceError(f"no Git-visible source evidence for scope: {scope!r}")
    if git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip() != head:
        raise EvidenceError("HEAD changed during the check; retry against a stable repository")
    return head, [{"path": path, "changes": sorted(kinds)} for path, kinds in sorted(affected.items())]


def check_note(config, note):
    result = {"note": str(note), "state": "cannot_verify", "reasons": [], "affected_paths": []}
    try:
        if note.is_symlink():
            raise EvidenceError("symlinked notes are not inspected")
        data = read_frontmatter(note)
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
        check_repository(repo)
        paths = source_paths(data, repo)
        baseline = data.get("source_commit")
        verified = data.get("verified_on")
        result.update(source_paths=paths, source_commit=baseline if isinstance(baseline, str) else None, verified_on=str(verified) if verified is not None else None)
        if not isinstance(baseline, str) or not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", baseline):
            raise EvidenceError("source_commit must be a full commit id from the mapped repository")
        if isinstance(verified, datetime.datetime) or not isinstance(verified, (str, datetime.date)):
            raise EvidenceError("verified_on must be an ISO inspection date paired with source_commit")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(verified)):
            raise EvidenceError("verified_on must be an ISO inspection date")
        datetime.date.fromisoformat(str(verified))
        head, affected = compare_sources(repo, paths, baseline)
        result.update(head=head, affected_paths=affected)
        if affected:
            result.update(state="review_needed", reasons=["declared sources changed; inspect semantic impact before relying on the note"])
        else:
            result.update(state="no_tracked_source_change_detected", reasons=["no Git change detected within declared sources; not a correctness guarantee"])
    except (OSError, ValueError, yaml.YAMLError, subprocess.TimeoutExpired) as error:
        result["reasons"] = [str(error)]
    return result, None


def main():
    parser = argparse.ArgumentParser(description="Read-only source-change check for explicitly selected notes")
    parser.add_argument("config", type=Path)
    parser.add_argument("notes", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        config = load_config(args.config)
    except (OSError, ValueError) as error:
        print(f"Cannot read configuration: {error}", file=sys.stderr)
        return 2
    report = {"checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "results": [], "skipped": []}
    for note in args.notes:
        result, skipped = check_note(config, note.absolute())
        report["results" if result is not None else "skipped"].append(result if result is not None else skipped)
    print(json.dumps(report, indent=2, sort_keys=True))
    return int(any(item["state"] != "no_tracked_source_change_detected" for item in report["results"]))


if __name__ == "__main__":
    sys.exit(main())
