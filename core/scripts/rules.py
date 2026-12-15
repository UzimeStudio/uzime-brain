import argparse
import json
import os
import sys
import tempfile
import tomllib
from pathlib import Path

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

from _common import (
    ID_RE as ID,
    PRODUCT,
    configure_utf8_stdio,
    format_install_spec,
    is_link,
    make_item_id,
    parse_targets,
    write_new_file,
)

RULES = PRODUCT / "core/rules"
_ENV_LINKS = frozenset(
    anc for base in (PRODUCT, Path(tempfile.gettempdir())) for anc in (base, *base.parents) if is_link(anc)
)


def load_catalog():
    data = tomllib.loads((RULES / "catalog.toml").read_text(encoding="utf-8-sig"))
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
    items = [
        {"id": make_item_id(rule_id, label), "kind": "block", "target": target, "source": rules[rule_id]["file"]}
        for rule_id in chosen
        for label, target in targets
    ]
    return format_install_spec(items)


def cmd_list(args):
    print(json.dumps({"rules": list(load_catalog().values())}, indent=2, ensure_ascii=False))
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
    targets = parse_targets(args.target)
    raw_out = Path(os.path.abspath(Path(args.output).expanduser()))
    if any(cand not in _ENV_LINKS and is_link(cand) for cand in (raw_out, *raw_out.parents)):
        raise ValueError("output path must not traverse a symbolic link")
    output = write_new_file(raw_out, build_spec(rules, chosen, targets))
    print(json.dumps({"spec": str(output), "rules": chosen, "targets": [str(path) for _, path in targets],
                      "next": f"preview it with brain install plan {output} (or python -B {PRODUCT / 'core/scripts/install.py'} plan {output}); nothing has been installed"}, indent=2, ensure_ascii=False))
    return 0


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="List the shared code rules and write an install spec for the ones you choose")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="show the rules, their defaults and sizes")
    spec = commands.add_parser("spec", help="write an install spec; installs nothing")
    spec.add_argument("--rule", action="append", default=[], help="rule id to include; repeatable")
    spec.add_argument("--defaults", action="store_true", help="also include the rules the catalog pre-selects")
    spec.add_argument("--target", action="append", default=[], help="label=absolute path of an agent instruction file; repeatable")
    spec.add_argument("--output", required=True, help="new spec file to write")
    args = parser.parse_args(argv)
    try:
        return {"list": cmd_list, "spec": cmd_spec}[args.command](args)
    except (OSError, ValueError) as error:
        print(f"Cannot run rules command: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
