import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath

import yaml

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import (  # noqa: E402
    ISO_DATE_RE,
    PRODUCT,
    SKIP_DIRS,
    check_repository,
    configure_utf8_stdio,
    has_symlink_ancestor,
    is_iso_date,
    is_link,
    iter_markdown_notes,
    read_frontmatter,
    run_git,
    safe_relative_path,
)
from config import load_config

COMMIT_RE = re.compile(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}")
HEAD_DRIFT_REASON = "HEAD changed during the check; retry against a stable repository"
BASELINE_UNAVAILABLE_REASON = "baseline commit is unavailable in the mapped repository"
BASELINE_SHALLOW_UNAVAILABLE_REASON = (
    "baseline commit is unavailable in shallow clone; fetch history (e.g. 'git fetch --unshallow') or re-verify"
)
BASELINE_NON_ANCESTOR_REASON = "baseline ancestry cannot be established against HEAD"
BASELINE_SHALLOW_NON_ANCESTOR_REASON = (
    "baseline ancestry cannot be established against HEAD in shallow clone; fetch deeper history (e.g. 'git fetch --unshallow') or re-verify"
)
BASELINE_HISTORY_REASONS = frozenset(
    {
        BASELINE_UNAVAILABLE_REASON,
        BASELINE_SHALLOW_UNAVAILABLE_REASON,
        BASELINE_NON_ANCESTOR_REASON,
        BASELINE_SHALLOW_NON_ANCESTOR_REASON,
    }
)
_IGNORED_ARTIFACT_DIRS = frozenset(
    SKIP_DIRS
    | {
        ".angular",
        ".cache",
        ".dart_tool",
        ".eggs",
        ".gradle",
        ".hypothesis",
        ".idea",
        ".mypy_cache",
        ".next",
        ".nox",
        ".nuxt",
        ".nyc_output",
        ".parcel-cache",
        ".pyre",
        ".pytest_cache",
        ".pytype",
        ".ruff_cache",
        ".svelte-kit",
        ".tox",
        ".turbo",
        ".venv",
        ".vite",
        ".vs",
        ".vscode",
        "CMakeFiles",
        "bin",
        "bower_components",
        "build",
        "coverage",
        "dist",
        "htmlcov",
        "obj",
        "out",
        "target",
        "vendor",
        "venv",
    }
)
_IGNORED_ARTIFACT_FILES = frozenset({".DS_Store", ".coverage", "Desktop.ini", "Thumbs.db"})
_IGNORED_ARTIFACT_SUFFIXES = (
    ".a",
    ".class",
    ".dll",
    ".dylib",
    ".exe",
    ".ilk",
    ".lib",
    ".o",
    ".obj",
    ".pdb",
    ".pyc",
    ".pyd",
    ".pyo",
    ".so",
    ".tsbuildinfo",
)
_ENV_LINKS = frozenset(
    anc for base in (PRODUCT, Path(tempfile.gettempdir())) for anc in (base, *base.parents) if is_link(anc)
)


class EvidenceError(ValueError):
    pass


def has_user_link(path) -> bool:
    target = Path(os.path.abspath(Path(path).expanduser()))
    return any(cand not in _ENV_LINKS and is_link(cand) for cand in (target, *target.parents))


def sibling_wisdom(projects: Path) -> Path | None:
    candidate = projects.parent / "wisdom"
    if not is_link(candidate) and candidate.is_dir() and candidate.resolve() != projects:
        return candidate.resolve()
    return None


def unmapped_repo_message(repo_id):
    return f"repository {repo_id!r} is declared in brain.toml but not mapped/cloned on this machine"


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


def _resolve_repo_paths(paths, repo, *, field_name="source_paths"):
    if not isinstance(paths, list) or not paths:
        raise EvidenceError(f"{field_name} must be a non-empty list")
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


def source_paths(data, repo):
    return _resolve_repo_paths(data.get("source_paths"), repo, field_name="source_paths")


def _safe_paths_preview(paths):
    if not isinstance(paths, list):
        return []
    preview = []
    for value in paths:
        if isinstance(value, str) and value and safe_relative_path(value):
            preview.append(PurePosixPath(value).as_posix())
    return sorted(set(preview))


