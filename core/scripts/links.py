import argparse
import json
import os
import re
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt

_PRODUCT_DIR = str(Path(__file__).resolve().parents[2])
if _PRODUCT_DIR not in sys.path:
    sys.path.insert(0, _PRODUCT_DIR)
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
_SCRIPTS = _SCRIPTS_DIR
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
_SELF_MOD = sys.modules.get(__name__)
if _SELF_MOD is not None and __name__ in ("links", "core.scripts.links"):
    sys.modules.setdefault("links", _SELF_MOD)
    sys.modules.setdefault("core.scripts.links", _SELF_MOD)
for _sib in ("_common",):
    _loaded = sys.modules.get(_sib)
    if (
        _loaded is not None
        and f"core.scripts.{_sib}" not in sys.modules
        and getattr(_loaded, "__file__", None)
        and Path(_loaded.__file__).resolve().parent == Path(_SCRIPTS_DIR)
    ):
        sys.modules[f"core.scripts.{_sib}"] = _loaded

from core.scripts._common import (  # noqa: E402
    SKIP_DIRS,
    _scan_error,
    configure_utf8_stdio,
    is_link,
    parse_frontmatter,
    split_frontmatter_raw,
)

if "core.scripts._common" in sys.modules:
    sys.modules.setdefault("_common", sys.modules["core.scripts._common"])

WIKI = re.compile(r'!?\[\[([^\]\n]+)\]\]')
_SLUG_STRIP_RE = re.compile(r'[^\w\s-]', re.UNICODE)
_HTML_ID_RE = re.compile(r'\b(?:id|name)\s*=\s*["\']([^"\']+)["\']')


def _build_parser():
    parser = MarkdownIt('commonmark')
    validate = parser.validateLink
    parser.validateLink = lambda target: target.lower().startswith('file:') or validate(target)
    return parser


_PARSER = _build_parser()


def github_slug(heading_text: str) -> str:
    cleaned = _SLUG_STRIP_RE.sub('', heading_text.strip().lower())
    return cleaned.replace('\t', ' ').replace(' ', '-')


def _inline_plain_text(inline_token) -> str:
    children = getattr(inline_token, 'children', None)
    if not children:
        return inline_token.content or ''
    parts = []
    for child in children:
        if child.type in ('text', 'code_inline', 'image'):
            parts.append(child.content)
        elif child.type in ('softbreak', 'hardbreak'):
            parts.append(' ')
    return ''.join(parts)


def heading_slugs(text: str) -> frozenset[str]:
    raw_yaml, body, _ = split_frontmatter_raw(text, strict=False)
    content = body if raw_yaml is not None else text
    tokens = _PARSER.parse(content)
    seen_counts: dict[str, int] = {}
    slugs: set[str] = set()
    idx = 0
    total = len(tokens)
    while idx < total:
        tok = tokens[idx]
        if tok.type == 'heading_open' and idx + 1 < total and tokens[idx + 1].type == 'inline':
            plain = _inline_plain_text(tokens[idx + 1])
            base = github_slug(plain)
            if base:
                count = seen_counts.get(base, 0)
                seen_counts[base] = count + 1
                exact = base if count == 0 else f'{base}-{count}'
                slugs.add(exact)
                collapsed = re.sub(r'-+', '-', exact).strip('-')
                if collapsed:
                    slugs.add(collapsed)
            idx += 2
            continue
        if tok.type in ('html_block', 'html_inline') and tok.content:
            slugs.update(_HTML_ID_RE.findall(tok.content))
        elif tok.type == 'inline' and tok.children:
            for child in tok.children:
                if child.type == 'html_inline' and child.content:
                    slugs.update(_HTML_ID_RE.findall(child.content))
        idx += 1
    return frozenset(slugs)


def _headings_for_note(target_path: Path, *, texts=None, headings_cache=None) -> frozenset[str]:
    if headings_cache is not None and target_path in headings_cache:
        return headings_cache[target_path]
    if texts is not None and target_path in texts:
        text = texts[target_path]
    else:
        text = target_path.read_text(encoding='utf-8-sig')
    slugs = heading_slugs(text)
    if headings_cache is not None:
        headings_cache[target_path] = slugs
    return slugs


def files_in(root, *, link_check=None):
    check_fn = is_link if link_check is None else link_check
    files = []
    for directory, dirs, names in os.walk(root, onerror=_scan_error):
        current = Path(directory)
        dirs[:] = sorted(
            name for name in dirs
            if not name.startswith('.') and name not in SKIP_DIRS and not check_fn(current / name)
        )
        files.extend(current / name for name in sorted(names) if not name.startswith('.'))
    return files


