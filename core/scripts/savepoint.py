import argparse, datetime, json, os, re, subprocess, sys, tomllib
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
_PRODUCT_DIR = str(Path(__file__).resolve().parents[2])
for _p in (_PRODUCT_DIR, _SCRIPTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.scripts._common import (  # noqa: E402
    _sync_sibling_alias, atomic_write, configure_utf8_stdio, first_link_ancestor, has_symlink_ancestor,
    has_user_link, is_link, iter_markdown_notes, parse_frontmatter_checked, run_git, slugify, split_frontmatter_raw,
)
_sync_sibling_alias("config")
from core.scripts import config as brain_config  # noqa: E402
_sync_sibling_alias("config", brain_config)
_sync_sibling_alias("savepoint", sys.modules.get(__name__))

SHA_RE = re.compile(r"^[0-9a-fA-F]{4,64}$")
DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-|$)")
ISO_START_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:$|[T ])")
UTC_MIN = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
_RAW_SHA_KEYS = ("source_commit", "commit", "head")


def _norm_path(path):
    return os.path.normcase(str(Path(path).resolve()))


def _norm_recorded_folder(folder):
    if not (raw := folder.strip()):
        return None
    cand = Path(raw).expanduser()
    if cand.is_absolute() and cand.exists():
        try:
            return _norm_path(cand)
        except OSError:
            pass
    return os.path.normcase(os.path.normpath(raw))


def _git_path(repo_dir, *flags):
    base = Path(repo_dir).resolve()
    res = run_git(base, "rev-parse", "--path-format=absolute", *flags, timeout=10)
    lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
    if res.returncode != 0 or len(lines) != len(flags) or any(ln.startswith("--path-format") for ln in lines):
        fb = run_git(base, "rev-parse", *flags, timeout=10)
        lines = [ln.strip() for ln in fb.stdout.splitlines() if ln.strip()]
        if fb.returncode != 0 or len(lines) != len(flags):
            return None if len(flags) == 1 else (None,) * len(flags)
        resolved = tuple((Path(r) if Path(r).is_absolute() else base / r).resolve() for r in lines)
    else:
        resolved = tuple(Path(r).resolve() for r in lines)
    return resolved[0] if len(flags) == 1 else resolved


def _resolve_repo_paths(project_path):
    raw_target = Path(project_path).expanduser()
    if has_user_link(raw_target, is_link_fn=is_link):
        raise ValueError(f"refusing symlinked project path: {project_path}")
    target = raw_target.resolve()
    if not target.is_dir():
        raise ValueError(f"project path is not an accessible directory: {project_path}")
    repo_root, git_dir, common_dir = _git_path(target, "--show-toplevel", "--git-dir", "--git-common-dir")
    if repo_root is None:
        raise ValueError(f"project path is not inside a Git working tree: {project_path}")
    if has_user_link(repo_root, is_link_fn=is_link) or is_link(repo_root / ".git"):
        raise ValueError(f"refusing symlinked Git working tree: {repo_root}")
    return repo_root, git_dir, common_dir


