import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import PRODUCT, configure_utf8_stdio, has_user_link, is_link, run_git  # noqa: E402

DEFAULT_MACHINES_PATH = Path("~/.config/uzime-brain/machines.toml")
SYMLINK_CONFIG_ERROR = "symlinked configuration files are not read"
_IS_WINDOWS = os.name == "nt"


def required_text(table, key):
    value = table.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value


def required_table(data, key):
    value = data.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"{key} must be a table")
    return value


def resolve_path(value, base):
    path = Path(value).expanduser()
    return (path if path.is_absolute() else base / path).resolve()


def _reject_if_link(path):
    if is_link(path):
        raise ValueError(SYMLINK_CONFIG_ERROR)


def _is_blank_path(value) -> bool:
    return (isinstance(value, str) and not value.strip()) or (isinstance(value, Path) and not str(value).strip())


def _default_machines_candidate() -> Path:
    if _IS_WINDOWS and str(DEFAULT_MACHINES_PATH).startswith(("~/", "~\\")):
        home = os.environ.get("HOME")
        userprofile = os.environ.get("USERPROFILE")
        if home and home != userprofile and Path(home).is_dir():
            return Path(home) / str(DEFAULT_MACHINES_PATH)[2:]
        if userprofile:
            return Path(userprofile) / str(DEFAULT_MACHINES_PATH)[2:]
    return DEFAULT_MACHINES_PATH.expanduser()


def _discover_machines_path():
    env_val = os.environ.get("UZIME_BRAIN_MACHINES")
    if env_val is not None:
        if env_val == "":
            return None
        if not env_val.strip():
            raise ValueError("machines_path must be a non-empty path")
        candidate = Path(env_val).expanduser()
        _reject_if_link(candidate)
        return candidate.resolve()
    candidate = _default_machines_candidate()
    if os.path.lexists(candidate):
        _reject_if_link(candidate)
        return candidate.resolve()
    return None


def resolve_vault_config(vault_or_config, *, machines_path=None):
    if _is_blank_path(vault_or_config):
        raise ValueError("config path must be a non-empty path")
    target = Path(vault_or_config).expanduser()
    _reject_if_link(target)
    if target.is_dir():
        brain = target / "brain.toml"
        vault = target / "vault.toml"
        config_path = None
        for candidate in (brain, vault):
            if os.path.lexists(candidate):
                _reject_if_link(candidate)
                if candidate.is_file():
                    config_path = candidate.resolve()
                    break
        if config_path is None:
            raise ValueError(f"no brain.toml or vault.toml found in {target.resolve()}")
    else:
        config_path = target.resolve()
    if machines_path is not None and machines_path is not False:
        if _is_blank_path(machines_path):
            raise ValueError("machines_path must be a non-empty path")
        m_target = Path(machines_path).expanduser()
        _reject_if_link(m_target)
        resolved_machines = m_target.resolve()
    else:
        resolved_machines = None
    return config_path, resolved_machines


def _load_repo_paths(table, base, label):
    resolved = {}
    for name, record in table.items():
        if not name.strip() or not isinstance(record, dict):
            raise ValueError(f"each repository in {label} needs an id and a table")
        resolved[name] = resolve_path(required_text(record, "path"), base)
    return resolved


def _read_machines_data(machines_path):
    if _is_blank_path(machines_path):
        raise ValueError("machines_path must be a non-empty path")
    raw_machines = Path(machines_path).expanduser()
    _reject_if_link(raw_machines)
    machines_file = raw_machines.resolve()
    data = tomllib.loads(machines_file.read_text(encoding="utf-8-sig"))
    version = data.get("schema_version")
    if type(version) is not int or version != 1:
        raise ValueError("machines.toml schema_version must be integer 1")
    return machines_file, data


def _resolve_vault_dir_path(value, base):
    path = Path(value).expanduser()
    candidate = path if path.is_absolute() else base / path
    _reject_if_link(candidate)
    return candidate.resolve()


