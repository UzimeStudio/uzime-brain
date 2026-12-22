import argparse
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

import yaml

_PRODUCT_DIR = str(Path(__file__).resolve().parents[2])
if _PRODUCT_DIR not in sys.path:
    sys.path.insert(0, _PRODUCT_DIR)
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
_SELF_MOD = sys.modules.get(__name__)
if _SELF_MOD is not None and __name__ in ("lint", "core.scripts.lint"):
    sys.modules.setdefault("lint", _SELF_MOD)
    sys.modules.setdefault("core.scripts.lint", _SELF_MOD)
for _sib in ("_common", "config", "links", "sources"):
    _loaded = sys.modules.get(_sib)
    if (
        _loaded is not None
        and f"core.scripts.{_sib}" not in sys.modules
        and getattr(_loaded, "__file__", None)
        and Path(_loaded.__file__).resolve().parent == Path(_SCRIPTS_DIR)
    ):
        sys.modules[f"core.scripts.{_sib}"] = _loaded

from core.scripts._common import (  # noqa: E402
    check_repository,
    configure_utf8_stdio,
    get_unique_safe_loader,
    has_symlink_ancestor,
    is_link,
    iter_markdown_notes,
    parse_frontmatter,
    read_frontmatter,
    safe_relative_path,
    split_frontmatter_raw,
)
from core.scripts.config import load_config  # noqa: E402
from core.scripts.links import (  # noqa: E402
    build_link_index,
    check_links,
    destinations,
    resolve_target_detail,
)
from core.scripts.sources import (  # noqa: E402
    is_iso_date as _is_iso_date,
    sibling_wisdom,
    unmapped_repo_message as _unmapped_message,
)

for _sib in ("_common", "config", "links", "sources"):
    if f"core.scripts.{_sib}" in sys.modules:
        sys.modules.setdefault(_sib, sys.modules[f"core.scripts.{_sib}"])

UniqueSafeLoader = get_unique_safe_loader()
ALLOWED_TYPES = ("project", "compiled", "written", "savepoint", "wisdom")
_NON_ORPHAN_TYPES = frozenset({"project", "project-index", "pending-review", "vault-map", "log", "savepoint"})
CHECKLIST = re.compile(r"^\s*[-*+]\s+\[[ xX]\]", re.MULTILINE)
TASK_PREFIXES = ("issues:", "repo-file:", "vault-note:")


def card_body(path):
    text = path.read_text(encoding="utf-8-sig")
    raw_yaml, body, _ = split_frontmatter_raw(text, strict=False)
    return body if raw_yaml is not None else ""


def inside_file(root, target):
    path = root / target
    return not is_link(path) and path.is_file() and path.resolve().is_relative_to(root.resolve())


def _is_template_note(note: Path, lint_root: Path) -> bool:
    rel_parts = note.relative_to(lint_root).parts
    if rel_parts and rel_parts[0] == "templates":
        return True
    if lint_root.name == "templates" and lint_root.parent.name != "compiled":
        return True
    if lint_root.parent.name == "templates" and lint_root.parent.parent.name != "compiled":
        return True
    return False


def _classify_vault_note(note: Path, lint_root: Path, *, in_wisdom_scan: bool) -> tuple[str, tuple[str, ...]] | None:
    if in_wisdom_scan or lint_root.name == "wisdom":
        return "wisdom", note.relative_to(lint_root).parts
    if lint_root.name == "projects":
        return "projects", note.relative_to(lint_root).parts
    is_vault_root = (
        (lint_root / "brain.toml").is_file()
        or (lint_root / "vault.toml").is_file()
        or (lint_root / "projects").is_dir()
        or (lint_root / "wisdom").is_dir()
    )
    if is_vault_root:
        vparts = note.relative_to(lint_root).parts
        if vparts and vparts[0] == "projects":
            return "projects", vparts[1:]
        if vparts and vparts[0] == "wisdom":
            return "wisdom", vparts[1:]
        return "vault_root", vparts
    for anc in lint_root.parents:
        if (anc / "brain.toml").is_file() or (anc / "vault.toml").is_file():
            if note.is_relative_to(anc / "projects"):
                return "projects", note.relative_to(anc / "projects").parts
            if note.is_relative_to(anc / "wisdom"):
                return "wisdom", note.relative_to(anc / "wisdom").parts
            return "vault_root", note.relative_to(anc).parts
    for depth_anc in (lint_root.parent, lint_root.parent.parent):
        if depth_anc == lint_root or depth_anc == depth_anc.parent:
            continue
        if depth_anc.name == "projects":
            return "projects", note.relative_to(depth_anc).parts
        if depth_anc.name == "wisdom":
            return "wisdom", note.relative_to(depth_anc).parts
    return None


