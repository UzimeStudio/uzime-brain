import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import (  # noqa: E402
    ISO_DATE_RE,
    Refusal,
    atomic_write,
    configure_utf8_stdio,
    emit_refusal,
    is_iso_date,
    is_link,
    split_frontmatter_raw,
)
from config import load_config
from sources import (
    BASELINE_HISTORY_REASONS,
    check_note,
    compare_sources,
    git,
    has_user_link,
    in_scope,
    paths_from,
)

WORKING_TREE = {"staged", "unstaged", "untracked"}
_DEFAULT_CHECK_NOTE = check_note


def inspection_date(value):
    today = datetime.datetime.now(datetime.timezone.utc).date()
    if value is None:
        return today.isoformat()
    if not isinstance(value, str) or not ISO_DATE_RE.fullmatch(value):
        raise Refusal("date must be an ISO date such as 2026-11-05")
    if not is_iso_date(value):
        raise Refusal("date must be a valid ISO calendar date such as 2026-11-05")
    parsed = datetime.date.fromisoformat(value)
    if parsed > today + datetime.timedelta(days=1):
        raise Refusal("an inspection date cannot be in the future")
    return value


def inspected_paths(values):
    paths = set()
    for value in values:
        norm = value.strip().replace("\\", "/")
        if norm != "/":
            norm = norm.rstrip("/")
        if not norm or norm == "/":
            raise Refusal("list every inspected source path after --inspected")
        paths.add(norm)
    if not paths:
        raise Refusal("list every inspected source path after --inspected")
    return paths


def field_pattern(key):
    return re.compile(rf"^({key}:[ \t]*)([\"']?)([^\s\"']*)(\2)([ \t]*)(?=\r?$)", re.MULTILINE)


def _plain_line_pattern(key):
    return re.compile(rf"^({key}:[ \t]*)([\"']?)([^\s\"']*)(\2)([ \t]*)$")


def _split_frontmatter_parts(text):
    try:
        raw_yaml, body, end = split_frontmatter_raw(text, strict=True)
    except ValueError as error:
        raise Refusal(str(error)) from error
    if raw_yaml is None:
        raise Refusal("note has no YAML frontmatter")
    lines = text.splitlines(keepends=True)
    return lines[0], raw_yaml, lines[end - 1] + body


def rewritten(text, commit, date):
    open_fence, head, tail = _split_frontmatter_parts(text)
    for key, value in (("source_commit", commit), ("verified_on", date)):
        pattern = field_pattern(key)
        if len(pattern.findall(head)) != 1:
            raise Refusal(f"{key} must be one plain 'key: value' line to be edited safely")
        head = pattern.sub(lambda match: f"{match.group(1)}{match.group(2)}{value}{match.group(4)}{match.group(5)}", head)
    return open_fence + head + tail


def _split_line(line):
    content = line.rstrip("\r\n")
    return content, line[len(content):]


def _extract_item_mapping_lines(lines, item_start, item_end, dash_indent):
    first_content, _ = _split_line(lines[item_start])
    inline_match = re.match(rf"^( {{{dash_indent}}}-)( +)(.*)$", first_content)
    bare_match = re.match(rf"^ {{{dash_indent}}}-[ \t]*$", first_content)
    entries = []
    key_indent = None
    if inline_match:
        prefix = inline_match.group(1) + inline_match.group(2)
        rest = inline_match.group(3)
        key_indent = len(prefix)
        if rest and not rest.startswith("#"):
            entries.append((item_start, prefix, rest))
    elif not bare_match:
        raise Refusal("sources entries must be plain block mappings to be edited safely")
    for idx in range(item_start + 1, item_end):
        content, _ = _split_line(lines[idx])
        if not content.strip() or content.lstrip(" \t").startswith("#"):
            continue
        leading = content[:len(content) - len(content.lstrip(" \t"))]
        if "\t" in leading:
            raise Refusal("sources must use space indentation to be edited safely")
        indent = len(leading)
        if indent <= dash_indent:
            raise Refusal("sources entries must be plain block mappings to be edited safely")
        if key_indent is None:
            key_indent = indent
        if indent == key_indent:
            entries.append((idx, leading, content[indent:]))
    return entries