def load_machines(machines_path, *, vault_id=None):
    machines_file, data = _read_machines_data(machines_path)
    default_vault = None
    if "default_vault" in data:
        default_vault = _resolve_vault_dir_path(required_text(data, "default_vault"), machines_file.parent)
    project_root = None
    if "workspace" in data:
        workspace = required_table(data, "workspace")
        if "project_root" in workspace:
            project_root = resolve_path(required_text(workspace, "project_root"), machines_file.parent)
    base = project_root if project_root is not None else machines_file.parent
    mapped = {}
    if "repos" in data:
        mapped.update(_load_repo_paths(required_table(data, "repos"), base, "machines.toml"))
    vault_paths = {}
    if "vaults" in data:
        vaults = required_table(data, "vaults")
        for vid, vrecord in vaults.items():
            if not vid.strip() or not isinstance(vrecord, dict):
                raise ValueError("each vault entry in machines.toml needs an id and a table")
            if "path" in vrecord:
                vault_paths[vid] = _resolve_vault_dir_path(required_text(vrecord, "path"), machines_file.parent)
        if vault_id is not None and vault_id in vaults:
            vrecord = vaults[vault_id]
            vbase = base
            if "workspace" in vrecord:
                vws = required_table(vrecord, "workspace")
                if "project_root" in vws:
                    vbase = resolve_path(required_text(vws, "project_root"), machines_file.parent)
                    project_root = vbase
            elif "project_root" in vrecord:
                vbase = resolve_path(required_text(vrecord, "project_root"), machines_file.parent)
                project_root = vbase
            if "repos" in vrecord:
                mapped.update(_load_repo_paths(required_table(vrecord, "repos"), vbase, f"machines.toml vaults.{vault_id}"))
    return {
        "default_vault": default_vault,
        "vault_paths": vault_paths,
        "project_root": project_root,
        "repos": mapped,
        "machines_path": machines_file,
    }


def _load_v1(config_path, data, resolved_machines):
    if resolved_machines is not None:
        raise ValueError("machines.toml is only supported with schema_version 2 (brain.toml)")
    workspace = required_table(data, "workspace")
    preferences = required_table(data, "preferences")
    repos = required_table(data, "repos")
    root = resolve_path(required_text(workspace, "project_root"), config_path.parent)
    languages = {key: required_text(preferences, key) for key in ("reading_language", "reply_language", "time_zone")}
    resolved = {}
    declared = {}
    for name, record in repos.items():
        if not name.strip() or not isinstance(record, dict):
            raise ValueError("each repository needs an id and a table")
        raw_path = required_text(record, "path")
        resolved[name] = resolve_path(raw_path, root)
        declared[name] = {"path": raw_path}
    return {
        "schema_version": 1,
        "vault_root": config_path.parent,
        "project_root": root,
        "repos": resolved,
        "declared_repos": declared,
        "unmapped_repos": [],
        "machines_path": None,
        "preferences": languages,
    }


