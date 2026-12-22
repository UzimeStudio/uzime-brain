from contextlib import contextmanager, suppress
import datetime
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import unicodedata
from pathlib import Path, PurePosixPath, PureWindowsPath

if os.name == "nt":
    import msvcrt
else:
    import fcntl

__version__ = "0.2.0"
SCRIPTS_DIR = Path(__file__).resolve().parent
PRODUCT = SCRIPTS_DIR.parent.parent
if str(PRODUCT) not in sys.path:
    sys.path.insert(0, str(PRODUCT))
_THIS_MODULE = sys.modules.get(__name__)
if _THIS_MODULE is not None and __name__ in ("_common", "core.scripts._common"):
    sys.modules.setdefault("_common", _THIS_MODULE)
    sys.modules.setdefault("core.scripts._common", _THIS_MODULE)
    if (_cs_pkg := sys.modules.get("core.scripts")) is not None:
        setattr(_cs_pkg, "_common", _THIS_MODULE)


def _sync_sibling_alias(bare_name: str, mod=None):
    qual = f"core.scripts.{bare_name}"
    if mod is not None:
        if getattr(mod, "__name__", "") in (bare_name, qual):
            sys.modules.setdefault(qual, mod)
            if bare_name not in sys.modules:
                sys.modules[bare_name] = mod
            if (pkg := sys.modules.get("core.scripts")) is not None:
                setattr(pkg, bare_name, mod)
        return mod
    bare_mod = sys.modules.get(bare_name)
    qual_mod = sys.modules.get(qual)
    if bare_mod is not None and qual_mod is None:
        mod_file = getattr(bare_mod, "__file__", None)
        if mod_file:
            with suppress(OSError):
                if Path(mod_file).resolve().parent == SCRIPTS_DIR:
                    sys.modules[qual] = bare_mod
                    if (pkg := sys.modules.get("core.scripts")) is not None:
                        setattr(pkg, bare_name, bare_mod)
    elif qual_mod is not None and bare_mod is None:
        sys.modules[bare_name] = qual_mod
    return sys.modules.get(qual) or bare_mod


ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
LABEL_RE = re.compile(r"[a-z0-9]{1,16}")
ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
GIT_ENV_STRIP = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
)
SKIP_DIRS = frozenset({"node_modules", "__pycache__"})

_UNIQUE_SAFE_LOADERS = {}
_TURKISH_MAP = str.maketrans("İIıĞğŞşÇçÖöÜü", "iiiggssccoouu")
_YAML_ESCAPES = {
    "0": "\0", "a": "\a", "b": "\b", "t": "\t", "\t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r",
    "e": "\x1b", " ": " ", '"': '"', "/": "/", "\\": "\\", "N": "\x85", "_": "\xa0", "L": "\u2028", "P": "\u2029",
}
_YAML_ESCAPE_RE = re.compile(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|.)")
_YAML_BARE_KEY_RE = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.-]*):(?:[ \t]+(.*)|[ \t]*)$")
_YAML_INT_RE = re.compile(r"^[+-]?(?:0|[1-9][0-9]*)$")
_YAML_FLOAT_RE = re.compile(r"^[+-]?(?:(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?|\d+[eE][+-]?\d+)$")


class Refusal(ValueError):
    pass


def configure_utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def turkish_fold(text: str) -> str:
    if not text:
        return ""
    if text.isascii():
        return text.lower()
    mapped = text.translate(_TURKISH_MAP).lower()
    if mapped.isascii():
        return mapped
    decomposed = unicodedata.normalize("NFKD", mapped)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def slugify(name: str, *, max_len: int = 64, fallback: str = "project") -> str:
    if not isinstance(name, str):
        raise ValueError("slug input must be a string")
    folded = turkish_fold(name)
    cleaned = re.sub(r"[^a-z0-9]+", "-", folded).strip("-")
    if max_len is not None:
        cleaned = cleaned[:max_len].strip("-")
    return cleaned if cleaned else fallback


def is_iso_date(value) -> bool:
    if isinstance(value, datetime.datetime) or not isinstance(value, (str, datetime.date)):
        return False
    text = str(value)
    if not ISO_DATE_RE.fullmatch(text):
        return False
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        return False
    return True


