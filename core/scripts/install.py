import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import tomllib
from pathlib import Path

PRODUCT = Path(__file__).resolve().parents[2]
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
MAX_SOURCE = 64 * 1024
MARKER = "uzime-brain"


class Refusal(ValueError):
    pass


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def block_pattern(item_id):
    return re.compile(rf"<!-- BEGIN {MARKER}:{re.escape(item_id)} sha256=([0-9a-f]{{64}}) -->\n(.*?)<!-- END {MARKER}:{re.escape(item_id)} -->\n?", re.DOTALL)


def render_block(item_id, content):
    return f"<!-- BEGIN {MARKER}:{item_id} sha256={sha(content)} -->\n{content}<!-- END {MARKER}:{item_id} -->\n"


def load_spec(path):
    path = Path(path).resolve()
    with path.open("rb") as stream:
        data = tomllib.load(stream)
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise Refusal("schema_version must be integer 1")
    raw = data.get("item")
    if not isinstance(raw, list) or not raw:
        raise Refusal("the spec needs at least one [[item]]")
    items, seen = [], set()
    for entry in raw:
        if not isinstance(entry, dict):
            raise Refusal("each item must be a table")
        item_id, kind = entry.get("id"), entry.get("kind")
        if not isinstance(item_id, str) or not ID.fullmatch(item_id):
            raise Refusal("item id must be lowercase letters, digits and hyphens")
        if item_id in seen:
            raise Refusal(f"duplicate item id {item_id!r}")
        seen.add(item_id)
        if kind not in ("block", "link"):
            raise Refusal(f"item {item_id}: kind must be block or link")
        target, source = entry.get("target"), entry.get("source")
        if not isinstance(target, str) or not target.strip() or not isinstance(source, str) or not source.strip():
            raise Refusal(f"item {item_id}: target and source must be non-empty strings")
        target = Path(target).expanduser()
        if not target.is_absolute():
            raise Refusal(f"item {item_id}: target must be an absolute path or start with ~")
        source = Path(source).expanduser()
        source = (source if source.is_absolute() else path.parent / source).resolve()
        item = {"id": item_id, "kind": kind, "target": target, "source": source}
        if kind == "block":
            if not source.is_file() or source.stat().st_size > MAX_SOURCE:
                raise Refusal(f"item {item_id}: source must be a file of at most {MAX_SOURCE} bytes")
            text = source.read_bytes().decode("utf-8").replace("\r\n", "\n").strip("\n")
            if f"BEGIN {MARKER}:" in text or f"END {MARKER}:" in text:
                raise Refusal(f"item {item_id}: source must not contain managed-block markers")
            item["content"] = text + "\n"
        elif not source.exists():
            raise Refusal(f"item {item_id}: link source does not exist")
        items.append(item)
    return items


def read_target(path):
    if path.is_symlink():
        raise Refusal("target is a symbolic link; refusing to write through it")
    if not path.is_file():
        raise Refusal("target exists and is not a regular file")
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Refusal("target is not UTF-8 text") from error
    crlf = "\r\n" in text
    if crlf and "\n" in text.replace("\r\n", ""):
        raise Refusal("target mixes line endings; normalize it first")
    return raw, text.replace("\r\n", "\n"), crlf


def plan_item(item):
    result = {"id": item["id"], "kind": item["kind"], "target": str(item["target"]), "source": str(item["source"])}
    target = item["target"]
    try:
        if item["kind"] == "block":
            result["source_sha256"] = sha(item["content"])
            if not os.path.lexists(target):
                if not target.parent.is_dir():
                    raise Refusal("target folder does not exist")
                result.update(action="create_file", current_sha256=None)
            else:
                raw, text, _ = read_target(target)
                result["current_sha256"] = sha(raw)
                matches = block_pattern(item["id"]).findall(text)
                if len(matches) > 1 or (not matches and f"BEGIN {MARKER}:{item['id']} " in text):
                    raise Refusal("target has a malformed or duplicate managed block")
                if not matches:
                    result["action"] = "append_block"
                elif sha(matches[0][1]) != matches[0][0]:
                    raise Refusal("the managed block was edited by hand; resolve it before updating")
                elif matches[0][1] == item["content"]:
                    result["action"] = "unchanged"
                else:
                    result["action"] = "replace_block"
        else:
            if not os.path.lexists(target):
                if not target.parent.is_dir():
                    raise Refusal("target folder does not exist")
                result["action"] = "create_link"
            elif target.is_symlink() and target.resolve() == item["source"]:
                result["action"] = "unchanged"
            else:
                raise Refusal("target already exists and is not this link; it will not be replaced")
    except Refusal as error:
        result.update(action="refuse", reason=str(error))
    return result


