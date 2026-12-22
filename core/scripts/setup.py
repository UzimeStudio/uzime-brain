import argparse
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import tomllib
from collections import Counter
from contextlib import contextmanager, nullcontext, suppress
from pathlib import Path, PureWindowsPath

_SCRIPTS = str(Path(__file__).resolve().parent)
_PRODUCT_DIR = str(Path(__file__).resolve().parents[2])
for _p in (_PRODUCT_DIR, _SCRIPTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.scripts._common import (  # noqa: E402
    ID_RE, PRODUCT, Refusal, _sync_sibling_alias, atomic_write, configure_utf8_stdio, emit_refusal,
    file_lock, first_link_ancestor, format_install_spec, is_link, make_item_id, parse_targets, slugify,
    toml_basic_string, toml_literal_string, write_new_file,
)
_sync_sibling_alias("install")
_sync_sibling_alias("config")
from core.scripts import install as install_mod  # noqa: E402
from core.scripts.config import SYMLINK_CONFIG_ERROR, load_config, load_machines, resolve_runtime_context  # noqa: E402
_sync_sibling_alias("install", install_mod)
_sync_sibling_alias("config")
_sync_sibling_alias("setup", sys.modules.get(__name__))

TEMPLATES, SKILLS, AGENTS = PRODUCT / "core/templates", PRODUCT / "core/skills", PRODUCT / "core/agents"
SCAFFOLD, EXAMPLE_INTRO = TEMPLATES / "vault", TEMPLATES / "example-vault"
EXAMPLE_NOTES = PRODUCT / "core/templates/example-vault/shelf"
SCAFFOLD_FOLDERS = ("inbox", "areas")
SCAFFOLD_FOLDERS_V2 = ("projects", "inbox", "areas", "wisdom", "wisdom/decisions", "wisdom/patterns", "wisdom/mistakes")
PROCESS_SKILLS = ("build-feature", "brain-review", "fix-bug")
LANGUAGE = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,34}")
TIME_ZONE = re.compile(r"UTC|[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){1,2}")
WINDOWS_STORE_PYTHON_RE = re.compile(r"(?:^|\\)windowsapps\\(?:[^\\]+\\)?python(?:\d+(?:\.\d+)*)?[tw]?\.exe$", re.IGNORECASE)
EPHEMERAL_UV_PYTHON_RE = re.compile(
    r"(?:^|/)(?:builds-v\d+/\.tmp[^/]+|archive-v\d+/[^/]+|environments-v\d+/[^/]+)(?:/|$)",
    re.IGNORECASE,
)
PROJECT_FOLDERS = (
    "Projects", "projects", "code", "Code", "dev", "Dev", "src", "repos", "work", "workspace", "GitHub",
    "Documents", "Documents/GitHub", "Documents/Projects", "Belgeler", "Belgeler/GitHub",
)
TRANSLATION = (
    "Shared Brain files stay in English. Replies come in your reply language. To read something in another language, "
    "ask for a translation of that note or section; it is produced for that request only and no translated copy is kept unless you ask for a file."
)
ME_LOCAL_V2_TEMPLATE = (
    "# Local identity\n\n"
    "Fill this file locally as `Me.local.md` in the root of your Brain vault. "
    "It is user-owned and excluded from product Git tracking.\n\n"
    "- Name:\n"
    "- Reading language:\n"
    "- Reply language:\n"
    "- Time zone:\n"
    "- Working preferences:\n\n"
    "The language and time-zone lines repeat `[preferences]` (`reading_language`, `reply_language`, `time_zone`) "
    "in portable `brain.toml`, which is what Brain's tools read. Keep them equal; `core/scripts/config.py` warns when they differ.\n\n"
    "Keep secrets out of this file. Machine-local repository paths belong in local `machines.toml` "
    "(for example `~/.config/uzime-brain/machines.toml`), while repository IDs and roles live in `brain.toml`. "
    "Shared working principles live in `core/working-principles.md`.\n"
)


def single_line(name, value, limit=200):
    if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value or len(value) > limit:
        raise ValueError(f"{name} must be one non-empty line of at most {limit} characters")
    return value.strip()


def _resolve_home(env=None) -> Path:
    source = os.environ if env is None else env
    if os.name == "nt":
        home, userprofile = source.get("HOME"), source.get("USERPROFILE")
        if home and home != userprofile and Path(home).is_dir():
            return Path(home)
        if userprofile:
            return Path(userprofile)
    elif source.get("HOME"):
        return Path(source["HOME"])
    return Path.home()


def _default_opencode_dir(home: Path, env) -> Path:
    xdg = (env.get("XDG_CONFIG_HOME") or "").strip()
    return (Path(xdg).expanduser() if xdg else home / ".config") / "opencode"


def _is_nonlink_within(path: Path, stop_root: Path | None = None) -> bool:
    target = Path(path).expanduser().absolute()
    if is_link(target):
        return False
    if stop_root is None:
        return not install_mod._has_user_link_ancestor(target)
    with suppress(ValueError):
        return first_link_ancestor(target, Path(stop_root).expanduser().absolute()) is None
    return not install_mod._has_user_link_ancestor(target)


def _autodetect_client_dir(candidate: Path, *, stop_root: Path | None = None) -> Path | None:
    return candidate.resolve() if (os.path.lexists(candidate) and _is_nonlink_within(candidate, stop_root) and candidate.is_dir()) else None


def _explicit_client_dir(raw_value, label: str) -> Path | None:
    if raw_value is None:
        return None
    target = Path(raw_value).expanduser().absolute()
    if install_mod._has_user_link_ancestor(target):
        raise Refusal(f"--{label} points to or through a symbolic link or junction; refusing to use {target}")
    return target.resolve()


def _is_reparse_point(path: Path) -> bool:
    target = Path(path)
    if is_link(target):
        return True
    if os.name == "nt":
        with suppress(OSError):
            st = os.lstat(target)
            if getattr(st, "st_reparse_tag", 0) & 0x20000000:
                return True
            if (getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT) and not target.is_dir():
                return True
    return False


def _has_link_or_reparse_ancestor(path: Path) -> bool:
    target = Path(path)
    if install_mod._has_user_link_ancestor(target):
        return True
    cur = target
    while True:
        if _is_reparse_point(cur) and not (sys.platform == "darwin" and cur.parent == Path("/") and cur.name in ("var", "tmp", "etc")):
            return True
        if cur.parent == cur:
            return False
        cur = cur.parent


def _mkdirs_checked(
    target_dir: Path,
    *,
    error_cls=ValueError,
    link_msg="parent folder is a symbolic link or junction",
    file_msg="ancestor exists and is not a directory",
) -> list[Path]:
    missing, cur = [], target_dir
    while not os.path.lexists(cur):
        missing.append(cur)
        if cur.parent == cur:
            break
        cur = cur.parent
    if _has_link_or_reparse_ancestor(cur):
        raise error_cls(link_msg)
    if not os.path.lexists(cur) or not cur.is_dir():
        raise error_cls(file_msg)
    created = []
    try:
        for folder in reversed(missing):
            if _is_reparse_point(folder.parent):
                raise error_cls(link_msg)
            folder.mkdir()
            created.append(folder)
            if _is_reparse_point(folder):
                raise error_cls(link_msg)
    except (OSError, ValueError):
        for folder in reversed(created):
            with suppress(OSError):
                folder.rmdir()
        raise
    return created


def is_windows_store_python(path):
    if path is None or not (raw := str(path).strip()):
        return False
    candidates = [raw]
    with suppress(OSError, RuntimeError, ValueError):
        candidates.append(str(Path(raw).expanduser().resolve()))
    with suppress(OSError, ValueError):
        candidates.append(os.path.realpath(os.path.expanduser(raw)))
    return any(WINDOWS_STORE_PYTHON_RE.search(c.replace("/", "\\").strip()) for c in candidates)


def is_ephemeral_uv_python(path: str | Path | None) -> bool:
    if path is None or not (raw := str(path).strip()):
        return False
    normalized = re.sub(r"/+", "/", raw.replace("\\", "/"))
    return bool(EPHEMERAL_UV_PYTHON_RE.search(normalized))


def _is_absolute_path_text(raw):
    expanded = os.path.expanduser(raw)
    return Path(expanded).is_absolute() or PureWindowsPath(expanded).is_absolute()


def _abs_preserving_venv(raw):
    expanded = os.path.expanduser(raw)
    return str(PureWindowsPath(expanded)) if (os.name != "nt" and PureWindowsPath(expanded).drive) else os.path.abspath(expanded)


def build_mcp_args(mcp_script, vault_path, machines_path=None):
    entry = [str(mcp_script)] if (PRODUCT / ".git").exists() else ["-m", "core.scripts.mcp"]
    return ["-B", *entry, "--vault", str(vault_path), *(["--machines", str(machines_path)] if machines_path is not None else [])]


def build_claude_mcp_entry(python_path, mcp_script, vault_path, machines_path=None):
    return {"type": "stdio", "command": str(python_path), "args": build_mcp_args(mcp_script, vault_path, machines_path)}


def build_cursor_mcp_entry(python_path, mcp_script, vault_path, machines_path=None):
    return {"command": str(python_path), "args": build_mcp_args(mcp_script, vault_path, machines_path)}


def build_opencode_mcp_entry(python_path, mcp_script, vault_path, machines_path=None):
    return {"type": "local", "command": [str(python_path), *build_mcp_args(mcp_script, vault_path, machines_path)]}


def _uses_legacy_opencode_mcp(target: Path) -> bool:
    if not os.path.lexists(target) or is_link(target) or not target.is_file():
        return False
    with suppress(OSError, UnicodeDecodeError, json.JSONDecodeError):
        data = json.loads(target.read_bytes().decode("utf-8-sig"))
        if isinstance(data, dict) and isinstance(mcp_obj := data.get("mcp"), dict) and "servers" not in mcp_obj:
            return any(k != "uzime-brain" and isinstance(v, dict) and "type" in v for k, v in mcp_obj.items())
    return False


@contextmanager
def _bootstrap_create_depth(depth: int = 2):
    prev = install_mod.MAX_CREATE_DEPTH
    install_mod.MAX_CREATE_DEPTH = max(prev, depth)
    try:
        yield
    finally:
        install_mod.MAX_CREATE_DEPTH = prev


def render_codex_mcp_block(python_path, mcp_script, vault_path, machines_path=None):
    args = build_mcp_args(mcp_script, vault_path, machines_path)
    block = f"[mcp_servers.uzime-brain]\ncommand = {toml_literal_string(str(python_path))}\nargs = [{', '.join(toml_literal_string(a) for a in args)}]\n"
    server = tomllib.loads(block).get("mcp_servers", {}).get("uzime-brain", {})
    if server.get("command") != str(python_path) or server.get("args") != args:
        raise ValueError("rendered Codex MCP TOML block failed round-trip verification")
    return block


