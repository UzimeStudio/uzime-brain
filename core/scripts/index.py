import argparse
import datetime
import json
import os
import sys
from pathlib import Path

import yaml

_PRODUCT_DIR = str(Path(__file__).resolve().parents[2])
if _PRODUCT_DIR not in sys.path:
    sys.path.insert(0, _PRODUCT_DIR)
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
_SELF_MOD = sys.modules.get(__name__)
if _SELF_MOD is not None and __name__ in ("index", "core.scripts.index"):
    sys.modules.setdefault("index", _SELF_MOD)
    sys.modules.setdefault("core.scripts.index", _SELF_MOD)
for _sib in ("_common", "config", "review", "sources"):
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
    has_symlink_ancestor,
    is_link,
    iter_markdown_notes,
    read_frontmatter,
)
from core.scripts.config import load_config  # noqa: E402
from core.scripts.review import cell, check_output, note_link  # noqa: E402
from core.scripts.sources import (  # noqa: E402
    check_note,
    finalize_repo_cache,
    is_iso_date,
    note_repo_ids,
    sibling_wisdom,
)

for _sib in ("_common", "config", "review", "sources"):
    if f"core.scripts.{_sib}" in sys.modules:
        sys.modules.setdefault(_sib, sys.modules[f"core.scripts.{_sib}"])

MARKER = "project-index"


def _read_frontmatter_once(note: Path, frontmatter_cache: dict | None):
    if frontmatter_cache is None:
        try:
            return read_frontmatter(note, raw_string_keys=("source_commit", "commit")), None
        except (OSError, ValueError, yaml.YAMLError) as error:
            return None, error
    key = Path(os.path.abspath(note))
    if not is_link(key):
        key = key.resolve()
    cache_key = os.path.normcase(str(key))
    if cache_key in frontmatter_cache:
        return frontmatter_cache[cache_key]
    try:
        meta = read_frontmatter(key, raw_string_keys=("source_commit", "commit"))
        outcome = (meta, None)
    except (OSError, ValueError, yaml.YAMLError) as error:
        outcome = (None, error)
    frontmatter_cache[cache_key] = outcome
    return outcome


def _scan_cross_repo_notes(projects: Path, *, frontmatter_cache: dict | None = None) -> dict[str, list[Path]]:
    if not projects.exists() or is_link(projects) or not projects.is_dir():
        return {}
    by_repo: dict[str, list[Path]] = {}
    for note in iter_markdown_notes(projects):
        if is_link(note) or has_symlink_ancestor(note, projects):
            continue
        resolved = note.resolve()
        meta, err = _read_frontmatter_once(resolved, frontmatter_cache)
        if err is not None or not isinstance(meta, dict) or "sources" not in meta:
            continue
        if meta.get("type") in ("written", "savepoint", "project"):
            continue
        for rid in note_repo_ids(meta):
            by_repo.setdefault(rid, []).append(resolved)
    return by_repo


def _check_note_cached(config, note: Path, repo_cache, check_cache, frontmatter_cache=None):
    key = Path(os.path.abspath(note))
    if check_cache is not None and key in check_cache:
        return check_cache[key]
    if is_link(key):
        outcome = check_note(config, key, repo_cache=repo_cache)
    else:
        meta, err = _read_frontmatter_once(key, frontmatter_cache)
        if err is not None:
            outcome = (
                {"note": str(key), "state": "cannot_verify", "reasons": [str(err)], "affected_paths": []},
                None,
            )
        else:
            outcome = check_note(config, key, repo_cache=repo_cache, frontmatter=meta)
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
    frontmatter_cache: dict | None = None,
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
        meta, err = _read_frontmatter_once(note, frontmatter_cache)
        if err is not None:
            current += 1
            if config is not None:
                res, _ = _check_note_cached(config, note, repo_cache, check_cache, frontmatter_cache)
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
                res, _ = _check_note_cached(config, note, repo_cache, check_cache, frontmatter_cache)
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


def _is_rejected_note(note: Path, frontmatter_cache: dict | None = None) -> bool:
    meta, err = _read_frontmatter_once(note, frontmatter_cache)
    if err is not None:
        return False
    return isinstance(meta, dict) and meta.get("validity") == "rejected"


def _collect_project(
    config,
    projects,
    repo_id,
    repo_cache,
    *,
    extra_compiled=(),
    check_cache=None,
    frontmatter_cache=None,
):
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
    written_rejected = sum(1 for p in written_notes if _is_rejected_note(p, frontmatter_cache))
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
        result, _ = _check_note_cached(config, note, repo_cache, check_cache, frontmatter_cache)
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
    frontmatter_cache = {}
    check_cache = {}
    cross = _scan_cross_repo_notes(Path(projects), frontmatter_cache=frontmatter_cache)
    row, note_results = _collect_project(
        config,
        Path(projects),
        repo_id,
        repo_cache,
        extra_compiled=cross.get(repo_id, ()),
        check_cache=check_cache,
        frontmatter_cache=frontmatter_cache,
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
    frontmatter_cache = {}
    cross_by_repo = _scan_cross_repo_notes(projects, frontmatter_cache=frontmatter_cache)
    repo_ids = sorted(set(config["repos"]) | set(config.get("declared_repos", {})))
    collected = [
        _collect_project(
            config,
            projects,
            repo_id,
            repo_cache,
            extra_compiled=cross_by_repo.get(repo_id, ()),
            check_cache=check_cache,
            frontmatter_cache=frontmatter_cache,
        )
        for repo_id in repo_ids
    ]
    wisdom_info, wisdom_results = _collect_wisdom(
        config,
        projects,
        repo_cache,
        check_cache,
        frontmatter_cache=frontmatter_cache,
    )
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
