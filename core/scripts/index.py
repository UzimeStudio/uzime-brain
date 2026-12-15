import argparse
import datetime
import json
import os
import sys
from pathlib import Path

import yaml

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import (  # noqa: E402
    atomic_write,
    configure_utf8_stdio,
    has_symlink_ancestor,
    is_link,
    iter_markdown_notes,
    read_frontmatter,
)
from config import load_config
from review import cell, check_output, note_link
from sources import check_note, finalize_repo_cache, is_iso_date, note_repo_ids, sibling_wisdom

MARKER = "project-index"


def _scan_cross_repo_notes(projects: Path) -> dict[str, list[Path]]:
    if not projects.exists() or is_link(projects) or not projects.is_dir():
        return {}
    by_repo: dict[str, list[Path]] = {}
    for note in iter_markdown_notes(projects):
        if is_link(note) or has_symlink_ancestor(note, projects):
            continue
        try:
            meta = read_frontmatter(note, raw_string_keys=("source_commit", "commit"))
        except (OSError, ValueError, yaml.YAMLError):
            continue
        if not isinstance(meta, dict) or "sources" not in meta:
            continue
        if meta.get("type") in ("written", "savepoint", "project"):
            continue
        resolved = note.resolve()
        for rid in note_repo_ids(meta):
            by_repo.setdefault(rid, []).append(resolved)
    return by_repo


def _check_note_cached(config, note: Path, repo_cache, check_cache):
    key = Path(os.path.abspath(note))
    if check_cache is not None and key in check_cache:
        return check_cache[key]
    outcome = check_note(config, key, repo_cache=repo_cache)
    if check_cache is not None:
        check_cache[key] = outcome
    return outcome


def _collect_wisdom(
    config,
    projects: Path,
    repo_cache=None,
    check_cache=None,
    *,
    today: str | None = None,
) -> tuple[dict | None, list[dict]]:
    wisdom_dir = sibling_wisdom(projects)
    if wisdom_dir is None:
        return None, []
    today_str = today or datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    total = current = rejected = expired = 0
    note_results: list[dict] = []
    for note in iter_markdown_notes(wisdom_dir):
        if is_link(note) or has_symlink_ancestor(note, wisdom_dir):
            continue
        total += 1
        try:
            meta = read_frontmatter(note, raw_string_keys=("source_commit", "commit"))
        except (OSError, ValueError, yaml.YAMLError):
            current += 1
            if config is not None:
                res, _ = _check_note_cached(config, note, repo_cache, check_cache)
                if res is not None:
                    note_results.append(res)
            continue
        if isinstance(meta, dict) and meta.get("validity") == "rejected":
            rejected += 1
        else:
            current += 1
            if isinstance(meta, dict) and is_iso_date(meta.get("review_at")) and str(meta["review_at"]) <= today_str:
                expired += 1
            if (
                config is not None
                and isinstance(meta, dict)
                and (meta.get("sources") is not None or meta.get("source_paths") is not None)
            ):
                res, _ = _check_note_cached(config, note, repo_cache, check_cache)
                if res is not None:
                    note_results.append(res)
    summary = {
        "total": total,
        "current": current,
        "rejected": rejected,
        "expired_review_at": expired,
        "review_needed": sum(1 for r in note_results if r["state"] == "review_needed"),
        "cannot_verify": sum(1 for r in note_results if r["state"] == "cannot_verify"),
    }
    return summary, note_results


def _is_rejected_note(note: Path) -> bool:
    try:
        meta = read_frontmatter(note, raw_string_keys=("source_commit", "commit"))
    except (OSError, ValueError, yaml.YAMLError):
        return False
    return isinstance(meta, dict) and meta.get("validity") == "rejected"


