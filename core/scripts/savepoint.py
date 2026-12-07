import argparse
import datetime
import inspect
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import (  # noqa: E402
    atomic_write,
    has_symlink_ancestor,
    is_link,
    iter_markdown_notes,
    parse_frontmatter,
    run_git,
    split_frontmatter_raw,
)
import config as brain_config  # noqa: E402

SHA_RE = re.compile(r"^[0-9a-fA-F]{4,64}$")
DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-|$)")
ISO_START_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:$|[T ])")
UTC_MIN = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
TR_MAP = str.maketrans("İIıĞğŞşÇçÖöÜü", "iiiggssccoouu")


def _norm_path(path):
    return os.path.normcase(str(Path(path).resolve()))


def _norm_recorded_folder(folder):
    raw = folder.strip()
    if not raw:
        return None
    candidate = Path(raw).expanduser()
    if candidate.is_absolute() and candidate.exists():
        try:
            return _norm_path(candidate)
        except OSError:
            pass
    return os.path.normcase(os.path.normpath(raw))


def _resolve_repo_root(project_path):
    target = Path(project_path).expanduser().resolve()
    if not target.is_dir():
        raise ValueError(f"project path is not an accessible directory: {project_path}")
    result = run_git(target, "rev-parse", "--show-toplevel", timeout=10)
    if result.returncode != 0 or not result.stdout.strip():
        raise ValueError(f"project path is not inside a Git working tree: {project_path}")
    return Path(result.stdout.strip()).resolve()


def _git_path(repo_dir, flag):
    result = run_git(repo_dir, "rev-parse", "--path-format=absolute", flag, timeout=10)
    raw = result.stdout.strip()
    if result.returncode != 0 or not raw or raw.startswith("--path-format"):
        fallback = run_git(repo_dir, "rev-parse", flag, timeout=10)
        raw = fallback.stdout.strip()
        if fallback.returncode != 0 or not raw:
            return None
        path = Path(raw)
        return (path if path.is_absolute() else Path(repo_dir).resolve() / path).resolve()
    return Path(raw).resolve()


def _locate_config(config_path, vault_path):
    if config_path is not None:
        path = Path(config_path).expanduser().resolve()
        if path.is_dir():
            for name in ("brain.toml", "vault.toml"):
                candidate = path / name
                if candidate.is_file():
                    return candidate, path
            raise ValueError(f"no brain.toml or vault.toml found in {config_path}")
        if not path.is_file():
            raise ValueError(f"config file not found: {config_path}")
        vroot = Path(vault_path).expanduser().resolve() if vault_path is not None else path.parent
        return path, vroot
    if vault_path is not None:
        vroot = Path(vault_path).expanduser().resolve()
        for name in ("brain.toml", "vault.toml"):
            candidate = vroot / name
            if candidate.is_file():
                return candidate, vroot
    return None, None


def _load_brain_config(cfg_path, machines_path=None):
    params = inspect.signature(brain_config.load_config).parameters
    if "machines_path" in params:
        return brain_config.load_config(cfg_path, machines_path=machines_path)
    return brain_config.load_config(cfg_path)


def _match_vault_repo(repo_root, common_dir, *, config_path=None, vault_path=None, machines_path=None):
    cfg_path, vroot = _locate_config(config_path, vault_path)
    if cfg_path is None:
        return None
    loaded = _load_brain_config(cfg_path, machines_path=machines_path)
    vault_root = Path(vault_path).expanduser().resolve() if vault_path is not None else Path(loaded.get("vault_root", vroot)).resolve()
    repos = loaded.get("repos", {})
    target_norm = _norm_path(repo_root)
    for repo_id in sorted(repos):
        if _norm_path(repos[repo_id]) == target_norm:
            return {"repo_id": repo_id, "vault_root": vault_root, "config": loaded, "config_path": cfg_path, "match": "exact"}
    if common_dir is not None:
        common_norm = _norm_path(common_dir)
        for repo_id in sorted(repos):
            mapped = Path(repos[repo_id])
            if not mapped.is_dir():
                continue
            mapped_common = _git_path(mapped, "--git-common-dir")
            if mapped_common is not None and _norm_path(mapped_common) == common_norm:
                return {"repo_id": repo_id, "vault_root": vault_root, "config": loaded, "config_path": cfg_path, "match": "worktree"}
    return None