def _extract_aliases(text):
    raw_yaml, _, _ = split_frontmatter_raw(text, strict=False)
    if raw_yaml is None or ('aliases' not in raw_yaml and '\\' not in raw_yaml):
        return []
    try:
        meta = parse_frontmatter(raw_yaml)
    except Exception:
        return []
    if not isinstance(meta, dict):
        return []
    raw_aliases = meta.get('aliases')
    if not isinstance(raw_aliases, list):
        return []
    result = []
    for item in raw_aliases:
        if isinstance(item, str) and item.strip():
            result.append(item.strip())
    return result


def build_link_index(roots, *, link_check=None):
    check_fn = is_link if link_check is None else link_check
    files_by_root = {}
    texts = {}
    errors = {}
    names = {}
    for raw_root in roots:
        resolved_root = Path(raw_root).resolve()
        if resolved_root in files_by_root:
            continue
        root_files = files_in(resolved_root, link_check=check_fn)
        files_by_root[resolved_root] = root_files
        for path in root_files:
            if check_fn(path):
                continue
            names.setdefault(path.name, set()).add(path)
            if path.suffix.lower() == '.md':
                names.setdefault(path.stem, set()).add(path)
                try:
                    text = path.read_text(encoding='utf-8-sig')
                    texts[path] = text
                except (OSError, ValueError) as error:
                    errors[path] = str(error)
                    continue
                for alias in _extract_aliases(text):
                    names.setdefault(alias, set()).add(path)
                    if alias.lower().endswith('.md'):
                        names.setdefault(alias[:-3], set()).add(path)
    return {
        'files_by_root': files_by_root,
        'texts': texts,
        'errors': errors,
        'names': names,
        'headings': {},
    }


def _walk_candidate(base, rel_path, *, allowed_roots, boundary, link_check):
    parts = [part for part in PurePosixPath(rel_path).parts if part not in ('', '.')]
    if not parts:
        return base, 'ok'
    current = base
    if link_check(current):
        return None, 'traverses_link'
    for idx, part in enumerate(parts):
        is_last = idx == len(parts) - 1
        if part == '..':
            if link_check(current):
                return None, 'traverses_link'
            parent = current.parent
            if parent == current or (boundary is not None and not parent.is_relative_to(boundary)):
                return None, 'escaped'
            if link_check(parent):
                return None, 'traverses_link'
            current = parent
        else:
            nxt = current / part
            if not is_last:
                if link_check(nxt):
                    return None, 'traverses_link'
                if not nxt.exists():
                    fallback = (current / PurePosixPath(*parts[idx:])).resolve()
                    if not any(fallback.is_relative_to(ar) for ar in allowed_roots):
                        return None, 'escaped'
                    return None, 'missing'
                current = nxt
            else:
                return nxt, 'ok'
    return current, 'ok'


def destinations(text):
    raw_yaml, body, end = split_frontmatter_raw(text, strict=False)
    if raw_yaml is not None:
        text = '\n' * end + body
    for block in _PARSER.parse(text):
        if block.type != 'inline':
            continue
        line = block.map[0] + 1
        depth = 0
        for token in block.children or []:
            if token.type == 'link_open':
                depth += 1
                yield token.attrGet('href'), False, line
            elif token.type == 'link_close':
                depth -= 1
            elif token.type == 'image':
                yield token.attrGet('src'), False, line
            elif token.type == 'text' and depth == 0:
                for match in WIKI.finditer(token.content):
                    yield match.group(1).split('|', 1)[0], True, line


