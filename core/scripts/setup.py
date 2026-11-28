import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from contextlib import suppress
from pathlib import Path

from config import load_config

PRODUCT = Path(__file__).resolve().parents[2]
TEMPLATES = PRODUCT / "core/templates"
SKILLS = PRODUCT / "core/skills"
AGENTS = PRODUCT / "core/agents"
SCAFFOLD = TEMPLATES / "vault"
EXAMPLE_NOTES = PRODUCT / "measurement/vault/projects/shelf"
EXAMPLE_INTRO = TEMPLATES / "example-vault"
SCAFFOLD_FOLDERS = ("inbox", "areas")
PROCESS_SKILLS = ("new-feature", "feature-analyze", "feature-plan", "feature-build", "feature-review", "feature-verify", "change-request", "fix-bug")
LANGUAGE = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,34}")
LABEL = re.compile(r"[a-z0-9]{1,16}")
TIME_ZONE = re.compile(r"UTC|[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){1,2}")
PROJECT_FOLDERS = ("Projects", "projects", "code", "Code", "dev", "Dev", "src", "repos", "work", "workspace", "GitHub",
                   "Documents", "Documents/GitHub", "Documents/Projects", "Belgeler", "Belgeler/GitHub")
TRANSLATION = ("Shared Brain files stay in English. Replies come in your reply language. To read something in another language, "
               "ask for a translation of that note or section; it is produced for that request only and no translated copy is kept unless you ask for a file.")


def single_line(name, value, limit=200):
    if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value or len(value) > limit:
        raise ValueError(f"{name} must be one non-empty line of at most {limit} characters")
    return value.strip()


def render_config(args):
    template = (TEMPLATES / "vault.toml").read_text(encoding="utf-8")
    values = {"project_root": args.project_root, "reading_language": args.reading_language,
              "reply_language": args.reply_language, "time_zone": args.time_zone}
    for key, value in values.items():
        pattern = re.compile(rf'^({key} = ).*$', re.MULTILINE)
        if len(pattern.findall(template)) != 1:
            raise ValueError(f"template vault.toml no longer has exactly one {key} line")
        template = pattern.sub(lambda match: match.group(1) + json.dumps(value), template, count=1)
    return template


def render_identity(args):
    template = (TEMPLATES / "Me.local.md").read_text(encoding="utf-8")
    values = {"Name": f" {args.name}", "Reading language": f" {args.reading_language}", "Reply language": f" {args.reply_language}",
              "Time zone": f" {args.time_zone}", "Working preferences": "".join(f"\n  - {line}" for line in args.preference)}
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
    args.name = single_line("name", args.name)
    for field in ("reading_language", "reply_language"):
        if not LANGUAGE.fullmatch(getattr(args, field) or ""):
            raise ValueError(f"{field.replace('_', '-')} must be a language identifier such as en or tr")
    args.time_zone = single_line("time-zone", args.time_zone, 64)
    args.project_root = single_line("project-root", args.project_root)
    args.preference = [single_line("preference", line) for line in args.preference]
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
    report = {"vault": str(vault), "applied": args.apply, "files": {name: str(vault / name) for name in files},
              "translation": TRANSLATION}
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


def scaffold_files(example):
    files = {path.relative_to(SCAFFOLD).as_posix(): path for path in sorted(SCAFFOLD.rglob("*.md"))}
    if example:
        files.update({"example/" + path.relative_to(EXAMPLE_INTRO).as_posix(): path for path in sorted(EXAMPLE_INTRO.rglob("*.md"))})
        files.update({"example/shelf/" + path.relative_to(EXAMPLE_NOTES).as_posix(): path for path in sorted(EXAMPLE_NOTES.rglob("*.md"))})
    return files


def cmd_scaffold(args):
    vault = Path(args.vault).absolute()
    if not (vault / "vault.toml").is_file():
        raise ValueError("vault/vault.toml does not exist; run init first")
    files = scaffold_files(args.example)
    folders = [name for name in SCAFFOLD_FOLDERS if not os.path.lexists(vault / name)]
    create = [name for name in files if not os.path.lexists(vault / name)]
    report = {"vault": str(vault), "applied": args.apply, "create": [name + "/" for name in folders] + create,
              "kept": [name for name in files if name not in create]}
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


def parse_targets(values):
    targets = []
    for value in values:
        label, separator, path = value.partition("=")
        if not separator or not LABEL.fullmatch(label):
            raise ValueError("targets must look like label=path with a short lowercase label such as claude")
        target = Path(path).expanduser()
        if not target.is_absolute():
            raise ValueError("target paths must be absolute or start with ~")
        targets.append((label, target))
    if not targets or len({label for label, _ in targets}) != len(targets):
        raise ValueError("give at least one target, each with a unique label")
    return targets


def write_new(output, text):
    output = Path(output).absolute()
    if output.exists() or output.is_symlink():
        raise ValueError("output exists; choose a new path (an existing spec is never overwritten)")
    if not output.parent.is_dir():
        raise ValueError("output folder does not exist")
    output.write_text(text, encoding="utf-8", newline="\n")
    return output


def cmd_attribution(args):
    lines = ["schema_version = 1", ""]
    for label, target in parse_targets(args.target):
        lines += ["[[item]]", f'id = "claude-attribution-{label}"', 'kind = "json"', f"target = {json.dumps(str(target))}", "",
                  "[item.set]", '"attribution.commit" = ""', '"attribution.pr" = ""', ""]
    output = write_new(args.output, "\n".join(lines))
    print(json.dumps({"spec": str(output), "effect": "hides the commit trailer and the pull request attribution line in Claude Code",
                      "next": "preview it with core/scripts/install.py plan; nothing has been changed"}, indent=2))
    return 0


