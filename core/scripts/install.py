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

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

from _common import ID_RE as ID, PRODUCT, Refusal, atomic_write, emit_refusal, is_link, run_git

MAX_SOURCE = 64 * 1024
MAX_COPY_TOTAL = 2 * 1024 * 1024
MAX_CREATE_DEPTH = 1
MARKER = "uzime-brain"
HASH_BLOCK_SUFFIXES = frozenset({".toml", ".yaml", ".yml", ".ini", ".cfg", ".conf", ".sh"})
MARKER_STYLES = ("html", "hash")
WINDOWS_NO_SYMLINK_PRIVILEGE = 1314
KEY = re.compile(r"[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*")


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def block_style_for_target(target):
    return "hash" if Path(target).suffix.lower() in HASH_BLOCK_SUFFIXES else "html"


def _item_block_style(item):
    style = item.get("marker_style")
    if style in MARKER_STYLES:
        return style
    return block_style_for_target(item["target"])


def block_pattern(item_id, style="html"):
    escaped = re.escape(item_id)
    if style == "hash":
        return re.compile(
            rf"^# BEGIN {MARKER}:{escaped} sha256=([0-9a-f]{{64}})\n(.*?)^# END {MARKER}:{escaped}(?:\n|$)",
            re.DOTALL | re.MULTILINE,
        )
    if style == "html":
        return re.compile(
            rf"<!-- BEGIN {MARKER}:{escaped} sha256=([0-9a-f]{{64}}) -->\n(.*?)<!-- END {MARKER}:{escaped} -->\n?",
            re.DOTALL,
        )
    raise Refusal(f"unsupported marker_style {style!r}; expected 'html' or 'hash'")


def render_block(item_id, content, style="html"):
    digest = sha(content)
    if style == "hash":
        return f"# BEGIN {MARKER}:{item_id} sha256={digest}\n{content}# END {MARKER}:{item_id}\n"
    if style == "html":
        return f"<!-- BEGIN {MARKER}:{item_id} sha256={digest} -->\n{content}<!-- END {MARKER}:{item_id} -->\n"
    raise Refusal(f"unsupported marker_style {style!r}; expected 'html' or 'hash'")


def _find_managed_block(text, item_id, style):
    """Return (match_or_none, malformed_or_duplicate) checking outside and inside the matched block."""
    matches = list(block_pattern(item_id, style=style).finditer(text))
    stray_re = re.compile(rf"(?:BEGIN|END) {MARKER}:{re.escape(item_id)}(?![a-z0-9-])")
    if len(matches) > 1:
        return None, True
    if len(matches) == 1:
        match = matches[0]
        outside = text[:match.start()] + text[match.end():]
        if stray_re.search(outside) or stray_re.search(match.group(2)):
            return None, True
        return match, False
    if stray_re.search(text):
        return None, True
    return None, False


def compute_copy_sha256(path, *, max_file_bytes=None, max_total_bytes=None):
    target = Path(path)
    if is_link(target):
        raise Refusal(f"copy path is a link: {target}")
    if target.is_file():
        raw = target.read_bytes()
        if max_file_bytes is not None and len(raw) > max_file_bytes:
            raise Refusal(f"copy source must be a file of at most {max_file_bytes} bytes")
        return sha(raw)
    if not target.is_dir():
        raise Refusal("copy path must be a regular file or directory")
    hasher = hashlib.sha256()
    hasher.update(b"uzime-copy-tree-v1\n")
    total = 0
    for root, dirs, files in os.walk(target, followlinks=False):
        current = Path(root)
        dirs.sort()
        files.sort()
        for name in dirs:
            child = current / name
            if is_link(child):
                raise Refusal(f"copy directory contains a link: {child.relative_to(target).as_posix()}")
            rel = child.relative_to(target).as_posix()
            hasher.update(f"D\0{rel}\0\n".encode("utf-8"))
        for name in files:
            child = current / name
            if is_link(child):
                raise Refusal(f"copy directory contains a link: {child.relative_to(target).as_posix()}")
            if not child.is_file():
                raise Refusal(f"copy directory contains a non-regular file: {child.relative_to(target).as_posix()}")
            raw = child.read_bytes()
            total += len(raw)
            if max_file_bytes is not None and len(raw) > max_file_bytes:
                raise Refusal(f"copy file {child.relative_to(target).as_posix()} exceeds {max_file_bytes} bytes")
            if max_total_bytes is not None and total > max_total_bytes:
                raise Refusal(f"copy directory exceeds {max_total_bytes} bytes")
            rel = child.relative_to(target).as_posix()
            hasher.update(f"F\0{rel}\0{len(raw)}\0".encode("utf-8"))
            hasher.update(raw)
            hasher.update(b"\n")
    return hasher.hexdigest()


