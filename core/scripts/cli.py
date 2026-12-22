"""Unified `brain` CLI entrypoint for uzime-brain."""

import argparse, contextlib, contextvars, importlib, io, json, sys
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
_PRODUCT_DIR = str(Path(__file__).resolve().parents[2])
for _p in (_PRODUCT_DIR, _SCRIPTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.scripts._common import __version__, _sync_sibling_alias, configure_utf8_stdio, is_link, run_git, turkish_fold  # noqa: E402
_sync_sibling_alias("config")
_sync_sibling_alias("mcp")
_sync_sibling_alias("search")
from core.scripts import config as config_mod  # noqa: E402
from core.scripts.mcp import SERVER_INFO, check_sources, list_projects, read_note, savepoint_status, serve as serve_mcp  # noqa: E402
from core.scripts.search import (  # noqa: E402
    _build_doc, _compute_superseded_by, _doc_to_hit, _is_meta_doc, _make_snippet, _matches_filters,
    _normalize_tags_filter, enrich_top_k_freshness, iter_safe_vault_notes, search_vault,
)
_sync_sibling_alias("config", config_mod)
_sync_sibling_alias("cli", sys.modules.get(__name__))

_ACTIVE_CTX: contextvars.ContextVar[dict | None] = contextvars.ContextVar("_ACTIVE_CTX", default=None)
_ORIG_LOAD_VAULT_CONFIG = getattr(
    search_vault.__globals__["load_vault_config"], "_orig", search_vault.__globals__["load_vault_config"]
)


def _cli_load_vault_config(vault_root: Path, *, config_path: Path | str | None = None,
                           machines_path: Path | str | None = None):
    cfg_path, loaded_cfg, cfg_err = _ORIG_LOAD_VAULT_CONFIG(
        vault_root, config_path=config_path, machines_path=machines_path
    )
    ctx = _ACTIVE_CTX.get()
    if loaded_cfg is not None and ctx is not None and ctx.get("active_worktree_path") is not None:
        ctx_cfg, ctx_vroot = ctx.get("config_path"), ctx.get("vault_root")
        if (ctx_cfg is not None and cfg_path == ctx_cfg) or (
            ctx_vroot is not None and loaded_cfg.get("vault_root") == ctx_vroot
        ):
            loaded_cfg = config_mod.effective_repo_config(loaded_cfg, ctx)
    return cfg_path, loaded_cfg, cfg_err


_cli_load_vault_config._orig = _ORIG_LOAD_VAULT_CONFIG  # type: ignore[attr-defined]
search_vault.__globals__["load_vault_config"] = _cli_load_vault_config
check_sources.__globals__["load_vault_config"] = _cli_load_vault_config


@contextlib.contextmanager
def _effective_config_scope(ctx: dict | None):
    if ctx is None or ctx.get("active_worktree_path") is None:
        yield
        return
    token = _ACTIVE_CTX.set(ctx)
    try:
        yield
    finally:
        _ACTIVE_CTX.reset(token)

_PASSTHROUGH_SCRIPTS = {
    "config": ("config", (), "Validate vault.toml or brain.toml and machines.toml mappings"),
    "pick": ("pick", (), "Discover, map, or resolve local Git repositories"),
    "migrate": ("migrate", (), "Convert notes from an existing Obsidian vault into Brain format"),
    "rules": ("rules", (), "List shared code rules or write an install spec"),
    "workspace": ("workspace", (), "Validate a project workspace or build a Git review package"),
    "review-package": ("workspace", ("review-package",), "Build a budgeted Git diff package for brain-reviewer"),
    "refresh": ("refresh", (), "Advance source_commit and verified_on after inspection"),
    "lint": ("lint", (), "Validate vault notes and repository mappings"),
    "links": ("links", (), "Check internal Markdown links inside a vault"),
    "index": ("index", (), "Regenerate Projects.md snapshot"),
    "review": ("review", (), "Generate Pending review.md or JSON review queue"),
    "savepoint": ("savepoint", (), "Inspect status, draft paths, or initialize local savepoints (status, draft-path, init-local)"),
    "demo": ("demo", (), "Create a disposable sandbox vault or run live staleness demo"),
    "setup": ("setup", (), "Detect machine settings, initialize, scaffold, bootstrap, or sync"),
    "sync": ("setup", ("sync",), "Preview or apply stateful 5-client skill, agent, and MCP updates"),
    "install": ("install", (), "Preview, apply, check, or roll back install specs"),
    "doctor": ("doctor", (), "Run privacy-redacted self-service diagnostics across runtime, vault, clients, and MCP"),
}
_GLOBAL_VALUE_FLAGS = frozenset({"--vault", "--config", "--machines"})
_TYPE_PRIORITY = {"project": 0, "compiled": 1, "wisdom": 2, "written": 3}


def _add_vault_globals(parser: argparse.ArgumentParser, *, suppress_default: bool = False) -> None:
    default = argparse.SUPPRESS if suppress_default else None
    parser.add_argument("--vault", default=default, help="Vault root directory (or UZIME_BRAIN_VAULT)")
    parser.add_argument("--config", default=default, help="Explicit brain.toml or vault.toml path")
    parser.add_argument("--machines", default=default, help="Optional machines.toml path (or UZIME_BRAIN_MACHINES)")


def _add_query_filters(parser: argparse.ArgumentParser, *, default_limit: int) -> None:
    parser.add_argument("--repo", help="Filter by repository id")
    parser.add_argument("--type", dest="note_type", help="Filter by note type")
    parser.add_argument("--tag", dest="tags", action="append", default=None, help="Filter by tag (repeatable)")
    parser.add_argument("--limit", type=int, default=default_limit, help=f"Max results (1..50, default {default_limit})")
    parser.add_argument("--no-freshness", action="store_true", help="Skip live Git freshness checks")
    parser.add_argument("--include-rejected", action="store_true", help="Include rejected notes")
    parser.add_argument("--exclude-superseded", action="store_true", help="Exclude superseded active notes")
    parser.add_argument("--backend", choices=("fts5", "qmd"), default="fts5", help="Search backend")


def _resolve_context(args: argparse.Namespace, *, cwd: Path | None = None) -> dict:
    exp_vault, exp_cfg = getattr(args, "vault", None), getattr(args, "config", None)
    return config_mod.resolve_runtime_context(
        vault=exp_vault, config=exp_cfg,
        machines=getattr(args, "machines", None), cwd=cwd if cwd is not None else Path.cwd())


def _ctx_paths(args: argparse.Namespace, ctx: dict, *, explicit: bool = False) -> tuple[Path, Path | None, Path | None]:
    exp_v, exp_c, exp_m = getattr(args, "vault", None), getattr(args, "config", None), getattr(args, "machines", None)
    if ctx["config_error"] is not None and (
        explicit
        or config_mod.has_explicit_override(vault=exp_v, config=exp_c, machines=exp_m)
        or ctx["config_error"] == config_mod.SYMLINK_CONFIG_ERROR
    ):
        raise ValueError(ctx["config_error"])
    vault = ctx["vault_root"]
    if vault is None:
        raise ValueError(
            ctx["config_error"]
            or "no Brain vault configured; pass --vault <dir> or configure default_vault in ~/.config/uzime-brain/machines.toml"
        )
    if is_link(vault):
        raise ValueError(config_mod.SYMLINK_CONFIG_ERROR)
    cfg = ctx["config_path"] if ctx["config_path"] is not None else (Path(exp_c).expanduser() if exp_c is not None else None)
    machines = ctx["machines_path"] if ctx["machines_path"] is not None else (Path(exp_m).expanduser() if exp_m is not None else None)
    return vault, cfg, machines


def _emit_json(payload: dict) -> None:
    configure_utf8_stdio()
    print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))