def _layout_findings(
    note: Path,
    lint_root: Path,
    data: dict,
    *,
    in_wisdom_scan: bool = False,
    is_template: bool = False,
) -> list[str]:
    if is_template:
        return []
    classified = _classify_vault_note(note, lint_root, in_wisdom_scan=in_wisdom_scan)
    if classified is None:
        return []
    zone, parts = classified
    kind = data.get("type")
    if zone == "wisdom":
        if kind == "compiled":
            return ["compiled note cannot live under wisdom/; place compiled notes under projects/<project>/compiled/ or projects/contracts/"]
        return []
    if zone == "vault_root":
        if kind == "compiled" and not (len(parts) >= 4 and parts[0] == "example" and parts[2] == "compiled"):
            return ["compiled note in vault must live under projects/<project>/compiled/ or projects/contracts/"]
        return []
    in_project_compiled = len(parts) >= 3 and parts[0] != "contracts" and parts[1] == "compiled"
    in_contracts = len(parts) >= 2 and parts[0] == "contracts"
    in_compiled_slot = in_project_compiled or in_contracts
    if kind == "compiled" and not in_compiled_slot:
        return ["compiled note under projects/ must live in projects/<project>/compiled/ or projects/contracts/"]
    if in_compiled_slot and kind != "compiled":
        return ["notes inside projects/<project>/compiled/ or projects/contracts/ must have type: compiled"]
    return []


def metadata_findings(data, *, is_template: bool = False):
    findings = []
    if "type" in data and data["type"] is not None:
        kind = data["type"]
        if not isinstance(kind, str) or kind not in ALLOWED_TYPES:
            if isinstance(kind, str) and kind.strip().lower() == "note":
                findings.append(
                    "type must be compiled, project, written, savepoint or wisdom "
                    "(got 'note'; did you mean 'type: written'?)"
                )
            else:
                findings.append("type must be compiled, project, written, savepoint or wisdom")
    if not is_template and "source_files" in data:
        findings.append("unsupported frontmatter field 'source_files'; use 'source_paths' (single-repo) or 'sources' (multi-repo)")
    if not is_template and data.get("type") == "compiled" and "sources" not in data:
        raw_sp = data.get("source_paths")
        if "source_paths" not in data or raw_sp is None:
            findings.append("compiled note must declare a non-empty 'source_paths' or 'sources' list")
        elif not isinstance(raw_sp, list) or not raw_sp:
            findings.append("source_paths must be a non-empty list for compiled notes (or use 'sources' for multi-repo notes)")
        else:
            for item_path in raw_sp:
                if not safe_relative_path(item_path):
                    findings.append(f"source path must be literal and repository-relative: {item_path!r}")
    if "validity" in data:
        validity = data["validity"]
        if validity not in ("current", "rejected"):
            findings.append("validity must be 'current' or 'rejected'")
        elif validity == "rejected":
            reason = data.get("rejected_reason")
            if not isinstance(reason, str) or not reason.strip():
                findings.append("rejected_reason must be a non-empty string when validity is 'rejected'")
            if not _is_iso_date(data.get("rejected_at")):
                findings.append("rejected_at must be a valid ISO date (YYYY-MM-DD) when validity is 'rejected'")
        else:
            if data.get("rejected_reason") is not None or data.get("rejected_at") is not None:
                findings.append("rejected_reason and rejected_at require validity to be 'rejected'")
    elif data.get("rejected_reason") is not None or data.get("rejected_at") is not None:
        findings.append("rejected_reason and rejected_at require validity to be 'rejected'")
    if "review_at" in data and data["review_at"] is not None:
        if not _is_iso_date(data["review_at"]):
            findings.append("review_at must be a valid ISO date (YYYY-MM-DD)")
    if "supersedes" in data and data["supersedes"] is not None:
        sup = data["supersedes"]
        valid_str = isinstance(sup, str) and bool(sup.strip())
        valid_list = isinstance(sup, list) and bool(sup) and all(isinstance(item, str) and bool(item.strip()) for item in sup)
        if not (valid_str or valid_list):
            findings.append("supersedes must be a non-empty string or a non-empty list of non-empty strings")
    for field in ("aliases", "tags"):
        if field in data and data[field] is not None:
            items = data[field]
            if not isinstance(items, list) or not all(isinstance(item, str) and bool(item.strip()) for item in items):
                findings.append(f"{field} must be a list of non-empty strings")
    return findings


