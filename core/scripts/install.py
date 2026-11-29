import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from contextlib import suppress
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
        if kind not in ("block", "link", "json"):
            raise Refusal(f"item {item_id}: kind must be block, link or json")
        target, source = entry.get("target"), entry.get("source")
        if not isinstance(target, str) or not target.strip():
            raise Refusal(f"item {item_id}: target must be a non-empty string")
        target = Path(target).expanduser()
        if not target.is_absolute():
            raise Refusal(f"item {item_id}: target must be an absolute path or start with ~")
        if kind == "json":
            items.append({"id": item_id, "kind": kind, "target": target, "source": None, "set": json_settings(item_id, entry)})
            continue
        if not isinstance(source, str) or not source.strip():
            raise Refusal(f"item {item_id}: source must be a non-empty string")
        source = Path(source).expanduser()
        source = (source if source.is_absolute() else path.parent / source).resolve()
        item = {"id": item_id, "kind": kind, "target": target, "source": source}
        create_folder = entry.get("create_folder", False)
        if not isinstance(create_folder, bool) or (create_folder and kind != "link"):
            raise Refusal(f"item {item_id}: create_folder must be true or false, and only on a link")
        item["create_folder"] = create_folder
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


KEY = re.compile(r"[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*")


def json_settings(item_id, entry):
    values = entry.get("set")
    if entry.get("source") is not None or not isinstance(values, dict) or not values:
        raise Refusal(f"item {item_id}: a json item needs a non-empty [item.set] table and no source")
    for key, value in values.items():
        if not KEY.fullmatch(key) or not isinstance(value, (str, bool, int)):
            raise Refusal(f"item {item_id}: setting {key!r} must be a dotted key with a string, boolean or integer value")
    return dict(values)


def parse_json(text):
    def pairs(items):
        keys = [key for key, _ in items]
        if len(keys) != len(set(keys)):
            raise Refusal("target JSON has duplicate keys; resolve them first")
        return dict(items)
    try:
        data = json.loads(text, object_pairs_hook=pairs)
    except json.JSONDecodeError as error:
        raise Refusal(f"target is not valid JSON ({error.msg}); comments and trailing commas are not allowed") from error
    if not isinstance(data, dict):
        raise Refusal("target JSON is not an object")
    return data


def same(left, right):
    return type(left) is type(right) and left == right


def walk(data, keys):
    node = data
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return None, False
        node = node[key]
    return node, True


def set_values(data, values):
    changes = []
    for path, value in values.items():
        keys = path.split(".")
        node, created = data, []
        for index, key in enumerate(keys[:-1]):
            if key not in node:
                node[key] = {}
                created.append(".".join(keys[:index + 1]))
            elif not isinstance(node[key], dict):
                raise Refusal(f"{'.'.join(keys[:index + 1])} is not an object in the target")
            node = node[key]
        leaf = keys[-1]
        existed = leaf in node
        previous = node.get(leaf)
        if existed and same(previous, value):
            continue
        node[leaf] = value
        changes.append({"path": path, "existed": existed, "previous": previous, "to": value, "created": created})
    return changes


def indent_of(text):
    if "\n" not in text.strip():
        return None
    match = re.search(r"^([ \t]+)\S", text, re.MULTILINE)
    if not match:
        return 2
    return "\t" if match.group(1).startswith("\t") else len(match.group(1))


def dump_json(data, indent, trailing):
    return json.dumps(data, indent=indent, ensure_ascii=False) + ("\n" if trailing else "")


def block_after(item, action, text):
    """The file text after a block step, and the facts the ledger records. Planning and applying both use this."""
    block = render_block(item["id"], item["content"])
    if action == "create_file":
        return block, {}
    if action == "append_block":
        prefix = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
        return text + prefix + block, {"prefix": prefix}
    match = block_pattern(item["id"]).search(text)
    return text[:match.start()] + block + text[match.end():], {"previous_content": match.group(2)}


def json_after(item, action, text):
    if action == "create_file":
        data = {}
        changes = set_values(data, item["set"])
        return dump_json(data, 2, True), {"changes": changes}
    data = parse_json(text)
    changes = set_values(data, item["set"])
    return dump_json(data, indent_of(text), text.endswith("\n")), {"changes": changes}


