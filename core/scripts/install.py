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

from _common import ID_RE as ID, PRODUCT, Refusal, atomic_write, configure_utf8_stdio, emit_refusal, file_lock, first_link_ancestor, is_link, run_git  # noqa: E402

MAX_SOURCE = 64 * 1024
MAX_COPY_TOTAL = 2 * 1024 * 1024
MAX_CREATE_DEPTH = 1
MARKER = "uzime-brain"
HASH_BLOCK_SUFFIXES = frozenset({".toml", ".yaml", ".yml", ".ini", ".cfg", ".conf", ".sh"})
MARKER_STYLES = ("html", "hash")
WINDOWS_NO_SYMLINK_PRIVILEGE = 1314
KEY = re.compile(r"[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*")
BRAIN_REMOTES = ("https://github.com/uzimestudio/uzime-brain", "git@github.com:uzimestudio/uzime-brain", "ssh://git@github.com/uzimestudio/uzime-brain")


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def block_style_for_target(target):
    return "hash" if Path(target).suffix.lower() in HASH_BLOCK_SUFFIXES else "html"


def _item_block_style(item):
    style = item.get("marker_style")
    return style if style in MARKER_STYLES else block_style_for_target(item["target"])


def block_pattern(item_id, style="html"):
    escaped = re.escape(item_id)
    if style == "hash":
        return re.compile(rf"^# BEGIN {MARKER}:{escaped} sha256=([0-9a-f]{{64}})\n(.*?)^# END {MARKER}:{escaped}(?:\n|$)", re.DOTALL | re.MULTILINE)
    if style == "html":
        return re.compile(rf"<!-- BEGIN {MARKER}:{escaped} sha256=([0-9a-f]{{64}}) -->\n(.*?)<!-- END {MARKER}:{escaped} -->\n?", re.DOTALL)
    raise Refusal(f"unsupported marker_style {style!r}; expected 'html' or 'hash'")


def render_block(item_id, content, style="html"):
    digest = sha(content)
    if style == "hash":
        return f"# BEGIN {MARKER}:{item_id} sha256={digest}\n{content}# END {MARKER}:{item_id}\n"
    if style == "html":
        return f"<!-- BEGIN {MARKER}:{item_id} sha256={digest} -->\n{content}<!-- END {MARKER}:{item_id} -->\n"
    raise Refusal(f"unsupported marker_style {style!r}; expected 'html' or 'hash'")


def _find_managed_block(text, item_id, style):
    matches = list(block_pattern(item_id, style=style).finditer(text))
    stray_re = re.compile(rf"(?:BEGIN|END) {MARKER}:{re.escape(item_id)}(?![a-z0-9-])")
    if len(matches) > 1:
        return None, True
    if len(matches) == 1:
        m = matches[0]
        return (None, True) if (stray_re.search(text[:m.start()] + text[m.end():]) or stray_re.search(m.group(2))) else (m, False)
    return None, bool(stray_re.search(text))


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
    hasher, total = hashlib.sha256(b"uzime-copy-tree-v1\n"), 0
    for root, dirs, files in os.walk(target, followlinks=False):
        current = Path(root)
        dirs.sort()
        files.sort()
        for name in dirs:
            child = current / name
            rel = child.relative_to(target).as_posix()
            if is_link(child):
                raise Refusal(f"copy directory contains a link: {rel}")
            hasher.update(f"D\0{rel}\0\n".encode("utf-8"))
        for name in files:
            child = current / name
            rel = child.relative_to(target).as_posix()
            if is_link(child) or not child.is_file():
                raise Refusal(f"copy directory contains a {'link' if is_link(child) else 'non-regular file'}: {rel}")
            raw = child.read_bytes()
            total += len(raw)
            if max_file_bytes is not None and len(raw) > max_file_bytes:
                raise Refusal(f"copy file {rel} exceeds {max_file_bytes} bytes")
            if max_total_bytes is not None and total > max_total_bytes:
                raise Refusal(f"copy directory exceeds {max_total_bytes} bytes")
            hasher.update(f"F\0{rel}\0{len(raw)}\0".encode("utf-8") + raw + b"\n")
    return hasher.hexdigest()


def _clone_json(value):
    if isinstance(value, list):
        return [_clone_json(elem) for elem in value]
    return {k: _clone_json(v) for k, v in value.items()} if isinstance(value, dict) else value


def _valid_json_value(value, *, allow_v2=False):
    if isinstance(value, (str, bool, int)):
        return True
    if not allow_v2:
        return False
    if isinstance(value, list):
        return all(isinstance(elem, str) for elem in value)
    return isinstance(value, dict) and all(isinstance(k, str) and bool(k) and _valid_json_value(v, allow_v2=True) for k, v in value.items())


def _flatten_json_settings(item_id, values, *, allow_v2):
    exp = "a string, boolean, integer, list of strings or nested JSON object" if allow_v2 else "a string, boolean or integer"
    flat = {}

    def _add(dotted_key, val):
        if dotted_key in flat:
            raise Refusal(f"item {item_id}: duplicate setting {dotted_key!r}")
        flat[dotted_key] = _clone_json(val)

    def _walk_unquoted(prefix, mapping):
        if not mapping:
            raise Refusal(f"item {item_id}: setting {prefix!r} must be a non-empty table of dotted settings")
        for subkey, subval in mapping.items():
            full_key = f"{prefix}.{subkey}"
            if not isinstance(subkey, str) or "." in subkey or not KEY.fullmatch(subkey):
                raise Refusal(f"item {item_id}: setting {full_key!r} must be a dotted key with {exp} value")
            if isinstance(subval, dict):
                _walk_unquoted(full_key, subval)
            else:
                if not _valid_json_value(subval, allow_v2=True):
                    raise Refusal(f"item {item_id}: setting {full_key!r} must be a dotted key with {exp} value")
                _add(full_key, subval)

    for key, value in values.items():
        if not isinstance(key, str) or not KEY.fullmatch(key) or not _valid_json_value(value, allow_v2=allow_v2):
            raise Refusal(f"item {item_id}: setting {key!r} must be a dotted key with {exp} value")
        if allow_v2 and "." not in key and isinstance(value, dict):
            _walk_unquoted(key, value)
        else:
            _add(key, value)
    return flat