def emit_refusal(error):
    print(json.dumps({"status": "refused", "reason": str(error)}, indent=2, ensure_ascii=False), file=sys.stderr)
    return 1


def clean_git_env(base=None, *, strip_all_git=False, optional_locks=True, no_lazy_fetch=False, overrides=None):
    source = os.environ if base is None else base
    if strip_all_git:
        env = {key: value for key, value in source.items() if not key.startswith("GIT_")}
    else:
        env = dict(source)
        for key in GIT_ENV_STRIP:
            env.pop(key, None)
    if optional_locks:
        env["GIT_OPTIONAL_LOCKS"] = "0"
    if no_lazy_fetch:
        env["GIT_NO_LAZY_FETCH"] = "1"
    if overrides:
        env.update(overrides)
    return env


def run_git(
    repo,
    *args,
    binary=False,
    timeout=15,
    literal_pathspecs=False,
    check=False,
    strip_all_git=False,
    optional_locks=True,
    no_lazy_fetch=False,
    base_env=None,
    env_overrides=None,
):
    command = ["git"]
    if literal_pathspecs:
        command.append("--literal-pathspecs")
    if repo is not None:
        command.extend(["-C", str(repo)])
    command.extend(args)
    env = clean_git_env(
        base_env,
        strip_all_git=strip_all_git,
        optional_locks=optional_locks,
        no_lazy_fetch=no_lazy_fetch,
        overrides=env_overrides,
    )
    kwargs = {"capture_output": True, "env": env, "timeout": timeout}
    if not binary:
        kwargs.update(text=True, encoding="utf-8", errors="replace")
    result = subprocess.run(command, **kwargs)
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, command, output=result.stdout, stderr=result.stderr)
    return result


def check_repository(path, *, cache=None):
    resolved = Path(path).resolve()
    if cache is not None and resolved in cache:
        if cache[resolved] is not None:
            raise ValueError(cache[resolved])
        return
    try:
        if not resolved.is_dir():
            raise ValueError("mapped repository directory is missing or inaccessible")
        result = run_git(resolved, "rev-parse", "--show-toplevel", timeout=10, check=False)
        if result.returncode != 0:
            raise ValueError("mapped path is not an accessible Git working tree")
        if Path(result.stdout.strip()).resolve() != resolved:
            raise ValueError("mapped path must be the Git working-tree root, not a subdirectory")
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        if cache is not None:
            cache[resolved] = str(error)
        raise
    if cache is not None:
        cache[resolved] = None


def safe_relative_path(value):
    if not isinstance(value, str) or not value or "\0" in value or "\\" in value:
        return False
    path = PurePosixPath(value)
    return not (
        path.is_absolute()
        or PureWindowsPath(value).drive
        or ".git" in path.parts
        or ".." in path.parts
        or any(char in value for char in "*?[]")
    )


def is_link(path):
    target = Path(path)
    return target.is_symlink() or target.is_junction()


_OS_ENV_LINKS = frozenset(
    anc
    for base in (PRODUCT, Path(tempfile.gettempdir()))
    for anc in (Path(os.path.abspath(base)), *Path(os.path.abspath(base)).parents)
    if is_link(anc)
)


def has_user_link(path, *, is_link_fn=None) -> bool:
    check = is_link if is_link_fn is None else (lambda p: is_link_fn(p) or is_link(p))
    cur = Path(os.path.abspath(Path(path).expanduser()))
    while True:
        if (
            cur not in _OS_ENV_LINKS
            and not (sys.platform == "darwin" and cur.parent == Path("/") and cur.name in ("var", "tmp", "etc"))
            and check(cur)
        ):
            return True
        if cur.parent == cur:
            return False
        cur = cur.parent