def build_plan(items):
    steps = [plan_item(item) for item in items]
    canonical = json.dumps(steps, sort_keys=True, separators=(",", ":"))
    return {"steps": steps, "plan_hash": sha(canonical), "blocked": any(step["action"] == "refuse" for step in steps)}


def check_state(state):
    state = Path(state).absolute()
    for protected in (PRODUCT / "core", PRODUCT / "examples", PRODUCT / "tests"):
        if state.resolve().is_relative_to(protected.resolve()):
            raise Refusal("state folder must be outside the product's core, examples and tests folders")
    return state


def load_ledger(state):
    path = state / "ledger.json"
    if not path.exists():
        return {"runs": []}
    return json.loads(path.read_text(encoding="utf-8"))


def save_ledger(state, ledger):
    path = state / "ledger.json"
    temporary = path.with_name("ledger.json.tmp")
    try:
        temporary.write_text(json.dumps(ledger, indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_text(path, text, crlf, mode_from=None):
    data = text.replace("\n", "\r\n") if crlf else text
    temporary = path.with_name(path.name + ".uzime-tmp")
    try:
        temporary.write_bytes(data.encode("utf-8"))
        if mode_from is not None:
            shutil.copymode(mode_from, temporary)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def apply_step(item, step, backups):
    record = {"id": item["id"], "kind": item["kind"], "target": step["target"], "action": step["action"], "source": step["source"]}
    target = item["target"]
    if step["action"] == "unchanged":
        return None
    if item["kind"] == "link":
        target.symlink_to(item["source"], target_is_directory=item["source"].is_dir())
        return record
    block = render_block(item["id"], item["content"])
    if step["action"] == "create_file":
        write_text(target, block, False)
        record.update(after_sha256=sha(target.read_bytes()), file_created=True)
        return record
    raw, text, crlf = read_target(target)
    backups.mkdir(parents=True, exist_ok=True)
    backup = backups / f"{item['id']}.bak"
    shutil.copy2(target, backup)
    if step["action"] == "append_block":
        prefix = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
        write_text(target, text + prefix + block, crlf, target)
        record["prefix"] = prefix
    else:
        match = block_pattern(item["id"]).search(text)
        record["previous_content"] = match.group(2)
        write_text(target, text[:match.start()] + block + text[match.end():], crlf, target)
    record.update(backup=str(backup), before_sha256=sha(raw), after_sha256=sha(target.read_bytes()))
    return record


def undo_record(record):
    target = Path(record["target"])
    action = record["action"]
    if record["kind"] == "link":
        if not target.is_symlink() or target.resolve() != Path(record["source"]).resolve():
            raise Refusal("link was changed or removed since install")
        target.unlink()
        return
    raw, text, crlf = read_target(target)
    match = block_pattern(record["id"]).search(text)
    if match is None or sha(match.group(2)) != match.group(1):
        raise Refusal("managed block was edited or removed since install")
    if action == "replace_block":
        restored = render_block(record["id"], record["previous_content"])
        write_text(target, text[:match.start()] + restored + text[match.end():], crlf, target)
        return
    start = match.start()
    prefix = record.get("prefix", "")
    if prefix and text[:start].endswith(prefix):
        start -= len(prefix)
    remaining = text[:start] + text[match.end():]
    if record.get("file_created") and not remaining.strip():
        target.unlink()
    else:
        write_text(target, remaining, crlf, target)


def cmd_plan(args):
    plan = build_plan(load_spec(args.spec))
    print(json.dumps(plan, indent=2, sort_keys=True))
    return 1 if plan["blocked"] else 0


def cmd_apply(args):
    state = check_state(args.state)
    items = load_spec(args.spec)
    plan = build_plan(items)
    if plan["blocked"]:
        raise Refusal("the plan has refused items; nothing was changed")
    if args.plan_hash != plan["plan_hash"]:
        raise Refusal("plan hash does not match the current plan (files changed, or the plan was not previewed); preview again")
    if all(step["action"] == "unchanged" for step in plan["steps"]):
        print(json.dumps({"status": "nothing_to_do", "plan_hash": plan["plan_hash"]}, indent=2))
        return 0
    run_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    state.mkdir(parents=True, exist_ok=True)
    backups = state / "backups" / run_id
    done = []
    try:
        for item, step in zip(items, plan["steps"]):
            record = apply_step(item, step, backups)
            if record:
                done.append(record)
    except (OSError, Refusal) as error:
        for record in reversed(done):
            try:
                undo_record(record)
            except (OSError, Refusal):
                pass
        raise Refusal(f"install failed and was rolled back: {error}") from error
    ledger = load_ledger(state)
    ledger["runs"].append({"id": run_id, "applied_at": run_id, "plan_hash": plan["plan_hash"], "items": done, "rolled_back": False})
    save_ledger(state, ledger)
    print(json.dumps({"status": "applied", "run": run_id, "changed": [record["target"] for record in done]}, indent=2))
    return 0


def cmd_rollback(args):
    state = check_state(args.state)
    ledger = load_ledger(state)
    runs = [run for run in ledger["runs"] if not run["rolled_back"]]
    if args.run:
        runs = [run for run in runs if run["id"] == args.run]
    if not runs:
        raise Refusal("no matching install run to roll back")
    run = runs[-1]
    failures = []
    for record in reversed(run["items"]):
        try:
            undo_record(record)
        except (OSError, Refusal) as error:
            failures.append({"target": record["target"], "reason": str(error)})
    if not failures:
        run["rolled_back"] = True
        save_ledger(state, ledger)
    print(json.dumps({"status": "rolled_back" if not failures else "partly_rolled_back", "run": run["id"], "failures": failures,
                      "backups": str(state / "backups" / run["id"])}, indent=2))
    return 1 if failures else 0


def cmd_status(args):
    state = check_state(args.state)
    report = []
    for run in load_ledger(state)["runs"]:
        entry = {"run": run["id"], "rolled_back": run["rolled_back"], "items": []}
        for record in run["items"]:
            target = Path(record["target"])
            try:
                if record["kind"] == "link":
                    ok = target.is_symlink() and target.resolve() == Path(record["source"]).resolve()
                else:
                    _, text, _ = read_target(target)
                    match = block_pattern(record["id"]).search(text)
                    ok = match is not None and sha(match.group(2)) == match.group(1)
            except (OSError, Refusal):
                ok = False
            entry["items"].append({"target": record["target"], "present_and_unmodified": ok})
        report.append(entry)
    print(json.dumps({"runs": report}, indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser(description="Preview, apply and roll back opt-in installs into user files")
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="show what would change; writes nothing")
    plan.add_argument("spec", type=Path)
    apply = commands.add_parser("apply", help="apply a previewed plan")
    apply.add_argument("spec", type=Path)
    apply.add_argument("--state", type=Path, required=True)
    apply.add_argument("--plan-hash", required=True)
    rollback = commands.add_parser("rollback", help="undo an install run")
    rollback.add_argument("--state", type=Path, required=True)
    rollback.add_argument("--run")
    status = commands.add_parser("status", help="show recorded runs and whether their changes are still intact")
    status.add_argument("--state", type=Path, required=True)
    args = parser.parse_args()
    handler = {"plan": cmd_plan, "apply": cmd_apply, "rollback": cmd_rollback, "status": cmd_status}[args.command]
    try:
        return handler(args)
    except Refusal as error:
        print(json.dumps({"status": "refused", "reason": str(error)}, indent=2), file=sys.stderr)
        return 1
    except (OSError, ValueError, UnicodeDecodeError) as error:
        print(f"Cannot run install command: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
