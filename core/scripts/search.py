"""In-memory SQLite FTS5 vault search with Turkish folding and top-K Git freshness."""

import argparse, datetime, json, os, re, sqlite3, subprocess, sys, tomllib
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote, urlparse

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import (  # noqa: E402
    SKIP_DIRS, configure_utf8_stdio, is_link, iter_markdown_notes,
    parse_frontmatter_checked, resolve_within_root, split_frontmatter_raw, turkish_fold,
)
import config as config_mod  # noqa: E402

_HEADING_RE = re.compile(r"^#{1,6}[ \t]+(.+?)(?:[ \t]+#+[ \t]*)?$")
_FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_TOKEN_RE = re.compile(r"[^\s\"'()]+")
_VAULT_SKIP_TOP_DIRS = frozenset({"templates", "example"})
_FTS_SCHEMA = """
CREATE VIRTUAL TABLE notes_fts USING fts5(
    path UNINDEXED, repo UNINDEXED, note_type UNINDEXED, title_raw UNINDEXED, validity UNINDEXED,
    title_fold, aliases_fold, headings_fold, tags_fold, paths_fold, body_fold,
    tokenize = 'unicode61 remove_diacritics 0'
);
"""
# 5 UNINDEXED (0.0), title=10.0, aliases=8.0, headings=4.0, tags=3.0, paths=6.0, body=1.0
_BM25_EXPR = "bm25(notes_fts, 0.0, 0.0, 0.0, 0.0, 0.0, 10.0, 8.0, 4.0, 3.0, 6.0, 1.0)"


def _as_str(value) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    return str(value).strip() or None


def _as_str_list(value) -> list[str]:
    if isinstance(value, str):
        return [item] if (item := value.strip()) else []
    if isinstance(value, list):
        return [text for entry in value if (text := _as_str(entry))]
    return []


def extract_headings(body: str) -> list[str]:
    """Extract Markdown ATX headings outside fenced code blocks."""
    headings: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    for line in body.splitlines():
        if fence := _FENCE_RE.match(line):
            marker = fence.group(1)
            if fence_char is None:
                fence_char, fence_len = marker[0], len(marker)
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and not line[fence.end():].strip():
                fence_char, fence_len = None, 0
                continue
        if fence_char is None and (match := _HEADING_RE.match(line)):
            headings.append(match.group(1).strip())
    return headings


def _parse_note(text: str) -> tuple[dict, str, str | None]:
    try:
        raw_yaml, body, _ = split_frontmatter_raw(text, strict=True)
    except ValueError as err:
        return {}, text, str(err)
    if raw_yaml is None:
        return {}, body, None
    parsed, fm_error = parse_frontmatter_checked(raw_yaml, is_raw_yaml=True)
    return parsed or {}, body, fm_error


def _build_doc(vault_root: Path, note_path: Path) -> dict | None:
    try:
        text = note_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None
    meta, body, fm_error = _parse_note(text)
    headings = extract_headings(body)
    repos = [r] if (r := _as_str(meta.get("repo"))) else []
    paths = _as_str_list(meta.get("source_paths"))
    raw_sources = meta.get("sources")
    if isinstance(raw_sources, list):
        for entry in raw_sources:
            if isinstance(entry, dict):
                if er := _as_str(entry.get("repo")):
                    repos.append(er)
                paths.extend(_as_str_list(entry.get("paths")))
    repos, paths = list(dict.fromkeys(repos)), list(dict.fromkeys(paths))
    sup = meta.get("supersedes")
    return {
        "abs_path": note_path, "rel_path": note_path.relative_to(vault_root).as_posix(),
        "title": _as_str(meta.get("title")) or (headings[0] if headings else note_path.stem),
        "type": _as_str(meta.get("type")), "repo": repos[0] if repos else None, "repos": repos,
        "aliases": _as_str_list(meta.get("aliases")), "tags": _as_str_list(meta.get("tags")),
        "source_paths": paths, "has_sources": meta.get("source_paths") is not None or raw_sources is not None,
        "headings": headings, "validity": _as_str(meta.get("validity")) or "current",
        "review_at": _as_str(meta.get("review_at")),
        "supersedes": _as_str_list(sup) if isinstance(sup, list) else _as_str(sup),
        "body": body, "frontmatter_error": fm_error,
    }


def iter_safe_vault_notes(vault_root: Path) -> list[Path]:
    """Return sorted non-symlink `.md` files strictly inside `vault_root`."""
    notes: list[Path] = []
    for path in iter_markdown_notes(vault_root):
        rel_parts = path.relative_to(vault_root).parts
        if len(rel_parts) >= 2 and rel_parts[0] in _VAULT_SKIP_TOP_DIRS:
            continue
        if not is_link(path):
            try:
                notes.append(resolve_within_root(vault_root, path.relative_to(vault_root)))
            except ValueError:
                continue
    return notes