def _match_vault_repo(repo_root, common_dir, *, config_path=None, vault_path=None, machines_path=None):
    if config_path is not None and brain_config._is_blank_path(config_path):
        raise ValueError("config path must be a non-empty path")
    if vault_path is not None and brain_config._is_blank_path(vault_path):
        raise ValueError("vault path must be a non-empty path")
    if machines_path is not None and machines_path is not False and brain_config._is_blank_path(machines_path):
        raise ValueError("machines_path must be a non-empty path")
    if config_path is not None or vault_path is not None:
        target = Path(config_path if config_path is not None else vault_path).expanduser()
        if config_path is None and target.is_dir() and not is_link(target):
            if not any(os.path.lexists(target / n) for n in ("brain.toml", "vault.toml")):
                return None
        try:
            cfg_path, _ = brain_config.resolve_vault_config(target, machines_path=machines_path)
        except (OSError, ValueError) as error:
            if config_path is not None or is_link(target):
                raise
            raise ValueError(str(error)) from error
        loaded = brain_config.load_config(cfg_path, machines_path=machines_path)
        vroot = Path(vault_path).expanduser().resolve() if vault_path is not None else Path(loaded.get("vault_root", cfg_path.parent)).resolve()
    else:
        ctx = brain_config.resolve_runtime_context(machines=machines_path, cwd=repo_root)
        explicit_env = brain_config.has_explicit_override(machines=machines_path)
        if ctx["config_error"] is not None and (explicit_env or ctx["config_error"] == brain_config.SYMLINK_CONFIG_ERROR):
            raise ValueError(ctx["config_error"])
        if (loaded := ctx["config"]) is None:
            return None
        cfg_path, vroot = ctx["config_path"], Path(loaded.get("vault_root", ctx["vault_root"])).resolve()

    repos = loaded.get("repos", {})
    target_norm = _norm_path(repo_root)
    for repo_id in sorted(repos):
        if _norm_path(repos[repo_id]) == target_norm:
            return {"repo_id": repo_id, "vault_root": vroot, "config": loaded, "config_path": cfg_path, "repo_root": repo_root, "match": "exact"}
    if common_dir is not None:
        common_norm = _norm_path(common_dir)
        for repo_id in sorted(repos):
            mapped = Path(repos[repo_id])
            if not mapped.is_dir():
                continue
            direct_git = mapped / ".git"
            if (direct_git.is_dir() and not is_link(direct_git) and _norm_path(direct_git) == common_norm) or (
                (mc := _git_path(mapped, "--git-common-dir")) is not None and _norm_path(mc) == common_norm
            ):
                return {"repo_id": repo_id, "vault_root": vroot, "config": loaded, "config_path": cfg_path, "repo_root": repo_root, "match": "worktree"}
    return None


def _as_text(value):
    if value is None or isinstance(value, (list, dict, bool)):
        return None
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    return str(value).strip() or None


def _parse_iso_utc(value):
    if not value or not ISO_START_RE.match(value):
        return None
    try:
        dt = datetime.datetime.fromisoformat(value[:-1] + "+00:00" if value[-1] in ("Z", "z") else value)
    except ValueError:
        return None
    return (dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt).astimezone(datetime.timezone.utc)


def _read_savepoint_meta(path):
    text = path.read_text(encoding="utf-8-sig")
    raw_yaml, body, _ = split_frontmatter_raw(text, strict=False)
    fm = (parse_frontmatter_checked(raw_yaml, is_raw_yaml=True, raw_string_keys=_RAW_SHA_KEYS)[0] or {}) if raw_yaml is not None else {}
    title = _as_text(fm.get("title")) or next((ln[2:].strip() or None for ln in body.splitlines() if ln.startswith("# ")), None)
    created, updated = _as_text(fm.get("created")), _as_text(fm.get("updated"))
    dm = DATE_PREFIX_RE.match(path.name)
    parsed_dt = _parse_iso_utc(updated) or _parse_iso_utc(created) or _parse_iso_utc(dm.group(1) if dm else None)
    return ((1, parsed_dt) if parsed_dt is not None else (0, UTC_MIN)), {
        "path": str(path), "filename": path.name, "title": title, "repo": _as_text(fm.get("repo")),
        "branch": _as_text(fm.get("branch")), "head": _as_text(fm.get("head")), "folder": _as_text(fm.get("folder")),
        "client": _as_text(fm.get("client")), "mode": _as_text(fm.get("mode")),
        "created": created, "updated": updated, "next_goal": _as_text(fm.get("next_goal")),
    }


