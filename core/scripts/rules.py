import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

RULES = Path(__file__).resolve().parents[1] / "rules"
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
LABEL = re.compile(r"[a-z0-9]{1,16}")


def load_catalog():
    with (RULES / "catalog.toml").open("rb") as stream:
        data = tomllib.load(stream)
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("catalog schema_version must be integer 1")
    rules = {}
    for entry in data.get("rule", []):
        rule_id = entry.get("id")
        if not isinstance(rule_id, str) or not ID.fullmatch(rule_id) or rule_id in rules:
            raise ValueError(f"invalid or duplicate rule id {rule_id!r}")
        file = RULES / str(entry.get("file"))
        if file.parent != RULES or not file.is_file():
            raise ValueError(f"rule {rule_id}: file must be a fragment inside core/rules")
        if not isinstance(entry.get("default"), bool) or not isinstance(entry.get("summary"), str):
            raise ValueError(f"rule {rule_id}: needs a boolean default and a summary")
        rules[rule_id] = {"id": rule_id, "file": str(file), "default": entry["default"], "summary": entry["summary"],
                          "characters": len(file.read_text(encoding="utf-8"))}
    return rules


def build_spec(rules, chosen, targets):
    lines = ["schema_version = 1", ""]
    for rule_id in chosen:
        for label, target in targets:
            lines += ["[[item]]", f'id = "{rule_id}-{label}"', 'kind = "block"',
                      f"target = {json.dumps(str(target))}", f"source = {json.dumps(rules[rule_id]['file'])}", ""]
    return "\n".join(lines)


def parse_target(value):
    label, separator, path = value.partition("=")
    if not separator or not LABEL.fullmatch(label):
        raise ValueError("--target must look like label=path, with a short lowercase label such as claude")
    target = Path(path).expanduser()
    if not target.is_absolute():
        raise ValueError("--target path must be absolute or start with ~")
    return label, target


def cmd_list(args):
    print(json.dumps({"rules": list(load_catalog().values())}, indent=2))
    return 0


def cmd_spec(args):
    rules = load_catalog()
    chosen = list(dict.fromkeys(args.rule))
    if args.defaults:
        chosen = list(dict.fromkeys(chosen + [rule["id"] for rule in rules.values() if rule["default"]]))
    if not chosen:
        raise ValueError("choose rules explicitly with --rule, or pass --defaults to take the pre-selected ones")
    unknown = [rule for rule in chosen if rule not in rules]
    if unknown:
        raise ValueError("unknown rule: " + ", ".join(unknown))
    targets = [parse_target(value) for value in args.target]
    if not targets or len({label for label, _ in targets}) != len(targets):
        raise ValueError("give at least one --target with a unique label")
    output = Path(args.output).absolute()
    if output.exists() or output.is_symlink():
        raise ValueError("output exists; choose a new path (an existing spec is never overwritten)")
    if not output.parent.is_dir():
        raise ValueError("output folder does not exist")
    output.write_text(build_spec(rules, chosen, targets), encoding="utf-8", newline="\n")
    print(json.dumps({"spec": str(output), "rules": chosen, "targets": [str(path) for _, path in targets],
                      "next": "preview it with core/scripts/install.py plan; nothing has been installed"}, indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser(description="List the shared code rules and write an install spec for the ones you choose")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="show the rules, their defaults and sizes")
    spec = commands.add_parser("spec", help="write an install spec; installs nothing")
    spec.add_argument("--rule", action="append", default=[], help="rule id to include; repeatable")
    spec.add_argument("--defaults", action="store_true", help="also include the rules the catalog pre-selects")
    spec.add_argument("--target", action="append", default=[], help="label=absolute path of an agent instruction file; repeatable")
    spec.add_argument("--output", required=True, help="new spec file to write")
    args = parser.parse_args()
    try:
        return {"list": cmd_list, "spec": cmd_spec}[args.command](args)
    except (OSError, ValueError) as error:
        print(f"Cannot run rules command: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