def json_settings(item_id, entry, *, allow_string_lists=False):
    values = entry.get("set")
    if entry.get("source") is not None or not isinstance(values, dict) or not values:
        raise Refusal(f"item {item_id}: a json item needs a non-empty [item.set] table and no source")
    for key, value in values.items():
        valid_scalar = isinstance(value, (str, bool, int))
        valid_list = allow_string_lists and isinstance(value, list) and all(isinstance(elem, str) for elem in value)
        if not KEY.fullmatch(key) or not (valid_scalar or valid_list):
            expected = "a string, boolean, integer or list of strings" if allow_string_lists else "a string, boolean or integer"
            raise Refusal(f"item {item_id}: setting {key!r} must be a dotted key with {expected} value")
    return {key: list(value) if isinstance(value, list) else value for key, value in values.items()}


def load_spec(path):
    path = Path(path).resolve()
    with path.open("rb") as stream:
        data = tomllib.load(stream)
    schema_version = data.get("schema_version")
    if type(schema_version) is not int or schema_version not in (1, 2):
        raise Refusal("schema_version must be integer 1 or 2")
    raw = data.get("item")
    if not isinstance(raw, list) or not raw:
        raise Refusal("the spec needs at least one [[item]]")
    allowed_kinds = ("block", "link", "json") if schema_version == 1 else ("block", "link", "json", "copy")
    folder_kinds = ("link",) if schema_version == 1 else ("link", "copy", "block", "json")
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
        if kind not in allowed_kinds:
            if schema_version == 1 and kind == "copy":
                raise Refusal(f"item {item_id}: kind 'copy' requires schema_version = 2")
            raise Refusal(f"item {item_id}: kind must be {', '.join(allowed_kinds[:-1])} or {allowed_kinds[-1]}")
        target, source = entry.get("target"), entry.get("source")
        if not isinstance(target, str) or not target.strip():
            raise Refusal(f"item {item_id}: target must be a non-empty string")
        target = Path(target).expanduser()
        if not target.is_absolute():
            raise Refusal(f"item {item_id}: target must be an absolute path or start with ~")
        create_folder = entry.get("create_folder", False)
        if not isinstance(create_folder, bool) or (create_folder and kind not in folder_kinds):
            if schema_version == 1:
                raise Refusal(f"item {item_id}: create_folder must be true or false, and only on a link")
            raise Refusal(f"item {item_id}: create_folder must be true or false")
        if kind == "json":
            items.append({
                "id": item_id,
                "kind": kind,
                "target": target,
                "source": None,
                "set": json_settings(item_id, entry, allow_string_lists=(schema_version == 2)),
                "create_folder": create_folder,
            })
            continue
        if not isinstance(source, str) or not source.strip():
            raise Refusal(f"item {item_id}: source must be a non-empty string")
        source = Path(source).expanduser()
        source = (source if source.is_absolute() else path.parent / source).resolve()
        item = {"id": item_id, "kind": kind, "target": target, "source": source, "create_folder": create_folder}
        if kind == "block":
            marker_style = entry.get("marker_style")
            if marker_style is not None:
                if marker_style not in MARKER_STYLES:
                    raise Refusal(f"item {item_id}: marker_style must be 'html' or 'hash'")
                item["marker_style"] = marker_style
            else:
                item["marker_style"] = block_style_for_target(target)
            if not source.is_file() or source.stat().st_size > MAX_SOURCE:
                raise Refusal(f"item {item_id}: source must be a file of at most {MAX_SOURCE} bytes")
            text = source.read_bytes().decode("utf-8").replace("\r\n", "\n").strip("\n")
            if f"BEGIN {MARKER}:" in text or f"END {MARKER}:" in text:
                raise Refusal(f"item {item_id}: source must not contain managed-block markers")
            item["content"] = text + "\n"
        elif kind == "copy":
            if not source.exists() or is_link(source):
                raise Refusal(f"item {item_id}: copy source must exist and must not be a link")
            item["is_dir"] = source.is_dir()
            item["source_sha256"] = compute_copy_sha256(
                source,
                max_file_bytes=MAX_SOURCE,
                max_total_bytes=MAX_COPY_TOTAL,
            )
        elif not source.exists():
            raise Refusal(f"item {item_id}: link source does not exist")
        items.append(item)
    return items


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
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(same(a, b) for a, b in zip(left, right))
    return left == right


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
        stored = list(value) if isinstance(value, list) else value
        node[leaf] = stored
        changes.append({"path": path, "existed": existed, "previous": previous, "to": stored, "created": created})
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
    style = _item_block_style(item)
    block = render_block(item["id"], item["content"], style=style)
    if action == "create_file":
        return block, {}
    if action == "append_block":
        prefix = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
        return text + prefix + block, {"prefix": prefix}
    match = block_pattern(item["id"], style=style).search(text)
    if match is None:
        raise Refusal(f"managed block {item['id']!r} disappeared after preview; preview again")
    return text[:match.start()] + block + text[match.end():], {"previous_content": match.group(2)}


def json_after(item, action, text):
    if action == "create_file":
        data = {}
        changes = set_values(data, item["set"])
        return dump_json(data, 2, True), {"changes": changes}
    data = parse_json(text)
    changes = set_values(data, item["set"])
    return dump_json(data, indent_of(text), text.endswith("\n")), {"changes": changes}


def _strip_extended_prefix(text):
    if os.name == "nt":
        if text.startswith("\\\\?\\UNC\\"):
            return "\\\\" + text[8:]
        if text.startswith("\\\\?\\"):
            return text[4:]
    return text