def _validate_baseline(baseline, verified, *, commit_key="source_commit"):
    if not isinstance(baseline, str) or not COMMIT_RE.fullmatch(baseline):
        raise EvidenceError(f"{commit_key} must be a full commit id from the mapped repository")
    if isinstance(verified, datetime.datetime) or not isinstance(verified, (str, datetime.date)):
        raise EvidenceError(f"verified_on must be an ISO inspection date paired with {commit_key}")
    if not ISO_DATE_RE.fullmatch(str(verified)):
        raise EvidenceError("verified_on must be an ISO inspection date")
    datetime.date.fromisoformat(str(verified))


def _parse_porcelain_v2_branch(raw_bytes):
    records = paths_from(raw_bytes)
    head = None
    ignored_paths = []
    status_items = []
    for rec in records:
        if rec.startswith("# branch.oid "):
            oid = rec[13:].strip()
            if COMMIT_RE.fullmatch(oid):
                head = oid
        elif rec.startswith("# "):
            continue
        elif rec.startswith("! "):
            ignored_paths.append(rec[2:])
        elif rec.startswith("? "):
            status_items.append(("??", rec[2:]))
        elif rec.startswith("1 "):
            parts = rec.split(" ", 8)
            xy_raw = parts[1]
            x_ch = " " if xy_raw[0] == "." else xy_raw[0]
            y_ch = " " if xy_raw[1] == "." else xy_raw[1]
            status_items.append((x_ch + y_ch, parts[8]))
        elif rec.startswith("u "):
            raise EvidenceError("symlink, submodule or unresolved index conflict in scope")
    if head is None:
        raise EvidenceError("Git evidence unavailable: rev-parse")
    return head, ignored_paths, status_items


def _call_check_repo(repo, toplevel_cache):
    if toplevel_cache is None:
        check_repository(repo)
    else:
        check_repository(repo, cache=toplevel_cache)


def _check_repo_cached(repo, repo_cache, toplevel_cache=None):
    if repo_cache is None:
        _call_check_repo(repo, toplevel_cache)
        return
    entry = repo_cache.setdefault(repo, {})
    if "repo_checked" in entry:
        if entry["repo_error"] is not None:
            raise ValueError(entry["repo_error"])
        return
    try:
        _call_check_repo(repo, toplevel_cache)
        entry["repo_checked"] = True
        entry["repo_error"] = None
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        entry["repo_checked"] = True
        entry["repo_error"] = str(error)
        raise


def in_scope(path, scope):
    return scope == "." or path == scope or path.startswith(scope.rstrip("/") + "/")


def _is_shallow_repo(repo, entry=None) -> bool:
    if entry is not None and "is_shallow" in entry:
        return entry["is_shallow"]
    try:
        shallow = git(repo, "rev-parse", "--is-shallow-repository").decode().strip().lower() == "true"
    except EvidenceError:
        shallow = False
    if entry is not None:
        entry["is_shallow"] = shallow
    return shallow


def _submodule_reason(sub_path: str) -> str:
    return (
        f"Git submodule {sub_path!r} (mode 160000) in declared scope cannot be verified via parent repository; "
        "map the submodule as its own repository"
    )


def _detect_submodule_overlap(records, paths) -> str | None:
    for record in records:
        meta, rec_path = record.split("\t", 1)
        parts = meta.split()
        mode = parts[1] if len(parts) == 4 else parts[0]
        if mode == "160000" and any(in_scope(rec_path, s) or in_scope(s, rec_path) for s in paths):
            return rec_path
    return None


