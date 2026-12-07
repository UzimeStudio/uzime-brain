"""In-memory SQLite FTS5 vault search with Turkish folding and top-K Git freshness."""

import argparse
import datetime
import inspect
import json
import re
import sqlite3
import subprocess
import sys
import unicodedata
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlparse

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import (  # noqa: E402
    SKIP_DIRS,
    has_symlink_ancestor,
    is_link,
    iter_markdown_notes,
    parse_frontmatter as _strict_parse_frontmatter,
    split_frontmatter_raw,
)
import config as config_mod  # noqa: E402

_TURKISH_MAP = str.maketrans(
    {
        "İ": "i",
        "I": "i",
        "ı": "i",
        "Ğ": "g",
        "ğ": "g",
        "Ş": "s",
        "ş": "s",
        "Ç": "c",
        "ç": "c",
        "Ö": "o",
        "ö": "o",
        "Ü": "u",
        "ü": "u",
    }
)
_HEADING_RE = re.compile(r"^#{1,6}[ \t]+(.+?)(?:[ \t]+#+[ \t]*)?$")
_FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_KEY_VAL_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(?:[ \t]+(.*)|[ \t]*)$")
_TOKEN_RE = re.compile(r"[^\s\"'()]+")

_FTS_SCHEMA = """
CREATE VIRTUAL TABLE notes_fts USING fts5(
    path UNINDEXED, repo UNINDEXED, note_type UNINDEXED,
    title_raw UNINDEXED, validity UNINDEXED,
    title_fold, aliases_fold, headings_fold, tags_fold, paths_fold, body_fold,
    tokenize = 'unicode61 remove_diacritics 0'
);
"""
# Weights align with table column order:
# 5 UNINDEXED (0.0), title_fold=10.0, aliases_fold=8.0,
# headings_fold=4.0, tags_fold=3.0, paths_fold=6.0, body_fold=1.0
_BM25_EXPR = "bm25(notes_fts, 0.0, 0.0, 0.0, 0.0, 0.0, 10.0, 8.0, 4.0, 3.0, 6.0, 1.0)"
_FRESHNESS_TYPES = frozenset({"compiled", "project"})


def turkish_fold(text: str) -> str:
    """Fold Turkish dotted/dotless letters and diacritics to ASCII-friendly lowercase."""
    if not text:
        return ""
    mapped = text.translate(_TURKISH_MAP).lower()
    decomposed = unicodedata.normalize("NFKD", mapped)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _strip_yaml_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for index, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            continue
        if in_single:
            if ch == "'":
                in_single = False
            continue
        if ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        elif ch == "#" and (index == 0 or line[index - 1] in (" ", "\t")):
            return line[:index].rstrip(" \t")
    return line.rstrip(" \t")


_YAML_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "b": "\b",
    "f": "\f",
    "0": "\0",
    " ": " ",
}


def _unescape_double_quoted(value: str) -> str:
    try:
        decoded = json.loads(value)
        if isinstance(decoded, str):
            return decoded
    except json.JSONDecodeError:
        pass
    return re.sub(r"\\(.)", lambda m: _YAML_ESCAPES.get(m.group(1), m.group(0)), value[1:-1])


def _parse_scalar(raw: str):
    value = raw.strip()
    if not value or value in ("null", "Null", "NULL", "~"):
        return None
    if value in ("true", "True", "TRUE"):
        return True
    if value in ("false", "False", "FALSE"):
        return False
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        return value[1:-1].replace("''", "'")
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return _unescape_double_quoted(value)
    if value.startswith("[") and value.endswith("]"):
        return _parse_flow_list(value[1:-1])
    return value


def _parse_flow_list(inner: str) -> list:
    if not inner.strip():
        return []
    items = []
    buf = []
    in_single = False
    in_double = False
    escaped = False
    for ch in inner:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if in_double:
            buf.append(ch)
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            continue
        if in_single:
            buf.append(ch)
            if ch == "'":
                in_single = False
            continue
        if ch == "'":
            in_single = True
            buf.append(ch)
        elif ch == '"':
            in_double = True
            buf.append(ch)
        elif ch == ",":
            token = "".join(buf).strip()
            if token:
                items.append(_parse_scalar(token))
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        items.append(_parse_scalar(tail))
    return items