def link_text(path):
    current = Path(os.readlink(path))
    return current if current.is_absolute() else path.parent / current


def same_brain_item(target, source):
    current = link_text(target).resolve()
    if not source.is_relative_to(PRODUCT):
        return False
    relative = source.relative_to(PRODUCT).parts
    if len(relative) != 3 or relative[:2] not in (("core", "skills"), ("core", "agents")):
        return False
    if current.parts[-3:] != relative or current == source or not current.exists():
        return False
    checkout = current.parents[2]
    if not (checkout / ".git").exists():
        return False
    try:
        result = subprocess.run(["git", "-C", str(checkout), "config", "--local", "--no-includes",
                                 "--get", "remote.origin.url"], capture_output=True, text=True, timeout=5,
                                env={key: value for key, value in os.environ.items() if not key.startswith("GIT_")})
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.strip().lower().removesuffix(".git") in (
        "https://github.com/uzimestudio/uzime-brain",
        "git@github.com:uzimestudio/uzime-brain",
        "ssh://git@github.com/uzimestudio/uzime-brain",
    )


WINDOWS_NO_SYMLINK_PRIVILEGE = 1314


def is_link(path):
    return path.is_symlink() or path.is_junction()


def remove_link(path):
    if path.is_junction():
        os.rmdir(path)
    else:
        path.unlink()


def make_link(link, source, is_directory, junction_allowed=True):
    try:
        link.symlink_to(source, target_is_directory=is_directory)
        return "symlink"
    except OSError as error:
        if getattr(error, "winerror", None) != WINDOWS_NO_SYMLINK_PRIVILEGE:
            raise
        if not (is_directory and junction_allowed):
            raise Refusal("Windows did not allow a symbolic link here. Turn on Developer Mode (Settings > System > For developers) "
                          "or run the terminal as administrator, then preview and apply again") from error
    import _winapi
    _winapi.CreateJunction(str(source), str(link))
    return "junction"


def replace_link_with(target, source, is_directory):
    with tempfile.TemporaryDirectory(prefix=".uzime-link-", dir=target.parent) as folder:
        temporary = Path(folder) / "link"
        make_link(temporary, source, is_directory, junction_allowed=False)
        os.replace(temporary, target)


def write_new(path, text):
    """Create a file that must not exist yet; never replace what appeared since the preview."""
    try:
        with open(path, "xb") as stream:
            stream.write(text.encode("utf-8"))
    except FileExistsError as error:
        raise Refusal("target appeared since the preview and will not be overwritten") from error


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


def plan_item(item, virtual=None):
    """Plan one item against the disk plus what earlier items of the same spec will have written (`virtual`)."""
    virtual = {} if virtual is None else virtual
    target = item["target"]

    def exists():
        return target in virtual or os.path.lexists(target)

    def read():
        if target in virtual:
            if virtual[target][0] == "link":
                raise Refusal("target exists and is not a regular file")
            return virtual[target][1:]
        return read_target(target)

    def remember(text, crlf):
        virtual[target] = ("file", (text.replace("\n", "\r\n") if crlf else text).encode("utf-8"), text, crlf)

    result = {"id": item["id"], "kind": item["kind"], "target": str(item["target"])}
    if item["source"] is not None:
        result["source"] = str(item["source"])
    try:
        if item["kind"] == "json":
            result["settings"] = item["set"]
            if not exists():
                if not target.parent.is_dir():
                    raise Refusal("target folder does not exist")
                result.update(action="create_file", current_sha256=None)
                remember(json_after(item, "create_file", None)[0], False)
            else:
                raw, text, crlf = read()
                result["current_sha256"] = sha(raw)
                changes = set_values(parse_json(text), item["set"])
                result["action"] = "set_json" if changes else "unchanged"
                result["changes"] = [{"path": c["path"], "from": c["previous"] if c["existed"] else None, "to": c["to"]} for c in changes]
                if changes:
                    remember(json_after(item, "set_json", text)[0], crlf)
        elif item["kind"] == "block":
            result["source_sha256"] = sha(item["content"])
            if not exists():
                if not target.parent.is_dir():
                    raise Refusal("target folder does not exist")
                result.update(action="create_file", current_sha256=None)
                remember(block_after(item, "create_file", None)[0], False)
            else:
                raw, text, crlf = read()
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
                if result["action"] != "unchanged":
                    remember(block_after(item, result["action"], text)[0], crlf)
        else:
            if target in virtual:
                if virtual[target] == ("link", item["source"]):
                    result["action"] = "unchanged"
                else:
                    raise Refusal("target already exists and is not this link; it will not be replaced")
            elif not os.path.lexists(target):
                if not target.parent.is_dir():
                    if not item.get("create_folder") or os.path.lexists(target.parent) or not target.parent.parent.is_dir() or target.parent in virtual:
                        raise Refusal("target folder does not exist")
                    result["create_folder"] = str(target.parent)
                result["action"] = "create_link"
                virtual[target] = ("link", item["source"])
            elif is_link(target) and target.resolve() == item["source"]:
                result["action"] = "unchanged"
            elif is_link(target) and same_brain_item(target, item["source"]):
                result.update(action="replace_link", current_link=os.readlink(target))
                virtual[target] = ("link", item["source"])
            else:
                raise Refusal("target already exists and is not this link; it will not be replaced")
    except Refusal as error:
        result.update(action="refuse", reason=str(error))
    return result