def task_source_findings(note, data, repository, body=None):
    if data.get("type") != "project":
        return []
    findings = []
    value = data.get("task_source")
    if value is not None and value != "none":
        kind = next((prefix for prefix in TASK_PREFIXES if isinstance(value, str) and value.startswith(prefix)), None)
        target = value[len(kind):] if kind else ""
        if not isinstance(value, str):
            findings.append("task_source must be one string or null: a project has one authoritative task location")
        elif kind is None:
            findings.append("task_source must be null, none, issues:<https URL>, repo-file:<path> or vault-note:<path>")
        elif kind == "issues:":
            if not re.fullmatch(r"https://\S+", target):
                findings.append("task_source issues: needs an https URL without spaces")
        elif not safe_relative_path(target):
            findings.append(f"task_source {kind} needs a literal relative path without traversal, globs or Git metadata")
        elif kind == "repo-file:":
            if repository is not None and not inside_file(repository, target):
                findings.append("task_source repo-file: does not exist in the mapped working tree")
        elif not target.startswith("notes/"):
            findings.append("task_source vault-note: must point inside the project's notes/ folder")
        elif not inside_file(note.parent, target):
            findings.append("task_source vault-note: does not exist inside the project folder")
    if CHECKLIST.search(card_body(note) if body is None else body):
        findings.append("project card must not carry a task checklist; link to the authoritative task location instead")
    return findings


def _lint_multi_repo_sources(record, data, config, checked, resolved, findings, unmapped):
    if "source_paths" in data or "source_commit" in data:
        findings.append({**record, "reason": "cannot mix multi-repo 'sources' with single-repo 'source_paths' or 'source_commit'"})
        return
    if data.get("type") not in ("compiled", "wisdom"):
        findings.append({**record, "reason": "sources list is only supported for compiled or wisdom notes"})
        return
    raw_sources = data.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        findings.append({**record, "reason": "sources must be a non-empty list"})
        return
    seen_repos = set()
    unmapped_set = set(config.get("unmapped_repos", []))
    mapped = {}
    note_unmapped = []
    for entry in raw_sources:
        if not isinstance(entry, dict):
            findings.append({**record, "reason": "each entry in sources must be a mapping"})
            continue
        repo_id = entry.get("repo")
        if not isinstance(repo_id, str) or not repo_id.strip():
            findings.append({**record, "reason": "each entry in sources needs a non-empty repo id"})
            continue
        if repo_id in seen_repos:
            findings.append({**record, "repo": repo_id, "reason": f"duplicate repository {repo_id!r} in sources"})
            continue
        seen_repos.add(repo_id)
        paths = entry.get("paths")
        if not isinstance(paths, list) or not paths:
            findings.append({**record, "repo": repo_id, "reason": "paths in sources entry must be a non-empty list"})
        else:
            for item_path in paths:
                if not safe_relative_path(item_path):
                    findings.append({
                        **record,
                        "repo": repo_id,
                        "reason": f"source path must be literal and repository-relative: {item_path!r}",
                    })
        if repo_id in unmapped_set:
            note_unmapped.append(repo_id)
            unmapped.append({**record, "repo": repo_id, "reason": _unmapped_message(repo_id)})
        elif repo_id not in config["repos"]:
            findings.append({**record, "repo": repo_id, "reason": f"repo id {repo_id!r} is not configured"})
        else:
            repo_path = config["repos"][repo_id]
            try:
                check_repository(repo_path, cache=checked)
                mapped[repo_id] = str(repo_path)
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                findings.append({**record, "repo": repo_id, "repository": str(repo_path), "reason": str(error)})
    if mapped:
        entry_record = {**record, "repos": sorted(mapped), "repositories": mapped}
        if note_unmapped:
            entry_record["unmapped_repos"] = sorted(note_unmapped)
        resolved.append(entry_record)