def _is_benign_ignored_in_scope(raw_ignored: str, declared_scopes: list[str]) -> bool:
    clean_ig = raw_ignored.rstrip("/")
    is_dir_entry = raw_ignored.endswith("/")
    overlapping = [
        s for s in declared_scopes
        if in_scope(clean_ig, s) or (is_dir_entry and in_scope(s, clean_ig))
    ]
    if not overlapping:
        return True
    for scope in overlapping:
        clean_scope = scope.rstrip("/")
        if clean_ig == clean_scope or not in_scope(clean_ig, scope):
            return False
        sub_rel = clean_ig if clean_scope == "." else clean_ig[len(clean_scope) + 1:]
        parts = PurePosixPath(sub_rel).parts
        if not parts:
            return False
        has_artifact_dir = any(
            part in _IGNORED_ARTIFACT_DIRS or part.endswith(".egg-info")
            for part in (parts if is_dir_entry else parts[:-1])
        )
        leaf = parts[-1]
        is_artifact_leaf = (
            not is_dir_entry
            and (leaf in _IGNORED_ARTIFACT_FILES or leaf.lower().endswith(_IGNORED_ARTIFACT_SUFFIXES))
        )
        if not (has_artifact_dir or is_artifact_leaf):
            return False
    return True


def _verify_baseline_ancestry(repo, baseline, head, entry):
    if entry is None and baseline.lower() == head.lower():
        return
    ancestry = entry.setdefault("ancestry", {}) if entry is not None else None
    if ancestry is not None and baseline in ancestry:
        if ancestry[baseline] is not None:
            raise EvidenceError(ancestry[baseline])
        return
    try:
        try:
            git(repo, "rev-parse", "--verify", f"{baseline}^{{commit}}")
        except EvidenceError as error:
            reason = (
                BASELINE_SHALLOW_UNAVAILABLE_REASON
                if _is_shallow_repo(repo, entry)
                else BASELINE_UNAVAILABLE_REASON
            )
            raise EvidenceError(reason) from error
        if baseline.lower() != head.lower():
            try:
                git(repo, "merge-base", "--is-ancestor", baseline, head)
            except EvidenceError as error:
                reason = (
                    BASELINE_SHALLOW_NON_ANCESTOR_REASON
                    if _is_shallow_repo(repo, entry)
                    else BASELINE_NON_ANCESTOR_REASON
                )
                raise EvidenceError(reason) from error
    except EvidenceError as error:
        if ancestry is not None:
            ancestry[baseline] = str(error)
        raise
    if ancestry is not None:
        ancestry[baseline] = None