def json_settings(item_id, entry, *, allow_string_lists=False):
    values = entry.get("set")
    if entry.get("source") is not None or not isinstance(values, dict) or not values:
        raise Refusal(f"item {item_id}: a json item needs a non-empty [item.set] table and no source")
    return _flatten_json_settings(item_id, values, allow_v2=allow_string_lists)


def load_spec(path):
    path = Path(path).resolve()
    data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    schema_version = data.get("schema_version")
    if type(schema_version) is not int or schema_version not in (1, 2):
        raise Refusal("schema_version must be integer 1 or 2")
    raw = data.get("item")
    if not isinstance(raw, list) or not raw:
        raise Refusal("the spec needs at least one [[item]]")
    allowed_kinds = ("block", "link", "json") if schema_version == 1 else ("block", "link", "json", "copy")
    folder_kinds = ("link",) if schema_version == 1 else allowed_kinds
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
        target_raw, source_raw = entry.get("target"), entry.get("source")
        if not isinstance(target_raw, str) or not target_raw.strip():
            raise Refusal(f"item {item_id}: target must be a non-empty string")
        target = Path(target_raw).expanduser()
        if not target.is_absolute():
            raise Refusal(f"item {item_id}: target must be an absolute path or start with ~")
        create_folder = entry.get("create_folder", False)
        if not isinstance(create_folder, bool) or (create_folder and kind not in folder_kinds):
            msg = "create_folder must be true or false, and only on a link" if schema_version == 1 else "create_folder must be true or false"
            raise Refusal(f"item {item_id}: {msg}")
        if kind == "json":
            items.append({"id": item_id, "kind": kind, "target": target, "source": None, "create_folder": create_folder,
                          "set": json_settings(item_id, entry, allow_string_lists=(schema_version == 2))})
            continue
        if not isinstance(source_raw, str) or not source_raw.strip():
            raise Refusal(f"item {item_id}: source must be a non-empty string")
        source = Path(source_raw).expanduser()
        source = (source if source.is_absolute() else path.parent / source).resolve()
        item = {"id": item_id, "kind": kind, "target": target, "source": source, "create_folder": create_folder}
        if kind == "block":
            marker_style = entry.get("marker_style")
            if marker_style is not None and marker_style not in MARKER_STYLES:
                raise Refusal(f"item {item_id}: marker_style must be 'html' or 'hash'")
            item["marker_style"] = marker_style or block_style_for_target(target)
            if not source.is_file() or source.stat().st_size > MAX_SOURCE:
                raise Refusal(f"item {item_id}: source must be a file of at most {MAX_SOURCE} bytes")
            text = source.read_bytes().decode("utf-8-sig").replace("\r\n", "\n").strip("\n")
            if f"BEGIN {MARKER}:" in text or f"END {MARKER}:" in text:
                raise Refusal(f"item {item_id}: source must not contain managed-block markers")
            item["content"] = text + "\n"
        elif kind == "copy":
            if not source.exists() or is_link(source):
                raise Refusal(f"item {item_id}: copy source must exist and must not be a link")
            item["is_dir"] = source.is_dir()
            item["source_sha256"] = compute_copy_sha256(source, max_file_bytes=MAX_SOURCE, max_total_bytes=MAX_COPY_TOTAL)
        elif not source.exists():
            raise Refusal(f"item {item_id}: link source does not exist")
        items.append(item)
    return items


def parse_json(text):
    def pairs(items):
        if len(items) != len({k for k, _ in items}):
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
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same(left[k], right[k]) for k in left)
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
        existed, previous = leaf in node, _clone_json(node.get(leaf))
        if existed and same(previous, value):
            continue
        stored = _clone_json(value)
        node[leaf] = stored
        changes.append({"path": path, "existed": existed, "previous": previous, "to": _clone_json(stored), "created": created})
    return changes


def indent_of(text):
    if "\n" not in text.strip():
        return None
    match = re.search(r"^([ \t]+)\S", text, re.MULTILINE)
    return 2 if not match else ("\t" if match.group(1).startswith("\t") else len(match.group(1)))


def dump_json(data, indent, trailing):
    return json.dumps(data, indent=indent, ensure_ascii=False) + ("\n" if trailing else "")


def block_after(item, action, text):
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
    data = {} if action == "create_file" else parse_json(text)
    changes = set_values(data, item["set"])
    indent, trailing = (2, True) if action == "create_file" else (indent_of(text), text.endswith("\n"))
    return dump_json(data, indent, trailing), {"changes": changes}


_IS_WINDOWS = os.name == "nt"


def _strip_extended_prefix(text):
    if _IS_WINDOWS and text.startswith("\\\\?\\"):
        return "\\\\" + text[8:] if text.startswith("\\\\?\\UNC\\") else text[4:]
    return text


def _readlink_clean(path):
    return _strip_extended_prefix(os.readlink(path))


def link_text(path):
    current = Path(_readlink_clean(path))
    return current if current.is_absolute() else path.parent / current


def same_brain_item(target, source):
    current = link_text(target).resolve()
    if not source.is_relative_to(PRODUCT):
        return False
    rel = source.relative_to(PRODUCT).parts
    if not ((len(rel) == 3 and rel[:2] in (("core", "skills"), ("core", "agents"))) or (len(rel) == 4 and rel[:3] == ("core", "agents", "codex"))):
        return False
    depth = len(rel)
    if len(current.parts) < depth or current.parts[-depth:] != rel or current == source or not current.exists():
        return False
    checkout = current.parents[depth - 1]
    if not (checkout / ".git").exists():
        return False
    try:
        res = run_git(checkout, "config", "--local", "--no-includes", "--get", "remote.origin.url", timeout=5, strip_all_git=True, optional_locks=False)
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return False
    return res.returncode == 0 and res.stdout.strip().lower().removesuffix(".git") in BRAIN_REMOTES


def remove_link(path):
    os.rmdir(path) if path.is_junction() else path.unlink()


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
    jtarget = _strip_extended_prefix(str(source_path))
    if not Path(jtarget).is_absolute():
        jtarget = str((Path(link).parent / jtarget).resolve())
    _winapi.CreateJunction(jtarget, str(link))
    return "junction"