@contextmanager
def file_lock(lock_path, timeout=15.0):
    target = Path(os.path.abspath(Path(lock_path).expanduser()))
    if is_link(target) or has_user_link(target):
        raise Refusal(f"lock path must not be a symbolic link: {lock_path}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if is_link(target) or has_user_link(target):
        raise Refusal(f"lock path must not be a symbolic link: {lock_path}")
    flags = (
        os.O_CREAT
        | os.O_RDWR
        | getattr(os, "O_NOINHERIT", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        fd = os.open(target, flags, 0o600)
    except OSError as err:
        if is_link(target):
            raise Refusal(f"lock path must not be a symbolic link: {lock_path}") from err
        raise
    locked = False
    try:
        if is_link(target):
            raise Refusal(f"lock path must not be a symbolic link: {lock_path}")
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            try:
                if os.name == "nt":
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise Refusal(f"timed out waiting for lock: {lock_path}") from None
                time.sleep(min(remaining, random.uniform(0.010, 0.025)))
        yield target
    finally:
        if locked:
            with suppress(OSError):
                if os.name == "nt":
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fd, fcntl.LOCK_UN)
        with suppress(OSError):
            os.close(fd)


def first_link_ancestor(path, stop_root) -> Path | None:
    target = Path(path)
    stop = Path(stop_root)
    if not target.is_relative_to(stop):
        target = Path(os.path.abspath(target))
        stop = Path(os.path.abspath(stop))
        if not target.is_relative_to(stop):
            raise ValueError(f"{path} is not inside {stop_root}")
    if is_link(stop):
        return stop
    current = stop
    for part in target.relative_to(stop).parts:
        current = current / part
        if is_link(current):
            return current
    return None


def has_symlink_ancestor(path, stop_root):
    target = Path(path)
    stop = Path(stop_root)
    if not target.is_relative_to(stop):
        target = Path(os.path.abspath(target))
        stop = Path(os.path.abspath(stop))
        if not target.is_relative_to(stop):
            return True
    return first_link_ancestor(target, stop) is not None


def resolve_within_root(root, rel_path) -> Path:
    raw = str(rel_path) if isinstance(rel_path, Path) else rel_path
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("path must be a non-empty relative path")
    if "\0" in raw:
        raise ValueError("path must not contain null bytes")
    if raw.startswith(("/", "\\")):
        raise ValueError("absolute or UNC paths are not permitted")
    if PureWindowsPath(raw).drive or PureWindowsPath(raw).is_absolute() or Path(raw).is_absolute():
        raise ValueError("path must be relative to root")
    posix = PurePosixPath(raw.replace("\\", "/"))
    if posix.is_absolute():
        raise ValueError("path must be relative to root")
    if ".." in posix.parts:
        raise ValueError("path traversal ('..') is not permitted")
    if any(part.lower() == ".git" for part in posix.parts):
        raise ValueError("access to .git metadata is not permitted")
    clean_parts = [part for part in posix.parts if part not in ("", ".")]
    if not clean_parts:
        raise ValueError("path must point inside root")
    root_raw = Path(root).expanduser()
    if is_link(root_raw):
        raise ValueError("symlinked root directory is not permitted")
    root_resolved = root_raw.resolve()
    candidate = root_resolved.joinpath(*clean_parts)
    if (
        is_link(candidate)
        or first_link_ancestor(candidate, root_resolved) is not None
        or has_symlink_ancestor(candidate, root_resolved)
    ):
        raise ValueError("symlinked paths and directories are not permitted")
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root_resolved):
        raise ValueError("path escapes root")
    if any(part.lower() == ".git" for part in resolved.relative_to(root_resolved).parts):
        raise ValueError("access to .git metadata is not permitted")
    return resolved


def _scan_error(error):
    raise error


def iter_markdown_notes(root, *, include_hidden=False):
    notes = []
    for directory, dirs, names in os.walk(root, onerror=_scan_error):
        current = Path(directory)
        dirs[:] = sorted(
            name
            for name in dirs
            if (include_hidden or not name.startswith("."))
            and name not in SKIP_DIRS
            and not is_link(current / name)
        )
        for name in sorted(names):
            if not include_hidden and name.startswith("."):
                continue
            path = current / name
            if path.suffix.lower() == ".md":
                notes.append(path)
    return sorted(notes)


def atomic_write(path, data, mode_from=None):
    target = Path(path)
    if is_link(target):
        raise Refusal("target is a symbolic link; refusing to replace it")
    descriptor, name = tempfile.mkstemp(prefix=".uzime-write-", dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        permissions = mode_from or (target if target.is_file() else None)
        if permissions is not None:
            shutil.copymode(permissions, temporary)
        for attempt in range(6):
            if is_link(target):
                raise Refusal("target is a symbolic link; refusing to replace it")
            try:
                temporary.replace(target)
                break
            except PermissionError as err:
                if attempt == 5 or getattr(err, "winerror", None) not in (5, 32):
                    raise
                time.sleep(0.005 + 0.006 * attempt)
    finally:
        temporary.unlink(missing_ok=True)


def write_new_file(path, text):
    output = Path(path).absolute()
    if os.path.lexists(output):
        raise ValueError("output exists; choose a new path (an existing spec is never overwritten)")
    if not output.parent.is_dir():
        raise ValueError("output folder does not exist")
    try:
        with open(output, "x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    except FileExistsError as error:
        raise ValueError("output exists; choose a new path (an existing spec is never overwritten)") from error
    return output


def parse_targets(values):
    targets = []
    for value in values:
        label, separator, path = value.partition("=")
        if not separator or not LABEL_RE.fullmatch(label):
            raise ValueError("targets must look like label=path with a short lowercase label such as claude")
        target = Path(path).expanduser()
        if not target.is_absolute():
            raise ValueError("target paths must be absolute or start with ~")
        targets.append((label, target))
    if not targets or len({label for label, _ in targets}) != len(targets):
        raise ValueError("give at least one target, each with a unique label")
    return targets


def make_item_id(*parts):
    item_id = "-".join(part for part in parts if part)
    if not ID_RE.fullmatch(item_id):
        raise ValueError(f"item id {item_id!r} must be lowercase letters, digits and hyphens, at most 64 characters")
    return item_id


def toml_basic_string(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("TOML string must be a str")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("TOML string must contain valid Unicode scalar values") from error
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def toml_literal_string(value: str) -> str:
    if not isinstance(value, str) or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise ValueError("TOML literal string cannot contain control characters, DEL (0x7F), or newlines")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("TOML literal string must contain valid Unicode scalar values") from error
    if "'''" in value:
        raise ValueError(f"value cannot be formatted safely as a TOML literal string: {value!r}")
    rendered = f"'{value}'" if "'" not in value else f"'''{value}'''"
    try:
        parsed = tomllib.loads(f"v = {rendered}\n")
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"TOML literal string failed round-trip verification: {value!r}") from error
    if parsed.get("v") != value:
        raise ValueError(f"TOML literal string failed round-trip verification: {value!r}")
    return rendered


def _toml_scalar(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return toml_basic_string(value)
    if isinstance(value, list) and all(isinstance(elem, str) for elem in value):
        return "[" + ", ".join(toml_basic_string(elem) for elem in value) + "]"
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        return "{" + ", ".join(f"{toml_basic_string(k)} = {_toml_scalar(v)}" for k, v in value.items()) + "}"
    raise ValueError(f"unsupported TOML scalar type: {type(value).__name__}")


def format_install_spec(items, *, schema_version=1):
    if type(schema_version) is not int or schema_version not in (1, 2):
        raise ValueError("schema_version must be integer 1 or 2")
    lines = [f"schema_version = {schema_version}", ""]
    for item in items:
        item_id = make_item_id(item["id"])
        kind = item["kind"]
        if not isinstance(kind, str) or not kind:
            raise ValueError("item kind must be a non-empty string")
        lines.extend(
            [
                "[[item]]",
                f"id = {toml_basic_string(item_id)}",
                f"kind = {toml_basic_string(kind)}",
                f"target = {toml_basic_string(str(item['target']))}",
            ]
        )
        if item.get("source") is not None:
            lines.append(f"source = {toml_basic_string(str(item['source']))}")
        if item.get("marker_style"):
            lines.append(f"marker_style = {toml_basic_string(str(item['marker_style']))}")
        if item.get("create_folder"):
            lines.append("create_folder = true")
        if item.get("set"):
            lines.extend(["", "[item.set]"])
            for key, value in item["set"].items():
                if not isinstance(key, str):
                    raise ValueError("item.set keys must be strings")
                lines.append(f"{toml_basic_string(key)} = {_toml_scalar(value)}")
        lines.append("")
    return "\n".join(lines)


def split_frontmatter_raw(text, *, strict=True):
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].lstrip("\ufeff").rstrip(" \t\r\n") != "---":
        return None, text, 0
    for index in range(1, len(lines)):
        if lines[index].rstrip(" \t\r\n") == "---":
            return "".join(lines[1:index]), "".join(lines[index + 1:]), index + 1
    if strict:
        raise ValueError("unclosed YAML frontmatter")
    return None, text, 0


def get_unique_safe_loader(raw_string_keys=()):
    key_set = frozenset(raw_string_keys)
    cached = _UNIQUE_SAFE_LOADERS.get(key_set)
    if cached is not None:
        return cached
    import yaml

    base_loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

    class UniqueSafeLoader(base_loader):
        pass

    def unique_mapping(loader, node):
        loader.flatten_mapping(node)
        result = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node)
            if not isinstance(key, str) or key in result:
                raise ValueError("frontmatter keys must be unique strings")
            if (
                key in key_set
                and isinstance(value_node, yaml.ScalarNode)
                and value_node.tag in ("tag:yaml.org,2002:int", "tag:yaml.org,2002:float")
            ):
                result[key] = value_node.value
            else:
                result[key] = loader.construct_object(value_node)
        return result

    UniqueSafeLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)
    _UNIQUE_SAFE_LOADERS[key_set] = UniqueSafeLoader
    return UniqueSafeLoader


def _contains_lone_surrogate(text: str) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in text)


