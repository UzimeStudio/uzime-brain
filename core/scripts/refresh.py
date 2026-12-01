import argparse
import datetime
import json
import re
import sys
from pathlib import Path

from _common import Refusal, atomic_write, emit_refusal
from config import load_config
from sources import check_note

WORKING_TREE = {"staged", "unstaged", "untracked"}


def inspection_date(value):
    today = datetime.datetime.now(datetime.timezone.utc).date()
    if value is None:
        return today.isoformat()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise Refusal("date must be an ISO date such as 2026-11-05")
    try:
        parsed = datetime.date.fromisoformat(value)
    except ValueError as error:
        raise Refusal("date must be a valid ISO calendar date such as 2026-11-05") from error
    if parsed > today + datetime.timedelta(days=1):
        raise Refusal("an inspection date cannot be in the future")
    return value


def inspected_paths(values):
    paths = {value.strip().replace("\\", "/") for value in values}
    if not paths or "" in paths:
        raise Refusal("list every inspected source path after --inspected")
    return paths


def field_pattern(key):
    return re.compile(rf"^({key}:[ \t]*)([\"']?)([^\s\"']*)(\2)([ \t]*)(?=\r?$)", re.MULTILINE)


def frontmatter_span(text):
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].lstrip("\ufeff").rstrip(" \t\r\n") != "---":
        raise Refusal("note has no YAML frontmatter")
    offset = len(lines[0])
    for line in lines[1:]:
        if line.rstrip(" \t\r\n") == "---":
            return len(lines[0]), offset
        offset += len(line)
    raise Refusal("frontmatter is not closed")


def rewritten(text, commit, date):
    start, end = frontmatter_span(text)
    head = text[start:end]
    for key, value in (("source_commit", commit), ("verified_on", date)):
        pattern = field_pattern(key)
        if len(pattern.findall(head)) != 1:
            raise Refusal(f"{key} must be one plain 'key: value' line to be edited safely")
        head = pattern.sub(lambda match: f"{match.group(1)}{match.group(2)}{value}{match.group(4)}{match.group(5)}", head)
    return text[:start] + head + text[end:]


def plan(config, note, inspected, date):
    result, skipped = check_note(config, note)
    if result is None:
        raise Refusal(skipped["reason"] + "; there is no source baseline to refresh")
    if result["state"] == "cannot_verify":
        raise Refusal("the checker cannot establish the comparison: " + "; ".join(result["reasons"]))
    if result["state"] == "no_tracked_source_change_detected":
        return result, None
    affected = {item["path"] for item in result["affected_paths"]}
    pending = sorted(item["path"] for item in result["affected_paths"] if WORKING_TREE & set(item["changes"]))
    if pending:
        raise Refusal("relevant changes are only in the working tree or index (" + ", ".join(pending) +
                      "); a baseline records a commit, so they must be committed or discarded first. This tool does neither")
    missing = sorted(affected - inspected)
    if missing:
        raise Refusal("affected sources not listed as inspected: " + ", ".join(missing))
    return result, {"source_commit": result["head"], "verified_on": inspection_date(date)}


def refresh(config_path, note_path, inspected, date, apply):
    config = load_config(config_path)
    note = Path(note_path).absolute()
    inspected_set = inspected_paths(inspected)
    result, change = plan(config, note, inspected_set, date)
    report = {"note": str(note), "applied": False}
    if change is None:
        report["status"] = "nothing_to_refresh"
        return report
    original = note.read_bytes()
    updated = rewritten(original.decode("utf-8"), change["source_commit"], change["verified_on"])
    report.update(status="would_refresh", inspected=sorted(inspected_set),
                  affected=[item["path"] for item in result["affected_paths"]],
                  source_commit={"from": result["source_commit"], "to": change["source_commit"]},
                  verified_on={"from": result["verified_on"], "to": change["verified_on"]})
    if not apply:
        return report
    atomic_write(note, updated.encode("utf-8"))
    after, _ = check_note(config, note)
    if after is None or after["state"] != "no_tracked_source_change_detected":
        atomic_write(note, original)
        raise Refusal("the checker did not confirm the new baseline (sources may have changed during the update); the note was restored")
    report.update(status="refreshed", applied=True)
    return report


def main():
    parser = argparse.ArgumentParser(description="Advance a note's verification baseline after its changed sources were inspected")
    parser.add_argument("config", type=Path)
    parser.add_argument("note", type=Path)
    parser.add_argument("--inspected", nargs="+", required=True, metavar="PATH",
                        help="every affected repository-relative source path you actually inspected")
    parser.add_argument("--date", help="ISO inspection date; defaults to today (UTC)")
    parser.add_argument("--apply", action="store_true", help="write the two frontmatter fields; without it nothing changes")
    args = parser.parse_args()
    try:
        report = refresh(args.config, args.note, args.inspected, args.date, args.apply)
    except Refusal as error:
        return emit_refusal(error)
    except (OSError, ValueError, UnicodeDecodeError) as error:
        print(f"Cannot refresh baseline: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
