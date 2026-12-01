import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath

PRODUCT = Path(__file__).resolve().parents[2]
ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
LABEL_RE = re.compile(r"[a-z0-9]{1,16}")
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


class Refusal(ValueError):
    pass


def emit_refusal(error):
    print(json.dumps({"status": "refused", "reason": str(error)}, indent=2), file=sys.stderr)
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


def has_symlink_ancestor(path, stop_root):
    current = Path(path)
    stop = Path(stop_root)
    if not current.is_relative_to(stop):
        return True
    while current != stop:
        if is_link(current):
            return True
        parent = current.parent
        if parent == current:
            return True
        current = parent
    return False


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
        temporary.replace(target)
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


def _toml_scalar(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)
    raise ValueError(f"unsupported TOML scalar type: {type(value).__name__}")


def format_install_spec(items):
    lines = ["schema_version = 1", ""]
    for item in items:
        item_id = make_item_id(item["id"])
        kind = item["kind"]
        lines.extend(["[[item]]", f'id = "{item_id}"', f'kind = "{kind}"', f"target = {json.dumps(str(item['target']))}"])
        if item.get("source") is not None:
            lines.append(f"source = {json.dumps(str(item['source']))}")
        if item.get("create_folder"):
            lines.append("create_folder = true")
        if item.get("set"):
            lines.extend(["", "[item.set]"])
            for key, value in item["set"].items():
                lines.append(f"{json.dumps(key)} = {_toml_scalar(value)}")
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

    class UniqueSafeLoader(yaml.SafeLoader):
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


def parse_frontmatter(raw_yaml, *, raw_string_keys=()):
    import yaml

    data = yaml.load(raw_yaml, Loader=get_unique_safe_loader(raw_string_keys))
    if not isinstance(data, dict):
        raise ValueError("frontmatter must be a mapping")
    return data


def read_frontmatter(path, *, raw_string_keys=()):
    text = Path(path).read_text(encoding="utf-8-sig")
    raw_yaml, _, _ = split_frontmatter_raw(text, strict=True)
    if raw_yaml is None:
        raise ValueError("missing YAML frontmatter")
    return parse_frontmatter(raw_yaml, raw_string_keys=raw_string_keys)
