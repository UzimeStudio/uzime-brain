import argparse
from collections import deque
from contextlib import nullcontext, suppress
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
_PRODUCT_DIR = str(Path(__file__).resolve().parents[2])
for _p in (_PRODUCT_DIR, _SCRIPTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.scripts._common import (  # noqa: E402
    ID_RE as ID,
    PRODUCT,
    _sync_sibling_alias,
    atomic_write,
    check_repository,
    configure_utf8_stdio,
    file_lock,
    first_link_ancestor,
    has_user_link,
    is_link,
    run_git,
    slugify,
    toml_basic_string,
)
_sync_sibling_alias("config")
from core.scripts.config import _default_machines_candidate, _git_toplevel_and_common, git_common_root, load_config, load_machines, match_repo_for_cwd, resolve_vault_config  # noqa: E402
_sync_sibling_alias("config")
_sync_sibling_alias("pick", sys.modules.get(__name__))

_ENV_LINKS = frozenset(
    anc for base in (PRODUCT, Path(tempfile.gettempdir())) for anc in (base, *base.parents) if is_link(anc)
)

SKIP = {"node_modules", "vendor", "__pycache__", "venv", "dist", "build", "target"}
MANIFESTS = (
    "package.json", "composer.json", "pyproject.toml", "requirements.txt", "Cargo.toml", "go.mod", "pom.xml",
    "build.gradle", "Gemfile", "pubspec.yaml", "Package.swift", "docker-compose.yml",
    "README.md", "AGENTS.md", "CLAUDE.md", "docs/process.md",
)
LIMIT = 200


def find_repositories(root, depth):
    found, queue = [], deque([(root, 0)])
    while queue and len(found) < LIMIT:
        folder, level = queue.popleft()
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda entry: entry.name)
        except OSError:
            continue
        for entry in entries:
            if len(found) >= LIMIT:
                break
            if entry.name.startswith(".") or entry.name in SKIP or entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                continue
            path = Path(entry.path)
            if is_link(path):
                continue
            if (path / ".git").exists():
                found.append(path)
            elif level + 1 < depth:
                queue.append((path, level + 1))
    return sorted(found)


def unique_id(candidate, taken):
    value, number = candidate, 2
    while value in taken:
        suffix = f"-{number}"
        value, number = candidate[:64 - len(suffix)] + suffix, number + 1
    return value


def _worktree_owner(candidate_path: Path, repos: dict) -> str | None:
    if not repos:
        return None
    cand_norm = os.path.normcase(str(candidate_path))
    for mapped in repos.values():
        if os.path.normcase(str(Path(mapped).resolve())) == cand_norm:
            return None
    cand_common = git_common_root(candidate_path)
    if cand_common is None:
        return None
    cand_common_norm = os.path.normcase(str(cand_common))
    for repo_id in sorted(repos):
        mapped_path = Path(repos[repo_id]).resolve()
        if os.path.normcase(str(mapped_path)) == cand_common_norm:
            return repo_id
    for repo_id in sorted(repos):
        mapped_path = Path(repos[repo_id]).resolve()
        if not mapped_path.is_dir():
            continue
        mapped_common = git_common_root(mapped_path)
        if mapped_common is not None and os.path.normcase(str(mapped_common)) == cand_common_norm:
            return repo_id
    return None


def cmd_list(args):
    config = load_config(args.config, machines_path=args.machines)
    root = config["project_root"]
    if root is None or not root.is_dir():
        raise ValueError("workspace.project_root is missing or not a folder")
    mapped = {os.path.normcase(str(Path(p).resolve())): repo_id for repo_id, p in config["repos"].items()}
    any_mapped_wt = any((Path(p) / ".git").is_file() for p in config["repos"].values())
    taken = set(config["repos"])
    candidates = []
    for path in find_repositories(root, args.depth):
        resolved = path.resolve()
        existing = mapped.get(os.path.normcase(str(resolved)))
        worktree_of = None
        if existing is None and config["repos"] and ((resolved / ".git").is_file() or any_mapped_wt):
            worktree_of = _worktree_owner(resolved, config["repos"])
            if worktree_of is not None:
                existing = worktree_of
        suggestion = existing or unique_id(slugify(path.name), taken)
        taken.add(suggestion)
        entry = {
            "path": str(resolved),
            "folder": path.name,
            "suggested_id": suggestion,
            "already_mapped_as": existing,
            "found": [name for name in MANIFESTS if (resolved / name).is_file()],
        }
        if worktree_of is not None:
            entry["worktree_of"] = worktree_of
        candidates.append(entry)
    print(json.dumps({
        "project_root": str(root),
        "depth": args.depth,
        "candidates": candidates,
        "truncated": len(candidates) >= LIMIT,
    }, indent=2, ensure_ascii=False))
    return 0