def link_text(path):
    current = Path(_strip_extended_prefix(os.readlink(path)))
    return current if current.is_absolute() else path.parent / current


def same_brain_item(target, source):
    current = link_text(target).resolve()
    if not source.is_relative_to(PRODUCT):
        return False
    relative = source.relative_to(PRODUCT).parts
    valid_skill = len(relative) == 3 and relative[:2] == ("core", "skills")
    valid_agent = (
        (len(relative) == 3 and relative[:2] == ("core", "agents"))
        or (len(relative) == 4 and relative[:3] == ("core", "agents", "codex"))
    )
    if not (valid_skill or valid_agent):
        return False
    depth = len(relative)
    if len(current.parts) < depth or current.parts[-depth:] != relative or current == source or not current.exists():
        return False
    checkout = current.parents[depth - 1]
    if not (checkout / ".git").exists():
        return False
    try:
        result = run_git(
            checkout, "config", "--local", "--no-includes", "--get", "remote.origin.url",
            timeout=5, check=False, strip_all_git=True, optional_locks=False,
        )
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.strip().lower().removesuffix(".git") in (
        "https://github.com/uzimestudio/uzime-brain",
        "git@github.com:uzimestudio/uzime-brain",
        "ssh://git@github.com/uzimestudio/uzime-brain",
    )


def remove_link(path):
    if path.is_junction():
        os.rmdir(path)
    else:
        path.unlink()


def make_link(link, source, is_directory, junction_allowed=True):
    source_path = Path(_strip_extended_prefix(str(source))) if os.name == "nt" else Path(source)
    try:
        link.symlink_to(source_path, target_is_directory=is_directory)
        return "symlink"
    except OSError as error:
        if getattr(error, "winerror", None) != WINDOWS_NO_SYMLINK_PRIVILEGE:
            raise
        if not (is_directory and junction_allowed):
            raise Refusal(
                "Windows did not allow a symbolic link here. Turn on Developer Mode (Settings > System > For developers) "
                "or run the terminal as administrator, then preview and apply again"
            ) from error
    import _winapi
    junction_target = _strip_extended_prefix(str(source_path))
    if not Path(junction_target).is_absolute():
        junction_target = str((Path(link).parent / junction_target).resolve())
    _winapi.CreateJunction(junction_target, str(link))
    return "junction"


def replace_link_with(
    target,
    source,
    is_directory,
    *,
    previous_link=None,
    previous_link_type=None,
    previous_is_dir=None,
    junction_allowed=None,
):
    target = Path(target)
    source_path = Path(source)
    if os.name == "nt" and (is_directory or target.is_junction() or previous_is_dir):
        prev_link = previous_link if previous_link is not None else (os.readlink(target) if is_link(target) else None)
        prev_type = previous_link_type if previous_link_type is not None else ("junction" if target.is_junction() else "symlink")
        prev_dir = bool(is_directory if previous_is_dir is None else previous_is_dir)
        allow_junction = True if junction_allowed is None else bool(junction_allowed)
        had_link = is_link(target)
        if had_link:
            remove_link(target)
        try:
            return make_link(target, source_path, is_directory, junction_allowed=allow_junction)
        except (OSError, Refusal):
            if had_link and prev_link is not None and not os.path.lexists(target):
                with suppress(OSError, Refusal):
                    make_link(
                        target,
                        Path(prev_link),
                        prev_dir,
                        junction_allowed=(prev_type == "junction"),
                    )
            raise
    with tempfile.TemporaryDirectory(prefix=".uzime-link-", dir=target.parent) as folder:
        temporary = Path(folder) / "link"
        link_type = make_link(temporary, source_path, is_directory, junction_allowed=False)
        os.replace(temporary, target)
        return link_type


def write_new(path, text):
    """Create a file that must not exist yet; never replace what appeared since the preview."""
    try:
        with open(path, "xb") as stream:
            stream.write(text.encode("utf-8"))
    except FileExistsError as error:
        raise Refusal("target appeared since the preview and will not be overwritten") from error


def read_target(path):
    if is_link(path):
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


def _has_user_link_ancestor(path):
    cur = Path(path)
    while True:
        if is_link(cur):
            if not (sys.platform == "darwin" and cur.parent == Path("/") and cur.name in ("var", "tmp", "etc")):
                return True
        if cur.parent == cur:
            return False
        cur = cur.parent


def plan_missing_folders(target, create_folder, virtual):
    missing = []
    cur = target.parent
    while not os.path.lexists(cur):
        if cur in virtual:
            raise Refusal("target folder does not exist")
        missing.append(cur)
        if cur.parent == cur:
            raise Refusal("target folder does not exist")
        cur = cur.parent
    if not missing:
        if not target.parent.is_dir():
            raise Refusal("target folder does not exist")
        return []
    if not create_folder or len(missing) > MAX_CREATE_DEPTH:
        raise Refusal("target folder does not exist")
    if not cur.is_dir() or _has_user_link_ancestor(cur):
        raise Refusal("target folder has a symbolic link or junction ancestor; refusing to create folders")
    return list(reversed(missing))