def rewritten_source_entry(text, repo_id, commit, date):
    open_fence, head, tail = _split_frontmatter_parts(text)
    lines = head.splitlines(keepends=True)
    header_indices = [
        idx for idx, line in enumerate(lines)
        if re.fullmatch(r"sources:[ \t]*", _split_line(line)[0])
    ]
    if len(header_indices) != 1:
        raise Refusal("sources must be a single plain block sequence to be edited safely")
    block_start = header_indices[0] + 1
    block_end = block_start
    while block_end < len(lines):
        content, _ = _split_line(lines[block_end])
        if (
            not content.strip()
            or content.lstrip(" \t").startswith("#")
            or re.match(r"^[ \t]*-(?:[ \t]|$)", content)
            or re.match(r"^[ \t]+\S", content)
        ):
            block_end += 1
        else:
            break
    dash_indent = None
    item_starts = []
    for idx in range(block_start, block_end):
        content, _ = _split_line(lines[idx])
        if not content.strip() or content.lstrip(" \t").startswith("#"):
            continue
        leading = content[:len(content) - len(content.lstrip(" \t"))]
        if "\t" in leading:
            raise Refusal("sources must use space indentation to be edited safely")
        if dash_indent is None:
            match = re.match(r"^( *)-(?:[ ]|$)", content)
            if not match:
                raise Refusal("sources must be a plain block sequence to be edited safely")
            dash_indent = len(match.group(1))
            item_starts.append(idx)
        elif re.match(rf"^ {{{dash_indent}}}-(?:[ ]|$)", content):
            item_starts.append(idx)
    if not item_starts:
        raise Refusal("sources must contain at least one plain block entry to be edited safely")
    repo_pat = _plain_line_pattern("repo")
    matched_entries = []
    for pos, item_start in enumerate(item_starts):
        item_end = item_starts[pos + 1] if pos + 1 < len(item_starts) else block_end
        mapping_lines = _extract_item_mapping_lines(lines, item_start, item_end, dash_indent)
        repo_hits = [match.group(3) for _, _, rest in mapping_lines if (match := repo_pat.fullmatch(rest))]
        if len(repo_hits) > 1:
            raise Refusal("each sources entry must have a single plain 'repo: id' line")
        if repo_hits and repo_hits[0] == repo_id:
            matched_entries.append(mapping_lines)
    if len(matched_entries) != 1:
        raise Refusal(f"sources entry for repository {repo_id!r} must be one plain block mapping to be edited safely")
    target_lines = matched_entries[0]
    for key, value in (("commit", commit), ("verified_on", date)):
        pattern = _plain_line_pattern(key)
        hits = [(idx, prefix, match) for idx, prefix, rest in target_lines if (match := pattern.fullmatch(rest))]
        if len(hits) != 1:
            raise Refusal(f"{key} for repository {repo_id!r} must be one plain 'key: value' line to be edited safely")
        idx, prefix, match = hits[0]
        _, eol = _split_line(lines[idx])
        lines[idx] = f"{prefix}{match.group(1)}{match.group(2)}{value}{match.group(4)}{match.group(5)}{eol}"
    return open_fence + "".join(lines) + tail


def _check_affected(affected_paths, inspected):
    affected = {item["path"] for item in affected_paths}
    pending = sorted(item["path"] for item in affected_paths if WORKING_TREE & set(item["changes"]))
    if pending:
        raise Refusal("relevant changes are only in the working tree or index (" + ", ".join(pending) +
                      "); a baseline records a commit, so they must be committed or discarded first. This tool does neither")
    missing = sorted(
        path for path in affected
        if not any(in_scope(path, scope) for scope in inspected)
    )
    if missing:
        raise Refusal("affected sources not listed as inspected: " + ", ".join(missing))