def _collect_project(config, projects, repo_id, repo_cache, *, extra_compiled=(), check_cache=None):
    mapped = repo_id in config["repos"]
    folder = projects / repo_id
    if folder.exists() or is_link(folder):
        if has_symlink_ancestor(folder, projects):
            row = {
                "id": repo_id,
                "mapped": mapped,
                "card": None,
                "card_symlink": True,
                "compiled": 0,
                "written": 0,
                "written_rejected": 0,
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
    if compiled_dir.is_dir() and not compiled_symlink:
        all_compiled = iter_markdown_notes(compiled_dir)
        safe_compiled = [p.resolve() for p in all_compiled if not is_link(p) and not has_symlink_ancestor(p, projects)]
        linked_compiled = [p for p in all_compiled if is_link(p) or has_symlink_ancestor(p, projects)]
    else:
        safe_compiled = []
        linked_compiled = []
    compiled = sorted(set(safe_compiled) | set(extra_compiled))
    written_notes = (
        [p.resolve() for p in iter_markdown_notes(notes_dir) if not is_link(p) and not has_symlink_ancestor(p, projects)]
        if (notes_dir.is_dir() and not notes_symlink)
        else []
    )
    written_rejected = sum(1 for p in written_notes if _is_rejected_note(p))
    written_active = len(written_notes) - written_rejected
    row = {
        "id": repo_id,
        "mapped": mapped,
        "card": card if card_ok else None,
        "card_symlink": card_symlink,
        "compiled": len(compiled),
        "written": written_active,
        "written_rejected": written_rejected,
        "oldest": None,
        "review_needed": 0,
        "cannot_verify": 0,
    }
    note_results = []
    if compiled_symlink:
        note_results.append({"state": "cannot_verify"})
    for _ in linked_compiled:
        note_results.append({"state": "cannot_verify"})
    for note in ([card] if (card_ok or card_symlink) else []) + compiled:
        result, _ = _check_note_cached(config, note, repo_cache, check_cache)
        if result is not None:
            note_results.append(result)
    return row, note_results


def _apply_counts(row, note_results):
    for result in note_results:
        if result["state"] in ("review_needed", "cannot_verify"):
            row[result["state"]] += 1
        if "sources" in result:
            dates = [sub.get("verified_on") for sub in result["sources"] if sub.get("verified_on")]
        else:
            verified = result.get("verified_on")
            dates = [verified] if verified else []
        for verified in dates:
            if row["oldest"] is None or verified < row["oldest"]:
                row["oldest"] = verified
    return row


def summarize(config, projects, repo_id, *, repo_cache=None):
    cross = _scan_cross_repo_notes(Path(projects))
    row, note_results = _collect_project(
        config,
        Path(projects),
        repo_id,
        repo_cache,
        extra_compiled=cross.get(repo_id, ()),
    )
    return _apply_counts(row, note_results)


def render(rows, output, now, *, config_name="vault.toml", wisdom=None):
    regen_cmd = (
        "brain index"
        if config_name == "brain.toml"
        else f"python core/scripts/index.py vault/{config_name} vault/projects vault/Projects.md"
    )
    lines = ["---", "title: Projects", f"type: {MARKER}", f"generated_at: {now}", "---", "", "# Projects", "",
             f"Generated at {now}. A snapshot of the repositories configured in `{config_name}`; regenerate it after you add or update a project:", "",
             "```bash", regen_cmd, "```", ""]
    if not rows:
        lines += ["No project is mapped yet, so the vault has no project notes. Ask your agent to map one of your repositories "
                  "and add it to Brain: it drafts a project card and, for a full import, notes on the modules, flows and decisions, "
                  "and writes them only after you approve.", ""]
    else:
        lines += ["| Project | Source-backed notes | Your notes | Oldest verification | Needs a look |", "|---|---|---|---|---|"]
        for row in rows:
            mapped = row.get("mapped", True)
            written_rejected = row.get("written_rejected", 0)
            your_notes = (
                f"{row['written']} active, {written_rejected} archived"
                if written_rejected > 0
                else str(row["written"])
            )
            look = f"{row['review_needed']} changed" + (f", {row['cannot_verify']} cannot verify" if row["cannot_verify"] else "")
            if not mapped:
                look += " (not mapped)"
            if row["card"] is None:
                if row.get("card_symlink"):
                    lines.append(f"| {cell(row['id'])} | symlinked card not inspected | – | – | {look} |")
                elif not mapped:
                    status = look if (row["review_needed"] or row["cannot_verify"]) else "not mapped on this machine"
                    lines.append(f"| {cell(row['id'])} | not mapped on this machine | – | – | {status} |")
                elif row["compiled"] or row["written"] or written_rejected or row["review_needed"] or row["cannot_verify"]:
                    lines.append(f"| {cell(row['id'])} | {row['compiled']} | {your_notes} | {row['oldest'] or 'never'} | {look} |")
                else:
                    lines.append(f"| {cell(row['id'])} | not imported yet: ask your agent to add `{cell(row['id'])}` | – | – | – |")
                continue
            lines.append(f"| {note_link(row['card'], output)} | {row['compiled']} | {your_notes} | {row['oldest'] or 'never'} | {look} |")
        lines += ["", "\"Changed\" means a source behind a note moved since it was checked; the details are in `Pending review.md`. "
                  "It is a signal to look again, not proof that the note is wrong.", ""]
    if wisdom is not None:
        detail = f"{wisdom['current']} active, {wisdom['rejected']} archived"
        if wisdom.get("expired_review_at"):
            detail += f", {wisdom['expired_review_at']} due for scheduled review"
        freshness_suffix = ""
        if wisdom.get("review_needed"):
            freshness_suffix += f"; **{wisdom['review_needed']}** review needed"
        if wisdom.get("cannot_verify"):
            freshness_suffix += f"; **{wisdom['cannot_verify']}** cannot verify"
        lines += ["## Wisdom", "", f"Durable wisdom notes in `wisdom/`: {wisdom['total']} total ({detail}){freshness_suffix}.", ""]
    if (output.parent / "Vault Map.md").is_file():
        lines += ["Back to the [Vault Map](Vault%20Map.md).", ""]
    return "\n".join(lines)


def write_index(config_path, projects_path, output_path, *, machines_path=None):
    config = load_config(config_path, machines_path=machines_path)
    projects_raw = Path(projects_path).absolute()
    output = Path(output_path).absolute()
    if projects_raw.exists() and not projects_raw.is_dir():
        raise ValueError("projects path exists and is not a folder")
    projects = projects_raw.resolve() if projects_raw.exists() else projects_raw
    check_output(projects, output, MARKER)
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    repo_cache = {}
    check_cache = {}
    cross_by_repo = _scan_cross_repo_notes(projects)
    repo_ids = sorted(set(config["repos"]) | set(config.get("declared_repos", {})))
    collected = [
        _collect_project(
            config,
            projects,
            repo_id,
            repo_cache,
            extra_compiled=cross_by_repo.get(repo_id, ()),
            check_cache=check_cache,
        )
        for repo_id in repo_ids
    ]
    wisdom_info, wisdom_results = _collect_wisdom(config, projects, repo_cache, check_cache)
    unique_real = list(
        {
            id(res): res
            for res in (*(r for _, nrs in collected for r in nrs), *wisdom_results)
            if "note" in res
        }.values()
    )
    synthetic = [res for _, nrs in collected for res in nrs if "note" not in res]
    finalize_repo_cache(repo_cache, unique_real)
    rows = [_apply_counts(row, note_results) for row, note_results in collected]
    if wisdom_info is not None:
        wisdom_info["review_needed"] = sum(1 for res in wisdom_results if res["state"] == "review_needed")
        wisdom_info["cannot_verify"] = sum(1 for res in wisdom_results if res["state"] == "cannot_verify")
    config_name = "brain.toml" if config.get("schema_version") == 2 else "vault.toml"
    atomic_write(output, render(rows, output, now, config_name=config_name, wisdom=wisdom_info).encode("utf-8"))
    all_unique = unique_real + synthetic
    summary = {
        "output": str(output),
        "generated_at": now,
        "projects": len(rows),
        "imported": sum(1 for row in rows if row["card"] is not None),
        "written": sum(row["written"] for row in rows),
        "written_rejected": sum(row.get("written_rejected", 0) for row in rows),
        "review_needed": sum(1 for res in all_unique if res["state"] == "review_needed"),
        "cannot_verify": sum(1 for res in all_unique if res["state"] == "cannot_verify"),
    }
    unmapped = config.get("unmapped_repos", [])
    if unmapped:
        summary["unmapped"] = list(unmapped)
    if wisdom_info is not None:
        summary["wisdom"] = wisdom_info
    return summary


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Write the Projects list: every configured repository, its notes and what needs a look")
    parser.add_argument("config", type=Path)
    parser.add_argument("projects", type=Path, help="Project-note folder")
    parser.add_argument("output", type=Path, help="List file, outside the project-note folder")
    parser.add_argument("--machines", type=Path, default=None, help="Optional machines.toml mapping file for brain.toml")
    args = parser.parse_args(argv)
    try:
        summary = write_index(args.config, args.projects, args.output, machines_path=args.machines)
    except (OSError, ValueError) as error:
        print(f"Cannot write the Projects list: {error}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