def _norm_path_key(path):
    return os.path.normcase(os.path.normpath(str(Path(path))))


def latest_ledger_record(ledger, kind, item_id, target):
    if not ledger:
        return None
    want_target = _norm_path_key(target)
    for run in reversed(ledger.get("runs", [])):
        if run.get("rolled_back"):
            continue
        for record in reversed(run.get("items", [])):
            if record.get("rolled_back"):
                continue
            if (
                record.get("kind") == kind
                and record.get("id") == item_id
                and _norm_path_key(record.get("target", "")) == want_target
            ):
                return record
    return None


def _attach_planned_folders(result, missing):
    if missing:
        result["create_folder"] = str(missing[-1])
        if len(missing) > 1:
            result["create_folders"] = [str(folder) for folder in missing]


def plan_item(item, virtual=None, ledger=None):
    """Plan one item against the disk plus what earlier items of the same spec will have written (`virtual`)."""
    virtual = {} if virtual is None else virtual
    target = item["target"]

    def exists():
        return target in virtual or os.path.lexists(target)

    def read():
        if target in virtual:
            if virtual[target][0] != "file":
                raise Refusal("target exists and is not a regular file")
            return virtual[target][1:]
        return read_target(target)

    def remember(text, crlf):
        virtual[target] = ("file", (text.replace("\n", "\r\n") if crlf else text).encode("utf-8"), text, crlf)

    result = {"id": item["id"], "kind": item["kind"], "target": str(item["target"])}
    if item["source"] is not None:
        result["source"] = str(item["source"])
    try:
        literal_target = Path(os.path.normpath(str(target)))
        parent_real = target.parent.resolve()
        if item.get("source") is not None:
            source_real = Path(item["source"]).resolve()
            if parent_real.is_relative_to(source_real):
                raise Refusal("target parent resolves inside source")
        physical_target = parent_real / target.name
        phys_key = ("__physical__", os.path.normcase(str(physical_target)))
        prior_literal = virtual.get(phys_key)
        if prior_literal is not None and os.path.normcase(str(prior_literal)) != os.path.normcase(str(literal_target)):
            raise Refusal("target resolves to the same physical path as another item via a symlinked parent directory")
        if phys_key not in virtual:
            virtual[phys_key] = literal_target

        if item["kind"] == "json":
            result["settings"] = item["set"]
            if not exists():
                missing = plan_missing_folders(target, item.get("create_folder", False), virtual)
                _attach_planned_folders(result, missing)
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
            style = _item_block_style(item)
            result["source_sha256"] = sha(item["content"])
            if style != "html":
                result["marker_style"] = style
            if not exists():
                missing = plan_missing_folders(target, item.get("create_folder", False), virtual)
                _attach_planned_folders(result, missing)
                result.update(action="create_file", current_sha256=None)
                remember(block_after(item, "create_file", None)[0], False)
            else:
                raw, text, crlf = read()
                result["current_sha256"] = sha(raw)
                match, malformed = _find_managed_block(text, item["id"], style)
                if malformed:
                    raise Refusal("target has a malformed or duplicate managed block")
                if match is None:
                    result["action"] = "append_block"
                elif sha(match.group(2)) != match.group(1):
                    raise Refusal("the managed block was edited by hand; resolve it before updating")
                elif match.group(2) == item["content"]:
                    result["action"] = "unchanged"
                else:
                    result["action"] = "replace_block"
                if result["action"] != "unchanged":
                    remember(block_after(item, result["action"], text)[0], crlf)
        elif item["kind"] == "copy":
            result.update(source_sha256=item["source_sha256"], is_dir=item["is_dir"])
            if target in virtual:
                if virtual[target] == ("copy", item["source_sha256"], item["is_dir"]):
                    result["action"] = "unchanged"
                else:
                    raise Refusal("target already exists and conflicts with an earlier item in this plan")
            elif not os.path.lexists(target):
                missing = plan_missing_folders(target, item.get("create_folder", False), virtual)
                _attach_planned_folders(result, missing)
                result.update(action="create_copy", current_sha256=None)
                virtual[target] = ("copy", item["source_sha256"], item["is_dir"])
            else:
                if is_link(target):
                    raise Refusal("target is a symbolic link; refusing to replace it")
                if target.is_dir() != item["is_dir"]:
                    raise Refusal("target exists with a different file/directory type; it will not be replaced")
                current_sha = compute_copy_sha256(target)
                result["current_sha256"] = current_sha
                if current_sha == item["source_sha256"]:
                    result["action"] = "unchanged"
                else:
                    prev = latest_ledger_record(ledger, "copy", item["id"], target)
                    if prev is not None and prev.get("installed_sha256") == current_sha and bool(prev.get("is_dir")) == item["is_dir"]:
                        result["action"] = "replace_copy"
                        virtual[target] = ("copy", item["source_sha256"], item["is_dir"])
                    elif ledger is None:
                        raise Refusal("target already exists and differs from source; pass --state to verify ownership before replacing")
                    else:
                        raise Refusal("copied target was edited by hand or not installed by Brain; resolve it before updating")
        else:
            if target in virtual:
                if virtual[target] == ("link", item["source"]):
                    result["action"] = "unchanged"
                else:
                    raise Refusal("target already exists and is not this link; it will not be replaced")
            elif not os.path.lexists(target):
                missing = plan_missing_folders(target, item.get("create_folder", False), virtual)
                _attach_planned_folders(result, missing)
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