def supports_file_symlinks():
    try:
        with tempfile.TemporaryDirectory(prefix="uzime-symprobe-") as scratch:
            src, dst = Path(scratch) / "src.txt", Path(scratch) / "dst.txt"
            src.write_bytes(b"ok")
            dst.symlink_to(src)
            return True
    except (OSError, NotImplementedError):
        return False


def render_config(args):
    template = (TEMPLATES / "vault.toml").read_text(encoding="utf-8")
    for key in ("project_root", "reading_language", "reply_language", "time_zone"):
        pattern = re.compile(rf"^({key} = ).*$", re.MULTILINE)
        if len(pattern.findall(template)) != 1:
            raise ValueError(f"template vault.toml no longer has exactly one {key} line")
        template = pattern.sub(lambda m, v=getattr(args, key): m.group(1) + toml_basic_string(v), template, count=1)
    return template


def render_brain_config(vault_name, vault_id, reading_language, reply_language, time_zone):
    return (
        f"schema_version = 2\n\n[vault]\nname = {toml_basic_string(vault_name)}\nid = {toml_basic_string(vault_id)}\n\n"
        f"[preferences]\nreading_language = {toml_basic_string(reading_language)}\n"
        f"reply_language = {toml_basic_string(reply_language)}\ntime_zone = {toml_basic_string(time_zone)}\n\n[repos]\n"
    )


def render_machines_config(project_root=None, *, default_vault=None, vault_id=None):
    lines = ["schema_version = 1", *([f"default_vault = {toml_basic_string(str(default_vault))}"] if default_vault else []), ""]
    if project_root:
        lines.extend(["[workspace]", f"project_root = {toml_basic_string(project_root)}", ""])
    if default_vault and vault_id:
        lines.extend([f"[vaults.{vault_id}]", f"path = {toml_basic_string(str(default_vault))}", ""])
    return "\n".join([*lines, "[repos]", ""])


def _validate_v2_config_text(brain_text, machines_text, expected_name, expected_tz):
    parsed = tomllib.loads(brain_text)
    if parsed.get("schema_version") != 2 or parsed.get("vault", {}).get("name") != expected_name or parsed.get("preferences", {}).get("time_zone") != expected_tz:
        raise ValueError("the rendered brain.toml does not round-trip")
    if not isinstance(repos := parsed.get("repos"), dict):
        raise ValueError("brain.toml must contain a [repos] table")
    for repo_id, entry in repos.items():
        if isinstance(entry, dict) and entry.get("path"):
            raise ValueError(f"brain.toml repo {repo_id!r} must not store a local path; put paths in machines.toml")
    if machines_text is not None:
        m_parsed = tomllib.loads(machines_text)
        if m_parsed.get("schema_version") != 1 or not isinstance(m_parsed.get("repos"), dict):
            raise ValueError("rendered machines.toml is invalid")
    with tempfile.TemporaryDirectory() as scratch:
        brain_probe = Path(scratch) / "brain.toml"
        brain_probe.write_text(brain_text, encoding="utf-8", newline="\n")
        machines_probe = None
        if machines_text is not None:
            machines_probe = Path(scratch) / "machines.toml"
            machines_probe.write_text(machines_text, encoding="utf-8", newline="\n")
        load_config(brain_probe, machines_path=machines_probe if machines_probe is not None else False)


def render_identity(args, *, config_format="v1"):
    template = ME_LOCAL_V2_TEMPLATE if config_format == "v2" else (TEMPLATES / "Me.local.md").read_text(encoding="utf-8")
    values = {
        "Name": f" {args.name}", "Reading language": f" {args.reading_language}",
        "Reply language": f" {args.reply_language}", "Time zone": f" {args.time_zone}",
        "Working preferences": "".join(f"\n  - {line}" for line in args.preference),
    }
    for label, value in values.items():
        pattern = re.compile(rf"^- {re.escape(label)}:$", re.MULTILINE)
        if len(pattern.findall(template)) != 1:
            raise ValueError(f"template Me.local.md no longer has exactly one '{label}' line")
        template = pattern.sub(lambda m, lbl=label, val=value: f"- {lbl}:{val}", template, count=1)
    return template


def cmd_init(args):
    config_format = getattr(args, "format", "v1") or "v1"
    if config_format not in ("v1", "v2"):
        raise ValueError("format must be 'v1' or 'v2'")
    if args.vault is None or not str(args.vault).strip():
        raise ValueError("vault path must be a non-empty path")
    raw_vault = Path(args.vault).expanduser().absolute()
    vault = Path(os.path.abspath(raw_vault))
    link_err = "vault folder or ancestor is a symbolic link or junction; refusing to initialize"
    if _has_link_or_reparse_ancestor(raw_vault) or _has_link_or_reparse_ancestor(vault):
        raise Refusal(link_err)
    create_vault_folder = False
    if config_format == "v1":
        if not vault.is_dir():
            raise ValueError("vault folder does not exist")
    else:
        if os.path.lexists(vault):
            if not vault.is_dir():
                raise Refusal("vault path exists and is not a directory; refusing to initialize")
        else:
            anc = vault.parent
            while not os.path.lexists(anc):
                if anc.parent == anc:
                    break
                anc = anc.parent
            if not os.path.lexists(anc) or not anc.is_dir():
                raise Refusal("vault ancestor exists and is not a directory; refusing to initialize")
            create_vault_folder = True
    args.name = single_line("name", args.name)
    for field in ("reading_language", "reply_language"):
        if not LANGUAGE.fullmatch(getattr(args, field) or ""):
            raise ValueError(f"{field.replace('_', '-')} must be a language identifier such as en or tr")
    args.time_zone = single_line("time-zone", args.time_zone, 64)
    if not TIME_ZONE.fullmatch(args.time_zone):
        raise ValueError("time-zone must be UTC or an IANA zone such as Europe/Istanbul")
    args.preference = [single_line("preference", line) for line in args.preference]

    machines_path = machines_text = vault_name = None
    if config_format == "v1":
        args.project_root = single_line("project-root", args.project_root)
        files = {"vault.toml": render_config(args), "Me.local.md": render_identity(args, config_format="v1")}
    else:
        project_root = single_line("project-root", args.project_root) if args.project_root is not None else None
        vault_name = single_line("vault-name", getattr(args, "vault_name", None) or vault.name or "brain", 100)
        if (raw_vid := getattr(args, "vault_id", None)) is not None:
            vault_id = single_line("vault-id", raw_vid, 64)
            if not ID_RE.fullmatch(vault_id):
                raise ValueError("vault-id must be lowercase letters, digits and hyphens")
        else:
            cand = slugify(vault_name, max_len=64, fallback="brain")
            vault_id = cand if ID_RE.fullmatch(cand) else "brain"
        files = {
            "brain.toml": render_brain_config(vault_name, vault_id, args.reading_language, args.reply_language, args.time_zone),
            "Me.local.md": render_identity(args, config_format="v2"),
        }
        if (base_template := SCAFFOLD / "Projects.base").is_file():
            files["Projects.base"] = base_template.read_text(encoding="utf-8").replace("\r\n", "\n")
        if machines_arg := getattr(args, "machines", None):
            if not str(machines_arg).strip():
                raise ValueError("machines path must be a non-empty path")
            raw_machines = Path(machines_arg).expanduser().absolute()
            machines_path = Path(os.path.abspath(raw_machines))
            if _has_link_or_reparse_ancestor(raw_machines) or _has_link_or_reparse_ancestor(machines_path):
                raise Refusal("machines.toml or ancestor is a symbolic link or junction; refusing to initialize")
            if (
                machines_path == vault
                or vault in machines_path.parents
                or machines_path.resolve() == vault.resolve()
                or vault.resolve() in machines_path.resolve().parents
            ):
                raise Refusal("machines.toml holds machine-local paths and must live outside the portable v2 vault")
            machines_text = render_machines_config(project_root, default_vault=str(vault), vault_id=vault_id)

    existing = [name for name in files if os.path.lexists(vault / name)]
    if machines_path is not None and os.path.lexists(machines_path):
        existing.append(str(machines_path))
    if existing:
        raise ValueError("already exists, never overwritten: " + ", ".join(existing) + "; edit the existing file by hand")

    if config_format == "v1":
        with tempfile.TemporaryDirectory() as scratch:
            probe = Path(scratch) / "vault.toml"
            probe.write_text(files["vault.toml"], encoding="utf-8", newline="\n")
            load_config(probe)
            parsed = tomllib.loads(files["vault.toml"])
            if parsed["workspace"]["project_root"] != args.project_root or parsed["preferences"]["time_zone"] != args.time_zone:
                raise ValueError("the rendered configuration does not round-trip")
    else:
        _validate_v2_config_text(files["brain.toml"], machines_text, vault_name, args.time_zone)

    file_map = {name: str(vault / name) for name in files}
    draft_map = dict(files)
    if machines_path is not None:
        file_map["machines.toml"], draft_map["machines.toml"] = str(machines_path), machines_text

    report = {"vault": str(vault), "applied": args.apply, "files": file_map, "translation": TRANSLATION}
    if config_format == "v2":
        report["format"] = "v2"
        report["create_folder"] = create_vault_folder
    if not args.apply:
        report["draft"] = draft_map
    else:
        written, created_dirs = [], []
        try:
            if config_format == "v2" and create_vault_folder:
                created_dirs.extend(
                    _mkdirs_checked(
                        vault,
                        error_cls=Refusal,
                        link_msg=link_err,
                        file_msg="vault ancestor exists and is not a directory; refusing to initialize",
                    )
                )
                if _has_link_or_reparse_ancestor(vault) or not vault.is_dir():
                    raise Refusal(link_err)
            for name, text in files.items():
                dest = vault / name
                with open(dest, "x", encoding="utf-8", newline="\n") as stream:
                    stream.write(text)
                written.append(dest)
            if machines_path is not None:
                created_dirs.extend(_mkdirs_checked(machines_path.parent))
                with open(machines_path, "x", encoding="utf-8", newline="\n") as stream:
                    stream.write(machines_text)
                written.append(machines_path)
            if config_format == "v1":
                load_config(vault / "vault.toml")
            else:
                load_config(vault / "brain.toml", machines_path=machines_path if machines_path is not None else False)
        except (OSError, ValueError):
            for path in reversed(written):
                path.unlink(missing_ok=True)
            for folder in reversed(created_dirs):
                with suppress(OSError):
                    folder.rmdir()
            raise
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def scaffold_files(example, *, include_base=False):
    files = {path.relative_to(SCAFFOLD).as_posix(): path for path in sorted(SCAFFOLD.rglob("*.md"))}
    if include_base and (SCAFFOLD / "Projects.base").is_file():
        files["Projects.base"] = SCAFFOLD / "Projects.base"
    if example:
        intro_files = [
            p for p in (sorted(EXAMPLE_INTRO.rglob("*.md")) if EXAMPLE_INTRO.is_dir() else [])
            if not (EXAMPLE_NOTES.is_relative_to(EXAMPLE_INTRO) and p.is_relative_to(EXAMPLE_NOTES))
        ]
        note_files = sorted(EXAMPLE_NOTES.rglob("*.md")) if EXAMPLE_NOTES.is_dir() else []
        if not intro_files or not note_files:
            raise ValueError(f"example vault templates are missing under {EXAMPLE_INTRO} or {EXAMPLE_NOTES}")
        files.update({"example/" + p.relative_to(EXAMPLE_INTRO).as_posix(): p for p in intro_files})
        files.update({"example/shelf/" + p.relative_to(EXAMPLE_NOTES).as_posix(): p for p in note_files})
    return files


