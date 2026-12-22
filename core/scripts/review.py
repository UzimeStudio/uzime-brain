import argparse
import datetime
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

import yaml

_PRODUCT_DIR = str(Path(__file__).resolve().parents[2])
if _PRODUCT_DIR not in sys.path:
    sys.path.insert(0, _PRODUCT_DIR)
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
_SELF_MOD = sys.modules.get(__name__)
if _SELF_MOD is not None and __name__ in ("review", "core.scripts.review"):
    sys.modules.setdefault("review", _SELF_MOD)
    sys.modules.setdefault("core.scripts.review", _SELF_MOD)
for _sib in ("_common", "config", "sources"):
    _loaded = sys.modules.get(_sib)
    if (
        _loaded is not None
        and f"core.scripts.{_sib}" not in sys.modules
        and getattr(_loaded, "__file__", None)
        and Path(_loaded.__file__).resolve().parent == Path(_SCRIPTS_DIR)
    ):
        sys.modules[f"core.scripts.{_sib}"] = _loaded

from core.scripts._common import (  # noqa: E402
    atomic_write,
    configure_utf8_stdio,
    is_link,
    iter_markdown_notes,
    read_frontmatter,
)
from core.scripts.config import load_config  # noqa: E402
from core.scripts.sources import (  # noqa: E402
    check_note,
    finalize_repo_cache,
    has_user_link,
    is_iso_date,
    sibling_wisdom,
)

for _sib in ("_common", "config", "sources"):
    if f"core.scripts.{_sib}" in sys.modules:
        sys.modules.setdefault(_sib, sys.modules[f"core.scripts.{_sib}"])

MARKER = "pending-review"
LIMIT = 8
ORDER = {"review_needed": 0, "cannot_verify": 1}


def cell(text):
    return " ".join(str(text).split()).replace("|", "\\|")


def note_link(note, output):
    note_path = Path(note)
    label = cell(note_path.stem).replace("[", "\\[").replace("]", "\\]")
    try:
        relative = Path(os.path.relpath(note_path.resolve(), Path(output).parent.resolve())).as_posix()
    except ValueError:
        return label
    return f"[{label}]({quote(relative, safe='/')})"


def affected_text(paths):
    shown = []
    for item in paths[:LIMIT]:
        label = f"{item['repo']}:{item['path']}" if item.get("repo") else item["path"]
        shown.append(f"`{label}` ({', '.join(item['changes'])})")
    if len(paths) > LIMIT:
        shown.append(f"and {len(paths) - LIMIT} more")
    return cell("; ".join(shown)) or "none recorded"


def verified_text(item):
    if "sources" in item:
        parts = []
        for sub in item["sources"]:
            stamp = sub.get("verified_on") or "never"
            if sub.get("source_commit"):
                stamp += f" at `{sub['source_commit'][:12]}`"
            parts.append(f"{sub['repo']}: {stamp}")
        return cell("; ".join(parts)) or "never"
    verified = item.get("verified_on") or "never"
    if item.get("source_commit"):
        verified += f" at `{item['source_commit'][:12]}`"
    return cell(verified)


def _collect_all(config, projects, *, today=None):
    results, skipped, expired = [], 0, []
    repo_cache = {}
    today_str = (
        today.isoformat()
        if isinstance(today, datetime.date)
        else (str(today) if today is not None else datetime.datetime.now(datetime.timezone.utc).date().isoformat())
    )
    notes = list(iter_markdown_notes(projects))
    wisdom = sibling_wisdom(projects)
    if wisdom is not None:
        notes.extend(iter_markdown_notes(wisdom))
    for note in notes:
        note_abs = note.absolute()
        if is_link(note):
            result, _ = check_note(config, note_abs, repo_cache=repo_cache)
            meta = None
        else:
            try:
                meta = read_frontmatter(note, raw_string_keys=("source_commit", "commit"))
            except (OSError, ValueError, yaml.YAMLError) as error:
                meta = None
                result = {
                    "note": str(note_abs),
                    "state": "cannot_verify",
                    "reasons": [str(error)],
                    "affected_paths": [],
                }
            else:
                result, _ = check_note(config, note_abs, repo_cache=repo_cache, frontmatter=meta)
        if result is None:
            skipped += 1
        else:
            results.append(result)
        if isinstance(meta, dict) and meta.get("validity") != "rejected" and is_iso_date(meta.get("review_at")):
            rev_str = str(meta["review_at"])
            if rev_str <= today_str:
                expired.append({
                    "note": str(note_abs),
                    "title": str(meta.get("title") or note.stem),
                    "type": str(meta.get("type") or "note"),
                    "review_at": rev_str,
                })
    finalize_repo_cache(repo_cache, results)
    expired.sort(key=lambda item: (item["review_at"], item["note"]))
    return results, skipped, expired


