"""Pure-stdlib newline-delimited stdio JSON-RPC 2.0 read-only MCP server for uzime-brain."""

import argparse, contextlib, datetime, json, os, sys
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
_PRODUCT_DIR = str(Path(__file__).resolve().parents[2])
for _p in (_PRODUCT_DIR, _SCRIPTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.scripts._common import (  # noqa: E402
    __version__, _sync_sibling_alias, has_symlink_ancestor, is_iso_date, is_link,
    iter_markdown_notes, parse_frontmatter_checked, resolve_within_root,
)
_sync_sibling_alias("config")
_sync_sibling_alias("savepoint")
_sync_sibling_alias("search")
from core.scripts import config as config_mod  # noqa: E402
from core.scripts.savepoint import get_savepoint_status  # noqa: E402
from core.scripts.search import VaultSearchIndex, _import_sources, load_vault_config, search_vault  # noqa: E402
_sync_sibling_alias("config", config_mod)
_sync_sibling_alias("mcp", sys.modules.get(__name__))

SERVER_INFO = {"name": "uzime-brain", "version": __version__}
SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_LINE_BYTES = 4 * 1024 * 1024
READ_ONLY_ANNOTATIONS = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}


def _tool(name: str, description: str, properties: dict, required: tuple[str, ...] = ()) -> dict:
    schema: dict = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    return {"name": name, "description": description, "inputSchema": schema, "annotations": dict(READ_ONLY_ANNOTATIONS)}


TOOL_DEFINITIONS = [
    _tool("brain_search", "Search vault Markdown notes using in-memory Turkish/code FTS5 with optional top-K live Git freshness.", {
        "query": {"type": "string", "description": "Search query text."},
        "repo": {"type": "string", "description": "Optional repository id filter."},
        "project": {"type": "string", "description": "Optional project/repository id filter (alias alongside repo)."},
        "type": {"type": "string", "description": "Optional note type filter (compiled, project, written, wisdom, savepoint)."},
        "tag": {"type": "string", "description": "Optional single tag filter."},
        "tags": {"type": "array", "items": {"type": "string"}, "description": "Optional list of required tags."},
        "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8},
        "check_freshness": {"type": "boolean", "default": True},
        "include_rejected": {"type": "boolean", "default": False},
        "exclude_superseded": {"type": "boolean", "default": False},
    }, required=("query",)),
    _tool("brain_projects", "List mapped and declared repositories with note counts, wisdom counts, and optional stale counts.", {
        "check_freshness": {"type": "boolean", "default": False},
    }),
    _tool("brain_read_note", "Read a note inside the vault with strict root containment, symlink rejection, and character pagination.", {
        "path": {"type": "string", "description": "Vault-relative note path."},
        "offset": {"type": "integer", "minimum": 0, "default": 0},
        "max_chars": {"type": "integer", "minimum": 1, "maximum": 40000, "default": 12000},
    }, required=("path",)),
    _tool("brain_check_sources", "Run live read-only Git source-change checks on selected vault notes or repository notes.", {
        "notes": {"type": "array", "items": {"type": "string"}, "description": "Optional list of vault-relative note paths to verify."},
        "repo": {"type": "string", "description": "Optional repository id filter."},
    }),
    _tool("brain_savepoint_status", "Inspect live Git state and latest savepoint continuity for a project path or mapped repository id.", {
        "project": {"type": "string", "description": "Project repository path or configured repo id."},
        "brief": {"type": "boolean", "default": True},
    }, required=("project",)),
]
_KNOWN_TOOLS = frozenset(t["name"] for t in TOOL_DEFINITIONS)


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


def _require_tags(tag_val, tags_val) -> list[str] | None:
    combined: list[str] = []
    if tag_val is not None:
        if not isinstance(tag_val, str) or not tag_val.strip():
            raise ValueError("tag must be a non-empty string")
        combined.append(tag_val.strip())
    if tags_val is not None:
        if not isinstance(tags_val, list) or any(not isinstance(t, str) or not t.strip() for t in tags_val):
            raise ValueError("tags must be a list of non-empty strings")
        combined.extend(t.strip() for t in tags_val)
    return combined or None


def _resolve_vault_root(vault_root: Path | str) -> Path:
    raw = Path(vault_root).expanduser()
    if is_link(raw):
        raise ValueError(config_mod.SYMLINK_CONFIG_ERROR)
    root = raw.resolve()
    if not root.is_dir():
        raise ValueError(f"vault directory is missing or inaccessible: {root}")
    return root