def replace_link_with(target, source, is_directory, *, previous_link=None, previous_link_type=None, previous_is_dir=None, junction_allowed=None):
    target, source_path = Path(target), Path(source)
    if os.name == "nt" and (is_directory or target.is_junction() or previous_is_dir):
        prev_link = previous_link if previous_link is not None else (_readlink_clean(target) if is_link(target) else None)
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
                    make_link(target, Path(prev_link), prev_dir, junction_allowed=(prev_type == "junction"))
            raise
    with tempfile.TemporaryDirectory(prefix=".uzime-link-", dir=target.parent) as folder:
        temporary = Path(folder) / "link"
        link_type = make_link(temporary, source_path, is_directory, junction_allowed=False)
        os.replace(temporary, target)
        return link_type


def write_new(path, text):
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
        text = raw.removeprefix(b"\xef\xbb\xbf").decode("utf-8")
    except UnicodeDecodeError as error:
        raise Refusal("target is not UTF-8 text") from error
    crlf = "\r\n" in text
    if crlf and "\n" in text.replace("\r\n", ""):
        raise Refusal("target mixes line endings; normalize it first")
    return raw, text.replace("\r\n", "\n"), crlf


def _has_user_link_ancestor(path):
    cur = Path(path)
    while True:
        if is_link(cur) and not (sys.platform == "darwin" and cur.parent == Path("/") and cur.name in ("var", "tmp", "etc")):
            return True
        if cur.parent == cur:
            return False
        cur = cur.parent


def plan_missing_folders(target, create_folder, virtual):
    missing, cur = [], target.parent
    while not os.path.lexists(cur):
        if _norm_path_key(cur) in virtual or cur.parent == cur:
            raise Refusal("target folder does not exist")
        missing.append(cur)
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


def _canonical_nonlink_path(path):
    p = Path(os.path.normpath(str(path)))
    anc = p.parent
    tail = [p.name]
    while not os.path.lexists(anc) and anc.parent != anc:
        tail.append(anc.name)
        anc = anc.parent
    if os.path.lexists(anc) and not _has_user_link_ancestor(anc):
        base = anc.resolve()
        for part in reversed(tail):
            base = base / part
        return base
    return p


def _norm_path_key(path):
    return os.path.normcase(str(_canonical_nonlink_path(path)))


def latest_active_record(ledger, item_id, target):
    if not ledger:
        return None
    want = _norm_path_key(target)
    for run in reversed(ledger.get("runs", [])):
        if not run.get("rolled_back"):
            for rec in reversed(run.get("items", [])):
                if not rec.get("rolled_back") and rec.get("id") == item_id and _norm_path_key(rec.get("target", "")) == want:
                    return rec
    return None


def latest_ledger_record(ledger, kind, item_id, target):
    rec = latest_active_record(ledger, item_id, target)
    return rec if (rec is not None and rec.get("kind") == kind and rec.get("action") != "remove_retired") else None


def _ledger_owns_link(ledger, item_id, target):
    prev = latest_ledger_record(ledger, "link", item_id, target)
    if prev is None or not prev.get("source"):
        return False
    try:
        cur_link = link_text(target)
    except OSError:
        return False
    rec_src = Path(prev["source"])
    if _norm_path_key(cur_link) == _norm_path_key(rec_src):
        return True
    with suppress(OSError):
        if cur_link.resolve() == rec_src.resolve():
            return True
    return False


def _attach_planned_folders(result, missing):
    if missing:
        result["create_folder"] = str(missing[-1])
        if len(missing) > 1:
            result["create_folders"] = [str(f) for f in missing]


