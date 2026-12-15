import argparse
import json
import os
import re
import sys
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

from _common import SKIP_DIRS, _scan_error, configure_utf8_stdio, is_link, split_frontmatter_raw

WIKI = re.compile(r'!?\[\[([^\]\n]+)\]\]')


def _build_parser():
    parser = MarkdownIt('commonmark')
    validate = parser.validateLink
    parser.validateLink = lambda target: target.lower().startswith('file:') or validate(target)
    return parser


_PARSER = _build_parser()


def files_in(root):
    files = []
    for directory, dirs, names in os.walk(root, onerror=_scan_error):
        current = Path(directory)
        dirs[:] = sorted(
            name for name in dirs
            if not name.startswith('.') and name not in SKIP_DIRS and not is_link(current / name)
        )
        files.extend(current / name for name in sorted(names) if not name.startswith('.'))
    return files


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


def resolve_target(root, note, target, wiki, names):
    if not target:
        return None
    if not wiki and PureWindowsPath(target).drive:
        return 'machine-absolute file links are not portable'
    if not wiki and urlsplit(target).scheme:
        return 'file URI links are not portable; use a local relative path' if urlsplit(target).scheme.lower() == 'file' else None
    path = unquote(target.split('#', 1)[0] if wiki else urlsplit(target).path)
    if not path:
        return None
    if '\\' in path or '\0' in path or PureWindowsPath(path).drive:
        return 'local link paths must use portable forward slashes'
    if wiki and '/' not in path:
        candidates = names.get(path, set())
    else:
        bases = (root, note.parent) if wiki else (root if path.startswith('/') else note.parent,)
        value = path.lstrip('/')
        candidates = set()
        for base in bases:
            candidate = base / value
            options = [candidate]
            if wiki and not candidate.suffix:
                options.append(candidate.with_suffix('.md'))
            candidates.update(option for option in options if option.exists())
        if not candidates:
            candidate = (bases[0] / value).resolve()
            if not candidate.is_relative_to(root):
                return 'local link escapes the selected root'
    if not candidates:
        return 'local target does not exist'
    resolved = {candidate.resolve() for candidate in candidates}
    if any(not candidate.is_relative_to(root) for candidate in resolved):
        return 'local link escapes the selected root'
    if len(resolved) != 1:
        return 'wikilink target is ambiguous; use a qualified path'
    if not next(iter(resolved)).exists():
        return 'local target does not exist'
    return None


def check_links(root):
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError('link root must be an accessible directory')
    files = files_in(root)
    names = {}
    for path in files:
        names.setdefault(path.name, set()).add(path)
        if path.suffix.lower() == '.md':
            names.setdefault(path.stem, set()).add(path)
    findings = []
    notes = [path for path in files if path.suffix.lower() == '.md']
    for note in notes:
        record = {'note': note.relative_to(root).as_posix()}
        try:
            if is_link(note):
                raise ValueError('symlinked notes are not inspected')
            text = note.read_text(encoding='utf-8-sig')
            for target, wiki, line in destinations(text):
                reason = resolve_target(root, note, target, wiki, names)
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