def _verify_paths_at_head(repository, declared_paths, head):
    if not repository or not declared_paths:
        raise Refusal("repository or declared source_paths unavailable for HEAD verification")
    repo = Path(repository)
    try:
        records = paths_from(git(repo, "ls-tree", "-r", "-z", head, "--", *declared_paths))
    except (OSError, ValueError) as error:
        raise Refusal(f"cannot verify declared source paths at HEAD: {error}") from error
    head_paths = []
    for record in records:
        meta, path = record.split("\t", 1)
        mode = meta.split()[0]
        if mode == "160000":
            raise Refusal(f"declared source path {path!r} is a Git submodule at HEAD")
        if mode == "120000":
            raise Refusal(f"declared source path {path!r} is a symbolic link at HEAD")
        head_paths.append(path)
    for scope in declared_paths:
        if not any(in_scope(path, scope) for path in head_paths):
            raise Refusal(
                f"declared source path {scope!r} no longer exists at HEAD; "
                "update source_paths in the note before refreshing"
            )
    return head_paths


def _is_baseline_history_only(reasons):
    return bool(reasons) and all(reason in BASELINE_HISTORY_REASONS for reason in reasons)


def _reverify_hint(reasons):
    if _is_baseline_history_only(reasons):
        return (
            "; after a squash-merge, rebase, or shallow clone, inspect every declared path in source_paths "
            "at HEAD and re-run with --reverify"
        )
    return ""


def _check_all_declared_inspected(declared_paths, head_paths, inspected):
    missing = []
    for scope in declared_paths:
        if any(in_scope(scope, insp) for insp in inspected):
            continue
        scoped_head_files = [hp for hp in head_paths if in_scope(hp, scope)]
        if scoped_head_files and all(any(in_scope(hp, insp) for insp in inspected) for hp in scoped_head_files):
            continue
        missing.append(scope)
    if missing:
        raise Refusal(
            "--reverify requires --inspected to cover all declared source_paths; missing: " + ", ".join(missing)
        )


def _verify_reverify_at_head(repository, declared_paths, inspected, *, repo_id=None):
    prefix = f"for repository {repo_id!r}: " if repo_id is not None else ""
    if not repository or not declared_paths:
        raise Refusal(f"cannot --reverify {prefix}repository mapping or declared source_paths unavailable")
    repo = Path(repository)
    try:
        checked_head, live_affected = compare_sources(repo, declared_paths, None)
    except (OSError, ValueError) as error:
        msg = str(error)
        if msg.startswith("source scope absent from baseline and working tree: "):
            scope = msg.split(": ", 1)[1]
            raise Refusal(
                f"declared source path {scope} no longer exists at HEAD; "
                "update source_paths in the note before refreshing"
            ) from error
        raise Refusal(f"cannot --reverify {prefix}{error}") from error
    if live_affected:
        dirty = ", ".join(sorted(item["path"] for item in live_affected))
        raise Refusal(
            f"--reverify requires a clean working tree in declared scope ({dirty}); "
            "commit, stash, or discard local changes first"
        )
    if all(any(in_scope(scope, insp) for insp in inspected) for scope in declared_paths):
        return checked_head
    head_paths = _verify_paths_at_head(repo, declared_paths, checked_head)
    _check_all_declared_inspected(declared_paths, head_paths, inspected)
    return checked_head


def _other_entries_signature(result, skip_repo):
    return [
        (sub["repo"], sub.get("source_commit"), sub.get("verified_on"), sub.get("source_paths"))
        for sub in result.get("sources", [])
        if sub["repo"] != skip_repo
    ]


def _call_check_note(config, note, *, repo_id=None, toplevel_cache=None):
    if check_note is _DEFAULT_CHECK_NOTE:
        return check_note(
            config,
            note,
            only_repo=(False if repo_id is None else repo_id),
            toplevel_cache=toplevel_cache,
        )
    return check_note(config, note)