def _resolve_setup_vault_and_machines(vault_arg, machines_arg, *, op_name):
    is_checkout = (PRODUCT / ".git").exists()
    raw_machines = None
    if machines_arg is not None:
        if isinstance(machines_arg, str) and not machines_arg.strip():
            raise ValueError("machines path must be a non-empty path")
        raw_machines = Path(machines_arg).expanduser().absolute()
        if install_mod._has_user_link_ancestor(raw_machines):
            raise Refusal("machines.toml or ancestor is a symbolic link or junction")

    if vault_arg is not None:
        if isinstance(vault_arg, str) and not vault_arg.strip():
            raise ValueError("vault path must be a non-empty path")
        raw_vault = Path(vault_arg).expanduser().absolute()
        if install_mod._has_user_link_ancestor(raw_vault):
            raise Refusal(f"vault folder or ancestor is a symbolic link or junction; refusing to {op_name}")
        vault_path = raw_vault.resolve()
        machines_path = raw_machines.resolve() if raw_machines is not None else None
        if machines_path is None and os.path.lexists(vault_path / "brain.toml") and not is_link(vault_path / "brain.toml") and (vault_path / "brain.toml").is_file():
            with suppress(OSError, ValueError):
                auto_ctx = resolve_runtime_context(product_root=PRODUCT)
                cand_m = auto_ctx.get("machines_path")
                if auto_ctx.get("vault_root") == vault_path and cand_m is not None and not install_mod._has_user_link_ancestor(cand_m):
                    machines_path = cand_m.resolve()
        return vault_path, machines_path

    ctx = resolve_runtime_context(machines=raw_machines.resolve() if raw_machines is not None else None, product_root=PRODUCT)
    cfg_err = ctx.get("config_error")
    if cfg_err == SYMLINK_CONFIG_ERROR:
        raise Refusal(cfg_err)

    prod_vault = (PRODUCT / "vault").resolve()
    has_explicit_env = bool((os.environ.get("UZIME_BRAIN_VAULT") or "").strip() or (os.environ.get("UZIME_BRAIN_CONFIG") or "").strip())
    has_explicit_machines = raw_machines is not None or bool((os.environ.get("UZIME_BRAIN_MACHINES") or "").strip())
    ctx_vault = ctx.get("vault_root")

    if not is_checkout:
        if ctx_vault is None or (ctx_vault == prod_vault and not has_explicit_env):
            if cfg_err and str(prod_vault) not in cfg_err and "no vault" not in cfg_err.lower():
                raise ValueError(cfg_err)
            raise ValueError("pass --vault <dir> or configure default_vault in ~/.config/uzime-brain/machines.toml")

    if cfg_err and (has_explicit_env or has_explicit_machines):
        raise ValueError(cfg_err)

    raw_vault = Path(ctx_vault) if ctx_vault is not None else (PRODUCT / "vault")
    if raw_vault == prod_vault and is_checkout:
        raw_fb = PRODUCT / "vault"
        if is_link(raw_fb) or first_link_ancestor(raw_fb, PRODUCT) is not None:
            raise Refusal(f"vault folder is a symbolic link or junction; refusing to {op_name}")
    elif install_mod._has_user_link_ancestor(raw_vault):
        raise Refusal(f"vault folder or ancestor is a symbolic link or junction; refusing to {op_name}")

    vault_path = raw_vault.resolve()
    if raw_machines is not None:
        machines_path = raw_machines.resolve()
    else:
        cand_m = ctx.get("machines_path")
        if cand_m is not None and install_mod._has_user_link_ancestor(cand_m):
            raise Refusal("machines.toml or ancestor is a symbolic link or junction")
        machines_path = cand_m.resolve() if cand_m is not None else None
    return vault_path, machines_path


def cmd_scaffold(args):
    vault, _ = _resolve_setup_vault_and_machines(getattr(args, "vault", None), getattr(args, "machines", None), op_name="scaffold")
    if is_link(vault / "vault.toml") or is_link(vault / "brain.toml"):
        raise Refusal("symlinked configuration files are not permitted")
    has_v1, has_v2 = (vault / "vault.toml").is_file(), (vault / "brain.toml").is_file()
    if not (has_v1 or has_v2):
        raise ValueError("vault/vault.toml or vault/brain.toml does not exist; run init first")
    fmt = getattr(args, "format", None)
    is_v2 = (fmt == "v2") or (fmt is None and has_v2)
    files = scaffold_files(args.example, include_base=is_v2)
    folder_names = SCAFFOLD_FOLDERS_V2 if is_v2 else SCAFFOLD_FOLDERS
    for rel in (*folder_names, *files):
        dest = vault / rel
        if first_link_ancestor(dest, vault) is not None or is_link(dest):
            raise Refusal(f"vault path {rel!r} points to or through a symbolic link or junction; refusing to scaffold")
    folders = [name for name in folder_names if not os.path.lexists(vault / name)]
    create = [name for name in files if not os.path.lexists(vault / name)]
    report = {"vault": str(vault), "applied": args.apply, "create": [n + "/" for n in folders] + create, "kept": [n for n in files if n not in create]}
    if args.apply:
        made = []
        try:
            for name in folders + [str(Path(n).parent) for n in create]:
                for folder in reversed([vault / name, *(vault / name).parents]):
                    if folder.is_relative_to(vault) and folder != vault:
                        if is_link(folder):
                            raise Refusal("vault subfolder changed to a symbolic link or junction")
                        if not os.path.lexists(folder):
                            folder.mkdir()
                            made.append(folder)
            for name in create:
                with open(vault / name, "x", encoding="utf-8", newline="\n") as stream:
                    stream.write(files[name].read_text(encoding="utf-8"))
                made.append(vault / name)
        except OSError:
            for path in reversed(made):
                with suppress(OSError):
                    path.rmdir() if path.is_dir() else path.unlink(missing_ok=True)
            raise
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def _discover_claude_agents(root=None):
    base = Path(root) if root is not None else AGENTS
    return sorted(((p.stem, p.resolve()) for p in base.glob("*.md") if p.name != "README.md" and p.is_file()), key=lambda pair: pair[0]) if base.is_dir() else []


def _discover_codex_agents(root=None):
    base, found = Path(root) if root is not None else AGENTS, {}
    for folder in (base / "codex", base):
        if folder.is_dir():
            for path in sorted(folder.glob("*.toml")):
                if path.is_file() and path.stem not in found:
                    found[path.stem] = path.resolve()
    return sorted(found.items(), key=lambda pair: pair[0])


def _write_mode_spec(output_path, items, mode):
    if mode not in ("link", "copy"):
        raise ValueError("mode must be 'link' or 'copy'")
    output = write_new_file(output_path, format_install_spec(items, schema_version=1 if mode == "link" else 2))
    return output, f"preview it with brain install plan {output} (or python -B {PRODUCT / 'core/scripts/install.py'} plan {output}); nothing has been {'linked' if mode == 'link' else 'copied'}"


def cmd_attribution(args):
    items = [{"id": make_item_id("claude-attribution", lbl), "kind": "json", "target": tgt, "set": {"attribution.commit": "", "attribution.pr": ""}} for lbl, tgt in parse_targets(args.target)]
    output = write_new_file(args.output, format_install_spec(items))
    print(json.dumps({"spec": str(output), "effect": "hides the commit trailer and the pull request attribution line in Claude Code", "next": f"preview it with brain install plan {output} (or python -B {PRODUCT / 'core/scripts/install.py'} plan {output}); nothing has been changed"}, indent=2, ensure_ascii=False))
    return 0


def cmd_skills(args):
    available = sorted(p.name for p in SKILLS.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())
    chosen = list(dict.fromkeys(args.skill)) or available
    if unknown := [n for n in chosen if n not in available]:
        raise ValueError("unknown skill: " + ", ".join(unknown) + "; available: " + ", ".join(available))
    family = [n for n in PROCESS_SKILLS if n in available]
    if any(n in chosen for n in family) and not all(n in chosen for n in family):
        raise ValueError("the process skills link to each other; choose all of them or none: " + ", ".join(family))
    default_mode = "link" if (PRODUCT / ".git").exists() else "copy"
    mode = getattr(args, "mode", None) or default_mode
    items = [{"id": make_item_id(n, lbl), "kind": mode, "target": folder / n, "source": SKILLS / n} for lbl, folder in parse_targets(args.folder) for n in chosen]
    output, next_hint = _write_mode_spec(args.output, items, mode)
    print(json.dumps({"spec": str(output), "skills": chosen, "mode": mode, "next": next_hint}, indent=2, ensure_ascii=False))
    return 0


def cmd_agents(args):
    client = getattr(args, "client", "claude") or "claude"
    if client not in ("claude", "codex", "cursor"):
        raise ValueError("client must be 'claude', 'codex' or 'cursor'")
    default_mode = "link" if (PRODUCT / ".git").exists() else "copy"
    mode = getattr(args, "mode", None) or default_mode
    discovered = _discover_codex_agents() if client == "codex" else _discover_claude_agents()
    if not discovered:
        raise ValueError(f"Brain has no {client} agent definitions in core/agents")
    ext = ".toml" if client == "codex" else ".md"
    items = [{"id": make_item_id("agent", n, lbl), "kind": mode, "target": folder / (n + ext), "source": src, "create_folder": True} for lbl, folder in parse_targets(args.folder) for n, src in discovered]
    output, next_hint = _write_mode_spec(args.output, items, mode)
    print(json.dumps({"spec": str(output), "client": client, "mode": mode, "agents": [n for n, _ in discovered], "next": next_hint}, indent=2, ensure_ascii=False))
    return 0


def _make_install_item(item_id, kind, target, source, *, create_folder=True):
    item = {"id": make_item_id(item_id), "kind": kind, "target": Path(target), "source": Path(source).resolve(), "create_folder": create_folder}
    if kind == "copy":
        item["is_dir"] = item["source"].is_dir()
        item["source_sha256"] = install_mod.compute_copy_sha256(item["source"], max_file_bytes=install_mod.MAX_SOURCE, max_total_bytes=install_mod.MAX_COPY_TOTAL)
    return item