def build_plan(items, ledger=None):
    virtual = {}
    steps = [plan_item(item, virtual, ledger=ledger) for item in items]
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
        if (
            not isinstance(run, dict)
            or not isinstance(run.get("id"), str)
            or type(run.get("rolled_back")) is not bool
            or not isinstance(run.get("items"), list)
        ):
            raise Refusal("install ledger contains an invalid run; restore it first")
        for item in run["items"]:
            if (
                not isinstance(item, dict)
                or not all(isinstance(item.get(key), str) for key in ("id", "target", "kind", "action"))
                or ("rolled_back" in item and type(item["rolled_back"]) is not bool)
            ):
                raise Refusal("install ledger contains an invalid item; restore it first")
    return ledger


def save_ledger(state, ledger):
    atomic_write(state / "ledger.json", json.dumps(ledger, indent=2, sort_keys=True).encode("utf-8"))


def write_text(path, text, crlf, mode_from=None):
    data = text.replace("\n", "\r\n") if crlf else text
    atomic_write(path, data.encode("utf-8"), mode_from)


def create_planned_folders(step, record):
    planned = step.get("create_folders")
    if planned is None:
        single = step.get("create_folder")
        planned = [single] if single else []
    created = []
    try:
        for raw_folder in planned:
            folder = Path(raw_folder)
            if os.path.lexists(folder):
                if is_link(folder) or not folder.is_dir():
                    raise Refusal("target folder parent changed after preview and is not a directory")
                continue
            if _has_user_link_ancestor(folder.parent):
                raise Refusal("target folder has a symbolic link or junction ancestor")
            folder.mkdir()
            created.append(folder)
    except (OSError, Refusal):
        for folder in reversed(created):
            with suppress(OSError):
                folder.rmdir()
        raise
    if created:
        record["folders_created"] = [str(folder) for folder in created]
        if len(created) == 1:
            record["folder_created"] = str(created[0])
    return created


def remove_created_folders(record):
    folders = record.get("folders_created")
    if folders is None:
        single = record.get("folder_created")
        folders = [single] if single else []
    for raw_folder in reversed(folders):
        folder = Path(raw_folder)
        if folder.is_dir() and not is_link(folder) and not any(folder.iterdir()):
            folder.rmdir()


def _copy_tree_safe(source, destination, *, create_root=True):
    source = Path(source)
    destination = Path(destination)
    if create_root:
        destination.mkdir()
    for root, dirs, files in os.walk(source, followlinks=False):
        current = Path(root)
        dirs.sort()
        files.sort()
        rel_root = current.relative_to(source)
        dest_root = destination / rel_root
        for name in dirs:
            child = current / name
            if is_link(child):
                raise Refusal(f"copy directory contains a link: {child.relative_to(source).as_posix()}")
            (dest_root / name).mkdir()
        for name in files:
            child = current / name
            if is_link(child) or not child.is_file():
                raise Refusal(f"copy directory contains an unsupported entry: {child.relative_to(source).as_posix()}")
            shutil.copy2(child, dest_root / name)


def _replace_dir_safe(target, source):
    stage_root = Path(tempfile.mkdtemp(prefix=".uzime-copy-", dir=target.parent))
    try:
        new_dir = stage_root / "new"
        old_dir = stage_root / "old"
        _copy_tree_safe(source, new_dir)
        os.rename(target, old_dir)
        try:
            os.rename(new_dir, target)
        except OSError:
            with suppress(OSError):
                os.rename(old_dir, target)
            raise
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)


def _verify_toctou(raw, step):
    if step.get("current_sha256") is None or sha(raw) != step["current_sha256"]:
        raise Refusal("target changed after preview; preview again")