def _trailing_ok(rest):
    return not rest.strip() or (rest[0] in (" ", "\t") and rest.lstrip(" \t").startswith("#"))


def _parse_scalar(raw):
    value = raw.strip()
    if not value:
        return ""
    if value[0] == "'":
        idx = 1
        while idx < len(value):
            if value[idx] == "'":
                if idx + 1 < len(value) and value[idx + 1] == "'":
                    idx += 2
                    continue
                if _trailing_ok(value[idx + 1:]):
                    return value[1:idx].replace("''", "'")
                break
            idx += 1
    elif value[0] == '"':
        idx = 1
        while idx < len(value):
            ch = value[idx]
            if ch == "\\":
                idx += 2
                continue
            if ch == '"':
                if _trailing_ok(value[idx + 1:]):
                    quoted = value[:idx + 1]
                    try:
                        decoded = json.loads(quoted)
                        return decoded if isinstance(decoded, str) else str(decoded)
                    except ValueError:
                        return value[1:idx].replace('\\"', '"').replace("\\\\", "\\")
                break
            idx += 1
    value = re.sub(r"\s+#.*$", "", value).strip()
    lowered = value.lower()
    if lowered in ("null", "~"):
        return None
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    return value


def _parse_frontmatter_stdlib(raw_yaml):
    data = {}
    current_list_key = None
    for line in raw_yaml.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if current_list_key is not None and line[:1] in (" ", "\t") and stripped.startswith("- "):
            data[current_list_key].append(_parse_scalar(stripped[2:]))
            continue
        current_list_key = None
        if line[:1] in (" ", "\t") or ":" not in line:
            continue
        key, _, rest = line.partition(":")
        key = key.strip()
        if not key:
            continue
        rest_stripped = rest.strip()
        if not rest_stripped:
            data[key] = []
            current_list_key = key
        elif rest_stripped.startswith("[") and rest_stripped.endswith("]"):
            inner = rest_stripped[1:-1].strip()
            data[key] = [_parse_scalar(part) for part in inner.split(",")] if inner else []
        else:
            data[key] = _parse_scalar(rest)
    return {k: (None if v == [] else v) for k, v in data.items()}


def _as_text(value):
    if value is None or isinstance(value, (list, dict)):
        return None
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    text = str(value).strip()
    return text or None


def _parse_iso_utc(value):
    if not value or not ISO_START_RE.match(value):
        return None
    text = value[:-1] + "+00:00" if value[-1] in ("Z", "z") else value
    try:
        dt = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def _read_savepoint_meta(path):
    text = path.read_text(encoding="utf-8-sig")
    raw_yaml, body, _ = split_frontmatter_raw(text, strict=False)
    fm = _parse_frontmatter_stdlib(raw_yaml) if raw_yaml is not None else {}
    title = _as_text(fm.get("title"))
    if title is None:
        for line in body.splitlines():
            if line.startswith("# "):
                title = line[2:].strip() or None
                break
    created = _as_text(fm.get("created"))
    updated = _as_text(fm.get("updated"))
    date_match = DATE_PREFIX_RE.match(path.name)
    parsed_dt = _parse_iso_utc(updated) or _parse_iso_utc(created) or _parse_iso_utc(date_match.group(1) if date_match else None)
    sort_ts = (1, parsed_dt) if parsed_dt is not None else (0, UTC_MIN)
    return sort_ts, {
        "path": str(path),
        "filename": path.name,
        "title": title,
        "repo": _as_text(fm.get("repo")),
        "branch": _as_text(fm.get("branch")),
        "head": _as_text(fm.get("head")),
        "folder": _as_text(fm.get("folder")),
        "client": _as_text(fm.get("client")),
        "mode": _as_text(fm.get("mode")),
        "created": created,
        "updated": updated,
        "next_goal": _as_text(fm.get("next_goal")),
    }