def _json_mcp_item(item_id, target, settings):
    return {"id": item_id, "kind": "json", "target": target, "source": None, "create_folder": True, "set": settings}


def _sync_v2_machines_binding(vault_path: Path, machines_path: Path, *, apply: bool) -> dict | None:
    brain_file = vault_path / "brain.toml"
    if not os.path.lexists(brain_file):
        return None
    if is_link(vault_path) or is_link(brain_file) or not brain_file.is_file():
        raise Refusal("symlinked or non-regular brain.toml is not permitted")
    if install_mod._has_user_link_ancestor(machines_path):
        raise Refusal("machines.toml or ancestor is a symbolic link or junction")
    brain_data = tomllib.loads(brain_file.read_text(encoding="utf-8-sig"))
    if brain_data.get("schema_version") != 2:
        return None
    raw_vid = (brain_data.get("vault") or {}).get("id")
    vault_id = raw_vid.strip() if isinstance(raw_vid, str) and raw_vid.strip() and ID_RE.fullmatch(raw_vid.strip()) else None

    created: list[Path] = []
    if apply and not os.path.lexists(machines_path.parent):
        created = _mkdirs_checked(machines_path.parent, error_cls=Refusal)
    lock_ctx = file_lock(Path(str(machines_path) + ".lock")) if apply else nullcontext()
    try:
        with lock_ctx:
            if install_mod._has_user_link_ancestor(machines_path):
                raise Refusal("machines.toml or ancestor is a symbolic link or junction")
            if not os.path.lexists(machines_path):
                rendered = render_machines_config(default_vault=str(vault_path), vault_id=vault_id)
                if apply:
                    try:
                        with open(machines_path, "x", encoding="utf-8", newline="\n") as stream:
                            stream.write(rendered)
                        load_machines(machines_path, vault_id=vault_id)
                    except (OSError, ValueError):
                        machines_path.unlink(missing_ok=True)
                        raise
                return {"path": str(machines_path), "action": "create", "default_vault": str(vault_path), "vault_id": vault_id}

            if not machines_path.is_file():
                raise Refusal("machines.toml exists and is not a regular file")
            raw_text = machines_path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
            m_data = tomllib.loads(raw_text)
            if m_data.get("schema_version") != 1:
                raise Refusal("machines.toml schema_version must be integer 1")
            need_default = "default_vault" not in m_data
            vaults_tbl = m_data.get("vaults") if isinstance(m_data.get("vaults"), dict) else {}
            v_entry = vaults_tbl.get(vault_id) if (vault_id and isinstance(vaults_tbl.get(vault_id), dict)) else None
            need_vault_path = bool(vault_id) and (v_entry is None or "path" not in v_entry)
            if not need_default and not need_vault_path:
                return {"path": str(machines_path), "action": "unchanged", "default_vault": str(m_data.get("default_vault")), "vault_id": vault_id}

            updated = raw_text
            if need_default:
                sv_re = re.compile(r"^([ \t]*schema_version[ \t]*=[ \t]*1[ \t]*(?:#[^\n]*)?)$", re.MULTILINE)
                if not sv_re.search(updated):
                    raise Refusal("machines.toml is missing top-level schema_version = 1 line")
                updated = sv_re.sub(lambda m: f"{m.group(1)}\ndefault_vault = {toml_basic_string(str(vault_path))}", updated, count=1)
            if need_vault_path:
                esc = re.escape(vault_id)
                hdr_re = re.compile(rf"^([ \t]*\[vaults\.(?:{esc}|\"{esc}\"|'{esc}')\][ \t]*(?:#[^\n]*)?)$", re.MULTILINE)
                if hdr_re.search(updated):
                    updated = hdr_re.sub(lambda m: f"{m.group(1)}\npath = {toml_basic_string(str(vault_path))}", updated, count=1)
                else:
                    sep = "" if updated.endswith("\n\n") else ("\n" if updated.endswith("\n") else "\n\n")
                    updated = f"{updated}{sep}[vaults.{vault_id}]\npath = {toml_basic_string(str(vault_path))}\n"
            tomllib.loads(updated)
            if apply:
                atomic_write(machines_path, updated.encode("utf-8"), machines_path)
                load_machines(machines_path, vault_id=vault_id)
            return {"path": str(machines_path), "action": "update", "default_vault": str(m_data.get("default_vault") or vault_path), "vault_id": vault_id}
    except (OSError, ValueError):
        for folder in reversed(created):
            with suppress(OSError):
                folder.rmdir()
        raise


PROFILE_CLIENT_KEYS = ("claude_dir", "codex_dir", "agents_dir", "cursor_dir", "opencode_dir", "pi_dir")


def load_profile(state: Path) -> dict | None:
    path = install_mod.check_state_subpath(state, Path(state) / "profile.json")
    if not os.path.lexists(path):
        return None
    if not path.is_file():
        raise Refusal("state profile.json exists and is not a regular file")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as err:
        raise Refusal(f"state profile.json is invalid JSON: {err}") from err
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data.get("schema_version") != 1:
        raise Refusal("state profile.json schema_version must be integer 1")
    if type(data.get("copy")) is not bool or type(data.get("with_mcp")) is not bool:
        raise Refusal("state profile.json copy and with_mcp must be booleans")
    py_val = data.get("python")
    if py_val is not None and (not isinstance(py_val, str) or not py_val.strip()):
        raise Refusal("state profile.json python must be null or a non-empty string")
    vault_val = data.get("vault")
    if not isinstance(vault_val, str) or not vault_val.strip():
        raise Refusal("state profile.json vault must be a non-empty string")
    machines_val = data.get("machines")
    if machines_val is not None and (not isinstance(machines_val, str) or not machines_val.strip()):
        raise Refusal("state profile.json machines must be null or a non-empty string")
    cdirs = data.get("client_dirs")
    if not isinstance(cdirs, dict):
        raise Refusal("state profile.json client_dirs must be an object")
    clean_cdirs: dict[str, str | None] = {}
    for key in PROFILE_CLIENT_KEYS:
        raw_dir = cdirs.get(key)
        if raw_dir is None:
            clean_cdirs[key] = None
        elif isinstance(raw_dir, str) and raw_dir.strip():
            checked_dir = _explicit_client_dir(raw_dir, key.replace("_", "-"))
            clean_cdirs[key] = str(checked_dir) if checked_dir is not None else None
        else:
            raise Refusal(f"state profile.json client_dirs.{key} must be null or a non-empty string")
    item_ids = data.get("installed_item_ids")
    if not isinstance(item_ids, list) or any(not isinstance(i, str) or not ID_RE.fullmatch(i) for i in item_ids):
        raise Refusal("state profile.json installed_item_ids must be a list of valid item IDs")
    return {
        "schema_version": 1,
        "copy": data["copy"],
        "with_mcp": data["with_mcp"],
        "python": py_val,
        "vault": vault_val,
        "machines": machines_val,
        "client_dirs": clean_cdirs,
        "installed_item_ids": list(dict.fromkeys(item_ids)),
    }


def save_profile(state: Path, profile: dict) -> None:
    checked_state = install_mod.check_state(state)
    profile_path = install_mod.check_state_subpath(checked_state, checked_state / "profile.json")
    checked_state.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "copy": bool(profile["copy"]),
        "with_mcp": bool(profile["with_mcp"]),
        "python": profile["python"],
        "vault": str(profile["vault"]),
        "machines": str(profile["machines"]) if profile.get("machines") is not None else None,
        "client_dirs": {k: profile["client_dirs"].get(k) for k in PROFILE_CLIENT_KEYS},
        "installed_item_ids": list(dict.fromkeys(profile["installed_item_ids"])),
    }
    atomic_write(profile_path, json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True).encode("utf-8"))


def _active_ledger_items_by_id(ledger: dict) -> dict[str, dict]:
    active: dict[str, dict] = {}
    for run in ledger.get("runs", []):
        if not run.get("rolled_back"):
            for rec in run.get("items", []):
                if not rec.get("rolled_back"):
                    if rec.get("kind") == "retired" or rec.get("action") == "remove_retired":
                        active.pop(rec["id"], None)
                    else:
                        active[rec["id"]] = rec
    return active


def _extract_mcp_from_active(active: dict[str, dict], state: Path) -> tuple[str | None, str | None, Path | None]:
    python_val: str | None = None
    machines_val: str | None = None
    claude_mcp_target: Path | None = None

    def _scan_args(arg_list) -> None:
        nonlocal machines_val
        if isinstance(arg_list, list) and "--machines" in arg_list:
            idx = arg_list.index("--machines")
            if idx + 1 < len(arg_list) and isinstance(arg_list[idx + 1], str) and arg_list[idx + 1].strip():
                machines_val = machines_val or arg_list[idx + 1]

    if "mcp-claude" in active:
        rec = active["mcp-claude"]
        claude_mcp_target = Path(rec["target"])
        for chg in rec.get("changes") or ():
            if chg.get("path") == "mcpServers.uzime-brain.command" and isinstance(chg.get("to"), str):
                python_val = python_val or chg["to"]
            elif chg.get("path") == "mcpServers.uzime-brain.args":
                _scan_args(chg.get("to"))
        if python_val is None and claude_mcp_target.is_file() and not is_link(claude_mcp_target):
            with suppress(OSError, UnicodeDecodeError, json.JSONDecodeError):
                srv = ((json.loads(claude_mcp_target.read_text(encoding="utf-8-sig")).get("mcpServers") or {}).get("uzime-brain")) or {}
                if isinstance(srv.get("command"), str):
                    python_val = srv["command"]
                _scan_args(srv.get("args"))

    if python_val is None and "mcp-cursor" in active:
        rec = active["mcp-cursor"]
        for chg in rec.get("changes") or ():
            if chg.get("path") == "mcpServers.uzime-brain.command" and isinstance(chg.get("to"), str):
                python_val = python_val or chg["to"]
            elif chg.get("path") == "mcpServers.uzime-brain.args":
                _scan_args(chg.get("to"))

    if python_val is None and "mcp-opencode" in active:
        rec = active["mcp-opencode"]
        for chg in rec.get("changes") or ():
            to_val = chg.get("to")
            cmd_list = to_val.get("command") if isinstance(to_val, dict) else (to_val if isinstance(to_val, list) else None)
            if isinstance(cmd_list, list) and cmd_list and isinstance(cmd_list[0], str):
                python_val = python_val or cmd_list[0]
                _scan_args(cmd_list[1:])

    if python_val is None and "mcp-codex" in active:
        codex_src = state / "sources" / "mcp-codex.toml"
        with suppress(OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, Refusal):
            install_mod.check_state_subpath(state, codex_src)
            if codex_src.is_file():
                srv = (tomllib.loads(codex_src.read_text(encoding="utf-8-sig")).get("mcp_servers") or {}).get("uzime-brain") or {}
                if isinstance(srv.get("command"), str):
                    python_val = srv["command"]
                _scan_args(srv.get("args"))

    return python_val, machines_val, claude_mcp_target


