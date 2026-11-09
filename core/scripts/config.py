import argparse
import json
import re
import sys
import tomllib
from pathlib import Path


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


def load_config(path):
    path = Path(path).resolve()
    with path.open("rb") as stream:
        data = tomllib.load(stream)
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("schema_version must be integer 1")
    workspace = required_table(data, "workspace")
    preferences = required_table(data, "preferences")
    repos = required_table(data, "repos")
    root = resolve_path(required_text(workspace, "project_root"), path.parent)
    languages = {key: required_text(preferences, key) for key in ("reading_language", "reply_language", "time_zone")}
    resolved = {}
    for name, record in repos.items():
        if not name.strip() or not isinstance(record, dict):
            raise ValueError("each repository needs an id and a table")
        resolved[name] = resolve_path(required_text(record, "path"), root)
    return {"project_root": root, "repos": resolved, "preferences": languages}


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
    parser = argparse.ArgumentParser(description="Read and validate an explicit local workspace configuration")
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    try:
        result = load_config(args.config)
    except (OSError, ValueError) as error:
        print(f"Invalid configuration: {error}", file=sys.stderr)
        return 1
    report = {"status": "valid", "repositories": len(result["repos"])}
    warnings = identity_warnings(args.config, result["preferences"])
    if warnings:
        report["warnings"] = warnings
        for warning in warnings:
            print(f"Warning: {warning}", file=sys.stderr)
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