def _reject_lone_surrogates(value) -> None:
    if isinstance(value, str):
        if _contains_lone_surrogate(value):
            raise ValueError("invalid Unicode escape in YAML frontmatter")
    elif isinstance(value, list):
        for item in value:
            _reject_lone_surrogates(item)
    elif isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and _contains_lone_surrogate(k):
                raise ValueError("invalid Unicode escape in YAML frontmatter")
            _reject_lone_surrogates(v)


def parse_frontmatter(raw_yaml, *, raw_string_keys=()):
    import yaml

    data = yaml.load(raw_yaml, Loader=get_unique_safe_loader(raw_string_keys))
    if not isinstance(data, dict):
        raise ValueError("frontmatter must be a mapping")
    _reject_lone_surrogates(data)
    return data


def read_frontmatter(path, *, raw_string_keys=()):
    text = Path(path).read_text(encoding="utf-8-sig")
    raw_yaml, _, _ = split_frontmatter_raw(text, strict=True)
    if raw_yaml is None:
        raise ValueError("missing YAML frontmatter")
    return parse_frontmatter(raw_yaml, raw_string_keys=raw_string_keys)


def _strip_yaml_comment(line: str) -> str:
    in_single = False
    in_double = False
    index = 0
    length = len(line)
    while index < length:
        ch = line[index]
        if in_double:
            if ch == "\\":
                index += 2
                continue
            if ch == '"':
                in_double = False
            index += 1
            continue
        if in_single:
            if ch == "'":
                if index + 1 < length and line[index + 1] == "'":
                    index += 2
                    continue
                in_single = False
            index += 1
            continue
        if ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        elif ch == "#" and (index == 0 or line[index - 1] in (" ", "\t")):
            return line[:index].rstrip(" \t")
        index += 1
    return line.rstrip(" \t")