def _lint_note(note, label, config, checked, resolved, findings, unmapped, *, require_repo, lint_root=None, in_wisdom_scan=False):
    record = {"note": label}
    try:
        if is_link(note):
            raise ValueError("symlinked notes are not inspected")
        text = note.read_text(encoding="utf-8-sig")
        raw_yaml, body, _ = split_frontmatter_raw(text, strict=True)
        if raw_yaml is None:
            raise ValueError("missing YAML frontmatter")
        data = parse_frontmatter(raw_yaml, raw_string_keys=("source_commit", "commit"))
    except (OSError, ValueError, yaml.YAMLError, subprocess.TimeoutExpired) as error:
        findings.append({**record, "reason": str(error)})
        return None
    is_template = _is_template_note(note, lint_root) if lint_root is not None else False
    meta_issues = metadata_findings(data, is_template=is_template)
    if lint_root is not None:
        meta_issues.extend(_layout_findings(note, lint_root, data, in_wisdom_scan=in_wisdom_scan, is_template=is_template))
    kind = data.get("type")
    if "sources" in data and data["sources"] is not None:
        _lint_multi_repo_sources(record, data, config, checked, resolved, findings, unmapped)
        for reason in meta_issues:
            findings.append({**record, "reason": reason})
        return data
    if "sources" in data and data["sources"] is None:
        if "source_paths" in data or "source_commit" in data:
            findings.append({**record, "reason": "cannot mix multi-repo 'sources' with single-repo 'source_paths' or 'source_commit'"})
            for reason in meta_issues:
                findings.append({**record, "reason": reason})
            return data
        if kind != "wisdom":
            findings.append({**record, "reason": "sources must be a non-empty list"})
            for reason in meta_issues:
                findings.append({**record, "reason": reason})
            return data
    has_single_sources = data.get("source_paths") is not None
    repo_optional = (
        ((not require_repo) or kind in ("savepoint", "wisdom"))
        and not has_single_sources
        and kind not in ("compiled", "project")
    )
    if repo_optional and ("repo" not in data or data.get("repo") is None):
        entry = {**record}
        if isinstance(kind, str):
            entry["type"] = kind
        resolved.append(entry)
        for reason in meta_issues:
            findings.append({**record, "reason": reason})
        return data
    try:
        repo = data.get("repo")
        if not isinstance(repo, str) or not repo.strip():
            raise ValueError("repo must be a non-empty string")
        if repo in config.get("unmapped_repos", []):
            unmapped.append({**record, "repo": repo, "reason": _unmapped_message(repo)})
            for reason in task_source_findings(note, data, None, body=body):
                findings.append({**record, "repo": repo, "reason": reason})
            for reason in meta_issues:
                findings.append({**record, "repo": repo, "reason": reason})
            return data
        if repo not in config["repos"]:
            raise ValueError(f"repo id {repo!r} is not configured")
        path = config["repos"][repo]
        record.update(repo=repo, repository=str(path))
        check_repository(path, cache=checked)
        resolved.append(record)
        for reason in task_source_findings(note, data, path, body=body):
            findings.append({**record, "reason": reason})
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        findings.append({**record, "reason": str(error)})
    for reason in meta_issues:
        findings.append({**record, "reason": reason})
    return data