def safe_fts_tokens(query: str) -> list[str]:
    return [tok for tok in _TOKEN_RE.findall(turkish_fold(query)) if any(ch.isalnum() for ch in tok)]


def _make_snippet(doc: dict, tokens: list[str], max_chars: int = 220) -> str:
    body = doc["body"].strip()
    if not body:
        return doc["title"][:max_chars]
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    for line in (lines if tokens else ()):
        folded = turkish_fold(line)
        if any(tok in folded for tok in tokens):
            return line[:max_chars] + ("..." if len(line) > max_chars else "")
    joined = " ".join(lines[:3])
    return joined[:max_chars] + ("..." if len(joined) > max_chars else "")


def load_vault_config(vault_root: Path, *, config_path: Path | str | None = None,
                      machines_path: Path | str | None = None) -> tuple[Path | None, dict | None, str | None]:
    """Load `brain.toml` or `vault.toml` with automatic `machines.toml` discovery."""
    if config_path is not None and is_link(config_path):
        return Path(config_path).expanduser(), None, config_mod.SYMLINK_CONFIG_ERROR
    target = Path(config_path).expanduser() if config_path is not None else vault_root
    if target.is_dir() and not is_link(target):
        if not any(os.path.lexists(target / name) for name in ("brain.toml", "vault.toml")):
            return None, None, None
    cfg_path: Path | None = None
    try:
        cfg_path, _ = config_mod.resolve_vault_config(target, machines_path=machines_path)
        if is_link(cfg_path):
            return cfg_path, None, config_mod.SYMLINK_CONFIG_ERROR
        return cfg_path, config_mod.load_config(cfg_path, machines_path=machines_path), None
    except (OSError, ValueError, tomllib.TOMLDecodeError) as error:
        return cfg_path, None, str(error)


def _import_sources():
    try:
        import yaml  # noqa: F401
        import sources
        return sources
    except ImportError:
        return None


def _needs_freshness(doc: dict) -> bool:
    return (doc.get("frontmatter_error") is not None
            or doc["type"] in ("compiled", "project")
            or (doc["type"] == "wisdom" and bool(doc.get("has_sources"))))


def _format_freshness(res: dict) -> dict:
    out = {"state": res["state"], "reasons": list(res.get("reasons", [])),
           "verified_on": res.get("verified_on"), "affected_paths": list(res.get("affected_paths", []))}
    for key in ("head", "sources"):
        if key in res:
            out[key] = res[key]
    if "repos" in res:
        out["repos"] = list(res["repos"])
    return out


def enrich_top_k_freshness(hits: list[tuple[dict, dict]], vault_root: Path, *, check_freshness: bool = True,
                           config_path: Path | str | None = None, machines_path: Path | str | None = None) -> None:
    if not hits:
        return
    needs_check = [pair for pair in hits if _needs_freshness(pair[0])]
    for doc, item in hits:
        if not _needs_freshness(doc):
            item["freshness"] = {"state": "not_applicable"}
        elif not check_freshness:
            item["freshness"] = {"state": "skipped"}
    if not check_freshness or not needs_check:
        return
    if (sources_mod := _import_sources()) is None:
        for doc, item in needs_check:
            err = doc.get("frontmatter_error")
            item["freshness"] = {"state": "cannot_verify", "reasons": [err]} if err else {"state": "unavailable_without_pyyaml"}
        return
    _, loaded_cfg, cfg_error = load_vault_config(vault_root, config_path=config_path, machines_path=machines_path)
    if loaded_cfg is None:
        for doc, item in needs_check:
            reason = doc.get("frontmatter_error") or cfg_error
            item["freshness"] = {"state": "cannot_verify", "reasons": [reason]} if reason else {"state": "unconfigured"}
        return
    repo_cache: dict = {}
    pending: list[tuple[dict, dict]] = []
    for doc, item in needs_check:
        result, skipped = sources_mod.check_note(loaded_cfg, doc["abs_path"], repo_cache=repo_cache)
        if result is None:
            reason = skipped.get("reason", "") if isinstance(skipped, dict) else ""
            item["freshness"] = {"state": "not_applicable", **({"reason": reason} if reason else {})}
        else:
            pending.append((item, result))
    if pending:
        sources_mod.finalize_repo_cache(repo_cache, [res for _, res in pending])
        for item, res in pending:
            item["freshness"] = _format_freshness(res)


def _matches_filters(doc: dict, *, repo: str | None, note_type: str | None, include_rejected: bool) -> bool:
    return ((include_rejected or doc["validity"] != "rejected")
            and (repo is None or repo in doc["repos"])
            and (note_type is None or doc["type"] == note_type))


