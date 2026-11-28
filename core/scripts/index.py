import argparse
import datetime
import json
import sys
from pathlib import Path

from config import load_config
from review import cell, check_output, note_link
from sources import check_note

MARKER = "project-index"


def summarize(config, projects, repo_id):
    folder = projects / repo_id
    card = folder / f"{repo_id}.md"
    compiled = sorted((folder / "compiled").glob("*.md"))
    written = sorted((folder / "notes").glob("*.md"))
    row = {"id": repo_id, "card": card if card.is_file() else None, "compiled": len(compiled), "written": len(written),
           "oldest": None, "review_needed": 0, "cannot_verify": 0}
    for note in ([card] if card.is_file() else []) + compiled:
        result, _ = check_note(config, note.absolute())
        if result is None:
            continue
        if result["state"] in ("review_needed", "cannot_verify"):
            row[result["state"]] += 1
        verified = result.get("verified_on")
        if verified and (row["oldest"] is None or verified < row["oldest"]):
            row["oldest"] = verified
    return row


def render(rows, output, now):
    lines = ["---", "title: Projects", f"type: {MARKER}", f"generated_at: {now}", "---", "", "# Projects", "",
             f"Generated at {now}. A snapshot of the repositories mapped in `vault.toml`; regenerate it after you add or update a project:", "",
             "```bash", "python core/scripts/index.py vault/vault.toml vault/projects vault/Projects.md", "```", ""]
    if not rows:
        lines += ["No project is mapped yet, so the vault has no project notes. Ask your agent to map one of your repositories "
                  "and add it to Brain: it drafts a project card and, for a full import, notes on the modules, flows and decisions, "
                  "and writes them only after you approve.", ""]
    else:
        lines += ["| Project | Source-backed notes | Your notes | Oldest verification | Needs a look |", "|---|---|---|---|---|"]
        for row in rows:
            if row["card"] is None:
                lines.append(f"| {cell(row['id'])} | not imported yet: ask your agent to add `{cell(row['id'])}` | – | – | – |")
                continue
            look = f"{row['review_needed']} changed" + (f", {row['cannot_verify']} cannot verify" if row["cannot_verify"] else "")
            lines.append(f"| {note_link(row['card'], output)} | {row['compiled']} | {row['written']} | {row['oldest'] or 'never'} | {look} |")
        lines += ["", "\"Changed\" means a source behind a note moved since it was checked; the details are in `Pending review.md`. "
                  "It is a signal to look again, not proof that the note is wrong.", ""]
    if (output.parent / "Vault Map.md").is_file():
        lines += ["Back to the [Vault Map](Vault%20Map.md).", ""]
    return "\n".join(lines)


def write_index(config_path, projects_path, output_path):
    config = load_config(config_path)
    projects = Path(projects_path).absolute()
    output = Path(output_path).absolute()
    if projects.exists() and not projects.is_dir():
        raise ValueError("projects path exists and is not a folder")
    check_output(projects.resolve() if projects.exists() else projects, output, MARKER)
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    rows = [summarize(config, projects, repo_id) for repo_id in sorted(config["repos"])]
    temporary = output.with_name(output.name + ".tmp")
    try:
        temporary.write_text(render(rows, output, now), encoding="utf-8", newline="\n")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return {"output": str(output), "generated_at": now, "projects": len(rows),
            "imported": sum(1 for row in rows if row["card"] is not None),
            "review_needed": sum(row["review_needed"] for row in rows)}


def main():
    parser = argparse.ArgumentParser(description="Write the Projects list: every mapped repository, its notes and what needs a look")
    parser.add_argument("config", type=Path)
    parser.add_argument("projects", type=Path, help="Project-note folder")
    parser.add_argument("output", type=Path, help="List file, outside the project-note folder")
    args = parser.parse_args()
    try:
        summary = write_index(args.config, args.projects, args.output)
    except (OSError, ValueError) as error:
        print(f"Cannot write the Projects list: {error}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