_OPTIONAL_DEP_MODULES = frozenset({"yaml", "markdown_it"})


def _is_missing_optional_dep(exc: ModuleNotFoundError) -> bool:
    name = exc.name or ""
    return name in _OPTIONAL_DEP_MODULES or name.startswith(("yaml.", "markdown_it."))


def _dispatch_script(module_name: str, rest: list[str], *, prefix_args: tuple[str, ...] = ()) -> int:
    full_args = [*prefix_args, *rest]
    old_argv = sys.argv
    try:
        override = sys.modules.get(module_name)
        if override is not None and getattr(override, "__file__", None) is None and callable(getattr(override, "main", None)):
            module = override
        else:
            _sync_sibling_alias(module_name)
            module = importlib.import_module(f"core.scripts.{module_name}")
            _sync_sibling_alias(module_name, module)
        sys.argv = [f"{module_name}.py", *full_args]
        code = module.main()
        return 0 if code is None else int(code)
    except ModuleNotFoundError as exc:
        if not _is_missing_optional_dep(exc):
            raise
        missing_pkg = "PyYAML" if (exc.name or "").split(".", 1)[0] == "yaml" else "markdown-it-py"
        msg = (
            f"missing optional dependency '{exc.name}' ({missing_pkg}) required by '{module_name}.py'; "
            "install dependencies with: python -m pip install -r requirements.txt"
        )
        if _has_flag(full_args, "--json") or _has_flag(full_args, "--json-queue"):
            _emit_json({"error": msg, "missing_module": exc.name, "state": "unavailable_without_requirements"})
        else:
            print(f"Error: {msg}", file=sys.stderr)
        return 2
    except SystemExit as exit_exc:
        if exit_exc.code is None or isinstance(exit_exc.code, int):
            return 0 if exit_exc.code is None else exit_exc.code
        print(exit_exc.code, file=sys.stderr)
        return 1
    finally:
        sys.argv = old_argv


def _cwd_git_toplevel(active_cwd: Path) -> str | None:
    try:
        res = run_git(active_cwd, "rev-parse", "--show-toplevel", timeout=5)
    except OSError:
        return None
    return str(Path(top).resolve()) if res.returncode == 0 and (top := res.stdout.strip()) else None


def _default_brief_notes(root: Path, *, repo: str | None, note_type: str | None, limit: int,
                         include_rejected: bool, check_freshness: bool,
                         config_path: Path | None, machines_path: Path | None,
                         tags: list[str] | None = None, exclude_superseded: bool = False) -> tuple[list[tuple[dict, dict]], int]:
    norm_tags = _normalize_tags_filter(tags)
    tags_folded = tuple(turkish_fold(t) for t in norm_tags)
    docs_by_path: dict[str, dict] = {}
    for path in iter_safe_vault_notes(root):
        if (doc := _build_doc(root, path)) is not None:
            docs_by_path[doc["rel_path"]] = doc
    sup_map = _compute_superseded_by(docs_by_path) if exclude_superseded else {}
    filtered = [
        doc for doc in docs_by_path.values()
        if not (note_type is None and doc["type"] == "savepoint")
        and _matches_filters(
            doc, repo=repo, note_type=note_type, tags_folded=tags_folded,
            include_rejected=include_rejected, exclude_superseded=exclude_superseded,
            superseded_by_map=sup_map,
        )
    ]
    total_indexed = sum(1 for d in docs_by_path.values() if not _is_meta_doc(d)) if note_type is None else len(docs_by_path)
    filtered.sort(key=lambda d: (_TYPE_PRIORITY.get(d["type"] or "", 4), d["rel_path"]))
    pairs = [(d, _doc_to_hit(d, score=0.0, snippet=_make_snippet(d, []))) for d in filtered[:max(1, min(50, int(limit)))]]
    enrich_top_k_freshness(pairs, root, check_freshness=check_freshness, config_path=config_path, machines_path=machines_path)
    return pairs, total_indexed