def relative_or_absolute(path, root):
    if root is None:
        return str(path)
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _resolve_target_machines(explicit_machines):
    if explicit_machines is not None:
        if (isinstance(explicit_machines, str) and not explicit_machines.strip()) or (
            isinstance(explicit_machines, Path) and not str(explicit_machines).strip()
        ):
            raise ValueError("machines_path must be a non-empty path")
        return Path(explicit_machines).expanduser().absolute(), False
    env_val = os.environ.get("UZIME_BRAIN_MACHINES")
    if env_val is not None:
        if env_val == "":
            raise ValueError(
                "UZIME_BRAIN_MACHINES is empty, which disables default machines.toml discovery; pass --machines PATH explicitly"
            )
        if not env_val.strip():
            raise ValueError("machines_path must be a non-empty path")
        return Path(env_val).expanduser().absolute(), True
    return _default_machines_candidate().absolute(), True


def _check_machines_link_safety(raw_machines: Path) -> Path:
    target = Path(os.path.abspath(raw_machines))
    if is_link(target) or any(cand not in _ENV_LINKS and is_link(cand) for cand in (target, *target.parents)):
        raise ValueError("machines.toml must not be a symbolic link")
    anc = target.parent
    while not os.path.lexists(anc):
        if anc.parent == anc:
            break
        anc = anc.parent
    if is_link(anc) or first_link_ancestor(target, anc) is not None:
        raise ValueError("machines.toml must not be a symbolic link")
    return anc.resolve() / target.relative_to(anc)


