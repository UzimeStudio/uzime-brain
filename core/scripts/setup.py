import argparse
import inspect
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from collections import Counter
from contextlib import suppress
from pathlib import Path, PureWindowsPath

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import install as install_mod
from _common import (
    ID_RE,
    LABEL_RE as LABEL,
    PRODUCT,
    Refusal,
    atomic_write,
    emit_refusal,
    format_install_spec,
    make_item_id,
    parse_targets,
    write_new_file,
)
from config import load_config

TEMPLATES = PRODUCT / "core/templates"
SKILLS = PRODUCT / "core/skills"
AGENTS = PRODUCT / "core/agents"
SCAFFOLD = TEMPLATES / "vault"
EXAMPLE_NOTES = PRODUCT / "measurement/vault/projects/shelf"
EXAMPLE_INTRO = TEMPLATES / "example-vault"
SCAFFOLD_FOLDERS = ("inbox", "areas")
SCAFFOLD_FOLDERS_V2 = ("inbox", "areas", "wisdom")
PROCESS_SKILLS = (
    "new-feature",
    "feature-analyze",
    "feature-plan",
    "feature-build",
    "feature-review",
    "feature-verify",
    "change-request",
    "fix-bug",
)
LANGUAGE = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,34}")
TIME_ZONE = re.compile(r"UTC|[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){1,2}")
WINDOWS_STORE_PYTHON_RE = re.compile(
    r"(?:^|\\)windowsapps\\(?:[^\\]+\\)?python(?:\d+(?:\.\d+)*)?[tw]?\.exe$",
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


def single_line(name, value, limit=200):
    if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value or len(value) > limit:
        raise ValueError(f"{name} must be one non-empty line of at most {limit} characters")
    return value.strip()


def is_windows_store_python(path):
    """Return True if path points to a Windows Store App Execution Alias (WindowsApps\\python*.exe)."""
    if path is None:
        return False
    raw = str(path).strip()
    if not raw:
        return False
    candidates = [raw]
    with suppress(OSError, RuntimeError, ValueError):
        candidates.append(str(Path(raw).expanduser().resolve()))
    with suppress(OSError, ValueError):
        candidates.append(os.path.realpath(os.path.expanduser(raw)))
    for candidate in candidates:
        normalized = candidate.replace("/", "\\").strip()
        if WINDOWS_STORE_PYTHON_RE.search(normalized):
            return True
    return False


def _toml_basic_string(value):
    """Format a valid TOML 1.0.0 basic string preserving non-BMP Unicode scalars and escaping DEL (0x7F)."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("TOML string must contain valid Unicode scalar values") from error
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def toml_literal_string(value):
    """Format a single-line path/value as a TOML single-quoted literal string (safe for Windows backslashes)."""
    if not isinstance(value, str) or any((ord(ch) < 0x20 and ch != "\t") or ord(ch) == 0x7F for ch in value):
        raise ValueError("TOML literal string cannot contain control characters, DEL (0x7F), or newlines")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("TOML literal string must contain valid Unicode scalar values") from error
    if "'" not in value:
        return f"'{value}'"
    if "'''" not in value:
        return f"'''{value}'''"
    raise ValueError(f"path cannot be formatted safely as a TOML literal string: {value!r}")


def _is_absolute_path_text(raw):
    expanded = os.path.expanduser(raw)
    return Path(expanded).is_absolute() or PureWindowsPath(expanded).is_absolute()


def _abs_preserving_venv(raw):
    expanded = os.path.expanduser(raw)
    if os.name != "nt" and PureWindowsPath(expanded).drive:
        return str(PureWindowsPath(expanded))
    return os.path.abspath(expanded)


def build_mcp_args(mcp_script, vault_path, machines_path=None):
    args = ["-B", str(mcp_script), "--vault", str(vault_path)]
    if machines_path is not None:
        args.extend(["--machines", str(machines_path)])
    return args


def build_claude_mcp_entry(python_path, mcp_script, vault_path, machines_path=None):
    return {
        "type": "stdio",
        "command": str(python_path),
        "args": build_mcp_args(mcp_script, vault_path, machines_path),
    }


def render_codex_mcp_block(python_path, mcp_script, vault_path, machines_path=None):
    """Render a TOML [mcp_servers.uzime-brain] block using single-quoted literal strings for Windows paths."""
    args = build_mcp_args(mcp_script, vault_path, machines_path)
    formatted_args = ", ".join(toml_literal_string(item) for item in args)
    block = (
        "[mcp_servers.uzime-brain]\n"
        f"command = {toml_literal_string(str(python_path))}\n"
        f"args = [{formatted_args}]\n"
    )
    parsed = tomllib.loads(block)
    server = parsed.get("mcp_servers", {}).get("uzime-brain", {})
    if server.get("command") != str(python_path) or server.get("args") != args:
        raise ValueError("rendered Codex MCP TOML block failed round-trip verification")
    return block


def supports_file_symlinks():
    """Probe whether single-file symbolic links can be created without elevating (writes only to OS temp)."""
    try:
        with tempfile.TemporaryDirectory(prefix="uzime-symprobe-") as scratch:
            root = Path(scratch)
            src = root / "src.txt"
            dst = root / "dst.txt"
            src.write_bytes(b"ok")
            dst.symlink_to(src)
            return True
    except (OSError, NotImplementedError):
        return False


def slugify_vault_id(name):
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:64].strip("-")
    if slug and ID_RE.fullmatch(slug):
        return slug
    return "brain"


def render_config(args):
    template = (TEMPLATES / "vault.toml").read_text(encoding="utf-8")
    values = {
        "project_root": args.project_root,
        "reading_language": args.reading_language,
        "reply_language": args.reply_language,
        "time_zone": args.time_zone,
    }
    for key, value in values.items():
        pattern = re.compile(rf"^({key} = ).*$", re.MULTILINE)
        if len(pattern.findall(template)) != 1:
            raise ValueError(f"template vault.toml no longer has exactly one {key} line")
        template = pattern.sub(lambda match: match.group(1) + _toml_basic_string(value), template, count=1)
    return template


def render_brain_config(vault_name, vault_id, reading_language, reply_language, time_zone):
    lines = [
        "schema_version = 2",
        "",
        "[vault]",
        f"name = {_toml_basic_string(vault_name)}",
        f"id = {_toml_basic_string(vault_id)}",
        "",
        "[preferences]",
        f"reading_language = {_toml_basic_string(reading_language)}",
        f"reply_language = {_toml_basic_string(reply_language)}",
        f"time_zone = {_toml_basic_string(time_zone)}",
        "",
        "[repos]",
        "",
    ]
    return "\n".join(lines)


def render_machines_config(project_root=None):
    lines = ["schema_version = 1", ""]
    if project_root:
        lines.extend(["[workspace]", f"project_root = {_toml_basic_string(project_root)}", ""])
    lines.extend(["[repos]", ""])
    return "\n".join(lines)


def _validate_v2_config_text(brain_text, machines_text, expected_name, expected_tz):
    parsed = tomllib.loads(brain_text)
    if parsed.get("schema_version") != 2:
        raise ValueError("brain.toml schema_version must be integer 2")
    if parsed.get("vault", {}).get("name") != expected_name:
        raise ValueError("the rendered brain.toml vault name does not round-trip")
    if parsed.get("preferences", {}).get("time_zone") != expected_tz:
        raise ValueError("the rendered brain.toml time zone does not round-trip")
    repos = parsed.get("repos")
    if not isinstance(repos, dict):
        raise ValueError("brain.toml must contain a [repos] table")
    for repo_id, entry in repos.items():
        if isinstance(entry, dict) and entry.get("path"):
            raise ValueError(f"brain.toml repo {repo_id!r} must not store a local path; put paths in machines.toml")
    if machines_text is not None:
        m_parsed = tomllib.loads(machines_text)
        if m_parsed.get("schema_version") != 1 or not isinstance(m_parsed.get("repos"), dict):
            raise ValueError("rendered machines.toml is invalid")
    if "machines_path" in inspect.signature(load_config).parameters:
        with tempfile.TemporaryDirectory() as scratch:
            brain_probe = Path(scratch) / "brain.toml"
            brain_probe.write_text(brain_text, encoding="utf-8", newline="\n")
            machines_probe = None
            if machines_text is not None:
                machines_probe = Path(scratch) / "machines.toml"
                machines_probe.write_text(machines_text, encoding="utf-8", newline="\n")
            load_config(brain_probe, machines_path=machines_probe)


def render_identity(args):
    template = (TEMPLATES / "Me.local.md").read_text(encoding="utf-8")
    values = {
        "Name": f" {args.name}",
        "Reading language": f" {args.reading_language}",
        "Reply language": f" {args.reply_language}",
        "Time zone": f" {args.time_zone}",
        "Working preferences": "".join(f"\n  - {line}" for line in args.preference),
    }
    for label, value in values.items():
        pattern = re.compile(rf"^- {re.escape(label)}:$", re.MULTILINE)
        if len(pattern.findall(template)) != 1:
            raise ValueError(f"template Me.local.md no longer has exactly one '{label}' line")
        template = pattern.sub(lambda match: f"- {label}:{value}", template, count=1)
    return template


def cmd_init(args):
    vault = Path(args.vault).absolute()
    if not vault.is_dir():
        raise ValueError("vault folder does not exist")
    config_format = getattr(args, "format", "v1") or "v1"
    if config_format not in ("v1", "v2"):
        raise ValueError("format must be 'v1' or 'v2'")
    args.name = single_line("name", args.name)
    for field in ("reading_language", "reply_language"):
        if not LANGUAGE.fullmatch(getattr(args, field) or ""):
            raise ValueError(f"{field.replace('_', '-')} must be a language identifier such as en or tr")
    args.time_zone = single_line("time-zone", args.time_zone, 64)
    if not TIME_ZONE.fullmatch(args.time_zone):
        raise ValueError("time-zone must be UTC or an IANA zone such as Europe/Istanbul")
    args.preference = [single_line("preference", line) for line in args.preference]

    if config_format == "v1":
        args.project_root = single_line("project-root", args.project_root)
        files = {"vault.toml": render_config(args), "Me.local.md": render_identity(args)}
        existing = [name for name in files if (vault / name).exists() or (vault / name).is_symlink()]
        if existing:
            raise ValueError("already exists, never overwritten: " + ", ".join(existing) + "; edit the existing file by hand")
        with tempfile.TemporaryDirectory() as scratch:
            probe = Path(scratch) / "vault.toml"
            probe.write_text(files["vault.toml"], encoding="utf-8", newline="\n")
            load_config(probe)
            parsed = tomllib.loads(files["vault.toml"])
            if parsed["workspace"]["project_root"] != args.project_root or parsed["preferences"]["time_zone"] != args.time_zone:
                raise ValueError("the rendered configuration does not round-trip")
        report = {
            "vault": str(vault),
            "applied": args.apply,
            "files": {name: str(vault / name) for name in files},
            "translation": TRANSLATION,
        }
        if not args.apply:
            report["draft"] = files
        else:
            written = []
            try:
                for name, text in files.items():
                    (vault / name).write_text(text, encoding="utf-8", newline="\n")
                    written.append(vault / name)
                load_config(vault / "vault.toml")
            except (OSError, ValueError):
                for path in written:
                    path.unlink(missing_ok=True)
                raise
        print(json.dumps(report, indent=2))
        return 0

    project_root = single_line("project-root", args.project_root) if args.project_root is not None else None
    raw_vault_name = getattr(args, "vault_name", None) or vault.name or "brain"
    vault_name = single_line("vault-name", raw_vault_name, 100)
    raw_vault_id = getattr(args, "vault_id", None)
    if raw_vault_id is not None:
        vault_id = single_line("vault-id", raw_vault_id, 64)
        if not ID_RE.fullmatch(vault_id):
            raise ValueError("vault-id must be lowercase letters, digits and hyphens")
    else:
        vault_id = slugify_vault_id(vault_name)
    brain_text = render_brain_config(vault_name, vault_id, args.reading_language, args.reply_language, args.time_zone)
    identity_text = render_identity(args)
    files = {"brain.toml": brain_text, "Me.local.md": identity_text}
    base_template = SCAFFOLD / "Projects.base"
    if base_template.is_file():
        files["Projects.base"] = base_template.read_text(encoding="utf-8").replace("\r\n", "\n")

    machines_arg = getattr(args, "machines", None)
    machines_path = Path(machines_arg).expanduser().absolute() if machines_arg else None
    machines_text = render_machines_config(project_root) if machines_path is not None else None

    existing = [name for name in files if os.path.lexists(vault / name)]
    if machines_path is not None and os.path.lexists(machines_path):
        existing.append(str(machines_path))
    if existing:
        raise ValueError("already exists, never overwritten: " + ", ".join(existing) + "; edit the existing file by hand")

    _validate_v2_config_text(brain_text, machines_text, vault_name, args.time_zone)

    file_map = {name: str(vault / name) for name in files}
    draft_map = dict(files)
    if machines_path is not None:
        file_map["machines.toml"] = str(machines_path)
        draft_map["machines.toml"] = machines_text

    report = {
        "vault": str(vault),
        "format": "v2",
        "applied": args.apply,
        "files": file_map,
        "translation": TRANSLATION,
    }
    if not args.apply:
        report["draft"] = draft_map
    else:
        written = []
        created_dirs = []
        try:
            for name, text in files.items():
                dest = vault / name
                with open(dest, "x", encoding="utf-8", newline="\n") as stream:
                    stream.write(text)
                written.append(dest)
            if machines_path is not None:
                missing_dirs = []
                cur = machines_path.parent
                while not os.path.lexists(cur):
                    missing_dirs.append(cur)
                    if cur.parent == cur:
                        break
                    cur = cur.parent
                for folder in reversed(missing_dirs):
                    folder.mkdir()
                    created_dirs.append(folder)
                with open(machines_path, "x", encoding="utf-8", newline="\n") as stream:
                    stream.write(machines_text)
                written.append(machines_path)
            if "machines_path" in inspect.signature(load_config).parameters:
                load_config(vault / "brain.toml", machines_path=machines_path)
        except (OSError, ValueError):
            for path in reversed(written):
                path.unlink(missing_ok=True)
            for folder in reversed(created_dirs):
                with suppress(OSError):
                    folder.rmdir()
            raise
    print(json.dumps(report, indent=2))
    return 0


def scaffold_files(example, *, include_base=False):
    files = {path.relative_to(SCAFFOLD).as_posix(): path for path in sorted(SCAFFOLD.rglob("*.md"))}
    if include_base:
        base_file = SCAFFOLD / "Projects.base"
        if base_file.is_file():
            files["Projects.base"] = base_file
    if example:
        files.update({"example/" + path.relative_to(EXAMPLE_INTRO).as_posix(): path for path in sorted(EXAMPLE_INTRO.rglob("*.md"))})
        files.update({"example/shelf/" + path.relative_to(EXAMPLE_NOTES).as_posix(): path for path in sorted(EXAMPLE_NOTES.rglob("*.md"))})
    return files


def cmd_scaffold(args):
    vault = Path(args.vault).absolute()
    has_v1 = (vault / "vault.toml").is_file()
    has_v2 = (vault / "brain.toml").is_file()
    if not (has_v1 or has_v2):
        raise ValueError("vault/vault.toml or vault/brain.toml does not exist; run init first")
    fmt = getattr(args, "format", None)
    is_v2 = (fmt == "v2") or (fmt is None and has_v2)
    files = scaffold_files(args.example, include_base=is_v2)
    folder_names = SCAFFOLD_FOLDERS_V2 if is_v2 else SCAFFOLD_FOLDERS
    folders = [name for name in folder_names if not os.path.lexists(vault / name)]
    create = [name for name in files if not os.path.lexists(vault / name)]
    report = {
        "vault": str(vault),
        "applied": args.apply,
        "create": [name + "/" for name in folders] + create,
        "kept": [name for name in files if name not in create],
    }
    if args.apply:
        made = []
        try:
            for name in folders + [str(Path(name).parent) for name in create]:
                for folder in reversed([vault / name, *(vault / name).parents]):
                    if folder.is_relative_to(vault) and folder != vault and not os.path.lexists(folder):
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
    print(json.dumps(report, indent=2))
    return 0


write_new = write_new_file


def _format_install_spec_v2(items):
    lines = ["schema_version = 2", ""]
    for item in items:
        item_id = make_item_id(item["id"])
        kind = item["kind"]
        lines.extend(["[[item]]", f'id = "{item_id}"', f'kind = "{kind}"', f"target = {_toml_basic_string(str(item['target']))}"])
        if item.get("source") is not None:
            lines.append(f"source = {_toml_basic_string(str(item['source']))}")
        if item.get("marker_style"):
            lines.append(f'marker_style = {_toml_basic_string(item["marker_style"])}')
        if item.get("create_folder"):
            lines.append("create_folder = true")
        if item.get("set"):
            lines.extend(["", "[item.set]"])
            for key, value in item["set"].items():
                if isinstance(value, bool):
                    rendered = "true" if value else "false"
                elif isinstance(value, int):
                    rendered = str(value)
                elif isinstance(value, str):
                    rendered = _toml_basic_string(value)
                elif isinstance(value, list) and all(isinstance(elem, str) for elem in value):
                    rendered = "[" + ", ".join(_toml_basic_string(elem) for elem in value) + "]"
                else:
                    raise ValueError(f"unsupported TOML value for {key!r}")
                lines.append(f"{_toml_basic_string(key)} = {rendered}")
        lines.append("")
    return "\n".join(lines)


def _discover_claude_agents(root=None):
    base = Path(root) if root is not None else AGENTS
    if not base.is_dir():
        return []
    return sorted(
        ((path.stem, path.resolve()) for path in base.glob("*.md") if path.name != "README.md" and path.is_file()),
        key=lambda pair: pair[0],
    )


def _discover_codex_agents(root=None):
    base = Path(root) if root is not None else AGENTS
    found = {}
    for folder in (base / "codex", base):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.toml")):
            if path.is_file() and path.stem not in found:
                found[path.stem] = path.resolve()
    return sorted(found.items(), key=lambda pair: pair[0])


def cmd_attribution(args):
    items = [
        {
            "id": make_item_id("claude-attribution", label),
            "kind": "json",
            "target": target,
            "set": {"attribution.commit": "", "attribution.pr": ""},
        }
        for label, target in parse_targets(args.target)
    ]
    output = write_new(args.output, format_install_spec(items))
    print(json.dumps({
        "spec": str(output),
        "effect": "hides the commit trailer and the pull request attribution line in Claude Code",
        "next": "preview it with core/scripts/install.py plan; nothing has been changed",
    }, indent=2))
    return 0


def cmd_skills(args):
    available = sorted(path.name for path in SKILLS.iterdir() if path.is_dir() and (path / "SKILL.md").is_file())
    chosen = list(dict.fromkeys(args.skill)) or available
    unknown = [name for name in chosen if name not in available]
    if unknown:
        raise ValueError("unknown skill: " + ", ".join(unknown) + "; available: " + ", ".join(available))
    family = [name for name in PROCESS_SKILLS if name in available]
    if any(name in chosen for name in family) and not all(name in chosen for name in family):
        raise ValueError("the process skills link to each other; choose all of them or none: " + ", ".join(family))
    mode = getattr(args, "mode", "link") or "link"
    if mode not in ("link", "copy"):
        raise ValueError("mode must be 'link' or 'copy'")
    items = [
        {"id": make_item_id(name, label), "kind": mode, "target": folder / name, "source": SKILLS / name}
        for label, folder in parse_targets(args.folder)
        for name in chosen
    ]
    spec_text = format_install_spec(items) if mode == "link" else _format_install_spec_v2(items)
    output = write_new(args.output, spec_text)
    verb = "linked" if mode == "link" else "copied"
    print(json.dumps({
        "spec": str(output),
        "skills": chosen,
        "mode": mode,
        "next": f"preview it with core/scripts/install.py plan; nothing has been {verb}",
    }, indent=2))
    return 0


def cmd_agents(args):
    client = getattr(args, "client", "claude") or "claude"
    if client not in ("claude", "codex"):
        raise ValueError("client must be 'claude' or 'codex'")
    mode = getattr(args, "mode", "link") or "link"
    if mode not in ("link", "copy"):
        raise ValueError("mode must be 'link' or 'copy'")
    discovered = _discover_claude_agents() if client == "claude" else _discover_codex_agents()
    if not discovered:
        raise ValueError(f"Brain has no {client} agent definitions in core/agents")
    ext = ".md" if client == "claude" else ".toml"
    items = [
        {
            "id": make_item_id("agent", name, label),
            "kind": mode,
            "target": folder / (name + ext),
            "source": source,
            "create_folder": True,
        }
        for label, folder in parse_targets(args.folder)
        for name, source in discovered
    ]
    spec_text = format_install_spec(items) if mode == "link" else _format_install_spec_v2(items)
    output = write_new(args.output, spec_text)
    verb = "linked" if mode == "link" else "copied"
    print(json.dumps({
        "spec": str(output),
        "client": client,
        "mode": mode,
        "agents": [name for name, _ in discovered],
        "next": f"preview it with core/scripts/install.py plan; nothing has been {verb}",
    }, indent=2))
    return 0


def _make_install_item(item_id, kind, target, source, *, create_folder=True):
    item = {
        "id": make_item_id(item_id),
        "kind": kind,
        "target": Path(target),
        "source": Path(source).resolve(),
        "create_folder": create_folder,
    }
    if kind == "copy":
        item["is_dir"] = item["source"].is_dir()
        item["source_sha256"] = install_mod.compute_copy_sha256(
            item["source"],
            max_file_bytes=install_mod.MAX_SOURCE,
            max_total_bytes=install_mod.MAX_COPY_TOTAL,
        )
    return item


def cmd_bootstrap(args):
    if args.apply and not args.plan_hash:
        raise ValueError("--apply requires --plan-hash from a preview run")

    vault_path = Path(args.vault).expanduser().resolve() if args.vault else (PRODUCT / "vault").resolve()
    machines_path = Path(args.machines).expanduser().resolve() if args.machines else None
    default_state = vault_path / ".local/install"
    state = install_mod.check_state(Path(args.state).expanduser() if args.state else default_state)
    ledger = install_mod.load_ledger(state)

    warnings = []
    python_abs = None
    mcp_script = (PRODUCT / "core/scripts/mcp.py").resolve()
    if args.with_mcp:
        python_raw = args.python if args.python is not None else sys.executable
        if is_windows_store_python(python_raw):
            raise Refusal(
                f"Refusing to register MCP with Windows Store alias {python_raw!r}. "
                "WindowsApps\\python.exe is an app execution alias (not a real interpreter) and hangs Codex's "
                "10-second MCP startup timeout. Re-run with --python <path-to-real-python> (such as a .venv\\Scripts\\python.exe, "
                "python.org install, or uv-managed Python)."
            )
        if not _is_absolute_path_text(python_raw):
            raise Refusal(f"--python must be an absolute path to a Python executable, got {python_raw!r}")
        python_abs = _abs_preserving_venv(python_raw)
        if not mcp_script.is_file():
            warnings.append(f"MCP server script not found yet at {mcp_script}; install or merge it before launching the client")

    explicit_client = any(val is not None for val in (args.claude_dir, args.codex_dir, args.agents_dir))
    if explicit_client:
        claude_dir = Path(args.claude_dir).expanduser().resolve() if args.claude_dir else None
        codex_dir = Path(args.codex_dir).expanduser().resolve() if args.codex_dir else None
        agents_dir = Path(args.agents_dir).expanduser().resolve() if args.agents_dir else None
    else:
        home = Path.home()
        cand_claude = home / ".claude"
        cand_codex = Path(os.environ["CODEX_HOME"]).expanduser() if os.environ.get("CODEX_HOME") else home / ".codex"
        cand_agents = home / ".agents"
        claude_dir = cand_claude.resolve() if cand_claude.is_dir() else None
        codex_dir = cand_codex.resolve() if cand_codex.is_dir() else None
        agents_dir = cand_agents.resolve() if cand_agents.is_dir() else None
        if codex_dir is not None and agents_dir is None:
            warnings.append(
                f"Codex directory found at {codex_dir}, but {cand_agents} does not exist yet; "
                "create ~/.agents or pass --agents-dir to install shared Codex skills"
            )

    skill_mode = "copy" if args.copy else "link"
    file_symlinks_ok = False if args.copy else supports_file_symlinks()
    agent_mode = "copy" if (args.copy or not file_symlinks_ok) else "link"
    agent_mode_reason = (
        "requested_copy" if args.copy else ("symlink_supported" if file_symlinks_ok else "windows_symlink_fallback")
    )

    available_skills = sorted(path.name for path in SKILLS.iterdir() if path.is_dir() and (path / "SKILL.md").is_file())
    claude_agents = _discover_claude_agents()
    codex_agents = _discover_codex_agents()

    items = []
    mcp_report = None
    codex_block_text = None
    codex_source_path = None
    if args.with_mcp:
        mcp_report = {
            "python": python_abs,
            "script": str(mcp_script),
            "vault": str(vault_path),
            "machines": str(machines_path) if machines_path is not None else None,
            "claude": None,
            "codex": None,
        }

    if claude_dir is not None:
        for name in available_skills:
            items.append(_make_install_item(make_item_id(name, "claude"), skill_mode, claude_dir / "skills" / name, SKILLS / name))
        for stem, src in claude_agents:
            items.append(_make_install_item(make_item_id("agent", stem, "claude"), agent_mode, claude_dir / "agents" / f"{stem}.md", src))
        if args.with_mcp:
            if args.claude_mcp:
                claude_mcp_target = Path(args.claude_mcp).expanduser().resolve()
            elif args.claude_dir is None:
                claude_mcp_target = (Path.home() / ".claude.json").resolve()
            else:
                claude_mcp_target = claude_dir / "mcp.json"
            entry = build_claude_mcp_entry(python_abs, mcp_script, vault_path, machines_path)
            items.append({
                "id": "mcp-claude",
                "kind": "json",
                "target": claude_mcp_target,
                "source": None,
                "create_folder": True,
                "set": {
                    "mcpServers.uzime-brain.type": entry["type"],
                    "mcpServers.uzime-brain.command": entry["command"],
                    "mcpServers.uzime-brain.args": list(entry["args"]),
                },
            })
            mcp_report["claude"] = {"target": str(claude_mcp_target), "entry": {"mcpServers": {"uzime-brain": entry}}}

    if agents_dir is not None:
        skills_root = agents_dir if agents_dir.name == "skills" else agents_dir / "skills"
        for name in available_skills:
            items.append(_make_install_item(make_item_id(name, "codex"), skill_mode, skills_root / name, SKILLS / name))

    if codex_dir is not None:
        for stem, src in codex_agents:
            items.append(_make_install_item(make_item_id("agent", stem, "codex"), agent_mode, codex_dir / "agents" / f"{stem}.toml", src))
        if args.with_mcp:
            codex_block_text = render_codex_mcp_block(python_abs, mcp_script, vault_path, machines_path)
            codex_source_path = state / "sources" / "mcp-codex.toml"
            codex_target = codex_dir / "config.toml"
            items.append({
                "id": "mcp-codex",
                "kind": "block",
                "marker_style": "hash",
                "target": codex_target,
                "source": codex_source_path,
                "content": codex_block_text,
                "create_folder": True,
            })
            mcp_report["codex"] = {
                "target": str(codex_target),
                "source": str(codex_source_path),
                "block": codex_block_text,
                "managed_block": install_mod.render_block("mcp-codex", codex_block_text, style="hash"),
            }

    plan = install_mod.build_plan(items, ledger=ledger)
    summary = dict(sorted(Counter(step["action"] for step in plan["steps"]).items()))
    report = {
        "applied": bool(args.apply),
        "status": "preview",
        "state": str(state),
        "vault": str(vault_path),
        "machines": str(machines_path) if machines_path is not None else None,
        "plan_hash": plan["plan_hash"],
        "blocked": plan["blocked"],
        "modes": {
            "skills": skill_mode,
            "agents": agent_mode,
            "agent_mode_reason": agent_mode_reason,
        },
        "targets": {
            "claude_dir": str(claude_dir) if claude_dir is not None else None,
            "codex_dir": str(codex_dir) if codex_dir is not None else None,
            "agents_dir": str(agents_dir) if agents_dir is not None else None,
        },
        "summary": summary,
        "steps": plan["steps"],
        "rollback": f"python -B core/scripts/install.py rollback --state {state}",
    }
    if mcp_report is not None:
        report["mcp"] = mcp_report
    if warnings:
        report["warnings"] = warnings
    if not items:
        warnings.append("no agent client directories detected; pass --claude-dir, --codex-dir, or --agents-dir explicitly")
        report["warnings"] = warnings

    if not args.apply:
        print(json.dumps(report, indent=2, sort_keys=True))
        return 1 if plan["blocked"] else 0

    prev_source_bytes = None
    source_existed = False
    created_sources_dir = False

    def persist_sources(state_dir):
        nonlocal prev_source_bytes, source_existed, created_sources_dir
        if codex_block_text is None or codex_source_path is None:
            return
        sources_dir = state_dir / "sources"
        if not sources_dir.exists():
            sources_dir.mkdir(parents=True, exist_ok=True)
            created_sources_dir = True
        if codex_source_path.is_file():
            source_existed = True
            prev_source_bytes = codex_source_path.read_bytes()
        atomic_write(codex_source_path, codex_block_text.encode("utf-8"))

    try:
        outcome = install_mod.execute_plan(items, state, args.plan_hash, before_apply=persist_sources)
    except (OSError, Refusal):
        if codex_source_path is not None:
            with suppress(OSError, Refusal):
                if source_existed and prev_source_bytes is not None:
                    atomic_write(codex_source_path, prev_source_bytes)
                elif not source_existed and codex_source_path.exists():
                    codex_source_path.unlink()
                    if created_sources_dir and not any(codex_source_path.parent.iterdir()):
                        codex_source_path.parent.rmdir()
        raise

    report["status"] = outcome["status"]
    if "run" in outcome:
        report["run"] = outcome["run"]
    if "changed" in outcome:
        report["changed"] = outcome["changed"]
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def run_quiet(command, env):
    try:
        result = subprocess.run(
            command, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def system_language():
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import locale
        name = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    except (AttributeError, OSError):
        return None
    return ({"value": name.split("_")[0], "source": "Windows display language"}) if name else None


def detect_languages(env, fallback=system_language):
    for key in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        value = env.get(key, "")
        match = re.match(r"([a-z]{2,3})(?:[_.@-]|$)", value.split(":")[0])
        if match:
            return {"value": match.group(1), "source": f"{key}={value}"}
    return fallback()


def system_time_zone():
    if sys.platform != "win32":
        return None
    from _tz_win import detect_windows_time_zone
    zone = detect_windows_time_zone()
    if zone and TIME_ZONE.fullmatch(zone):
        return {"value": zone, "source": "Windows registry (TimeZoneKeyName)"}
    return None


def detect_time_zone(env, localtime="/etc/localtime", timezone_file="/etc/timezone", fallback=None):
    candidates = []
    if env.get("TZ"):
        candidates.append((env["TZ"].lstrip(":"), "TZ"))
    try:
        link = os.path.realpath(localtime).replace("\\", "/")
        if "zoneinfo/" in link:
            candidates.append((link.split("zoneinfo/", 1)[1].removeprefix("posix/"), localtime))
    except OSError:
        pass
    try:
        candidates.append((Path(timezone_file).read_text(encoding="utf-8").strip(), timezone_file))
    except (OSError, UnicodeDecodeError):
        pass
    for name, source in candidates:
        if TIME_ZONE.fullmatch(name):
            return {"value": name, "source": source}
    if fallback is not None:
        result = fallback()
        if isinstance(result, str) and TIME_ZONE.fullmatch(result):
            return {"value": result, "source": "Windows registry (TimeZoneKeyName)"}
        if isinstance(result, dict) and isinstance(result.get("value"), str) and TIME_ZONE.fullmatch(result["value"]):
            return result
        return None
    if localtime == "/etc/localtime" and timezone_file == "/etc/timezone":
        return system_time_zone()
    return None


def count_repositories(folder):
    try:
        return sum(1 for child in list(folder.iterdir())[:300] if child.is_dir() and (child / ".git").exists())
    except OSError:
        return 0


def project_root_candidates(home, checkout):
    found = []
    folders = [home / name for name in PROJECT_FOLDERS]
    if checkout.parent != home:
        folders.append(checkout.parent)
    for folder in folders:
        count = count_repositories(folder) - (1 if folder == checkout.parent and (checkout / ".git").exists() else 0)
        if count > 0 and not any(os.path.samefile(item["path"], folder) for item in found):
            found.append({"path": str(folder), "repositories": count})
    return sorted(found, key=lambda item: -item["repositories"])[:5]


def exists_flags(**paths):
    return {name: {"path": str(path), "exists": path.exists()} for name, path in paths.items()}


def agent_facts(home, env):
    claude = home / ".claude"
    codex = Path(env["CODEX_HOME"]).expanduser() if env.get("CODEX_HOME") else home / ".codex"
    override = codex / "AGENTS.override.md"
    return {
        "claude": exists_flags(
            home=claude,
            skills_folder=claude / "skills",
            agents_folder=claude / "agents",
            instruction_file=claude / "CLAUDE.md",
            settings_file=claude / "settings.json",
        ),
        "codex": {
            **exists_flags(
                home=codex,
                skills_folder=home / ".agents" / "skills",
                agents_folder=codex / "agents",
                instruction_file=codex / "AGENTS.md",
                config_file=codex / "config.toml",
            ),
            "override_file": {"path": str(override), "exists": override.is_file() and override.stat().st_size > 0},
        },
    }


def detect(home, env, checkout):
    name = run_quiet(["git", "config", "--global", "user.name"], env)
    languages = detect_languages(env)
    time_zone = detect_time_zone(env)
    roots = project_root_candidates(home, checkout)
    try:
        import markdown_it  # noqa: F401
        import yaml  # noqa: F401
        requirements = True
    except ImportError:
        requirements = False
    git = run_quiet(["git", "--version"], env)
    report = {
        "checks": {
            "python": sys.version.split()[0],
            "python_executable": sys.executable,
            "python_ok": sys.version_info >= (3, 12),
            "windows_store_alias": is_windows_store_python(sys.executable),
            "git": git,
            "requirements_importable": requirements,
        },
        "identity": {"name": {"value": name, "source": "git config --global user.name"} if name else None},
        "languages": {"reading": languages, "reply": languages},
        "time_zone": time_zone,
        "project_root_candidates": roots,
        "agents": agent_facts(home, env),
        "existing_files": exists_flags(
            vault_toml=checkout / "vault/vault.toml",
            brain_toml=checkout / "vault/brain.toml",
            identity=checkout / "vault/Me.local.md",
        ),
    }
    report["missing"] = [
        field
        for field, value in (
            ("name", report["identity"]["name"]),
            ("languages", languages),
            ("time_zone", time_zone),
            ("project_root", roots),
        )
        if not value
    ]
    return report


def cmd_detect(args):
    print(json.dumps(detect(Path.home(), dict(os.environ), PRODUCT), indent=2, sort_keys=True))
    return 0


def main():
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
    scaffold.add_argument("--vault", type=Path, required=True)
    scaffold.add_argument("--format", choices=("v1", "v2"), default=None, help="override layout format; defaults to v2 when brain.toml exists, else v1")
    scaffold.add_argument("--example", action="store_true", help="also add a fictional example project under example/")
    scaffold.add_argument("--apply", action="store_true")

    attribution = commands.add_parser("attribution", help="write an install spec that hides Claude Code commit and PR attribution")
    attribution.add_argument("--target", action="append", default=[], help="label=absolute path of settings.json; repeatable")
    attribution.add_argument("--output", required=True)

    skills = commands.add_parser("skills", help="write an install spec that links or copies Brain skills into an agent's skill folder")
    skills.add_argument("--skill", action="append", default=[], help="skill name; default is all")
    skills.add_argument("--folder", action="append", default=[], help="label=absolute path of the agent's skills folder; repeatable")
    skills.add_argument("--mode", choices=("link", "copy"), default="link", help="link (default) or managed copy")
    skills.add_argument("--output", required=True)

    agents = commands.add_parser("agents", help="write an install spec that links or copies Brain's agent definitions into an agents folder")
    agents.add_argument("--client", choices=("claude", "codex"), default="claude", help="target client (default claude)")
    agents.add_argument("--mode", choices=("link", "copy"), default="link", help="link (default) or managed copy")
    agents.add_argument("--folder", action="append", default=[], help="label=absolute path of the agents folder, such as claude=~/.claude/agents")
    agents.add_argument("--output", required=True)

    bootstrap = commands.add_parser("bootstrap", help="preview or apply skills, agent definitions, and optional MCP registration across Claude Code and Codex")
    bootstrap.add_argument("--vault", type=Path, default=None, help="vault directory (defaults to <checkout>/vault)")
    bootstrap.add_argument("--machines", type=Path, default=None, help="optional local machines.toml path passed to MCP")
    bootstrap.add_argument("--claude-dir", type=Path, default=None, help="Claude Code config directory (e.g. ~/.claude)")
    bootstrap.add_argument("--codex-dir", type=Path, default=None, help="Codex config directory (e.g. ~/.codex)")
    bootstrap.add_argument("--agents-dir", type=Path, default=None, help="shared agents directory for Codex skills (e.g. ~/.agents)")
    bootstrap.add_argument("--claude-mcp", type=Path, default=None, help="override JSON file path for Claude Code MCP registration")
    bootstrap.add_argument("--with-mcp", action="store_true", help="register the read-only MCP server with resolved absolute paths")
    bootstrap.add_argument("--copy", action="store_true", help="use managed copy mode instead of symlinks/junctions for skills and agents")
    bootstrap.add_argument("--state", type=Path, default=None, help="install ledger/backup directory (defaults to <vault>/.local/install)")
    bootstrap.add_argument("--python", default=None, help="override absolute Python executable path for MCP registration")
    bootstrap.add_argument("--apply", action="store_true", help="apply the previewed bootstrap plan (requires --plan-hash)")
    bootstrap.add_argument("--plan-hash", default=None, help="SHA-256 plan_hash returned by a bootstrap preview")

    args = parser.parse_args()
    handlers = {
        "detect": cmd_detect,
        "agents": cmd_agents,
        "bootstrap": cmd_bootstrap,
        "init": cmd_init,
        "scaffold": cmd_scaffold,
        "attribution": cmd_attribution,
        "skills": cmd_skills,
    }
    try:
        return handlers[args.command](args)
    except Refusal as error:
        return emit_refusal(error)
    except (OSError, ValueError, UnicodeDecodeError) as error:
        print(f"Cannot run setup command: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