def _replace_yaml_escape(match: re.Match) -> str:
    token = match.group(1)
    if len(token) > 1 and token[0] in ("x", "u", "U"):
        codepoint = int(token[1:], 16)
        if 0xD800 <= codepoint <= 0xDFFF or codepoint > 0x10FFFF:
            raise ValueError("invalid Unicode escape in YAML frontmatter")
        return chr(codepoint)
    return _YAML_ESCAPES.get(token, "\\" + token)


def _unescape_double_quoted_yaml(value: str) -> str:
    if len(value) < 2 or value[0] != '"' or value[-1] != '"':
        raise ValueError("unterminated double-quoted YAML scalar")
    inner = value[1:-1]
    idx = 0
    while idx < len(inner):
        if inner[idx] == "\\":
            if idx + 1 >= len(inner):
                raise ValueError("unterminated escape in double-quoted YAML scalar")
            idx += 2
            continue
        if inner[idx] == '"':
            raise ValueError("unexpected quote in double-quoted YAML scalar")
        idx += 1
    try:
        decoded = json.loads(value)
        if isinstance(decoded, str):
            if any(0xD800 <= ord(ch) <= 0xDFFF for ch in decoded):
                raise ValueError("invalid Unicode escape in YAML frontmatter")
            return decoded
    except json.JSONDecodeError:
        pass
    decoded = _YAML_ESCAPE_RE.sub(_replace_yaml_escape, inner)
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in decoded):
        raise ValueError("invalid Unicode escape in YAML frontmatter")
    return decoded