def infer_profile_from_ledger(ledger: dict, *, vault_path: Path, machines_path: Path | None, state: Path) -> tuple[dict, Path | None]:
    active = _active_ledger_items_by_id(ledger)
    if not active:
        raise Refusal("no bootstrap profile or active install ledger found in state; run 'brain setup bootstrap' first")

    skill_or_agent = [r for rid, r in active.items() if not rid.startswith("mcp-") and r.get("kind") in ("copy", "link")]
    skill_recs = [r for r in skill_or_agent if not r["id"].startswith("agent-")]
    copy_mode = any(r.get("kind") == "copy" for r in skill_recs) if skill_recs else all(r.get("kind") == "copy" for r in skill_or_agent)
    with_mcp = any(mid in active for mid in ("mcp-claude", "mcp-codex", "mcp-cursor", "mcp-opencode"))
    py_val, m_inferred, claude_mcp_target = _extract_mcp_from_active(active, state)
    eff_machines = str(machines_path) if machines_path is not None else m_inferred

    cdirs: dict[str, str | None] = {k: None for k in PROFILE_CLIENT_KEYS}
    for rid, rec in active.items():
        tgt = Path(rec["target"])
        if rid.startswith("agent-"):
            for suffix, key in (("-claude", "claude_dir"), ("-codex", "codex_dir"), ("-cursor", "cursor_dir")):
                if rid.endswith(suffix) and cdirs[key] is None:
                    cdirs[key] = str(_explicit_client_dir(tgt.parent.parent, key.replace("_", "-")))
        elif rid == "mcp-codex" and cdirs["codex_dir"] is None:
            cdirs["codex_dir"] = str(_explicit_client_dir(tgt.parent, "codex-dir"))
        elif rid == "mcp-cursor" and cdirs["cursor_dir"] is None:
            cdirs["cursor_dir"] = str(_explicit_client_dir(tgt.parent, "cursor-dir"))
        elif rid == "mcp-opencode" and cdirs["opencode_dir"] is None:
            cdirs["opencode_dir"] = str(_explicit_client_dir(tgt.parent, "opencode-dir"))
        elif rid == "mcp-claude" and cdirs["claude_dir"] is None:
            cand_claude = tgt.parent / ".claude"
            if os.path.lexists(cand_claude) and not is_link(cand_claude) and cand_claude.is_dir():
                cdirs["claude_dir"] = str(_explicit_client_dir(cand_claude, "claude-dir"))
        elif not rid.startswith("mcp-"):
            if rid.endswith("-codex") and cdirs["agents_dir"] is None:
                base_ag = tgt.parent.parent if tgt.parent.name == "skills" else tgt.parent
                cdirs["agents_dir"] = str(_explicit_client_dir(base_ag, "agents-dir"))
            else:
                for suffix, key in (("-claude", "claude_dir"), ("-cursor", "cursor_dir"), ("-opencode", "opencode_dir"), ("-pi", "pi_dir")):
                    if rid.endswith(suffix) and cdirs[key] is None:
                        cdirs[key] = str(_explicit_client_dir(tgt.parent.parent, key.replace("_", "-")))

    profile = {
        "schema_version": 1,
        "copy": bool(copy_mode),
        "with_mcp": bool(with_mcp),
        "python": py_val,
        "vault": str(vault_path),
        "machines": eff_machines,
        "client_dirs": cdirs,
        "installed_item_ids": list(active.keys()),
    }
    return profile, claude_mcp_target


def _validate_mcp_python(python_raw, *, explicit_python: bool) -> tuple[str, list[str]]:
    warnings: list[str] = []
    mcp_script = (PRODUCT / "core/scripts/mcp.py").resolve()
    if is_windows_store_python(python_raw):
        raise Refusal(
            f"Refusing to register MCP with Windows Store alias {python_raw!r}. "
            "WindowsApps\\python.exe is an app execution alias (not a real interpreter) and hangs Codex's "
            "10-second MCP startup timeout. Re-run with --python <path-to-real-python> (such as a .venv\\Scripts\\python.exe, "
            "python.org install, or uv-managed Python)."
        )
    ephemeral_uv = (
        is_ephemeral_uv_python(python_raw)
        if explicit_python
        else (is_ephemeral_uv_python(sys.executable) or is_ephemeral_uv_python(sys.prefix))
    )
    if ephemeral_uv:
        ephemeral_detail = repr(python_raw) if is_ephemeral_uv_python(python_raw) else f"{python_raw!r} (sys.prefix={sys.prefix!r})"
        raise Refusal(
            f"Refusing to register MCP with ephemeral uv environment Python {ephemeral_detail}. "
            "Ephemeral uv environments (builds-v0/.tmp*, uvx archive-v0/*, or uv run --with environments-v2/*) "
            "change or disappear across invocations, so --plan-hash cannot match and client MCP configs would break. "
            "Install persistently with `uv tool install uzime-brain`, or re-run with --python <path-to-persistent-python> "
            "(for example .venv\\Scripts\\python.exe on Windows or .venv/bin/python on macOS/Linux)."
        )
    if not _is_absolute_path_text(python_raw):
        raise Refusal(f"--python must be an absolute path to a Python executable, got {python_raw!r}")
    python_abs = _abs_preserving_venv(python_raw)
    if (PRODUCT / ".git").exists() and not mcp_script.is_file():
        warnings.append(f"MCP server script not found yet at {mcp_script}; install or merge it before launching the client")
    return python_abs, warnings


def _build_5client_items(
    *,
    claude_dir: Path | None,
    codex_dir: Path | None,
    agents_dir: Path | None,
    cursor_dir: Path | None,
    opencode_dir: Path | None,
    pi_dir: Path | None,
    use_copy: bool,
    explicit_link: bool,
    requested_copy: bool,
    with_mcp: bool,
    python_abs: str | None,
    vault_path: Path,
    machines_path: Path | None,
    claude_mcp_override: Path | str | None,
    state: Path,
    warnings: list[str],
):
    is_checkout = (PRODUCT / ".git").exists()
    skill_mode = "copy" if use_copy else "link"
    file_symlinks_ok = False if use_copy else supports_file_symlinks()
    agent_mode = "copy" if (use_copy or not file_symlinks_ok) else "link"
    if requested_copy:
        agent_mode_reason = "requested_copy"
    elif use_copy and not is_checkout and not explicit_link:
        agent_mode_reason = "wheel_install_default"
    elif use_copy:
        agent_mode_reason = "profile_copy"
    else:
        agent_mode_reason = "symlink_supported" if file_symlinks_ok else "windows_symlink_fallback"

    available_skills = sorted(p.name for p in SKILLS.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()) if SKILLS.is_dir() else []
    claude_agents, codex_agents = _discover_claude_agents(), _discover_codex_agents()
    mcp_script = (PRODUCT / "core/scripts/mcp.py").resolve()

    items, codex_block_text, codex_source_path = [], None, None
    mcp_report = (
        {
            "python": python_abs,
            "script": str(mcp_script),
            "vault": str(vault_path),
            "machines": str(machines_path) if machines_path is not None else None,
            "claude": None,
            "codex": None,
            "cursor": None,
            "opencode": None,
        }
        if with_mcp
        else None
    )

    def _add_skills(folder: Path, label: str):
        items.extend(_make_install_item(make_item_id(n, label), skill_mode, folder / n, SKILLS / n) for n in available_skills)

    if claude_dir is not None:
        _add_skills(claude_dir / "skills", "claude")
        items.extend(_make_install_item(make_item_id("agent", stem, "claude"), agent_mode, claude_dir / "agents" / f"{stem}.md", src) for stem, src in claude_agents)
        if with_mcp:
            if claude_mcp_override:
                raw_cmcp = Path(claude_mcp_override).expanduser().absolute()
                if install_mod._has_user_link_ancestor(raw_cmcp):
                    raise Refusal(f"--claude-mcp points to or through a symbolic link or junction; refusing to use {raw_cmcp}")
                target = raw_cmcp.resolve()
            else:
                target = claude_dir.parent / ".claude.json"
            entry = build_claude_mcp_entry(python_abs, mcp_script, vault_path, machines_path)
            items.append(_json_mcp_item("mcp-claude", target, {"mcpServers.uzime-brain.type": entry["type"], "mcpServers.uzime-brain.command": entry["command"], "mcpServers.uzime-brain.args": list(entry["args"])}))
            mcp_report["claude"] = {"target": str(target), "entry": {"mcpServers": {"uzime-brain": entry}}}

    if agents_dir is not None:
        _add_skills(agents_dir if agents_dir.name == "skills" else agents_dir / "skills", "codex")

    if codex_dir is not None:
        items.extend(_make_install_item(make_item_id("agent", stem, "codex"), agent_mode, codex_dir / "agents" / f"{stem}.toml", src) for stem, src in codex_agents)
        if with_mcp:
            codex_block_text = render_codex_mcp_block(python_abs, mcp_script, vault_path, machines_path)
            codex_source_path = install_mod.check_state_subpath(state, state / "sources" / "mcp-codex.toml")
            codex_target = codex_dir / "config.toml"
            items.append({"id": "mcp-codex", "kind": "block", "marker_style": "hash", "target": codex_target, "source": codex_source_path, "content": codex_block_text, "create_folder": True})
            mcp_report["codex"] = {"target": str(codex_target), "source": str(codex_source_path), "block": codex_block_text, "managed_block": install_mod.render_block("mcp-codex", codex_block_text, style="hash")}

    if cursor_dir is not None:
        _add_skills(cursor_dir / "skills", "cursor")
        items.extend(_make_install_item(make_item_id("agent", stem, "cursor"), agent_mode, cursor_dir / "agents" / f"{stem}.md", src) for stem, src in claude_agents)
        if with_mcp:
            target = cursor_dir / "mcp.json"
            entry = build_cursor_mcp_entry(python_abs, mcp_script, vault_path, machines_path)
            items.append(_json_mcp_item("mcp-cursor", target, {"mcpServers.uzime-brain.command": entry["command"], "mcpServers.uzime-brain.args": list(entry["args"])}))
            mcp_report["cursor"] = {"target": str(target), "entry": {"mcpServers": {"uzime-brain": entry}}}

    if opencode_dir is not None:
        _add_skills(opencode_dir / "skills", "opencode")
        jsonc_file = opencode_dir / "opencode.jsonc"
        if os.path.lexists(jsonc_file):
            warnings.append(
                f"OpenCode JSONC config found at {jsonc_file}; Brain writes standard JSON to {opencode_dir / 'opencode.json'} "
                "(verify opencode.jsonc does not override Brain's MCP server entry)"
            )
        if with_mcp:
            target = opencode_dir / "opencode.json"
            entry = build_opencode_mcp_entry(python_abs, mcp_script, vault_path, machines_path)
            if _uses_legacy_opencode_mcp(target):
                items.append(_json_mcp_item("mcp-opencode", target, {"mcp.uzime-brain": entry}))
                mcp_report["opencode"] = {"target": str(target), "entry": {"mcp": {"uzime-brain": entry}}}
            else:
                items.append(_json_mcp_item("mcp-opencode", target, {"mcp.servers.uzime-brain": entry}))
                mcp_report["opencode"] = {"target": str(target), "entry": {"mcp": {"servers": {"uzime-brain": entry}}}}

    if pi_dir is not None:
        _add_skills(pi_dir / "skills", "pi")

    modes = {"skills": skill_mode, "agents": agent_mode, "agent_mode_reason": agent_mode_reason}
    return items, modes, mcp_report, codex_block_text, codex_source_path