def apply_step(item, step, backups):
    record = {"id": item["id"], "kind": item["kind"], "target": step["target"], "action": step["action"], "source": step.get("source")}
    target = item["target"]
    if step["action"] == "unchanged":
        return None
    if item["kind"] == "json":
        if step["action"] == "create_file":
            created = create_planned_folders(step, record)
            try:
                text, extra = json_after(item, "create_file", None)
                write_new(target, text)
            except (OSError, Refusal):
                for folder in reversed(created):
                    with suppress(OSError):
                        folder.rmdir()
                raise
            record.update(changes=extra["changes"], file_created=True)
        else:
            raw, text, crlf = read_target(target)
            _verify_toctou(raw, step)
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
            previous_link_type = "junction" if target.is_junction() else "symlink"
            previous_is_dir = target.is_junction() or link_text(target).is_dir()
            link_type = replace_link_with(
                target,
                item["source"],
                item["source"].is_dir(),
                previous_link=current,
                previous_link_type=previous_link_type,
                previous_is_dir=previous_is_dir,
            )
            record["previous_link"] = current
            record["previous_link_type"] = previous_link_type
            record["previous_is_dir"] = previous_is_dir
            record["link_type"] = link_type
            return record
        created = create_planned_folders(step, record)
        try:
            record["link_type"] = make_link(target, item["source"], item["source"].is_dir())
        except (OSError, Refusal):
            for folder in reversed(created):
                with suppress(OSError):
                    folder.rmdir()
            raise
        return record
    if item["kind"] == "copy":
        source = item["source"]
        is_dir = bool(item["is_dir"])
        current_source_sha = compute_copy_sha256(source, max_file_bytes=MAX_SOURCE, max_total_bytes=MAX_COPY_TOTAL)
        if step.get("source_sha256") is not None and current_source_sha != step["source_sha256"]:
            raise Refusal("source changed after preview; preview again")
        if step["action"] == "create_copy":
            created = create_planned_folders(step, record)
            created_target = False
            try:
                if os.path.lexists(target):
                    raise Refusal("target appeared since the preview and will not be overwritten")
                if is_dir:
                    try:
                        target.mkdir()
                    except FileExistsError as error:
                        raise Refusal("target appeared since the preview and will not be overwritten") from error
                    created_target = True
                    _copy_tree_safe(source, target, create_root=False)
                else:
                    data = source.read_bytes()
                    try:
                        with open(target, "xb") as stream:
                            created_target = True
                            stream.write(data)
                    except FileExistsError as error:
                        raise Refusal("target appeared since the preview and will not be overwritten") from error
                    shutil.copymode(source, target)
            except (OSError, Refusal):
                if created_target and os.path.lexists(target) and not is_link(target):
                    with suppress(OSError):
                        shutil.rmtree(target) if target.is_dir() else target.unlink()
                for folder in reversed(created):
                    with suppress(OSError):
                        folder.rmdir()
                raise
            record.update(
                source_sha256=current_source_sha,
                installed_sha256=compute_copy_sha256(target),
                is_dir=is_dir,
                backup=None,
            )
            return record
        if is_link(target) or not os.path.lexists(target) or target.is_dir() != is_dir:
            raise Refusal("target changed after preview; preview again")
        before_sha = compute_copy_sha256(target)
        if step.get("current_sha256") is None or before_sha != step["current_sha256"]:
            raise Refusal("target changed after preview; preview again")
        backups.mkdir(parents=True, exist_ok=True)
        backup = backups / f"{item['id']}.bak"
        if is_dir:
            _copy_tree_safe(target, backup)
            _replace_dir_safe(target, source)
        else:
            shutil.copy2(target, backup)
            atomic_write(target, source.read_bytes(), source)
        record.update(
            source_sha256=current_source_sha,
            installed_sha256=compute_copy_sha256(target),
            before_sha256=before_sha,
            is_dir=is_dir,
            backup=str(backup),
        )
        return record
    style = _item_block_style(item)
    if style != "html":
        record["marker_style"] = style
    if step["action"] == "create_file":
        created = create_planned_folders(step, record)
        try:
            write_new(target, block_after(item, "create_file", None)[0])
        except (OSError, Refusal):
            for folder in reversed(created):
                with suppress(OSError):
                    folder.rmdir()
            raise
        record.update(source_sha256=sha(item["content"]), after_sha256=sha(target.read_bytes()), file_created=True)
        return record
    raw, text, crlf = read_target(target)
    _verify_toctou(raw, step)
    backups.mkdir(parents=True, exist_ok=True)
    backup = backups / f"{item['id']}.bak"
    shutil.copy2(target, backup)
    new_text, extra = block_after(item, step["action"], text)
    write_text(target, new_text, crlf, target)
    record.update(extra)
    record.update(
        source_sha256=sha(item["content"]),
        backup=str(backup),
        before_sha256=sha(raw),
        after_sha256=sha(target.read_bytes()),
    )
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
        remove_created_folders(record)
    else:
        write_text(target, dump_json(data, indent_of(text), text.endswith("\n")), crlf, target)


def undo_copy(record, target):
    is_dir = bool(record.get("is_dir"))
    if not os.path.lexists(target) or is_link(target) or target.is_dir() != is_dir:
        raise Refusal("copied target was changed or removed since install")
    if compute_copy_sha256(target) != record["installed_sha256"]:
        raise Refusal("copied target was edited since install")
    if record["action"] == "create_copy":
        if is_dir:
            shutil.rmtree(target)
        else:
            target.unlink()
        remove_created_folders(record)
        return
    backup_raw = record.get("backup")
    if not backup_raw:
        raise Refusal("backup for copied target is missing")
    backup = Path(backup_raw)
    if not os.path.lexists(backup) or is_link(backup) or backup.is_dir() != is_dir:
        raise Refusal("backup for copied target is missing or invalid")
    if record.get("before_sha256") is not None and compute_copy_sha256(backup) != record["before_sha256"]:
        raise Refusal("backup for copied target does not match recorded digest")
    if is_dir:
        _replace_dir_safe(target, backup)
    else:
        atomic_write(target, backup.read_bytes(), backup)