def resolve_target_detail(
    root,
    note,
    target,
    wiki,
    names,
    *,
    peer_roots=None,
    link_check=None,
    texts=None,
    headings_cache=None,
):
    if not target:
        return None, None
    check_fn = is_link if link_check is None else link_check
    if not wiki and PureWindowsPath(target).drive:
        return None, 'machine-absolute file links are not portable'
    if not wiki:
        parsed_url = urlsplit(target)
        if parsed_url.scheme:
            if parsed_url.scheme.lower() == 'file':
                return None, 'file URI links are not portable; use a local relative path'
            return None, None
        path = unquote(parsed_url.path)
        fragment = unquote(parsed_url.fragment).strip()
    else:
        clean_wiki = target.split('|', 1)[0]
        raw_path, has_hash, raw_frag = clean_wiki.partition('#')
        path = unquote(raw_path)
        fragment = unquote(raw_frag).strip() if has_hash else ''
    if not path:
        return None, None
    if '\\' in path or '\0' in path or PureWindowsPath(path).drive:
        return None, 'local link paths must use portable forward slashes'
    peers = {k: Path(v).resolve() for k, v in (peer_roots or {}).items()}
    allowed_roots = tuple(dict.fromkeys((root, *peers.values())))
    if len(allowed_roots) == 1:
        boundary = root
    else:
        common = Path(os.path.commonpath([str(ar) for ar in allowed_roots]))
        boundary = common if common.parent != common else None
    if wiki and '/' not in path:
        candidates = names.get(path, set())
    else:
        value = path.lstrip('/')
        probes = []
        if wiki:
            probes.append((root, value))
            first, sep, rest = value.partition('/')
            if sep and rest and first in peers:
                probes.append((peers[first], rest))
            probes.append((note.parent, value))
        elif path.startswith('/'):
            probes.append((root, value))
        else:
            probes.append((note.parent, value))
        candidates = set()
        statuses = []
        for base, rel_val in probes:
            cand, status = _walk_candidate(
                base,
                rel_val,
                allowed_roots=allowed_roots,
                boundary=boundary,
                link_check=check_fn,
            )
            statuses.append(status)
            if status != 'ok' or cand is None:
                continue
            options = [cand]
            if wiki and not cand.suffix:
                options.append(cand.with_suffix('.md'))
            candidates.update(option for option in options if option.exists())
        if not candidates:
            if 'traverses_link' in statuses or 'escaped' in statuses:
                return None, 'local link escapes the selected root'
            return None, 'local target does not exist'
    if not candidates:
        return None, 'local target does not exist'
    resolved = {candidate.resolve() for candidate in candidates}
    if any(not any(res.is_relative_to(ar) for ar in allowed_roots) for res in resolved):
        return None, 'local link escapes the selected root'
    if any(check_fn(candidate) for candidate in candidates):
        return None, 'symlinked notes are not inspected'
    if len(resolved) != 1:
        return None, 'wikilink target is ambiguous; use a qualified path'
    target_file = next(iter(resolved))
    if not target_file.exists():
        return None, 'local target does not exist'
    if fragment and target_file.is_file() and target_file.suffix.lower() == '.md':
        slugs = _headings_for_note(target_path=target_file, texts=texts, headings_cache=headings_cache)
        if wiki:
            wiki_slug = github_slug(fragment)
            wiki_collapsed = re.sub(r'-+', '-', wiki_slug).strip('-')
            matched = fragment in slugs or wiki_slug in slugs or (bool(wiki_collapsed) and wiki_collapsed in slugs)
        else:
            matched = fragment in slugs
        if not matched:
            return target_file, f'heading anchor #{fragment} does not exist in target note'
    return target_file, None


def resolve_target(
    root,
    note,
    target,
    wiki,
    names,
    *,
    peer_roots=None,
    link_check=None,
    texts=None,
    headings_cache=None,
):
    _, reason = resolve_target_detail(
        root,
        note,
        target,
        wiki,
        names,
        peer_roots=peer_roots,
        link_check=link_check,
        texts=texts,
        headings_cache=headings_cache,
    )
    return reason


def check_links(root, *, peer_roots=None, link_check=None, _index=None):
    check_fn = is_link if link_check is None else link_check
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError('link root must be an accessible directory')
    peers = {k: Path(v).resolve() for k, v in (peer_roots or {}).items()}
    all_roots = tuple(dict.fromkeys((root, *peers.values())))
    index = _index if _index is not None else build_link_index(all_roots, link_check=check_fn)
    files = index['files_by_root'][root]
    names = index['names']
    texts = index['texts']
    errors = index['errors']
    headings_cache = index.setdefault('headings', {})
    findings = []
    notes = [path for path in files if path.suffix.lower() == '.md']
    for note in notes:
        record = {'note': note.relative_to(root).as_posix()}
        try:
            if check_fn(note):
                raise ValueError('symlinked notes are not inspected')
            if note in errors:
                raise ValueError(errors[note])
            text = texts[note] if note in texts else note.read_text(encoding='utf-8-sig')
            for target, wiki, line in destinations(text):
                reason = resolve_target(
                    root,
                    note,
                    target,
                    wiki,
                    names,
                    peer_roots=peers,
                    link_check=check_fn,
                    texts=texts,
                    headings_cache=headings_cache,
                )
                if reason:
                    findings.append({**record, 'line': line, 'target': target, 'reason': reason})
        except (OSError, ValueError) as error:
            findings.append({**record, 'reason': str(error)})
    return {'checked_notes': len(notes), 'findings': findings}


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description='Read-only local Markdown and Obsidian target checks')
    parser.add_argument('root', type=Path)
    args = parser.parse_args(argv)
    try:
        report = check_links(args.root)
    except (OSError, ValueError) as error:
        print(f'Cannot inspect links: {error}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return int(bool(report['findings']))


if __name__ == '__main__':
    sys.exit(main())