def _doc_to_hit(doc: dict, *, score: float, snippet: str) -> dict:
    return {
        "path": doc["rel_path"], "title": doc["title"], "type": doc["type"], "repo": doc["repo"],
        "repos": list(doc["repos"]), "validity": doc["validity"], "review_at": doc["review_at"],
        "supersedes": doc["supersedes"], "aliases": list(doc["aliases"]), "tags": list(doc["tags"]),
        "source_paths": list(doc["source_paths"]), "score": round(score, 6), "snippet": snippet,
    }


def _resolve_qmd_path(vault_root: Path, raw_path: str) -> Path | None:
    raw_str = raw_path.strip()
    if not raw_str or "\0" in raw_str:
        return None
    if raw_str.startswith("file://"):
        parsed_uri = urlparse(raw_str)
        if parsed_uri.netloc.lower() not in ("", "localhost"):
            return None
        raw_str = unquote(parsed_uri.path)
        if len(raw_str) >= 3 and raw_str[0] == "/" and raw_str[2] == ":":
            raw_str = raw_str[1:]
    if PureWindowsPath(raw_str).drive or Path(raw_str).is_absolute():
        cand = Path(os.path.abspath(raw_str))
        vroot = vault_root.resolve()
        if not cand.is_relative_to(vroot):
            rel_parts_rev: list[str] = []
            cur = cand
            matched_root = False
            while True:
                if is_link(cur):
                    return None
                if os.path.lexists(cur) and cur.resolve() == vroot:
                    matched_root = True
                    break
                if cur.parent == cur:
                    break
                rel_parts_rev.append(cur.name)
                cur = cur.parent
            if not matched_root:
                return None
            raw_str = "/".join(reversed(rel_parts_rev))
        else:
            raw_str = cand.relative_to(vroot).as_posix()
    try:
        resolved = resolve_within_root(vault_root, raw_str)
    except ValueError:
        return None
    if not resolved.is_file() or resolved.suffix.lower() != ".md" or is_link(resolved):
        return None
    rel_parts = resolved.relative_to(vault_root.resolve()).parts
    if any(part.startswith(".") or part in SKIP_DIRS for part in rel_parts):
        return None
    if len(rel_parts) >= 2 and rel_parts[0] in _VAULT_SKIP_TOP_DIRS:
        return None
    return resolved