def undo_record(record):
    target = Path(record["target"])
    action = record["action"]
    if record["kind"] == "link":
        if not is_link(target) or target.resolve() != Path(record["source"]).resolve():
            raise Refusal("link was changed or removed since install")
        if action == "replace_link":
            prev_is_dir = record.get("previous_is_dir", Path(record["source"]).is_dir())
            prev_type = record.get("previous_link_type")
            prev_junction = (prev_type == "junction") if prev_type is not None else bool(prev_is_dir)
            cur_type = "junction" if target.is_junction() else "symlink"
            cur_is_dir = target.is_junction() or Path(record["source"]).is_dir()
            replace_link_with(
                target,
                record["previous_link"],
                prev_is_dir,
                previous_link=os.readlink(target),
                previous_link_type=cur_type,
                previous_is_dir=cur_is_dir,
                junction_allowed=prev_junction,
            )
            return
        remove_link(target)
        remove_created_folders(record)
        return
    if record["kind"] == "copy":
        undo_copy(record, target)
        return
    _, text, crlf = read_target(target)
    if record["kind"] == "json":
        undo_json(record, target, text, crlf)
        return
    style = record.get("marker_style") or block_style_for_target(target)
    match, malformed = _find_managed_block(text, record["id"], style)
    if malformed or match is None or sha(match.group(2)) != match.group(1):
        raise Refusal("managed block was edited or removed since install")
    if action == "replace_block":
        restored = render_block(record["id"], record["previous_content"], style=style)
        write_text(target, text[:match.start()] + restored + text[match.end():], crlf, target)
        return
    start = match.start()
    prefix = record.get("prefix", "")
    if prefix and text[:start].endswith(prefix):
        start -= len(prefix)
    remaining = text[:start] + text[match.end():]
    if record.get("file_created") and not remaining.strip():
        target.unlink()
        remove_created_folders(record)
    else:
        write_text(target, remaining, crlf, target)


def execute_plan(items, state_path, plan_hash, *, before_apply=None):
    state = check_state(state_path)
    ledger = load_ledger(state)
    plan = build_plan(items, ledger=ledger)
    if plan["blocked"]:
        raise Refusal("the plan has refused items; nothing was changed")
    if plan_hash != plan["plan_hash"]:
        raise Refusal("plan hash does not match the current plan (files changed, or the plan was not previewed); preview again")
    if all(step["action"] == "unchanged" for step in plan["steps"]):
        return {"status": "nothing_to_do", "plan_hash": plan["plan_hash"]}
    run_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    state.mkdir(parents=True, exist_ok=True)
    if before_apply is not None:
        before_apply(state)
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
    return {"status": "applied", "run": run_id, "changed": [record["target"] for record in done], "plan_hash": plan["plan_hash"]}


def cmd_plan(args):
    ledger = None
    state_arg = getattr(args, "state", None)
    if state_arg is not None:
        ledger = load_ledger(check_state(state_arg))
    plan = build_plan(load_spec(args.spec), ledger=ledger)
    print(json.dumps(plan, indent=2, sort_keys=True))
    return 1 if plan["blocked"] else 0


def cmd_apply(args):
    outcome = execute_plan(load_spec(args.spec), args.state, args.plan_hash)
    output = {k: v for k, v in outcome.items() if k != "plan_hash" or outcome["status"] == "nothing_to_do"}
    print(json.dumps(output, indent=2))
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
    print(json.dumps({
        "status": "rolled_back" if not failures else "partly_rolled_back",
        "run": run["id"],
        "failures": failures,
        "backups": str(state / "backups" / run["id"]),
    }, indent=2))
    return 1 if failures else 0


def _current_block_source_sha(source_raw):
    if not source_raw:
        return None
    source = Path(source_raw)
    try:
        if not source.is_file() or source.stat().st_size > MAX_SOURCE:
            return None
        text = source.read_bytes().decode("utf-8").replace("\r\n", "\n").strip("\n") + "\n"
        return sha(text)
    except (OSError, UnicodeDecodeError):
        return None


def _current_copy_source_sha(source_raw):
    if not source_raw:
        return None
    source = Path(source_raw)
    try:
        if not source.exists() or is_link(source):
            return None
        return compute_copy_sha256(source, max_file_bytes=MAX_SOURCE, max_total_bytes=MAX_COPY_TOTAL)
    except (OSError, Refusal):
        return None