def _execute_5client_plan(*, items, state: Path, plan_hash: str, codex_block_text: str | None, codex_source_path: Path | None, keep_modified: bool = False):
    prev_source_bytes, source_existed, created_sources_dir = None, False, False

    def persist_sources(state_dir):
        nonlocal prev_source_bytes, source_existed, created_sources_dir
        sources_dir = install_mod.check_state_subpath(state_dir, state_dir / "sources")
        if codex_block_text is None or codex_source_path is None:
            return
        source_file = install_mod.check_state_subpath(state_dir, codex_source_path)
        if not os.path.lexists(sources_dir):
            sources_dir.mkdir(parents=True, exist_ok=True)
            created_sources_dir = True
        elif not sources_dir.is_dir():
            raise Refusal("state/sources exists and is not a directory")
        if source_file.is_file():
            source_existed, prev_source_bytes = True, source_file.read_bytes()
        atomic_write(source_file, codex_block_text.encode("utf-8"))

    try:
        with _bootstrap_create_depth(2):
            return install_mod.execute_plan(
                items,
                state,
                plan_hash,
                before_apply=persist_sources,
                keep_modified=keep_modified,
            )
    except (OSError, Refusal):
        if codex_source_path is not None:
            with suppress(OSError, Refusal):
                install_mod.check_state_subpath(state, codex_source_path)
                if source_existed and prev_source_bytes is not None:
                    atomic_write(codex_source_path, prev_source_bytes)
                elif not source_existed and codex_source_path.exists():
                    codex_source_path.unlink()
                    if created_sources_dir and not any(codex_source_path.parent.iterdir()):
                        codex_source_path.parent.rmdir()
        raise


def cmd_bootstrap(args):
    if args.apply and not args.plan_hash:
        raise ValueError("--apply requires --plan-hash from a preview run")
    explicit_link = bool(getattr(args, "link", False))
    if args.copy and explicit_link:
        raise ValueError("cannot combine --copy and --link")

    vault_path, machines_path = _resolve_setup_vault_and_machines(args.vault, args.machines, op_name="bootstrap")

    state = install_mod.check_state(Path(args.state).expanduser() if args.state else (vault_path / ".local/install"))
    install_mod.check_state_subpath(state, state / "backups")
    install_mod.check_state_subpath(state, state / "sources" / "mcp-codex.toml")
    install_mod.check_state_subpath(state, state / "profile.json")
    ledger = install_mod.load_ledger(state)
    machines_binding = _sync_v2_machines_binding(vault_path, machines_path, apply=False) if machines_path is not None else None

    warnings, python_abs = [], None
    if args.with_mcp:
        python_raw = args.python if args.python is not None else sys.executable
        python_abs, mcp_warns = _validate_mcp_python(python_raw, explicit_python=(args.python is not None))
        warnings.extend(mcp_warns)

    cursor_raw, opencode_raw, pi_raw = getattr(args, "cursor_dir", None), getattr(args, "opencode_dir", None), getattr(args, "pi_dir", None)
    if any(v is not None for v in (args.claude_dir, args.codex_dir, args.agents_dir, cursor_raw, opencode_raw, pi_raw)):
        claude_dir = _explicit_client_dir(args.claude_dir, "claude-dir")
        codex_dir = _explicit_client_dir(args.codex_dir, "codex-dir")
        agents_dir = _explicit_client_dir(args.agents_dir, "agents-dir")
        cursor_dir = _explicit_client_dir(cursor_raw, "cursor-dir")
        opencode_dir = _explicit_client_dir(opencode_raw, "opencode-dir")
        pi_dir = _explicit_client_dir(pi_raw, "pi-dir")
    else:
        home = _resolve_home(os.environ)
        cand_codex = Path(os.environ["CODEX_HOME"]).expanduser() if os.environ.get("CODEX_HOME") else home / ".codex"
        cand_agents = home / ".agents"
        claude_dir = _autodetect_client_dir(home / ".claude", stop_root=home)
        codex_dir = _autodetect_client_dir(cand_codex, stop_root=None if os.environ.get("CODEX_HOME") else home)
        agents_dir = _autodetect_client_dir(cand_agents, stop_root=home)
        cursor_dir = _autodetect_client_dir(home / ".cursor", stop_root=home)
        opencode_dir = _autodetect_client_dir(_default_opencode_dir(home, os.environ), stop_root=None if os.environ.get("XDG_CONFIG_HOME") else home)
        pi_dir = _autodetect_client_dir(home / ".pi" / "agent", stop_root=home)
        if codex_dir is not None and agents_dir is None:
            if not os.path.lexists(cand_agents) and _is_nonlink_within(home, home) and not _has_link_or_reparse_ancestor(home) and home.is_dir():
                agents_dir = home.resolve() / ".agents"
            else:
                warnings.append(f"Codex directory found at {codex_dir}, but {cand_agents} is a link or non-directory; pass --agents-dir to install shared Codex skills")

    is_checkout = (PRODUCT / ".git").exists()
    use_copy = bool(args.copy or (not is_checkout and not explicit_link))
    items, modes, mcp_report, codex_block_text, codex_source_path = _build_5client_items(
        claude_dir=claude_dir,
        codex_dir=codex_dir,
        agents_dir=agents_dir,
        cursor_dir=cursor_dir,
        opencode_dir=opencode_dir,
        pi_dir=pi_dir,
        use_copy=use_copy,
        explicit_link=explicit_link,
        requested_copy=bool(args.copy),
        with_mcp=bool(args.with_mcp),
        python_abs=python_abs,
        vault_path=vault_path,
        machines_path=machines_path,
        claude_mcp_override=args.claude_mcp,
        state=state,
        warnings=warnings,
    )

    with _bootstrap_create_depth(2):
        plan = install_mod.build_plan(items, ledger=ledger)
    targets_map = {
        "claude_dir": str(claude_dir) if claude_dir is not None else None,
        "codex_dir": str(codex_dir) if codex_dir is not None else None,
        "agents_dir": str(agents_dir) if agents_dir is not None else None,
        "cursor_dir": str(cursor_dir) if cursor_dir is not None else None,
        "opencode_dir": str(opencode_dir) if opencode_dir is not None else None,
        "pi_dir": str(pi_dir) if pi_dir is not None else None,
    }
    report = {
        "applied": bool(args.apply), "status": "preview", "state": str(state), "vault": str(vault_path),
        "machines": str(machines_path) if machines_path is not None else None, "plan_hash": plan["plan_hash"], "blocked": plan["blocked"],
        "modes": modes,
        "targets": targets_map,
        "summary": dict(sorted(Counter(step["action"] for step in plan["steps"]).items())),
        "steps": plan["steps"],
        "rollback": f"brain install rollback --state {state} (or python -B {PRODUCT / 'core/scripts/install.py'} rollback --state {state})",
    }
    if machines_binding is not None:
        report["machines_binding"] = machines_binding
    if mcp_report is not None:
        report["mcp"] = mcp_report
    if not items:
        warnings.append("no agent client directories detected; pass --claude-dir, --codex-dir, --agents-dir, --cursor-dir, --opencode-dir, or --pi-dir explicitly")
    if warnings:
        report["warnings"] = warnings

    if not args.apply:
        print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
        return 1 if plan["blocked"] else 0

    outcome = _execute_5client_plan(
        items=items,
        state=state,
        plan_hash=args.plan_hash,
        codex_block_text=codex_block_text,
        codex_source_path=codex_source_path,
    )
    save_profile(
        state,
        {
            "schema_version": 1,
            "copy": bool(use_copy),
            "with_mcp": bool(args.with_mcp),
            "python": python_abs,
            "vault": str(vault_path),
            "machines": str(machines_path) if machines_path is not None else None,
            "client_dirs": targets_map,
            "installed_item_ids": [it["id"] for it in items],
        },
    )
    if machines_path is not None and (synced := _sync_v2_machines_binding(vault_path, machines_path, apply=True)) is not None:
        report["machines_binding"] = synced
    report["status"] = outcome["status"]
    for key in ("run", "changed"):
        if key in outcome:
            report[key] = outcome[key]
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