def _walk_safe_relative(start_dir: Path, rel_target: str, *, require_file: bool = False) -> Path | None:
    if not rel_target or rel_target.startswith("/") or "\\" in rel_target or "\0" in rel_target:
        return None
    current = start_dir
    if is_link(current):
        return None
    for part in PurePosixPath(rel_target).parts:
        if part in ("", "."):
            continue
        if part == "..":
            parent = current.parent
            if parent == current or is_link(parent):
                return None
            current = parent
        else:
            current = current / part
            if is_link(current) or not current.exists():
                return None
    if is_link(current) or (require_file and not current.is_file()):
        return None
    return current.resolve() if current.exists() else None


def _cross_link_into_root(source_root, target_root, finding):
    if finding.get("reason") != "local link escapes the selected root":
        return False
    target = finding.get("target")
    if not isinstance(target, str) or not target:
        return False
    note_path = source_root / finding["note"]
    if has_symlink_ancestor(note_path, source_root):
        return False
    resolved = _walk_safe_relative(note_path.parent, unquote(urlsplit(target).path))
    return (
        resolved is not None
        and resolved.is_relative_to(target_root)
        and not has_symlink_ancestor(resolved, target_root)
    )


def _supersedes_values(data: dict) -> list[str]:
    sup = data.get("supersedes")
    if isinstance(sup, str) and sup.strip():
        return [sup.strip()]
    if isinstance(sup, list) and sup and all(isinstance(x, str) and x.strip() for x in sup):
        return [x.strip() for x in sup]
    return []


def _resolve_supersedes_entry(item, raw_target, by_abs_path, by_key):
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw_target):
        return set(), False
    is_wiki = raw_target.startswith("[[") and raw_target.endswith("]]")
    inner = (raw_target[2:-2] if is_wiki else raw_target).split("|", 1)[0].split("#", 1)[0].strip()
    if not inner:
        return set(), True
    looks_local = (
        is_wiki
        or inner.lower().endswith(".md")
        or "/" in inner
        or "\\" in inner
        or bool(re.fullmatch(r"[\w.-]+", inner))
        or inner in by_key
    )
    if "\\" not in inner and "\0" not in inner and not inner.startswith("/"):
        probes = [inner] if inner.lower().endswith(".md") else [inner, f"{inner}.md"]
        for probe in probes:
            walked = _walk_safe_relative(item["path"].parent, probe, require_file=True)
            if walked is not None and walked in by_abs_path:
                return {by_abs_path[walked]}, True
    normalized = inner.replace("\\", "/").lstrip("./")
    for key in (inner, normalized):
        if key in by_key:
            others = set(by_key[key]) - {item["label"]}
            return (others if others else set(by_key[key])), True
    return set(), looks_local