def _unquote_single_quoted_yaml(value: str) -> str:
    if len(value) < 2 or value[0] != "'" or value[-1] != "'":
        raise ValueError("unterminated single-quoted YAML scalar")
    inner = value[1:-1]
    idx = 0
    out = []
    while idx < len(inner):
        if inner[idx] == "'":
            if idx + 1 < len(inner) and inner[idx + 1] == "'":
                out.append("'")
                idx += 2
                continue
            raise ValueError("unexpected single quote in YAML scalar")
        out.append(inner[idx])
        idx += 1
    return "".join(out)


def _parse_yaml_flow_list(inner: str) -> list:
    if not inner.strip():
        return []
    items = []
    buf = []
    in_single = False
    in_double = False
    depth = 0
    idx = 0
    length = len(inner)
    while idx < length:
        ch = inner[idx]
        if in_double:
            buf.append(ch)
            if ch == "\\":
                if idx + 1 >= length:
                    raise ValueError("unterminated escape in YAML flow list")
                buf.append(inner[idx + 1])
                idx += 2
                continue
            if ch == '"':
                in_double = False
            idx += 1
            continue
        if in_single:
            buf.append(ch)
            if ch == "'":
                if idx + 1 < length and inner[idx + 1] == "'":
                    buf.append("'")
                    idx += 2
                    continue
                in_single = False
            idx += 1
            continue
        if ch == "'":
            in_single = True
            buf.append(ch)
        elif ch == '"':
            in_double = True
            buf.append(ch)
        elif ch == "[":
            depth += 1
            buf.append(ch)
        elif ch == "]":
            if depth <= 0:
                raise ValueError("unmatched ']' in YAML flow list")
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            token = "".join(buf).strip()
            if token:
                items.append(_parse_yaml_scalar(token))
            buf = []
        else:
            buf.append(ch)
        idx += 1
    if in_single or in_double or depth != 0:
        raise ValueError("unclosed delimiter in YAML flow list")
    tail = "".join(buf).strip()
    if tail:
        items.append(_parse_yaml_scalar(tail))
    return items


def _parse_yaml_scalar(raw: str, *, preserve_raw_string: bool = False):
    value = raw.strip()
    if not value or value in ("null", "Null", "NULL", "~"):
        return None
    if value[0] == "'":
        return _unquote_single_quoted_yaml(value)
    if value[0] == '"':
        return _unescape_double_quoted_yaml(value)
    if value[0] == "[":
        if not value.endswith("]"):
            raise ValueError("unclosed flow sequence in YAML frontmatter")
        return _parse_yaml_flow_list(value[1:-1])
    if value[0] == "{":
        if value.endswith("}") and not value[1:-1].strip():
            return {}
        raise ValueError("unsupported or unclosed flow mapping in YAML frontmatter")
    if ": " in value or ":\t" in value or value.endswith(":"):
        raise ValueError("unquoted mapping colon is not permitted in YAML plain scalar")
    if value in ("true", "True", "TRUE"):
        return True
    if value in ("false", "False", "FALSE"):
        return False
    if not preserve_raw_string:
        if _YAML_INT_RE.fullmatch(value):
            return int(value)
        if _YAML_FLOAT_RE.fullmatch(value):
            return float(value)
    return value