def build_brief(vault_root: Path, *, query: str | None = None, config_path: Path | None = None,
                machines_path: Path | str | None = None, repo: str | None = None, project: str | None = None,
                matched_repo_id: str | None = None, matched_repo_path: Path | None = None,
                active_worktree_path: Path | None = None, cwd: Path | None = None,
                note_type: str | None = None, tags: list[str] | None = None, limit: int = 5,
                check_freshness: bool = True, include_rejected: bool = False,
                exclude_superseded: bool = False, backend: str = "fts5") -> dict:
    if is_link(vault_root):
        raise ValueError(config_mod.SYMLINK_CONFIG_ERROR)
    root = vault_root.resolve()
    if not root.is_dir():
        raise ValueError(f"vault directory is missing or inaccessible: {root}")

    scope_ctx = (
        {
            "vault_root": root,
            "config_path": Path(config_path).expanduser().resolve() if config_path is not None else None,
            "matched_repo_id": matched_repo_id,
            "active_worktree_path": active_worktree_path,
        }
        if active_worktree_path is not None and matched_repo_id is not None
        else None
    )
    effective_repo = repo or matched_repo_id
    matches, stale_warnings, seen_stale = [], [], set()

    def _record_hit(item: dict) -> None:
        freshness = item.get("freshness", {})
        state = freshness.get("state")
        matches.append({
            "path": item["path"], "title": item["title"], "type": item["type"], "repo": item["repo"],
            "repos": item["repos"], "score": item["score"], "snippet": item["snippet"], "freshness": state,
        })
        if state in ("review_needed", "cannot_verify") and item["path"] not in seen_stale:
            seen_stale.add(item["path"])
            stale_warnings.append({"path": item["path"], "state": state, "reasons": freshness.get("reasons", []),
                                   "affected_paths": freshness.get("affected_paths", [])})

    with _effective_config_scope(scope_ctx):
        if query and query.strip():
            report = search_vault(root, query, config_path=config_path, machines_path=machines_path, repo=repo,
                                  note_type=note_type, tags=tags, limit=limit, check_freshness=check_freshness,
                                  include_rejected=include_rejected, exclude_superseded=exclude_superseded, backend=backend)
            match_mode, total_indexed = report["match_mode"], report["total_indexed"]
            for item in report["results"]:
                _record_hit(item)
        else:
            pairs, total_indexed = _default_brief_notes(
                root, repo=effective_repo, note_type=note_type, limit=limit, include_rejected=include_rejected,
                check_freshness=check_freshness, config_path=config_path, machines_path=machines_path,
                tags=tags, exclude_superseded=exclude_superseded)
            match_mode = "recent" if pairs else "none"
            for _, item in pairs:
                _record_hit(item)

        if check_freshness and effective_repo is not None:
            try:
                checked = check_sources(root, config_path=config_path, machines_path=machines_path, repo=effective_repo)
                for res in checked.get("results", []):
                    if res["state"] in ("review_needed", "cannot_verify"):
                        np = Path(res["note"]).resolve()
                        rel = np.relative_to(root).as_posix() if np.is_relative_to(root) else res["note"]
                        if rel not in seen_stale:
                            seen_stale.add(rel)
                            stale_warnings.append({"path": rel, "state": res["state"], "reasons": res.get("reasons", []),
                                                   "affected_paths": res.get("affected_paths", [])})
            except ValueError as error:
                if not query:
                    stale_warnings.append({"path": None, "state": "cannot_verify", "reasons": [str(error)], "affected_paths": []})

        active_cwd = (cwd if cwd is not None else Path.cwd()).resolve()
        live_repo_path = active_worktree_path or matched_repo_path
        sp_target = (
            project
            if project is not None
            else (repo or (str(live_repo_path) if live_repo_path is not None else None) or _cwd_git_toplevel(active_cwd))
        )
        sp_payload = None
        if project is not None or sp_target:
            try:
                sp_payload, _ = savepoint_status(root, sp_target, config_path=config_path, machines_path=machines_path, brief=True)
            except Exception as error:  # noqa: BLE001 — brief degrades gracefully unless explicit --project failed
                if project is not None:
                    raise
                sp_payload = {"available": False, "status": "error", "project": sp_target, "error": str(error)}

    return {
        "vault": str(root), "query": query.strip() if query and query.strip() else None, "repo": effective_repo,
        "match_mode": match_mode, "total_indexed": total_indexed, "matches": matches,
        "stale_warnings": stale_warnings, "savepoint": sp_payload,
    }


def _format_affected_paths(raw_paths) -> list[str]:
    if not raw_paths:
        return []
    out: list[str] = []
    for item in raw_paths:
        if isinstance(item, dict):
            if path := item.get("path"):
                repo = item.get("repo")
                out.append(f"{repo}:{path}" if repo else str(path))
        elif isinstance(item, str) and item.strip():
            out.append(item.strip())
    return out