def compare_sources(repo, paths, baseline, *, repo_cache=None):
    entry = repo_cache.setdefault(repo, {}) if repo_cache is not None else None
    v2_items = None
    if entry is not None:
        if "start_head" in entry:
            head = entry["start_head"]
        else:
            head = git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
            entry["start_head"] = head
    else:
        try:
            raw_status = git(
                repo,
                "status",
                "--porcelain=v2",
                "--branch",
                "--no-renames",
                "-uall",
                "--ignored=traditional",
                "-z",
                "--",
                *paths,
            )
        except EvidenceError:
            try:
                all_idx = paths_from(git(repo, "ls-files", "--stage", "-v", "-z"))
            except EvidenceError:
                all_idx = []
            sub_hit = _detect_submodule_overlap(all_idx, paths)
            if sub_hit is not None:
                raise EvidenceError(_submodule_reason(sub_hit)) from None
            raise
        head, v2_ignored, v2_items = _parse_porcelain_v2_branch(raw_status)
    if baseline is None:
        baseline = head
    _verify_baseline_ancestry(repo, baseline, head, entry)
    if entry is not None:
        if "index_flags" not in entry:
            entry["index_flags"] = paths_from(git(repo, "ls-files", "--stage", "-v", "-z"))
        sub_hit = _detect_submodule_overlap(entry["index_flags"], paths)
        if sub_hit is not None:
            raise EvidenceError(_submodule_reason(sub_hit))
        index = [rec for rec in entry["index_flags"] if any(in_scope(rec.split("\t", 1)[1], s) for s in paths)]
    else:
        index = paths_from(git(repo, "ls-files", "--stage", "-v", "-z", "--", *paths))
    indexed_paths = []
    flagged_index = False
    for record in index:
        meta, indexed_path = record.split("\t", 1)
        indexed_paths.append(indexed_path)
        tag, mode, _, stage = meta.split()
        if mode == "160000":
            raise EvidenceError(_submodule_reason(indexed_path))
        if mode == "120000" or stage != "0":
            raise EvidenceError("symlink, submodule or unresolved index conflict in scope")
        if tag.islower() or tag == "S":
            flagged_index = True
    if entry is not None:
        if "status_records" not in entry:
            entry["status_records"] = paths_from(
                git(repo, "status", "--porcelain=v1", "--no-renames", "-uall", "--ignored=traditional", "-z")
            )
        status_items = []
        ignored_hit = False
        for rec in entry["status_records"]:
            xy, rel = rec[:2], rec[3:]
            if xy == "!!":
                if not _is_benign_ignored_in_scope(rel, paths):
                    ignored_hit = True
            elif any(in_scope(rel, s) for s in paths):
                status_items.append((xy, rel))
    else:
        ignored_hit = any(not _is_benign_ignored_in_scope(rel, paths) for rel in v2_ignored)
        status_items = v2_items
    has_staged = any(xy[0] not in (" ", "?", "!") for xy, _ in status_items)
    if baseline.lower() == head.lower() and not has_staged:
        baseline_paths = list(indexed_paths)
    else:
        if entry is not None:
            trees = entry.setdefault("trees", {})
            if baseline not in trees:
                trees[baseline] = paths_from(git(repo, "ls-tree", "-r", "-z", baseline))
            sub_hit = _detect_submodule_overlap(trees[baseline], paths)
            if sub_hit is not None:
                raise EvidenceError(_submodule_reason(sub_hit))
            tree = [rec for rec in trees[baseline] if any(in_scope(rec.split("\t", 1)[1], s) for s in paths)]
        else:
            tree = paths_from(git(repo, "ls-tree", "-r", "-z", baseline, "--", *paths))
        baseline_paths = []
        for record in tree:
            meta, path = record.split("\t", 1)
            mode = meta.split()[0]
            if mode == "160000":
                raise EvidenceError(_submodule_reason(path))
            if mode == "120000":
                raise EvidenceError("symlink or submodule in baseline scope is unsupported")
            baseline_paths.append(path)
    for scope in paths:
        if not (repo / scope).exists() and not any(in_scope(path, scope) for path in baseline_paths):
            if entry is None:
                sub_hit = _detect_submodule_overlap(paths_from(git(repo, "ls-files", "--stage", "-z")), [scope])
                if sub_hit is not None:
                    raise EvidenceError(_submodule_reason(sub_hit))
            raise EvidenceError(f"source scope absent from baseline and working tree: {scope!r}")
    if flagged_index:
        raise EvidenceError("assume-unchanged or skip-worktree source cannot be verified")
    affected = {}
    if baseline != head:
        for path in paths_from(git(repo, "log", "--no-renames", "--format=", "--name-only", "-z", "--full-history", "-m",
                                   f"{baseline}..{head}", "--", *paths)):
            affected.setdefault(path, set()).add("committed")
    for xy, path in status_items:
        if xy == "??":
            affected.setdefault(path, set()).add("untracked")
        else:
            if xy[0] not in (" ", "?", "!"):
                affected.setdefault(path, set()).add("staged")
            if xy[1] not in (" ", "?", "!"):
                affected.setdefault(path, set()).add("unstaged")
    for path in affected:
        target = repo / path
        if has_symlink_ancestor(target, repo):
            raise EvidenceError(f"symlinked changed source cannot be verified: {path!r}")
    known_paths = baseline_paths + indexed_paths + list(affected)
    for scope in paths:
        if not any(in_scope(path, scope) for path in known_paths):
            if entry is None:
                sub_hit = _detect_submodule_overlap(paths_from(git(repo, "ls-files", "--stage", "-z")), [scope])
                if sub_hit is not None:
                    raise EvidenceError(_submodule_reason(sub_hit))
            raise EvidenceError(f"no Git-visible source evidence for scope: {scope!r}")
    if ignored_hit:
        raise EvidenceError("ignored files in declared scope are not covered by Git comparison")
    if entry is None:
        if git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip() != head:
            raise EvidenceError(HEAD_DRIFT_REASON)
    return head, [{"path": path, "changes": sorted(kinds)} for path, kinds in sorted(affected.items())]


