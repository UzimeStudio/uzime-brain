"""Pure-stdlib binary-framed JSON-RPC 2.0 read-only MCP server for uzime-brain."""

import argparse
import contextlib
import datetime
import inspect
import json
import os
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import has_symlink_ancestor, is_link, iter_markdown_notes  # noqa: E402
from search import (  # noqa: E402
    _import_sources,
    load_vault_config,
    parse_note_frontmatter_checked,
    resolve_vault_config_path,
    search_vault,
)

SERVER_INFO = {"name": "uzime-brain", "version": "0.2.0"}
SUPPORTED_PROTOCOLS = ("2025-03-26", "2024-11-05")
READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

TOOL_DEFINITIONS = [
    {
        "name": "brain_search",
        "description": "Search vault Markdown notes using in-memory Turkish FTS5 with optional top-K live Git freshness.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query text."},
                "repo": {"type": "string", "description": "Optional repository id filter."},
                "type": {"type": "string", "description": "Optional note type filter (compiled, project, written, wisdom, savepoint)."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8},
                "check_freshness": {"type": "boolean", "default": True},
                "include_rejected": {"type": "boolean", "default": False},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
    },
    {
        "name": "brain_projects",
        "description": "List mapped and declared repositories with note counts (compiled, written, savepoints) and optional stale counts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "check_freshness": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
    },
    {
        "name": "brain_read_note",
        "description": "Read a note inside the vault with strict root containment, symlink rejection, and character pagination.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Vault-relative note path."},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "max_chars": {"type": "integer", "minimum": 1, "maximum": 40000, "default": 12000},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
    },
    {
        "name": "brain_check_sources",
        "description": "Run live read-only Git source-change checks on selected vault notes or repository notes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "notes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of vault-relative note paths to verify.",
                },
                "repo": {"type": "string", "description": "Optional repository id filter."},
            },
            "additionalProperties": False,
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
    },
    {
        "name": "brain_savepoint_status",
        "description": "Inspect live Git state and latest savepoint continuity for a project path or mapped repository id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Project repository path or configured repo id."},
                "brief": {"type": "boolean", "default": True},
            },
            "required": ["project"],
            "additionalProperties": False,
        },
        "annotations": dict(READ_ONLY_ANNOTATIONS),
    },
]


