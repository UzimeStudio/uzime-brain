"""Unified `brain` CLI entrypoint for uzime-brain."""

import argparse
import importlib
import json
import os
import sys
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import PRODUCT  # noqa: E402
from mcp import (  # noqa: E402
    SERVER_INFO,
    check_sources,
    list_projects,
    read_note,
    savepoint_status,
    serve as serve_mcp,
)
from search import search_vault  # noqa: E402

_PASSTHROUGH_SCRIPTS = {
    "refresh": ("refresh", (), "Advance source_commit and verified_on after inspection"),
    "lint": ("lint", (), "Validate vault notes and repository mappings"),
    "links": ("links", (), "Check internal Markdown links inside a vault"),
    "index": ("index", (), "Regenerate Projects.md snapshot"),
    "review": ("review", (), "Generate Pending review.md or JSON review queue"),
    "savepoint": ("savepoint", (), "Inspect, plan, or initialize cross-client savepoints"),
    "review-package": ("workspace", ("review-package",), "Build a budgeted Git diff package for brain-reviewer"),
    "demo": ("demo", (), "Create a disposable sandbox vault or run live staleness demo"),
    "setup": ("setup", (), "Detect machine settings, initialize, scaffold, or bootstrap"),
    "install": ("install", (), "Preview, apply, check, or roll back install specs"),
}


def _add_vault_globals(parser: argparse.ArgumentParser, *, suppress_default: bool = False) -> None:
    default = argparse.SUPPRESS if suppress_default else None
    parser.add_argument("--vault", type=Path, default=default, help="Vault root directory (or UZIME_BRAIN_VAULT)")
    parser.add_argument("--config", type=Path, default=default, help="Explicit brain.toml or vault.toml path")
    parser.add_argument("--machines", type=Path, default=default, help="Optional machines.toml path (or UZIME_BRAIN_MACHINES)")


def _resolve_context(args: argparse.Namespace) -> tuple[Path, Path | None, Path | None]:
    config_path = getattr(args, "config", None)
    machines_path = getattr(args, "machines", None)
    if machines_path is None and os.environ.get("UZIME_BRAIN_MACHINES"):
        machines_path = Path(os.environ["UZIME_BRAIN_MACHINES"])
    vault_path = getattr(args, "vault", None)
    if vault_path is None:
        if config_path is not None:
            vault_path = Path(config_path).expanduser().resolve().parent
        elif os.environ.get("UZIME_BRAIN_VAULT"):
            vault_path = Path(os.environ["UZIME_BRAIN_VAULT"])
        else:
            vault_path = PRODUCT / "vault"
    return Path(vault_path).expanduser(), config_path, machines_path


def _emit_json(payload: dict) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))


def _dispatch_script(module_name: str, rest: list[str], *, prefix_args: tuple[str, ...] = ()) -> int:
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name == module_name:
            print(f"Command unavailable: module '{module_name}.py' is not present in core/scripts.", file=sys.stderr)
            return 2
        print(f"Missing dependency while loading '{module_name}.py': {error}", file=sys.stderr)
        return 2
    entry = getattr(module, "main", None)
    if not callable(entry):
        print(f"Module '{module_name}.py' does not expose main().", file=sys.stderr)
        return 2
    old_argv = sys.argv
    sys.argv = [f"{module_name}.py", *prefix_args, *rest]
    try:
        code = entry()
        return 0 if code is None else int(code)
    except SystemExit as exit_exc:
        if exit_exc.code is None:
            return 0
        if isinstance(exit_exc.code, int):
            return exit_exc.code
        print(exit_exc.code, file=sys.stderr)
        return 1
    finally:
        sys.argv = old_argv