def _split_yaml_key_value(text: str) -> tuple[str, str] | None:
    if not text:
        return None
    if text[0] in ("'", '"'):
        quote = text[0]
        idx = 1
        length = len(text)
        while idx < length:
            ch = text[idx]
            if quote == '"' and ch == "\\":
                idx += 2
                continue
            if quote == "'" and ch == "'" and idx + 1 < length and text[idx + 1] == "'":
                idx += 2
                continue
            if ch == quote:
                rest = text[idx + 1:]
                if rest.startswith(":") and (len(rest) == 1 or rest[1] in (" ", "\t")):
                    key = _parse_yaml_scalar(text[: idx + 1], preserve_raw_string=True)
                    return str(key), rest[1:].strip()
                return None
            idx += 1
        return None
    match = _YAML_BARE_KEY_RE.match(text)
    if not match:
        return None
    return match.group(1), (match.group(2) or "").strip()


def _tokenize_yaml_lines(raw_yaml: str) -> list[tuple[int, str]]:
    raw_lines = raw_yaml.splitlines()
    entries: list[tuple[int, str]] = []
    idx = 0
    while idx < len(raw_lines):
        raw_line = raw_lines[idx].rstrip("\r\n")
        cleaned = _strip_yaml_comment(raw_line)
        if not cleaned.strip():
            idx += 1
            continue
        leading_len = len(cleaned) - len(cleaned.lstrip(" \t"))
        if "\t" in cleaned[:leading_len]:
            raise ValueError("YAML indentation cannot use tabs")
        indent = leading_len
        stripped = cleaned[indent:]
        probe = stripped[2:].lstrip(" ") if stripped.startswith("- ") else stripped
        kv = _split_yaml_key_value(probe)
        if kv is not None and kv[1] in ("|", "|-", "|+", ">", ">-", ">+"):
            style = kv[1]
            base_indent = indent + (len(stripped) - len(probe)) if stripped.startswith("- ") else indent
            block_lines: list[tuple[int | None, str]] = []
            block_indent: int | None = None
            idx += 1
            while idx < len(raw_lines):
                bline = raw_lines[idx].rstrip("\r\n")
                if not bline.strip():
                    block_lines.append((None, ""))
                    idx += 1
                    continue
                bindent = len(bline) - len(bline.lstrip(" "))
                if bindent <= base_indent:
                    break
                if block_indent is None:
                    block_indent = bindent
                elif bindent < block_indent:
                    break
                block_lines.append((bindent, bline[block_indent:]))
                idx += 1
            text_lines = ["" if bi is None else btxt for bi, btxt in block_lines]
            while text_lines and text_lines[-1] == "" and not style.endswith("+"):
                text_lines.pop()
            joined = ("\n" if style.startswith("|") else " ").join(text_lines)
            if block_lines and not style.endswith("-"):
                joined += "\n"
            prefix = stripped[: len(stripped) - len(style)]
            entries.append((indent, prefix + json.dumps(joined, ensure_ascii=False)))
            continue
        entries.append((indent, stripped))
        idx += 1
    return entries


def _parse_yaml_nested(entries, next_idx, parent_indent, key_set):
    if next_idx >= len(entries):
        return None, next_idx
    child_indent, child_text = entries[next_idx]
    is_seq = child_text == "-" or child_text.startswith("- ")
    if child_indent > parent_indent:
        if is_seq:
            return _parse_yaml_sequence(entries, next_idx, child_indent, key_set)
        return _parse_yaml_mapping(entries, next_idx, child_indent, key_set)
    if child_indent == parent_indent and is_seq:
        return _parse_yaml_sequence(entries, next_idx, child_indent, key_set)
    return None, next_idx