def render(results, skipped, projects, output, now, *, expired_review_at=()):
    pending = sorted((item for item in results if item["state"] in ORDER), key=lambda item: (ORDER[item["state"]], item["note"]))
    clean = [item for item in results if item["state"] == "no_tracked_source_change_detected"]
    counts = {state: sum(1 for item in results if item["state"] == state) for state in ORDER}
    lines = [
        "---", "title: Pending review", f"type: {MARKER}", f"generated_at: {now}", "---", "",
        "# Pending review", "",
        f"Generated at {now}. This is a snapshot, not a live check: it can be out of date as soon as a source or note changes. "
        "Regenerate it with the same command; an agent still checks a note before relying on it.", "",
        f"Compiled notes and source-backed cards checked: {len(results)}. Review needed: {counts['review_needed']}. "
        f"Cannot verify: {counts['cannot_verify']}. No tracked-source change detected: {len(clean)}. "
        f"Skipped (written, savepoint, unbacked wisdom notes, navigation-only cards): {skipped}.", "",
        "A source change is a signal to inspect the code, not proof that a note is wrong. No change detected is not a guarantee "
        "that a note is correct. Generating this report does not verify, update or rewrite any note.", "",
    ]
    if not results:
        lines += ["No source-backed project notes were found in the selected folder.", ""]
    elif not pending:
        lines += ["No note needs review according to the declared sources.", ""]
    else:
        lines += ["| Note | State | Reason | Affected sources | Last verified |", "|---|---|---|---|---|"]
        for item in pending:
            note = Path(item["note"])
            lines.append(f"| {note_link(note, output)} | {item['state']} | {cell('; '.join(item['reasons']))} | "
                         f"{affected_text(item['affected_paths'])} | {verified_text(item)} |")
        lines.append("")
    if expired_review_at:
        lines += ["## Scheduled review due", "", "| Note | Type | Review date |", "|---|---|---|"]
        for item in expired_review_at:
            note = Path(item["note"])
            lines.append(f"| {note_link(note, output)} | {cell(item.get('type') or 'note')} | {cell(item['review_at'])} |")
        lines.append("")
    return "\n".join(lines)


def check_output(projects, output, marker=MARKER):
    if is_link(output) or has_user_link(output):
        raise ValueError("output must not be a symbolic link")
    resolved_out = output.resolve()
    if resolved_out.is_relative_to(projects):
        raise ValueError("output must be outside the project-note folder so it is not treated as a project note")
    wisdom = sibling_wisdom(projects)
    if wisdom is not None and resolved_out.is_relative_to(wisdom):
        raise ValueError("output must be outside the wisdom-note folder so it is not treated as a wisdom note")
    if not output.parent.is_dir():
        raise ValueError("output folder does not exist")
    if output.exists():
        if not output.is_file() or read_marker(output) != marker:
            raise ValueError(f"output exists and is not a previous {marker} report; choose another path")


def read_marker(path):
    try:
        return read_frontmatter(path).get("type")
    except (OSError, ValueError, UnicodeDecodeError, yaml.YAMLError):
        return None


def queue_report(config_path, projects_path, *, machines_path=None, today=None):
    config = load_config(config_path, machines_path=machines_path)
    projects = Path(projects_path).resolve()
    if not projects.is_dir():
        raise ValueError("projects directory is missing or inaccessible")
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    results, skipped, expired = _collect_all(config, projects, today=today)
    pending = sorted((item for item in results if item["state"] in ORDER), key=lambda item: (ORDER[item["state"]], item["note"]))
    return {
        "generated_at": now,
        "checked": len(results),
        "skipped": skipped,
        "review_needed": sum(1 for item in results if item["state"] == "review_needed"),
        "cannot_verify": sum(1 for item in results if item["state"] == "cannot_verify"),
        "expired_review_at": expired,
        "pending": pending,
    }


def write_report(config_path, projects_path, output_path, *, machines_path=None, today=None):
    config = load_config(config_path, machines_path=machines_path)
    projects = Path(projects_path).resolve()
    if not projects.is_dir():
        raise ValueError("projects directory is missing or inaccessible")
    output = Path(output_path).absolute()
    check_output(projects, output)
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    results, skipped, expired = _collect_all(config, projects, today=today)
    text = render(results, skipped, projects, output, now, expired_review_at=expired)
    atomic_write(output, text.encode("utf-8"))
    report = {
        "output": str(output),
        "generated_at": now,
        "checked": len(results),
        "skipped": skipped,
        "review_needed": sum(1 for item in results if item["state"] == "review_needed"),
        "cannot_verify": sum(1 for item in results if item["state"] == "cannot_verify"),
    }
    if expired:
        report["expired_review_at"] = len(expired)
    return report


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Write a Markdown pending-review report from the source checker")
    parser.add_argument("config", type=Path)
    parser.add_argument("projects", type=Path, help="Project-note folder to inspect")
    parser.add_argument("output", type=Path, nargs="?", help="Report file, outside the project-note folder")
    parser.add_argument("--machines", type=Path, default=None, help="Optional machines.toml mapping file for brain.toml")
    parser.add_argument("--json-queue", action="store_true",
                        help="Emit the pending-review queue as JSON to stdout without writing any file")
    args = parser.parse_args(argv)
    try:
        if args.json_queue:
            if args.output is not None:
                raise ValueError("do not pass an output path with --json-queue; --json-queue is read-only")
            summary = queue_report(args.config, args.projects, machines_path=args.machines)
        else:
            if args.output is None:
                raise ValueError("output path is required unless --json-queue is set")
            summary = write_report(args.config, args.projects, args.output, machines_path=args.machines)
    except (OSError, ValueError) as error:
        print(f"Cannot write pending-review report: {error}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