def _load_v2(config_path, data, resolved_machines):
    if "workspace" in data:
        raise ValueError("workspace is machine-local and belongs in machines.toml, not portable brain.toml")
    vault_table = required_table(data, "vault")
    vault_info = {"name": required_text(vault_table, "name")}
    vault_id = None
    if "id" in vault_table:
        vault_id = required_text(vault_table, "id")
        vault_info["id"] = vault_id
    preferences = required_table(data, "preferences")
    languages = {key: required_text(preferences, key) for key in ("reading_language", "reply_language", "time_zone")}
    repos_raw = data.get("repos", {})
    if not isinstance(repos_raw, dict):
        raise ValueError("repos must be a table")
    declared = {}
    for name, record in repos_raw.items():
        if not name.strip() or not isinstance(record, dict):
            raise ValueError("each repository needs an id and a table")
        if "path" in record:
            raw_local_path = record["path"]
            if not isinstance(raw_local_path, str) or raw_local_path.strip():
                raise ValueError(
                    f"repos.{name}.path is machine-local and belongs in machines.toml, not portable brain.toml"
                )
        entry = {}
        for field in ("description", "default_branch", "remote"):
            if field in record:
                value = record[field]
                if not isinstance(value, str) or (field != "description" and not value.strip()):
                    kind = "a string" if field == "description" else "a non-empty string"
                    raise ValueError(f"repos.{name}.{field} must be {kind}")
                entry[field] = value
        declared[name] = entry
    if resolved_machines is not None:
        effective_vault_id = vault_id
        if effective_vault_id is None:
            base_machine = load_machines(resolved_machines, vault_id=None)
            vroot_norm = os.path.normcase(str(config_path.parent.resolve()))
            for vid, vpath in base_machine["vault_paths"].items():
                if os.path.normcase(str(vpath)) == vroot_norm:
                    effective_vault_id = vid
                    break
        machine = load_machines(resolved_machines, vault_id=effective_vault_id)
        project_root = machine["project_root"]
        resolved = machine["repos"]
    else:
        project_root = None
        resolved = {}
    return {
        "schema_version": 2,
        "vault": vault_info,
        "vault_root": config_path.parent,
        "project_root": project_root,
        "repos": resolved,
        "declared_repos": declared,
        "unmapped_repos": sorted(name for name in declared if name not in resolved),
        "machines_path": resolved_machines,
        "preferences": languages,
    }


def load_config(path_or_dir, *, machines_path=None):
    config_path, resolved_machines = resolve_vault_config(
        path_or_dir,
        machines_path=None if machines_path is False else machines_path,
    )
    data = tomllib.loads(config_path.read_text(encoding="utf-8-sig"))
    version = data.get("schema_version")
    if type(version) is not int or version not in (1, 2):
        raise ValueError("schema_version must be integer 1 or 2")
    if version == 1:
        return _load_v1(config_path, data, resolved_machines)
    if resolved_machines is None and machines_path is None:
        resolved_machines = _discover_machines_path()
    return _load_v2(config_path, data, resolved_machines)