def _lifecycle_checks(inspected_notes, projects, wisdom, findings, today_str):
    by_abs_path = {item["path"]: item["label"] for item in inspected_notes}
    by_key: dict[str, set[str]] = {}
    vault_parent = projects.parent
    shared_vault = wisdom is None or wisdom.parent == vault_parent
    for item in inspected_notes:
        path, label, root, data = item["path"], item["label"], item["root"], item["data"]
        keys = {label, path.name, path.stem, path.relative_to(root).as_posix()}
        if shared_vault and path.is_relative_to(vault_parent):
            keys.add(path.relative_to(vault_parent).as_posix())
        for key in list(keys):
            by_key.setdefault(key, set()).add(label)
            if key.lower().endswith(".md"):
                by_key.setdefault(key[:-3], set()).add(label)
        title = data.get("title")
        if isinstance(title, str) and title.strip():
            by_key.setdefault(title.strip(), set()).add(label)
        aliases = data.get("aliases")
        if isinstance(aliases, list):
            for alias in aliases:
                if isinstance(alias, str) and alias.strip():
                    clean_alias = alias.strip()
                    by_key.setdefault(clean_alias, set()).add(label)
                    if clean_alias.lower().endswith(".md"):
                        by_key.setdefault(clean_alias[:-3], set()).add(label)

    edges: dict[str, list[str]] = {}
    for item in inspected_notes:
        targets = set()
        for raw_target in _supersedes_values(item["data"]):
            matched, looks_local = _resolve_supersedes_entry(item, raw_target, by_abs_path, by_key)
            if len(matched) > 1:
                findings.append({
                    "note": item["label"],
                    "target": raw_target,
                    "matches": sorted(matched),
                    "reason": (
                        f"supersedes target {raw_target!r} is ambiguous "
                        f"(matches {', '.join(sorted(matched))}); use a qualified path"
                    ),
                })
            elif len(matched) == 1:
                targets.update(matched)
            elif looks_local:
                findings.append({
                    "note": item["label"],
                    "target": raw_target,
                    "reason": f"supersedes target {raw_target!r} does not match any inspected note",
                })
        if targets:
            edges[item["label"]] = sorted(targets)

    state: dict[str, int] = {}
    stack: list[str] = []
    reported_cycles: set[tuple[str, ...]] = set()

    def dfs(node: str):
        state[node] = 1
        stack.append(node)
        for nxt in edges.get(node, ()):
            nxt_state = state.get(nxt, 0)
            if nxt_state == 0:
                dfs(nxt)
            elif nxt_state == 1:
                cycle = stack[stack.index(nxt):]
                min_idx = min(range(len(cycle)), key=lambda idx: cycle[idx])
                canonical = tuple(cycle[min_idx:] + cycle[:min_idx])
                if canonical not in reported_cycles:
                    reported_cycles.add(canonical)
                    chain = " -> ".join([*canonical, canonical[0]])
                    findings.append({"note": canonical[0], "reason": f"supersedes cycle detected: {chain}"})
        stack.pop()
        state[node] = 2

    for node in sorted(edges):
        if state.get(node, 0) == 0:
            dfs(node)

    expired_review_at = []
    superseded_by: dict[str, set[str]] = {}
    for item in inspected_notes:
        data = item["data"]
        validity = data.get("validity")
        if validity != "rejected" and _is_iso_date(data.get("review_at")):
            rev_str = str(data["review_at"])
            if rev_str <= today_str:
                entry = {
                    "note": item["label"],
                    "review_at": rev_str,
                    "title": str(data.get("title") or item["path"].stem),
                }
                if isinstance(data.get("type"), str):
                    entry["type"] = data["type"]
                expired_review_at.append(entry)
        if validity in (None, "current"):
            for tgt in edges.get(item["label"], ()):
                if tgt != item["label"]:
                    superseded_by.setdefault(tgt, set()).add(item["label"])

    superseded_active = []
    for item in inspected_notes:
        label = item["label"]
        if label in superseded_by and item["data"].get("validity") != "rejected":
            superseded_active.append({"note": label, "superseded_by": sorted(superseded_by[label])})
    return expired_review_at, superseded_active


def _normalize_alias(raw_alias: str) -> str:
    cleaned = " ".join(raw_alias.strip().split())
    if cleaned.lower().endswith(".md"):
        cleaned = cleaned[:-3].strip()
    return cleaned.casefold()