def _git_snapshot(repo_root, is_worktree, *, brief=False):
    sym = run_git(repo_root, "symbolic-ref", "--quiet", "--short", "HEAD", timeout=10)
    if sym.returncode == 0 and sym.stdout.strip():
        branch = sym.stdout.strip()
    else:
        abbr = run_git(repo_root, "rev-parse", "--abbrev-ref", "HEAD", timeout=10)
        branch = abbr.stdout.strip() if abbr.returncode == 0 and abbr.stdout.strip() else "HEAD"
    head_res = run_git(repo_root, "rev-parse", "--verify", "HEAD^{commit}", timeout=10)
    head = head_res.stdout.strip() if head_res.returncode == 0 and head_res.stdout.strip() else None
    short_res = run_git(repo_root, "rev-parse", "--short", "HEAD", timeout=10) if head else None
    head_short = short_res.stdout.strip() if short_res and short_res.returncode == 0 else (head[:7] if head else None)
    staged = unstaged = untracked = 0
    st = run_git(repo_root, "status", "--porcelain=v1", "-z", "--untracked-files=normal", binary=True, timeout=15)
    if st.returncode == 0 and st.stdout:
        tokens = st.stdout.split(b"\0")
        idx = 0
        while idx < len(tokens):
            entry = tokens[idx]
            idx += 1
            if len(entry) < 3:
                continue
            code = entry[:2].decode("ascii", errors="replace")
            if code == "??":
                untracked += 1
            elif code != "!!":
                if code[0] != " ":
                    staged += 1
                if code[1] != " ":
                    unstaged += 1
                if "R" in code or "C" in code:
                    idx += 1
    commits = []
    if head is not None:
        log_res = run_git(repo_root, "log", "-n", str(3 if brief else 5), "--format=%h %s", "--no-decorate", timeout=10)
        if log_res.returncode == 0:
            commits = [line for line in log_res.stdout.splitlines() if line]
    return {
        "repo_root": str(repo_root),
        "is_worktree": is_worktree,
        "branch": branch,
        "head": head,
        "head_short": head_short,
        "dirty_staged": staged,
        "dirty_unstaged": unstaged,
        "untracked": untracked,
        "recent_commits": commits,
    }


def _first_link_ancestor(path, stop_root):
    current = Path(path)
    stop = Path(stop_root)
    if not current.is_relative_to(stop):
        return current
    while current != stop:
        if is_link(current):
            return current
        parent = current.parent
        if parent == current:
            return current
        current = parent
    return None


def _discover_latest_savepoint(storage_dir, stop_root):
    rejected = []
    if is_link(storage_dir) or has_symlink_ancestor(storage_dir, stop_root):
        offending = _first_link_ancestor(storage_dir, stop_root) or storage_dir
        rejected.append(str(offending))
        return None, 0, rejected
    if not os.path.lexists(storage_dir):
        return None, 0, rejected
    if not storage_dir.is_dir():
        rejected.append(str(storage_dir))
        return None, 0, rejected
    resolved_stop = stop_root.resolve()
    candidates = []
    for entry in sorted(storage_dir.iterdir(), key=lambda p: p.name):
        if entry.name.startswith(".") or entry.suffix.lower() != ".md":
            continue
        if is_link(entry) or has_symlink_ancestor(entry, stop_root):
            rejected.append(str(entry))
            continue
        try:
            if not entry.resolve().is_relative_to(resolved_stop) or not entry.is_file():
                rejected.append(str(entry))
                continue
            sort_ts, meta = _read_savepoint_meta(entry)
        except (OSError, UnicodeDecodeError):
            continue
        candidates.append((sort_ts, entry.name, meta))
    if not candidates:
        return None, 0, rejected
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates[-1][2], len(candidates), rejected