def finalize_repo_cache(repo_cache, results):
    drifted = set()
    for repo, entry in repo_cache.items():
        start_head = entry.get("start_head")
        if start_head is None:
            continue
        try:
            end_head = git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
        except (OSError, ValueError, subprocess.TimeoutExpired):
            end_head = None
        if end_head != start_head:
            drifted.add(str(repo))
    if not drifted:
        return
    for result in results:
        if result.get("repository") in drifted and result.get("state") != "cannot_verify":
            result["state"] = "cannot_verify"
            result["reasons"] = [HEAD_DRIFT_REASON]
            result["affected_paths"] = []
            result.pop("head", None)
        if "sources" in result:
            note_drifted = False
            for sub in result["sources"]:
                if sub.get("repository") in drifted:
                    note_drifted = True
                    if sub.get("state") != "cannot_verify":
                        sub["state"] = "cannot_verify"
                        sub["reasons"] = [HEAD_DRIFT_REASON]
                        sub["affected_paths"] = []
                        sub.pop("head", None)
            if note_drifted:
                if result.get("state") != "cannot_verify":
                    result["state"] = "cannot_verify"
                    result["reasons"] = [HEAD_DRIFT_REASON]
                    result["affected_paths"] = []
                    result.pop("head", None)
                elif HEAD_DRIFT_REASON not in result.get("reasons", []):
                    result.setdefault("reasons", []).append(HEAD_DRIFT_REASON)


def _check_source_entry(config, entry, repo_cache, *, skip_git=False, toplevel_cache=None):
    repo_id = entry["repo"]
    baseline = entry.get("commit")
    verified = entry.get("verified_on")
    sub = {
        "repo": repo_id,
        "repository": None,
        "state": "cannot_verify",
        "reasons": [],
        "source_paths": _safe_paths_preview(entry.get("paths")) if skip_git else [],
        "source_commit": baseline if isinstance(baseline, str) else None,
        "verified_on": str(verified) if verified is not None else None,
        "affected_paths": [],
    }
    if skip_git:
        sub["reasons"] = ["skipped by targeted repository filter"]
        return sub
    try:
        if repo_id in config.get("unmapped_repos", []):
            sub["source_paths"] = _safe_paths_preview(entry.get("paths"))
            raise EvidenceError(unmapped_repo_message(repo_id))
        if repo_id not in config["repos"]:
            raise EvidenceError(f"repo id {repo_id!r} is not configured")
        repo = Path(config["repos"][repo_id]).resolve()
        sub["repository"] = str(repo)
        if not repo.is_dir():
            raise ValueError("mapped repository directory is missing or inaccessible")
        paths = _resolve_repo_paths(entry.get("paths"), repo, field_name="paths")
        sub["source_paths"] = paths
        _validate_baseline(baseline, verified, commit_key="commit")
        _check_repo_cached(repo, repo_cache, toplevel_cache=toplevel_cache)
        head, affected = compare_sources(repo, paths, baseline, repo_cache=repo_cache)
        sub.update(head=head, affected_paths=affected)
        if affected:
            sub.update(
                state="review_needed",
                reasons=["declared sources changed; inspect semantic impact before relying on the note"],
            )
        else:
            sub.update(
                state="no_tracked_source_change_detected",
                reasons=["no Git change detected within declared sources; not a correctness guarantee"],
            )
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        sub["reasons"] = [str(error)]
    return sub