def _format_savepoint_lines(sp: dict, vault_str: str | None = None) -> list[str]:
    lines = ["## Latest savepoint"]
    if sp.get("available") is False:
        lines.append(f"- Unavailable: {sp.get('error', sp.get('status', 'not available'))}")
        return lines
    latest = sp.get("latest_savepoint")
    if isinstance(latest, dict):
        raw_path = str(latest["path"]).strip() if latest.get("path") is not None else ""
        filename = (
            (str(latest["filename"]).strip() if latest.get("filename") else "")
            or (raw_path.replace("\\", "/").rsplit("/", 1)[-1] if raw_path else "")
            or "(unknown)"
        )
        display_path = ""
        if raw_path:
            raw_p = Path(raw_path)
            if vault_str and raw_p.is_absolute():
                try:
                    display_path = raw_p.resolve().relative_to(Path(str(vault_str)).resolve()).as_posix()
                except (OSError, ValueError):
                    display_path = raw_path
            else:
                display_path = raw_path
        mode = (str(latest["mode"]).strip() if latest.get("mode") else "") or "unknown"
        meta = f"`{display_path}`, mode: `{mode}`" if (display_path and display_path != filename) else f"mode: `{mode}`"
        lines.append(f"- Savepoint: `{filename}` ({meta})")
        if isinstance(latest.get("next_goal"), str) and (goal := latest["next_goal"].strip()):
            lines.append(f"- Next goal: {goal}")
    else:
        lines.append("- (no savepoint recorded yet)")
    git_info = sp.get("git") if isinstance(sp.get("git"), dict) else sp
    branch = git_info.get("branch") or sp.get("branch") or "?"
    head = git_info.get("head_short") or git_info.get("head") or sp.get("head_short") or sp.get("head") or "?"
    staged = int(git_info.get("dirty_staged") or 0)
    unstaged = int(git_info.get("dirty_unstaged") or 0)
    untracked = int(git_info.get("untracked") or 0)
    dirty = f" (dirty: staged={staged}, unstaged={unstaged}, untracked={untracked})" if (staged or unstaged or untracked) else ""
    lines.append(f"- Branch `{branch}` at `{head}`{dirty}")
    lines.extend(f"  - mismatch: {msg}" for msg in sp.get("mismatches") or ())
    return lines


def _format_brief_text(brief: dict) -> str:
    lines = [f"# Brain brief ({brief['vault']})"]
    if brief["query"]:
        lines.append(f"Query: `{brief['query']}` ({brief['match_mode']}, {len(brief['matches'])} shown)")
    if brief["matches"]:
        lines.extend(["", "## Matching notes"])
        for item in brief["matches"]:
            lines.append(f"- `{item['path']}` — {item['title']} [{item['type'] or 'note'}, {item['freshness'] or 'unknown'}]")
            if item["snippet"]:
                lines.append(f"  {item['snippet']}")
    if brief["stale_warnings"]:
        lines.extend(["", "## Stale or unverifiable warnings"])
        for warn in brief["stale_warnings"]:
            reason = "; ".join(warn.get("reasons", []))
            affected = _format_affected_paths(warn.get("affected_paths"))
            line = f"- `{warn['path'] or '(vault)'}`: {warn['state']}"
            if reason:
                line += f" — {reason}"
            if affected:
                line += f" [{', '.join(affected)}]"
            lines.append(line)
    if (sp := brief["savepoint"]) is not None:
        lines.extend(["", *_format_savepoint_lines(sp, brief.get("vault"))])
    return "\n".join(lines)


def _format_search_text(report: dict) -> str:
    results = report.get("results") or []
    lines = [
        f"# Brain search ({report.get('vault')})",
        f"Query: `{report.get('query')}` (mode: {report.get('match_mode')}, {len(results)} of {report.get('total_indexed', 0)} indexed)",
    ]
    if not results:
        lines.extend(["", "(no matching notes)"])
        return "\n".join(lines)
    lines.append("")
    for item in results:
        fresh = item.get("freshness") or {}
        f_state = fresh.get("state") or "unknown"
        repo_tag = item.get("repo") or (", ".join(item.get("repos") or ()) or "vault")
        lines.append(f"- `{item['path']}` — {item['title']} [{item.get('type') or 'note'}, repo={repo_tag}, {f_state}]")
        if affected := _format_affected_paths(fresh.get("affected_paths")):
            lines.append(f"  affected: {', '.join(affected)}")
        if item.get("snippet"):
            lines.append(f"  {item['snippet']}")
    return "\n".join(lines)


def _format_projects_text(payload: dict, *, heading: str = "Brain projects") -> str:
    lines = [f"# {heading} ({payload.get('vault')})"]
    cfg_status = "configured" if payload.get("configured") else "unconfigured"
    mapped = payload.get("mapped_repos") or []
    unmapped = payload.get("unmapped_repos") or []
    fresh_state = payload.get("freshness_status") or "skipped"
    lines.append(
        f"State: {cfg_status}, mapped={len(mapped)}, unmapped={len(unmapped)}, freshness={fresh_state}"
    )
    if cfg_path := payload.get("config"):
        lines.append(f"Config: `{cfg_path}`")
    if cfg_err := payload.get("config_error"):
        lines.append(f"Config error: {cfg_err}")
    if unmapped:
        lines.append(f"Unmapped repositories: {', '.join(unmapped)}")

    projects = payload.get("projects") or []
    if projects:
        lines.extend(["", "## Projects"])
        for row in projects:
            map_state = f"mapped ({row.get('path')})" if row.get("mapped") else "unmapped"
            counts = f"compiled={row.get('compiled', 0)}, written={row.get('written', 0)}"
            if "savepoints" in row:
                counts += f", savepoints={row.get('savepoints', 0)}"
            if row.get("fresh") is not None or row.get("review_needed") is not None or row.get("cannot_verify") is not None:
                counts += (
                    f", fresh={row.get('fresh', 0)}, review_needed={row.get('review_needed', 0)}, "
                    f"cannot_verify={row.get('cannot_verify', 0)}"
                )
            lines.append(f"- `{row['id']}` [{map_state}]: {counts}")
    else:
        lines.extend(["", "## Projects", "- (no repositories configured)"])

    if isinstance(wisdom := payload.get("wisdom"), dict):
        w_parts = [f"{k}={v}" for k, v in sorted(wisdom.items()) if isinstance(v, int)]
        if w_parts:
            lines.extend(["", f"## Wisdom ({', '.join(w_parts)})"])
    return "\n".join(lines)


