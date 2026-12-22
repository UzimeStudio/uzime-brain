import argparse
from bisect import bisect_left
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath

import yaml

_PRODUCT_DIR = str(Path(__file__).resolve().parents[2])
if _PRODUCT_DIR not in sys.path:
    sys.path.insert(0, _PRODUCT_DIR)
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
_SELF_MOD = sys.modules.get(__name__)
if _SELF_MOD is not None and __name__ in ("sources", "core.scripts.sources"):
    sys.modules.setdefault("sources", _SELF_MOD)
    sys.modules.setdefault("core.scripts.sources", _SELF_MOD)
for _sib in ("_common", "config"):
    _loaded = sys.modules.get(_sib)
    if (
        _loaded is not None
        and f"core.scripts.{_sib}" not in sys.modules
        and getattr(_loaded, "__file__", None)
        and Path(_loaded.__file__).resolve().parent == Path(_SCRIPTS_DIR)
    ):
        sys.modules[f"core.scripts.{_sib}"] = _loaded

from core.scripts._common import (  # noqa: E402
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
from core.scripts.config import load_config  # noqa: E402

for _sib in ("_common", "config"):
    if f"core.scripts.{_sib}" in sys.modules:
        sys.modules.setdefault(_sib, sys.modules[f"core.scripts.{_sib}"])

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
_DAG_BATCH_LIMIT = 4096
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


def _build_path_index(paths_iter):
    file_set = set()
    dir_prefix_set = set()
    for path in paths_iter:
        file_set.add(path)
        slash = path.rfind("/")
        while slash > 0:
            prefix = path[:slash]
            if prefix in dir_prefix_set:
                break
            dir_prefix_set.add(prefix)
            slash = path.rfind("/", 0, slash)
    if file_set:
        dir_prefix_set.add(".")
    return {
        "file_set": file_set,
        "dir_prefix_set": dir_prefix_set,
        "sorted_paths": sorted(file_set),
    }


def _scope_has_any(path_index, scope: str) -> bool:
    if scope == ".":
        return bool(path_index["file_set"])
    clean = scope.rstrip("/")
    return clean in path_index["file_set"] or clean in path_index["dir_prefix_set"]


def _scope_paths(path_index, scopes: list[str]) -> list[str]:
    if "." in scopes:
        return list(path_index["sorted_paths"])
    file_set = path_index["file_set"]
    dir_set = path_index["dir_prefix_set"]
    sorted_paths = path_index["sorted_paths"]
    matched = set()
    for raw in scopes:
        clean = raw.rstrip("/")
        if clean in file_set:
            matched.add(clean)
        if clean in dir_set:
            lo = bisect_left(sorted_paths, clean + "/")
            hi = bisect_left(sorted_paths, clean + "0")
            matched.update(sorted_paths[lo:hi])
    return sorted(matched)


def _parse_ls_files_index(raw_bytes):
    records = paths_from(raw_bytes)
    all_paths = []
    submodules = []
    bad_modes_or_stages = []
    flagged = []
    for record in records:
        meta, indexed_path = record.split("\t", 1)
        all_paths.append(indexed_path)
        tag, mode, _, stage = meta.split()
        if mode == "160000":
            submodules.append(indexed_path)
        elif mode == "120000" or stage != "0":
            bad_modes_or_stages.append(indexed_path)
        if tag.islower() or tag == "S":
            flagged.append(indexed_path)
    idx = _build_path_index(all_paths)
    idx.update(
        submodules=submodules,
        bad_modes_or_stages=bad_modes_or_stages,
        flagged=flagged,
    )
    return idx


def _parse_ls_tree_index(raw_bytes):
    records = paths_from(raw_bytes)
    all_paths = []
    submodules = []
    symlinks = []
    for record in records:
        meta, path = record.split("\t", 1)
        mode = meta.split()[0]
        if mode == "160000":
            submodules.append(path)
        elif mode == "120000":
            symlinks.append(path)
        all_paths.append(path)
    idx = _build_path_index(all_paths)
    idx.update(submodules=submodules, symlinks=symlinks)
    return idx


def _get_tree_data(repo, commit_sha, entry):
    trees = entry.setdefault("trees", {})
    key = commit_sha.lower()
    if key not in trees:
        trees[key] = _parse_ls_tree_index(git(repo, "ls-tree", "-r", "-z", commit_sha))
    return trees[key]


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


def _parse_porcelain_v2_branch(raw_bytes, scopes=None):
    records = paths_from(raw_bytes)
    head = None
    ignored_paths = []
    status_items = []
    idx = 0
    while idx < len(records):
        rec = records[idx]
        idx += 1
        if rec.startswith("# branch.oid "):
            oid = rec[13:].strip()
            if COMMIT_RE.fullmatch(oid):
                head = oid
        elif rec.startswith("# "):
            continue
        elif rec.startswith("! "):
            ignored_paths.append(rec[2:])
        elif rec.startswith("? "):
            rel = rec[2:]
            if scopes is None or any(in_scope(rel, s) for s in scopes):
                status_items.append(("??", rel, None))
        elif rec.startswith("1 "):
            parts = rec.split(" ", 8)
            xy_raw = parts[1]
            x_ch = " " if xy_raw[0] == "." else xy_raw[0]
            y_ch = " " if xy_raw[1] == "." else xy_raw[1]
            rel = parts[8]
            if scopes is None or any(in_scope(rel, s) for s in scopes):
                status_items.append((x_ch + y_ch, rel, None))
        elif rec.startswith("2 "):
            parts = rec.split(" ", 9)
            xy_raw = parts[1]
            x_ch = " " if xy_raw[0] == "." else xy_raw[0]
            y_ch = " " if xy_raw[1] == "." else xy_raw[1]
            new_rel = parts[9]
            old_rel = records[idx] if idx < len(records) else ""
            idx += 1
            if scopes is None or any(in_scope(new_rel, s) or in_scope(old_rel, s) for s in scopes):
                status_items.append((x_ch + y_ch, new_rel, old_rel))
        elif rec.startswith("u "):
            parts = rec.split(" ", 10)
            rel = parts[10] if len(parts) > 10 else ""
            if scopes is None or not rel or any(in_scope(rel, s) for s in scopes):
                raise EvidenceError("symlink, submodule or unresolved index conflict in scope")
    if head is None:
        raise EvidenceError("Git evidence unavailable: rev-parse")
    return head, ignored_paths, status_items


def _parse_porcelain_v1_records(raw_bytes):
    records = paths_from(raw_bytes)
    parsed = []
    idx = 0
    while idx < len(records):
        rec = records[idx]
        idx += 1
        xy, rel = rec[:2], rec[3:]
        if xy != "!!" and xy[0] in ("R", "C") and idx < len(records):
            old_rel = records[idx]
            idx += 1
            parsed.append((xy, rel, old_rel))
        else:
            parsed.append((xy, rel, None))
    return parsed


def _parse_dag_raw_log(raw_bytes):
    tokens = raw_bytes.split(b"\0")
    order = []
    seen_order = set()
    parents = {}
    commit_ops = {}
    current_sha = None
    idx = 0
    total = len(tokens)
    while idx < total:
        raw_tok = tokens[idx]
        idx += 1
        if not raw_tok:
            continue
        stripped = raw_tok.lstrip(b"\r\n")
        if not stripped:
            continue
        if stripped.startswith(b"COMMIT:"):
            header = stripped[7:].rstrip(b"\r\n").decode("ascii", errors="replace")
            sha_raw, _, par_raw = header.partition("|")
            sha = sha_raw.strip().lower()
            if not sha:
                continue
            current_sha = sha
            if sha not in seen_order:
                seen_order.add(sha)
                order.append(sha)
            if sha not in parents:
                parents[sha] = tuple(p.lower() for p in par_raw.split() if p)
            commit_ops.setdefault(sha, [])
        elif stripped.startswith(b":") and current_sha is not None:
            meta = stripped[1:].decode("ascii", errors="replace").split()
            if len(meta) < 5 or idx >= total:
                continue
            old_mode, new_mode, status_token = meta[0], meta[1], meta[4]
            kind = status_token[0]
            p1 = os.fsdecode(tokens[idx])
            idx += 1
            p2 = None
            if kind in ("R", "C") and idx < total:
                p2 = os.fsdecode(tokens[idx])
                idx += 1
            commit_ops[current_sha].append((kind, old_mode, new_mode, p1, p2))
    complete = all(p in parents for plist in parents.values() for p in plist)
    return {
        "order": order,
        "parents": parents,
        "commit_ops": commit_ops,
        "complete": complete,
    }


def _summarize_commit_ops(chronological_shas, commit_ops):
    committed_paths = set()
    old_existing_paths = set()
    added_paths = set()
    old_submodules = set()
    old_symlinks = set()
    origin_of = {}
    dest_of = {}
    for sha in chronological_shas:
        for kind, old_mode, _, p1, p2 in commit_ops.get(sha, ()):
            if old_mode == "160000":
                old_submodules.add(p1)
            elif old_mode == "120000":
                old_symlinks.add(p1)
            if kind == "R" and p2 is not None:
                committed_paths.add(p1)
                committed_paths.add(p2)
                if old_mode != "000000":
                    old_existing_paths.add(p1)
                added_paths.add(p2)
                orig = origin_of.pop(p1, p1)
                if orig == p2:
                    dest_of.pop(orig, None)
                else:
                    origin_of[p2] = orig
                    dest_of[orig] = p2
            else:
                target_path = p2 if (kind == "C" and p2 is not None) else p1
                committed_paths.add(target_path)
                if old_mode == "000000" or kind == "C":
                    added_paths.add(target_path)
                else:
                    old_existing_paths.add(p1)
                if kind == "D":
                    orig = origin_of.pop(p1, None)
                    if orig is not None:
                        dest_of.pop(orig, None)
    return {
        "committed_index": _build_path_index(committed_paths),
        "old_existing_index": _build_path_index(old_existing_paths),
        "added_paths": added_paths,
        "old_submodules": old_submodules,
        "old_symlinks": old_symlinks,
        "origin_of": origin_of,
        "dest_of": dest_of,
    }


def _get_repo_dag(repo, head, entry):
    if "dag" in entry:
        return entry["dag"]
    raw = git(
        repo,
        "log",
        f"-n{_DAG_BATCH_LIMIT}",
        "--always",
        "--root",
        "-m",
        "--full-history",
        "--find-renames",
        "--raw",
        "--no-abbrev",
        "-z",
        "--format=%x00COMMIT:%H|%P",
        head,
    )
    dag = _parse_dag_raw_log(raw)
    entry["dag"] = dag
    entry.setdefault("ancestry", {})[head.lower()] = None
    return dag


def _ensure_dag_covers_ancestor(repo, head, base_lc, entry, dag):
    if base_lc in dag["parents"]:
        return True
    if dag["complete"]:
        return False
    if "full_parents" not in entry:
        raw_rev = git(repo, "rev-list", "--parents", head).decode("ascii", errors="replace")
        full_parents = {}
        full_order = []
        for line in raw_rev.splitlines():
            parts = line.strip().lower().split()
            if parts:
                full_order.append(parts[0])
                full_parents[parts[0]] = tuple(parts[1:])
        entry["full_parents"] = full_parents
        entry["full_order"] = full_order
    if base_lc not in entry["full_parents"]:
        return False
    raw_ext = git(
        repo,
        "log",
        "--always",
        "--root",
        "-m",
        "--full-history",
        "--find-renames",
        "--raw",
        "--no-abbrev",
        "-z",
        "--format=%x00COMMIT:%H|%P",
        f"{base_lc}..{head}",
    )
    ext = _parse_dag_raw_log(raw_ext)
    seen = set(dag["order"])
    for sha in ext["order"]:
        if sha not in seen:
            seen.add(sha)
            dag["order"].append(sha)
    dag["parents"].update(ext["parents"])
    dag["parents"].setdefault(base_lc, entry["full_parents"][base_lc])
    for sha, ops in ext["commit_ops"].items():
        if sha not in dag["commit_ops"]:
            dag["commit_ops"][sha] = ops
    return True


def _get_dag_range_info(repo, head, base_lc, entry):
    range_cache = entry.setdefault("range_cache", {})
    if base_lc in range_cache:
        return range_cache[base_lc]
    dag = _get_repo_dag(repo, head, entry)
    parents_map = entry.get("full_parents", dag["parents"])
    excluded = {base_lc}
    stack = [base_lc]
    while stack:
        cur = stack.pop()
        for par in parents_map.get(cur, ()):
            if par not in excluded:
                excluded.add(par)
                stack.append(par)
    in_range = [sha for sha in dag["order"] if sha not in excluded]
    info = _summarize_commit_ops(reversed(in_range), dag["commit_ops"])
    range_cache[base_lc] = info
    return info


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


def _detect_submodule_path_overlap(submodules, paths) -> str | None:
    for sub_path in submodules:
        if any(in_scope(sub_path, s) or in_scope(s, sub_path) for s in paths):
            return sub_path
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
    base_lc = baseline.lower()
    head_lc = head.lower()
    if entry is None:
        if base_lc == head_lc:
            return
        try:
            git(repo, "rev-parse", "--verify", f"{baseline}^{{commit}}")
        except EvidenceError as error:
            reason = (
                BASELINE_SHALLOW_UNAVAILABLE_REASON
                if _is_shallow_repo(repo, None)
                else BASELINE_UNAVAILABLE_REASON
            )
            raise EvidenceError(reason) from error
        try:
            git(repo, "merge-base", "--is-ancestor", baseline, head)
        except EvidenceError as error:
            reason = (
                BASELINE_SHALLOW_NON_ANCESTOR_REASON
                if _is_shallow_repo(repo, None)
                else BASELINE_NON_ANCESTOR_REASON
            )
            raise EvidenceError(reason) from error
        return

    ancestry = entry.setdefault("ancestry", {})
    if base_lc in ancestry:
        if ancestry[base_lc] is not None:
            raise EvidenceError(ancestry[base_lc])
        return
    try:
        if base_lc == head_lc:
            git(repo, "rev-parse", "--verify", f"{baseline}^{{commit}}")
            ancestry[base_lc] = None
            return
        dag = _get_repo_dag(repo, head, entry)
        if _ensure_dag_covers_ancestor(repo, head, base_lc, entry, dag):
            ancestry[base_lc] = None
            return
        try:
            git(repo, "rev-parse", "--verify", f"{baseline}^{{commit}}")
        except EvidenceError as error:
            reason = (
                BASELINE_SHALLOW_UNAVAILABLE_REASON
                if _is_shallow_repo(repo, entry)
                else BASELINE_UNAVAILABLE_REASON
            )
            raise EvidenceError(reason) from error
        reason = (
            BASELINE_SHALLOW_NON_ANCESTOR_REASON
            if _is_shallow_repo(repo, entry)
            else BASELINE_NON_ANCESTOR_REASON
        )
        raise EvidenceError(reason)
    except EvidenceError as error:
        ancestry[base_lc] = str(error)
        raise


def _apply_status_and_renames(paths, status_items, affected, origin_of, dest_of):
    for xy, path, old_path in status_items:
        if xy == "??":
            if any(in_scope(path, s) for s in paths):
                affected.setdefault(path, set()).add("untracked")
        elif old_path is not None and xy[0] == "R":
            orig = origin_of.pop(old_path, old_path)
            if orig == path:
                dest_of.pop(orig, None)
            else:
                origin_of[path] = orig
                dest_of[orig] = path
            if any(in_scope(old_path, s) for s in paths):
                affected.setdefault(old_path, set()).add("staged")
            if any(in_scope(path, s) for s in paths):
                affected.setdefault(path, set()).add("staged")
                if xy[1] not in (" ", "?", "!"):
                    affected.setdefault(path, set()).add("unstaged")
        else:
            if xy[0] == "D":
                orig = origin_of.pop(path, None)
                if orig is not None:
                    dest_of.pop(orig, None)
            if any(in_scope(path, s) for s in paths):
                if xy[0] not in (" ", "?", "!"):
                    affected.setdefault(path, set()).add("staged")
                if xy[1] not in (" ", "?", "!"):
                    affected.setdefault(path, set()).add("unstaged")


def _format_affected_items(affected, dest_of):
    renamed_from_map = {dst: src for src, dst in dest_of.items()}
    items = []
    for path, kinds in sorted(affected.items()):
        rec = {"path": path, "changes": sorted(kinds)}
        if path in dest_of:
            rec["renamed_to"] = dest_of[path]
        if path in renamed_from_map:
            rec["renamed_from"] = renamed_from_map[path]
        items.append(rec)
    return items


def _compare_sources_cached(repo, paths, baseline, entry):
    if "start_head" in entry:
        head = entry["start_head"]
    else:
        head = git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
        entry["start_head"] = head
    if baseline is None:
        baseline = head
    base_lc = baseline.lower()
    head_lc = head.lower()
    _verify_baseline_ancestry(repo, baseline, head, entry)

    if "index_data" not in entry:
        entry["index_data"] = _parse_ls_files_index(git(repo, "ls-files", "--stage", "-v", "-z"))
    index_data = entry["index_data"]
    sub_hit = _detect_submodule_path_overlap(index_data["submodules"], paths)
    if sub_hit is not None:
        raise EvidenceError(_submodule_reason(sub_hit))
    if any(any(in_scope(bp, s) for s in paths) for bp in index_data["bad_modes_or_stages"]):
        raise EvidenceError("symlink, submodule or unresolved index conflict in scope")
    flagged_index = any(any(in_scope(fp, s) for s in paths) for fp in index_data["flagged"])

    if "status_parsed" not in entry:
        entry["status_parsed"] = _parse_porcelain_v1_records(
            git(repo, "status", "--porcelain=v1", "--find-renames", "-uall", "--ignored=traditional", "-z")
        )
    status_items = []
    ignored_hit = False
    for xy, rel, old_rel in entry["status_parsed"]:
        if xy == "!!":
            if not _is_benign_ignored_in_scope(rel, paths):
                ignored_hit = True
        elif any(in_scope(rel, s) for s in paths) or (
            old_rel is not None and any(in_scope(old_rel, s) for s in paths)
        ):
            status_items.append((xy, rel, old_rel))

    has_staged = any(xy[0] not in (" ", "?", "!") for xy, _, _ in status_items)
    head_tree = _get_tree_data(repo, head, entry) if has_staged else index_data
    if has_staged:
        sub_hit = _detect_submodule_path_overlap(head_tree["submodules"], paths)
        if sub_hit is not None:
            raise EvidenceError(_submodule_reason(sub_hit))
        if any(any(in_scope(sp, s) for s in paths) for sp in head_tree["symlinks"]):
            raise EvidenceError("symlink or submodule in baseline scope is unsupported")

    range_info = None
    if base_lc != head_lc:
        range_info = _get_dag_range_info(repo, head, base_lc, entry)
        sub_hit = _detect_submodule_path_overlap(range_info["old_submodules"], paths)
        if sub_hit is not None:
            raise EvidenceError(_submodule_reason(sub_hit))
        if any(any(in_scope(sp, s) for s in paths) for sp in range_info["old_symlinks"]):
            raise EvidenceError("symlink or submodule in baseline scope is unsupported")

    for scope in paths:
        if (repo / scope).exists():
            continue
        if base_lc == head_lc:
            present_at_base = _scope_has_any(head_tree, scope)
        else:
            candidates = set(_scope_paths(head_tree, [scope])) | set(
                _scope_paths(range_info["old_existing_index"], [scope])
            )
            if not candidates:
                present_at_base = False
            elif any(p not in range_info["added_paths"] for p in candidates):
                present_at_base = True
            else:
                base_tree = _get_tree_data(repo, baseline, entry)
                present_at_base = _scope_has_any(base_tree, scope)
        if not present_at_base:
            raise EvidenceError(f"source scope absent from baseline and working tree: {scope!r}")

    if flagged_index:
        raise EvidenceError("assume-unchanged or skip-worktree source cannot be verified")

    affected = {}
    if range_info is not None:
        origin_of = dict(range_info["origin_of"])
        dest_of = dict(range_info["dest_of"])
        for committed_path in _scope_paths(range_info["committed_index"], paths):
            affected.setdefault(committed_path, set()).add("committed")
    else:
        origin_of = {}
        dest_of = {}

    _apply_status_and_renames(paths, status_items, affected, origin_of, dest_of)

    for path in affected:
        target = repo / path
        if has_symlink_ancestor(target, repo):
            raise EvidenceError(f"symlinked changed source cannot be verified: {path!r}")

    for scope in paths:
        has_known = (
            _scope_has_any(index_data, scope)
            or (has_staged and _scope_has_any(head_tree, scope))
            or (range_info is not None and _scope_has_any(range_info["committed_index"], scope))
            or any(in_scope(p, scope) for p in affected)
        )
        if not has_known:
            raise EvidenceError(f"no Git-visible source evidence for scope: {scope!r}")

    if ignored_hit:
        raise EvidenceError("ignored files in declared scope are not covered by Git comparison")

    return head, _format_affected_items(affected, dest_of)


def compare_sources(repo, paths, baseline, *, repo_cache=None):
    if repo_cache is not None:
        entry = repo_cache.setdefault(repo, {})
        return _compare_sources_cached(repo, paths, baseline, entry)

    raw_status = git(
        repo,
        "status",
        "--porcelain=v2",
        "--branch",
        "--find-renames",
        "-uall",
        "--ignored=traditional",
        "-z",
    )
    head, v2_ignored, v2_items = _parse_porcelain_v2_branch(raw_status, scopes=paths)
    if baseline is None:
        baseline = head
    _verify_baseline_ancestry(repo, baseline, head, None)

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

    ignored_hit = any(not _is_benign_ignored_in_scope(rel, paths) for rel in v2_ignored)
    status_items = v2_items
    has_staged = any(xy[0] not in (" ", "?", "!") for xy, _, _ in status_items)
    if baseline.lower() == head.lower() and not has_staged:
        baseline_paths = list(indexed_paths)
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
            sub_hit = _detect_submodule_overlap(paths_from(git(repo, "ls-files", "--stage", "-z")), [scope])
            if sub_hit is not None:
                raise EvidenceError(_submodule_reason(sub_hit))
            raise EvidenceError(f"source scope absent from baseline and working tree: {scope!r}")

    if flagged_index:
        raise EvidenceError("assume-unchanged or skip-worktree source cannot be verified")

    affected = {}
    origin_of = {}
    dest_of = {}
    if baseline.lower() != head.lower():
        raw_log = git(
            repo,
            "log",
            "--always",
            "-m",
            "--full-history",
            "--find-renames",
            "--raw",
            "--no-abbrev",
            "-z",
            "--format=%x00COMMIT:%H|%P",
            f"{baseline}..{head}",
        )
        parsed_log = _parse_dag_raw_log(raw_log)
        summary = _summarize_commit_ops(reversed(parsed_log["order"]), parsed_log["commit_ops"])
        origin_of = dict(summary["origin_of"])
        dest_of = dict(summary["dest_of"])
        for committed_path in _scope_paths(summary["committed_index"], paths):
            affected.setdefault(committed_path, set()).add("committed")

    _apply_status_and_renames(paths, status_items, affected, origin_of, dest_of)

    for path in affected:
        target = repo / path
        if has_symlink_ancestor(target, repo):
            raise EvidenceError(f"symlinked changed source cannot be verified: {path!r}")

    known_paths = baseline_paths + indexed_paths + list(affected)
    for scope in paths:
        if not any(in_scope(path, scope) for path in known_paths):
            sub_hit = _detect_submodule_overlap(paths_from(git(repo, "ls-files", "--stage", "-z")), [scope])
            if sub_hit is not None:
                raise EvidenceError(_submodule_reason(sub_hit))
            raise EvidenceError(f"no Git-visible source evidence for scope: {scope!r}")

    if ignored_hit:
        raise EvidenceError("ignored files in declared scope are not covered by Git comparison")

    if git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip() != head:
        raise EvidenceError(HEAD_DRIFT_REASON)

    return head, _format_affected_items(affected, dest_of)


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


def _merge_multi_affected_item(repo_id, item):
    merged = {"repo": repo_id, "path": item["path"], "changes": item["changes"]}
    if "renamed_to" in item:
        merged["renamed_to"] = item["renamed_to"]
    if "renamed_from" in item:
        merged["renamed_from"] = item["renamed_from"]
    return merged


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
            _merge_multi_affected_item(sub["repo"], item)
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


def check_note(config, note, *, repo_cache=None, only_repo=None, toplevel_cache=None, frontmatter=None):
    result = {"note": str(note), "state": "cannot_verify", "reasons": [], "affected_paths": []}
    try:
        if is_link(note):
            raise EvidenceError("symlinked notes are not inspected")
        if frontmatter is not None:
            if not isinstance(frontmatter, dict):
                raise EvidenceError("frontmatter must be a mapping")
            data = frontmatter
        else:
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


def _select_notes(config, explicit_notes, projects_path, repo_filter, *, _frontmatter_cache=None):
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
                if _frontmatter_cache is not None:
                    _frontmatter_cache[note] = frontmatter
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
    fm_cache = {}
    try:
        config = load_config(args.config, machines_path=args.machines)
        notes = _select_notes(config, args.notes, args.projects, args.repo, _frontmatter_cache=fm_cache)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"Cannot read configuration: {error}", file=sys.stderr)
        return 2
    repo_cache = {}
    report = {"checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "results": [], "skipped": []}
    for note in notes:
        result, skipped = check_note(config, note, repo_cache=repo_cache, frontmatter=fm_cache.get(note))
        report["results" if result is not None else "skipped"].append(result if result is not None else skipped)
    finalize_repo_cache(repo_cache, report["results"])
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return int(any(item["state"] != "no_tracked_source_change_detected" for item in report["results"]))


if __name__ == "__main__":
    sys.exit(main())