def build_brief(
    vault_root: Path,
    *,
    query: str | None = None,
    config_path: Path | None = None,
    machines_path: Path | None = None,
    repo: str | None = None,
    project: str | None = None,
    note_type: str | None = None,
    limit: int = 5,
    check_freshness: bool = True,
    include_rejected: bool = False,
    backend: str = "fts5",
) -> dict:
    """Build a compact brief combining matching notes, stale warnings, and savepoint state."""
    root = vault_root.resolve()
    if not root.is_dir():
        raise ValueError(f"vault directory is missing or inaccessible: {root}")

    matches: list[dict] = []
    match_mode = "none"
    total_indexed = 0
    stale_warnings: list[dict] = []
    seen_stale: set[str] = set()

    if query and query.strip():
        report = search_vault(
            root,
            query,
            config_path=config_path,
            machines_path=machines_path,
            repo=repo,
            note_type=note_type,
            limit=limit,
            check_freshness=check_freshness,
            include_rejected=include_rejected,
            backend=backend,
        )
        match_mode = report["match_mode"]
        total_indexed = report["total_indexed"]
        for item in report["results"]:
            freshness = item.get("freshness", {})
            state = freshness.get("state")
            matches.append(
                {
                    "path": item["path"],
                    "title": item["title"],
                    "type": item["type"],
                    "repo": item["repo"],
                    "repos": item["repos"],
                    "score": item["score"],
                    "snippet": item["snippet"],
                    "freshness": state,
                }
            )
            if state in ("review_needed", "cannot_verify") and item["path"] not in seen_stale:
                seen_stale.add(item["path"])
                stale_warnings.append(
                    {
                        "path": item["path"],
                        "state": state,
                        "reasons": freshness.get("reasons", []),
                        "affected_paths": freshness.get("affected_paths", []),
                    }
                )
    elif check_freshness and repo is not None:
        try:
            checked = check_sources(
                root,
                config_path=config_path,
                machines_path=machines_path,
                repo=repo,
            )
            for res in checked.get("results", []):
                if res["state"] in ("review_needed", "cannot_verify"):
                    note_path = Path(res["note"])
                    try:
                        rel = note_path.resolve().relative_to(root).as_posix()
                    except (OSError, ValueError):
                        rel = res["note"]
                    if rel not in seen_stale:
                        seen_stale.add(rel)
                        stale_warnings.append(
                            {
                                "path": rel,
                                "state": res["state"],
                                "reasons": res.get("reasons", []),
                                "affected_paths": res.get("affected_paths", []),
                            }
                        )
        except ValueError as error:
            stale_warnings.append({"path": None, "state": "cannot_verify", "reasons": [str(error)], "affected_paths": []})

    savepoint_target = project or repo
    sp_payload = None
    if savepoint_target:
        try:
            sp_data, _ = savepoint_status(
                root,
                savepoint_target,
                config_path=config_path,
                machines_path=machines_path,
                brief=True,
            )
            sp_payload = sp_data
        except Exception as error:  # noqa: BLE001 — brief degrades gracefully if savepoint fails
            sp_payload = {"available": False, "status": "error", "project": savepoint_target, "error": str(error)}

    return {
        "vault": str(root),
        "query": query.strip() if query and query.strip() else None,
        "repo": repo,
        "match_mode": match_mode,
        "total_indexed": total_indexed,
        "matches": matches,
        "stale_warnings": stale_warnings,
        "savepoint": sp_payload,
    }