def _git_snapshot(repo_root, is_worktree, *, brief=False):
    branch, head, staged, unstaged, untracked = "HEAD", None, 0, 0, 0
    st = run_git(repo_root, "status", "--porcelain=v2", "--branch", "-uall", "-z", binary=True, timeout=15)
    if st.returncode == 0 and st.stdout:
        tokens, idx = st.stdout.split(b"\0"), 0
        while idx < len(tokens):
            entry = tokens[idx]
            idx += 1
            if entry.startswith(b"# branch.oid "):
                oid = entry[13:].decode("ascii", errors="replace").strip()
                head = None if oid in ("", "(initial)") else oid
            elif entry.startswith(b"# branch.head "):
                raw_b = entry[14:].decode("utf-8", errors="replace").strip()
                branch = "HEAD" if raw_b in ("", "(detached)") else raw_b
            elif entry.startswith(b"? "):
                untracked += 1
            elif entry[:2] in (b"1 ", b"2 ", b"u ") and len(entry) >= 4:
                staged += int(entry[2:3] != b".")
                unstaged += int(entry[3:4] != b".")
                if entry[:2] == b"2 ":
                    idx += 1
    commits, head_short = [], None
    if head is not None:
        log_res = run_git(repo_root, "log", "-n", str(3 if brief else 5), "--format=%h %s", "--no-decorate", timeout=10)
        if log_res.returncode == 0:
            commits = [ln for ln in log_res.stdout.splitlines() if ln]
        head_short = commits[0].split(" ", 1)[0] if commits else head[:7]
    return {
        "repo_root": str(repo_root), "is_worktree": is_worktree, "branch": branch, "head": head,
        "head_short": head_short, "dirty_staged": staged, "dirty_unstaged": unstaged,
        "untracked": untracked, "recent_commits": commits,
    }


def _discover_latest_savepoint(storage_dir, stop_root, *, live_branch=None, live_folder=None, include_other=False):
    empty = (None, 0, [], None) if include_other else (None, 0, [])
    if is_link(storage_dir) or has_symlink_ancestor(storage_dir, stop_root):
        rej = [str(first_link_ancestor(storage_dir, stop_root) or storage_dir)]
        return (None, 0, rej, None) if include_other else (None, 0, rej)
    if not os.path.lexists(storage_dir):
        return empty
    if not storage_dir.is_dir():
        rej = [str(storage_dir)]
        return (None, 0, rej, None) if include_other else (None, 0, rej)
    resolved_stop, rejected, candidates = stop_root.resolve(), [], []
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
        return (None, 0, rejected, None) if include_other else (None, 0, rejected)
    candidates.sort(key=lambda item: (item[0], item[1]))
    live_f = _norm_path(live_folder) if live_folder is not None else None
    chosen = candidates[-1][2]
    if live_branch is not None or live_f is not None:
        exact_pool, branch_pool, folder_pool = [], [], []
        for item in candidates:
            meta = item[2]
            sp_b = meta.get("branch")
            sp_f = _norm_recorded_folder(meta["folder"]) if meta.get("folder") else None
            b_ok = bool(sp_b and live_branch and live_branch != "HEAD" and sp_b == live_branch)
            det_ok = bool(live_branch == "HEAD" and sp_b in (None, "HEAD") and live_f is not None and sp_f == live_f)
            f_same_or_unset = live_f is None or sp_f is None or sp_f == live_f
            if (b_ok and f_same_or_unset) or det_ok:
                exact_pool.append(item)
            if b_ok:
                branch_pool.append(item)
            if live_f is not None and sp_f is not None and sp_f == live_f:
                folder_pool.append(item)
        chosen = (exact_pool or branch_pool or folder_pool or candidates)[-1][2]
    if not include_other:
        return chosen, len(candidates), rejected
    other_pool = [
        item[2]
        for item in candidates
        if item[2] is not chosen
        and (
            (live_branch is not None and item[2].get("branch") and item[2].get("branch") != live_branch)
            or (live_f is not None and item[2].get("folder") and _norm_recorded_folder(item[2]["folder"]) != live_f)
        )
    ]
    return chosen, len(candidates), rejected, (other_pool[-1] if other_pool else None)