def plan(config, note, inspected, date, *, repo_id=None, reverify=False, toplevel_cache=None):
    resolved_date = inspection_date(date)
    result, skipped = _call_check_note(config, note, repo_id=repo_id, toplevel_cache=toplevel_cache)
    if result is None:
        raise Refusal(skipped["reason"] + "; there is no source baseline to refresh")
    if "sources" in result:
        if repo_id is None:
            repos = ", ".join(result.get("repos", []))
            raise Refusal(
                f"this note tracks multiple repositories ({repos}); pass --repo <id> to refresh one repository baseline at a time"
            )
        entry = next((sub for sub in result["sources"] if sub["repo"] == repo_id), None)
        if entry is None:
            raise Refusal(f"repository {repo_id!r} is not listed in this note's sources")
        if entry["state"] == "cannot_verify":
            if not reverify or not _is_baseline_history_only(entry["reasons"]):
                hint = "" if reverify else _reverify_hint(entry["reasons"])
                raise Refusal(
                    f"the checker cannot establish the comparison for repository {repo_id!r}: "
                    + "; ".join(entry["reasons"])
                    + hint
                )
            head = _verify_reverify_at_head(
                entry.get("repository"), entry.get("source_paths"), inspected, repo_id=repo_id
            )
            return result, {
                "repo": repo_id,
                "entry": entry,
                "source_commit": head,
                "verified_on": resolved_date,
            }
        if reverify:
            _check_affected(entry["affected_paths"], inspected)
            head = _verify_reverify_at_head(
                entry.get("repository"), entry.get("source_paths"), inspected, repo_id=repo_id
            )
            if entry["state"] == "no_tracked_source_change_detected" and entry.get("source_commit") == head:
                return result, None
            return result, {
                "repo": repo_id,
                "entry": entry,
                "source_commit": head,
                "verified_on": resolved_date,
            }
        if entry["state"] == "no_tracked_source_change_detected":
            return result, None
        _check_affected(entry["affected_paths"], inspected)
        _verify_paths_at_head(entry.get("repository"), entry.get("source_paths"), entry["head"])
        return result, {
            "repo": repo_id,
            "entry": entry,
            "source_commit": entry["head"],
            "verified_on": resolved_date,
        }
    if repo_id is not None and result.get("repo") is not None and result.get("repo") != repo_id:
        raise Refusal(f"note belongs to repository {result.get('repo')!r}, not {repo_id!r}")
    if result["state"] == "cannot_verify":
        if not reverify or not _is_baseline_history_only(result["reasons"]):
            hint = "" if reverify else _reverify_hint(result["reasons"])
            raise Refusal("the checker cannot establish the comparison: " + "; ".join(result["reasons"]) + hint)
        head = _verify_reverify_at_head(result.get("repository"), result.get("source_paths"), inspected)
        return result, {"source_commit": head, "verified_on": resolved_date}
    if repo_id is not None and result.get("repo") != repo_id:
        raise Refusal(f"note belongs to repository {result.get('repo')!r}, not {repo_id!r}")
    if reverify:
        _check_affected(result["affected_paths"], inspected)
        head = _verify_reverify_at_head(result.get("repository"), result.get("source_paths"), inspected)
        if result["state"] == "no_tracked_source_change_detected" and result.get("source_commit") == head:
            return result, None
        return result, {"source_commit": head, "verified_on": resolved_date}
    if result["state"] == "no_tracked_source_change_detected":
        return result, None
    _check_affected(result["affected_paths"], inspected)
    _verify_paths_at_head(result.get("repository"), result.get("source_paths"), result["head"])
    return result, {"source_commit": result["head"], "verified_on": resolved_date}