def cmd_sync(args):
    if args.apply and not args.plan_hash:
        raise ValueError("--apply requires --plan-hash from a preview run")
    explicit_copy = bool(getattr(args, "copy", False))
    explicit_link = bool(getattr(args, "link", False))
    if explicit_copy and explicit_link:
        raise ValueError("cannot combine --copy and --link")
    keep_modified = bool(getattr(args, "keep_modified", False))

    pre_profile = None
    if args.state is not None and args.vault is None:
        pre_state = install_mod.check_state(Path(args.state).expanduser())
        install_mod.check_state_subpath(pre_state, pre_state / "backups")
        install_mod.check_state_subpath(pre_state, pre_state / "sources" / "mcp-codex.toml")
        pre_profile = load_profile(pre_state)

    eff_vault_arg = args.vault if args.vault is not None else (pre_profile["vault"] if pre_profile is not None else None)
    eff_machines_arg = args.machines if args.machines is not None else (pre_profile["machines"] if pre_profile is not None else None)
    vault_path, machines_path = _resolve_setup_vault_and_machines(eff_vault_arg, eff_machines_arg, op_name="sync")

    state = install_mod.check_state(Path(args.state).expanduser() if args.state else (vault_path / ".local/install"))
    install_mod.check_state_subpath(state, state / "backups")
    install_mod.check_state_subpath(state, state / "sources" / "mcp-codex.toml")
    install_mod.check_state_subpath(state, state / "profile.json")
    ledger = install_mod.load_ledger(state)

    profile = pre_profile if pre_profile is not None else load_profile(state)
    active_by_id = _active_ledger_items_by_id(ledger)
    claude_mcp_override = None
    if profile is not None:
        profile_source = "profile.json"
        if machines_path is None and profile.get("machines"):
            _, machines_path = _resolve_setup_vault_and_machines(str(vault_path), profile["machines"], op_name="sync")
        _, _, claude_mcp_override = _extract_mcp_from_active(active_by_id, state)
    else:
        profile_source = "inferred_from_ledger"
        profile, claude_mcp_override = infer_profile_from_ledger(
            ledger,
            vault_path=vault_path,
            machines_path=machines_path,
            state=state,
        )
        if machines_path is None and profile.get("machines"):
            _, machines_path = _resolve_setup_vault_and_machines(str(vault_path), profile["machines"], op_name="sync")

    machines_binding = _sync_v2_machines_binding(vault_path, machines_path, apply=False) if machines_path is not None else None

    use_copy = True if explicit_copy else (False if explicit_link else bool(profile["copy"]))
    with_mcp = bool(getattr(args, "with_mcp", False) or profile["with_mcp"])
    warnings: list[str] = []
    python_abs = None
    if with_mcp:
        if args.python is not None:
            python_raw, explicit_py = args.python, True
        elif profile.get("python") is not None:
            python_raw, explicit_py = profile["python"], True
        else:
            python_raw, explicit_py = sys.executable, False
        python_abs, mcp_warns = _validate_mcp_python(python_raw, explicit_python=explicit_py)
        warnings.extend(mcp_warns)

    cdirs = profile["client_dirs"]
    claude_dir = _explicit_client_dir(cdirs.get("claude_dir"), "claude-dir")
    codex_dir = _explicit_client_dir(cdirs.get("codex_dir"), "codex-dir")
    agents_dir = _explicit_client_dir(cdirs.get("agents_dir"), "agents-dir")
    cursor_dir = _explicit_client_dir(cdirs.get("cursor_dir"), "cursor-dir")
    opencode_dir = _explicit_client_dir(cdirs.get("opencode_dir"), "opencode-dir")
    pi_dir = _explicit_client_dir(cdirs.get("pi_dir"), "pi-dir")

    items, modes, mcp_report, codex_block_text, codex_source_path = _build_5client_items(
        claude_dir=claude_dir,
        codex_dir=codex_dir,
        agents_dir=agents_dir,
        cursor_dir=cursor_dir,
        opencode_dir=opencode_dir,
        pi_dir=pi_dir,
        use_copy=use_copy,
        explicit_link=explicit_link,
        requested_copy=explicit_copy,
        with_mcp=with_mcp,
        python_abs=python_abs,
        vault_path=vault_path,
        machines_path=machines_path,
        claude_mcp_override=claude_mcp_override,
        state=state,
        warnings=warnings,
    )

    active_current_ids = [it["id"] for it in items]
    current_id_set = set(active_current_ids)
    for old_id in profile["installed_item_ids"]:
        if old_id in current_id_set or old_id.startswith("mcp-"):
            continue
        rec = active_by_id.get(old_id)
        if rec is not None and rec.get("kind") in ("copy", "link"):
            items.append(
                {
                    "id": old_id,
                    "kind": "retired",
                    "target": Path(rec["target"]),
                    "source": None,
                    "create_folder": False,
                }
            )

    with _bootstrap_create_depth(2):
        plan = install_mod.build_plan(items, ledger=ledger, keep_modified=keep_modified)

    targets_map = {
        "claude_dir": str(claude_dir) if claude_dir is not None else None,
        "codex_dir": str(codex_dir) if codex_dir is not None else None,
        "agents_dir": str(agents_dir) if agents_dir is not None else None,
        "cursor_dir": str(cursor_dir) if cursor_dir is not None else None,
        "opencode_dir": str(opencode_dir) if opencode_dir is not None else None,
        "pi_dir": str(pi_dir) if pi_dir is not None else None,
    }
    report = {
        "applied": bool(args.apply),
        "status": "preview",
        "profile_source": profile_source,
        "keep_modified": keep_modified,
        "state": str(state),
        "vault": str(vault_path),
        "machines": str(machines_path) if machines_path is not None else None,
        "plan_hash": plan["plan_hash"],
        "blocked": plan["blocked"],
        "modes": modes,
        "targets": targets_map,
        "summary": dict(sorted(Counter(step["action"] for step in plan["steps"]).items())),
        "steps": plan["steps"],
        "rollback": f"brain install rollback --state {state} (or python -B {PRODUCT / 'core/scripts/install.py'} rollback --state {state})",
    }
    if machines_binding is not None:
        report["machines_binding"] = machines_binding
    if mcp_report is not None:
        report["mcp"] = mcp_report
    if warnings:
        report["warnings"] = warnings

    if not args.apply:
        print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
        return 1 if plan["blocked"] else 0

    outcome = _execute_5client_plan(
        items=items,
        state=state,
        plan_hash=args.plan_hash,
        codex_block_text=codex_block_text,
        codex_source_path=codex_source_path,
        keep_modified=keep_modified,
    )
    kept_retired_ids = [
        step["id"]
        for step in plan["steps"]
        if step["kind"] == "retired" and step["action"] == "keep_modified"
    ]
    save_profile(
        state,
        {
            "schema_version": 1,
            "copy": bool(use_copy),
            "with_mcp": bool(with_mcp),
            "python": python_abs,
            "vault": str(vault_path),
            "machines": str(machines_path) if machines_path is not None else None,
            "client_dirs": targets_map,
            "installed_item_ids": [*active_current_ids, *kept_retired_ids],
        },
    )
    if machines_path is not None and (synced := _sync_v2_machines_binding(vault_path, machines_path, apply=True)) is not None:
        report["machines_binding"] = synced
    report["status"] = outcome["status"]
    for key in ("run", "changed"):
        if key in outcome:
            report[key] = outcome[key]
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


