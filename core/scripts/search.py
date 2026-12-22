"""In-memory SQLite FTS5 vault search with Turkish/code IR, warm index sync, and top-K Git freshness."""

import argparse, datetime, json, os, posixpath, re, sqlite3, subprocess, sys, tomllib
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import unquote, urlparse

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
_PRODUCT_DIR = str(Path(__file__).resolve().parents[2])
for _p in (_PRODUCT_DIR, _SCRIPTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.scripts._common import (  # noqa: E402
    SKIP_DIRS, _sync_sibling_alias, configure_utf8_stdio, is_iso_date, is_link,
    parse_frontmatter_checked, resolve_within_root, split_frontmatter_raw, turkish_fold,
)
_sync_sibling_alias("config")
from core.scripts import config as config_mod  # noqa: E402
_sync_sibling_alias("config", config_mod)
_sync_sibling_alias("search", sys.modules.get(__name__))

_ORIG_IS_LINK = is_link
_HEADING_RE = re.compile(r"^#{1,6}[ \t]+(.+?)(?:[ \t]+#+[ \t]*)?$")
_FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_TOKEN_RE = re.compile(r"[^\s\"'()]+")
_TURKISH_CASE_MAP = str.maketrans("İıĞğŞşÇçÖöÜü", "IiGgSsCcOoUu")
_CAMEL_WORD_RE = re.compile(
    r"(?<![A-Za-z0-9İıĞğŞşÇçÖöÜü])(?:"
    r"[a-z0-9ığşçöü]+[A-ZİIĞŞÇÖÜ]"
    r"|[A-ZİIĞŞÇÖÜ][a-z0-9ığşçöü]+[A-ZİIĞŞÇÖÜ]"
    r"|[A-ZİIĞŞÇÖÜ]{2,}[a-zığşçöü]"
    r")[A-Za-z0-9İıĞğŞşÇçÖöÜü]*"
)
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_VAULT_SKIP_TOP_DIRS = frozenset({"templates", "example"})
_GENERATED_META_TYPES = frozenset({"project-index", "pending-review", "vault-map", "log"})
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


def _expand_camel_word(match: re.Match) -> str:
    word = match.group(0)
    parts = _CAMEL_SPLIT_RE.split(word.translate(_TURKISH_CASE_MAP))
    return f"{word} {' '.join(parts)}" if len(parts) > 1 else word


def _fold_index_text(text: str) -> str:
    if not text:
        return ""
    return turkish_fold(_CAMEL_WORD_RE.sub(_expand_camel_word, text))


def _is_meta_doc(doc: dict) -> bool:
    return doc["type"] in _GENERATED_META_TYPES or doc["rel_path"].lower() == "me.local.md"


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
    except OSError:
        return None
    except UnicodeDecodeError as err:
        meta, body, fm_error = {}, "", str(err)
    else:
        meta, body, fm_error = _parse_note(text)
    headings = extract_headings(body)
    rel_parts = note_path.relative_to(vault_root).parts
    rel_path = "/".join(rel_parts)
    explicit_repos = [r] if (r := _as_str(meta.get("repo"))) else []
    paths = _as_str_list(meta.get("source_paths"))
    raw_sources = meta.get("sources")
    if isinstance(raw_sources, list):
        for entry in raw_sources:
            if isinstance(entry, dict):
                if er := _as_str(entry.get("repo")):
                    explicit_repos.append(er)
                paths.extend(_as_str_list(entry.get("paths")))
    explicit_repos = list(dict.fromkeys(explicit_repos))
    paths = list(dict.fromkeys(paths))
    repos = list(explicit_repos)
    if not repos and len(rel_parts) >= 3 and rel_parts[0] == "projects" and rel_parts[1] != "contracts":
        repos = [rel_parts[1]]
    tags = _as_str_list(meta.get("tags"))
    raw_validity = _as_str(meta.get("validity"))
    sup = meta.get("supersedes")
    return {
        "abs_path": note_path,
        "rel_path": rel_path,
        "title": _as_str(meta.get("title")) or (headings[0] if headings else note_path.stem),
        "type": _as_str(meta.get("type")),
        "repo": repos[0] if repos else None,
        "repos": repos,
        "explicit_repos": explicit_repos,
        "aliases": _as_str_list(meta.get("aliases")),
        "tags": tags,
        "tags_fold_set": frozenset(turkish_fold(t.lstrip("#")) for t in tags if t.lstrip("#")),
        "source_paths": paths,
        "has_sources": meta.get("source_paths") is not None or raw_sources is not None,
        "headings": headings,
        "raw_validity": raw_validity,
        "validity": raw_validity or "current",
        "review_at": _as_str(meta.get("review_at")),
        "supersedes": _as_str_list(sup) if isinstance(sup, list) else _as_str(sup),
        "body": body,
        "frontmatter_error": fm_error,
    }


def _entry_is_link(entry: os.DirEntry, check_custom_is_link: bool) -> bool:
    if entry.is_symlink():
        return True
    is_junc = getattr(entry, "is_junction", None)
    if is_junc is not None:
        if is_junc():
            return True
    elif is_link(entry.path):
        return True
    return check_custom_is_link and is_link(Path(entry.path))


def _scan_safe_vault_notes(vault_root: Path) -> list[tuple[Path, str, int, int]]:
    raw_root = Path(vault_root).expanduser()
    if is_link(raw_root):
        return []
    root = raw_root.resolve()
    if not root.is_dir():
        return []
    custom_link = is_link is not _ORIG_IS_LINK
    results: list[tuple[Path, str, int, int]] = []

    def _walk(folder: str, rel_prefix: str, depth: int) -> None:
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            return
        for entry in entries:
            name = entry.name
            if name.startswith(".") or name in SKIP_DIRS:
                continue
            try:
                if _entry_is_link(entry, custom_link):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if depth == 0 and name in _VAULT_SKIP_TOP_DIRS:
                        continue
                    sub_rel = f"{rel_prefix}/{name}" if rel_prefix else name
                    _walk(entry.path, sub_rel, depth + 1)
                elif name.lower().endswith(".md") and entry.is_file(follow_symlinks=False):
                    st = entry.stat(follow_symlinks=False)
                    file_rel = f"{rel_prefix}/{name}" if rel_prefix else name
                    results.append((Path(entry.path), file_rel, st.st_mtime_ns, st.st_size))
            except OSError:
                continue

    _walk(str(root), "", 0)
    return results


def iter_safe_vault_notes(vault_root: Path) -> list[Path]:
    """Return sorted non-symlink `.md` files strictly inside `vault_root` using `os.scandir`."""
    return [item[0] for item in _scan_safe_vault_notes(vault_root)]


def _doc_to_fts_row(doc: dict) -> tuple:
    return (
        doc["rel_path"],
        ",".join(doc["repos"]),
        doc["type"] or "",
        doc["title"],
        doc["validity"],
        _fold_index_text(doc["title"]),
        _fold_index_text(" ".join(doc["aliases"])),
        _fold_index_text("\n".join(doc["headings"])),
        _fold_index_text(" ".join(doc["tags"])),
        _fold_index_text(" ".join(doc["source_paths"])),
        _fold_index_text(doc["body"]),
    )


def _compute_superseded_by(docs_by_path: dict[str, dict]) -> dict[str, list[str]]:
    if not docs_by_path:
        return {}
    by_key: dict[str, set[str]] = {}
    for rel_path, doc in docs_by_path.items():
        p = PurePosixPath(rel_path)
        keys = {rel_path, p.name, p.stem}
        if len(p.parts) >= 2 and p.parts[0] in ("projects", "wisdom"):
            keys.add("/".join(p.parts[1:]))
        if doc["title"]:
            keys.add(doc["title"])
        for alias in doc["aliases"]:
            keys.add(alias)
        for key in list(keys):
            by_key.setdefault(key, set()).add(rel_path)
            if key.lower().endswith(".md"):
                by_key.setdefault(key[:-3], set()).add(rel_path)

    superseded: dict[str, set[str]] = {}
    for src_rel, doc in docs_by_path.items():
        if doc["validity"] == "rejected":
            continue
        raw_sup = doc["supersedes"]
        sup_list = raw_sup if isinstance(raw_sup, list) else ([raw_sup] if isinstance(raw_sup, str) and raw_sup else [])
        if not sup_list:
            continue
        src_parent = PurePosixPath(src_rel).parent.as_posix()
        for raw_target in sup_list:
            if not raw_target or _URL_SCHEME_RE.match(raw_target):
                continue
            is_wiki = raw_target.startswith("[[") and raw_target.endswith("]]")
            inner = (raw_target[2:-2] if is_wiki else raw_target).split("|", 1)[0].split("#", 1)[0].strip()
            if not inner:
                continue
            clean = inner.replace("\\", "/")
            matched: set[str] = set()
            if "\0" not in clean and not clean.startswith("/"):
                probes = [clean] if clean.lower().endswith(".md") else [clean, f"{clean}.md"]
                for probe in probes:
                    joined = f"{src_parent}/{probe}" if src_parent != "." else probe
                    norm = posixpath.normpath(joined)
                    if not norm.startswith("..") and norm in docs_by_path and norm != src_rel:
                        matched = {norm}
                        break
            if not matched:
                for cand_key in (inner, clean.lstrip("./")):
                    if cand_key in by_key:
                        others = by_key[cand_key] - {src_rel}
                        if others:
                            matched = others
                            break
            for tgt in matched:
                superseded.setdefault(tgt, set()).add(src_rel)
    return {tgt: sorted(srcs) for tgt, srcs in superseded.items()}


class VaultSearchIndex:
    """Reusable in-memory FTS5 index with incremental `(mtime_ns, size)` `.sync()` (zero disk cache)."""

    def __init__(self, vault_root: Path | str) -> None:
        self._raw_root = Path(vault_root).expanduser()
        if is_link(self._raw_root):
            raise ValueError(config_mod.SYMLINK_CONFIG_ERROR)
        self.vault_root = self._raw_root.resolve()
        if not self.vault_root.is_dir():
            raise ValueError(f"vault directory is missing or inaccessible: {self.vault_root}")
        self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        self._conn.execute(_FTS_SCHEMA)
        self.file_stats: dict[str, tuple[int, int]] = {}
        self.docs_by_path: dict[str, dict] = {}
        self._rowids: dict[str, int] = {}
        self.superseded_by: dict[str, list[str]] = {}
        self.last_sync_stats: dict[str, int] = {"parsed": 0, "added": 0, "updated": 0, "deleted": 0, "unchanged": 0}
        self._synced_once = False

    def __enter__(self) -> "VaultSearchIndex":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    def sync(self) -> dict[str, int]:
        if is_link(self._raw_root):
            raise ValueError(config_mod.SYMLINK_CONFIG_ERROR)
        if not self.vault_root.is_dir():
            raise ValueError(f"vault directory is missing or inaccessible: {self.vault_root}")
        scanned = _scan_safe_vault_notes(self.vault_root)
        seen: set[str] = set()
        parsed = added = updated = deleted = unchanged = 0
        with self._conn:
            for abs_path, rel_path, mtime_ns, size in scanned:
                seen.add(rel_path)
                sig = (mtime_ns, size)
                if self.file_stats.get(rel_path) == sig and rel_path in self.docs_by_path:
                    unchanged += 1
                    continue
                doc = _build_doc(self.vault_root, abs_path)
                parsed += 1
                if doc is None:
                    if rel_path in self._rowids:
                        self._conn.execute("DELETE FROM notes_fts WHERE rowid = ?", (self._rowids.pop(rel_path),))
                    if rel_path in self.docs_by_path:
                        self.docs_by_path.pop(rel_path, None)
                        self.file_stats.pop(rel_path, None)
                        deleted += 1
                    continue
                if rel_path in self._rowids:
                    self._conn.execute("DELETE FROM notes_fts WHERE rowid = ?", (self._rowids.pop(rel_path),))
                    updated += 1
                else:
                    added += 1
                cur = self._conn.execute(
                    "INSERT INTO notes_fts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    _doc_to_fts_row(doc),
                )
                self._rowids[rel_path] = int(cur.lastrowid)
                self.file_stats[rel_path] = sig
                self.docs_by_path[rel_path] = doc

            stale = [rel for rel in self.docs_by_path if rel not in seen]
            for rel_path in stale:
                if rel_path in self._rowids:
                    self._conn.execute("DELETE FROM notes_fts WHERE rowid = ?", (self._rowids.pop(rel_path),))
                self.docs_by_path.pop(rel_path, None)
                self.file_stats.pop(rel_path, None)
                deleted += 1

        if not self._synced_once or added or updated or deleted:
            self.superseded_by = _compute_superseded_by(self.docs_by_path)
            self._synced_once = True
        self.last_sync_stats = {
            "parsed": parsed,
            "added": added,
            "updated": updated,
            "deleted": deleted,
            "unchanged": unchanged,
        }
        return self.last_sync_stats

    def query_fts(self, expr: str) -> list[tuple[str, float]]:
        try:
            cur = self._conn.execute(
                f"SELECT path, {_BM25_EXPR} AS rank FROM notes_fts WHERE notes_fts MATCH ? ORDER BY rank ASC, path ASC",
                (expr,),
            )
        except sqlite3.OperationalError:
            return []
        return [(rel_path, -float(rank)) for rel_path, rank in cur.fetchall()]

    def summarize_projects(
        self,
        *,
        loaded_cfg: dict | None,
        cfg_path: Path | None,
        cfg_error: str | None,
        check_freshness: bool,
    ) -> dict:
        self.sync()
        root = self.vault_root
        mapped_repos: dict[str, Path] = dict(loaded_cfg["repos"]) if loaded_cfg else {}
        declared_repos: dict = (
            dict(loaded_cfg["declared_repos"])
            if loaded_cfg and "declared_repos" in loaded_cfg
            else {name: {"path": str(path)} for name, path in mapped_repos.items()}
        )
        unmapped_repos = sorted(
            loaded_cfg["unmapped_repos"]
            if loaded_cfg and "unmapped_repos" in loaded_cfg
            else [name for name in declared_repos if name not in mapped_repos]
        )
        docs_by_path = self.docs_by_path
        discovered = {
            parts[1]
            for rel in docs_by_path
            if len(parts := rel.split("/")) == 3 and parts[0] == "projects" and parts[2] == f"{parts[1]}.md"
        }
        repo_ids = sorted(set(mapped_repos) | set(declared_repos) | discovered)
        repo_id_set = set(repo_ids)
        compiled_by_repo: dict[str, dict[Path, dict]] = {rid: {} for rid in repo_ids}
        written_by_repo: dict[str, dict[Path, dict]] = {rid: {} for rid in repo_ids}
        savepoints_by_repo: dict[str, int] = {rid: 0 for rid in repo_ids}
        cards_by_repo: dict[str, Path | None] = {
            rid: (d["abs_path"] if (d := docs_by_path.get(f"projects/{rid}/{rid}.md")) is not None else None)
            for rid in repo_ids
        }
        wisdom_docs: list[dict] = []

        for rel, doc in docs_by_path.items():
            if rel.startswith("wisdom/"):
                wisdom_docs.append(doc)
                continue
            if not rel.startswith("projects/"):
                continue
            parts = rel.split("/")[1:]
            if len(parts) >= 3 and parts[0] in repo_id_set:
                rid, slot = parts[0], parts[1]
                if slot == "compiled":
                    compiled_by_repo[rid][doc["abs_path"]] = doc
                elif slot == "notes":
                    written_by_repo[rid][doc["abs_path"]] = doc
                elif slot == "savepoints":
                    savepoints_by_repo[rid] += 1
                    continue
            if "savepoints" in parts or (len(parts) == 2 and parts[0] in repo_id_set and parts[1] == f"{parts[0]}.md"):
                continue
            note_repos = doc["explicit_repos"] if doc["frontmatter_error"] is None else []
            kind = doc["type"] if doc["frontmatter_error"] is None else None
            if kind not in ("savepoint", "project"):
                buckets = written_by_repo if kind == "written" else compiled_by_repo
                for rid in note_repos:
                    if rid in repo_id_set and not (len(parts) >= 3 and parts[0] == rid and parts[1] in ("compiled", "notes")):
                        buckets[rid][doc["abs_path"]] = doc

        sources_mod = _import_sources() if check_freshness else None
        freshness_status = (
            "skipped" if not check_freshness else
            "unavailable_without_pyyaml" if sources_mod is None else
            ("cannot_verify" if cfg_error else "unconfigured") if loaded_cfg is None else "checked"
        )
        repo_cache: dict = {}
        checked_memo: dict[Path, dict | None] = {}
        rows, pending = [], []
        for rid in repo_ids:
            card = cards_by_repo[rid]
            compiled = sorted(compiled_by_repo[rid])
            written_docs = list(written_by_repo[rid].values())
            written_rejected = sum(1 for d in written_docs if d["frontmatter_error"] is None and d["raw_validity"] == "rejected")
            row: dict = {
                "id": rid, "mapped": rid in mapped_repos, "declared": rid in declared_repos,
                "path": str(mapped_repos[rid]) if rid in mapped_repos else None,
                "card": card.relative_to(root).as_posix() if card else None,
                "compiled": len(compiled), "written": len(written_docs) - written_rejected, "written_rejected": written_rejected,
                "savepoints": savepoints_by_repo[rid],
            }
            if freshness_status == "checked" and sources_mod is not None and loaded_cfg is not None:
                checked_notes = []
                for note in ([card] if card else []) + compiled:
                    abs_n = note.absolute()
                    if abs_n not in checked_memo:
                        checked_memo[abs_n] = sources_mod.check_note(loaded_cfg, abs_n, repo_cache=repo_cache)[0]
                    if (res := checked_memo[abs_n]) is not None:
                        checked_notes.append(res)
                pending.append((row, checked_notes))
            rows.append(row)

        today_iso = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        w_cur = w_rej = w_exp = 0
        wisdom_checked: list[dict] = []
        check_w = freshness_status == "checked" and sources_mod is not None and loaded_cfg is not None
        for doc in wisdom_docs:
            fm_err = doc["frontmatter_error"]
            val = "current" if fm_err is not None else (doc["raw_validity"] if doc["raw_validity"] is not None else "current")
            if val == "rejected":
                w_rej += 1
                continue
            if val == "current":
                w_cur += 1
            if fm_err is None and (rev := doc["review_at"]) and is_iso_date(rev) and rev <= today_iso:
                w_exp += 1
            if check_w and (fm_err is not None or doc["has_sources"]):
                abs_n = doc["abs_path"].absolute()
                if abs_n not in checked_memo:
                    checked_memo[abs_n] = sources_mod.check_note(loaded_cfg, abs_n, repo_cache=repo_cache)[0]
                if (res := checked_memo[abs_n]) is not None:
                    wisdom_checked.append(res)
        wisdom_summary: dict = {"total": len(wisdom_docs), "current": w_cur, "rejected": w_rej, "expired_review_at": w_exp}

        if (pending or wisdom_checked) and sources_mod is not None:
            sources_mod.finalize_repo_cache(repo_cache, [r for r in checked_memo.values() if r is not None])
            for row, items in pending:
                row["fresh"] = sum(1 for r in items if r["state"] == "no_tracked_source_change_detected")
                row["review_needed"] = sum(1 for r in items if r["state"] == "review_needed")
                row["cannot_verify"] = sum(1 for r in items if r["state"] == "cannot_verify")
        if freshness_status == "checked":
            wisdom_summary["review_needed"] = sum(1 for r in wisdom_checked if r["state"] == "review_needed")
            wisdom_summary["cannot_verify"] = sum(1 for r in wisdom_checked if r["state"] == "cannot_verify")

        payload: dict = {
            "vault": str(root), "config": str(cfg_path) if cfg_path else None, "configured": loaded_cfg is not None,
            "freshness_status": freshness_status, "mapped_repos": sorted(mapped_repos),
            "declared_repos": sorted(declared_repos), "unmapped_repos": unmapped_repos,
            "projects": rows, "wisdom": wisdom_summary,
        }
        if cfg_error:
            payload["config_error"] = cfg_error
        return payload


def _parse_search_query(
    query: str,
) -> tuple[list[tuple[str, list[str], bool]], list[tuple[str, bool]], list[str]]:
    positive: list[tuple[str, list[str], bool]] = []
    excluded: list[tuple[str, bool]] = []
    snippet_tokens: list[str] = []
    negate_next = False
    for raw_tok in _TOKEN_RE.findall(query):
        if raw_tok == "NOT":
            negate_next = True
            continue
        if raw_tok in ("OR", "AND"):
            continue
        is_neg = negate_next
        negate_next = False
        body = raw_tok
        if body.startswith("-") and len(body) > 1:
            after_minus = body.lstrip("-")
            if any(ch.isalnum() for ch in after_minus):
                is_neg = True
                body = after_minus
        is_prefix = False
        if body.endswith("*"):
            base_body = body.rstrip("*")
            if any(ch.isalnum() for ch in base_body):
                is_prefix = True
                body = base_body
        whole = turkish_fold(body)
        if not any(ch.isalnum() for ch in whole):
            continue
        if is_neg:
            excluded.append((whole, is_prefix))
            continue
        subtokens: list[str] = []
        if _CAMEL_WORD_RE.fullmatch(body):
            raw_parts = _CAMEL_SPLIT_RE.split(body.translate(_TURKISH_CASE_MAP))
            if len(raw_parts) > 1:
                subtokens = [turkish_fold(p) for p in raw_parts if any(c.isalnum() for c in p)]
        positive.append((whole, subtokens, is_prefix))
        if whole not in snippet_tokens:
            snippet_tokens.append(whole)
        for st in subtokens:
            if st not in snippet_tokens:
                snippet_tokens.append(st)
    return positive, excluded, snippet_tokens


def safe_fts_tokens(query: str) -> list[str]:
    _, _, snippet_tokens = _parse_search_query(query)
    return snippet_tokens


def _fts_quote(tok: str, *, prefix: bool = False) -> str:
    escaped = '"' + tok.replace('"', '""') + '"'
    return escaped + "*" if prefix else escaped


def _center_line_window(line: str, folded: str, tok: str, max_chars: int) -> str:
    if len(line) <= max_chars:
        return line
    f_idx = folded.find(tok)
    if f_idx < 0:
        return line[:max_chars] + "..."
    if len(folded) == len(line):
        raw_start, raw_end = f_idx, f_idx + len(tok)
    else:
        scale = len(line) / max(1, len(folded))
        raw_start = min(len(line) - 1, int(f_idx * scale))
        raw_end = min(len(line), max(raw_start + 1, int((f_idx + len(tok)) * scale)))
    if raw_end <= max_chars and raw_start < max_chars // 2:
        return line[:max_chars] + "..."
    mid = (raw_start + raw_end) // 2
    start = max(0, min(len(line) - max_chars, mid - max_chars // 2))
    end = min(len(line), start + max_chars)
    if start > 0:
        ws = line.find(" ", start, min(raw_start, start + 20))
        if ws != -1 and ws + 1 <= raw_start:
            start = ws + 1
    if end < len(line):
        ws_r = line.rfind(" ", max(raw_end, end - 20), end)
        if ws_r != -1 and ws_r >= raw_end:
            end = ws_r
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(line) else ""
    return f"{prefix}{line[start:end].strip()}{suffix}"


def _make_snippet(doc: dict, tokens: list[str], max_chars: int = 220) -> str:
    body = doc["body"].strip()
    if not body:
        return doc["title"][:max_chars]
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    for line in (lines if tokens else ()):
        folded = turkish_fold(line)
        for tok in tokens:
            if tok in folded:
                return _center_line_window(line, folded, tok, max_chars)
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
        _sync_sibling_alias("sources")
        from core.scripts import sources
        _sync_sibling_alias("sources", sources)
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


def _normalize_tags_filter(tags: list[str] | tuple[str, ...] | str | None) -> list[str]:
    if tags is None:
        return []
    raw_items = [tags] if isinstance(tags, str) else list(tags)
    out: list[str] = []
    for entry in raw_items:
        if not isinstance(entry, str) or not entry.strip():
            raise ValueError("tag filter must be a non-empty string")
        cleaned = entry.strip().lstrip("#")
        if cleaned:
            out.append(cleaned)
    return list(dict.fromkeys(out))


def _matches_filters(
    doc: dict,
    *,
    repo: str | None,
    note_type: str | None,
    include_rejected: bool,
    project: str | None = None,
    tags_folded: tuple[str, ...] = (),
    exclude_superseded: bool = False,
    superseded_by_map: dict[str, list[str]] | None = None,
) -> bool:
    if note_type is None and _is_meta_doc(doc):
        return False
    if not include_rejected and doc["validity"] == "rejected":
        return False
    if exclude_superseded and superseded_by_map and doc["validity"] != "rejected" and doc["rel_path"] in superseded_by_map:
        return False
    if repo is not None and repo not in doc["repos"]:
        return False
    if project is not None and project not in doc["repos"]:
        return False
    if note_type is not None and doc["type"] != note_type:
        return False
    if tags_folded and any(ft not in doc["tags_fold_set"] for ft in tags_folded):
        return False
    return True


def _lifecycle_adjust(
    doc: dict,
    base_score: float,
    superseded_by_map: dict[str, list[str]],
    today_iso: str,
) -> tuple[float, list[str] | None, bool]:
    score = base_score
    sup_by = superseded_by_map.get(doc["rel_path"]) if doc["validity"] != "rejected" else None
    if sup_by:
        score *= 0.45
    rev = doc["review_at"]
    overdue = bool(doc["validity"] != "rejected" and rev and is_iso_date(rev) and rev <= today_iso)
    if overdue:
        score *= 0.80
    return score, sup_by, overdue


def _doc_to_hit(
    doc: dict,
    *,
    score: float,
    snippet: str,
    superseded_by: list[str] | None = None,
    review_overdue: bool = False,
) -> dict:
    precision = 6 if score >= 1e-4 or score == 0.0 else 9
    hit = {
        "path": doc["rel_path"], "title": doc["title"], "type": doc["type"], "repo": doc["repo"],
        "repos": list(doc["repos"]), "validity": doc["validity"], "review_at": doc["review_at"],
        "supersedes": doc["supersedes"], "aliases": list(doc["aliases"]), "tags": list(doc["tags"]),
        "source_paths": list(doc["source_paths"]), "score": round(score, precision), "snippet": snippet,
    }
    if superseded_by:
        hit["superseded_by"] = list(superseded_by)
    if review_overdue:
        hit["review_overdue"] = True
    return hit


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


def _search_qmd(
    vault_root: Path,
    query: str,
    *,
    repo: str | None,
    project: str | None,
    note_type: str | None,
    tags_folded: tuple[str, ...],
    limit: int,
    include_rejected: bool,
    exclude_superseded: bool,
) -> tuple[list[tuple[dict, dict]], int, int]:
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
    today_iso = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    docs_by_rel: dict[str, dict] = {}
    candidate_entries: list[tuple[dict, dict]] = []
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(raw := (entry.get("path") or entry.get("file") or entry.get("uri")), str):
            continue
        if (resolved := _resolve_qmd_path(vault_root, raw)) is None:
            continue
        if (rel := resolved.relative_to(vault_root).as_posix()) in seen:
            continue
        seen.add(rel)
        doc = _build_doc(vault_root, resolved)
        if doc is None:
            continue
        docs_by_rel[rel] = doc
        candidate_entries.append((doc, entry))
    sup_map = _compute_superseded_by(docs_by_rel) if (exclude_superseded or any(d["supersedes"] for d in docs_by_rel.values())) else {}
    for doc, entry in candidate_entries:
        if not _matches_filters(
            doc, repo=repo, project=project, note_type=note_type, tags_folded=tags_folded,
            include_rejected=include_rejected, exclude_superseded=exclude_superseded, superseded_by_map=sup_map,
        ):
            continue
        raw_score = entry.get("score", 0.0)
        base_score = float(raw_score) if isinstance(raw_score, (int, float)) else 0.0
        adj_score, sup_by, overdue = _lifecycle_adjust(doc, base_score, sup_map, today_iso)
        snippet = entry["snippet"] if isinstance(entry.get("snippet"), str) else _make_snippet(doc, tokens)
        matched.append((doc, _doc_to_hit(doc, score=adj_score, snippet=snippet, superseded_by=sup_by, review_overdue=overdue)))
    return matched[:limit], len(entries), len(matched)


def search_vault(
    vault_root: Path | str,
    query: str,
    *,
    config_path: Path | str | None = None,
    machines_path: Path | str | None = None,
    repo: str | None = None,
    project: str | None = None,
    note_type: str | None = None,
    tags: list[str] | tuple[str, ...] | str | None = None,
    limit: int = 8,
    check_freshness: bool = True,
    include_rejected: bool = False,
    exclude_superseded: bool = False,
    backend: str = "fts5",
    index: VaultSearchIndex | None = None,
) -> dict:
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
    norm_tags = _normalize_tags_filter(tags)
    tags_folded = tuple(turkish_fold(t) for t in norm_tags)

    if backend == "qmd":
        top_pairs, total_indexed, total_matches = _search_qmd(
            root, query, repo=repo, project=project, note_type=note_type, tags_folded=tags_folded,
            limit=clamped_limit, include_rejected=include_rejected, exclude_superseded=exclude_superseded,
        )
        match_mode = "qmd"
    else:
        positive, excluded, snippet_tokens = _parse_search_query(query)
        owns_index = index is None
        active_index = VaultSearchIndex(root) if owns_index else index
        try:
            active_index.sync()
            docs_by_path = active_index.docs_by_path
            sup_map = active_index.superseded_by
            total_indexed = (
                sum(1 for d in docs_by_path.values() if not _is_meta_doc(d))
                if note_type is None
                else len(docs_by_path)
            )
            if not positive:
                top_pairs, total_matches, match_mode = [], 0, "empty"
            else:
                excl_expr = " OR ".join(_fts_quote(tok, prefix=pref) for tok, pref in excluded)

                def _with_not(pos_expr: str) -> str:
                    return f"({pos_expr}) NOT ({excl_expr})" if excl_expr else pos_expr

                def _run_tier(expr: str) -> list[tuple[dict, float]]:
                    out: list[tuple[dict, float]] = []
                    for rel_path, base_score in active_index.query_fts(expr):
                        doc = docs_by_path.get(rel_path)
                        if doc is not None and _matches_filters(
                            doc, repo=repo, project=project, note_type=note_type, tags_folded=tags_folded,
                            include_rejected=include_rejected, exclude_superseded=exclude_superseded,
                            superseded_by_map=sup_map,
                        ):
                            out.append((doc, base_score))
                    return out

                and_terms = []
                pref_terms = []
                for whole, subtokens, is_prefix in positive:
                    pref_whole = is_prefix or len(whole) >= 4
                    if subtokens and not is_prefix:
                        sub_and = " AND ".join(_fts_quote(st) for st in subtokens)
                        and_terms.append(f"({_fts_quote(whole)} OR ({sub_and}))")
                        sub_pref = " AND ".join(_fts_quote(st, prefix=(len(st) >= 4)) for st in subtokens)
                        pref_terms.append(f"({_fts_quote(whole, prefix=pref_whole)} OR ({sub_pref}))")
                    else:
                        and_terms.append(_fts_quote(whole, prefix=is_prefix))
                        pref_terms.append(_fts_quote(whole, prefix=pref_whole))

                and_expr = _with_not(" AND ".join(and_terms))
                pref_expr = _with_not(" AND ".join(pref_terms))

                matched_docs = _run_tier(and_expr)
                match_mode = "and"
                if not matched_docs and pref_expr != and_expr:
                    matched_docs = _run_tier(pref_expr)
                    if matched_docs:
                        match_mode = "prefix_and"
                if not matched_docs:
                    if len(positive) == 1 and len(positive[0][1]) >= 2 and not positive[0][2]:
                        subs = [s for s in positive[0][1] if s not in ("not", "or", "and")]
                        if len(subs) >= 3:
                            pair_clauses = [
                                "(" + " AND ".join(_fts_quote(s) for idx_s, s in enumerate(subs) if idx_s != skip_i) + ")"
                                for skip_i in range(len(subs))
                            ]
                            sub_or_expr = _with_not(" OR ".join(pair_clauses))
                            matched_docs = _run_tier(sub_or_expr)
                            if matched_docs:
                                match_mode = "or_fallback"
                    elif len(positive) >= 2:
                        or_cands: list[tuple[str, bool]] = []
                        seen_or: set[tuple[str, bool]] = set()
                        for whole, subtokens, is_prefix in positive:
                            if (whole, is_prefix) not in seen_or:
                                seen_or.add((whole, is_prefix))
                                or_cands.append((whole, is_prefix))
                            for st in subtokens:
                                if (st, False) not in seen_or:
                                    seen_or.add((st, False))
                                    or_cands.append((st, False))
                        non_stop = [c for c in or_cands if c[0] not in ("not", "or", "and")]
                        if non_stop:
                            or_cands = non_stop
                        if len(or_cands) >= 2:
                            or_expr = _with_not(" OR ".join(_fts_quote(tok, prefix=pref) for tok, pref in or_cands))
                            matched_docs = _run_tier(or_expr)
                            if not matched_docs and any(not pref and len(tok) >= 4 for tok, pref in or_cands):
                                or_pref_expr = _with_not(
                                    " OR ".join(_fts_quote(tok, prefix=(pref or len(tok) >= 4)) for tok, pref in or_cands)
                                )
                                matched_docs = _run_tier(or_pref_expr)
                            match_mode = "or_fallback"

                today_iso = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
                ranked = []
                for doc, base_score in matched_docs:
                    adj_score, sup_by, overdue = _lifecycle_adjust(doc, base_score, sup_map, today_iso)
                    ranked.append((doc, adj_score, sup_by, overdue))
                ranked.sort(key=lambda item: (-item[1], item[0]["rel_path"]))
                total_matches = len(ranked)
                top_pairs = [
                    (
                        doc,
                        _doc_to_hit(
                            doc,
                            score=adj_score,
                            snippet=_make_snippet(doc, snippet_tokens),
                            superseded_by=sup_by,
                            review_overdue=overdue,
                        ),
                    )
                    for doc, adj_score, sup_by, overdue in ranked[:clamped_limit]
                ]
        finally:
            if owns_index:
                active_index.close()

    enrich_top_k_freshness(top_pairs, root, check_freshness=check_freshness,
                           config_path=config_path, machines_path=machines_path)
    filters_out: dict = {
        "repo": repo if repo is not None else project,
        "type": note_type,
        "include_rejected": include_rejected,
    }
    if project is not None:
        filters_out["project"] = project
    if norm_tags:
        filters_out["tags"] = norm_tags
    if exclude_superseded:
        filters_out["exclude_superseded"] = True
    return {
        "query": query, "folded_query": turkish_fold(query), "backend": backend, "match_mode": match_mode,
        "vault": str(root), "total_indexed": total_indexed, "total_matches": total_matches, "limit": clamped_limit,
        "filters": filters_out,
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
    parser.add_argument("--project", help="Filter results by project/repository id (alias alongside --repo)")
    parser.add_argument("--type", dest="note_type", help="Filter results to a specific note type")
    parser.add_argument("--tag", dest="tags", action="append", default=None, help="Filter results to notes carrying this tag (repeatable)")
    parser.add_argument("--limit", type=int, default=8, help="Maximum results to return (1..50, default 8)")
    parser.add_argument("--no-freshness", action="store_true", help="Skip live Git freshness checks")
    parser.add_argument("--include-rejected", action="store_true", help="Include notes with validity: rejected")
    parser.add_argument("--exclude-superseded", action="store_true", help="Exclude active notes superseded by newer notes")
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
            repo=args.repo, project=args.project, note_type=args.note_type, tags=args.tags, limit=args.limit,
            check_freshness=not args.no_freshness, include_rejected=args.include_rejected,
            exclude_superseded=args.exclude_superseded, backend=args.backend)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Search failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