def refresh(
    config_path,
    note_path,
    inspected,
    date,
    apply,
    *,
    repo_id=None,
    machines_path=None,
    reverify=False,
    toplevel_cache=None,
):
    config = load_config(config_path, machines_path=machines_path)
    note = Path(os.path.abspath(Path(note_path).expanduser()))
    if is_link(note) or has_user_link(note):
        raise Refusal("target note or parent folder is a symbolic link; refusing to modify it")
    inspected_set = inspected_paths(inspected)
    tl_cache = {} if toplevel_cache is None else toplevel_cache
    result, change = plan(
        config,
        note,
        inspected_set,
        date,
        repo_id=repo_id,
        reverify=reverify,
        toplevel_cache=tl_cache,
    )
    is_multi = "sources" in result
    report = {"note": str(note), "applied": False}
    if is_multi:
        report["repo"] = repo_id
    if change is None:
        report["status"] = "nothing_to_refresh"
        return report
    original = note.read_bytes()
    if is_multi:
        entry = change["entry"]
        updated = rewritten_source_entry(original.decode("utf-8"), repo_id, change["source_commit"], change["verified_on"])
        report.update(
            status="would_refresh",
            inspected=sorted(inspected_set),
            affected=[item["path"] for item in entry["affected_paths"]],
            source_commit={"from": entry["source_commit"], "to": change["source_commit"]},
            verified_on={"from": entry["verified_on"], "to": change["verified_on"]},
        )
    else:
        updated = rewritten(original.decode("utf-8"), change["source_commit"], change["verified_on"])
        report.update(
            status="would_refresh",
            inspected=sorted(inspected_set),
            affected=[item["path"] for item in result["affected_paths"]],
            source_commit={"from": result["source_commit"], "to": change["source_commit"]},
            verified_on={"from": result["verified_on"], "to": change["verified_on"]},
        )
    if not apply:
        return report
    atomic_write(note, updated.encode("utf-8"))
    after, _ = _call_check_note(config, note, repo_id=repo_id, toplevel_cache=tl_cache)
    if is_multi:
        after_entry = (
            next((sub for sub in after.get("sources", []) if sub["repo"] == repo_id), None)
            if after is not None and "sources" in after
            else None
        )
        confirmed = (
            after_entry is not None
            and after_entry["state"] == "no_tracked_source_change_detected"
            and _other_entries_signature(after, repo_id) == _other_entries_signature(result, repo_id)
        )
    else:
        confirmed = after is not None and after["state"] == "no_tracked_source_change_detected"
    if not confirmed:
        atomic_write(note, original)
        raise Refusal("the checker did not confirm the new baseline (sources may have changed during the update); the note was restored")
    report.update(status="refreshed", applied=True)
    return report


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Advance a note's verification baseline after its changed sources were inspected")
    parser.add_argument("config", type=Path)
    parser.add_argument("note", type=Path)
    parser.add_argument("--machines", type=Path, default=None, help="Optional machines.toml mapping file for brain.toml")
    parser.add_argument("--repo", default=None, help="Repository id to refresh inside a multi-repo note's sources list")
    parser.add_argument("--inspected", nargs="+", required=True, metavar="PATH",
                        help="every affected repository-relative source path you actually inspected")
    parser.add_argument("--date", help="ISO inspection date; defaults to today (UTC)")
    parser.add_argument(
        "--reverify",
        action="store_true",
        help="re-anchor baseline to HEAD after squash-merge or rebase once all declared source_paths are clean and inspected",
    )
    parser.add_argument("--apply", action="store_true", help="write the two frontmatter fields; without it nothing changes")
    args = parser.parse_args(argv)
    try:
        report = refresh(
            args.config,
            args.note,
            args.inspected,
            args.date,
            args.apply,
            repo_id=args.repo,
            machines_path=args.machines,
            reverify=args.reverify,
        )
    except Refusal as error:
        return emit_refusal(error)
    except (OSError, ValueError, UnicodeDecodeError) as error:
        print(f"Cannot refresh baseline: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
