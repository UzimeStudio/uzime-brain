import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

DEFAULT_MACHINES_PATH = Path("~/.config/uzime-brain/machines.toml")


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


def resolve_vault_config(vault_or_config, *, machines_path=None):
    target = Path(vault_or_config).expanduser()
    if target.is_dir():
        brain = target / "brain.toml"
        vault = target / "vault.toml"
        if brain.is_file():
            config_path = brain.resolve()
        elif vault.is_file():
            config_path = vault.resolve()
        else:
            raise ValueError(f"no brain.toml or vault.toml found in {target.resolve()}")
    else:
        config_path = target.resolve()
    if machines_path is not None:
        if isinstance(machines_path, str) and not machines_path.strip():
            raise ValueError("machines_path must be a non-empty path")
        resolved_machines = Path(machines_path).expanduser().resolve()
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


def load_machines(path, *, vault_id=None):
    machines_file = Path(path).expanduser().resolve()
    with machines_file.open("rb") as stream:
        data = tomllib.load(stream)
    version = data.get("schema_version")
    if type(version) is not int or version != 1:
        raise ValueError("machines.toml schema_version must be integer 1")
    project_root = None
    if "workspace" in data:
        workspace = required_table(data, "workspace")
        if "project_root" in workspace:
            project_root = resolve_path(required_text(workspace, "project_root"), machines_file.parent)
    base = project_root if project_root is not None else machines_file.parent
    mapped = {}
    if "repos" in data:
        mapped.update(_load_repo_paths(required_table(data, "repos"), base, "machines.toml"))
    if "vaults" in data:
        vaults = required_table(data, "vaults")
        for vid, vrecord in vaults.items():
            if not vid.strip() or not isinstance(vrecord, dict):
                raise ValueError("each vault entry in machines.toml needs an id and a table")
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
    return {"project_root": project_root, "repos": mapped, "machines_path": machines_file}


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
        machine = load_machines(resolved_machines, vault_id=vault_id)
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


def load_config(path, *, machines_path=None):
    config_path, resolved_machines = resolve_vault_config(path, machines_path=machines_path)
    with config_path.open("rb") as stream:
        data = tomllib.load(stream)
    version = data.get("schema_version")
    if type(version) is not int or version not in (1, 2):
        raise ValueError("schema_version must be integer 1 or 2")
    if version == 1:
        return _load_v1(config_path, data, resolved_machines)
    return _load_v2(config_path, data, resolved_machines)


IDENTITY_LINES = (("Reading language", "reading_language"), ("Reply language", "reply_language"), ("Time zone", "time_zone"))


def identity_warnings(config_path, preferences):
    """Compare the language and time-zone lines of Me.local.md, if it sits next to the configuration, with the configuration.

    The configuration is what Brain's tools read; Me.local.md is the human-facing copy. Disagreement is reported, never
    treated as invalid, and nothing is read beyond these three lines.
    """
    identity = Path(config_path).resolve().parent / "Me.local.md"
    try:
        text = identity.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    warnings = []
    for label, key in IDENTITY_LINES:
        match = re.search(rf"^- {re.escape(label)}:[ \t]*(\S.*?)[ \t]*$", text, re.MULTILINE)
        if match and match.group(1).casefold() != preferences[key].casefold():
            warnings.append(f"{label} is '{match.group(1)}' in Me.local.md but '{preferences[key]}' in the configuration; "
                            "Brain's tools use the configuration, so make them match")
    return warnings


def main():
    parser = argparse.ArgumentParser(description="Read and validate an explicit local or portable vault configuration")
    parser.add_argument("config", type=Path, help="Path to vault.toml, brain.toml, or a vault directory containing one")
    parser.add_argument("--machines", type=Path, default=None, help="Optional machines.toml mapping file for brain.toml")
    args = parser.parse_args()
    try:
        config_path, resolved_machines = resolve_vault_config(args.config, machines_path=args.machines)
        result = load_config(config_path, machines_path=resolved_machines)
    except (OSError, ValueError) as error:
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
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