def _format_status_text(payload: dict) -> str:
    lines = [_format_projects_text(payload, heading="Brain status")]
    if isinstance(sp := payload.get("savepoint"), dict):
        lines.extend(["", *_format_savepoint_lines(sp, payload.get("vault"))])
    return "\n".join(lines)


def _format_check_text(report: dict) -> str:
    results = report.get("results") or []
    skipped = report.get("skipped") or []
    summary = report.get("summary") or {
        "total": len(results),
        "no_tracked_source_change_detected": sum(1 for r in results if r.get("state") == "no_tracked_source_change_detected"),
        "review_needed": sum(1 for r in results if r.get("state") == "review_needed"),
        "cannot_verify": sum(1 for r in results if r.get("state") == "cannot_verify"),
        "skipped": len(skipped),
    }
    lines = [
        "# Brain source check",
        (
            f"Summary: total={summary.get('total', len(results))}, "
            f"no_tracked_source_change_detected={summary.get('no_tracked_source_change_detected', 0)}, "
            f"review_needed={summary.get('review_needed', 0)}, "
            f"cannot_verify={summary.get('cannot_verify', 0)}, "
            f"skipped={summary.get('skipped', len(skipped))}"
        ),
    ]
    if report.get("state") == "unavailable_without_pyyaml":
        lines.append("State: unavailable_without_pyyaml (install PyYAML via requirements.txt)")
        return "\n".join(lines)
    if results:
        lines.append("")
        for res in results:
            line = f"- `{res.get('note')}`: {res.get('state')}"
            if reasons := res.get("reasons") or []:
                line += f" — {'; '.join(str(r) for r in reasons)}"
            if affected := _format_affected_paths(res.get("affected_paths")):
                line += f" [{', '.join(affected)}]"
            lines.append(line)
    return "\n".join(lines)


def _add_output_format_flags(parser: argparse.ArgumentParser, *, text_help: str) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--json", dest="output_json", action="store_true", help="Print structured JSON output (default)")
    group.add_argument("--text", action="store_true", help=text_help)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="brain", description="Unified CLI for uzime-brain (search, brief, MCP server, and vault scripts)")
    parser.add_argument("--version", action="version", version=f"{SERVER_INFO['name']} {__version__}")
    _add_vault_globals(parser)
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p_search = sub.add_parser("search", help="Search vault Markdown notes (Turkish FTS5 + live Git freshness)")
    _add_vault_globals(p_search, suppress_default=True)
    p_search.add_argument("query", nargs="+", help="Search query terms")
    p_search.add_argument("--project", help="Filter by project/repository id (alias alongside --repo)")
    _add_query_filters(p_search, default_limit=8)
    _add_output_format_flags(p_search, text_help="Print human-readable search summary instead of JSON")

    p_brief = sub.add_parser("brief", help="Compact search + stale warnings + savepoint summary for zero-MCP clients")
    _add_vault_globals(p_brief, suppress_default=True)
    p_brief.add_argument("query", nargs="*", help="Optional search query terms")
    p_brief.add_argument("--project", help="Project path or mapped repo id for savepoint lookup")
    _add_query_filters(p_brief, default_limit=5)
    _add_output_format_flags(p_brief, text_help="Print compact Markdown instead of JSON")

    p_projects = sub.add_parser("projects", help="List mapped/declared repositories and note counts")
    _add_vault_globals(p_projects, suppress_default=True)
    p_projects.add_argument("--check-freshness", action="store_true", help="Include stale/unverifiable note counts")
    _add_output_format_flags(p_projects, text_help="Print human-readable projects summary instead of JSON")

    p_read = sub.add_parser("read", help="Read a vault-contained note safely with pagination")
    _add_vault_globals(p_read, suppress_default=True)
    p_read.add_argument("path", help="Vault-relative note path")
    p_read.add_argument("--offset", type=int, default=0, help="Starting character offset (default 0)")
    p_read.add_argument("--max-chars", type=int, default=12000, help="Max characters to read (1..40000)")
    read_fmt = p_read.add_mutually_exclusive_group()
    read_fmt.add_argument("--raw", action="store_true", help="Print note content text without JSON wrapper")
    read_fmt.add_argument("--json", dest="output_json", action="store_true", help="Print structured JSON output (default)")

    p_check = sub.add_parser("check", help="Run live read-only Git source-change checks")
    _add_vault_globals(p_check, suppress_default=True)
    p_check.add_argument("notes", nargs="*", help="Vault-relative note paths (or explicit config/vault path)")
    p_check.add_argument("--projects", type=Path, help="Project-note folder (when forwarding an explicit config/vault)")
    p_check.add_argument("--repo", help="Filter by repository id")
    _add_output_format_flags(p_check, text_help="Print human-readable source-check summary instead of JSON")

    p_status = sub.add_parser("status", help="Show vault configuration, project/wisdom counts, and optional savepoint state")
    _add_vault_globals(p_status, suppress_default=True)
    p_status.add_argument("--check-freshness", action="store_true", help="Check Git freshness across project notes")
    p_status.add_argument("--project", help="Optional project path or repo id for savepoint status")
    _add_output_format_flags(p_status, text_help="Print human-readable status summary instead of JSON")

    p_mcp = sub.add_parser("mcp", help="Start the read-only stdio JSON-RPC 2.0 MCP server")
    _add_vault_globals(p_mcp, suppress_default=True)

    for cmd_name, (_, _, help_text) in _PASSTHROUGH_SCRIPTS.items():
        sub.add_parser(cmd_name, help=help_text, add_help=False).add_argument("args", nargs=argparse.REMAINDER)
    return parser