def _parse_yaml_mapping(entries, idx, map_indent, key_set, initial=None):
    result = {} if initial is None else initial
    while idx < len(entries):
        indent, text = entries[idx]
        if indent < map_indent:
            break
        if indent > map_indent:
            raise ValueError("unexpected indentation in YAML frontmatter")
        if text == "-" or text.startswith("- "):
            break
        kv = _split_yaml_key_value(text)
        if kv is None:
            raise ValueError(f"invalid YAML frontmatter line: {text}")
        key, val = kv
        if not isinstance(key, str) or key in result:
            raise ValueError("frontmatter keys must be unique strings")
        if val:
            result[key] = _parse_yaml_scalar(val, preserve_raw_string=(key in key_set))
            idx += 1
        else:
            result[key], idx = _parse_yaml_nested(entries, idx + 1, map_indent, key_set)
    return result, idx


def _parse_yaml_sequence(entries, idx, seq_indent, key_set):
    items = []
    while idx < len(entries):
        indent, text = entries[idx]
        if indent < seq_indent:
            break
        if indent > seq_indent:
            raise ValueError("unexpected indentation in YAML sequence")
        if not (text == "-" or text.startswith("- ")):
            break
        if text == "-" or not text[2:].strip():
            if idx + 1 >= len(entries) or entries[idx + 1][0] <= seq_indent:
                items.append(None)
                idx += 1
            else:
                child_indent, child_text = entries[idx + 1]
                if child_text == "-" or child_text.startswith("- "):
                    sub_val, idx = _parse_yaml_sequence(entries, idx + 1, child_indent, key_set)
                else:
                    sub_val, idx = _parse_yaml_mapping(entries, idx + 1, child_indent, key_set)
                items.append(sub_val)
            continue
        after_raw = text[1:].lstrip(" ")
        item_map_indent = seq_indent + (len(text) - len(after_raw))
        kv = None if after_raw[0] in ("'", '"', "[") else _split_yaml_key_value(after_raw)
        if kv is not None:
            first_key, first_val = kv
            entry = {}
            if first_val:
                entry[first_key] = _parse_yaml_scalar(first_val, preserve_raw_string=(first_key in key_set))
                idx += 1
            else:
                entry[first_key], idx = _parse_yaml_nested(entries, idx + 1, item_map_indent, key_set)
            if idx < len(entries) and entries[idx][0] == item_map_indent:
                next_text = entries[idx][1]
                if not (next_text == "-" or next_text.startswith("- ")):
                    entry, idx = _parse_yaml_mapping(entries, idx, item_map_indent, key_set, initial=entry)
            items.append(entry)
        else:
            items.append(_parse_yaml_scalar(after_raw, preserve_raw_string=False))
            idx += 1
    return items, idx


def _parse_frontmatter_stdlib(raw_yaml: str, *, raw_string_keys=()) -> dict:
    entries = _tokenize_yaml_lines(raw_yaml)
    if not entries:
        raise ValueError("frontmatter must be a mapping")
    first_indent, first_text = entries[0]
    if first_indent != 0 or first_text == "-" or first_text.startswith("- "):
        raise ValueError("frontmatter must be a mapping")
    key_set = frozenset(raw_string_keys)
    result, next_idx = _parse_yaml_mapping(entries, 0, 0, key_set)
    if next_idx != len(entries):
        raise ValueError("unexpected indentation in YAML frontmatter")
    _reject_lone_surrogates(result)
    return result


def parse_frontmatter_checked(
    text_or_raw: str,
    *,
    is_raw_yaml: bool = False,
    raw_string_keys=("source_commit", "commit"),
) -> tuple[dict | None, str | None]:
    if not isinstance(text_or_raw, str):
        return None, "frontmatter input must be a string"
    if is_raw_yaml:
        raw_yaml = text_or_raw
    else:
        try:
            raw_yaml, _, _ = split_frontmatter_raw(text_or_raw, strict=True)
        except ValueError as error:
            return None, str(error)
        if raw_yaml is None:
            return {}, None
    try:
        import yaml
    except ImportError:
        yaml = None
    if yaml is not None:
        try:
            return parse_frontmatter(raw_yaml, raw_string_keys=raw_string_keys), None
        except (ValueError, yaml.YAMLError) as error:
            return None, str(error)
    try:
        return _parse_frontmatter_stdlib(raw_yaml, raw_string_keys=raw_string_keys), None
    except ValueError as error:
        return None, str(error)