def _parse_yaml_fallback_checked(raw_yaml: str) -> tuple[dict, str | None]:
    """Parse common flat, list, and list-of-mapping frontmatter and detect duplicate keys."""
    data: dict = {}
    error: str | None = None
    current_key: str | None = None
    current_item: dict | None = None
    current_subkey: str | None = None
    item_indent = -1

    for raw_line in raw_yaml.splitlines():
        cleaned = _strip_yaml_comment(raw_line.rstrip("\r\n"))
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        stripped = cleaned.lstrip(" ")

        if stripped.startswith("- ") or stripped == "-":
            after = stripped[2:].strip() if len(stripped) > 1 else ""
            if current_item is not None and current_subkey is not None and indent > item_indent:
                target = current_item.get(current_subkey)
                if isinstance(target, list) and after:
                    target.append(_parse_scalar(after))
                continue
            if current_key is not None:
                seq = data.setdefault(current_key, [])
                if not isinstance(seq, list):
                    continue
                kv_match = _KEY_VAL_RE.match(after) if after and after[0] not in ("'", '"', "[") else None
                if kv_match:
                    sub_key, sub_val = kv_match.group(1), kv_match.group(2)
                    entry: dict = {}
                    if sub_val is None or not sub_val.strip():
                        entry[sub_key] = []
                        current_subkey = sub_key
                    else:
                        entry[sub_key] = _parse_scalar(sub_val)
                        current_subkey = None
                    seq.append(entry)
                    current_item = entry
                    item_indent = indent
                else:
                    current_item = None
                    current_subkey = None
                    if after:
                        seq.append(_parse_scalar(after))
                continue

        kv_match = _KEY_VAL_RE.match(stripped)
        if not kv_match:
            continue
        key, val = kv_match.group(1), kv_match.group(2)
        if indent > 0 and current_item is not None and indent > item_indent:
            if key in current_item and error is None:
                error = "frontmatter keys must be unique strings"
            if val is None or not val.strip():
                current_item[key] = []
                current_subkey = key
            else:
                current_item[key] = _parse_scalar(val)
                current_subkey = None
            continue
        if indent == 0:
            current_item = None
            current_subkey = None
            if key in data and error is None:
                error = "frontmatter keys must be unique strings"
            if val is None or not val.strip():
                data[key] = []
                current_key = key
            else:
                data[key] = _parse_scalar(val)
                current_key = None
    return data, error


def _parse_yaml_fallback(raw_yaml: str) -> dict:
    """Parse common flat, list, and list-of-mapping frontmatter without PyYAML."""
    return _parse_yaml_fallback_checked(raw_yaml)[0]


def parse_note_frontmatter_checked(text: str) -> tuple[dict, str, str | None]:
    """Return `(frontmatter_dict, body, error_or_none)` enforcing unique keys and raw SHA strings."""
    try:
        raw_yaml, body, _ = split_frontmatter_raw(text, strict=True)
    except ValueError as err:
        return {}, text, str(err)
    if raw_yaml is None:
        return {}, body, None
    try:
        import yaml
    except ImportError:
        parsed_fb, fb_error = _parse_yaml_fallback_checked(raw_yaml)
        return parsed_fb, body, fb_error
    try:
        parsed = _strict_parse_frontmatter(raw_yaml, raw_string_keys=("source_commit", "commit"))
        return parsed, body, None
    except (yaml.YAMLError, ValueError) as err:
        parsed_fb, _ = _parse_yaml_fallback_checked(raw_yaml)
        return parsed_fb, body, str(err)


def parse_note_frontmatter(text: str) -> tuple[dict, str]:
    """Return `(frontmatter_dict, markdown_body)` using strict unique-key PyYAML when installed."""
    meta, body, _ = parse_note_frontmatter_checked(text)
    return meta, body


def _as_str(value) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    text = str(value).strip()
    return text or None


def _as_str_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        item = value.strip()
        return [item] if item else []
    if isinstance(value, list):
        out = []
        for entry in value:
            text = _as_str(entry)
            if text:
                out.append(text)
        return out
    return []