def _extract_passthrough(raw_argv: list[str]) -> tuple[list[str], str, list[str]] | None:
    idx = 0
    while idx < len(raw_argv):
        tok = raw_argv[idx]
        if tok in ("-h", "--help", "--version"):
            return None
        if tok in _GLOBAL_VALUE_FLAGS:
            if idx + 1 >= len(raw_argv):
                return None
            idx += 2
            continue
        if any(tok.startswith(f + "=") for f in _GLOBAL_VALUE_FLAGS):
            idx += 1
            continue
        if tok.startswith("-"):
            return None
        return (raw_argv[:idx], tok, raw_argv[idx + 1:]) if tok in _PASSTHROUGH_SCRIPTS else None
    return None


def _has_flag(argv: list[str], flag: str) -> bool:
    return any(tok == flag or tok.startswith(flag + "=") for tok in argv)


def _positionals(argv: list[str], value_flags: tuple[str, ...] = (), *, multi_flags: tuple[str, ...] = ()) -> list[str]:
    out, idx, in_multi = [], 0, False
    while idx < len(argv):
        tok = argv[idx]
        if tok == "--":
            out.extend(argv[idx + 1:])
            break
        if tok in value_flags:
            in_multi, idx = False, idx + 2
        elif any(tok.startswith(f + "=") for f in (*value_flags, *multi_flags)):
            in_multi, idx = False, idx + 1
        elif tok in multi_flags:
            in_multi, idx = True, idx + 1
        elif tok.startswith("-"):
            in_multi, idx = False, idx + 1
        else:
            if not in_multi:
                out.append(tok)
            idx += 1
    return out


def _reject_globals(command: str, flags: list[str]) -> None:
    if flags:
        raise ValueError(f"global flag(s) {', '.join(flags)} cannot be forwarded to 'brain {command}'; pass explicit subcommand arguments instead")


_FLAG_LABELS = {"--vault": "vault path", "--config": "config path", "--machines": "machines_path"}


def _validate_global_flag_val(flag: str, val: str | Path | None) -> str | None:
    if val is None:
        return None
    text = str(val)
    if not text.strip():
        raise ValueError(f"{_FLAG_LABELS[flag]} must be a non-empty path")
    return text


def _find_flag_value(argv: list[str], flag: str) -> str | None:
    idx = 0
    while idx < len(argv):
        tok = argv[idx]
        if tok == "--":
            break
        if tok == flag:
            if idx + 1 >= len(argv):
                raise ValueError(f"argument {flag}: expected one argument")
            return argv[idx + 1]
        if tok.startswith(flag + "="):
            return tok[len(flag) + 1:]
        idx += 1
    return None


def _hoist_trailing_globals(
    rest: list[str], exp_v: str | None, exp_c: str | None, exp_m: str | None
) -> tuple[list[str], str | None, str | None, str | None]:
    cleaned: list[str] = []
    vals = {"--vault": exp_v, "--config": exp_c, "--machines": exp_m}
    idx = 0
    while idx < len(rest):
        tok = rest[idx]
        if tok == "--":
            cleaned.extend(rest[idx:])
            break
        matched_flag = None
        matched_val = None
        if tok in _GLOBAL_VALUE_FLAGS:
            if idx + 1 >= len(rest):
                raise ValueError(f"argument {tok}: expected one argument")
            matched_flag, matched_val = tok, rest[idx + 1]
            idx += 2
        else:
            for f in _GLOBAL_VALUE_FLAGS:
                if tok.startswith(f + "="):
                    matched_flag, matched_val = f, tok[len(f) + 1:]
                    idx += 1
                    break
        if matched_flag is not None:
            checked = _validate_global_flag_val(matched_flag, matched_val)
            if vals[matched_flag] is not None and vals[matched_flag] != checked:
                raise ValueError(f"conflicting {matched_flag} values supplied before and after subcommand")
            vals[matched_flag] = checked
            continue
        cleaned.append(tok)
        idx += 1
    return cleaned, vals["--vault"], vals["--config"], vals["--machines"]