def _graph_checks(inspected_notes, projects, wisdom, link_index):
    by_resolved_path = {item["path"]: item for item in inspected_notes}
    peers = {"projects": projects, **({"wisdom": wisdom} if wisdom is not None else {})}
    names = link_index["names"]
    texts = link_index["texts"]
    headings_cache = link_index.setdefault("headings", {})

    alias_owners: dict[str, set[str]] = {}
    inbound_from_active: dict[Path, set[Path]] = {}
    zombie_links = []

    for item in inspected_notes:
        data = item["data"]
        if item.get("is_template") or data.get("validity") == "rejected":
            continue
        raw_aliases = data.get("aliases")
        if isinstance(raw_aliases, list):
            for alias in raw_aliases:
                if isinstance(alias, str) and alias.strip():
                    norm = _normalize_alias(alias)
                    if norm:
                        alias_owners.setdefault(norm, set()).add(item["label"])
        if data.get("type") in ("pending-review", "log"):
            continue
        src_path = item["path"]
        src_text = texts.get(src_path)
        if src_text is None:
            try:
                src_text = src_path.read_text(encoding="utf-8-sig")
            except (OSError, ValueError):
                continue
        for target, wiki, line in destinations(src_text):
            dst_path, err = resolve_target_detail(
                item["root"],
                src_path,
                target,
                wiki,
                names,
                peer_roots=peers,
                link_check=is_link,
                texts=texts,
                headings_cache=headings_cache,
            )
            if err is not None or dst_path is None:
                continue
            if dst_path != src_path:
                inbound_from_active.setdefault(dst_path, set()).add(src_path)
            dst_item = by_resolved_path.get(dst_path)
            if dst_item is not None and dst_item["data"].get("validity") == "rejected":
                zombie_links.append({
                    "note": item["label"],
                    "line": line,
                    "target": target,
                    "resolved_target": dst_item["label"],
                    "reason": f"active note links to rejected note {dst_item['label']!r}",
                })

    vault_parent = projects.parent
    if vault_parent != projects and not is_link(vault_parent):
        vault_map = vault_parent / "Vault Map.md"
        if vault_map.is_file() and not is_link(vault_map):
            vm_resolved = vault_map.resolve()
            if vm_resolved not in by_resolved_path:
                try:
                    vm_text = vm_resolved.read_text(encoding="utf-8-sig")
                except (OSError, ValueError):
                    vm_text = None
                if vm_text is not None:
                    for target, wiki, line in destinations(vm_text):
                        dst_path, err = resolve_target_detail(
                            vault_parent,
                            vm_resolved,
                            target,
                            wiki,
                            names,
                            peer_roots=peers,
                            link_check=is_link,
                            texts=texts,
                            headings_cache=headings_cache,
                        )
                        if err is not None or dst_path is None:
                            continue
                        inbound_from_active.setdefault(dst_path, set()).add(vm_resolved)
                        dst_item = by_resolved_path.get(dst_path)
                        if dst_item is not None and dst_item["data"].get("validity") == "rejected":
                            zombie_links.append({
                                "note": "Vault Map.md",
                                "line": line,
                                "target": target,
                                "resolved_target": dst_item["label"],
                                "reason": f"active note links to rejected note {dst_item['label']!r}",
                            })

    orphans = []
    for item in inspected_notes:
        data = item["data"]
        if (
            item.get("is_template")
            or item.get("zone") == "vault_root"
            or data.get("validity") == "rejected"
            or data.get("type") in _NON_ORPHAN_TYPES
        ):
            continue
        if not inbound_from_active.get(item["path"]):
            entry = {
                "note": item["label"],
                "title": str(data.get("title") or item["path"].stem),
            }
            if isinstance(data.get("type"), str):
                entry["type"] = data["type"]
            orphans.append(entry)

    duplicate_aliases = [
        {"alias": alias, "notes": sorted(owners)}
        for alias, owners in sorted(alias_owners.items())
        if len(owners) >= 2
    ]
    orphans.sort(key=lambda item: item["note"])
    zombie_links.sort(key=lambda item: (item["note"], item["line"], item["target"]))
    return orphans, zombie_links, duplicate_aliases