def _check_multi_repo_note(config, data, result, repo_cache, *, only_repo=None, toplevel_cache=None):
    raw_sources = data.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise EvidenceError("sources must be a non-empty list")
    seen_repos = set()
    for entry in raw_sources:
        if not isinstance(entry, dict):
            raise EvidenceError("each entry in sources must be a mapping")
        repo_id = entry.get("repo")
        if not isinstance(repo_id, str) or not repo_id.strip():
            raise EvidenceError("each entry in sources needs a non-empty repo id")
        if repo_id in seen_repos:
            raise EvidenceError(f"duplicate repository {repo_id!r} in sources")
        seen_repos.add(repo_id)
    sub_results = [
        _check_source_entry(
            config,
            entry,
            repo_cache,
            skip_git=(only_repo is False or (isinstance(only_repo, str) and entry["repo"] != only_repo)),
            toplevel_cache=toplevel_cache,
        )
        for entry in raw_sources
    ]
    combined_affected = sorted(
        (
            {"repo": sub["repo"], "path": item["path"], "changes": item["changes"]}
            for sub in sub_results
            for item in sub["affected_paths"]
        ),
        key=lambda item: (item["repo"], item["path"]),
    )
    result["sources"] = sub_results
    result["repos"] = sorted(seen_repos)
    result["affected_paths"] = combined_affected
    review_subs = [sub for sub in sub_results if sub["state"] == "review_needed"]
    unverifiable_subs = [sub for sub in sub_results if sub["state"] == "cannot_verify"]
    if review_subs:
        changed_repos = ", ".join(sub["repo"] for sub in review_subs)
        reasons = [f"declared sources changed in {changed_repos}; inspect semantic impact before relying on the note"]
        if unverifiable_subs:
            details = "; ".join(f"{sub['repo']}: {'; '.join(sub['reasons'])}" for sub in unverifiable_subs)
            reasons.append(f"additional repositories cannot be verified ({details})")
        result.update(state="review_needed", reasons=reasons)
    elif unverifiable_subs:
        result.update(
            state="cannot_verify",
            reasons=[f"{sub['repo']}: {'; '.join(sub['reasons'])}" for sub in unverifiable_subs],
        )
    else:
        result.update(
            state="no_tracked_source_change_detected",
            reasons=["no Git change detected within declared sources across all repositories; not a correctness guarantee"],
        )


def check_note(config, note, *, repo_cache=None, only_repo=None, toplevel_cache=None):
    result = {"note": str(note), "state": "cannot_verify", "reasons": [], "affected_paths": []}
    try:
        if is_link(note):
            raise EvidenceError("symlinked notes are not inspected")
        data = read_frontmatter(note, raw_string_keys=("source_commit", "commit"))
        kind = data.get("type")
        if kind == "written":
            return None, {"note": str(note), "reason": "written note; no source-expiry rule"}
        if kind == "savepoint":
            return None, {"note": str(note), "reason": "savepoint note; no source-expiry rule"}
        if kind == "wisdom" and data.get("source_paths") is None and data.get("sources") is None:
            return None, {"note": str(note), "reason": "wisdom note; no source-expiry rule"}
        if kind not in ("compiled", "project", "wisdom"):
            raise EvidenceError("type must be compiled, project, written, savepoint or wisdom")
        if "sources" in data:
            if "source_paths" in data or "source_commit" in data:
                raise EvidenceError("cannot mix multi-repo 'sources' with single-repo 'source_paths' or 'source_commit'")
            if kind == "project":
                raise EvidenceError("project cards must use single-repo source_paths, not multi-repo sources")
            _check_multi_repo_note(config, data, result, repo_cache, only_repo=only_repo, toplevel_cache=toplevel_cache)
            return result, None
        if kind == "project" and data.get("source_paths") == [] and data.get("source_commit") is None and data.get("verified_on") is None:
            return None, {"note": str(note), "reason": "navigation-only project card; no source claims checked"}
        repo_id = data.get("repo")
        if not isinstance(repo_id, str) or not repo_id.strip():
            raise EvidenceError("repo id is missing or not configured")
        if repo_id in config.get("unmapped_repos", []):
            result["repo"] = repo_id
            raise EvidenceError(unmapped_repo_message(repo_id))
        if repo_id not in config["repos"]:
            raise EvidenceError("repo id is missing or not configured")
        repo = Path(config["repos"][repo_id]).resolve()
        result.update(repo=repo_id, repository=str(repo))
        if not repo.is_dir():
            raise ValueError("mapped repository directory is missing or inaccessible")
        paths = source_paths(data, repo)
        baseline = data.get("source_commit")
        verified = data.get("verified_on")
        result.update(
            source_paths=paths,
            source_commit=baseline if isinstance(baseline, str) else None,
            verified_on=str(verified) if verified is not None else None,
        )
        _validate_baseline(baseline, verified, commit_key="source_commit")
        _check_repo_cached(repo, repo_cache, toplevel_cache=toplevel_cache)
        head, affected = compare_sources(repo, paths, baseline, repo_cache=repo_cache)
        result.update(head=head, affected_paths=affected)
        if affected:
            result.update(state="review_needed", reasons=["declared sources changed; inspect semantic impact before relying on the note"])
        else:
            result.update(state="no_tracked_source_change_detected", reasons=["no Git change detected within declared sources; not a correctness guarantee"])
    except (OSError, ValueError, yaml.YAMLError, subprocess.TimeoutExpired) as error:
        result["reasons"] = [str(error)]
    return result, None