def _apply_passthrough_globals(command: str, rest: list[str], global_args: argparse.Namespace) -> list[str]:
    if any(tok in ("-h", "--help") for tok in rest):
        return list(rest)
    exp_v = _validate_global_flag_val("--vault", getattr(global_args, "vault", None))
    exp_c = _validate_global_flag_val("--config", getattr(global_args, "config", None))
    exp_m = _validate_global_flag_val("--machines", getattr(global_args, "machines", None))
    if command not in ("savepoint", "setup"):
        rest, exp_v, exp_c, exp_m = _hoist_trailing_globals(rest, exp_v, exp_c, exp_m)
    exp_all = [f for f, v in (("--vault", exp_v), ("--config", exp_c), ("--machines", exp_m)) if v is not None]
    exp_targets = [f for f in exp_all if f in ("--vault", "--config")]

    def _ctx_target() -> tuple[str, Path]:
        ns = argparse.Namespace(vault=exp_v, config=exp_c, machines=exp_m)
        ctx = _resolve_context(ns)
        vroot, cfg_p, _ = _ctx_paths(ns, ctx)
        return str(cfg_p if cfg_p is not None else (exp_c or vroot)), vroot

    def _with_machines(fwd: list[str]) -> list[str]:
        if exp_m is not None and not _has_flag(fwd, "--machines"):
            fwd.extend(["--machines", str(Path(exp_m).expanduser())])
        return fwd

    if command in ("demo", "install", "rules", "workspace", "review-package"):
        _reject_globals(command, exp_all)
        return list(rest)
    if command == "links":
        _reject_globals(command, [f for f in exp_all if f != "--vault"])
        if exp_v is not None:
            _reject_globals(command, ["--vault"] if rest else [])
            return [str(Path(exp_v).expanduser())]
        if not rest:
            ns = argparse.Namespace(vault=exp_v, config=exp_c, machines=exp_m)
            vroot, _, _ = _ctx_paths(ns, _resolve_context(ns))
            return [str(vroot)]
        return list(rest)
    if command == "savepoint":
        if next((t for t in rest if not t.startswith("-")), None) in ("status", "draft-path"):
            fwd = list(rest)
            for flag, val in (("--vault", exp_v), ("--config", exp_c), ("--machines", exp_m)):
                if val is not None and not _has_flag(fwd, flag):
                    fwd.extend([flag, str(Path(val).expanduser())])
            return fwd
        _reject_globals(command, exp_all)
        return list(rest)
    if command == "doctor":
        fwd = list(rest)
        for flag, val in (("--vault", exp_v), ("--config", exp_c), ("--machines", exp_m)):
            if val is not None and not _has_flag(fwd, flag):
                fwd.extend([flag, str(Path(val).expanduser())])
        return fwd
    if command == "sync":
        if exp_c is not None:
            _reject_globals(command, ["--config"])
        fwd = list(rest)
        for flag, val in (("--vault", exp_v), ("--machines", exp_m)):
            if val is not None and not _has_flag(fwd, flag):
                fwd.extend([flag, str(Path(val).expanduser())])
        if not _has_flag(fwd, "--vault") and not _has_flag(fwd, "--state"):
            ns = argparse.Namespace(vault=None, config=None, machines=exp_m)
            ctx = _resolve_context(ns)
            vroot, _, resolved_m = _ctx_paths(ns, ctx)
            fwd.extend(["--vault", str(vroot)])
            if not _has_flag(fwd, "--machines") and resolved_m is not None:
                fwd.extend(["--machines", str(resolved_m)])
        return fwd
    if command == "setup":
        first_pos, fwd, bad = next((t for t in rest if not t.startswith("-")), None), list(rest), []
        for check_flag in ("--vault", "--machines"):
            sub_val = _find_flag_value(fwd, check_flag)
            if sub_val is not None:
                _validate_global_flag_val(check_flag, sub_val)
        if exp_c is not None:
            bad.append("--config")
        if exp_v is not None:
            if first_pos in ("init", "scaffold", "bootstrap", "sync"):
                if not _has_flag(fwd, "--vault"):
                    fwd.extend(["--vault", str(Path(exp_v).expanduser())])
            else:
                bad.append("--vault")
        if exp_m is not None:
            if first_pos in ("init", "bootstrap", "sync") or (
                first_pos == "scaffold" and exp_v is None and not _has_flag(fwd, "--vault")
            ):
                if not _has_flag(fwd, "--machines"):
                    fwd.extend(["--machines", str(Path(exp_m).expanduser())])
            else:
                bad.append("--machines")
        _reject_globals(command, bad)
        if first_pos in ("scaffold", "bootstrap", "sync") and not _has_flag(fwd, "--vault") and not (
            first_pos == "sync" and _has_flag(fwd, "--state")
        ):
            sub_m = _find_flag_value(fwd, "--machines")
            eff_m = sub_m if sub_m is not None else exp_m
            ns = argparse.Namespace(vault=None, config=None, machines=eff_m)
            ctx = _resolve_context(ns)
            vroot, _, resolved_m = _ctx_paths(ns, ctx)
            fwd.extend(["--vault", str(vroot)])
            if first_pos in ("bootstrap", "sync") and not _has_flag(fwd, "--machines") and resolved_m is not None:
                fwd.extend(["--machines", str(resolved_m)])
        return fwd
    if command == "config":
        pos, fwd = _positionals(rest, ("--machines",)), list(rest)
        if not pos:
            fwd = [_ctx_target()[0], *fwd]
        else:
            _reject_globals(command, exp_targets)
        return _with_machines(fwd)
    if command in ("lint", "index", "review"):
        pos, fwd = _positionals(rest, ("--machines", "--wisdom") if command == "lint" else ("--machines",)), list(rest)
        if not pos:
            cfg_str, vroot = _ctx_target()
            extra = [str(vroot / "Projects.md")] if command == "index" else ([str(vroot / "Pending review.md")] if command == "review" and not _has_flag(fwd, "--json-queue") else [])
            fwd = [cfg_str, str(vroot / "projects"), *extra, *fwd]
        else:
            _reject_globals(command, exp_targets)
        return _with_machines(fwd)
    if command == "refresh":
        pos, fwd = _positionals(rest, ("--machines", "--repo", "--date"), multi_flags=("--inspected",)), list(rest)
        if len(pos) <= 1 and (exp_targets or len(pos) == 1):
            cfg_str, vroot = _ctx_target()
            if len(pos) == 1 and not Path(pos[0]).expanduser().exists() and (vroot / pos[0]).exists():
                fwd[fwd.index(pos[0])] = str(vroot / pos[0])
            fwd = [cfg_str, *fwd]
        elif len(pos) >= 2:
            _reject_globals(command, exp_targets)
        return _with_machines(fwd)
    if command == "pick":
        pos, fwd = _positionals(rest, ("--machines", "--depth", "--id", "--path", "--cwd")), list(rest)
        if pos and pos[0] in ("list", "map", "resolve"):
            fwd.insert(fwd.index(pos[0]) + 1, _ctx_target()[0]) if len(pos) == 1 else _reject_globals(command, exp_targets)
            return _with_machines(fwd)
        _reject_globals(command, exp_all)
        return fwd
    if command == "migrate":
        pos, fwd = _positionals(rest, ("--machines", "--repo", "--projects", "--card")), list(rest)
        if len(pos) == 1:
            cfg_str, vroot = _ctx_target()
            fwd = [cfg_str, *fwd, *([] if _has_flag(fwd, "--projects") else ["--projects", str(vroot / "projects")])]
        else:
            _reject_globals(command, exp_targets)
        return _with_machines(fwd)
    _reject_globals(command, exp_all)
    return list(rest)