def _compute_drift(repo_root, snapshot, latest, rejected_symlinks):
    mismatches = [f"rejected symlink savepoint path: {path}" for path in rejected_symlinks]
    if latest is None:
        return None, None, False, False, False, mismatches
    folder_mismatch = False
    sp_folder = latest.get("folder")
    if sp_folder:
        rec_norm = _norm_recorded_folder(sp_folder)
        if rec_norm != _norm_path(repo_root):
            folder_mismatch = True
            mismatches.append(f"folder mismatch: savepoint recorded {sp_folder!r}, live repo root is {snapshot['repo_root']!r}")
    branch_mismatch = False
    sp_branch = latest.get("branch")
    if sp_branch and sp_branch != snapshot["branch"]:
        branch_mismatch = True
        mismatches.append(f"branch mismatch: savepoint recorded {sp_branch!r}, live branch is {snapshot['branch']!r}")
    head_mismatch = False
    commit_gap = None
    ancestry = None
    sp_head = latest.get("head")
    live_head = snapshot["head"]
    if sp_head:
        if live_head is None or not SHA_RE.fullmatch(sp_head):
            ancestry = "unknown_commit"
            head_mismatch = True
            mismatches.append(f"HEAD mismatch: savepoint commit {sp_head!r} cannot be resolved against live HEAD")
        else:
            verify = run_git(repo_root, "rev-parse", "--verify", f"{sp_head}^{{commit}}", timeout=10)
            if verify.returncode != 0 or not verify.stdout.strip():
                ancestry = "unknown_commit"
                head_mismatch = True
                mismatches.append(f"HEAD mismatch: savepoint commit {sp_head[:12]} is unknown in this repository")
            else:
                sp_full = verify.stdout.strip()
                if sp_full == live_head:
                    ancestry = "same"
                    commit_gap = 0
                elif run_git(repo_root, "merge-base", "--is-ancestor", sp_full, live_head, timeout=10).returncode == 0:
                    cnt = run_git(repo_root, "rev-list", "--count", f"{sp_full}..{live_head}", timeout=10)
                    commit_gap = int(cnt.stdout.strip()) if cnt.returncode == 0 and cnt.stdout.strip().isdigit() else None
                    ancestry = "ahead"
                    head_mismatch = True
                    mismatches.append(f"HEAD mismatch: live HEAD {snapshot['head_short']} is {commit_gap} commit(s) ahead of savepoint {sp_full[:7]}")
                elif run_git(repo_root, "merge-base", "--is-ancestor", live_head, sp_full, timeout=10).returncode == 0:
                    cnt = run_git(repo_root, "rev-list", "--count", f"{live_head}..{sp_full}", timeout=10)
                    behind = cnt.stdout.strip() if cnt.returncode == 0 else "?"
                    ancestry = "behind"
                    head_mismatch = True
                    mismatches.append(f"HEAD mismatch: live HEAD {snapshot['head_short']} is {behind} commit(s) behind savepoint {sp_full[:7]}")
                else:
                    ancestry = "diverged"
                    head_mismatch = True
                    mismatches.append(f"HEAD mismatch: live HEAD {snapshot['head_short']} diverged from savepoint {sp_full[:7]}")
    return commit_gap, ancestry, folder_mismatch, branch_mismatch, head_mismatch, mismatches


def _check_related_stale_notes(vault_match):
    if vault_match is None:
        return {"state": "not_applicable", "count": 0, "notes": []}
    try:
        import yaml  # noqa: F401
        import sources
    except ImportError:
        return {"state": "unavailable_without_pyyaml", "count": 0, "notes": []}
    vault_root = vault_match["vault_root"]
    projects_dir = vault_root / "projects"
    repo_id = vault_match["repo_id"]
    if not projects_dir.is_dir() or is_link(projects_dir):
        return {"state": "checked", "count": 0, "review_needed": 0, "cannot_verify": 0, "notes": [], "truncated": False}
    repo_cache = {}
    checked = []
    repo_folder = projects_dir / repo_id
    try:
        for note in iter_markdown_notes(projects_dir):
            if "savepoints" in note.relative_to(projects_dir).parts or is_link(note):
                continue
            try:
                raw_yaml, _, _ = split_frontmatter_raw(note.read_text(encoding="utf-8-sig"), strict=False)
                fm = parse_frontmatter(raw_yaml, raw_string_keys=("source_commit", "commit")) if raw_yaml is not None else {}
            except (OSError, UnicodeDecodeError, ValueError, yaml.YAMLError):
                fm = None
            if isinstance(fm, dict):
                if fm.get("type") != "compiled":
                    continue
                note_repos = {fm.get("repo")} if isinstance(fm.get("repo"), str) else set()
                if isinstance(fm.get("sources"), list):
                    note_repos.update(s["repo"] for s in fm["sources"] if isinstance(s, dict) and isinstance(s.get("repo"), str))
                if repo_id not in note_repos:
                    continue
            elif not note.is_relative_to(repo_folder):
                continue
            result, _ = sources.check_note(vault_match["config"], note, repo_cache=repo_cache)
            if result is not None:
                checked.append(result)
        sources.finalize_repo_cache(repo_cache, checked)
    except (OSError, ValueError) as error:
        return {"state": "error", "error": str(error), "count": 0, "notes": []}
    stale = [item for item in checked if item.get("state") in ("review_needed", "cannot_verify")]
    notes_summary = []
    for item in stale[:5]:
        note_path = Path(item["note"])
        rel = note_path.relative_to(vault_root).as_posix() if note_path.is_relative_to(vault_root) else str(note_path)
        notes_summary.append({"path": rel, "state": item["state"]})
    return {
        "state": "checked",
        "count": len(stale),
        "review_needed": sum(1 for item in stale if item["state"] == "review_needed"),
        "cannot_verify": sum(1 for item in stale if item["state"] == "cannot_verify"),
        "notes": notes_summary,
        "truncated": len(stale) > 5,
    }