def lint_projects(
    config_path,
    projects_path,
    *,
    wisdom_path=None,
    machines_path=None,
    today=None,
    graph=False,
):
    config = load_config(config_path, machines_path=machines_path)
    projects_raw = Path(projects_path).expanduser()
    if is_link(projects_raw):
        raise ValueError("symlinked projects directory is not inspected")
    projects = projects_raw.resolve()
    if not projects.is_dir():
        raise ValueError("projects directory is missing or inaccessible")
    wisdom = None
    if wisdom_path is not None:
        wisdom_raw = Path(wisdom_path).expanduser()
        if is_link(wisdom_raw):
            raise ValueError("symlinked wisdom directory is not inspected")
        wisdom = wisdom_raw.resolve()
        if not wisdom.is_dir():
            raise ValueError("wisdom directory is missing or inaccessible")
    else:
        wisdom = sibling_wisdom(projects)
    findings = []
    resolved = []
    unmapped = []
    checked = {}
    inspected_notes = []
    for note in iter_markdown_notes(projects):
        label = note.relative_to(projects).as_posix()
        data = _lint_note(note, label, config, checked, resolved, findings, unmapped, require_repo=True, lint_root=projects)
        if isinstance(data, dict):
            classified = _classify_vault_note(note, projects, in_wisdom_scan=False)
            inspected_notes.append({
                "path": note.resolve(),
                "label": label,
                "root": projects,
                "data": data,
                "is_template": _is_template_note(note, projects),
                "zone": classified[0] if classified is not None else "projects",
            })
    peer_roots = {"projects": projects, "wisdom": wisdom} if wisdom is not None else None
    link_index = (
        build_link_index((projects, wisdom), link_check=is_link)
        if wisdom is not None
        else build_link_index((projects,), link_check=is_link)
    )
    for finding in check_links(projects, peer_roots=peer_roots, link_check=is_link, _index=link_index)["findings"]:
        findings.append(finding)
    if wisdom is not None:
        for note in iter_markdown_notes(wisdom):
            label = f"wisdom/{note.relative_to(wisdom).as_posix()}"
            data = _lint_note(
                note,
                label,
                config,
                checked,
                resolved,
                findings,
                unmapped,
                require_repo=False,
                lint_root=wisdom,
                in_wisdom_scan=True,
            )
            if isinstance(data, dict):
                inspected_notes.append({
                    "path": note.resolve(),
                    "label": label,
                    "root": wisdom,
                    "data": data,
                    "is_template": _is_template_note(note, wisdom),
                    "zone": "wisdom",
                })
        for finding in check_links(wisdom, peer_roots=peer_roots, link_check=is_link, _index=link_index)["findings"]:
            findings.append({**finding, "note": f"wisdom/{finding['note']}"})
    today_str = (
        today.isoformat()
        if isinstance(today, datetime.date)
        else (str(today) if today is not None else datetime.datetime.now(datetime.timezone.utc).date().isoformat())
    )
    expired_review_at, superseded_active = _lifecycle_checks(inspected_notes, projects, wisdom, findings, today_str)
    report = {"resolved": resolved, "findings": findings}
    if unmapped:
        report["unmapped"] = unmapped
    if expired_review_at:
        report["expired_review_at"] = expired_review_at
    if superseded_active:
        report["superseded_active"] = superseded_active
    if graph:
        orphans, zombie_links, duplicate_aliases = _graph_checks(inspected_notes, projects, wisdom, link_index)
        report["orphans"] = orphans
        report["zombie_links"] = zombie_links
        report["duplicate_aliases"] = duplicate_aliases
    return report


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Resolve project notes through an explicit local or portable repository map")
    parser.add_argument("config")
    parser.add_argument("projects", type=Path, help="Project-note directory; only its Markdown files are inspected")
    parser.add_argument("--machines", default=None, help="Optional machines.toml mapping file for brain.toml")
    parser.add_argument("--wisdom", type=Path, default=None, help="Optional wisdom-note directory to lint alongside projects (auto-discovered at <vault>/wisdom when omitted)")
    parser.add_argument("--graph", action="store_true", help="Compute deterministic wiki-graph checks (orphans, zombie_links, duplicate_aliases)")
    parser.add_argument("--fail-on-expired", action="store_true", help="Exit with status 1 when active notes have expired review_at dates")
    parser.add_argument("--fail-on-superseded", action="store_true", help="Exit with status 1 when active notes remain superseded by another current note")
    args = parser.parse_args(argv)
    try:
        report = lint_projects(
            args.config,
            args.projects,
            wisdom_path=args.wisdom,
            machines_path=args.machines,
            graph=args.graph,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"Cannot lint repository mappings: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    failed = bool(report["findings"])
    if args.fail_on_expired and report.get("expired_review_at"):
        failed = True
    if args.fail_on_superseded and report.get("superseded_active"):
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