def _format_brief_text(brief: dict) -> str:
    lines = [f"# Brain brief ({brief['vault']})"]
    if brief["query"]:
        lines.append(f"Query: `{brief['query']}` ({brief['match_mode']}, {len(brief['matches'])} shown)")
    if brief["matches"]:
        lines.append("")
        lines.append("## Matching notes")
        for item in brief["matches"]:
            tag = item["freshness"] or "unknown"
            lines.append(f"- `{item['path']}` — {item['title']} [{item['type'] or 'note'}, {tag}]")
            if item["snippet"]:
                lines.append(f"  {item['snippet']}")
    if brief["stale_warnings"]:
        lines.append("")
        lines.append("## Stale or unverifiable warnings")
        for warn in brief["stale_warnings"]:
            label = warn["path"] or "(vault)"
            reason = "; ".join(warn.get("reasons", []))
            lines.append(f"- `{label}`: {warn['state']}" + (f" — {reason}" if reason else ""))
    if brief["savepoint"] is not None:
        lines.append("")
        lines.append("## Latest savepoint")
        sp = brief["savepoint"]
        if sp.get("available") is False:
            lines.append(f"- Unavailable: {sp.get('error', sp.get('status', 'not available'))}")
        else:
            git_info = sp.get("git") if isinstance(sp.get("git"), dict) else sp
            branch = git_info.get("branch") or sp.get("branch") or "?"
            head = git_info.get("head_short") or git_info.get("head") or sp.get("head_short") or sp.get("head") or "?"
            lines.append(f"- Branch `{branch}` at `{head}`")
            if sp.get("mismatches"):
                for msg in sp["mismatches"]:
                    lines.append(f"  - mismatch: {msg}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="brain",
        description="Unified CLI for uzime-brain (search, brief, MCP server, and vault scripts)",
    )
    parser.add_argument("--version", action="version", version=f"{SERVER_INFO['name']} {SERVER_INFO['version']}")
    _add_vault_globals(parser)
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p_search = sub.add_parser("search", help="Search vault Markdown notes (Turkish FTS5 + live Git freshness)")
    _add_vault_globals(p_search, suppress_default=True)
    p_search.add_argument("query", nargs="+", help="Search query terms")
    p_search.add_argument("--repo", help="Filter by repository id")
    p_search.add_argument("--type", dest="note_type", help="Filter by note type")
    p_search.add_argument("--limit", type=int, default=8, help="Max results (1..50, default 8)")
    p_search.add_argument("--no-freshness", action="store_true", help="Skip live Git freshness checks")
    p_search.add_argument("--include-rejected", action="store_true", help="Include rejected notes")
    p_search.add_argument("--backend", choices=("fts5", "qmd"), default="fts5", help="Search backend")

    p_brief = sub.add_parser("brief", help="Compact search + stale warnings + savepoint summary for zero-MCP clients")
    _add_vault_globals(p_brief, suppress_default=True)
    p_brief.add_argument("query", nargs="*", help="Optional search query terms")
    p_brief.add_argument("--repo", help="Filter by repository id")
    p_brief.add_argument("--project", help="Project path or mapped repo id for savepoint lookup")
    p_brief.add_argument("--type", dest="note_type", help="Filter by note type")
    p_brief.add_argument("--limit", type=int, default=5, help="Max matching notes (1..50, default 5)")
    p_brief.add_argument("--no-freshness", action="store_true", help="Skip live Git freshness checks")
    p_brief.add_argument("--include-rejected", action="store_true", help="Include rejected notes")
    p_brief.add_argument("--backend", choices=("fts5", "qmd"), default="fts5", help="Search backend")
    p_brief.add_argument("--text", action="store_true", help="Print compact Markdown instead of JSON")

    p_projects = sub.add_parser("projects", help="List mapped/declared repositories and note counts")
    _add_vault_globals(p_projects, suppress_default=True)
    p_projects.add_argument("--check-freshness", action="store_true", help="Include stale/unverifiable note counts")

    p_read = sub.add_parser("read", help="Read a vault-contained note safely with pagination")
    _add_vault_globals(p_read, suppress_default=True)
    p_read.add_argument("path", help="Vault-relative note path")
    p_read.add_argument("--offset", type=int, default=0, help="Starting character offset (default 0)")
    p_read.add_argument("--max-chars", type=int, default=12000, help="Max characters to read (1..40000)")
    p_read.add_argument("--raw", action="store_true", help="Print note content text without JSON wrapper")

    p_check = sub.add_parser("check", help="Run live read-only Git source-change checks")
    _add_vault_globals(p_check, suppress_default=True)
    p_check.add_argument("notes", nargs="*", help="Vault-relative note paths (or explicit config path + sources.py args)")
    p_check.add_argument("--projects", type=Path, help="Project-note folder (when forwarding an explicit config file)")
    p_check.add_argument("--repo", help="Filter by repository id")

    p_status = sub.add_parser("status", help="Show vault configuration, project counts, and optional savepoint state")
    _add_vault_globals(p_status, suppress_default=True)
    p_status.add_argument("--check-freshness", action="store_true", help="Check Git freshness across project notes")
    p_status.add_argument("--project", help="Optional project path or repo id for savepoint status")

    p_mcp = sub.add_parser("mcp", help="Start the read-only stdio JSON-RPC 2.0 MCP server")
    _add_vault_globals(p_mcp, suppress_default=True)

    for cmd_name, (_, _, help_text) in _PASSTHROUGH_SCRIPTS.items():
        p_pass = sub.add_parser(cmd_name, help=help_text, add_help=False)
        p_pass.add_argument("args", nargs=argparse.REMAINDER)

    return parser


