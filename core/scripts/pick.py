import argparse
from collections import deque
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from _common import ID_RE as ID, atomic_write, check_repository, is_link
from config import load_config, load_machines, resolve_vault_config

SKIP = {"node_modules", "vendor", "__pycache__", "venv", "dist", "build", "target"}
MANIFESTS = (
    "package.json", "composer.json", "pyproject.toml", "requirements.txt", "Cargo.toml", "go.mod", "pom.xml",
    "build.gradle", "Gemfile", "pubspec.yaml", "Package.swift", "docker-compose.yml",
    "README.md", "AGENTS.md", "CLAUDE.md", "docs/process.md",
)
LIMIT = 200


def _load(config_path, machines_path):
    return load_config(config_path) if machines_path is None else load_config(config_path, machines_path=machines_path)


def slug(name):
    value = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:64].strip("-")
    return value or "project"


def find_repositories(root, depth):
    found, queue = [], deque([(root, 0)])
    while queue and len(found) < LIMIT:
        folder, level = queue.popleft()
        try:
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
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


def cmd_list(args):
    config = _load(args.config, args.machines)
    root = config["project_root"]
    if root is None or not root.is_dir():
        raise ValueError("workspace.project_root is missing or not a folder")
    mapped = {path: repo_id for repo_id, path in config["repos"].items()}
    taken = set(config["repos"])
    candidates = []
    for path in find_repositories(root, args.depth):
        resolved = path.resolve()
        existing = mapped.get(resolved)
        suggestion = existing or unique_id(slug(path.name), taken)
        taken.add(suggestion)
        candidates.append({
            "path": str(resolved),
            "folder": path.name,
            "suggested_id": suggestion,
            "already_mapped_as": existing,
            "found": [name for name in MANIFESTS if (resolved / name).is_file()],
        })
    print(json.dumps({
        "project_root": str(root),
        "depth": args.depth,
        "candidates": candidates,
        "truncated": len(candidates) >= LIMIT,
    }, indent=2))
    return 0


def relative_or_absolute(path, root):
    if root is None:
        return str(path)
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def cmd_map(args):
    config_path, _ = resolve_vault_config(args.config)
    raw_machines = Path(args.machines).expanduser().absolute() if args.machines is not None else None
    machines_path = None
    existed = True
    if raw_machines is not None:
        if is_link(raw_machines):
            raise ValueError("machines.toml must not be a symbolic link")
        machines_path = raw_machines.resolve()
        if not machines_path.parent.is_dir():
            raise ValueError("machines.toml parent folder does not exist")
        existed = machines_path.exists()
        if existed:
            config = load_config(config_path, machines_path=machines_path)
        else:
            config = load_config(config_path)
            if config.get("schema_version") == 1:
                raise ValueError("machines.toml is only supported with schema_version 2 (brain.toml)")
    else:
        config = load_config(config_path)
        if config.get("schema_version") == 2:
            raise ValueError("brain.toml is portable; pass --machines PATH to write machine-local repository paths")
    if not ID.fullmatch(args.id):
        raise ValueError("id must be lowercase letters, digits and hyphens, at most 64 characters")
    if args.id in config["repos"]:
        raise ValueError(f"id {args.id!r} is already mapped; an existing mapping is never changed")
    path = Path(args.path).expanduser().resolve()
    check_repository(path)
    for repo_id, mapped in config["repos"].items():
        if mapped == path:
            raise ValueError(f"this repository is already mapped as {repo_id!r}")
    is_v2 = config.get("schema_version") == 2
    if is_v2:
        top_root = load_machines(machines_path, vault_id=None)["project_root"] if existed else None
        base = top_root if top_root is not None else machines_path.parent
    else:
        base = config["project_root"]
    value = relative_or_absolute(path, base)
    entry = f"\n[repos.{args.id}]\npath = {json.dumps(value, ensure_ascii=False)}\n"
    report = {"config": str(config_path), "id": args.id, "path": value, "resolved": str(path), "applied": False}
    if is_v2:
        report["machines"] = str(machines_path)
    if not args.apply:
        report["would_append"] = entry.strip("\n") if existed else f"schema_version = 1\n{entry}".strip("\n")
        print(json.dumps(report, indent=2))
        return 0
    target = machines_path if is_v2 else config_path
    if existed:
        original = target.read_bytes()
        text = original.decode("utf-8")
        separator = "" if not text or text.endswith("\n") else "\n"
        atomic_write(target, (text + separator + entry).encode("utf-8"))
    else:
        original = None
        atomic_write(target, f"schema_version = 1\n{entry}".encode("utf-8"))
    try:
        reloaded = load_config(config_path, machines_path=machines_path) if is_v2 else load_config(config_path)
        if reloaded["repos"].get(args.id) != path:
            raise ValueError("the updated configuration does not resolve to the chosen repository")
    except (OSError, ValueError):
        if original is not None:
            atomic_write(target, original)
        else:
            target.unlink(missing_ok=True)
        raise
    report["applied"] = True
    print(json.dumps(report, indent=2))
    return 0


def cmd_resolve(args):
    config = _load(args.config, args.machines)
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
        print(json.dumps(report, indent=2))
        return 0
    cwd = Path(args.cwd if args.cwd is not None else ".").expanduser().resolve()
    matches = [
        (len(repo_path.parts), repo_id, repo_path)
        for repo_id, repo_path in config["repos"].items()
        if cwd.is_relative_to(repo_path)
    ]
    if not matches:
        raise ValueError(f"{cwd} is not inside any mapped repository")
    _, repo_id, repo_path = max(matches, key=lambda item: (item[0], item[1]))
    report = {
        "id": repo_id,
        "path": str(repo_path),
        "cwd": str(cwd),
        "relative": cwd.relative_to(repo_path).as_posix(),
        "has_process": (repo_path / "docs/process.md").is_file(),
    }
    print(json.dumps(report, indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser(description="List local Git repositories under the project root and map a chosen one")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="show candidate repositories; reads folder names only, writes nothing")
    listing.add_argument("config", type=Path)
    listing.add_argument("--machines", type=Path, default=None, help="Optional machines.toml mapping file for brain.toml")
    listing.add_argument("--depth", type=int, default=2, choices=range(1, 5), metavar="1-4")
    mapping = commands.add_parser("map", help="append one repository entry to vault.toml or --machines (dry run unless --apply)")
    mapping.add_argument("config", type=Path)
    mapping.add_argument("--machines", type=Path, default=None, help="Machine-local machines.toml target when config is brain.toml")
    mapping.add_argument("--id", required=True)
    mapping.add_argument("--path", required=True)
    mapping.add_argument("--apply", action="store_true")
    resolve = commands.add_parser("resolve", help="resolve a mapped repository by id or working directory; writes nothing")
    resolve.add_argument("config", type=Path)
    resolve.add_argument("--machines", type=Path, default=None, help="Optional machines.toml mapping file for brain.toml")
    target = resolve.add_mutually_exclusive_group()
    target.add_argument("--id", help="mapped repository id from vault.toml or machines.toml")
    target.add_argument("--cwd", type=Path, help="directory inside a mapped repository (defaults to current directory)")
    args = parser.parse_args()
    try:
        return {"list": cmd_list, "map": cmd_map, "resolve": cmd_resolve}[args.command](args)
    except (OSError, ValueError, UnicodeDecodeError, subprocess.TimeoutExpired) as error:
        print(f"Cannot run picker command: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