def _compute_drift(repo_root, snapshot, latest, rejected_symlinks):
    mismatches = [f"rejected symlink savepoint path: {p}" for p in rejected_symlinks]
    if latest is None:
        return None, None, False, False, False, mismatches
    folder_mm = bool((spf := latest.get("folder")) and _norm_recorded_folder(spf) != _norm_path(repo_root))
    if folder_mm:
        mismatches.append(f"folder mismatch: savepoint recorded '{spf}', live repo root is '{snapshot['repo_root']}'")
    branch_mm = bool((spb := latest.get("branch")) and spb != snapshot["branch"])
    if branch_mm:
        mismatches.append(f"branch mismatch: savepoint recorded {spb!r}, live branch is {snapshot['branch']!r}")
    head_mm, commit_gap, ancestry = False, None, None
    sp_head, live_head = latest.get("head"), snapshot["head"]
    if sp_head:
        if live_head is None or not SHA_RE.fullmatch(sp_head):
            ancestry, head_mm = "unknown_commit", True
            mismatches.append(f"HEAD mismatch: savepoint commit {sp_head!r} cannot be resolved against live HEAD")
        else:
            verify = run_git(repo_root, "rev-parse", "--verify", f"{sp_head}^{{commit}}", timeout=10)
            sp_full = verify.stdout.strip()
            if verify.returncode != 0 or not sp_full:
                ancestry, head_mm = "unknown_commit", True
                mismatches.append(f"HEAD mismatch: savepoint commit {sp_head[:12]} is unknown in this repository")
            elif sp_full == live_head:
                ancestry, commit_gap = "same", 0
            elif run_git(repo_root, "merge-base", "--is-ancestor", sp_full, live_head, timeout=10).returncode == 0:
                cnt = run_git(repo_root, "rev-list", "--count", f"{sp_full}..{live_head}", timeout=10)
                commit_gap = int(cnt.stdout.strip()) if cnt.returncode == 0 and cnt.stdout.strip().isdigit() else None
                ancestry, head_mm = "ahead", True
                mismatches.append(f"HEAD mismatch: live HEAD {snapshot['head_short']} is {commit_gap} commit(s) ahead of savepoint {sp_full[:7]}")
            elif run_git(repo_root, "merge-base", "--is-ancestor", live_head, sp_full, timeout=10).returncode == 0:
                cnt = run_git(repo_root, "rev-list", "--count", f"{live_head}..{sp_full}", timeout=10)
                ancestry, head_mm = "behind", True
                mismatches.append(f"HEAD mismatch: live HEAD {snapshot['head_short']} is {cnt.stdout.strip() if cnt.returncode == 0 else '?'} commit(s) behind savepoint {sp_full[:7]}")
            else:
                ancestry, head_mm = "diverged", True
                mismatches.append(f"HEAD mismatch: live HEAD {snapshot['head_short']} diverged from savepoint {sp_full[:7]}")
    return commit_gap, ancestry, folder_mm, branch_mm, head_mm, mismatches


def _note_is_repo_source_backed(note: Path, repo_id: str, repo_folder: Path) -> bool:
    try:
        raw_yaml, _, _ = split_frontmatter_raw(note.read_text(encoding="utf-8-sig"), strict=True)
    except (OSError, UnicodeDecodeError, ValueError):
        return note.is_relative_to(repo_folder)
    if raw_yaml is None:
        return note.is_relative_to(repo_folder)
    fm, fm_err = parse_frontmatter_checked(raw_yaml, is_raw_yaml=True)
    if fm_err is not None or not isinstance(fm, dict):
        return note.is_relative_to(repo_folder)
    kind = fm.get("type")
    if kind == "project" and not (fm.get("source_paths") or fm.get("sources") is not None
                                  or fm.get("source_commit") is not None or fm.get("verified_on") is not None):
        return False
    if kind == "wisdom" and fm.get("source_paths") is None and fm.get("sources") is None:
        return False
    if kind in ("written", "savepoint"):
        return False
    if kind not in ("compiled", "project", "wisdom"):
        return note.is_relative_to(repo_folder)
    note_repos = {fm["repo"].strip()} if isinstance(fm.get("repo"), str) and fm["repo"].strip() else set()
    if isinstance(fm.get("sources"), list):
        note_repos.update(s["repo"].strip() for s in fm["sources"]
                          if isinstance(s, dict) and isinstance(s.get("repo"), str) and s["repo"].strip())
    return (repo_id in note_repos) if note_repos else note.is_relative_to(repo_folder)