def resolve_vault_note(vault_root: Path, raw_path: str) -> tuple[Path, str]:
    root = _resolve_vault_root(vault_root)
    resolved = resolve_within_root(root, raw_path)
    rel_parts = resolved.relative_to(root).parts
    if any(part.startswith(".") for part in rel_parts):
        raise ValueError("hidden files and directories are not permitted")
    if resolved.suffix.lower() not in (".md", ".base"):
        raise ValueError("only Markdown (.md) and Obsidian base (.base) vault notes can be read")
    if is_link(resolved):
        raise ValueError("symlinked notes and directories are not permitted")
    if not os.path.lexists(resolved):
        raise ValueError(f"note not found: {raw_path}")
    if not resolved.is_file():
        raise ValueError(f"path is not a regular file: {raw_path}")
    return resolved, resolved.relative_to(root).as_posix()


def read_note(vault_root: Path | str, path: str, *, offset: int = 0, max_chars: int = 12000) -> dict:
    root = _resolve_vault_root(vault_root)
    if (off := _require_int(offset, "offset")) < 0:
        raise ValueError("offset must be >= 0")
    clamped_max = max(1, min(40000, _require_int(max_chars, "max_chars")))
    resolved, rel_path = resolve_vault_note(root, path)
    text = resolved.read_text(encoding="utf-8-sig")
    chunk = text[off:off + clamped_max]
    return {"path": rel_path, "offset": off, "total_chars": len(text), "truncated": (off + len(chunk)) < len(text), "content": chunk}


def _safe_dir_markdown(folder: Path, stop_root: Path) -> list[Path]:
    if not folder.exists() or is_link(folder) or has_symlink_ancestor(folder, stop_root) or not folder.is_dir():
        return []
    return [p for p in iter_markdown_notes(folder)
            if not is_link(p) and not has_symlink_ancestor(p, stop_root) and p.resolve().is_relative_to(stop_root)]


def _extract_note_meta(note_path: Path) -> tuple[dict | None, str | None, list[str]]:
    try:
        text = note_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as err:
        return None, str(err), []
    meta, fm_err = parse_frontmatter_checked(text)
    if fm_err is not None or not isinstance(meta, dict):
        return None, fm_err or "invalid frontmatter", []
    repos = [s.strip()] if isinstance(s := meta.get("repo"), str) and s.strip() else []
    if isinstance(raw_sources := meta.get("sources"), list):
        repos.extend(er.strip() for e in raw_sources if isinstance(e, dict) and isinstance(er := e.get("repo"), str) and er.strip())
    return meta, None, list(dict.fromkeys(repos))


def list_projects(vault_root: Path | str, *, config_path: Path | str | None = None,
                  machines_path: Path | str | None = None, check_freshness: bool = False,
                  index: VaultSearchIndex | None = None) -> dict:
    root = _resolve_vault_root(vault_root)
    cfg_path, loaded_cfg, cfg_error = load_vault_config(root, config_path=config_path, machines_path=machines_path)
    owns_index = index is None
    active_index = VaultSearchIndex(root) if owns_index else index
    try:
        return active_index.summarize_projects(
            loaded_cfg=loaded_cfg, cfg_path=cfg_path, cfg_error=cfg_error, check_freshness=check_freshness
        )
    finally:
        if owns_index:
            active_index.close()


def _note_matches_repo(note_path: Path, repo_id: str, projects_dir: Path) -> bool:
    meta, fm_error, explicit = _extract_note_meta(note_path)
    if fm_error is None and meta is not None and explicit:
        return repo_id in explicit
    return note_path.is_relative_to(projects_dir / repo_id)


def check_sources(vault_root: Path | str, *, config_path: Path | str | None = None,
                  machines_path: Path | str | None = None, notes: list[str] | None = None,
                  repo: str | None = None) -> dict:
    root = _resolve_vault_root(vault_root)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    if (sources_mod := _import_sources()) is None:
        return {"checked_at": now, "state": "unavailable_without_pyyaml", "results": [], "skipped": [],
                "summary": {"total": 0, "no_tracked_source_change_detected": 0, "review_needed": 0, "cannot_verify": 0, "skipped": 0}}
    _, loaded_cfg, cfg_error = load_vault_config(root, config_path=config_path, machines_path=machines_path)
    if loaded_cfg is None:
        raise ValueError(cfg_error or "no brain.toml or vault.toml found in vault")
    if repo is not None and repo not in (set(loaded_cfg["repos"]) | set(loaded_cfg.get("declared_repos", {}))):
        raise ValueError(f"repository id {repo!r} is not configured")

    projects_dir, selected, seen = root / "projects", [], set()
    if notes is not None:
        if not isinstance(notes, list):
            raise ValueError("notes must be a list of vault-relative paths")
        for raw_item in notes:
            resolved, _ = resolve_vault_note(root, raw_item)
            if resolved not in seen:
                seen.add(resolved)
                selected.append(resolved)
    else:
        for folder in (projects_dir, root / "wisdom"):
            for note in _safe_dir_markdown(folder, root):
                if note not in seen:
                    seen.add(note)
                    selected.append(note)
    if repo is not None:
        selected = [n for n in selected if _note_matches_repo(n, repo, projects_dir)]

    repo_cache, results, skipped = {}, [], []
    for note in selected:
        res, skip = sources_mod.check_note(loaded_cfg, note, repo_cache=repo_cache)
        results.append(res) if res is not None else (skipped.append(skip) if skip is not None else None)
    sources_mod.finalize_repo_cache(repo_cache, results)
    return {
        "checked_at": now, "results": results, "skipped": skipped,
        "summary": {
            "total": len(results),
            "no_tracked_source_change_detected": sum(1 for r in results if r["state"] == "no_tracked_source_change_detected"),
            "review_needed": sum(1 for r in results if r["state"] == "review_needed"),
            "cannot_verify": sum(1 for r in results if r["state"] == "cannot_verify"),
            "skipped": len(skipped),
        },
    }