def _search_qmd(vault_root: Path, query: str, *, repo: str | None, note_type: str | None,
                limit: int, include_rejected: bool) -> tuple[list[tuple[dict, dict]], int, int]:
    try:
        proc = subprocess.run(["qmd", "query", "--json", "--", query], cwd=str(vault_root),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    except FileNotFoundError as error:
        raise RuntimeError("qmd backend requested, but 'qmd' was not found on PATH") from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("qmd query timed out after 30 seconds") from error
    if proc.returncode != 0:
        raise RuntimeError(f"qmd query failed: {proc.stderr.strip() or proc.stdout.strip() or f'exit {proc.returncode}'}")
    try:
        raw_payload = json.loads(proc.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"qmd returned invalid JSON: {error}") from error
    entries = raw_payload if isinstance(raw_payload, list) else raw_payload.get("results", [])
    if not isinstance(entries, list):
        raise RuntimeError("qmd JSON output must be a list or an object with a 'results' list")

    tokens, matched, seen = safe_fts_tokens(query), [], set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(raw := (entry.get("path") or entry.get("file") or entry.get("uri")), str):
            continue
        if (resolved := _resolve_qmd_path(vault_root, raw)) is None:
            continue
        if (rel := resolved.relative_to(vault_root).as_posix()) in seen:
            continue
        seen.add(rel)
        doc = _build_doc(vault_root, resolved)
        if doc is None or not _matches_filters(doc, repo=repo, note_type=note_type, include_rejected=include_rejected):
            continue
        raw_score = entry.get("score", 0.0)
        score = float(raw_score) if isinstance(raw_score, (int, float)) else 0.0
        snippet = entry["snippet"] if isinstance(entry.get("snippet"), str) else _make_snippet(doc, tokens)
        matched.append((doc, _doc_to_hit(doc, score=score, snippet=snippet)))
    return matched[:limit], len(entries), len(matched)


def search_vault(vault_root: Path | str, query: str, *, config_path: Path | str | None = None,
                 machines_path: Path | str | None = None, repo: str | None = None, note_type: str | None = None,
                 limit: int = 8, check_freshness: bool = True, include_rejected: bool = False,
                 backend: str = "fts5") -> dict:
    raw_root = Path(vault_root).expanduser()
    if is_link(raw_root):
        raise ValueError(config_mod.SYMLINK_CONFIG_ERROR)
    root = raw_root.resolve()
    if not root.is_dir():
        raise ValueError(f"vault directory is missing or inaccessible: {root}")
    if backend not in ("fts5", "qmd"):
        raise ValueError(f"unsupported search backend: {backend!r} (expected 'fts5' or 'qmd')")
    if isinstance(limit, bool):
        raise ValueError("limit must be an integer")
    clamped_limit = max(1, min(50, int(limit)))

    if backend == "qmd":
        top_pairs, total_indexed, total_matches = _search_qmd(
            root, query, repo=repo, note_type=note_type, limit=clamped_limit, include_rejected=include_rejected)
        match_mode = "qmd"
    else:
        tokens = safe_fts_tokens(query)
        docs_by_path: dict[str, dict] = {}
        rows: list[tuple] = []
        for path in iter_safe_vault_notes(root):
            if (doc := _build_doc(root, path)) is None:
                continue
            docs_by_path[doc["rel_path"]] = doc
            rows.append((
                doc["rel_path"], ",".join(doc["repos"]), doc["type"] or "", doc["title"], doc["validity"],
                turkish_fold(doc["title"]), turkish_fold(" ".join(doc["aliases"])),
                turkish_fold("\n".join(doc["headings"])), turkish_fold(" ".join(doc["tags"])),
                turkish_fold(" ".join(doc["source_paths"])), turkish_fold(doc["body"]),
            ))
        total_indexed = len(docs_by_path)
        if not tokens:
            top_pairs, total_matches, match_mode = [], 0, "empty"
        else:
            quoted = ['"' + tok.replace('"', '""') + '"' for tok in tokens]
            conn = sqlite3.connect(":memory:")
            try:
                conn.execute(_FTS_SCHEMA)
                conn.executemany("INSERT INTO notes_fts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)

                def _run_fts(expr: str) -> list[tuple[dict, float]]:
                    try:
                        cur = conn.execute(
                            f"SELECT path, {_BM25_EXPR} AS rank FROM notes_fts WHERE notes_fts MATCH ? ORDER BY rank ASC, path ASC",
                            (expr,),
                        )
                    except sqlite3.OperationalError:
                        return []
                    return [(doc, -float(rank)) for rel_path, rank in cur.fetchall()
                            if _matches_filters(doc := docs_by_path[rel_path], repo=repo,
                                                note_type=note_type, include_rejected=include_rejected)]

                and_hits = _run_fts(" AND ".join(quoted))
                matched_docs, match_mode = (and_hits, "and") if (and_hits or len(quoted) == 1) else (_run_fts(" OR ".join(quoted)), "or_fallback")
            finally:
                conn.close()
            total_matches = len(matched_docs)
            top_pairs = [(doc, _doc_to_hit(doc, score=score, snippet=_make_snippet(doc, tokens)))
                         for doc, score in matched_docs[:clamped_limit]]

    enrich_top_k_freshness(top_pairs, root, check_freshness=check_freshness,
                           config_path=config_path, machines_path=machines_path)
    return {
        "query": query, "folded_query": turkish_fold(query), "backend": backend, "match_mode": match_mode,
        "vault": str(root), "total_indexed": total_indexed, "total_matches": total_matches, "limit": clamped_limit,
        "filters": {"repo": repo, "type": note_type, "include_rejected": include_rejected},
        "results": [item for _, item in top_pairs],
    }


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Search Brain vault Markdown notes with Turkish FTS5 and live Git freshness")
    parser.add_argument("query", nargs="+", help="Search query terms")
    parser.add_argument("--vault", default=None, help="Vault root directory (auto-discovered when omitted)")
    parser.add_argument("--config", default=None, help="Explicit brain.toml or vault.toml path")
    parser.add_argument("--machines", default=None, help="Optional machines.toml path for portable vaults")
    parser.add_argument("--repo", help="Filter results to notes referencing this repository id")
    parser.add_argument("--type", dest="note_type", help="Filter results to a specific note type")
    parser.add_argument("--limit", type=int, default=8, help="Maximum results to return (1..50, default 8)")
    parser.add_argument("--no-freshness", action="store_true", help="Skip live Git freshness checks")
    parser.add_argument("--include-rejected", action="store_true", help="Include notes with validity: rejected")
    parser.add_argument("--backend", choices=("fts5", "qmd"), default="fts5", help="Search backend (default: fts5)")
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
        report = search_vault(
            ctx["vault_root"], " ".join(args.query),
            config_path=ctx["config_path"] if ctx["config_path"] is not None else args.config,
            machines_path=ctx["machines_path"] if ctx["machines_path"] is not None else args.machines,
            repo=args.repo, note_type=args.note_type, limit=args.limit,
            check_freshness=not args.no_freshness, include_rejected=args.include_rejected, backend=args.backend)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Search failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