def _is_config_or_vault_arg(raw: str) -> bool:
    return raw.lower().endswith(".toml") or (not raw.lower().endswith(".md") and Path(raw).expanduser().is_dir())


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if (passthrough := _extract_passthrough(raw_argv)) is not None:
        global_tokens, command, rest = passthrough
        global_parser = argparse.ArgumentParser(prog="brain", add_help=False)
        _add_vault_globals(global_parser)
        global_args = global_parser.parse_args(global_tokens)
        module_name, prefix_args, _ = _PASSTHROUGH_SCRIPTS[command]
        try:
            forwarded = _apply_passthrough_globals(command, rest, global_args)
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
            ctx = _resolve_context(args)
            vault, cfg, machines = _ctx_paths(args, ctx)
            with _effective_config_scope(ctx):
                report = search_vault(vault, " ".join(args.query), config_path=cfg, machines_path=machines,
                                      repo=args.repo, project=args.project, note_type=args.note_type,
                                      tags=args.tags, limit=args.limit,
                                      check_freshness=not args.no_freshness, include_rejected=args.include_rejected,
                                      exclude_superseded=args.exclude_superseded, backend=args.backend)
            print(_format_search_text(report)) if args.text else _emit_json(report)
            return 0

        if args.command == "brief":
            active_cwd = Path.cwd()
            ctx = _resolve_context(args, cwd=active_cwd)
            vault, cfg, machines = _ctx_paths(args, ctx)
            brief = build_brief(vault, query=" ".join(args.query) if args.query else None, config_path=cfg,
                                machines_path=machines, repo=args.repo, project=args.project,
                                matched_repo_id=ctx["matched_repo_id"], matched_repo_path=ctx["matched_repo_path"],
                                active_worktree_path=ctx["active_worktree_path"], cwd=active_cwd,
                                note_type=args.note_type, tags=args.tags, limit=args.limit,
                                check_freshness=not args.no_freshness, include_rejected=args.include_rejected,
                                exclude_superseded=args.exclude_superseded, backend=args.backend)
            print(_format_brief_text(brief)) if args.text else _emit_json(brief)
            return 0

        if args.command == "projects":
            vault, cfg, machines = _ctx_paths(args, _resolve_context(args))
            payload = list_projects(vault, config_path=cfg, machines_path=machines, check_freshness=args.check_freshness)
            print(_format_projects_text(payload)) if args.text else _emit_json(payload)
            return 0

        if args.command == "read":
            vault, _, _ = _ctx_paths(args, _resolve_context(args))
            result = read_note(vault, args.path, offset=args.offset, max_chars=args.max_chars)
            sys.stdout.write(result["content"]) if args.raw else _emit_json(result)
            return 0

        if args.command == "check":
            exp_m = getattr(args, "machines", None)
            if args.projects is not None or (args.notes and _is_config_or_vault_arg(args.notes[0]) and len(args.notes) > 1):
                if args.notes:
                    fwd = list(args.notes)
                else:
                    ctx = _resolve_context(args)
                    vroot, cfg_p, _ = _ctx_paths(args, ctx)
                    fwd = [str(cfg_p or vroot)]
                if exp_m is not None:
                    _validate_global_flag_val("--machines", exp_m)
                    fwd.extend(["--machines", str(Path(exp_m).expanduser())])
                if args.projects:
                    fwd.extend(["--projects", str(args.projects)])
                if args.repo:
                    fwd.extend(["--repo", args.repo])
                if not args.text:
                    return _dispatch_script("sources", fwd)
                cap = io.StringIO()
                with contextlib.redirect_stdout(cap):
                    rc = _dispatch_script("sources", fwd)
                raw_out = cap.getvalue()
                if rc in (0, 1) and raw_out.strip():
                    print(_format_check_text(json.loads(raw_out)))
                elif raw_out:
                    sys.stdout.write(raw_out)
                return rc

            if len(args.notes) == 1 and _is_config_or_vault_arg(args.notes[0]):
                ctx = config_mod.resolve_runtime_context(vault=getattr(args, "vault", None), config=args.notes[0],
                                                         machines=exp_m, cwd=Path.cwd())
                vault, cfg, machines, note_list = *_ctx_paths(args, ctx, explicit=True), None
            else:
                ctx = _resolve_context(args)
                vault, cfg, machines = _ctx_paths(args, ctx)
                note_list = args.notes or None

            with _effective_config_scope(ctx):
                report = check_sources(vault, config_path=cfg, machines_path=machines, notes=note_list, repo=args.repo)
            print(_format_check_text(report)) if args.text else _emit_json(report)
            return 2 if report.get("state") == "unavailable_without_pyyaml" else int(
                any(r["state"] != "no_tracked_source_change_detected" for r in report["results"]))

        if args.command == "status":
            ctx = _resolve_context(args)
            vault, cfg, machines = _ctx_paths(args, ctx)
            with _effective_config_scope(ctx if args.check_freshness else None):
                payload = list_projects(vault, config_path=cfg, machines_path=machines, check_freshness=args.check_freshness)
            sp_err = False
            live_repo_path = ctx["active_worktree_path"] or ctx["matched_repo_path"]
            if sp_target := (args.project or (str(live_repo_path) if live_repo_path is not None else None)):
                with _effective_config_scope(ctx):
                    payload["savepoint"], sp_err = savepoint_status(vault, sp_target, config_path=cfg, machines_path=machines, brief=True)
            print(_format_status_text(payload)) if args.text else _emit_json(payload)
            return 1 if sp_err else 0

        if args.command == "mcp":
            vault, cfg, machines = _ctx_paths(args, _resolve_context(args))
            return serve_mcp(vault, config_path=cfg, machines_path=machines)

    except (OSError, ValueError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