def run_quiet(command, env):
    try:
        res = subprocess.run(command, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return res.stdout.strip() if res.returncode == 0 else None


def system_language():
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import locale
        name = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    except (AttributeError, OSError):
        return None
    return {"value": name.split("_")[0], "source": "Windows display language"} if name else None


def detect_languages(env, fallback=system_language):
    for key in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        value = env.get(key, "")
        if match := re.match(r"([a-z]{2,3})(?:[_.@-]|$)", value.split(":")[0]):
            return {"value": match.group(1), "source": f"{key}={value}"}
    return fallback()


def system_time_zone():
    if sys.platform != "win32":
        return None
    _sync_sibling_alias("_tz_win")
    from core.scripts._tz_win import detect_windows_time_zone
    zone = detect_windows_time_zone()
    return {"value": zone, "source": "Windows registry (TimeZoneKeyName)"} if zone and TIME_ZONE.fullmatch(zone) else None


def detect_time_zone(env, localtime="/etc/localtime", timezone_file="/etc/timezone", fallback=None):
    candidates = [(env["TZ"].lstrip(":"), "TZ")] if env.get("TZ") else []
    with suppress(OSError):
        link = os.path.realpath(localtime).replace("\\", "/")
        if "zoneinfo/" in link:
            candidates.append((link.split("zoneinfo/", 1)[1].removeprefix("posix/"), localtime))
    with suppress(OSError, UnicodeDecodeError):
        candidates.append((Path(timezone_file).read_text(encoding="utf-8").strip(), timezone_file))
    for name, source in candidates:
        if TIME_ZONE.fullmatch(name):
            return {"value": name, "source": source}
    if fallback is not None:
        result = fallback()
        if isinstance(result, str) and TIME_ZONE.fullmatch(result):
            return {"value": result, "source": "Windows registry (TimeZoneKeyName)"}
        return result if (isinstance(result, dict) and isinstance(result.get("value"), str) and TIME_ZONE.fullmatch(result["value"])) else None
    return system_time_zone() if (localtime == "/etc/localtime" and timezone_file == "/etc/timezone") else None


def count_repositories(folder):
    try:
        return sum(1 for child in list(folder.iterdir())[:300] if child.is_dir() and (child / ".git").exists())
    except OSError:
        return 0


def project_root_candidates(home, checkout):
    found = []
    is_checkout = (checkout / ".git").exists()
    folders = [home / name for name in PROJECT_FOLDERS] + ([checkout.parent] if is_checkout and checkout.parent != home else [])
    for folder in folders:
        count = count_repositories(folder) - (1 if folder == checkout.parent and is_checkout else 0)
        if count > 0 and not any(os.path.samefile(item["path"], folder) for item in found):
            found.append({"path": str(folder), "repositories": count})
    return sorted(found, key=lambda item: -item["repositories"])[:5]


def exists_flags(stop_root=None, **paths):
    return {name: {"path": str(path), "exists": _is_nonlink_within(path, stop_root) and path.exists()} for name, path in paths.items()}


def agent_facts(home, env):
    claude, cursor, pi = home / ".claude", home / ".cursor", home / ".pi" / "agent"
    codex_stop = None if env.get("CODEX_HOME") else home
    codex = Path(env["CODEX_HOME"]).expanduser() if env.get("CODEX_HOME") else home / ".codex"
    override = codex / "AGENTS.override.md"
    opencode_stop = None if env.get("XDG_CONFIG_HOME") else home
    opencode = _default_opencode_dir(home, env)
    return {
        "claude": exists_flags(stop_root=home, home=claude, skills_folder=claude / "skills", agents_folder=claude / "agents", instruction_file=claude / "CLAUDE.md", settings_file=claude / "settings.json", mcp_file=claude.parent / ".claude.json"),
        "codex": {
            **exists_flags(stop_root=codex_stop, home=codex, agents_folder=codex / "agents", instruction_file=codex / "AGENTS.md", config_file=codex / "config.toml"),
            **exists_flags(stop_root=home, skills_folder=home / ".agents" / "skills"),
            "override_file": {"path": str(override), "exists": _is_nonlink_within(override, codex_stop) and override.is_file() and override.stat().st_size > 0},
        },
        "cursor": exists_flags(stop_root=home, home=cursor, skills_folder=cursor / "skills", agents_folder=cursor / "agents", mcp_file=cursor / "mcp.json"),
        "opencode": exists_flags(
            stop_root=opencode_stop,
            home=opencode,
            skills_folder=opencode / "skills",
            mcp_file=opencode / "opencode.json",
            mcp_jsonc_file=opencode / "opencode.jsonc",
        ),
        "pi": exists_flags(stop_root=home, home=pi, skills_folder=pi / "skills"),
    }


def _detect_configured_vault(home, env, checkout):
    cfg_env = (env.get("UZIME_BRAIN_CONFIG") or "").strip() or None
    vlt_env = (env.get("UZIME_BRAIN_VAULT") or "").strip() or None
    if "UZIME_BRAIN_MACHINES" in env:
        raw_m = env["UZIME_BRAIN_MACHINES"]
        m_arg = False if not raw_m.strip() else Path(raw_m)
    else:
        cand_m = home / ".config" / "uzime-brain" / "machines.toml"
        m_arg = cand_m if (os.path.lexists(cand_m) and _is_nonlink_within(cand_m, home) and cand_m.is_file()) else False
    saved_env = {k: os.environ.get(k) for k in ("UZIME_BRAIN_CONFIG", "UZIME_BRAIN_VAULT", "UZIME_BRAIN_MACHINES")}
    try:
        for k in saved_env:
            if k in env:
                os.environ[k] = env[k]
            else:
                os.environ.pop(k, None)
        ctx = resolve_runtime_context(vault=vlt_env, config=cfg_env, machines=m_arg, product_root=checkout)
    except Exception:
        return None
    finally:
        for k, prev in saved_env.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
    ctx_vault = ctx.get("vault_root")
    ctx_cfg_path = ctx.get("config_path")
    ctx_machines = ctx.get("machines_path")
    ctx_cfg = ctx.get("config")
    if ctx_vault is None:
        return None
    prod_vault = (checkout / "vault").resolve()
    is_checkout = (checkout / ".git").exists()
    if not is_checkout and ctx_vault == prod_vault and vlt_env is None and cfg_env is None:
        return None
    if ctx_cfg_path is None and ctx_vault == prod_vault and vlt_env is None and cfg_env is None:
        return None
    if install_mod._has_user_link_ancestor(Path(ctx_vault)):
        return None
    return {
        "vault_root": str(ctx_vault),
        "config_path": str(ctx_cfg_path) if ctx_cfg_path is not None else None,
        "machines_path": str(ctx_machines) if ctx_machines is not None else None,
        "schema_version": ctx_cfg.get("schema_version") if isinstance(ctx_cfg, dict) else None,
    }


def detect(home, env, checkout):
    is_checkout = (checkout / ".git").exists()
    name = run_quiet(["git", "config", "--global", "user.name"], env)
    languages, time_zone, roots = detect_languages(env), detect_time_zone(env), project_root_candidates(home, checkout)
    configured_vault = _detect_configured_vault(home, env, checkout)
    try:
        import markdown_it  # noqa: F401
        import yaml  # noqa: F401
        requirements = True
    except ImportError:
        requirements = False
    if configured_vault is not None:
        cv_root = Path(configured_vault["vault_root"])
        existing_files = exists_flags(
            stop_root=cv_root,
            vault_toml=cv_root / "vault.toml",
            brain_toml=cv_root / "brain.toml",
            identity=cv_root / "Me.local.md",
        )
    elif is_checkout:
        existing_files = exists_flags(
            stop_root=checkout,
            vault_toml=checkout / "vault/vault.toml",
            brain_toml=checkout / "vault/brain.toml",
            identity=checkout / "vault/Me.local.md",
        )
    else:
        existing_files = {
            "vault_toml": {"path": None, "exists": False},
            "brain_toml": {"path": None, "exists": False},
            "identity": {"path": None, "exists": False},
        }
    agents = agent_facts(home, env)
    report = {
        "checks": {
            "python": sys.version.split()[0],
            "python_executable": sys.executable,
            "python_ok": sys.version_info >= (3, 12),
            "windows_store_alias": is_windows_store_python(sys.executable),
            "ephemeral_uv_python": is_ephemeral_uv_python(sys.executable) or is_ephemeral_uv_python(sys.prefix),
            "git": run_quiet(["git", "--version"], env),
            "requirements_importable": requirements,
        },
        "identity": {"name": {"value": name, "source": "git config --global user.name"} if name else None},
        "languages": {"reading": languages, "reply": languages},
        "time_zone": time_zone,
        "project_root_candidates": roots,
        "agents": agents,
        "configured_vault": configured_vault,
        "existing_files": existing_files,
    }
    if agents["opencode"]["mcp_jsonc_file"]["exists"]:
        report["warnings"] = [
            f"OpenCode JSONC config found at {agents['opencode']['mcp_jsonc_file']['path']}; "
            "Brain writes standard JSON to opencode.json (verify opencode.jsonc does not override Brain's MCP server entry)"
        ]
    report["missing"] = [f for f, v in (("name", report["identity"]["name"]), ("languages", languages), ("time_zone", time_zone), ("project_root", roots)) if not v]
    return report


def cmd_detect(args):
    env = dict(os.environ)
    print(json.dumps(detect(_resolve_home(env), env, PRODUCT), indent=2, ensure_ascii=False, sort_keys=True))
    return 0


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Write the files Setup needs, after you have approved the draft")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("detect", help="print what can be proposed from this machine (read-only; no file is written or opened beyond Git settings)")

    init = commands.add_parser("init", help="write vault config and vault/Me.local.md; dry run unless --apply")
    init.add_argument("--vault", type=Path, required=True)
    init.add_argument("--format", choices=("v1", "v2"), default="v1", help="v1 writes vault.toml (default); v2 writes portable brain.toml, optional machines.toml, and Projects.base")
    init.add_argument("--vault-name", help="display name for [vault].name when --format v2")
    init.add_argument("--vault-id", help="stable slug for [vault].id when --format v2")
    init.add_argument("--machines", type=Path, help="optional local machines.toml path when --format v2")
    init.add_argument("--name", required=True)
    init.add_argument("--reading-language", required=True)
    init.add_argument("--reply-language", required=True)
    init.add_argument("--time-zone", required=True)
    init.add_argument("--project-root", default=None, help="required for v1; optional [workspace].project_root for v2 machines.toml")
    init.add_argument("--preference", action="append", default=[], help="a working preference; repeatable")
    init.add_argument("--apply", action="store_true")

    scaffold = commands.add_parser("scaffold", help="add the Vault Map, Log, Projects list, inbox, areas and templates that are missing; dry run unless --apply")
    scaffold.add_argument("--vault", type=Path, default=None, help="vault directory (defaults to configured vault or <checkout>/vault)")
    scaffold.add_argument("--machines", type=Path, default=None, help="optional local machines.toml path for zero-flag vault discovery")
    scaffold.add_argument("--format", choices=("v1", "v2"), default=None, help="override layout format; defaults to v2 when brain.toml exists, else v1")
    scaffold.add_argument("--example", action="store_true", help="also add a fictional example project under example/")
    scaffold.add_argument("--apply", action="store_true")

    attribution = commands.add_parser("attribution", help="write an install spec that hides Claude Code commit and PR attribution")
    attribution.add_argument("--target", action="append", default=[], help="label=absolute path of settings.json; repeatable")
    attribution.add_argument("--output", required=True)

    skills = commands.add_parser("skills", help="write an install spec that links or copies Brain skills into an agent's skill folder")
    skills.add_argument("--skill", action="append", default=[], help="skill name; default is all")
    skills.add_argument("--folder", action="append", default=[], help="label=absolute path of the agent's skills folder; repeatable")
    skills.add_argument("--mode", choices=("link", "copy"), default=None, help="link (checkout default) or managed copy (wheel default)")
    skills.add_argument("--output", required=True)

    agents = commands.add_parser("agents", help="write an install spec that links or copies Brain's agent definitions into an agents folder")
    agents.add_argument("--client", choices=("claude", "codex", "cursor"), default="claude", help="target client (default claude)")
    agents.add_argument("--mode", choices=("link", "copy"), default=None, help="link (checkout default) or managed copy (wheel default)")
    agents.add_argument("--folder", action="append", default=[], help="label=absolute path of the agents folder, such as claude=~/.claude/agents")
    agents.add_argument("--output", required=True)

    bootstrap = commands.add_parser("bootstrap", help="preview or apply skills, agent definitions, and optional MCP registration across Claude Code, Codex, Cursor, OpenCode, and Pi")
    for flag, desc in (
        ("--vault", "vault directory (defaults to <checkout>/vault)"),
        ("--machines", "optional local machines.toml path passed to MCP and updated for v2 vaults"),
        ("--claude-dir", "Claude Code config directory (e.g. ~/.claude)"),
        ("--codex-dir", "Codex config directory (e.g. ~/.codex)"),
        ("--agents-dir", "shared agents directory for Codex skills (e.g. ~/.agents)"),
        ("--cursor-dir", "Cursor config directory (e.g. ~/.cursor)"),
        ("--opencode-dir", "OpenCode config directory (e.g. ~/.config/opencode)"),
        ("--pi-dir", "Pi agent directory (e.g. ~/.pi/agent)"),
        ("--claude-mcp", "override JSON file path for Claude Code MCP registration"),
        ("--state", "install ledger/backup directory (defaults to <vault>/.local/install)"),
    ):
        bootstrap.add_argument(flag, type=Path, default=None, help=desc)
    bootstrap.add_argument("--with-mcp", action="store_true", help="register the read-only MCP server with resolved absolute paths")
    bootstrap.add_argument("--copy", action="store_true", help="use managed copy mode instead of symlinks/junctions for skills and agents")
    bootstrap.add_argument("--link", action="store_true", help="use symlink/junction mode for skills (and agents where supported) even when installed from a wheel")
    bootstrap.add_argument("--python", default=None, help="override absolute Python executable path for MCP registration")
    bootstrap.add_argument("--apply", action="store_true", help="apply the previewed bootstrap plan (requires --plan-hash)")
    bootstrap.add_argument("--plan-hash", default=None, help="SHA-256 plan_hash returned by a bootstrap preview")

    sync = commands.add_parser("sync", help="preview or apply stateful 5-client updates from <state>/profile.json (or active ledger)")
    sync.add_argument("--vault", type=Path, default=None, help="vault directory (defaults to saved profile or configured vault)")
    sync.add_argument("--machines", type=Path, default=None, help="optional local machines.toml path")
    sync.add_argument("--state", type=Path, default=None, help="install ledger/profile directory (defaults to <vault>/.local/install)")
    sync.add_argument("--with-mcp", action="store_true", help="enable MCP registration if not already enabled in profile")
    sync.add_argument("--copy", action="store_true", help="override mode to managed copy (allows link -> copy transition)")
    sync.add_argument("--link", action="store_true", help="override mode to symlink/junction (allows copy -> link transition)")
    sync.add_argument("--keep-modified", action="store_true", help="skip hand-edited Brain-installed items instead of blocking sync")
    sync.add_argument("--python", default=None, help="override absolute Python executable path for MCP registration")
    sync.add_argument("--apply", action="store_true", help="apply the previewed sync plan (requires --plan-hash)")
    sync.add_argument("--plan-hash", default=None, help="SHA-256 plan_hash returned by a sync preview")

    args = parser.parse_args(argv)
    try:
        return {
            "detect": cmd_detect,
            "agents": cmd_agents,
            "bootstrap": cmd_bootstrap,
            "sync": cmd_sync,
            "init": cmd_init,
            "scaffold": cmd_scaffold,
            "attribution": cmd_attribution,
            "skills": cmd_skills,
        }[args.command](args)
    except Refusal as error:
        return emit_refusal(error)
    except (OSError, ValueError, UnicodeDecodeError) as error:
        print(f"Cannot run setup command: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