def plan_item(item, virtual=None, ledger=None, *, keep_modified=False):
    virtual = {} if virtual is None else virtual
    target = item["target"]
    canon_target = _canonical_nonlink_path(target)
    vkey = os.path.normcase(str(canon_target))

    def exists():
        return (vkey in virtual and virtual[vkey][0] != "removed") or (vkey not in virtual and os.path.lexists(target))

    def read():
        if vkey in virtual:
            if virtual[vkey][0] != "file":
                raise Refusal("target exists and is not a regular file")
            return virtual[vkey][1:]
        return read_target(target)

    def remember(text, crlf):
        virtual[vkey] = ("file", (text.replace("\n", "\r\n") if crlf else text).encode("utf-8"), text, crlf)

    result = {"id": item["id"], "kind": item["kind"], "target": str(target)}
    if item.get("source") is not None:
        result["source"] = str(item["source"])
    try:
        parent_real = target.parent.resolve()
        if item.get("source") is not None and parent_real.is_relative_to(Path(item["source"]).resolve()):
            raise Refusal("target parent resolves inside source")
        phys_key = ("__physical__", os.path.normcase(str(parent_real / target.name)))
        has_link_anc = _has_user_link_ancestor(target.parent)
        prior = virtual.get(phys_key)
        if prior is not None:
            prior_vkey, prior_has_link = prior
            if prior_vkey != vkey:
                if prior_has_link or has_link_anc:
                    raise Refusal("target resolves to the same physical path as another item via a symlinked parent directory")
                raise Refusal("target resolves to the same physical path as another item")
        virtual.setdefault(phys_key, (vkey, has_link_anc))

        if item["kind"] == "retired":
            if not os.path.lexists(target):
                result["action"] = "unchanged"
            elif is_link(target):
                if _ledger_owns_link(ledger, item["id"], target):
                    result.update(action="remove_retired", retired_kind="link", current_link=_readlink_clean(target))
                    virtual[vkey] = ("removed",)
                else:
                    raise Refusal("retired link target was modified or not installed by Brain; refusing to remove it")
            else:
                prev_copy = latest_ledger_record(ledger, "copy", item["id"], target)
                if prev_copy is None or target.is_dir() != bool(prev_copy.get("is_dir")):
                    raise Refusal("retired target was not installed as a Brain copy; refusing to remove it")
                current_sha = compute_copy_sha256(target)
                result.update(current_sha256=current_sha, is_dir=target.is_dir())
                if prev_copy.get("installed_sha256") == current_sha:
                    result.update(action="remove_retired", retired_kind="copy")
                    virtual[vkey] = ("removed",)
                elif keep_modified:
                    result.update(action="keep_modified", reason="retired copied target was edited by hand; keeping modified target")
                else:
                    raise Refusal("retired copied target was edited by hand; refusing to remove it")
        elif item["kind"] == "json":
            result["settings"] = item["set"]
            if not exists():
                _attach_planned_folders(result, plan_missing_folders(target, item.get("create_folder", False), virtual))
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
                _attach_planned_folders(result, plan_missing_folders(target, item.get("create_folder", False), virtual))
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
                    if keep_modified:
                        result.update(action="keep_modified", reason="the managed block was edited by hand; keeping modified block")
                        remember(text, crlf)
                    else:
                        raise Refusal("the managed block was edited by hand; resolve it before updating")
                else:
                    result["action"] = "unchanged" if match.group(2) == item["content"] else "replace_block"
                if result["action"] not in ("unchanged", "keep_modified"):
                    remember(block_after(item, result["action"], text)[0], crlf)
        elif item["kind"] == "copy":
            result.update(source_sha256=item["source_sha256"], is_dir=item["is_dir"])
            if vkey in virtual and virtual[vkey][0] != "removed":
                if virtual[vkey] != ("copy", item["source_sha256"], item["is_dir"]):
                    raise Refusal("target already exists and conflicts with an earlier item in this plan")
                result["action"] = "unchanged"
            elif not os.path.lexists(target) or (vkey in virtual and virtual[vkey][0] == "removed"):
                _attach_planned_folders(result, plan_missing_folders(target, item.get("create_folder", False), virtual))
                result.update(action="create_copy", current_sha256=None)
                virtual[vkey] = ("copy", item["source_sha256"], item["is_dir"])
            else:
                if is_link(target):
                    if ledger is not None and _ledger_owns_link(ledger, item["id"], target):
                        result.update(action="replace_copy", previous_kind="link", current_link=_readlink_clean(target))
                        virtual[vkey] = ("copy", item["source_sha256"], item["is_dir"])
                    else:
                        raise Refusal("target is a symbolic link; refusing to replace it")
                else:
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
                            virtual[vkey] = ("copy", item["source_sha256"], item["is_dir"])
                        elif keep_modified and prev is not None and bool(prev.get("is_dir")) == item["is_dir"]:
                            result.update(action="keep_modified", reason="copied target was edited by hand; keeping modified target")
                            virtual[vkey] = ("copy", current_sha, item["is_dir"])
                        elif ledger is None:
                            raise Refusal("target already exists and differs from source; pass --state to verify ownership before replacing")
                        else:
                            raise Refusal("copied target was edited by hand or not installed by Brain; resolve it before updating")
        else:
            if vkey in virtual and virtual[vkey][0] != "removed":
                if virtual[vkey] != ("link", item["source"]):
                    raise Refusal("target already exists and is not this link; it will not be replaced")
                result["action"] = "unchanged"
            elif not os.path.lexists(target) or (vkey in virtual and virtual[vkey][0] == "removed"):
                _attach_planned_folders(result, plan_missing_folders(target, item.get("create_folder", False), virtual))
                result["action"] = "create_link"
                virtual[vkey] = ("link", item["source"])
            elif is_link(target) and target.exists() and target.resolve() == item["source"]:
                result["action"] = "unchanged"
            elif is_link(target) and (same_brain_item(target, item["source"]) or _ledger_owns_link(ledger, item["id"], target)):
                result.update(action="replace_link", current_link=_readlink_clean(target))
                virtual[vkey] = ("link", item["source"])
            elif not is_link(target) and ledger is not None and (prev_copy := latest_ledger_record(ledger, "copy", item["id"], target)) is not None:
                prev_is_dir = bool(prev_copy.get("is_dir"))
                if target.is_dir() != prev_is_dir:
                    raise Refusal("target already exists and is not this link; it will not be replaced")
                current_sha = compute_copy_sha256(target)
                if prev_copy.get("installed_sha256") == current_sha:
                    result.update(action="replace_link", previous_kind="copy", current_sha256=current_sha, previous_is_dir=prev_is_dir)
                    virtual[vkey] = ("link", item["source"])
                elif keep_modified:
                    result.update(action="keep_modified", current_sha256=current_sha, reason="copied target was edited by hand; keeping modified target")
                    virtual[vkey] = ("copy", current_sha, prev_is_dir)
                else:
                    raise Refusal("copied target was edited by hand; resolve it before converting to a link")
            else:
                raise Refusal("target already exists and is not this link; it will not be replaced")
    except Refusal as error:
        result.update(action="refuse", reason=str(error))
    return result


def build_plan(items, ledger=None, *, keep_modified=False):
    virtual = {}
    steps = [plan_item(item, virtual, ledger=ledger, keep_modified=keep_modified) for item in items]
    return {"steps": steps, "plan_hash": sha(json.dumps(steps, sort_keys=True, separators=(",", ":"))), "blocked": any(s["action"] == "refuse" for s in steps)}


def check_state(state):
    state = Path(state).expanduser().absolute()
    if _has_user_link_ancestor(state):
        raise Refusal("state folder or ancestor is a symbolic link or junction; refusing to use it")
    for protected in (PRODUCT / "core", PRODUCT / "examples", PRODUCT / "tests"):
        if state.resolve().is_relative_to(protected.resolve()):
            raise Refusal("state folder must be outside the product's core, examples and tests folders")
    return state


def check_state_subpath(state, subpath):
    root = check_state(state)
    target = Path(subpath).expanduser().absolute()
    if not target.is_relative_to(root):
        raise Refusal("state subpath escapes state folder")
    if first_link_ancestor(target, root) is not None or is_link(target):
        raise Refusal("state folder contains a symbolic link or junction; refusing to read or write through it")
    return target


def load_ledger(state):
    path = check_state_subpath(state, Path(state) / "ledger.json")
    if not path.exists():
        return {"runs": []}
    ledger = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(ledger, dict) or not isinstance(ledger.get("runs"), list):
        raise Refusal("install ledger must contain a runs list; restore a valid ledger first")
    for run in ledger["runs"]:
        if not isinstance(run, dict) or not isinstance(run.get("id"), str) or type(run.get("rolled_back")) is not bool or not isinstance(run.get("items"), list):
            raise Refusal("install ledger contains an invalid run; restore it first")
        for item in run["items"]:
            if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("id", "target", "kind", "action")) or ("rolled_back" in item and type(item["rolled_back"]) is not bool):
                raise Refusal("install ledger contains an invalid item; restore it first")
    return ledger


def save_ledger(state, ledger):
    atomic_write(check_state_subpath(state, Path(state) / "ledger.json"), json.dumps(ledger, indent=2, sort_keys=True).encode("utf-8"))