def _git_toplevel_and_common(path, *, _memo=None) -> tuple[Path | None, Path | None]:
    if path is None:
        return None, None
    raw_target = Path(path).expanduser()
    memo_key = os.path.normcase(os.path.abspath(raw_target))
    if _memo is not None and memo_key in _memo:
        return _memo[memo_key]
    out: tuple[Path | None, Path | None] = (None, None)
    try:
        if not os.path.lexists(raw_target) or has_user_link(raw_target, is_link_fn=is_link):
            if _memo is not None:
                _memo[memo_key] = out
            return out
        probe = raw_target.resolve()
        if probe.is_file():
            probe = probe.parent
        if not probe.is_dir():
            if _memo is not None:
                _memo[memo_key] = out
            return out
        wt_resolved: Path | None = None
        result = run_git(probe, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir", timeout=10)
        lines = [ln.strip() for ln in result.stdout.splitlines() if ln.strip()]
        if result.returncode == 0 and len(lines) == 2 and not any(ln.startswith("--path-format") for ln in lines):
            wt_top = Path(lines[0])
            if has_user_link(wt_top, is_link_fn=is_link) or is_link(wt_top / ".git"):
                if _memo is not None:
                    _memo[memo_key] = out
                return out
            wt_resolved = wt_top.resolve()
            if is_link(wt_resolved / ".git"):
                if _memo is not None:
                    _memo[memo_key] = out
                return out
            common_dir = Path(lines[1]).resolve()
        else:
            top_res = run_git(probe, "rev-parse", "--show-toplevel", timeout=10)
            if top_res.returncode == 0 and (top_raw := top_res.stdout.strip()):
                wt_top = Path(top_raw)
                if has_user_link(wt_top, is_link_fn=is_link) or is_link(wt_top / ".git"):
                    if _memo is not None:
                        _memo[memo_key] = out
                    return out
                wt_resolved = wt_top.resolve()
                if is_link(wt_resolved / ".git"):
                    if _memo is not None:
                        _memo[memo_key] = out
                    return out
            fallback = run_git(probe, "rev-parse", "--git-common-dir", timeout=10)
            raw = fallback.stdout.strip()
            if fallback.returncode != 0 or not raw:
                if _memo is not None:
                    _memo[memo_key] = out
                return out
            common_path = Path(raw)
            common_dir = (common_path if common_path.is_absolute() else probe / common_path).resolve()
        common_root = common_dir.parent.resolve() if common_dir.name.lower() == ".git" else common_dir
        out = (wt_resolved, common_root)
    except (OSError, subprocess.TimeoutExpired):
        out = (None, None)
    if _memo is not None:
        _memo[memo_key] = out
    return out


def git_common_root(path) -> Path | None:
    return _git_toplevel_and_common(path)[1]


def match_repo_for_cwd(config, cwd, *, _memo=None) -> tuple[str | None, Path | None]:
    if not isinstance(config, dict):
        return None, None
    repos = config.get("repos") or {}
    if not repos:
        return None, None
    raw_cwd = Path(cwd if cwd is not None else Path.cwd()).expanduser()
    if has_user_link(raw_cwd, is_link_fn=is_link):
        return None, None
    target = raw_cwd.resolve()
    prefix_matches = []
    for repo_id, raw_repo_path in repos.items():
        repo_path = Path(raw_repo_path).resolve()
        if target.is_relative_to(repo_path):
            prefix_matches.append((len(repo_path.parts), repo_id, repo_path))
    if prefix_matches:
        _, best_id, best_path = max(prefix_matches, key=lambda item: (item[0], item[1]))
        if is_link(best_path / ".git"):
            return None, None
        return best_id, best_path
    cwd_common = _git_toplevel_and_common(raw_cwd, _memo=_memo)[1]
    if cwd_common is None:
        return None, None
    cwd_common_norm = os.path.normcase(str(cwd_common))
    for repo_id in sorted(repos):
        repo_path = Path(repos[repo_id]).resolve()
        if os.path.normcase(str(repo_path)) == cwd_common_norm:
            return repo_id, repo_path
    for repo_id in sorted(repos):
        repo_path = Path(repos[repo_id]).resolve()
        if not repo_path.is_dir():
            continue
        mapped_common = _git_toplevel_and_common(repo_path, _memo=_memo)[1]
        if mapped_common is not None and os.path.normcase(str(mapped_common)) == cwd_common_norm:
            return repo_id, repo_path
    return None, None


def _inspect_vault_dir(vdir: Path) -> tuple[Path | None, str | None]:
    if is_link(vdir):
        return None, SYMLINK_CONFIG_ERROR
    if not vdir.is_dir():
        return None, f"vault directory is missing or inaccessible: {vdir}"
    for name in ("brain.toml", "vault.toml"):
        candidate = vdir / name
        if os.path.lexists(candidate):
            if is_link(candidate):
                return None, SYMLINK_CONFIG_ERROR
            if candidate.is_file():
                return candidate.resolve(), None
    return None, None


def _walk_cwd_for_vault(active_cwd: Path, prod_root: Path | None = None):
    prod_abs = Path(os.path.abspath(prod_root)) if prod_root is not None else None
    prod_vault_norm = os.path.normcase(str(prod_abs / "vault")) if prod_abs is not None else None
    for folder in (active_cwd, *active_cwd.parents):
        candidates = [
            (folder / "brain.toml", folder),
            (folder / "vault.toml", folder),
        ]
        if (
            folder == active_cwd
            or (folder / "core/scripts/config.py").is_file()
            or (folder / "core/scripts").is_dir()
        ):
            candidates.extend(
                (
                    (folder / "vault" / "brain.toml", folder / "vault"),
                    (folder / "vault" / "vault.toml", folder / "vault"),
                )
            )
        for cfg_cand, vdir in candidates:
            if prod_abs is not None:
                vdir_abs = Path(os.path.abspath(vdir))
                if vdir_abs.is_relative_to(prod_abs) and os.path.normcase(str(vdir_abs)) != prod_vault_norm:
                    continue
            if not os.path.lexists(cfg_cand):
                continue
            if is_link(vdir) or is_link(cfg_cand):
                return vdir.absolute(), None, SYMLINK_CONFIG_ERROR
            if cfg_cand.is_file():
                return vdir.resolve(), cfg_cand.resolve(), None
    return None, None, None


def _select_vault_from_machines(m_path: Path, active_cwd: Path, *, strict_default_vault: bool = False, _memo=None):
    _, raw_m = _read_machines_data(m_path)
    m_info = load_machines(m_path, vault_id=None)
    vaults_raw = raw_m.get("vaults") if isinstance(raw_m.get("vaults"), dict) else {}
    default_vault = m_info["default_vault"]
    default_norm = os.path.normcase(str(default_vault)) if default_vault is not None else None

    entries: list[tuple[str | None, Path]] = list(m_info["vault_paths"].items())
    listed_norms = {os.path.normcase(str(p)) for _, p in entries}
    if default_vault is not None and default_norm not in listed_norms:
        entries.append((None, default_vault))

    matched_candidates = []
    existing_named_vaults = []
    seen_named = set()

    for vid, vpath in entries:
        if not os.path.lexists(vpath) or is_link(vpath) or not vpath.is_dir():
            continue
        vnorm = os.path.normcase(str(vpath))
        if vid is not None and vnorm not in seen_named:
            seen_named.add(vnorm)
            existing_named_vaults.append(vpath)
        try:
            v_cfg_path, _ = resolve_vault_config(vpath)
            v_raw = tomllib.loads(v_cfg_path.read_text(encoding="utf-8-sig"))
            v_ver = v_raw.get("schema_version")
            v_cfg = load_config(v_cfg_path, machines_path=m_path if v_ver == 2 else False)
        except (OSError, ValueError, tomllib.TOMLDecodeError):
            continue
        rid, rpath = match_repo_for_cwd(v_cfg, active_cwd, _memo=_memo)
        if rid is not None and rpath is not None:
            v_entry = vaults_raw.get(vid) if (vid is not None and isinstance(vaults_raw.get(vid), dict)) else {}
            v_repos = v_entry.get("repos") if isinstance(v_entry.get("repos"), dict) else {}
            in_vault_repos = 1 if rid in v_repos else 0
            in_declared = 1 if rid in v_cfg.get("declared_repos", {}) else 0
            is_def = 1 if (default_norm is not None and vnorm == default_norm) else 0
            if not (in_vault_repos or in_declared or is_def):
                continue
            score = (in_vault_repos, in_declared, is_def, len(rpath.parts))
            matched_candidates.append((score, vpath, v_cfg_path, v_cfg, rid, rpath))

    if matched_candidates:
        matched_candidates.sort(key=lambda item: item[0], reverse=True)
        _, best_vpath, best_cfg_path, best_cfg, best_rid, best_rpath = matched_candidates[0]
        return best_vpath, best_cfg_path, best_cfg, best_rid, best_rpath

    if default_vault is not None:
        if os.path.lexists(default_vault) and (is_link(default_vault) or default_vault.is_dir()):
            return default_vault, None, None, None, None
        if strict_default_vault:
            raise ValueError(f"default_vault directory is missing or inaccessible: {default_vault}")

    if len(existing_named_vaults) == 1:
        return existing_named_vaults[0], None, None, None, None

    return None, None, None, None, None


def _has_nested_git_marker(child: Path, root: Path) -> bool:
    cur = child
    while cur != root and cur.parent != cur:
        if os.path.lexists(cur / ".git"):
            return True
        cur = cur.parent
    return False


def _detect_active_worktree(
    raw_cwd: Path, active_cwd: Path, matched_repo_path: Path | None, *, _memo=None
) -> tuple[Path | None, bool]:
    if matched_repo_path is None or has_user_link(raw_cwd, is_link_fn=is_link):
        return None, False
    repo_resolved = Path(matched_repo_path).resolve()
    if active_cwd.is_relative_to(repo_resolved) and not _has_nested_git_marker(active_cwd, repo_resolved):
        return None, False
    wt_resolved, _ = _git_toplevel_and_common(raw_cwd, _memo=_memo)
    if wt_resolved is None:
        return None, False
    if os.path.normcase(str(wt_resolved)) == os.path.normcase(str(repo_resolved)):
        return None, False
    return wt_resolved, True


def effective_repo_config(config, ctx):
    if not isinstance(config, dict) or not isinstance(ctx, dict):
        return config
    wt_path = ctx.get("active_worktree_path")
    repo_id = ctx.get("matched_repo_id")
    if wt_path is None or not repo_id:
        return config
    repos = config.get("repos")
    if not isinstance(repos, dict):
        return config
    return {**config, "repos": {**repos, repo_id: Path(wt_path)}}


def _ctx(
    vault_root,
    *,
    config_path=None,
    machines_path=None,
    config=None,
    config_error=None,
    repo_id=None,
    repo_path=None,
    active_worktree_path=None,
    is_worktree=False,
):
    return {
        "config_path": config_path,
        "vault_root": vault_root,
        "machines_path": machines_path,
        "config": config,
        "config_error": config_error,
        "matched_repo_id": repo_id,
        "matched_repo_path": repo_path,
        "active_worktree_path": active_worktree_path,
        "is_worktree": bool(is_worktree),
    }


def has_explicit_override(*, vault=None, config=None, machines=None) -> bool:
    if vault is not None or config is not None or (machines is not None and machines is not False):
        return True
    for key in ("UZIME_BRAIN_VAULT", "UZIME_BRAIN_CONFIG", "UZIME_BRAIN_MACHINES"):
        val = os.environ.get(key)
        if val is not None and val != "":
            return True
    return False


def resolve_runtime_context(*, vault=None, config=None, machines=None, cwd=None, product_root=PRODUCT) -> dict:
    raw_cwd = Path(cwd if cwd is not None else Path.cwd()).expanduser()
    cwd_has_link = has_user_link(raw_cwd, is_link_fn=is_link)
    active_cwd = Path(os.path.abspath(raw_cwd)) if cwd_has_link else raw_cwd.resolve()
    prod_root = Path(product_root if product_root is not None else PRODUCT).expanduser().resolve()
    git_memo: dict = {}
    is_checkout = (prod_root / ".git").exists()
    fallback_vault = (prod_root / "vault").resolve() if is_checkout else None

    if config is not None and _is_blank_path(config):
        return _ctx(None, config_error="config path must be a non-empty path")
    if vault is not None and _is_blank_path(vault):
        return _ctx(None, config_error="vault path must be a non-empty path")

    env_cfg = os.environ.get("UZIME_BRAIN_CONFIG")
    if config is None and env_cfg is not None and env_cfg != "" and not env_cfg.strip():
        return _ctx(None, config_error="config path must be a non-empty path")
    env_vault = os.environ.get("UZIME_BRAIN_VAULT")
    if vault is None and env_vault is not None and env_vault != "" and not env_vault.strip():
        return _ctx(None, config_error="vault path must be a non-empty path")
    env_machines = os.environ.get("UZIME_BRAIN_MACHINES")
    if machines is None and env_machines is not None and env_machines != "" and not env_machines.strip():
        return _ctx(None, config_error="machines_path must be a non-empty path")

    explicit_config = config if config is not None else (env_cfg or None)
    explicit_vault = vault if vault is not None else (env_vault or None)

    config_error = None
    machines_arg, explicit_machines_path, env_machines_path = None, None, None
    if machines is False:
        machines_arg = False
    elif machines is not None:
        if _is_blank_path(machines):
            config_error = "machines_path must be a non-empty path"
        else:
            m_target = Path(machines).expanduser()
            if is_link(m_target):
                config_error = SYMLINK_CONFIG_ERROR
            else:
                explicit_machines_path = m_target.resolve()
                machines_arg = explicit_machines_path
    elif env_machines:
        m_target = Path(env_machines).expanduser()
        if is_link(m_target):
            config_error = SYMLINK_CONFIG_ERROR
        else:
            env_machines_path = m_target.resolve()
    override_machines_path = explicit_machines_path or env_machines_path

    vault_root = config_path = preloaded_cfg = matched_repo_id = matched_repo_path = None
    explicit_v_raw = Path(explicit_vault).expanduser() if explicit_vault is not None else None
    explicit_v_dir = None
    if explicit_v_raw is not None:
        if is_link(explicit_v_raw):
            vault_root = explicit_v_raw.absolute()
            config_error = config_error or SYMLINK_CONFIG_ERROR
        elif explicit_v_raw.is_file() and explicit_v_raw.suffix.lower() == ".toml":
            if is_link(explicit_v_raw.parent):
                config_error = config_error or SYMLINK_CONFIG_ERROR
            else:
                explicit_v_dir = explicit_v_raw.resolve().parent
        elif explicit_v_raw.is_dir():
            explicit_v_dir = explicit_v_raw.resolve()
        else:
            vault_root = explicit_v_raw.resolve() if os.path.lexists(explicit_v_raw) else explicit_v_raw.absolute()
            config_error = config_error or f"vault directory is missing or inaccessible: {explicit_v_raw}"

    if explicit_config is not None:
        raw_cfg = Path(explicit_config).expanduser()
        if is_link(raw_cfg):
            vault_root = explicit_v_dir
            config_error = config_error or SYMLINK_CONFIG_ERROR
        elif raw_cfg.is_dir():
            if config_error is None:
                config_path, config_error = _inspect_vault_dir(raw_cfg)
                if config_path is None and config_error is None:
                    config_error = f"no brain.toml or vault.toml found in {raw_cfg.resolve()}"
            vault_root = explicit_v_dir if config_error is not None else (explicit_v_dir or raw_cfg.resolve())
        else:
            config_path = raw_cfg.resolve()
            vault_root = explicit_v_dir
    elif explicit_v_raw is not None and config_error is None:
        if explicit_v_raw.is_file() and explicit_v_raw.suffix.lower() == ".toml":
            config_path = explicit_v_raw.resolve()
            vault_root = explicit_v_dir
        else:
            vault_root = explicit_v_dir
            config_path, config_error = _inspect_vault_dir(explicit_v_raw)
    elif explicit_v_raw is None:
        if override_machines_path is not None:
            if config_error is None and machines_arg is not False:
                try:
                    sel = _select_vault_from_machines(override_machines_path, active_cwd, strict_default_vault=True, _memo=git_memo)
                    if sel[0] is not None:
                        vault_root, config_path, preloaded_cfg, matched_repo_id, matched_repo_path = sel
                except (OSError, ValueError, tomllib.TOMLDecodeError) as error:
                    config_error = str(error)
            if vault_root is None and config_error is None:
                walk_vault, walk_cfg, walk_err = _walk_cwd_for_vault(active_cwd, prod_root)
                if walk_err is not None:
                    vault_root, config_error = walk_vault, config_error or walk_err
                elif walk_vault is not None:
                    vault_root, config_path = walk_vault, walk_cfg
        else:
            walk_vault, walk_cfg, walk_err = _walk_cwd_for_vault(active_cwd, prod_root)
            if walk_err is not None:
                vault_root, config_error = walk_vault, config_error or walk_err
            elif walk_vault is not None:
                vault_root, config_path = walk_vault, walk_cfg
            elif config_error is None and machines_arg is not False:
                try:
                    cand_machines = _discover_machines_path()
                    if cand_machines is not None:
                        sel = _select_vault_from_machines(cand_machines, active_cwd, _memo=git_memo)
                        if sel[0] is not None:
                            vault_root, config_path, preloaded_cfg, matched_repo_id, matched_repo_path = sel
                except (OSError, ValueError, tomllib.TOMLDecodeError) as error:
                    config_error = str(error)
        if vault_root is None and is_checkout and not (override_machines_path is not None and config_error is not None):
            raw_fb = prod_root / "vault"
            if is_link(raw_fb):
                vault_root, config_error = raw_fb.absolute(), config_error or SYMLINK_CONFIG_ERROR
            else:
                vault_root = fallback_vault

    loaded_cfg = preloaded_cfg
    final_machines = loaded_cfg["machines_path"] if loaded_cfg is not None else override_machines_path
    if loaded_cfg is None and config_error is None:
        try:
            if config_path is None and vault_root is not None:
                config_path, config_error = _inspect_vault_dir(vault_root)
            if config_path is not None and config_error is None:
                loaded_cfg = load_config(config_path, machines_path=machines_arg)
                vault_root = explicit_v_dir if explicit_v_dir is not None else loaded_cfg["vault_root"]
                final_machines = loaded_cfg["machines_path"]
                matched_repo_id, matched_repo_path = match_repo_for_cwd(loaded_cfg, active_cwd, _memo=git_memo)
        except (OSError, ValueError, tomllib.TOMLDecodeError) as error:
            config_error, loaded_cfg = str(error), None
            if explicit_config is not None and explicit_v_dir is None:
                vault_root = None

    active_wt_path, is_wt = (
        _detect_active_worktree(raw_cwd, active_cwd, matched_repo_path, _memo=git_memo)
        if matched_repo_id is not None and matched_repo_path is not None and not cwd_has_link
        else (None, False)
    )
    return _ctx(
        vault_root,
        config_path=config_path,
        machines_path=final_machines,
        config=loaded_cfg,
        config_error=config_error,
        repo_id=matched_repo_id,
        repo_path=matched_repo_path,
        active_worktree_path=active_wt_path,
        is_worktree=is_wt,
    )


IDENTITY_LINES = (("Reading language", "reading_language"), ("Reply language", "reply_language"), ("Time zone", "time_zone"))


def identity_warnings(config_path, preferences):
    """Compare the language and time-zone lines of Me.local.md, if it sits next to the configuration, with the configuration.

    The configuration is what Brain's tools read; Me.local.md is the human-facing copy. Disagreement is reported, never
    treated as invalid, and nothing is read beyond these three lines.
    """
    identity = Path(config_path).resolve().parent / "Me.local.md"
    if is_link(identity):
        return []
    try:
        text = identity.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return []
    warnings = []
    for label, key in IDENTITY_LINES:
        match = re.search(rf"^- {re.escape(label)}:[ \t]*(\S.*?)[ \t]*$", text, re.MULTILINE)
        if match and match.group(1).casefold() != preferences[key].casefold():
            warnings.append(
                f"{label} is '{match.group(1)}' in Me.local.md but '{preferences[key]}' in the configuration; "
                "Brain's tools use the configuration, so make them match"
            )
    return warnings


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Read and validate an explicit local or portable vault configuration")
    parser.add_argument("config", help="Path to vault.toml, brain.toml, or a vault directory containing one")
    parser.add_argument("--machines", default=None, help="Optional machines.toml mapping file for brain.toml")
    args = parser.parse_args(argv)
    try:
        config_path, resolved_machines = resolve_vault_config(args.config, machines_path=args.machines)
        result = load_config(config_path, machines_path=resolved_machines)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as error:
        print(f"Invalid configuration: {error}", file=sys.stderr)
        return 1
    if result["schema_version"] == 1:
        report = {"status": "valid", "repositories": len(result["repos"])}
    else:
        report = {
            "status": "valid",
            "schema_version": 2,
            "vault": result["vault"]["name"],
            "repositories": len(result["repos"]),
            "declared_repositories": len(result["declared_repos"]),
            "unmapped_repositories": result["unmapped_repos"],
        }
    warnings = identity_warnings(config_path, result["preferences"])
    if warnings:
        report["warnings"] = warnings
        for warning in warnings:
            print(f"Warning: {warning}", file=sys.stderr)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