_GLOBAL_VALUE_FLAGS = frozenset({"--vault", "--config", "--machines"})


def _extract_passthrough(raw_argv: list[str]) -> tuple[list[str], str, list[str]] | None:
    """Detect a passthrough subcommand before argparse consumes its flags (such as --help)."""
    index = 0
    while index < len(raw_argv):
        token = raw_argv[index]
        if token in ("-h", "--help", "--version"):
            return None
        if token in _GLOBAL_VALUE_FLAGS:
            if index + 1 >= len(raw_argv):
                return None
            index += 2
            continue
        if any(token.startswith(flag + "=") for flag in _GLOBAL_VALUE_FLAGS):
            index += 1
            continue
        if token.startswith("-"):
            return None
        if token in _PASSTHROUGH_SCRIPTS:
            return raw_argv[:index], token, raw_argv[index + 1 :]
        return None
    return None


def _has_flag(argv: list[str], flag: str) -> bool:
    prefix = flag + "="
    return any(tok == flag or tok.startswith(prefix) for tok in argv)


def _script_declares_flag(module_name: str, flag: str) -> bool:
    script_path = Path(_SCRIPTS_DIR) / f"{module_name}.py"
    try:
        text = script_path.read_text(encoding="utf-8")
    except OSError:
        return False
    return f'"{flag}"' in text or f"'{flag}'" in text