def write_text(path, text, crlf, mode_from=None):
    atomic_write(path, (text.replace("\n", "\r\n") if crlf else text).encode("utf-8"), mode_from)


def _folder_list(mapping, plural_key, single_key):
    items = mapping.get(plural_key)
    return items if items is not None else ([mapping[single_key]] if mapping.get(single_key) else [])


def create_planned_folders(step, record):
    created = []
    try:
        for raw_folder in _folder_list(step, "create_folders", "create_folder"):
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
        record["folders_created"] = [str(f) for f in created]
        if len(created) == 1:
            record["folder_created"] = str(created[0])
    return created


def _run_with_planned_folders(step, record, fn):
    created = create_planned_folders(step, record)
    try:
        return fn()
    except (OSError, Refusal):
        for folder in reversed(created):
            with suppress(OSError):
                folder.rmdir()
        raise


def remove_created_folders(record):
    for raw_folder in reversed(_folder_list(record, "folders_created", "folder_created")):
        folder = Path(raw_folder)
        if folder.is_dir() and not is_link(folder) and not any(folder.iterdir()):
            folder.rmdir()


def _copy_tree_safe(source, destination, *, create_root=True):
    source, destination = Path(source), Path(destination)
    if create_root:
        destination.mkdir()
    for root, dirs, files in os.walk(source, followlinks=False):
        current = Path(root)
        dirs.sort()
        files.sort()
        dest_root = destination / current.relative_to(source)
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
        new_dir, old_dir = stage_root / "new", stage_root / "old"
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


def _prepare_backup(backups, item_id):
    backups_dir = Path(backups).absolute()
    if _has_user_link_ancestor(backups_dir):
        raise Refusal("backup folder or ancestor is a symbolic link or junction; refusing to write backup")
    backups_dir.mkdir(parents=True, exist_ok=True)
    backup = backups_dir / f"{item_id}.bak"
    if _has_user_link_ancestor(backup):
        raise Refusal("backup path is a symbolic link or junction; refusing to write backup")
    return backup


def _backup_and_update_text(target, item, step, backups, after_fn):
    raw, text, crlf = read_target(target)
    _verify_toctou(raw, step)
    backup = _prepare_backup(backups, item["id"])
    shutil.copy2(target, backup)
    new_text, extra = after_fn(item, step["action"], text)
    write_text(target, new_text, crlf, target)
    return backup, sha(raw), extra