def build_plan(items):
    virtual = {}
    steps = [plan_item(item, virtual) for item in items]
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
    ledger = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(ledger, dict) or not isinstance(ledger.get("runs"), list):
        raise Refusal("install ledger must contain a runs list; restore a valid ledger first")
    for run in ledger["runs"]:
        if (not isinstance(run, dict) or not isinstance(run.get("id"), str)
                or type(run.get("rolled_back")) is not bool or not isinstance(run.get("items"), list)):
            raise Refusal("install ledger contains an invalid run; restore it first")
        for item in run["items"]:
            if (not isinstance(item, dict) or not all(isinstance(item.get(key), str) for key in ("id", "target", "kind", "action"))
                    or "rolled_back" in item and type(item["rolled_back"]) is not bool):
                raise Refusal("install ledger contains an invalid item; restore it first")
    return ledger


def atomic_write(path, data, mode_from=None):
    path = Path(path)
    if path.is_symlink():
        raise Refusal("target is a symbolic link; refusing to replace it")
    descriptor, name = tempfile.mkstemp(prefix=".uzime-write-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        permissions = mode_from or (path if path.is_file() else None)
        if permissions is not None:
            shutil.copymode(permissions, temporary)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def save_ledger(state, ledger):
    atomic_write(state / "ledger.json", json.dumps(ledger, indent=2, sort_keys=True).encode("utf-8"))


def write_text(path, text, crlf, mode_from=None):
    data = text.replace("\n", "\r\n") if crlf else text
    atomic_write(path, data.encode("utf-8"), mode_from)


def apply_step(item, step, backups):
    record = {"id": item["id"], "kind": item["kind"], "target": step["target"], "action": step["action"], "source": step.get("source")}
    target = item["target"]
    if step["action"] == "unchanged":
        return None
    if item["kind"] == "json":
        if step["action"] == "create_file":
            text, extra = json_after(item, "create_file", None)
            record.update(changes=extra["changes"], file_created=True)
            write_new(target, text)
        else:
            raw, text, crlf = read_target(target)
            backups.mkdir(parents=True, exist_ok=True)
            backup = backups / f"{item['id']}.bak"
            shutil.copy2(target, backup)
            new_text, extra = json_after(item, step["action"], text)
            record.update(changes=extra["changes"], backup=str(backup), before_sha256=sha(raw))
            write_text(target, new_text, crlf, target)
        record["after_sha256"] = sha(target.read_bytes())
        return record
    if item["kind"] == "link":
        if step["action"] == "replace_link":
            current = os.readlink(target) if is_link(target) else None
            if current != step["current_link"]:
                raise Refusal("the link changed after the preview and will not be replaced")
            replace_link_with(target, item["source"], item["source"].is_dir())
            record["previous_link"] = current
            return record
        if step.get("create_folder") and not target.parent.is_dir():
            target.parent.mkdir()
            record["folder_created"] = str(target.parent)
        try:
            record["link_type"] = make_link(target, item["source"], item["source"].is_dir())
        except (OSError, Refusal):
            if "folder_created" in record:
                with suppress(OSError):
                    target.parent.rmdir()
            raise
        return record
    if step["action"] == "create_file":
        write_new(target, block_after(item, "create_file", None)[0])
        record.update(after_sha256=sha(target.read_bytes()), file_created=True)
        return record
    raw, text, crlf = read_target(target)
    backups.mkdir(parents=True, exist_ok=True)
    backup = backups / f"{item['id']}.bak"
    shutil.copy2(target, backup)
    new_text, extra = block_after(item, step["action"], text)
    write_text(target, new_text, crlf, target)
    record.update(extra)
    record.update(backup=str(backup), before_sha256=sha(raw), after_sha256=sha(target.read_bytes()))
    return record


def undo_json(record, target, text, crlf):
    data = parse_json(text)
    for change in record["changes"]:
        node, found = walk(data, change["path"].split("."))
        if not found or not same(node, change["to"]):
            raise Refusal(f"setting {change['path']} was changed or removed since install")
    for change in reversed(record["changes"]):
        keys = change["path"].split(".")
        parent, _ = walk(data, keys[:-1])
        if change["existed"]:
            parent[keys[-1]] = change["previous"]
        else:
            del parent[keys[-1]]
        for created in reversed(change["created"]):
            holder, _ = walk(data, created.split(".")[:-1])
            if holder.get(created.split(".")[-1]) == {}:
                del holder[created.split(".")[-1]]
    if record.get("file_created") and not data:
        target.unlink()
    else:
        write_text(target, dump_json(data, indent_of(text), text.endswith("\n")), crlf, target)


def undo_record(record):
    target = Path(record["target"])
    action = record["action"]
    if record["kind"] == "link":
        if not is_link(target) or target.resolve() != Path(record["source"]).resolve():
            raise Refusal("link was changed or removed since install")
        if action == "replace_link":
            replace_link_with(target, record["previous_link"], Path(record["source"]).is_dir())
            return
        remove_link(target)
        if record.get("folder_created") and not any(Path(record["folder_created"]).iterdir()):
            Path(record["folder_created"]).rmdir()
        return
    raw, text, crlf = read_target(target)
    if record["kind"] == "json":
        undo_json(record, target, text, crlf)
        return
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
    ledger = load_ledger(state)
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
    run = {"id": run_id, "applied_at": run_id, "plan_hash": plan["plan_hash"], "items": done, "rolled_back": False}
    try:
        for item, step in zip(items, plan["steps"]):
            record = apply_step(item, step, backups)
            if record:
                done.append(record)
        ledger["runs"].append(run)
        save_ledger(state, ledger)
    except (OSError, Refusal) as error:
        failures = []
        for record in reversed(done):
            try:
                undo_record(record)
                record["rolled_back"] = True
            except (OSError, Refusal) as undo_error:
                failures.append(str(undo_error))
        if failures:
            if run not in ledger["runs"]:
                ledger["runs"].append(run)
            try:
                save_ledger(state, ledger)
            except (OSError, Refusal):
                failures.append("recovery ledger could not be saved")
            raise Refusal(f"install failed; rollback is incomplete; inspect {backups}: {error}; " + "; ".join(failures)) from error
        raise Refusal(f"install failed and was rolled back: {error}") from error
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
        if record.get("rolled_back"):
            continue
        try:
            undo_record(record)
            record["rolled_back"] = True
            save_ledger(state, ledger)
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
                    ok = is_link(target) and target.resolve() == Path(record["source"]).resolve()
                elif record["kind"] == "json":
                    data = parse_json(read_target(target)[1])
                    ok = all(walk(data, c["path"].split("."))[1] and same(walk(data, c["path"].split("."))[0], c["to"])
                             for c in record["changes"])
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