def _unique_ordered(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def extract_headings(body: str) -> list[str]:
    """Extract Markdown ATX headings outside fenced code blocks."""
    headings: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    for line in body.splitlines():
        fence = _FENCE_RE.match(line)
        if fence:
            marker = fence.group(1)
            if fence_char is None:
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and not line[fence.end() :].strip():
                fence_char = None
                fence_len = 0
                continue
        if fence_char is not None:
            continue
        match = _HEADING_RE.match(line)
        if match:
            headings.append(match.group(1).strip())
    return headings


def _build_doc(vault_root: Path, note_path: Path) -> dict | None:
    try:
        text = note_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None
    meta, body, fm_error = parse_note_frontmatter_checked(text)
    headings = extract_headings(body)
    rel_path = note_path.relative_to(vault_root).as_posix()

    repos: list[str] = []
    paths: list[str] = []
    single_repo = _as_str(meta.get("repo"))
    if single_repo:
        repos.append(single_repo)
    paths.extend(_as_str_list(meta.get("source_paths")))

    raw_sources = meta.get("sources")
    if isinstance(raw_sources, list):
        for entry in raw_sources:
            if not isinstance(entry, dict):
                continue
            entry_repo = _as_str(entry.get("repo"))
            if entry_repo:
                repos.append(entry_repo)
            paths.extend(_as_str_list(entry.get("paths")))

    repos = _unique_ordered(repos)
    paths = _unique_ordered(paths)
    title = _as_str(meta.get("title")) or (headings[0] if headings else note_path.stem)
    note_type = _as_str(meta.get("type"))
    validity = _as_str(meta.get("validity")) or "current"
    aliases = _as_str_list(meta.get("aliases"))
    tags = _as_str_list(meta.get("tags"))
    review_at = _as_str(meta.get("review_at"))
    supersedes_raw = meta.get("supersedes")
    supersedes = _as_str_list(supersedes_raw) if isinstance(supersedes_raw, list) else _as_str(supersedes_raw)

    return {
        "abs_path": note_path,
        "rel_path": rel_path,
        "title": title,
        "type": note_type,
        "repo": repos[0] if repos else None,
        "repos": repos,
        "aliases": aliases,
        "tags": tags,
        "source_paths": paths,
        "headings": headings,
        "validity": validity,
        "review_at": review_at,
        "supersedes": supersedes,
        "body": body,
        "frontmatter_error": fm_error,
    }


def iter_safe_vault_notes(vault_root: Path) -> list[Path]:
    """Return sorted non-symlink `.md` files strictly inside `vault_root`."""
    notes: list[Path] = []
    for path in iter_markdown_notes(vault_root):
        if is_link(path) or has_symlink_ancestor(path, vault_root):
            continue
        try:
            if not path.resolve().is_relative_to(vault_root):
                continue
        except OSError:
            continue
        notes.append(path)
    return notes


def safe_fts_tokens(query: str) -> list[str]:
    """Tokenize and fold a user query into safe quoted FTS5 literals."""
    folded = turkish_fold(query)
    raw_tokens = _TOKEN_RE.findall(folded)
    return [tok for tok in raw_tokens if any(ch.isalnum() for ch in tok)]


def _quote_fts(token: str) -> str:
    return '"' + token.replace('"', '""') + '"'


def _make_snippet(doc: dict, tokens: list[str], max_chars: int = 220) -> str:
    body = doc["body"].strip()
    if not body:
        return doc["title"][:max_chars]
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if tokens:
        for line in lines:
            folded = turkish_fold(line)
            if any(tok in folded for tok in tokens):
                return line[:max_chars] + ("..." if len(line) > max_chars else "")
    joined = " ".join(lines[:3])
    return joined[:max_chars] + ("..." if len(joined) > max_chars else "")


def resolve_vault_config_path(
    vault_root: Path,
    *,
    config_path: Path | str | None = None,
    machines_path: Path | str | None = None,
) -> tuple[Path | None, Path | None]:
    """Locate `brain.toml` or `vault.toml` cleanly across v1 and v2 `config.py`."""
    machines = Path(machines_path).expanduser() if machines_path is not None else None
    if config_path is not None:
        return Path(config_path).expanduser(), machines
    resolver = getattr(config_mod, "resolve_vault_config", None)
    if callable(resolver):
        try:
            resolved_cfg, resolved_machines = resolver(vault_root, machines_path=machines)
            return resolved_cfg, resolved_machines
        except (OSError, ValueError, TypeError):
            pass
    for filename in ("brain.toml", "vault.toml"):
        candidate = vault_root / filename
        if candidate.is_file() and not is_link(candidate):
            return candidate, machines
    return None, machines


def load_vault_config(
    vault_root: Path,
    *,
    config_path: Path | str | None = None,
    machines_path: Path | str | None = None,
) -> tuple[Path | None, dict | None, str | None]:
    """Load vault configuration supporting both v1 and v2 `load_config` signatures."""
    cfg_path, machines = resolve_vault_config_path(
        vault_root, config_path=config_path, machines_path=machines_path
    )
    if cfg_path is None:
        return None, None, None
    if is_link(cfg_path):
        return cfg_path, None, "symlinked config file is not permitted"
    if not cfg_path.is_file():
        return cfg_path, None, None
    try:
        sig = inspect.signature(config_mod.load_config)
        if "machines_path" in sig.parameters:
            loaded = config_mod.load_config(cfg_path, machines_path=machines)
        else:
            loaded = config_mod.load_config(cfg_path)
    except (OSError, ValueError) as error:
        return cfg_path, None, str(error)
    return cfg_path, loaded, None


def _import_sources():
    try:
        import yaml  # noqa: F401
    except ImportError:
        return None
    try:
        import sources
    except ImportError:
        return None
    return sources


def _format_freshness(result: dict) -> dict:
    payload = {
        "state": result["state"],
        "reasons": list(result.get("reasons", [])),
        "verified_on": result.get("verified_on"),
        "affected_paths": list(result.get("affected_paths", [])),
    }
    if "head" in result:
        payload["head"] = result["head"]
    if "repos" in result:
        payload["repos"] = list(result["repos"])
    if "sources" in result:
        payload["sources"] = result["sources"]
    return payload


def enrich_top_k_freshness(
    hits: list[tuple[dict, dict]],
    vault_root: Path,
    *,
    check_freshness: bool = True,
    config_path: Path | str | None = None,
    machines_path: Path | str | None = None,
) -> None:
    """Populate `freshness` on returned top-K result dicts in place."""
    if not hits:
        return
    needs_check = [
        pair
        for pair in hits
        if pair[0]["type"] in _FRESHNESS_TYPES or pair[0].get("frontmatter_error") is not None
    ]
    for doc, item in hits:
        if doc["type"] not in _FRESHNESS_TYPES and doc.get("frontmatter_error") is None:
            item["freshness"] = {"state": "not_applicable"}
        elif not check_freshness:
            item["freshness"] = {"state": "skipped"}
    if not check_freshness or not needs_check:
        return

    sources_mod = _import_sources()
    if sources_mod is None:
        for doc, item in needs_check:
            fm_err = doc.get("frontmatter_error")
            if fm_err is not None:
                item["freshness"] = {"state": "cannot_verify", "reasons": [fm_err]}
            else:
                item["freshness"] = {"state": "unavailable_without_pyyaml"}
        return

    cfg_path, loaded_cfg, cfg_error = load_vault_config(
        vault_root, config_path=config_path, machines_path=machines_path
    )
    if loaded_cfg is None:
        for doc, item in needs_check:
            fm_err = doc.get("frontmatter_error")
            if fm_err is not None:
                item["freshness"] = {"state": "cannot_verify", "reasons": [fm_err]}
            elif cfg_error is not None:
                item["freshness"] = {"state": "cannot_verify", "reasons": [cfg_error]}
            else:
                item["freshness"] = {"state": "unconfigured"}
        return

    repo_cache: dict = {}
    pending: list[tuple[dict, dict]] = []
    for doc, item in needs_check:
        result, skipped = sources_mod.check_note(loaded_cfg, doc["abs_path"], repo_cache=repo_cache)
        if result is None:
            reason = skipped.get("reason", "") if isinstance(skipped, dict) else ""
            entry = {"state": "not_applicable"}
            if reason:
                entry["reason"] = reason
            item["freshness"] = entry
        else:
            pending.append((item, result))
    if pending:
        sources_mod.finalize_repo_cache(repo_cache, [res for _, res in pending])
        for item, res in pending:
            item["freshness"] = _format_freshness(res)


def _matches_filters(
    doc: dict,
    *,
    repo: str | None,
    note_type: str | None,
    include_rejected: bool,
) -> bool:
    if not include_rejected and doc["validity"] == "rejected":
        return False
    if repo is not None and repo not in doc["repos"]:
        return False
    if note_type is not None and doc["type"] != note_type:
        return False
    return True


def _doc_to_hit(doc: dict, *, score: float, snippet: str) -> dict:
    return {
        "path": doc["rel_path"],
        "title": doc["title"],
        "type": doc["type"],
        "repo": doc["repo"],
        "repos": list(doc["repos"]),
        "validity": doc["validity"],
        "review_at": doc["review_at"],
        "supersedes": doc["supersedes"],
        "aliases": list(doc["aliases"]),
        "tags": list(doc["tags"]),
        "source_paths": list(doc["source_paths"]),
        "score": round(score, 6),
        "snippet": snippet,
    }


def _search_qmd(
    vault_root: Path,
    query: str,
    *,
    repo: str | None,
    note_type: str | None,
    limit: int,
    include_rejected: bool,
) -> tuple[list[tuple[dict, dict]], int, int]:
    try:
        proc = subprocess.run(
            ["qmd", "query", "--json", "--", query],
            cwd=str(vault_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except FileNotFoundError as error:
        raise RuntimeError("qmd backend requested, but 'qmd' was not found on PATH") from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("qmd query timed out after 30 seconds") from error
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
        raise RuntimeError(f"qmd query failed: {detail}")
    try:
        raw_payload = json.loads(proc.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"qmd returned invalid JSON: {error}") from error

    entries = raw_payload if isinstance(raw_payload, list) else raw_payload.get("results", [])
    if not isinstance(entries, list):
        raise RuntimeError("qmd JSON output must be a list or an object with a 'results' list")

    tokens = safe_fts_tokens(query)
    matched: list[tuple[dict, dict]] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        raw_path = entry.get("path") or entry.get("file") or entry.get("uri")
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        raw_str = raw_path.strip()
        if "\0" in raw_str:
            continue
        if raw_str.startswith("file://"):
            parsed_uri = urlparse(raw_str)
            if parsed_uri.netloc.lower() not in ("", "localhost"):
                continue
            raw_str = unquote(parsed_uri.path)
            if len(raw_str) >= 3 and raw_str[0] == "/" and raw_str[2] == ":":
                raw_str = raw_str[1:]
        if ".." in PurePosixPath(raw_str.replace("\\", "/")).parts:
            continue
        candidate = Path(raw_str)
        if not candidate.is_absolute():
            candidate = vault_root / candidate
        if is_link(candidate) or has_symlink_ancestor(candidate, vault_root):
            continue
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if not resolved.is_relative_to(vault_root) or not resolved.is_file():
            continue
        if resolved.suffix.lower() != ".md":
            continue
        rel_obj = resolved.relative_to(vault_root)
        if any(part.startswith(".") or part in SKIP_DIRS for part in rel_obj.parts):
            continue
        rel = rel_obj.as_posix()
        if rel in seen:
            continue
        seen.add(rel)
        doc = _build_doc(vault_root, resolved)
        if doc is None or not _matches_filters(
            doc, repo=repo, note_type=note_type, include_rejected=include_rejected
        ):
            continue
        raw_score = entry.get("score", 0.0)
        score = float(raw_score) if isinstance(raw_score, (int, float)) else 0.0
        snippet = entry.get("snippet") if isinstance(entry.get("snippet"), str) else _make_snippet(doc, tokens)
        matched.append((doc, _doc_to_hit(doc, score=score, snippet=snippet)))
    return matched[:limit], len(entries), len(matched)


def search_vault(
    vault_root: Path | str,
    query: str,
    *,
    config_path: Path | str | None = None,
    machines_path: Path | str | None = None,
    repo: str | None = None,
    note_type: str | None = None,
    limit: int = 8,
    check_freshness: bool = True,
    include_rejected: bool = False,
    backend: str = "fts5",
) -> dict:
    """Search Markdown notes inside `vault_root` and enrich top-K hits with Git freshness."""
    root = Path(vault_root).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"vault directory is missing or inaccessible: {root}")
    if backend not in ("fts5", "qmd"):
        raise ValueError(f"unsupported search backend: {backend!r} (expected 'fts5' or 'qmd')")
    if isinstance(limit, bool):
        raise ValueError("limit must be an integer")
    clamped_limit = max(1, min(50, int(limit)))
    folded_query = turkish_fold(query)

    if backend == "qmd":
        top_pairs, total_indexed, total_matches = _search_qmd(
            root,
            query,
            repo=repo,
            note_type=note_type,
            limit=clamped_limit,
            include_rejected=include_rejected,
        )
        match_mode = "qmd"
    else:
        tokens = safe_fts_tokens(query)
        note_paths = iter_safe_vault_notes(root)
        docs_by_path: dict[str, dict] = {}
        rows: list[tuple] = []
        for path in note_paths:
            doc = _build_doc(root, path)
            if doc is None:
                continue
            docs_by_path[doc["rel_path"]] = doc
            rows.append(
                (
                    doc["rel_path"],
                    ",".join(doc["repos"]),
                    doc["type"] or "",
                    doc["title"],
                    doc["validity"],
                    turkish_fold(doc["title"]),
                    turkish_fold(" ".join(doc["aliases"])),
                    turkish_fold("\n".join(doc["headings"])),
                    turkish_fold(" ".join(doc["tags"])),
                    turkish_fold(" ".join(doc["source_paths"])),
                    turkish_fold(doc["body"]),
                )
            )
        total_indexed = len(docs_by_path)
        if not tokens:
            top_pairs = []
            total_matches = 0
            match_mode = "empty"
        else:
            quoted = [_quote_fts(tok) for tok in tokens]
            conn = sqlite3.connect(":memory:")
            try:
                conn.execute(_FTS_SCHEMA)
                conn.executemany(
                    "INSERT INTO notes_fts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )

                def _run_fts(expr: str) -> list[tuple[dict, float]]:
                    try:
                        cur = conn.execute(
                            f"SELECT path, {_BM25_EXPR} AS rank FROM notes_fts "
                            "WHERE notes_fts MATCH ? ORDER BY rank ASC, path ASC",
                            (expr,),
                        )
                    except sqlite3.OperationalError:
                        return []
                    filtered: list[tuple[dict, float]] = []
                    for rel_path, rank in cur.fetchall():
                        doc = docs_by_path[rel_path]
                        if _matches_filters(
                            doc, repo=repo, note_type=note_type, include_rejected=include_rejected
                        ):
                            filtered.append((doc, -float(rank)))
                    return filtered

                and_hits = _run_fts(" AND ".join(quoted))
                if and_hits or len(quoted) == 1:
                    matched_docs = and_hits
                    match_mode = "and"
                else:
                    matched_docs = _run_fts(" OR ".join(quoted))
                    match_mode = "or_fallback"
            finally:
                conn.close()
            total_matches = len(matched_docs)
            top_pairs = [
                (doc, _doc_to_hit(doc, score=score, snippet=_make_snippet(doc, tokens)))
                for doc, score in matched_docs[:clamped_limit]
            ]

    enrich_top_k_freshness(
        top_pairs,
        root,
        check_freshness=check_freshness,
        config_path=config_path,
        machines_path=machines_path,
    )
    return {
        "query": query,
        "folded_query": folded_query,
        "backend": backend,
        "match_mode": match_mode,
        "vault": str(root),
        "total_indexed": total_indexed,
        "total_matches": total_matches,
        "limit": clamped_limit,
        "filters": {
            "repo": repo,
            "type": note_type,
            "include_rejected": include_rejected,
        },
        "results": [item for _, item in top_pairs],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Search Brain vault Markdown notes with in-memory Turkish FTS5 and live top-K Git freshness"
    )
    parser.add_argument("query", nargs="+", help="Search query terms")
    parser.add_argument("--vault", type=Path, required=True, help="Vault root directory")
    parser.add_argument("--config", type=Path, help="Explicit brain.toml or vault.toml path")
    parser.add_argument("--machines", type=Path, help="Optional machines.toml path for portable vaults")
    parser.add_argument("--repo", help="Filter results to notes referencing this repository id")
    parser.add_argument("--type", dest="note_type", help="Filter results to a specific note type")
    parser.add_argument("--limit", type=int, default=8, help="Maximum results to return (1..50, default 8)")
    parser.add_argument("--no-freshness", action="store_true", help="Skip live Git freshness checks")
    parser.add_argument("--include-rejected", action="store_true", help="Include notes with validity: rejected")
    parser.add_argument("--backend", choices=("fts5", "qmd"), default="fts5", help="Search backend (default: fts5)")
    args = parser.parse_args(argv)
    try:
        report = search_vault(
            args.vault,
            " ".join(args.query),
            config_path=args.config,
            machines_path=args.machines,
            repo=args.repo,
            note_type=args.note_type,
            limit=args.limit,
            check_freshness=not args.no_freshness,
            include_rejected=args.include_rejected,
            backend=args.backend,
        )
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Search failed: {error}", file=sys.stderr)
        return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
