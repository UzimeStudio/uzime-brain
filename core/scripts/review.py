import argparse
import datetime
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

from config import load_config
from lint import read_frontmatter
from sources import check_note

MARKER = "pending-review"
LIMIT = 8
ORDER = {"review_needed": 0, "cannot_verify": 1}


def cell(text):
    return " ".join(str(text).split()).replace("|", "\\|")


def note_link(note, output):
    label = cell(note.stem).replace("[", "\\[").replace("]", "\\]")
    try:
        relative = Path(os.path.relpath(note, output.parent)).as_posix()
    except ValueError:
        return label
    return f"[{label}]({quote(relative, safe='/')})"


def affected_text(paths):
    shown = [f"`{item['path']}` ({', '.join(item['changes'])})" for item in paths[:LIMIT]]
    if len(paths) > LIMIT:
        shown.append(f"and {len(paths) - LIMIT} more")
    return cell("; ".join(shown)) or "none recorded"


def collect(config, projects):
    results, skipped = [], 0
    for note in sorted(projects.rglob("*.md")):
        result, skip = check_note(config, note.absolute())
        if result is None:
            skipped += 1
        else:
            results.append(result)
    return results, skipped


def render(results, skipped, projects, output, now):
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
        f"Skipped (written notes, navigation-only cards): {skipped}.", "",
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
            verified = item.get("verified_on") or "never"
            if item.get("source_commit"):
                verified += f" at `{item['source_commit'][:12]}`"
            lines.append(f"| {note_link(note, output)} | {item['state']} | {cell('; '.join(item['reasons']))} | "
                         f"{affected_text(item['affected_paths'])} | {verified} |")
        lines.append("")
    return "\n".join(lines)


def check_output(projects, output, marker=MARKER):
    if output.is_symlink():
        raise ValueError("output must not be a symbolic link")
    if output.resolve().is_relative_to(projects):
        raise ValueError("output must be outside the project-note folder so it is not treated as a project note")
    if not output.parent.is_dir():
        raise ValueError("output folder does not exist")
    if output.exists():
        if not output.is_file() or read_marker(output) != marker:
            raise ValueError(f"output exists and is not a previous {marker} report; choose another path")


def read_marker(path):
    try:
        return read_frontmatter(path).get("type")
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def write_report(config_path, projects_path, output_path):
    config = load_config(config_path)
    projects = Path(projects_path).resolve()
    if not projects.is_dir():
        raise ValueError("projects directory is missing or inaccessible")
    output = Path(output_path).absolute()
    check_output(projects, output)
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    results, skipped = collect(config, projects)
    text = render(results, skipped, projects, output, now)
    temporary = output.with_name(output.name + ".tmp")
    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return {"output": str(output), "generated_at": now, "checked": len(results), "skipped": skipped,
            "review_needed": sum(1 for item in results if item["state"] == "review_needed"),
            "cannot_verify": sum(1 for item in results if item["state"] == "cannot_verify")}


def main():
    parser = argparse.ArgumentParser(description="Write a Markdown pending-review report from the source checker")
    parser.add_argument("config", type=Path)
    parser.add_argument("projects", type=Path, help="Project-note folder to inspect")
    parser.add_argument("output", type=Path, help="Report file, outside the project-note folder")
    args = parser.parse_args()
    try:
        summary = write_report(args.config, args.projects, args.output)
    except (OSError, ValueError) as error:
        print(f"Cannot write pending-review report: {error}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
