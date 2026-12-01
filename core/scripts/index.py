import argparse
import datetime
import json
import sys
from pathlib import Path

from _common import atomic_write, has_symlink_ancestor, is_link
from config import load_config
from review import cell, check_output, note_link
from sources import check_note, finalize_repo_cache

MARKER = "project-index"


def _collect_project(config, projects, repo_id, repo_cache):
    folder = projects / repo_id
    if folder.exists() or is_link(folder):
        if has_symlink_ancestor(folder, projects):
            row = {
                "id": repo_id,
                "card": None,
                "card_symlink": True,
                "compiled": 0,
                "written": 0,
                "oldest": None,
                "review_needed": 0,
                "cannot_verify": 0,
            }
            return row, [{"state": "cannot_verify"}]
    card = folder / f"{repo_id}.md"
    card_symlink = (card.exists() or is_link(card)) and has_symlink_ancestor(card, projects)
    card_ok = card.is_file() and not card_symlink
    compiled_dir = folder / "compiled"
    notes_dir = folder / "notes"
    compiled_symlink = (compiled_dir.exists() or is_link(compiled_dir)) and has_symlink_ancestor(compiled_dir, projects)
    notes_symlink = (notes_dir.exists() or is_link(notes_dir)) and has_symlink_ancestor(notes_dir, projects)
    compiled = sorted(compiled_dir.glob("*.md")) if (compiled_dir.is_dir() and not compiled_symlink) else []
    written = sorted(notes_dir.glob("*.md")) if (notes_dir.is_dir() and not notes_symlink) else []
    row = {
        "id": repo_id,
        "card": card if card_ok else None,
        "card_symlink": card_symlink,
        "compiled": len(compiled),
        "written": len(written),
        "oldest": None,
        "review_needed": 0,
        "cannot_verify": 0,
    }
    note_results = []
    if compiled_symlink:
        note_results.append({"state": "cannot_verify"})
    for note in ([card] if (card_ok or card_symlink) else []) + compiled:
        result, _ = check_note(config, note.absolute(), repo_cache=repo_cache)
        if result is not None:
            note_results.append(result)
    return row, note_results


def _apply_counts(row, note_results):
    for result in note_results:
        if result["state"] in ("review_needed", "cannot_verify"):
            row[result["state"]] += 1
        verified = result.get("verified_on")
        if verified and (row["oldest"] is None or verified < row["oldest"]):
            row["oldest"] = verified
    return row


def summarize(config, projects, repo_id, *, repo_cache=None):
    row, note_results = _collect_project(config, projects, repo_id, repo_cache)
    return _apply_counts(row, note_results)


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
            look = f"{row['review_needed']} changed" + (f", {row['cannot_verify']} cannot verify" if row["cannot_verify"] else "")
            if row["card"] is None:
                if row.get("card_symlink"):
                    lines.append(f"| {cell(row['id'])} | symlinked card not inspected | – | – | {look} |")
                else:
                    lines.append(f"| {cell(row['id'])} | not imported yet: ask your agent to add `{cell(row['id'])}` | – | – | – |")
                continue
            lines.append(f"| {note_link(row['card'], output)} | {row['compiled']} | {row['written']} | {row['oldest'] or 'never'} | {look} |")
        lines += ["", "\"Changed\" means a source behind a note moved since it was checked; the details are in `Pending review.md`. "
                  "It is a signal to look again, not proof that the note is wrong.", ""]
    if (output.parent / "Vault Map.md").is_file():
        lines += ["Back to the [Vault Map](Vault%20Map.md).", ""]
    return "\n".join(lines)


def write_index(config_path, projects_path, output_path):
    config = load_config(config_path)
    projects_raw = Path(projects_path).absolute()
    output = Path(output_path).absolute()
    if projects_raw.exists() and not projects_raw.is_dir():
        raise ValueError("projects path exists and is not a folder")
    projects = projects_raw.resolve() if projects_raw.exists() else projects_raw
    check_output(projects, output, MARKER)
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    repo_cache = {}
    collected = [_collect_project(config, projects, repo_id, repo_cache) for repo_id in sorted(config["repos"])]
    all_results = [result for _, note_results in collected for result in note_results]
    finalize_repo_cache(repo_cache, all_results)
    rows = [_apply_counts(row, note_results) for row, note_results in collected]
    atomic_write(output, render(rows, output, now).encode("utf-8"))
    return {
        "output": str(output),
        "generated_at": now,
        "projects": len(rows),
        "imported": sum(1 for row in rows if row["card"] is not None),
        "review_needed": sum(row["review_needed"] for row in rows),
        "cannot_verify": sum(row["cannot_verify"] for row in rows),
    }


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