def _check_related_stale_notes(vault_match):
    if vault_match is None:
        return {"state": "not_applicable", "count": 0, "notes": []}
    try:
        import yaml  # noqa: F401
        _sync_sibling_alias("sources")
        from core.scripts import sources
        _sync_sibling_alias("sources", sources)
    except ImportError:
        return {"state": "unavailable_without_pyyaml", "count": 0, "notes": []}
    vault_root, repo_id = vault_match["vault_root"], vault_match["repo_id"]
    base_cfg, repo_root = vault_match["config"], vault_match.get("repo_root")
    check_cfg = (
        {**base_cfg, "repos": {**(base_cfg.get("repos") or {}), repo_id: Path(repo_root)}}
        if repo_root is not None and isinstance(base_cfg, dict)
        else base_cfg
    )
    projects_dir, wisdom_dir = vault_root / "projects", vault_root / "wisdom"
    repo_folder, repo_cache, checked = projects_dir / repo_id, {}, []
    try:
        candidates: list[Path] = []
        if projects_dir.is_dir() and not is_link(projects_dir) and not has_symlink_ancestor(projects_dir, vault_root):
            candidates.extend(n for n in iter_markdown_notes(projects_dir)
                              if "savepoints" not in n.relative_to(projects_dir).parts
                              and not is_link(n) and not has_symlink_ancestor(n, vault_root))
        if wisdom_dir.is_dir() and not is_link(wisdom_dir) and not has_symlink_ancestor(wisdom_dir, vault_root):
            candidates.extend(n for n in iter_markdown_notes(wisdom_dir)
                              if not is_link(n) and not has_symlink_ancestor(n, vault_root))
        for note in candidates:
            if _note_is_repo_source_backed(note, repo_id, repo_folder):
                if (res := sources.check_note(check_cfg, note, repo_cache=repo_cache)[0]) is not None:
                    checked.append(res)
        if checked:
            sources.finalize_repo_cache(repo_cache, checked)
    except (OSError, ValueError) as error:
        return {"state": "error", "error": str(error), "count": 0, "notes": []}
    stale = [item for item in checked if item.get("state") in ("review_needed", "cannot_verify")]
    summary = [{"path": Path(i["note"]).relative_to(vault_root).as_posix()
                if Path(i["note"]).is_relative_to(vault_root) else str(i["note"]), "state": i["state"]}
               for i in stale[:5]]
    return {
        "state": "checked", "count": len(stale),
        "review_needed": sum(1 for i in stale if i["state"] == "review_needed"),
        "cannot_verify": sum(1 for i in stale if i["state"] == "cannot_verify"),
        "notes": summary, "truncated": len(stale) > 5,
    }


def _resolve_storage(project_path, *, config_path=None, vault_path=None, machines_path=None):
    repo_root, git_dir, common_dir = _resolve_repo_paths(project_path)
    is_worktree = git_dir is not None and common_dir is not None and _norm_path(git_dir) != _norm_path(common_dir)
    vm = _match_vault_repo(repo_root, common_dir, config_path=config_path, vault_path=vault_path, machines_path=machines_path)
    if vm is not None:
        return repo_root, is_worktree, "vault", vm["vault_root"] / "projects" / vm["repo_id"] / "savepoints", vm["vault_root"], vm
    return repo_root, is_worktree, "standalone", repo_root / ".brain-local" / "savepoints", repo_root, None


def get_savepoint_status(project_path, *, config_path=None, vault_path=None, machines_path=None, brief=False):
    repo_root, is_wt, mode, storage_dir, stop_root, vm = _resolve_storage(
        project_path, config_path=config_path, vault_path=vault_path, machines_path=machines_path)
    snapshot = _git_snapshot(repo_root, is_wt, brief=brief)
    latest, count, rejected, latest_other = _discover_latest_savepoint(
        storage_dir, stop_root, live_branch=snapshot["branch"], live_folder=repo_root, include_other=True
    )
    gap, ancestry, folder_mm, branch_mm, head_mm, mismatches = _compute_drift(repo_root, snapshot, latest, rejected)
    return {
        "storage_mode": mode, "repo_id": vm["repo_id"] if vm else None, "repo_match": vm["match"] if vm else None,
        "storage_dir": str(storage_dir), "git": snapshot, "latest_savepoint": latest,
        "latest_other_branch_savepoint": latest_other, "savepoint_count": count,
        "rejected_symlinks": rejected, "commit_gap": gap, "ancestry": ancestry, "folder_mismatch": folder_mm,
        "branch_mismatch": branch_mm, "head_mismatch": head_mm, "mismatches": mismatches,
        "stale_notes": _check_related_stale_notes(vm),
    }