def _resolve_storage(project_path, *, config_path=None, vault_path=None, machines_path=None):
    repo_root = _resolve_repo_root(project_path)
    git_dir = _git_path(repo_root, "--git-dir")
    common_dir = _git_path(repo_root, "--git-common-dir")
    is_worktree = git_dir is not None and common_dir is not None and _norm_path(git_dir) != _norm_path(common_dir)
    vault_match = _match_vault_repo(repo_root, common_dir, config_path=config_path, vault_path=vault_path, machines_path=machines_path)
    if vault_match is not None:
        storage_dir = vault_match["vault_root"] / "projects" / vault_match["repo_id"] / "savepoints"
        return repo_root, is_worktree, "vault", storage_dir, vault_match["vault_root"], vault_match
    storage_dir = repo_root / ".brain-local" / "savepoints"
    return repo_root, is_worktree, "standalone", storage_dir, repo_root, None


def get_savepoint_status(project_path, *, config_path=None, vault_path=None, machines_path=None, brief=False):
    repo_root, is_worktree, storage_mode, storage_dir, stop_root, vault_match = _resolve_storage(
        project_path, config_path=config_path, vault_path=vault_path, machines_path=machines_path
    )
    snapshot = _git_snapshot(repo_root, is_worktree, brief=brief)
    latest, count, rejected = _discover_latest_savepoint(storage_dir, stop_root)
    commit_gap, ancestry, folder_mm, branch_mm, head_mm, mismatches = _compute_drift(repo_root, snapshot, latest, rejected)
    stale_notes = _check_related_stale_notes(vault_match)
    return {
        "storage_mode": storage_mode,
        "repo_id": vault_match["repo_id"] if vault_match else None,
        "repo_match": vault_match["match"] if vault_match else None,
        "storage_dir": str(storage_dir),
        "git": snapshot,
        "latest_savepoint": latest,
        "savepoint_count": count,
        "rejected_symlinks": rejected,
        "commit_gap": commit_gap,
        "ancestry": ancestry,
        "folder_mismatch": folder_mm,
        "branch_mismatch": branch_mm,
        "head_mismatch": head_mm,
        "mismatches": mismatches,
        "stale_notes": stale_notes,
    }


def sanitize_slug(slug):
    if not isinstance(slug, str):
        raise ValueError("slug must be a string")
    folded = unicodedata.normalize("NFKD", slug.translate(TR_MAP).lower())
    ascii_only = "".join(ch for ch in folded if unicodedata.category(ch) != "Mn")
    cleaned = re.sub(r"[^a-z0-9]+", "-", ascii_only).strip("-")[:64].rstrip("-")
    if not cleaned:
        raise ValueError("slug must contain at least one ASCII letter or digit")
    return cleaned


def draft_path(project_path, slug, *, config_path=None, vault_path=None, machines_path=None, today=None):
    safe_slug = sanitize_slug(slug)
    if today is None:
        date_str = datetime.date.today().isoformat()
    elif isinstance(today, (datetime.date, datetime.datetime)):
        date_str = today.date().isoformat() if isinstance(today, datetime.datetime) else today.isoformat()
    else:
        date_str = datetime.date.fromisoformat(str(today)).isoformat()
    _, _, _, storage_dir, stop_root, _ = _resolve_storage(
        project_path, config_path=config_path, vault_path=vault_path, machines_path=machines_path
    )
    if is_link(storage_dir) or has_symlink_ancestor(storage_dir, stop_root):
        raise ValueError(f"refusing symlinked savepoint storage directory: {storage_dir}")
    return storage_dir / f"{date_str}-{safe_slug}.md"