def savepoint_status(vault_root: Path | str, project: str, *, config_path: Path | str | None = None,
                     machines_path: Path | str | None = None, brief: bool = True) -> tuple[dict, bool]:
    if not isinstance(project, str) or not project.strip():
        raise ValueError("project must be a non-empty repository path or repo id")
    root = _resolve_vault_root(vault_root)
    cfg_path, loaded_cfg, cfg_error = load_vault_config(root, config_path=config_path, machines_path=machines_path)
    if cfg_error is not None:
        raise ValueError(cfg_error)
    target_key = project.strip()
    target: Path | str = target_key
    if loaded_cfg:
        if target_key in loaded_cfg["repos"]:
            target = loaded_cfg["repos"][target_key]
        elif target_key in loaded_cfg.get("unmapped_repos", []):
            raise ValueError(f"repository {target_key!r} is declared in brain.toml but not mapped on this machine")
    machines = loaded_cfg.get("machines_path") if loaded_cfg is not None else (Path(machines_path).expanduser() if machines_path is not None else None)
    return get_savepoint_status(target, config_path=cfg_path, vault_path=root, machines_path=machines, brief=bool(brief)), False


def _call_tool(name: str, args: dict, *, vault_root: Path, config_path: Path | None,
               machines_path: Path | None, index: VaultSearchIndex | None = None) -> tuple[dict, bool]:
    if name == "brain_search":
        if not isinstance(query := args.get("query"), str):
            raise ValueError("query must be a string")
        return search_vault(
            vault_root, query, config_path=config_path, machines_path=machines_path,
            repo=_require_optional_str(args.get("repo"), "repo"),
            project=_require_optional_str(args.get("project"), "project"),
            note_type=_require_optional_str(args.get("type"), "type"),
            tags=_require_tags(args.get("tag"), args.get("tags")),
            limit=_require_int(args.get("limit", 8), "limit"),
            check_freshness=_require_bool(args.get("check_freshness", True), "check_freshness"),
            include_rejected=_require_bool(args.get("include_rejected", False), "include_rejected"),
            exclude_superseded=_require_bool(args.get("exclude_superseded", False), "exclude_superseded"),
            index=index), False
    if name == "brain_projects":
        return list_projects(vault_root, config_path=config_path, machines_path=machines_path,
                             check_freshness=_require_bool(args.get("check_freshness", False), "check_freshness"),
                             index=index), False
    if name == "brain_read_note":
        return read_note(vault_root, args.get("path"), offset=_require_int(args.get("offset", 0), "offset"),
                         max_chars=_require_int(args.get("max_chars", 12000), "max_chars")), False
    if name == "brain_check_sources":
        return check_sources(vault_root, config_path=config_path, machines_path=machines_path,
                             notes=args.get("notes"), repo=_require_optional_str(args.get("repo"), "repo")), False
    if name == "brain_savepoint_status":
        return savepoint_status(vault_root, args.get("project"), config_path=config_path,
                                machines_path=machines_path, brief=_require_bool(args.get("brief", True), "brief"))
    raise ValueError(f"unknown tool: {name}")


def _write_frame(out_stream, message: dict) -> None:
    out_stream.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8", errors="replace") + b"\n")
    out_stream.flush()