def _apply_passthrough_globals(
    command: str,
    module_name: str,
    rest: list[str],
    global_args: argparse.Namespace,
) -> list[str]:
    """Forward explicit leading globals where supported or raise ValueError instead of silently dropping."""
    explicit: list[tuple[str, Path]] = []
    for flag, attr in (("--vault", "vault"), ("--config", "config"), ("--machines", "machines")):
        value = getattr(global_args, attr, None)
        if value is not None:
            explicit.append((flag, Path(value).expanduser()))
    if not explicit:
        if command == "links" and not rest:
            vault, _, _ = _resolve_context(global_args)
            return [str(vault)]
        return list(rest)

    if any(tok in ("-h", "--help") for tok in rest):
        return list(rest)

    forwarded = list(rest)
    first_pos = next((tok for tok in rest if not tok.startswith("-")), None)
    unsupported: list[str] = []

    if command == "links":
        for flag, value in explicit:
            if flag == "--vault" and not rest:
                forwarded = [str(value)]
            else:
                unsupported.append(flag)
    elif command == "savepoint":
        if first_pos in ("status", "draft-path"):
            for flag, value in explicit:
                if not _has_flag(forwarded, flag):
                    forwarded.extend([flag, str(value)])
        else:
            unsupported = [flag for flag, _ in explicit]
    elif command == "setup":
        for flag, value in explicit:
            if (
                flag == "--vault"
                and first_pos in ("init", "scaffold", "bootstrap")
            ) or (
                flag == "--machines"
                and first_pos in ("init", "scaffold", "bootstrap")
                and _script_declares_flag(module_name, "--machines")
            ):
                if not _has_flag(forwarded, flag):
                    forwarded.extend([flag, str(value)])
            else:
                unsupported.append(flag)
    elif command in ("refresh", "lint", "index", "review"):
        for flag, value in explicit:
            if flag == "--machines" and _script_declares_flag(module_name, "--machines"):
                if not _has_flag(forwarded, flag):
                    forwarded.extend([flag, str(value)])
            else:
                unsupported.append(flag)
    else:
        unsupported = [flag for flag, _ in explicit]

    if unsupported:
        names = ", ".join(unsupported)
        raise ValueError(
            f"global flag(s) {names} cannot be forwarded to 'brain {command}'; pass explicit subcommand arguments instead"
        )
    return forwarded


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    passthrough = _extract_passthrough(raw_argv)
    if passthrough is not None:
        global_tokens, command, rest = passthrough
        global_parser = argparse.ArgumentParser(prog="brain", add_help=False)
        _add_vault_globals(global_parser)
        global_args = global_parser.parse_args(global_tokens)
        module_name, prefix_args, _ = _PASSTHROUGH_SCRIPTS[command]
        try:
            forwarded = _apply_passthrough_globals(command, module_name, rest, global_args)
        except ValueError as error:
            print(f"Error: {error}", file=sys.stderr)
            return 2
        return _dispatch_script(module_name, forwarded, prefix_args=prefix_args)

    args = parser.parse_args(raw_argv)
    if not args.command:
        parser.print_help()
        return 0

    try:
        if args.command == "search":
            vault, cfg, machines = _resolve_context(args)
            report = search_vault(
                vault,
                " ".join(args.query),
                config_path=cfg,
                machines_path=machines,
                repo=args.repo,
                note_type=args.note_type,
                limit=args.limit,
                check_freshness=not args.no_freshness,
                include_rejected=args.include_rejected,
                backend=args.backend,
            )
            _emit_json(report)
            return 0

        if args.command == "brief":
            vault, cfg, machines = _resolve_context(args)
            query_str = " ".join(args.query) if args.query else None
            brief = build_brief(
                vault,
                query=query_str,
                config_path=cfg,
                machines_path=machines,
                repo=args.repo,
                project=args.project,
                note_type=args.note_type,
                limit=args.limit,
                check_freshness=not args.no_freshness,
                include_rejected=args.include_rejected,
                backend=args.backend,
            )
            if args.text:
                if hasattr(sys.stdout, "reconfigure"):
                    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
                print(_format_brief_text(brief))
            else:
                _emit_json(brief)
            return 0

        if args.command == "projects":
            vault, cfg, machines = _resolve_context(args)
            _emit_json(
                list_projects(
                    vault,
                    config_path=cfg,
                    machines_path=machines,
                    check_freshness=args.check_freshness,
                )
            )
            return 0

        if args.command == "read":
            vault, _, _ = _resolve_context(args)
            result = read_note(vault, args.path, offset=args.offset, max_chars=args.max_chars)
            if args.raw:
                if hasattr(sys.stdout, "reconfigure"):
                    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
                sys.stdout.write(result["content"])
            else:
                _emit_json(result)
            return 0

        if args.command == "check":
            if args.notes and args.notes[0].endswith(".toml"):
                forwarded = list(args.notes)
                if args.projects:
                    forwarded.extend(["--projects", str(args.projects)])
                if args.repo:
                    forwarded.extend(["--repo", args.repo])
                return _dispatch_script("sources", forwarded)
            vault, cfg, machines = _resolve_context(args)
            report = check_sources(
                vault,
                config_path=cfg,
                machines_path=machines,
                notes=args.notes or None,
                repo=args.repo,
            )
            _emit_json(report)
            if report.get("state") == "unavailable_without_pyyaml":
                return 2
            return int(any(r["state"] != "no_tracked_source_change_detected" for r in report["results"]))

        if args.command == "status":
            vault, cfg, machines = _resolve_context(args)
            payload = list_projects(
                vault,
                config_path=cfg,
                machines_path=machines,
                check_freshness=args.check_freshness,
            )
            if args.project:
                sp_data, _ = savepoint_status(
                    vault,
                    args.project,
                    config_path=cfg,
                    machines_path=machines,
                    brief=True,
                )
                payload["savepoint"] = sp_data
            _emit_json(payload)
            return 0

        if args.command == "mcp":
            vault, cfg, machines = _resolve_context(args)
            return serve_mcp(vault, config_path=cfg, machines_path=machines)

        if args.command in _PASSTHROUGH_SCRIPTS:
            module_name, prefix_args, _ = _PASSTHROUGH_SCRIPTS[args.command]
            rest = list(args.args)
            if args.command == "links" and not rest:
                vault, _, _ = _resolve_context(args)
                rest = [str(vault)]
            return _dispatch_script(module_name, rest, prefix_args=prefix_args)

    except (OSError, ValueError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