def note_repo_ids(meta: dict | None, *, note_path: Path | None = None, projects_root: Path | None = None) -> set[str]:
    declared: set[str] = set()
    if isinstance(meta, dict):
        repo_value = meta.get("repo")
        if isinstance(repo_value, str) and repo_value.strip():
            declared.add(repo_value)
        raw_sources = meta.get("sources")
        if isinstance(raw_sources, list):
            for item in raw_sources:
                if isinstance(item, dict):
                    item_repo = item.get("repo")
                    if isinstance(item_repo, str) and item_repo.strip():
                        declared.add(item_repo)
    if declared:
        return declared
    if note_path is not None and projects_root is not None:
        n_path = Path(os.path.abspath(note_path))
        p_root = Path(os.path.abspath(projects_root))
        if not is_link(p_root):
            p_root = p_root.resolve()
        if not has_user_link(n_path):
            n_path = n_path.resolve()
        if n_path.is_relative_to(p_root):
            parts = n_path.relative_to(p_root).parts
            if len(parts) >= 2:
                return {parts[0]}
    return set()


def _canonical_note_path(note) -> tuple[str, Path]:
    norm = Path(os.path.normpath(os.path.abspath(note)))
    canon = norm.resolve() if (not is_link(norm) and not has_user_link(norm)) else norm
    return os.path.normcase(str(canon)), canon


def _select_notes(config, explicit_notes, projects_path, repo_filter):
    selected = []
    seen = set()
    for note in explicit_notes:
        key, canon = _canonical_note_path(note)
        if key not in seen:
            seen.add(key)
            selected.append(canon)
    projects = None
    if projects_path is not None:
        projects_raw = Path(projects_path).expanduser()
        if is_link(projects_raw):
            raise ValueError("symlinked projects directory is not inspected")
        projects = projects_raw.resolve()
        if not projects.is_dir():
            raise ValueError("projects directory is missing or inaccessible")
        for folder in (projects, sibling_wisdom(projects)):
            if folder is None:
                continue
            for note in iter_markdown_notes(folder):
                key, canon = _canonical_note_path(note)
                if key not in seen:
                    seen.add(key)
                    selected.append(canon)
    if not selected and projects_path is None:
        raise ValueError("provide one or more note paths or --projects")
    if repo_filter is None:
        return selected
    known_repos = set(config["repos"]) | set(config.get("declared_repos", {}))
    if repo_filter not in known_repos:
        raise ValueError(f"repository id {repo_filter!r} is not configured")
    filtered = []
    for note in selected:
        frontmatter = None
        if not is_link(note):
            try:
                frontmatter = read_frontmatter(note, raw_string_keys=("source_commit", "commit"))
            except (OSError, ValueError, yaml.YAMLError):
                frontmatter = None
        if repo_filter in note_repo_ids(frontmatter, note_path=note, projects_root=projects):
            filtered.append(note)
    return filtered


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Read-only source-change check for explicitly selected notes")
    parser.add_argument("config")
    parser.add_argument("notes", type=Path, nargs="*")
    parser.add_argument("--machines", default=None, help="Optional machines.toml mapping file for brain.toml")
    parser.add_argument("--projects", type=Path, help="Project-note folder to inspect")
    parser.add_argument("--repo", help="Check only notes for this repository id from the configuration")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config, machines_path=args.machines)
        notes = _select_notes(config, args.notes, args.projects, args.repo)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"Cannot read configuration: {error}", file=sys.stderr)
        return 2
    repo_cache = {}
    report = {"checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "results": [], "skipped": []}
    for note in notes:
        result, skipped = check_note(config, note, repo_cache=repo_cache)
        report["results" if result is not None else "skipped"].append(result if result is not None else skipped)
    finalize_repo_cache(repo_cache, report["results"])
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return int(any(item["state"] != "no_tracked_source_change_detected" for item in report["results"]))


if __name__ == "__main__":
    sys.exit(main())