def cmd_map(args):
    config_path, _ = resolve_vault_config(args.config)
    raw_cfg = tomllib.loads(config_path.read_text(encoding="utf-8-sig"))
    is_v2 = raw_cfg.get("schema_version") is not True and raw_cfg.get("schema_version") == 2
    machines_path = None
    raw_machines = None
    if not is_v2:
        if args.machines is not None:
            load_config(config_path, machines_path=args.machines)
    else:
        raw_machines, auto_create_parent = _resolve_target_machines(args.machines)
        machines_path = _check_machines_link_safety(raw_machines)
        if not raw_machines.parent.exists():
            if not auto_create_parent:
                raise ValueError("machines.toml parent folder does not exist")
        elif not raw_machines.parent.is_dir():
            raise ValueError("machines.toml parent folder does not exist")
        if os.path.lexists(machines_path) and is_link(machines_path):
            raise ValueError("machines.toml must not be a symbolic link")
    if not ID.fullmatch(args.id):
        raise ValueError("id must be lowercase letters, digits and hyphens, at most 64 characters")
    raw_repo_arg = Path(args.path).expanduser()
    if has_user_link(raw_repo_arg, is_link_fn=is_link) or is_link(raw_repo_arg / ".git"):
        raise ValueError("repository path must not be a symbolic link")
    path = raw_repo_arg.resolve()
    if is_link(path / ".git"):
        raise ValueError("repository path must not be a symbolic link")
    check_repository(path)

    def _load_and_plan():
        if not is_v2:
            existed_local = True
            cfg = load_config(config_path)
        else:
            base_cfg = load_config(config_path, machines_path=False)
            existed_local = os.path.lexists(machines_path)
            if existed_local and is_link(machines_path):
                raise ValueError("machines.toml must not be a symbolic link")
            cfg = load_config(config_path, machines_path=machines_path) if existed_local else base_cfg
        if args.id in cfg["repos"]:
            raise ValueError(f"id {args.id!r} is already mapped; an existing mapping is never changed")
        for repo_id, mapped in cfg["repos"].items():
            if mapped == path:
                raise ValueError(f"this repository is already mapped as {repo_id!r}")
        wt_owner = _worktree_owner(path, cfg["repos"])
        if wt_owner is not None:
            raise ValueError(
                f"this path is a linked Git worktree of already-mapped repository {wt_owner!r}; "
                "linked worktrees share the primary repository's id automatically"
            )
        if is_v2:
            top_root = load_machines(machines_path, vault_id=None)["project_root"] if existed_local else None
            base_dir = top_root if top_root is not None else machines_path.parent
        else:
            base_dir = cfg["project_root"]
        val = relative_or_absolute(path, base_dir)
        ent = f"\n[repos.{args.id}]\npath = {toml_basic_string(val)}\n"
        new_m_text = None
        if is_v2 and not existed_local:
            vroot_toml = toml_basic_string(str(cfg["vault_root"]))
            hdr = ["schema_version = 1", f"default_vault = {vroot_toml}"]
            vid = (cfg.get("vault") or {}).get("id")
            if vid:
                vkey = vid if re.fullmatch(r"[A-Za-z0-9_-]+", vid) else toml_basic_string(vid)
                hdr.extend(["", f"[vaults.{vkey}]", f"path = {vroot_toml}"])
            new_m_text = "\n".join(hdr) + "\n" + ent
        need_declare = is_v2 and (args.id not in cfg.get("declared_repos", {}))
        b_ent = f"\n[repos.{args.id}]\n"
        rep = {"config": str(config_path), "id": args.id, "path": val, "resolved": str(path), "applied": False}
        if is_v2:
            rep["machines"] = str(machines_path)
        return existed_local, ent, new_m_text, need_declare, b_ent, rep

    if not args.apply:
        existed, entry, new_machines_content, needs_brain_declare, brain_entry, report = _load_and_plan()
        report["would_append"] = entry.strip("\n") if existed else new_machines_content.strip("\n")
        if needs_brain_declare:
            report["would_append_brain"] = brain_entry.strip("\n")
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    vault_lock = config_path.parent / ".brain.lock"
    with file_lock(vault_lock):
        target = machines_path if is_v2 else config_path
        created_dirs = []
        if is_v2 and not target.parent.exists():
            missing = []
            cur = target.parent
            while not cur.exists():
                missing.append(cur)
                cur = cur.parent
            for folder in reversed(missing):
                if os.path.lexists(folder):
                    if is_link(folder) or not folder.is_dir():
                        raise ValueError("machines.toml must not be a symbolic link")
                    continue
                try:
                    folder.mkdir()
                    created_dirs.append(folder)
                except FileExistsError:
                    if is_link(folder) or not folder.is_dir():
                        raise ValueError("machines.toml must not be a symbolic link") from None
            _check_machines_link_safety(raw_machines)
        machines_lock_ctx = file_lock(Path(str(machines_path) + ".lock")) if is_v2 else nullcontext()
        with machines_lock_ctx:
            existed, entry, new_machines_content, needs_brain_declare, brain_entry, report = _load_and_plan()
            orig_target = target.read_bytes() if existed else None
            orig_brain = config_path.read_bytes() if needs_brain_declare else None
            written_new_target = None
            try:
                if existed:
                    text = orig_target.decode("utf-8-sig")
                    separator = "" if not text or text.endswith("\n") else "\n"
                    atomic_write(target, (text + separator + entry).encode("utf-8"))
                else:
                    written_new_target = new_machines_content.encode("utf-8")
                    atomic_write(target, written_new_target)
                if needs_brain_declare:
                    b_text = orig_brain.decode("utf-8-sig")
                    b_sep = "" if not b_text or b_text.endswith("\n") else "\n"
                    atomic_write(config_path, (b_text + b_sep + brain_entry).encode("utf-8"))
                reloaded = load_config(config_path, machines_path=machines_path) if is_v2 else load_config(config_path)
                if reloaded["repos"].get(args.id) != path:
                    raise ValueError("the updated configuration does not resolve to the chosen repository")
                if is_v2 and args.id not in reloaded.get("declared_repos", {}):
                    raise ValueError("the updated brain.toml does not declare the chosen repository")
            except (OSError, ValueError):
                if needs_brain_declare and orig_brain is not None:
                    with suppress(OSError, ValueError):
                        atomic_write(config_path, orig_brain)
                if orig_target is not None:
                    with suppress(OSError, ValueError):
                        atomic_write(target, orig_target)
                elif written_new_target is not None:
                    with suppress(OSError):
                        if target.is_file() and not is_link(target) and target.read_bytes() == written_new_target:
                            target.unlink(missing_ok=True)
                for folder in reversed(created_dirs):
                    with suppress(OSError):
                        folder.rmdir()
                raise
    report["applied"] = True
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def cmd_resolve(args):
    config = load_config(args.config, machines_path=args.machines)
    if args.id is not None:
        if args.id in config.get("unmapped_repos", []):
            raise ValueError(f"repository id {args.id!r} is declared in brain.toml but not mapped on this machine")
        if args.id not in config["repos"]:
            raise ValueError(f"repository id {args.id!r} is not mapped")
        repo_path = config["repos"][args.id]
        report = {
            "id": args.id,
            "path": str(repo_path),
            "exists": repo_path.is_dir(),
            "has_process": (repo_path / "docs/process.md").is_file(),
        }
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    raw_cwd = Path(args.cwd if args.cwd is not None else ".").expanduser()
    if has_user_link(raw_cwd, is_link_fn=is_link):
        raise ValueError(f"refusing symlinked working directory: {raw_cwd}")
    cwd = raw_cwd.resolve()
    git_memo: dict = {}
    repo_id, repo_path = match_repo_for_cwd(config, cwd, _memo=git_memo)
    if repo_id is None or repo_path is None:
        raise ValueError(f"{cwd} is not inside any mapped repository")
    wt_root = None
    is_wt = False
    has_nested = False
    if cwd.is_relative_to(repo_path):
        cur = cwd
        while cur != repo_path and cur.parent != cur:
            if os.path.lexists(cur / ".git"):
                has_nested = True
                break
            cur = cur.parent
    if cwd.is_relative_to(repo_path) and not has_nested:
        relative = cwd.relative_to(repo_path).as_posix()
    else:
        wt_root, _ = _git_toplevel_and_common(raw_cwd, _memo=git_memo)
        if wt_root is None:
            raise ValueError(f"refusing symlinked or invalid Git working tree: {raw_cwd}")
        if os.path.normcase(str(wt_root)) != os.path.normcase(str(Path(repo_path).resolve())):
            is_wt = True
        relative = cwd.relative_to(wt_root).as_posix() if cwd.is_relative_to(wt_root) else "."
    report = {
        "id": repo_id,
        "path": str(repo_path),
        "cwd": str(cwd),
        "relative": relative,
        "has_process": (repo_path / "docs/process.md").is_file() or (wt_root is not None and (wt_root / "docs/process.md").is_file()),
    }
    if is_wt and wt_root is not None:
        report["worktree_path"] = str(wt_root)
        report["is_worktree"] = True
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="List local Git repositories under the project root and map a chosen one")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="show candidate repositories; reads folder names only, writes nothing")
    listing.add_argument("config")
    listing.add_argument("--machines", default=None, help="Optional machines.toml mapping file for brain.toml")
    listing.add_argument("--depth", type=int, default=2, choices=range(1, 5), metavar="1-4")
    mapping = commands.add_parser("map", help="append one repository entry to vault.toml or machines.toml (dry run unless --apply)")
    mapping.add_argument("config")
    mapping.add_argument("--machines", default=None, help="Optional machines.toml target when config is brain.toml (defaults to UZIME_BRAIN_MACHINES or ~/.config/uzime-brain/machines.toml)")
    mapping.add_argument("--id", required=True)
    mapping.add_argument("--path", required=True)
    mapping.add_argument("--apply", action="store_true")
    resolve = commands.add_parser("resolve", help="resolve a mapped repository by id or working directory; writes nothing")
    resolve.add_argument("config")
    resolve.add_argument("--machines", default=None, help="Optional machines.toml mapping file for brain.toml")
    target = resolve.add_mutually_exclusive_group()
    target.add_argument("--id", help="mapped repository id from vault.toml or machines.toml")
    target.add_argument("--cwd", type=Path, help="directory inside a mapped repository (defaults to current directory)")
    args = parser.parse_args(argv)
    try:
        return {"list": cmd_list, "map": cmd_map, "resolve": cmd_resolve}[args.command](args)
    except (OSError, ValueError, UnicodeDecodeError, tomllib.TOMLDecodeError, subprocess.TimeoutExpired) as error:
        print(f"Cannot run picker command: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