def _prepare_draft_target(project_path, slug, *, config_path=None, vault_path=None, machines_path=None, today=None):
    if not (safe_slug := slugify(slug, max_len=64, fallback="")):
        raise ValueError("slug must contain at least one ASCII letter or digit")
    if today is None:
        date_str = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    elif isinstance(today, datetime.datetime):
        date_str = today.date().isoformat()
    elif isinstance(today, datetime.date):
        date_str = today.isoformat()
    else:
        date_str = datetime.date.fromisoformat(str(today)).isoformat()
    _, _, _, storage_dir, stop_root, _ = _resolve_storage(
        project_path, config_path=config_path, vault_path=vault_path, machines_path=machines_path)
    if is_link(storage_dir) or has_symlink_ancestor(storage_dir, stop_root):
        raise ValueError(f"refusing symlinked savepoint storage directory: {storage_dir}")
    return storage_dir, stop_root, date_str, safe_slug


def draft_path(project_path, slug, *, config_path=None, vault_path=None, machines_path=None, today=None):
    storage_dir, _, date_str, safe_slug = _prepare_draft_target(
        project_path, slug, config_path=config_path, vault_path=vault_path, machines_path=machines_path, today=today
    )
    suffix = 1
    while True:
        stem = f"{date_str}-{safe_slug}" if suffix == 1 else f"{date_str}-{safe_slug}-{suffix}"
        candidate = storage_dir / f"{stem}.md"
        if not os.path.lexists(candidate):
            return candidate
        suffix += 1


def write_savepoint(project_path, slug, content, *, config_path=None, vault_path=None, machines_path=None, today=None):
    storage_dir, stop_root, date_str, safe_slug = _prepare_draft_target(
        project_path, slug, config_path=config_path, vault_path=vault_path, machines_path=machines_path, today=today
    )
    storage_dir.mkdir(parents=True, exist_ok=True)
    if is_link(storage_dir) or has_symlink_ancestor(storage_dir, stop_root):
        raise ValueError(f"refusing symlinked savepoint storage directory: {storage_dir}")
    raw_bytes = (
        content
        if isinstance(content, bytes)
        else str(content).replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    )
    suffix = 1
    while True:
        stem = f"{date_str}-{safe_slug}" if suffix == 1 else f"{date_str}-{safe_slug}-{suffix}"
        candidate = storage_dir / f"{stem}.md"
        if os.path.lexists(candidate):
            suffix += 1
            continue
        try:
            with open(candidate, "xb") as stream:
                stream.write(raw_bytes)
                stream.flush()
                os.fsync(stream.fileno())
            return candidate
        except FileExistsError:
            suffix += 1


def init_local(project_path, *, apply=False):
    repo_root, _, _ = _resolve_repo_paths(project_path)
    local_dir = repo_root / ".brain-local"
    savepoints_dir, gitignore = local_dir / "savepoints", local_dir / ".gitignore"
    for cand in (local_dir, savepoints_dir, gitignore):
        if is_link(cand) or has_symlink_ancestor(cand, repo_root):
            raise ValueError(f"refusing to initialize through symbolic link: {cand}")
    actions = ([] if savepoints_dir.exists() else [{"action": "mkdir", "path": str(savepoints_dir)}])
    need_gi = not gitignore.exists()
    if need_gi:
        actions.append({"action": "write", "path": str(gitignore), "content": "*\n"})
    if apply:
        savepoints_dir.mkdir(parents=True, exist_ok=True)
        for cand in (local_dir, savepoints_dir, gitignore):
            if os.path.lexists(cand) and (is_link(cand) or has_symlink_ancestor(cand, repo_root)):
                raise ValueError(f"refusing to write through symbolic link: {cand}")
        if need_gi:
            atomic_write(gitignore, b"*\n")
    return {"status": "applied" if apply else "preview", "applied": bool(apply), "repo_root": str(repo_root),
            "savepoints_dir": str(savepoints_dir), "gitignore": str(gitignore), "actions": actions}