def _error_response(req_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _handle_message(message: dict, *, vault_root: Path, config_path: Path | None,
                    machines_path: Path | None, index: VaultSearchIndex | None = None) -> dict | None:
    if "id" not in message:
        return None
    req_id = message["id"]
    if isinstance(req_id, bool) or not isinstance(req_id, (str, int)):
        return _error_response(None, -32600, "Invalid Request: id must be a string or integer")
    if message.get("jsonrpc") != "2.0":
        return _error_response(req_id, -32600, "Invalid Request: jsonrpc must be '2.0'")
    if not isinstance(method := message.get("method"), str):
        return _error_response(req_id, -32600, "Invalid Request: method must be a string")
    params = {} if message.get("params") is None else message.get("params")
    if not isinstance(params, dict):
        return _error_response(req_id, -32602, "Invalid params: expected object")

    if method == "initialize":
        version = req_v if (req_v := params.get("protocolVersion")) in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        return {"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": dict(SERVER_INFO)}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}
    if method == "tools/call":
        if any(k not in ("name", "arguments", "_meta") for k in params):
            return _error_response(req_id, -32602, "Invalid params: unexpected tools/call fields")
        tool_name, raw_args = params.get("name"), params.get("arguments")
        if not isinstance(tool_name, str) or not tool_name.strip():
            return _error_response(req_id, -32602, "Invalid params: tool name must be a non-empty string")
        if raw_args is not None and not isinstance(raw_args, dict):
            return _error_response(req_id, -32602, "Invalid params: tool arguments must be an object")
        if tool_name not in _KNOWN_TOOLS:
            return _error_response(req_id, -32602, f"Invalid params: unknown tool: {tool_name}")
        arguments = {} if raw_args is None else raw_args
        try:
            with contextlib.redirect_stdout(sys.stderr):
                payload, is_error = _call_tool(tool_name, arguments, vault_root=vault_root,
                                               config_path=config_path, machines_path=machines_path, index=index)
        except Exception as error:  # noqa: BLE001 — keep JSON-RPC loop alive on tool failure
            payload, is_error = {"error": str(error)}, True
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "isError": is_error, "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, sort_keys=True)}]}}
    return _error_response(req_id, -32601, f"Method not found: {method}")


def serve(vault_root: Path | str, *, config_path: Path | str | None = None,
          machines_path: Path | str | None = None, in_stream=None, out_stream=None) -> int:
    root = _resolve_vault_root(vault_root)
    cfg = Path(config_path).expanduser() if config_path is not None else None
    machines = Path(machines_path).expanduser() if machines_path is not None else None
    reader = sys.stdin.buffer if in_stream is None else in_stream
    writer = sys.stdout.buffer if out_stream is None else out_stream
    index = VaultSearchIndex(root)
    try:
        while raw_line := reader.readline(MAX_LINE_BYTES + 1):
            if len(raw_line) > MAX_LINE_BYTES:
                if not raw_line.endswith(b"\n"):
                    while (chunk := reader.readline(65536)) and not chunk.endswith(b"\n"):
                        pass
                _write_frame(writer, _error_response(None, -32600, "Invalid Request: frame exceeds 4 MiB limit"))
                continue
            if not (stripped := raw_line.strip()):
                continue
            try:
                message = json.loads(stripped.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                _write_frame(writer, _error_response(None, -32700, f"Parse error: {error}"))
                continue
            if not isinstance(message, dict):
                _write_frame(writer, _error_response(None, -32600, "Invalid Request: expected JSON object"))
                continue
            if (response := _handle_message(message, vault_root=root, config_path=cfg, machines_path=machines, index=index)) is not None:
                _write_frame(writer, response)
    finally:
        index.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stderr, "reconfigure"):
        with contextlib.suppress(OSError, ValueError):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Read-only stdio JSON-RPC 2.0 MCP server for uzime-brain")
    parser.add_argument("--vault", default=None, help="Vault root directory (auto-discovered when omitted)")
    parser.add_argument("--config", default=None, help="Explicit brain.toml or vault.toml path")
    parser.add_argument("--machines", default=None, help="Optional machines.toml path for portable vaults")
    args = parser.parse_args(argv)
    try:
        ctx = config_mod.resolve_runtime_context(
            vault=args.vault, config=args.config, machines=args.machines, cwd=Path.cwd()
        )
        if ctx["config_error"] is not None and (
            config_mod.has_explicit_override(vault=args.vault, config=args.config, machines=args.machines)
            or ctx["config_error"] == config_mod.SYMLINK_CONFIG_ERROR
        ):
            raise ValueError(ctx["config_error"])
        if ctx["vault_root"] is None:
            raise ValueError(
                ctx["config_error"]
                or "no Brain vault configured; pass --vault <dir> or configure default_vault in ~/.config/uzime-brain/machines.toml"
            )
        return serve(ctx["vault_root"],
                     config_path=ctx["config_path"] if ctx["config_path"] is not None else args.config,
                     machines_path=ctx["machines_path"] if ctx["machines_path"] is not None else args.machines)
    except (OSError, ValueError) as error:
        print(f"MCP server failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