def _require_int(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


def _require_bool(value, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean")
    return value


def _require_optional_str(value, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def resolve_vault_note(vault_root: Path, raw_path: str) -> tuple[Path, str]:
    """Validate and resolve a vault-relative note path without escaping or crossing symlinks."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("path must be a non-empty vault-relative string")
    if "\0" in raw_path:
        raise ValueError("path must not contain null bytes")
    if raw_path.startswith("\\\\") or raw_path.startswith("//"):
        raise ValueError("absolute or UNC paths are not permitted")
    if PureWindowsPath(raw_path).drive or Path(raw_path).is_absolute():
        raise ValueError("path must be relative to vault root")
    normalized = raw_path.replace("\\", "/")
    posix = PurePosixPath(normalized)
    if posix.is_absolute():
        raise ValueError("path must be relative to vault root")
    if ".." in posix.parts:
        raise ValueError("path traversal ('..') is not permitted")
    if ".git" in posix.parts:
        raise ValueError("access to .git metadata is not permitted")
    clean_parts = [part for part in posix.parts if part not in ("", ".")]
    if not clean_parts:
        raise ValueError("path must point to a file inside the vault")
    candidate = vault_root.joinpath(*clean_parts)
    if is_link(candidate) or has_symlink_ancestor(candidate, vault_root):
        raise ValueError("symlinked notes and directories are not permitted")
    if not os.path.lexists(candidate):
        raise ValueError(f"note not found: {raw_path}")
    resolved = candidate.resolve()
    if not resolved.is_relative_to(vault_root):
        raise ValueError("path escapes vault root")
    if not resolved.is_file():
        raise ValueError(f"path is not a regular file: {raw_path}")
    return resolved, candidate.relative_to(vault_root).as_posix()


def read_note(vault_root: Path | str, path: str, *, offset: int = 0, max_chars: int = 12000) -> dict:
    """Read a paginated character slice from a vault-contained note."""
    root = Path(vault_root).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"vault directory is missing or inaccessible: {root}")
    off = _require_int(offset, "offset")
    if off < 0:
        raise ValueError("offset must be >= 0")
    raw_max = _require_int(max_chars, "max_chars")
    clamped_max = max(1, min(40000, raw_max))
    resolved, rel_path = resolve_vault_note(root, path)
    text = resolved.read_text(encoding="utf-8-sig")
    total = len(text)
    chunk = text[off : off + clamped_max]
    truncated = (off + len(chunk)) < total
    return {
        "path": rel_path,
        "offset": off,
        "total_chars": total,
        "truncated": truncated,
        "content": chunk,
    }


def _safe_dir_markdown(folder: Path, stop_root: Path) -> list[Path]:
    if not folder.exists() or is_link(folder) or has_symlink_ancestor(folder, stop_root):
        return []
    if not folder.is_dir():
        return []
    notes = []
    for path in iter_markdown_notes(folder):
        if is_link(path) or has_symlink_ancestor(path, stop_root):
            continue
        if path.resolve().is_relative_to(stop_root):
            notes.append(path)
    return notes


def list_projects(
    vault_root: Path | str,
    *,
    config_path: Path | str | None = None,
    machines_path: Path | str | None = None,
    check_freshness: bool = False,
) -> dict:
    """Summarize mapped/declared repos and project note counts in `vault_root`."""
    root = Path(vault_root).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"vault directory is missing or inaccessible: {root}")
    cfg_path, loaded_cfg, cfg_error = load_vault_config(
        root, config_path=config_path, machines_path=machines_path
    )
    mapped_repos: dict[str, Path] = dict(loaded_cfg["repos"]) if loaded_cfg else {}
    declared_repos: dict = (
        dict(loaded_cfg.get("declared_repos", {}))
        if loaded_cfg and "declared_repos" in loaded_cfg
        else {name: {"path": str(path)} for name, path in mapped_repos.items()}
    )
    unmapped_repos: list[str] = sorted(
        loaded_cfg.get("unmapped_repos", [])
        if loaded_cfg and "unmapped_repos" in loaded_cfg
        else [name for name in declared_repos if name not in mapped_repos]
    )

    projects_dir = root / "projects"
    discovered: set[str] = set()
    if projects_dir.is_dir() and not is_link(projects_dir) and not has_symlink_ancestor(projects_dir, root):
        for child in sorted(projects_dir.iterdir()):
            if child.name.startswith(".") or is_link(child):
                continue
            if child.is_dir():
                discovered.add(child.name)

    repo_ids = sorted(set(mapped_repos) | set(declared_repos) | discovered)
    sources_mod = _import_sources() if check_freshness else None
    freshness_status = "skipped"
    if check_freshness:
        if sources_mod is None:
            freshness_status = "unavailable_without_pyyaml"
        elif loaded_cfg is None:
            freshness_status = "cannot_verify" if cfg_error else "unconfigured"
        else:
            freshness_status = "checked"

    repo_cache: dict = {}
    rows: list[dict] = []
    pending: list[tuple[dict, list[dict]]] = []

    for repo_id in repo_ids:
        folder = projects_dir / repo_id
        folder_ok = (
            folder.is_dir()
            and not is_link(folder)
            and not has_symlink_ancestor(folder, root)
        )
        card_path = folder / f"{repo_id}.md" if folder_ok else None
        card_ok = bool(
            card_path is not None
            and card_path.is_file()
            and not is_link(card_path)
            and not has_symlink_ancestor(card_path, root)
        )
        compiled = _safe_dir_markdown(folder / "compiled", root) if folder_ok else []
        written = _safe_dir_markdown(folder / "notes", root) if folder_ok else []
        savepoints = _safe_dir_markdown(folder / "savepoints", root) if folder_ok else []

        row: dict = {
            "id": repo_id,
            "mapped": repo_id in mapped_repos,
            "declared": repo_id in declared_repos,
            "path": str(mapped_repos[repo_id]) if repo_id in mapped_repos else None,
            "card": card_path.relative_to(root).as_posix() if card_ok and card_path else None,
            "compiled": len(compiled),
            "written": len(written),
            "savepoints": len(savepoints),
        }
        if freshness_status == "checked" and sources_mod is not None and loaded_cfg is not None:
            checked_notes: list[dict] = []
            for note in ([card_path] if card_ok and card_path else []) + compiled:
                res, _ = sources_mod.check_note(loaded_cfg, note.absolute(), repo_cache=repo_cache)
                if res is not None:
                    checked_notes.append(res)
            pending.append((row, checked_notes))
        rows.append(row)

    if pending and sources_mod is not None:
        all_results = [res for _, items in pending for res in items]
        sources_mod.finalize_repo_cache(repo_cache, all_results)
        for row, items in pending:
            row["fresh"] = sum(1 for r in items if r["state"] == "no_tracked_source_change_detected")
            row["review_needed"] = sum(1 for r in items if r["state"] == "review_needed")
            row["cannot_verify"] = sum(1 for r in items if r["state"] == "cannot_verify")

    payload: dict = {
        "vault": str(root),
        "config": str(cfg_path) if cfg_path else None,
        "configured": loaded_cfg is not None,
        "freshness_status": freshness_status,
        "mapped_repos": sorted(mapped_repos),
        "declared_repos": sorted(declared_repos),
        "unmapped_repos": unmapped_repos,
        "projects": rows,
    }
    if cfg_error:
        payload["config_error"] = cfg_error
    return payload


def _note_matches_repo(note_path: Path, repo_id: str, projects_dir: Path) -> bool:
    repo_folder = projects_dir / repo_id
    try:
        text = note_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return note_path.is_relative_to(repo_folder)
    meta, _, fm_error = parse_note_frontmatter_checked(text)
    if fm_error is not None:
        return note_path.is_relative_to(repo_folder)
    explicit: list[str] = []
    single = meta.get("repo")
    if isinstance(single, str) and single.strip():
        explicit.append(single.strip())
    raw_sources = meta.get("sources")
    if isinstance(raw_sources, list):
        for entry in raw_sources:
            if isinstance(entry, dict):
                item_repo = entry.get("repo")
                if isinstance(item_repo, str) and item_repo.strip():
                    explicit.append(item_repo.strip())
    if explicit:
        return repo_id in explicit
    return note_path.is_relative_to(repo_folder)


def check_sources(
    vault_root: Path | str,
    *,
    config_path: Path | str | None = None,
    machines_path: Path | str | None = None,
    notes: list[str] | None = None,
    repo: str | None = None,
) -> dict:
    """Run live read-only Git source-change checks inside `vault_root`."""
    root = Path(vault_root).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"vault directory is missing or inaccessible: {root}")
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    sources_mod = _import_sources()
    if sources_mod is None:
        return {
            "checked_at": now,
            "state": "unavailable_without_pyyaml",
            "results": [],
            "skipped": [],
            "summary": {
                "total": 0,
                "no_tracked_source_change_detected": 0,
                "review_needed": 0,
                "cannot_verify": 0,
                "skipped": 0,
            },
        }
    _, loaded_cfg, cfg_error = load_vault_config(
        root, config_path=config_path, machines_path=machines_path
    )
    if loaded_cfg is None:
        raise ValueError(cfg_error or "no brain.toml or vault.toml found in vault")

    known_repos = set(loaded_cfg["repos"]) | set(loaded_cfg.get("declared_repos", {}))
    if repo is not None and repo not in known_repos:
        raise ValueError(f"repository id {repo!r} is not configured")

    projects_dir = root / "projects"
    selected: list[Path] = []
    seen: set[Path] = set()
    if notes is not None:
        if not isinstance(notes, list):
            raise ValueError("notes must be a list of vault-relative paths")
        for raw_item in notes:
            resolved, _ = resolve_vault_note(root, raw_item)
            if resolved not in seen:
                seen.add(resolved)
                selected.append(resolved)
    else:
        for note in _safe_dir_markdown(projects_dir, root):
            if note not in seen:
                seen.add(note)
                selected.append(note)

    if repo is not None:
        selected = [note for note in selected if _note_matches_repo(note, repo, projects_dir)]

    repo_cache: dict = {}
    results: list[dict] = []
    skipped: list[dict] = []
    for note in selected:
        result, skip = sources_mod.check_note(loaded_cfg, note, repo_cache=repo_cache)
        if result is not None:
            results.append(result)
        elif skip is not None:
            skipped.append(skip)
    sources_mod.finalize_repo_cache(repo_cache, results)
    return {
        "checked_at": now,
        "results": results,
        "skipped": skipped,
        "summary": {
            "total": len(results),
            "no_tracked_source_change_detected": sum(
                1 for r in results if r["state"] == "no_tracked_source_change_detected"
            ),
            "review_needed": sum(1 for r in results if r["state"] == "review_needed"),
            "cannot_verify": sum(1 for r in results if r["state"] == "cannot_verify"),
            "skipped": len(skipped),
        },
    }


def savepoint_status(
    vault_root: Path | str,
    project: str,
    *,
    config_path: Path | str | None = None,
    machines_path: Path | str | None = None,
    brief: bool = True,
) -> tuple[dict, bool]:
    """Lazy-call `savepoint.get_savepoint_status`; returns `(payload, is_error)`."""
    if not isinstance(project, str) or not project.strip():
        raise ValueError("project must be a non-empty repository path or repo id")
    root = Path(vault_root).expanduser().resolve()
    try:
        import savepoint as savepoint_mod
    except ImportError:
        return (
            {
                "available": False,
                "status": "unavailable",
                "project": project,
                "error": "savepoint module is not available in this checkout",
            },
            True,
        )
    getter = getattr(savepoint_mod, "get_savepoint_status", None)
    if not callable(getter):
        return (
            {
                "available": False,
                "status": "unavailable",
                "project": project,
                "error": "savepoint.get_savepoint_status is not defined",
            },
            True,
        )
    cfg_path, machines = resolve_vault_config_path(
        root, config_path=config_path, machines_path=machines_path
    )
    _, loaded_cfg, _ = load_vault_config(
        root, config_path=config_path, machines_path=machines_path
    )
    target: Path | str = project.strip()
    if loaded_cfg and target in loaded_cfg["repos"]:
        target = loaded_cfg["repos"][target]
    sig = inspect.signature(getter)
    kwargs = {}
    candidates = {
        "config_path": cfg_path,
        "vault_path": root,
        "machines_path": machines,
        "brief": bool(brief),
    }
    for key, value in candidates.items():
        if key in sig.parameters:
            kwargs[key] = value
    result = getter(target, **kwargs)
    return result, False


def _call_tool(
    name: str,
    arguments: dict,
    *,
    vault_root: Path,
    config_path: Path | None,
    machines_path: Path | None,
) -> tuple[dict, bool]:
    if name == "brain_search":
        query = arguments.get("query")
        if not isinstance(query, str):
            raise ValueError("query must be a string")
        repo = _require_optional_str(arguments.get("repo"), "repo")
        note_type = _require_optional_str(arguments.get("type"), "type")
        limit = _require_int(arguments.get("limit", 8), "limit")
        check_fresh = _require_bool(arguments.get("check_freshness", True), "check_freshness")
        include_rej = _require_bool(arguments.get("include_rejected", False), "include_rejected")
        return (
            search_vault(
                vault_root,
                query,
                config_path=config_path,
                machines_path=machines_path,
                repo=repo,
                note_type=note_type,
                limit=limit,
                check_freshness=check_fresh,
                include_rejected=include_rej,
            ),
            False,
        )
    if name == "brain_projects":
        check_fresh = _require_bool(arguments.get("check_freshness", False), "check_freshness")
        return (
            list_projects(
                vault_root,
                config_path=config_path,
                machines_path=machines_path,
                check_freshness=check_fresh,
            ),
            False,
        )
    if name == "brain_read_note":
        note_path = arguments.get("path")
        offset = _require_int(arguments.get("offset", 0), "offset")
        max_chars = _require_int(arguments.get("max_chars", 12000), "max_chars")
        return read_note(vault_root, note_path, offset=offset, max_chars=max_chars), False
    if name == "brain_check_sources":
        notes = arguments.get("notes")
        repo = _require_optional_str(arguments.get("repo"), "repo")
        return (
            check_sources(
                vault_root,
                config_path=config_path,
                machines_path=machines_path,
                notes=notes,
                repo=repo,
            ),
            False,
        )
    if name == "brain_savepoint_status":
        project = arguments.get("project")
        brief = _require_bool(arguments.get("brief", True), "brief")
        return savepoint_status(
            vault_root,
            project,
            config_path=config_path,
            machines_path=machines_path,
            brief=brief,
        )
    raise ValueError(f"unknown tool: {name}")


def _write_frame(out_stream, message: dict) -> None:
    raw = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
    out_stream.write(raw)
    out_stream.flush()


def _error_response(req_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _handle_message(
    message: dict,
    *,
    vault_root: Path,
    config_path: Path | None,
    machines_path: Path | None,
) -> dict | None:
    if "id" not in message:
        return None
    req_id = message["id"]
    if message.get("jsonrpc") != "2.0":
        return _error_response(req_id, -32600, "Invalid Request: jsonrpc must be '2.0'")
    method = message.get("method")
    if not isinstance(method, str):
        return _error_response(req_id, -32600, "Invalid Request: method must be a string")
    params = message.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return _error_response(req_id, -32602, "Invalid params: expected object")

    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": version,
                "capabilities": {"tools": {}},
                "serverInfo": dict(SERVER_INFO),
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}
    if method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        try:
            if not isinstance(tool_name, str) or not tool_name:
                raise ValueError("tool name must be a non-empty string")
            if not isinstance(arguments, dict):
                raise ValueError("tool arguments must be an object")
            with contextlib.redirect_stdout(sys.stderr):
                payload, is_error = _call_tool(
                    tool_name,
                    arguments,
                    vault_root=vault_root,
                    config_path=config_path,
                    machines_path=machines_path,
                )
        except Exception as error:  # noqa: BLE001 — keep JSON-RPC loop alive on tool failure
            payload = {"error": str(error)}
            is_error = True
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "isError": is_error,
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(payload, ensure_ascii=False, sort_keys=True),
                    }
                ],
            },
        }
    return _error_response(req_id, -32601, f"Method not found: {method}")


def serve(
    vault_root: Path | str,
    *,
    config_path: Path | str | None = None,
    machines_path: Path | str | None = None,
    in_stream=None,
    out_stream=None,
) -> int:
    """Run the binary newline-delimited JSON-RPC 2.0 MCP server loop until EOF."""
    root = Path(vault_root).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"vault directory is missing or inaccessible: {root}")
    cfg = Path(config_path).expanduser() if config_path is not None else None
    machines = Path(machines_path).expanduser() if machines_path is not None else None
    reader = sys.stdin.buffer if in_stream is None else in_stream
    writer = sys.stdout.buffer if out_stream is None else out_stream

    while True:
        raw_line = reader.readline()
        if not raw_line:
            break
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            message = json.loads(stripped.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            _write_frame(writer, _error_response(None, -32700, f"Parse error: {error}"))
            continue
        if not isinstance(message, dict):
            _write_frame(writer, _error_response(None, -32600, "Invalid Request: expected JSON object"))
            continue
        response = _handle_message(
            message,
            vault_root=root,
            config_path=cfg,
            machines_path=machines,
        )
        if response is not None:
            _write_frame(writer, response)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only stdio JSON-RPC 2.0 MCP server for uzime-brain"
    )
    parser.add_argument("--vault", type=Path, required=True, help="Vault root directory")
    parser.add_argument("--config", type=Path, help="Explicit brain.toml or vault.toml path")
    parser.add_argument("--machines", type=Path, help="Optional machines.toml path for portable vaults")
    args = parser.parse_args(argv)
    try:
        return serve(args.vault, config_path=args.config, machines_path=args.machines)
    except (OSError, ValueError) as error:
        print(f"MCP server failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
