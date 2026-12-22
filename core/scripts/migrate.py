import argparse
import datetime
import json
import re
import subprocess
import sys
from contextlib import suppress
from pathlib import Path

import yaml

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
_PRODUCT_DIR = str(Path(__file__).resolve().parents[2])
for _p in (_PRODUCT_DIR, _SCRIPTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.scripts._common import (  # noqa: E402
    ID_RE as SAFE_ID,
    _sync_sibling_alias,
    configure_utf8_stdio,
    has_symlink_ancestor,
    is_iso_date,
    is_link,
    iter_markdown_notes,
    parse_frontmatter,
    run_git,
    split_frontmatter_raw,
)
_sync_sibling_alias("config")
_sync_sibling_alias("sources")
from core.scripts.config import load_config  # noqa: E402
from core.scripts.sources import has_user_link  # noqa: E402
_sync_sibling_alias("config")
_sync_sibling_alias("sources")
_sync_sibling_alias("migrate", sys.modules.get(__name__))

SOURCE_PATHS = ("source_paths", "kaynak_yollar", "sources", "source_files")
COMMIT = ("source_commit", "kaynak_commit", "commit")
VERIFIED = ("verified_on", "dogrulandi", "verified", "last_verified")
WIKILINK = re.compile(r"(!?)\[\[([^\]|#\n]+)(#[^\]|\n]*)?(?:\|([^\]\n]*))?\]\]")
MARKDOWN_LINK = re.compile(r"(!?)\[([^\]\n]*)\]\((?!https?:|mailto:|#)([^)\s]+)\)")
FENCE_OPEN = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")


def first(data, keys):
    for key in keys:
        if data.get(key) not in (None, "", []):
            return data[key]
    return None


def split_note(path):
    text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    raw_yaml, body, _ = split_frontmatter_raw(text, strict=False)
    if raw_yaml is not None:
        return parse_frontmatter(raw_yaml, raw_string_keys=COMMIT), body
    return {}, text


def full_commit(repository, value, *, cache=None):
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{7,64}", value):
        return None
    if cache is not None and value in cache:
        return cache[value]
    result = run_git(repository, "rev-parse", "--verify", "--quiet", f"{value}^{{commit}}", timeout=10, check=False)
    resolved = result.stdout.strip() if result.returncode == 0 else None
    if cache is not None:
        cache[value] = resolved
    return resolved


def iso_date(value):
    if is_iso_date(value):
        return value.isoformat() if isinstance(value, datetime.date) else value
    return None


def choose_card(notes, folder, card):
    if card:
        candidate = folder / card
        if is_link(candidate) or has_symlink_ancestor(candidate, folder):
            raise ValueError("--card must name a Markdown note inside the source folder")
        chosen = candidate.resolve()
        if chosen not in notes:
            raise ValueError("--card must name a Markdown note inside the source folder")
        return chosen
    named = [note for note in notes if note.stem == folder.name]
    if len(named) == 1:
        return named[0]
    raise ValueError("cannot tell which note is the project card; name it with --card")


def _split_fenced_blocks(body):
    lines = body.splitlines(keepends=True)
    buffer = []
    fence_char = None
    fence_len = 0
    for line in lines:
        stripped = line.rstrip("\r\n")
        if fence_char is None:
            match = FENCE_OPEN.match(stripped)
            if match:
                marker, rest = match.group(1), match.group(2)
                if marker[0] != "`" or "`" not in rest:
                    if buffer:
                        yield False, "".join(buffer)
                        buffer = []
                    fence_char, fence_len = marker[0], len(marker)
                    buffer.append(line)
                    continue
            buffer.append(line)
        else:
            buffer.append(line)
            if re.fullmatch(rf"[ ]{{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*", stripped):
                yield True, "".join(buffer)
                buffer = []
                fence_char = None
                fence_len = 0
    if buffer:
        yield fence_char is not None, "".join(buffer)


def _find_closing_backticks(text, start, count):
    index = start
    length = len(text)
    while index < length:
        pos = text.find("`", index)
        if pos == -1:
            return -1
        end = pos
        while end < length and text[end] == "`":
            end += 1
        if end - pos == count:
            return pos
        index = end
    return -1


def _rewrite_non_fenced(chunk, wiki, markdown):
    out = []
    index = 0
    length = len(chunk)
    while index < length:
        char = chunk[index]
        if char == "`":
            end = index
            while end < length and chunk[end] == "`":
                end += 1
            count = end - index
            close = _find_closing_backticks(chunk, end, count)
            if close != -1:
                out.append(chunk[index:close + count])
                index = close + count
            else:
                out.append(chunk[index:end])
                index = end
            continue
        if char in ("!", "["):
            match = WIKILINK.match(chunk, index)
            if match:
                out.append(wiki(match))
                index = match.end()
                continue
            match = MARKDOWN_LINK.match(chunk, index)
            if match:
                out.append(markdown(match))
                index = match.end()
                continue
        next_pos = length
        for needle in ("`", "!", "["):
            found = chunk.find(needle, index + 1)
            if found != -1 and found < next_pos:
                next_pos = found
        out.append(chunk[index:next_pos])
        index = next_pos
    return "".join(out)


def rewrite_links(body, renamed, imported, outside):
    def wiki(match):
        embed, target, heading, alias = match.groups()
        stem = target.strip().split("/")[-1].removesuffix(".md")
        if stem in imported:
            new = renamed.get(stem, stem)
            label = alias if alias is not None else (target if new != stem else None)
            return f"{embed}[[{new}{heading or ''}{'|' + label if label is not None else ''}]]"
        outside.append(match.group(0))
        return alias or (target + (heading or "")).strip()

    def markdown(match):
        embed, label, target = match.groups()
        stem = Path(target.split("#", 1)[0]).stem.replace("%20", " ")
        if stem in imported and target.split("#", 1)[0].endswith(".md"):
            return f"{embed}[[{renamed.get(stem, stem)}|{label}]]" if label else f"{embed}[[{renamed.get(stem, stem)}]]"
        outside.append(match.group(0))
        return label or target

    return "".join(
        chunk if fenced else _rewrite_non_fenced(chunk, wiki, markdown)
        for fenced, chunk in _split_fenced_blocks(body)
    )


def plan(config, source, repo_id, projects, card):
    if repo_id not in config["repos"]:
        raise ValueError(f"repository id {repo_id!r} is not mapped in configuration; map it first")
    if not SAFE_ID.fullmatch(repo_id):
        raise ValueError("repository id must be lowercase letters, digits and hyphens")
    raw_source = Path(source).expanduser()
    if is_link(raw_source) or has_user_link(raw_source):
        raise ValueError("source folder must not be a symbolic link")
    folder = raw_source.resolve()
    if not folder.is_dir():
        raise ValueError("source folder is missing")
    raw_projects = Path(projects).expanduser()
    if is_link(raw_projects) or has_user_link(raw_projects):
        raise ValueError("projects folder must not be a symbolic link")
    destination = raw_projects.absolute() / repo_id
    if destination.exists() or is_link(destination):
        raise ValueError(f"{destination} already exists; nothing is merged into an existing project")
    notes = sorted(
        path.resolve()
        for path in iter_markdown_notes(folder)
        if not is_link(path)
        and not has_symlink_ancestor(path, folder)
        and path.resolve().is_relative_to(folder)
    )
    if not notes:
        raise ValueError("the source folder has no Markdown notes")
    stems = [note.stem for note in notes]
    duplicates = sorted({stem for stem in stems if stems.count(stem) > 1})
    if duplicates:
        raise ValueError("two notes share a name, so links between them are ambiguous: " + ", ".join(duplicates))
    card_note = choose_card(notes, folder, card)
    renamed = {card_note.stem: repo_id}
    imported = set(stems)
    repository = config["repos"][repo_id]
    commit_cache = {}
    items = []
    for note in notes:
        data, body = split_note(note)
        paths = first(data, SOURCE_PATHS)
        is_card = note == card_note
        kind = "project" if is_card else "compiled" if paths else "written"
        warnings, outside = [], []
        frontmatter = {"title": data.get("title") or note.stem, "type": kind, "repo": repo_id}
        if kind != "written":
            listed = [paths] if isinstance(paths, str) else paths if isinstance(paths, list) else []
            listed = [str(item) for item in listed if str(item).strip()]
            commit = full_commit(repository, first(data, COMMIT), cache=commit_cache)
            verified = iso_date(first(data, VERIFIED))
            if listed and commit and verified:
                frontmatter.update(source_paths=listed, source_commit=commit, verified_on=verified)
            else:
                frontmatter.update(source_paths=listed, source_commit=None, verified_on=None)
                if kind == "compiled" or listed:
                    warnings.append("kept unverified: the old note had no source paths, commit or date that this repository confirms")
            if is_card:
                frontmatter["task_source"] = None
                warnings.append("task location not chosen yet; Add Project asks for it")
        kept = {key: value for key, value in data.items()
                if key not in {*SOURCE_PATHS, *COMMIT, *VERIFIED, "title", "type", "repo", "task_source"}}
        frontmatter.update(kept)
        text = "---\n" + yaml.safe_dump(frontmatter, allow_unicode=True, sort_keys=False) + "---\n" + rewrite_links(body, renamed, imported, outside)
        target = destination / (f"{repo_id}.md" if is_card else ("compiled" if kind == "compiled" else "notes") + f"/{note.name}")
        items.append({"source": str(note), "target": str(target), "type": kind,
                      "verified": bool(frontmatter.get("source_commit")), "warnings": warnings,
                      "links_outside": outside, "text": text})
    return destination, items


def apply(destination, items):
    made = []
    try:
        for folder in sorted({destination} | {Path(item["target"]).parent for item in items}, key=lambda path: len(path.parts)):
            folder.mkdir()
            made.append(folder)
        for item in items:
            with open(item["target"], "x", encoding="utf-8", newline="\n") as stream:
                stream.write(item["text"])
            made.append(Path(item["target"]))
    except OSError:
        for path in reversed(made):
            with suppress(OSError):
                path.rmdir() if path.is_dir() else path.unlink(missing_ok=True)
        raise


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Convert one project's notes from an existing Obsidian vault into Brain's project-note format; preview unless --apply")
    parser.add_argument("config", type=Path, help="Path to vault.toml, brain.toml, or a vault directory; the repository must already be mapped")
    parser.add_argument("source", type=Path, help="the folder that holds this project's notes in the old vault; it is only read")
    parser.add_argument("--machines", type=Path, default=None, help="Optional machines.toml mapping file for brain.toml")
    parser.add_argument("--repo", required=True, help="the repository id from the configuration")
    parser.add_argument("--projects", type=Path, required=True, help="Brain's project-note folder, such as vault/projects")
    parser.add_argument("--card", help="the old note to use as the project card, relative to the source folder")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config, machines_path=args.machines)
        destination, items = plan(config, args.source, args.repo, args.projects, args.card)
        if args.apply:
            apply(destination, items)
    except (OSError, ValueError, subprocess.TimeoutExpired, yaml.YAMLError) as error:
        print(f"Cannot convert the notes: {error}", file=sys.stderr)
        return 2
    report = {"destination": str(destination), "applied": args.apply,
              "summary": {kind: sum(1 for item in items if item["type"] == kind) for kind in ("project", "compiled", "written")}
              | {"verified": sum(1 for item in items if item["verified"]),
                 "links_outside": sum(len(item["links_outside"]) for item in items)},
              "notes": [{key: value for key, value in item.items() if key != "text"} for item in items]}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