def init_local(project_path, *, apply=False):
    repo_root = _resolve_repo_root(project_path)
    local_dir = repo_root / ".brain-local"
    savepoints_dir = local_dir / "savepoints"
    gitignore = local_dir / ".gitignore"
    for candidate in (local_dir, savepoints_dir, gitignore):
        if is_link(candidate) or has_symlink_ancestor(candidate, repo_root):
            raise ValueError(f"refusing to initialize through symbolic link: {candidate}")
    actions = []
    if not savepoints_dir.exists():
        actions.append({"action": "mkdir", "path": str(savepoints_dir)})
    need_gitignore = not gitignore.exists()
    if need_gitignore:
        actions.append({"action": "write", "path": str(gitignore), "content": "*\n"})
    if apply:
        savepoints_dir.mkdir(parents=True, exist_ok=True)
        for candidate in (local_dir, savepoints_dir, gitignore):
            if os.path.lexists(candidate) and (is_link(candidate) or has_symlink_ancestor(candidate, repo_root)):
                raise ValueError(f"refusing to write through symbolic link: {candidate}")
        if need_gitignore:
            atomic_write(gitignore, b"*\n")
    return {
        "status": "applied" if apply else "preview",
        "applied": bool(apply),
        "repo_root": str(repo_root),
        "savepoints_dir": str(savepoints_dir),
        "gitignore": str(gitignore),
        "actions": actions,
    }


def _format_status(data):
    g = data["git"]
    lines = [
        f"Mode: {data['storage_mode']}" + (f" (repo={data['repo_id']}, match={data['repo_match']})" if data["repo_id"] else ""),
        f"Storage: {data['storage_dir']}",
        f"Repo: {g['repo_root']}" + (" [worktree]" if g["is_worktree"] else ""),
        f"Git: branch={g['branch']} head={g['head_short'] or 'unborn'} staged={g['dirty_staged']} unstaged={g['dirty_unstaged']} untracked={g['untracked']}",
    ]
    sp = data["latest_savepoint"]
    if sp:
        lines.append(f"Latest savepoint: {sp['filename']} (mode={sp['mode'] or 'unknown'}, branch={sp['branch'] or '?'}, head={(sp['head'] or '?')[:7]})")
        if sp.get("next_goal"):
            lines.append(f"Next goal: {sp['next_goal']}")
    else:
        lines.append("Latest savepoint: none")
    if data["ancestry"]:
        lines.append(f"Drift: ancestry={data['ancestry']} commit_gap={data['commit_gap']}")
    for warning in data["mismatches"]:
        lines.append(f"WARNING: {warning}")
    stale = data["stale_notes"]
    if stale.get("state") == "checked" and stale.get("count", 0) > 0:
        lines.append(f"Stale compiled notes ({stale['count']}): " + ", ".join(f"{n['path']} [{n['state']}]" for n in stale["notes"]))
    elif stale.get("state") == "unavailable_without_pyyaml":
        lines.append("Stale compiled notes: unavailable without PyYAML")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only bidirectional savepoint inspection and path helpers")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "draft-path"):
        cmd = sub.add_parser(name)
        cmd.add_argument("project", type=Path)
        cmd.add_argument("--config", type=Path, default=None)
        cmd.add_argument("--vault", type=Path, default=None)
        cmd.add_argument("--machines", type=Path, default=None)
        if name == "status":
            cmd.add_argument("--brief", action="store_true")
        else:
            cmd.add_argument("--slug", required=True)
        cmd.add_argument("--json", action="store_true", dest="as_json")
    init_cmd = sub.add_parser("init-local")
    init_cmd.add_argument("project", type=Path)
    init_cmd.add_argument("--apply", action="store_true")
    init_cmd.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            data = get_savepoint_status(args.project, config_path=args.config, vault_path=args.vault, machines_path=args.machines, brief=args.brief)
            print(json.dumps(data, indent=2, sort_keys=True) if args.as_json else _format_status(data))
        elif args.command == "draft-path":
            path = draft_path(args.project, args.slug, config_path=args.config, vault_path=args.vault, machines_path=args.machines)
            print(json.dumps({"path": str(path)}, indent=2) if args.as_json else str(path))
        elif args.command == "init-local":
            result = init_local(args.project, apply=args.apply)
            if args.as_json:
                print(json.dumps(result, indent=2, sort_keys=True))
            else:
                print(f"{result['status']}: {result['savepoints_dir']} ({len(result['actions'])} action(s))")
    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