def apply_step(item, step, backups):
    if step["action"] in ("unchanged", "keep_modified"):
        return None
    record = {"id": item["id"], "kind": item["kind"], "target": step["target"], "action": step["action"], "source": step.get("source")}
    target = item["target"]

    if item["kind"] == "retired":
        if step.get("retired_kind") == "link":
            current = _readlink_clean(target) if is_link(target) else None
            if current != step.get("current_link"):
                raise Refusal("the link changed after the preview and will not be removed")
            prev_type = "junction" if target.is_junction() else "symlink"
            cur_target = link_text(target)
            prev_dir = target.is_junction() or cur_target.is_dir()
            remove_link(target)
            record.update(retired_kind="link", previous_link=current, previous_link_type=prev_type, previous_is_dir=prev_dir)
            return record
        is_dir = bool(step.get("is_dir"))
        if is_link(target) or not os.path.lexists(target) or target.is_dir() != is_dir:
            raise Refusal("target changed after preview; preview again")
        before_sha = compute_copy_sha256(target)
        if step.get("current_sha256") is None or before_sha != step["current_sha256"]:
            raise Refusal("target changed after preview; preview again")
        backup = _prepare_backup(backups, item["id"])
        if is_dir:
            _copy_tree_safe(target, backup)
            shutil.rmtree(target)
        else:
            shutil.copy2(target, backup)
            target.unlink()
        record.update(retired_kind="copy", is_dir=is_dir, before_sha256=before_sha, backup=str(backup))
        return record

    if item["kind"] == "json":
        if step["action"] == "create_file":
            _, extra = _run_with_planned_folders(step, record, lambda: ((p := json_after(item, "create_file", None)), write_new(target, p[0]), p)[2])
            record.update(changes=extra["changes"], file_created=True)
        else:
            backup, before_sha, extra = _backup_and_update_text(target, item, step, backups, json_after)
            record.update(changes=extra["changes"], backup=str(backup), before_sha256=before_sha)
        record["after_sha256"] = sha(target.read_bytes())
        return record

    if item["kind"] == "link":
        if step["action"] == "replace_link":
            if step.get("previous_kind") == "copy":
                prev_dir = bool(step.get("previous_is_dir"))
                if is_link(target) or not os.path.lexists(target) or target.is_dir() != prev_dir:
                    raise Refusal("target changed after preview; preview again")
                before_sha = compute_copy_sha256(target)
                if step.get("current_sha256") is None or before_sha != step["current_sha256"]:
                    raise Refusal("target changed after preview; preview again")
                backup = _prepare_backup(backups, item["id"])
                _copy_tree_safe(target, backup) if prev_dir else shutil.copy2(target, backup)
                shutil.rmtree(target) if prev_dir else target.unlink()
                try:
                    link_type = make_link(target, item["source"], item["source"].is_dir())
                except (OSError, Refusal):
                    with suppress(OSError, Refusal):
                        _copy_tree_safe(backup, target) if prev_dir else shutil.copy2(backup, target)
                    raise
                record.update(previous_kind="copy", previous_is_dir=prev_dir, before_sha256=before_sha, backup=str(backup), link_type=link_type)
                return record
            current = _readlink_clean(target) if is_link(target) else None
            if current != step["current_link"]:
                raise Refusal("the link changed after the preview and will not be replaced")
            prev_type = "junction" if target.is_junction() else "symlink"
            cur_target = link_text(target)
            prev_dir = target.is_junction() or (cur_target.is_dir() if os.path.lexists(cur_target) else item["source"].is_dir())
            link_type = replace_link_with(target, item["source"], item["source"].is_dir(), previous_link=current, previous_link_type=prev_type, previous_is_dir=prev_dir)
            record.update(previous_link=current, previous_link_type=prev_type, previous_is_dir=prev_dir, link_type=link_type)
            return record
        record["link_type"] = _run_with_planned_folders(step, record, lambda: make_link(target, item["source"], item["source"].is_dir()))
        return record

    if item["kind"] == "copy":
        source, is_dir = item["source"], bool(item["is_dir"])
        current_source_sha = compute_copy_sha256(source, max_file_bytes=MAX_SOURCE, max_total_bytes=MAX_COPY_TOTAL)
        if step.get("source_sha256") is not None and current_source_sha != step["source_sha256"]:
            raise Refusal("source changed after preview; preview again")
        if step["action"] == "create_copy":
            def _create_copy():
                if os.path.lexists(target):
                    raise Refusal("target appeared since the preview and will not be overwritten")
                created_target = False
                try:
                    if is_dir:
                        target.mkdir()
                        created_target = True
                        _copy_tree_safe(source, target, create_root=False)
                    else:
                        with open(target, "xb") as stream:
                            created_target = True
                            stream.write(source.read_bytes())
                        shutil.copymode(source, target)
                except FileExistsError as error:
                    raise Refusal("target appeared since the preview and will not be overwritten") from error
                except (OSError, Refusal):
                    if created_target and os.path.lexists(target) and not is_link(target):
                        with suppress(OSError):
                            shutil.rmtree(target) if target.is_dir() else target.unlink()
                    raise

            _run_with_planned_folders(step, record, _create_copy)
            record.update(source_sha256=current_source_sha, installed_sha256=compute_copy_sha256(target), is_dir=is_dir, backup=None)
            return record
        if step.get("previous_kind") == "link":
            current = _readlink_clean(target) if is_link(target) else None
            if current != step.get("current_link"):
                raise Refusal("the link changed after the preview and will not be replaced")
            prev_type = "junction" if target.is_junction() else "symlink"
            cur_target = link_text(target)
            prev_dir = target.is_junction() or (cur_target.is_dir() if os.path.lexists(cur_target) else is_dir)
            remove_link(target)
            try:
                if is_dir:
                    target.mkdir()
                    _copy_tree_safe(source, target, create_root=False)
                else:
                    with open(target, "xb") as stream:
                        stream.write(source.read_bytes())
                    shutil.copymode(source, target)
            except (OSError, Refusal):
                if os.path.lexists(target) and not is_link(target):
                    with suppress(OSError):
                        shutil.rmtree(target) if target.is_dir() else target.unlink()
                with suppress(OSError, Refusal):
                    make_link(target, Path(current), prev_dir, junction_allowed=(prev_type == "junction"))
                raise
            record.update(
                previous_kind="link",
                previous_link=current,
                previous_link_type=prev_type,
                previous_is_dir=prev_dir,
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
        backup = _prepare_backup(backups, item["id"])
        if is_dir:
            _copy_tree_safe(target, backup)
            _replace_dir_safe(target, source)
        else:
            shutil.copy2(target, backup)
            atomic_write(target, source.read_bytes(), source)
        record.update(source_sha256=current_source_sha, installed_sha256=compute_copy_sha256(target), before_sha256=before_sha, is_dir=is_dir, backup=str(backup))
        return record

    style = _item_block_style(item)
    if style != "html":
        record["marker_style"] = style
    if step["action"] == "create_file":
        _run_with_planned_folders(step, record, lambda: write_new(target, block_after(item, "create_file", None)[0]))
        record.update(source_sha256=sha(item["content"]), after_sha256=sha(target.read_bytes()), file_created=True)
        return record
    backup, before_sha, extra = _backup_and_update_text(target, item, step, backups, block_after)
    record.update(extra, source_sha256=sha(item["content"]), backup=str(backup), before_sha256=before_sha, after_sha256=sha(target.read_bytes()))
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
            parent[keys[-1]] = _clone_json(change["previous"])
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
        shutil.rmtree(target) if is_dir else target.unlink()
        remove_created_folders(record)
        return
    if record.get("previous_kind") == "link":
        shutil.rmtree(target) if is_dir else target.unlink()
        prev_dir = bool(record.get("previous_is_dir", is_dir))
        prev_type = record.get("previous_link_type")
        make_link(
            target,
            Path(record["previous_link"]),
            prev_dir,
            junction_allowed=(prev_type == "junction") if prev_type is not None else prev_dir,
        )
        return
    backup_raw = record.get("backup")
    if not backup_raw:
        raise Refusal("backup for copied target is missing")
    backup = Path(backup_raw)
    if _has_user_link_ancestor(backup) or not os.path.lexists(backup) or is_link(backup) or backup.is_dir() != is_dir:
        raise Refusal("backup for copied target is missing or invalid")
    if record.get("before_sha256") is not None and compute_copy_sha256(backup) != record["before_sha256"]:
        raise Refusal("backup for copied target does not match recorded digest")
    _replace_dir_safe(target, backup) if is_dir else atomic_write(target, backup.read_bytes(), backup)


def undo_record(record):
    target, action = Path(record["target"]), record["action"]
    if record["kind"] == "retired" or action == "remove_retired":
        if os.path.lexists(target):
            raise Refusal("removed retired target reappeared since sync and will not be overwritten")
        if record.get("retired_kind") == "link":
            target.parent.mkdir(parents=True, exist_ok=True)
            prev_dir = bool(record.get("previous_is_dir", True))
            prev_type = record.get("previous_link_type")
            make_link(
                target,
                Path(record["previous_link"]),
                prev_dir,
                junction_allowed=(prev_type == "junction") if prev_type is not None else prev_dir,
            )
            return
        is_dir = bool(record.get("is_dir"))
        backup_raw = record.get("backup")
        if not backup_raw:
            raise Refusal("backup for retired target is missing")
        backup = Path(backup_raw)
        if _has_user_link_ancestor(backup) or not os.path.lexists(backup) or is_link(backup) or backup.is_dir() != is_dir:
            raise Refusal("backup for retired target is missing or invalid")
        if record.get("before_sha256") is not None and compute_copy_sha256(backup) != record["before_sha256"]:
            raise Refusal("backup for retired target does not match recorded digest")
        target.parent.mkdir(parents=True, exist_ok=True)
        _copy_tree_safe(backup, target) if is_dir else atomic_write(target, backup.read_bytes(), backup)
        return
    if record["kind"] == "link":
        if not is_link(target) or target.resolve() != Path(record["source"]).resolve():
            raise Refusal("link was changed or removed since install")
        if action == "replace_link":
            if record.get("previous_kind") == "copy":
                prev_dir = bool(record.get("previous_is_dir"))
                backup_raw = record.get("backup")
                if not backup_raw:
                    raise Refusal("backup for copied target is missing")
                backup = Path(backup_raw)
                if _has_user_link_ancestor(backup) or not os.path.lexists(backup) or is_link(backup) or backup.is_dir() != prev_dir:
                    raise Refusal("backup for copied target is missing or invalid")
                if record.get("before_sha256") is not None and compute_copy_sha256(backup) != record["before_sha256"]:
                    raise Refusal("backup for copied target does not match recorded digest")
                remove_link(target)
                _copy_tree_safe(backup, target) if prev_dir else atomic_write(target, backup.read_bytes(), backup)
                return
            prev_is_dir = record.get("previous_is_dir", Path(record["source"]).is_dir())
            prev_type = record.get("previous_link_type")
            replace_link_with(
                target, record["previous_link"], prev_is_dir,
                previous_link=_readlink_clean(target),
                previous_link_type="junction" if target.is_junction() else "symlink",
                previous_is_dir=target.is_junction() or Path(record["source"]).is_dir(),
                junction_allowed=(prev_type == "junction") if prev_type is not None else bool(prev_is_dir),
            )
            return
        remove_link(target)
        remove_created_folders(record)
        return
    if record["kind"] == "copy":
        return undo_copy(record, target)
    _, text, crlf = read_target(target)
    if record["kind"] == "json":
        return undo_json(record, target, text, crlf)
    style = record.get("marker_style") or block_style_for_target(target)
    match, malformed = _find_managed_block(text, record["id"], style)
    if malformed or match is None or sha(match.group(2)) != match.group(1):
        raise Refusal("managed block was edited or removed since install")
    if action == "replace_block":
        write_text(target, text[:match.start()] + render_block(record["id"], record["previous_content"], style=style) + text[match.end():], crlf, target)
        return
    start, prefix = match.start(), record.get("prefix", "")
    if prefix and text[:start].endswith(prefix):
        start -= len(prefix)
    remaining = text[:start] + text[match.end():]
    if record.get("file_created") and not remaining.strip():
        target.unlink()
        remove_created_folders(record)
    else:
        write_text(target, remaining, crlf, target)


def execute_plan(items, state_path, plan_hash, *, before_apply=None, keep_modified=False):
    state = check_state(state_path)
    if not os.path.lexists(state):
        pre_plan = build_plan(items, ledger={"runs": []}, keep_modified=keep_modified)
        if pre_plan["blocked"]:
            raise Refusal("the plan has refused items; nothing was changed")
        if plan_hash != pre_plan["plan_hash"]:
            raise Refusal("plan hash does not match the current plan (files changed, or the plan was not previewed); preview again")
        if all(step["action"] in ("unchanged", "keep_modified") for step in pre_plan["steps"]):
            return {"status": "nothing_to_do", "plan_hash": pre_plan["plan_hash"]}
    lock_file = check_state_subpath(state, state / "ledger.lock")
    with file_lock(lock_file):
        ledger = load_ledger(state)
        plan = build_plan(items, ledger=ledger, keep_modified=keep_modified)
        if plan["blocked"]:
            raise Refusal("the plan has refused items; nothing was changed")
        if plan_hash != plan["plan_hash"]:
            raise Refusal("plan hash does not match the current plan (files changed, or the plan was not previewed); preview again")
        if all(step["action"] in ("unchanged", "keep_modified") for step in plan["steps"]):
            return {"status": "nothing_to_do", "plan_hash": plan["plan_hash"]}
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        run_id = f"{stamp}-{os.getpid():x}-{os.urandom(2).hex()}"
        backups = check_state_subpath(state, state / "backups" / run_id)
        check_state_subpath(state, state / "ledger.json")
        state.mkdir(parents=True, exist_ok=True)
        if before_apply is not None:
            before_apply(state)
        done = []
        run = {"id": run_id, "applied_at": stamp, "plan_hash": plan["plan_hash"], "items": done, "rolled_back": False}
        try:
            for item, step in zip(items, plan["steps"]):
                if record := apply_step(item, step, backups):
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
        return {"status": "applied", "run": run_id, "changed": [r["target"] for r in done], "plan_hash": plan["plan_hash"]}


def cmd_plan(args):
    state_arg = getattr(args, "state", None)
    plan = build_plan(load_spec(args.spec), ledger=load_ledger(check_state(state_arg)) if state_arg is not None else None)
    print(json.dumps(plan, indent=2, ensure_ascii=False, sort_keys=True))
    return 1 if plan["blocked"] else 0


def cmd_apply(args):
    outcome = execute_plan(load_spec(args.spec), args.state, args.plan_hash)
    print(json.dumps({k: v for k, v in outcome.items() if k != "plan_hash" or outcome["status"] == "nothing_to_do"}, indent=2, ensure_ascii=False))
    return 0


def cmd_rollback(args):
    state = check_state(args.state)
    if not os.path.lexists(state):
        raise Refusal("no matching install run to roll back")
    lock_file = check_state_subpath(state, state / "ledger.lock")
    with file_lock(lock_file):
        ledger = load_ledger(state)
        runs = [r for r in ledger["runs"] if not r["rolled_back"] and (not args.run or r["id"] == args.run)]
        if not runs:
            raise Refusal("no matching install run to roll back")
        run, failures = runs[-1], []
        for record in reversed(run["items"]):
            if not record.get("rolled_back"):
                try:
                    undo_record(record)
                    record["rolled_back"] = True
                    save_ledger(state, ledger)
                except (OSError, Refusal) as error:
                    failures.append({"target": record["target"], "reason": str(error)})
        if not failures:
            run["rolled_back"] = True
        save_ledger(state, ledger)
    print(json.dumps({"status": "rolled_back" if not failures else "partly_rolled_back", "run": run["id"], "failures": failures, "backups": str(state / "backups" / run["id"])}, indent=2, ensure_ascii=False))
    return 1 if failures else 0


def _current_source_sha(kind, source_raw):
    if not source_raw:
        return None
    source = Path(source_raw)
    try:
        if kind == "block":
            if not source.is_file() or source.stat().st_size > MAX_SOURCE:
                return None
            return sha(source.read_bytes().decode("utf-8-sig").replace("\r\n", "\n").strip("\n") + "\n")
        if not source.exists() or is_link(source):
            return None
        return compute_copy_sha256(source, max_file_bytes=MAX_SOURCE, max_total_bytes=MAX_COPY_TOTAL)
    except (OSError, UnicodeDecodeError, Refusal):
        return None


def _drift_report(drifted, target_modified, source_changed, reasons, source_sha=None, current_sha=None):
    return {"drifted": drifted, "target_modified": target_modified, "source_changed": source_changed, "drift_reasons": reasons, "source_sha256": source_sha, "current_source_sha256": current_sha}


def _item_drift(record, target, ok, block_match, item_rolled_back):
    if item_rolled_back:
        return _drift_report(False, False, False, [], record.get("source_sha256"), None)
    kind, target_modified, reasons = record["kind"], not ok, []
    if kind == "retired" or record.get("action") == "remove_retired":
        return _drift_report(target_modified, target_modified, False, ["target_modified"] if target_modified else [])
    if kind in ("block", "copy"):
        fallback_sha = (block_match.group(1) if block_match is not None else None) if kind == "block" else record.get("installed_sha256")
        installed_sha = record.get("source_sha256") or fallback_sha
        current_sha = _current_source_sha(kind, record.get("source"))
        source_changed = installed_sha is None or current_sha is None or installed_sha != current_sha
        if target_modified:
            reasons.append("target_modified")
        if source_changed:
            reasons.append("source_changed")
        return _drift_report(target_modified or source_changed, target_modified, source_changed, reasons, installed_sha, current_sha)
    if kind == "link":
        src = Path(record["source"]) if record.get("source") else None
        src_missing = (src is None) or (not src.exists())
        broken = target_modified or (not is_link(target)) or (not target.exists()) or src_missing
        return _drift_report(broken, target_modified, src_missing, ["broken_link"] if broken else [])
    return _drift_report(target_modified, target_modified, False, ["target_modified"] if target_modified else [])


def compute_status_report(state, *, check_drift=False):
    checked_state = check_state(state)
    runs = load_ledger(checked_state)["runs"]
    latest_active = {}
    if check_drift:
        for r_idx, run in enumerate(runs):
            if not run["rolled_back"]:
                for i_idx, rec in enumerate(run["items"]):
                    if not rec.get("rolled_back"):
                        latest_active[(rec["id"], _norm_path_key(rec["target"]))] = (r_idx, i_idx)
    report = []
    for r_idx, run in enumerate(runs):
        entry = {"run": run["id"], "rolled_back": run["rolled_back"], "items": []}
        for i_idx, record in enumerate(run["items"]):
            target, block_match = Path(record["target"]), None
            try:
                if record["kind"] == "retired" or record.get("action") == "remove_retired":
                    ok = not os.path.lexists(target)
                elif record["kind"] == "link":
                    ok = is_link(target) and target.exists() and target.resolve() == Path(record["source"]).resolve()
                elif record["kind"] == "json":
                    data = parse_json(read_target(target)[1])
                    ok = all(walk(data, c["path"].split("."))[1] and same(walk(data, c["path"].split("."))[0], c["to"]) for c in record["changes"])
                elif record["kind"] == "copy":
                    ok = os.path.lexists(target) and not is_link(target) and target.is_dir() == bool(record.get("is_dir")) and compute_copy_sha256(target) == record["installed_sha256"]
                else:
                    _, text, _ = read_target(target)
                    style = record.get("marker_style") or block_style_for_target(target)
                    block_match, malformed = _find_managed_block(text, record["id"], style)
                    ok = (not malformed) and block_match is not None and sha(block_match.group(2)) == block_match.group(1)
                    if ok and record.get("source_sha256") is not None:
                        ok = block_match.group(1) == record["source_sha256"]
            except (OSError, Refusal):
                ok = False
            item_rb = bool(record.get("rolled_back", False))
            item_report = {"target": record["target"], "present_and_unmodified": ok, "rolled_back": item_rb}
            if check_drift:
                inactive = item_rb or run["rolled_back"]
                superseded = (not inactive) and latest_active.get((record["id"], _norm_path_key(record["target"]))) != (r_idx, i_idx)
                item_report.update(_item_drift(record, target, ok, block_match, inactive or superseded))
                if superseded:
                    item_report["superseded"] = True
            entry["items"].append(item_report)
        report.append(entry)
    payload = {"runs": report}
    if check_drift:
        payload["has_drift"] = any(i["drifted"] for e in report for i in e["items"])
    return payload


def cmd_status(args):
    fail_on_drift = bool(getattr(args, "fail_on_drift", False))
    check_drift = bool(getattr(args, "check_drift", False)) or fail_on_drift
    payload = compute_status_report(args.state, check_drift=check_drift)
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 1 if (fail_on_drift and payload.get("has_drift")) else 0


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Preview, apply and roll back opt-in installs into user files")
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="show what would change; writes nothing")
    plan.add_argument("spec", type=Path)
    plan.add_argument("--state", type=Path, help="optional install state folder to verify ownership of existing copy or link items")
    apply = commands.add_parser("apply", help="apply a previewed plan")
    apply.add_argument("spec", type=Path)
    apply.add_argument("--state", type=Path, required=True)
    apply.add_argument("--plan-hash", required=True)
    rollback = commands.add_parser("rollback", help="undo an install run")
    rollback.add_argument("--state", type=Path, required=True)
    rollback.add_argument("--run")
    status = commands.add_parser("status", help="show recorded runs and whether their changes are still intact")
    status.add_argument("--state", type=Path, required=True)
    status.add_argument(
        "--check-drift",
        action="store_true",
        help="detect modified targets, source changes, and broken links (exits 0 and reports has_drift)",
    )
    status.add_argument(
        "--fail-on-drift",
        action="store_true",
        help="imply --check-drift and exit 1 when drift is detected (has_drift is true)",
    )
    args = parser.parse_args(argv)
    try:
        return {"plan": cmd_plan, "apply": cmd_apply, "rollback": cmd_rollback, "status": cmd_status}[args.command](args)
    except Refusal as error:
        return emit_refusal(error)
    except (OSError, ValueError, UnicodeDecodeError) as error:
        print(f"Cannot run install command: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