def _item_drift(record, target, ok, block_match, item_rolled_back):
    kind = record["kind"]
    if item_rolled_back:
        return {
            "drifted": False,
            "target_modified": False,
            "source_changed": False,
            "drift_reasons": [],
            "source_sha256": record.get("source_sha256"),
            "current_source_sha256": None,
        }
    target_modified = not ok
    reasons = []
    if kind == "block":
        installed_sha = record.get("source_sha256") or (block_match.group(1) if block_match is not None else None)
        current_sha = _current_block_source_sha(record.get("source"))
        source_changed = installed_sha is None or current_sha is None or installed_sha != current_sha
        if target_modified:
            reasons.append("target_modified")
        if source_changed:
            reasons.append("source_changed")
        return {
            "drifted": target_modified or source_changed,
            "target_modified": target_modified,
            "source_changed": source_changed,
            "drift_reasons": reasons,
            "source_sha256": installed_sha,
            "current_source_sha256": current_sha,
        }
    if kind == "copy":
        installed_sha = record.get("source_sha256") or record.get("installed_sha256")
        current_sha = _current_copy_source_sha(record.get("source"))
        source_changed = installed_sha is None or current_sha is None or installed_sha != current_sha
        if target_modified:
            reasons.append("target_modified")
        if source_changed:
            reasons.append("source_changed")
        return {
            "drifted": target_modified or source_changed,
            "target_modified": target_modified,
            "source_changed": source_changed,
            "drift_reasons": reasons,
            "source_sha256": installed_sha,
            "current_source_sha256": current_sha,
        }
    if kind == "link":
        src = Path(record["source"]) if record.get("source") else None
        broken = target_modified or (not is_link(target)) or (not target.exists()) or (src is None) or (not src.exists())
        if broken:
            reasons.append("broken_link")
        return {
            "drifted": broken,
            "target_modified": target_modified,
            "source_changed": (src is None) or (not src.exists()),
            "drift_reasons": reasons,
            "source_sha256": None,
            "current_source_sha256": None,
        }
    if target_modified:
        reasons.append("target_modified")
    return {
        "drifted": target_modified,
        "target_modified": target_modified,
        "source_changed": False,
        "drift_reasons": reasons,
        "source_sha256": None,
        "current_source_sha256": None,
    }


def cmd_status(args):
    state = check_state(args.state)
    check_drift = bool(getattr(args, "check_drift", False))
    runs = load_ledger(state)["runs"]
    latest_active = {}
    if check_drift:
        for run_idx, run in enumerate(runs):
            if run["rolled_back"]:
                continue
            for item_idx, record in enumerate(run["items"]):
                if record.get("rolled_back"):
                    continue
                key = (record["kind"], record["id"], _norm_path_key(record["target"]))
                latest_active[key] = (run_idx, item_idx)
    report = []
    for run_idx, run in enumerate(runs):
        entry = {"run": run["id"], "rolled_back": run["rolled_back"], "items": []}
        for item_idx, record in enumerate(run["items"]):
            target = Path(record["target"])
            block_match = None
            try:
                if record["kind"] == "link":
                    ok = is_link(target) and target.exists() and target.resolve() == Path(record["source"]).resolve()
                elif record["kind"] == "json":
                    data = parse_json(read_target(target)[1])
                    ok = all(
                        walk(data, c["path"].split("."))[1] and same(walk(data, c["path"].split("."))[0], c["to"])
                        for c in record["changes"]
                    )
                elif record["kind"] == "copy":
                    ok = (
                        os.path.lexists(target)
                        and not is_link(target)
                        and target.is_dir() == bool(record.get("is_dir"))
                        and compute_copy_sha256(target) == record["installed_sha256"]
                    )
                else:
                    _, text, _ = read_target(target)
                    style = record.get("marker_style") or block_style_for_target(target)
                    block_match, malformed = _find_managed_block(text, record["id"], style)
                    ok = (not malformed) and block_match is not None and sha(block_match.group(2)) == block_match.group(1)
                    if ok and record.get("source_sha256") is not None:
                        ok = block_match.group(1) == record["source_sha256"]
            except (OSError, Refusal):
                ok = False
            item_rolled_back = bool(record.get("rolled_back", False))
            item_report = {
                "target": record["target"],
                "present_and_unmodified": ok,
                "rolled_back": item_rolled_back,
            }
            if check_drift:
                key = (record["kind"], record["id"], _norm_path_key(record["target"]))
                inactive = item_rolled_back or run["rolled_back"]
                superseded = (not inactive) and latest_active.get(key) != (run_idx, item_idx)
                item_report.update(_item_drift(record, target, ok, block_match, inactive or superseded))
                if superseded:
                    item_report["superseded"] = True
            entry["items"].append(item_report)
        report.append(entry)
    payload = {"runs": report}
    if check_drift:
        payload["has_drift"] = any(item["drifted"] for entry in report for item in entry["items"])
    print(json.dumps(payload, indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser(description="Preview, apply and roll back opt-in installs into user files")
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="show what would change; writes nothing")
    plan.add_argument("spec", type=Path)
    plan.add_argument("--state", type=Path, help="optional install state folder to verify ownership of existing copy items")
    apply = commands.add_parser("apply", help="apply a previewed plan")
    apply.add_argument("spec", type=Path)
    apply.add_argument("--state", type=Path, required=True)
    apply.add_argument("--plan-hash", required=True)
    rollback = commands.add_parser("rollback", help="undo an install run")
    rollback.add_argument("--state", type=Path, required=True)
    rollback.add_argument("--run")
    status = commands.add_parser("status", help="show recorded runs and whether their changes are still intact")
    status.add_argument("--state", type=Path, required=True)
    status.add_argument("--check-drift", action="store_true", help="detect modified targets, source changes, and broken links")
    args = parser.parse_args()
    handler = {"plan": cmd_plan, "apply": cmd_apply, "rollback": cmd_rollback, "status": cmd_status}[args.command]
    try:
        return handler(args)
    except Refusal as error:
        return emit_refusal(error)
    except (OSError, ValueError, UnicodeDecodeError) as error:
        print(f"Cannot run install command: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