def _format_status(data):
    g = data["git"]
    lines = [
        f"Mode: {data['storage_mode']}" + (f" (repo={data['repo_id']}, match={data['repo_match']})" if data["repo_id"] else ""),
        f"Storage: {data['storage_dir']}",
        f"Repo: {g['repo_root']}" + (" [worktree]" if g["is_worktree"] else ""),
        f"Git: branch={g['branch']} head={g['head_short'] or 'unborn'} staged={g['dirty_staged']} unstaged={g['dirty_unstaged']} untracked={g['untracked']}",
    ]
    if sp := data["latest_savepoint"]:
        lines.append(f"Latest savepoint: {sp['filename']} (mode={sp['mode'] or 'unknown'}, branch={sp['branch'] or '?'}, head={(sp['head'] or '?')[:7]})")
        if sp.get("next_goal"):
            lines.append(f"Next goal: {sp['next_goal']}")
    else:
        lines.append("Latest savepoint: none")
    if data["ancestry"]:
        lines.append(f"Drift: ancestry={data['ancestry']} commit_gap={data['commit_gap']}")
    lines.extend(f"WARNING: {w}" for w in data["mismatches"])
    stale = data["stale_notes"]
    if stale.get("state") == "checked" and stale.get("count", 0) > 0:
        lines.append(f"Stale compiled notes ({stale['count']}): " + ", ".join(f"{n['path']} [{n['state']}]" for n in stale["notes"]))
    elif stale.get("state") == "unavailable_without_pyyaml":
        lines.append("Stale compiled notes: unavailable without PyYAML")
    return "\n".join(lines)


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Read-only bidirectional savepoint inspection and path helpers")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "draft-path"):
        cmd = sub.add_parser(name)
        cmd.add_argument("project", type=Path, nargs="?", default=Path("."))
        for flag in ("--config", "--vault", "--machines"):
            cmd.add_argument(flag, default=None)
        cmd.add_argument("--brief", action="store_true") if name == "status" else cmd.add_argument("--slug", required=True)
        cmd.add_argument("--json", action="store_true", dest="as_json")
    init_cmd = sub.add_parser("init-local")
    init_cmd.add_argument("project", type=Path, nargs="?", default=Path("."))
    init_cmd.add_argument("--apply", action="store_true")
    init_cmd.add_argument("--json", action="store_true", dest="as_json")
    write_cmd = sub.add_parser("write")
    write_cmd.add_argument("project", type=Path, nargs="?", default=Path("."))
    for flag in ("--config", "--vault", "--machines"):
        write_cmd.add_argument(flag, default=None)
    write_cmd.add_argument("--slug", required=True)
    write_cmd.add_argument("--content", default=None)
    write_cmd.add_argument("--stdin", action="store_true")
    write_cmd.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            data = get_savepoint_status(args.project, config_path=args.config, vault_path=args.vault, machines_path=args.machines, brief=args.brief)
            print(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) if args.as_json else _format_status(data))
        elif args.command == "draft-path":
            path = draft_path(args.project, args.slug, config_path=args.config, vault_path=args.vault, machines_path=args.machines)
            print(json.dumps({"path": str(path)}, indent=2, ensure_ascii=False) if args.as_json else str(path))
        elif args.command == "init-local":
            res = init_local(args.project, apply=args.apply)
            print(json.dumps(res, indent=2, ensure_ascii=False, sort_keys=True) if args.as_json else f"{res['status']}: {res['savepoints_dir']} ({len(res['actions'])} action(s))")
        elif args.command == "write":
            body = sys.stdin.read() if args.stdin else args.content
            if body is None:
                raise ValueError("pass --content or --stdin for savepoint write")
            written = write_savepoint(args.project, args.slug, body, config_path=args.config, vault_path=args.vault, machines_path=args.machines)
            print(json.dumps({"path": str(written)}, indent=2, ensure_ascii=False) if args.as_json else str(written))
    except (OSError, ValueError, tomllib.TOMLDecodeError, subprocess.TimeoutExpired) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