def cmd_skills(args):
    available = sorted(path.name for path in SKILLS.iterdir() if (path / "SKILL.md").is_file())
    chosen = list(dict.fromkeys(args.skill)) or available
    unknown = [name for name in chosen if name not in available]
    if unknown:
        raise ValueError("unknown skill: " + ", ".join(unknown) + "; available: " + ", ".join(available))
    family = [name for name in PROCESS_SKILLS if name in available]
    if any(name in chosen for name in family) and not all(name in chosen for name in family):
        raise ValueError("the process skills link to each other; choose all of them or none: " + ", ".join(family))
    lines = ["schema_version = 1", ""]
    for label, folder in parse_targets(args.folder):
        for name in chosen:
            lines += ["[[item]]", f'id = "{name}-{label}"', 'kind = "link"', f"target = {json.dumps(str(folder / name))}",
                      f"source = {json.dumps(str(SKILLS / name))}", ""]
    output = write_new(args.output, "\n".join(lines))
    print(json.dumps({"spec": str(output), "skills": chosen, "next": "preview it with core/scripts/install.py plan; nothing has been linked"}, indent=2))
    return 0


def cmd_agents(args):
    available = sorted(path.stem for path in AGENTS.glob("*.md") if path.name != "README.md")
    if not available:
        raise ValueError("Brain has no agent definitions in core/agents")
    lines = ["schema_version = 1", ""]
    for label, folder in parse_targets(args.folder):
        for name in available:
            lines += ["[[item]]", f'id = "agent-{name}-{label}"', 'kind = "link"', f"target = {json.dumps(str(folder / (name + '.md')))}",
                      f"source = {json.dumps(str(AGENTS / (name + '.md')))}", "create_folder = true", ""]
    output = write_new(args.output, "\n".join(lines))
    print(json.dumps({"spec": str(output), "agents": available, "next": "preview it with core/scripts/install.py plan; nothing has been linked"}, indent=2))
    return 0


def run_quiet(command, env):
    try:
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=10)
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


def detect_time_zone(env, localtime="/etc/localtime", timezone_file="/etc/timezone"):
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
        "claude": exists_flags(home=claude, skills_folder=claude / "skills", agents_folder=claude / "agents", instruction_file=claude / "CLAUDE.md",
                               settings_file=claude / "settings.json"),
        "codex": {**exists_flags(home=codex, skills_folder=home / ".agents" / "skills", instruction_file=codex / "AGENTS.md"),
                  "override_file": {"path": str(override), "exists": override.is_file() and override.stat().st_size > 0}},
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
        "checks": {"python": sys.version.split()[0], "python_ok": sys.version_info >= (3, 12), "git": git,
                   "requirements_importable": requirements},
        "identity": {"name": {"value": name, "source": "git config --global user.name"} if name else None},
        "languages": {"reading": languages, "reply": languages},
        "time_zone": time_zone,
        "project_root_candidates": roots,
        "agents": agent_facts(home, env),
        "existing_files": exists_flags(vault_toml=checkout / "vault/vault.toml", identity=checkout / "vault/Me.local.md"),
    }
    report["missing"] = [field for field, value in (("name", report["identity"]["name"]), ("languages", languages),
                                                    ("time_zone", time_zone), ("project_root", roots)) if not value]
    return report


def cmd_detect(args):
    print(json.dumps(detect(Path.home(), dict(os.environ), PRODUCT), indent=2, sort_keys=True))
    return 0


def main():
    parser = argparse.ArgumentParser(description="Write the files Setup needs, after you have approved the draft")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("detect", help="print what can be proposed from this machine (read-only; no file is written or opened beyond Git settings)")
    init = commands.add_parser("init", help="write vault/vault.toml and vault/Me.local.md; dry run unless --apply")
    init.add_argument("--vault", type=Path, required=True)
    init.add_argument("--name", required=True)
    init.add_argument("--reading-language", required=True)
    init.add_argument("--reply-language", required=True)
    init.add_argument("--time-zone", required=True)
    init.add_argument("--project-root", required=True)
    init.add_argument("--preference", action="append", default=[], help="a working preference; repeatable")
    init.add_argument("--apply", action="store_true")
    scaffold = commands.add_parser("scaffold", help="add the Vault Map, Log, Projects list, inbox, areas and templates that are missing; dry run unless --apply")
    scaffold.add_argument("--vault", type=Path, required=True)
    scaffold.add_argument("--example", action="store_true", help="also add a fictional example project under example/")
    scaffold.add_argument("--apply", action="store_true")
    attribution = commands.add_parser("attribution", help="write an install spec that hides Claude Code commit and PR attribution")
    attribution.add_argument("--target", action="append", default=[], help="label=absolute path of settings.json; repeatable")
    attribution.add_argument("--output", required=True)
    skills = commands.add_parser("skills", help="write an install spec that links Brain skills into an agent's skill folder")
    skills.add_argument("--skill", action="append", default=[], help="skill name; default is all")
    skills.add_argument("--folder", action="append", default=[], help="label=absolute path of the agent's skills folder; repeatable")
    skills.add_argument("--output", required=True)
    agents = commands.add_parser("agents", help="write an install spec that links Brain's agent definitions (Claude Code) into an agents folder")
    agents.add_argument("--folder", action="append", default=[], help="label=absolute path of the agents folder, such as claude=~/.claude/agents")
    agents.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        return {"detect": cmd_detect, "agents": cmd_agents, "init": cmd_init, "scaffold": cmd_scaffold, "attribution": cmd_attribution, "skills": cmd_skills}[args.command](args)
    except (OSError, ValueError, UnicodeDecodeError) as error:
        print(f"Cannot run setup command: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
