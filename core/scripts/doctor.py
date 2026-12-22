"""Stdlib-first, privacy-redacted self-service diagnostics (`brain doctor`)."""

import argparse
from contextlib import suppress
import datetime
import importlib
import io
import json
import os
import re
import sys
import time
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
_PRODUCT_DIR = str(Path(__file__).resolve().parents[2])
for _p in (_PRODUCT_DIR, _SCRIPTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.scripts._common import (  # noqa: E402
    PRODUCT,
    Refusal,
    __version__,
    _sync_sibling_alias,
    configure_utf8_stdio,
    is_iso_date,
    is_link,
    iter_markdown_notes,
    parse_frontmatter_checked,
    run_git,
)

_sync_sibling_alias("config")
_sync_sibling_alias("install")
_sync_sibling_alias("mcp")
_sync_sibling_alias("setup")
from core.scripts import config as config_mod  # noqa: E402
from core.scripts import install as install_mod  # noqa: E402
from core.scripts import mcp as mcp_mod  # noqa: E402
from core.scripts import setup as setup_mod  # noqa: E402

_sync_sibling_alias("config", config_mod)
_sync_sibling_alias("install", install_mod)
_sync_sibling_alias("mcp", mcp_mod)
_sync_sibling_alias("setup", setup_mod)
_sync_sibling_alias("doctor", sys.modules.get(__name__))

RETIRED_V01_SKILLS = frozenset(
    {
        "new-feature",
        "feature-analyze",
        "feature-plan",
        "feature-build",
        "feature-review",
        "feature-verify",
        "change-request",
    }
)
_STATUS_RANK = {"ok": 0, "warn": 1, "fail": 2}
_PIP_FIX = "python -m pip install -r requirements.txt"


def _worst_status(statuses) -> str:
    best = "ok"
    for st in statuses:
        if _STATUS_RANK.get(st, 0) > _STATUS_RANK[best]:
            best = st
    return best


def _probe_optional_dep(module_name: str) -> bool:
    try:
        mod = importlib.import_module(module_name)
        return mod is not None
    except (ImportError, ModuleNotFoundError):
        return False


def _build_redactors(*, home: Path | None, vault: Path | None) -> list[tuple[re.Pattern, str]]:
    pairs: list[tuple[str, str]] = []

    def _add_variants(target: Path | None, token: str) -> None:
        if target is None:
            return
        candidates = [target]
        with suppress(OSError, RuntimeError, ValueError):
            candidates.append(Path(os.path.abspath(target)))
        with suppress(OSError, RuntimeError, ValueError):
            candidates.append(target.resolve())
        for cand in candidates:
            for raw in (str(cand), cand.as_posix()):
                cleaned = raw.rstrip("\\/")
                if len(cleaned) >= 2:
                    pairs.append((cleaned, token))

    _add_variants(vault, "<vault>")
    homes: list[Path] = []
    if home is not None:
        homes.append(home)
    for env_key in ("HOME", "USERPROFILE"):
        raw_env = (os.environ.get(env_key) or "").strip()
        if raw_env:
            homes.append(Path(raw_env))
    with suppress(OSError, RuntimeError):
        homes.append(Path.home())
    for h_path in homes:
        _add_variants(h_path, "~")

    # Deduplicate keeping first token priority (<vault> before ~), then sort longest-first within each token group
    seen: set[str] = set()
    vault_items: list[tuple[str, str]] = []
    home_items: list[tuple[str, str]] = []
    flags = re.IGNORECASE if os.name == "nt" else 0
    for prefix, token in pairs:
        norm = prefix.lower() if os.name == "nt" else prefix
        if norm in seen:
            continue
        seen.add(norm)
        (vault_items if token == "<vault>" else home_items).append((prefix, token))

    vault_items.sort(key=lambda item: len(item[0]), reverse=True)
    home_items.sort(key=lambda item: len(item[0]), reverse=True)
    compiled: list[tuple[re.Pattern, str]] = []
    for prefix, token in (*vault_items, *home_items):
        pat = re.compile(re.escape(prefix) + r"(?=$|[\\/\"'\s,;)\]}:])", flags)
        compiled.append((pat, token))
    return compiled


def redact_text(text: str, redactors: list[tuple[re.Pattern, str]]) -> str:
    out = text
    for pat, token in redactors:
        out = pat.sub(token, out)
    return out


def _redact_obj(value, redactors: list[tuple[re.Pattern, str]]):
    if isinstance(value, str):
        return redact_text(value, redactors)
    if isinstance(value, list):
        return [_redact_obj(elem, redactors) for elem in value]
    if isinstance(value, dict):
        return {k: _redact_obj(v, redactors) for k, v in value.items()}
    return value


def _make_check(name: str, status: str, detail: str, fix: str | None = None, **extra) -> dict:
    item = {"name": name, "status": status, "detail": detail, "fix": fix}
    item.update(extra)
    return item


def _finalize_group(checks: list[dict], summary: str, **extra) -> dict:
    status = _worst_status(c["status"] for c in checks)
    first_fix = next((c["fix"] for c in checks if c["status"] == status and c.get("fix")), None)
    if first_fix is None:
        first_fix = next((c["fix"] for c in checks if c.get("fix")), None)
    grp = {"status": status, "summary": summary, "fix": first_fix, "checks": checks}
    grp.update(extra)
    return grp


def _check_runtime() -> tuple[dict, bool, bool]:
    checks: list[dict] = []
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info >= (3, 12):
        checks.append(_make_check("python_version", "ok", f"Python {py_ver} (>= 3.12)"))
    else:
        checks.append(
            _make_check(
                "python_version",
                "fail",
                f"Python {py_ver} is below required 3.12",
                fix="Install Python 3.12+ and recreate .venv: python3.12 -m venv .venv",
            )
        )

    install_mode = "checkout" if (PRODUCT / ".git").exists() else "wheel"
    checks.append(_make_check("install_mode", "ok", f"Running from {install_mode} ({PRODUCT})"))

    win_alias = setup_mod.is_windows_store_python(sys.executable)
    ephemeral_uv = setup_mod.is_ephemeral_uv_python(sys.executable) or setup_mod.is_ephemeral_uv_python(sys.prefix)
    if win_alias:
        checks.append(
            _make_check(
                "python_persistence",
                "warn",
                f"Interpreter resolves to WindowsApps alias ({sys.executable})",
                fix="Create a virtual environment (python -m venv .venv) and pass --python <venv-python> for MCP bootstrap",
            )
        )
    elif ephemeral_uv:
        checks.append(
            _make_check(
                "python_persistence",
                "warn",
                f"Interpreter is in an ephemeral uv/uvx cache ({sys.executable})",
                fix="Use a persistent Python (.venv or uv tool install uzime-brain) before registering MCP",
            )
        )
    else:
        checks.append(_make_check("python_persistence", "ok", f"Persistent Python interpreter ({sys.executable})"))

    yaml_ok = _probe_optional_dep("yaml")
    md_ok = _probe_optional_dep("markdown_it")
    missing_pkgs = [
        pkg
        for pkg, ok in (("PyYAML", yaml_ok), ("markdown-it-py", md_ok))
        if not ok
    ]
    if missing_pkgs:
        checks.append(
            _make_check(
                "optional_dependencies",
                "warn",
                f"Missing optional package(s): {', '.join(missing_pkgs)}",
                fix=_PIP_FIX,
                missing=missing_pkgs,
            )
        )
    else:
        checks.append(_make_check("optional_dependencies", "ok", "PyYAML and markdown-it-py are importable", missing=[]))

    summary = f"Python {py_ver} ({install_mode}), optional_deps={'ok' if not missing_pkgs else 'missing:' + ','.join(missing_pkgs)}"
    grp = _finalize_group(
        checks,
        summary,
        python_version=py_ver,
        python_executable=sys.executable,
        install_mode=install_mode,
        windows_store_alias=win_alias,
        ephemeral_uv_python=ephemeral_uv,
        optional_dependencies={"yaml": yaml_ok, "markdown_it": md_ok},
    )
    return grp, yaml_ok, md_ok


def _check_git_and_config(*, vault_arg, config_arg, machines_arg, active_cwd: Path) -> tuple[dict, dict]:
    checks: list[dict] = []
    git_version = None
    try:
        git_res = run_git(None, "--version", timeout=5)
        if git_res.returncode == 0 and git_res.stdout.strip():
            git_version = git_res.stdout.strip()
            checks.append(_make_check("git_binary", "ok", git_version))
        else:
            checks.append(_make_check("git_binary", "fail", "git --version failed", fix="Install Git and ensure 'git' is on PATH"))
    except (OSError, ValueError) as err:
        checks.append(_make_check("git_binary", "fail", f"git unavailable: {err}", fix="Install Git and ensure 'git' is on PATH"))

    ctx = config_mod.resolve_runtime_context(
        vault=vault_arg,
        config=config_arg,
        machines=machines_arg,
        cwd=active_cwd,
        product_root=PRODUCT,
    )
    cfg_err = ctx.get("config_error")
    vault_root = ctx.get("vault_root")
    config_path = ctx.get("config_path")
    machines_path = ctx.get("machines_path")
    loaded_cfg = ctx.get("config")
    explicit = config_mod.has_explicit_override(vault=vault_arg, config=config_arg, machines=machines_arg)

    has_link_issue = (
        cfg_err == config_mod.SYMLINK_CONFIG_ERROR
        or (vault_root is not None and is_link(vault_root))
        or (config_path is not None and is_link(config_path))
        or (machines_path is not None and is_link(machines_path))
    )
    if has_link_issue:
        checks.append(
            _make_check(
                "symlink_safety",
                "fail",
                config_mod.SYMLINK_CONFIG_ERROR,
                fix="Replace symlinked vault or configuration files with real directories and regular TOML files",
            )
        )
    else:
        checks.append(_make_check("symlink_safety", "ok", "Vault and configuration paths are non-symlinked"))

    if cfg_err is not None:
        checks.append(
            _make_check(
                "config_resolution",
                "fail",
                cfg_err,
                fix="Run 'brain config <vault>' and fix TOML syntax, schema, or path errors",
            )
        )
    elif loaded_cfg is not None and config_path is not None:
        schema_ver = loaded_cfg.get("schema_version")
        m_note = f" + {machines_path}" if machines_path is not None else ""
        checks.append(
            _make_check(
                "config_resolution",
                "ok",
                f"Loaded v{schema_ver} config ({config_path}{m_note})",
            )
        )
    elif explicit:
        checks.append(
            _make_check(
                "config_resolution",
                "fail",
                f"No brain.toml or vault.toml found in {vault_root or config_arg or vault_arg}",
                fix="brain setup init --vault <vault-dir> --format v2 --machines ~/.config/uzime-brain/machines.toml --name \"<name>\" --reading-language en --reply-language en --time-zone UTC",
            )
        )
    else:
        checks.append(
            _make_check(
                "config_resolution",
                "warn",
                "No Brain vault configured yet (first-run state)",
                fix="brain setup init --vault <vault-dir> --format v2 --machines ~/.config/uzime-brain/machines.toml --name \"<name>\" --reading-language en --reply-language en --time-zone UTC",
            )
        )

    id_warnings: list[str] = []
    if loaded_cfg is not None and config_path is not None:
        id_warnings = config_mod.identity_warnings(config_path, loaded_cfg["preferences"])
        if id_warnings:
            checks.append(
                _make_check(
                    "identity_parity",
                    "warn",
                    "; ".join(id_warnings),
                    fix="Update Me.local.md or [preferences] in brain.toml / vault.toml so Reading language, Reply language, and Time zone match",
                )
            )
        else:
            checks.append(_make_check("identity_parity", "ok", "Me.local.md preferences match configuration"))

    is_wt = bool(ctx.get("is_worktree"))
    wt_path = ctx.get("active_worktree_path")
    if not is_wt:
        wt_top, common_root = config_mod._git_toplevel_and_common(active_cwd)
        if (
            wt_top is not None
            and common_root is not None
            and os.path.normcase(str(wt_top)) != os.path.normcase(str(common_root))
        ):
            is_wt = True
            wt_path = wt_top
    if is_wt:
        checks.append(
            _make_check(
                "worktree_detection",
                "ok",
                f"Active linked Git worktree detected ({wt_path})",
            )
        )
    else:
        checks.append(_make_check("worktree_detection", "ok", "Standard working directory (not a linked Git worktree)"))

    schema_version = loaded_cfg.get("schema_version") if isinstance(loaded_cfg, dict) else None
    summary = (
        f"v{schema_version} vault configured"
        if schema_version is not None
        else ("configuration error" if cfg_err or explicit else "unconfigured")
    )
    if is_wt:
        summary += " (git worktree)"
    grp = _finalize_group(
        checks,
        summary,
        git_version=git_version,
        vault_root=str(vault_root) if vault_root is not None else None,
        config_path=str(config_path) if config_path is not None else None,
        machines_path=str(machines_path) if machines_path is not None else None,
        schema_version=schema_version,
        matched_repo_id=ctx.get("matched_repo_id"),
        is_worktree=is_wt,
        active_worktree_path=str(wt_path) if wt_path is not None else None,
        identity_warnings=id_warnings,
    )
    return grp, ctx


def _check_repositories(loaded_cfg: dict | None) -> dict:
    checks: list[dict] = []
    if not isinstance(loaded_cfg, dict):
        checks.append(_make_check("repository_mappings", "ok", "Skipped repository checks (no valid configuration loaded)"))
        return _finalize_group(
            checks,
            "0 mapped, 0 unmapped",
            mapped_repos=[],
            unmapped_repos=[],
            missing_repos=[],
            shallow_repos=[],
        )

    repos = loaded_cfg.get("repos") or {}
    unmapped = sorted(loaded_cfg.get("unmapped_repos") or [])
    mapped_ids = sorted(repos)
    missing_repos: list[str] = []
    shallow_repos: list[str] = []

    if unmapped:
        checks.append(
            _make_check(
                "unmapped_repositories",
                "warn",
                f"{len(unmapped)} declared repository(ies) unmapped on this machine: {', '.join(unmapped)}",
                fix=f"brain pick map --id {unmapped[0]} --path <local-checkout-dir>",
            )
        )
    else:
        checks.append(_make_check("unmapped_repositories", "ok", "No unmapped repositories"))

    if not mapped_ids:
        checks.append(_make_check("mapped_repositories", "ok", "0 mapped repositories configured"))
    for repo_id in mapped_ids:
        repo_path = Path(repos[repo_id])
        if not repo_path.is_dir():
            missing_repos.append(repo_id)
            checks.append(
                _make_check(
                    f"repo:{repo_id}",
                    "fail",
                    f"Mapped repository '{repo_id}' directory is missing: {repo_path}",
                    fix=f"Clone '{repo_id}' to {repo_path} or update [repos.{repo_id}].path in machines.toml / vault.toml",
                )
            )
            continue
        try:
            res = run_git(repo_path, "rev-parse", "--show-toplevel", "--is-shallow-repository", timeout=5)
            lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
        except OSError as err:
            missing_repos.append(repo_id)
            checks.append(
                _make_check(
                    f"repo:{repo_id}",
                    "fail",
                    f"Failed running git in '{repo_id}' ({repo_path}): {err}",
                    fix="Ensure Git is installed and repository permissions allow access",
                )
            )
            continue
        if res.returncode != 0 or len(lines) < 2:
            missing_repos.append(repo_id)
            checks.append(
                _make_check(
                    f"repo:{repo_id}",
                    "fail",
                    f"Mapped path for '{repo_id}' is not an accessible Git working tree: {repo_path}",
                    fix=f"Point [repos.{repo_id}].path to a valid Git repository root",
                )
            )
            continue
        top_resolved = Path(lines[0]).resolve()
        if top_resolved != repo_path.resolve():
            missing_repos.append(repo_id)
            checks.append(
                _make_check(
                    f"repo:{repo_id}",
                    "fail",
                    f"Mapped path for '{repo_id}' ({repo_path}) is a subdirectory of Git root {top_resolved}",
                    fix=f"Update [repos.{repo_id}].path to {top_resolved}",
                )
            )
            continue
        is_shallow = lines[-1].lower() == "true"
        if is_shallow:
            shallow_repos.append(repo_id)
            checks.append(
                _make_check(
                    f"repo:{repo_id}",
                    "warn",
                    f"Repository '{repo_id}' ({repo_path}) is a shallow clone; older source_commit baselines may return cannot_verify",
                    fix=f"git -C {repo_path} fetch --unshallow",
                )
            )
        else:
            checks.append(_make_check(f"repo:{repo_id}", "ok", f"Repository '{repo_id}' verified ({repo_path})"))

    summary = f"{len(mapped_ids)} mapped, {len(unmapped)} unmapped, {len(missing_repos)} missing, {len(shallow_repos)} shallow"
    return _finalize_group(
        checks,
        summary,
        mapped_repos=mapped_ids,
        unmapped_repos=unmapped,
        missing_repos=missing_repos,
        shallow_repos=shallow_repos,
    )


def _client_skill_dirs(home: Path, env: dict) -> list[tuple[str, Path]]:
    codex_home = Path(env["CODEX_HOME"]).expanduser() if env.get("CODEX_HOME") else home / ".codex"
    opencode_home = setup_mod._default_opencode_dir(home, env)
    candidates = [
        ("claude", home / ".claude" / "skills", home),
        ("codex", home / ".agents" / "skills", home),
        ("codex", codex_home / "skills", None if env.get("CODEX_HOME") else home),
        ("cursor", home / ".cursor" / "skills", home),
        ("opencode", opencode_home / "skills", None if env.get("XDG_CONFIG_HOME") else home),
        ("pi", home / ".pi" / "agent" / "skills", home),
    ]
    out: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for client, folder, stop_root in candidates:
        if os.path.lexists(folder) and setup_mod._is_nonlink_within(folder, stop_root) and folder.is_dir():
            key = os.path.normcase(str(folder.resolve()))
            if key not in seen:
                seen.add(key)
                out.append((client, folder))
    return out


def _check_clients_and_drift(*, vault_root: Path | None, state_arg: Path | str | None, home: Path, env: dict) -> dict:
    checks: list[dict] = []
    has_drift = False
    drifted_count = 0
    modified_count = 0
    broken_ledger_count = 0

    cand_state: Path | None = None
    if state_arg is not None:
        cand_state = Path(state_arg).expanduser()
    elif vault_root is not None and not is_link(vault_root) and vault_root.is_dir():
        cand_state = vault_root / ".local" / "install"

    if cand_state is not None and (state_arg is not None or os.path.lexists(cand_state)):
        try:
            checked_state = install_mod.check_state(cand_state)
            ledger_file = install_mod.check_state_subpath(checked_state, checked_state / "ledger.json")
            if ledger_file.exists():
                status_payload = install_mod.compute_status_report(checked_state, check_drift=True)
                has_drift = bool(status_payload.get("has_drift"))
                for run_entry in status_payload.get("runs", []):
                    for item in run_entry.get("items", []):
                        if item.get("drifted"):
                            drifted_count += 1
                            if item.get("target_modified"):
                                modified_count += 1
                            if "broken_link" in (item.get("drift_reasons") or ()):
                                broken_ledger_count += 1
                if has_drift:
                    fix_cmd = "brain sync --keep-modified" if modified_count else "brain sync"
                    checks.append(
                        _make_check(
                            "install_ledger_drift",
                            "warn",
                            f"{drifted_count} installed item(s) drifted in {checked_state} "
                            f"(modified={modified_count}, broken_links={broken_ledger_count})",
                            fix=fix_cmd,
                        )
                    )
                else:
                    checks.append(_make_check("install_ledger_drift", "ok", f"Install ledger clean ({checked_state})"))
            else:
                checks.append(_make_check("install_ledger_drift", "ok", f"No install ledger yet at {checked_state}"))
        except (OSError, ValueError, json.JSONDecodeError, Refusal) as err:
            checks.append(
                _make_check(
                    "install_ledger_drift",
                    "fail",
                    f"Install state/ledger invalid at {cand_state}: {err}",
                    fix=f"Inspect or restore {cand_state}/ledger.json",
                )
            )
    else:
        checks.append(_make_check("install_ledger_drift", "ok", "No client install state recorded yet"))

    dangling_links: list[dict] = []
    retired_v01: list[dict] = []
    detected_clients: list[str] = []
    for client, skills_dir in _client_skill_dirs(home, env):
        if client not in detected_clients:
            detected_clients.append(client)
        try:
            entries = sorted(os.scandir(skills_dir), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            epath = Path(entry.path)
            entry_link = is_link(epath)
            if entry.name in RETIRED_V01_SKILLS and (entry_link or epath.is_dir()):
                retired_v01.append(
                    {
                        "client": client,
                        "skill": entry.name,
                        "path": str(epath),
                        "is_link": entry_link,
                    }
                )
            if entry_link and not epath.exists():
                dangling_links.append(
                    {
                        "client": client,
                        "name": entry.name,
                        "path": str(epath),
                    }
                )

    if retired_v01:
        names = sorted({item["skill"] for item in retired_v01})
        paths_hint = " ".join(item["path"] for item in retired_v01[:3])
        checks.append(
            _make_check(
                "retired_v01_skills",
                "warn",
                f"Found {len(retired_v01)} retired v0.1.0 skill entry(ies) ({', '.join(names)})",
                fix=f"Remove retired v0.1.0 skill entries (e.g. {paths_hint}) and use /build-feature, /brain-review, /fix-bug",
            )
        )
    else:
        checks.append(_make_check("retired_v01_skills", "ok", "No retired v0.1.0 skill links detected"))

    if dangling_links:
        first_path = dangling_links[0]["path"]
        checks.append(
            _make_check(
                "dangling_client_links",
                "warn",
                f"Found {len(dangling_links)} dangling link(s) in client skill folders (first: {first_path})",
                fix=f"Remove dangling link {first_path} or run 'brain sync'",
            )
        )
    else:
        checks.append(_make_check("dangling_client_links", "ok", "No dangling links in detected client skill folders"))

    summary = (
        f"clients={len(detected_clients)}, drift={drifted_count}, "
        f"retired_v01={len(retired_v01)}, dangling={len(dangling_links)}"
    )
    return _finalize_group(
        checks,
        summary,
        detected_clients=detected_clients,
        has_drift=has_drift,
        drifted_count=drifted_count,
        dangling_links=dangling_links,
        retired_v01_skills=retired_v01,
    )


def _stdlib_vault_scan(vault_root: Path) -> tuple[int, list[dict]]:
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    note_count = 0
    overdue: list[dict] = []
    for folder_name in ("projects", "wisdom"):
        folder = vault_root / folder_name
        if not folder.exists() or is_link(folder) or not folder.is_dir():
            continue
        for note in iter_markdown_notes(folder):
            note_count += 1
            with suppress(OSError, UnicodeDecodeError):
                meta, err = parse_frontmatter_checked(note.read_text(encoding="utf-8-sig"))
                if err is None and isinstance(meta, dict) and meta.get("validity") != "rejected":
                    rev = meta.get("review_at")
                    if is_iso_date(rev) and str(rev) <= today:
                        overdue.append({"note": note.relative_to(vault_root).as_posix(), "review_at": str(rev)})
    return note_count, overdue


def _check_vault_health(
    *,
    vault_root: Path | None,
    config_path: Path | None,
    machines_path: Path | None,
    loaded_cfg: dict | None,
    yaml_ok: bool,
    md_ok: bool,
) -> dict:
    checks: list[dict] = []
    if vault_root is None or loaded_cfg is None or config_path is None or is_link(vault_root) or not vault_root.is_dir():
        checks.append(_make_check("vault_notes", "ok", "Skipped vault health check (no valid vault configured)"))
        return _finalize_group(
            checks,
            "skipped (unconfigured)",
            note_count=0,
            lint_error_count=0,
            link_error_count=0,
            overdue_review_at_count=0,
            overdue_review_at=[],
        )

    if not (yaml_ok and md_ok):
        note_count, overdue = _stdlib_vault_scan(vault_root)
        checks.append(
            _make_check(
                "vault_lint_and_links",
                "warn",
                f"Scanned {note_count} note(s) via stdlib fallback; full lint/link check unavailable without PyYAML & markdown-it-py",
                fix=_PIP_FIX,
            )
        )
        if overdue:
            checks.append(
                _make_check(
                    "overdue_review_at",
                    "warn",
                    f"{len(overdue)} note(s) have expired review_at dates",
                    fix="brain review",
                )
            )
        return _finalize_group(
            checks,
            f"{note_count} notes (stdlib scan), {len(overdue)} overdue review_at",
            note_count=note_count,
            lint_error_count=0,
            link_error_count=0,
            overdue_review_at_count=len(overdue),
            overdue_review_at=overdue,
        )

    projects_dir = vault_root / "projects"
    if not projects_dir.exists() or not projects_dir.is_dir():
        checks.append(
            _make_check(
                "vault_scaffold",
                "warn",
                f"Vault projects/ directory not scaffolded yet ({projects_dir})",
                fix=f"brain setup scaffold --vault {vault_root} --apply",
            )
        )
        return _finalize_group(
            checks,
            "projects/ not scaffolded",
            note_count=0,
            lint_error_count=0,
            link_error_count=0,
            overdue_review_at_count=0,
            overdue_review_at=[],
        )

    _sync_sibling_alias("lint")
    lint_mod = importlib.import_module("core.scripts.lint")
    _sync_sibling_alias("lint", lint_mod)
    try:
        report = lint_mod.lint_projects(config_path, projects_dir, machines_path=machines_path)
    except (OSError, ValueError) as err:
        checks.append(
            _make_check(
                "vault_lint_and_links",
                "fail",
                f"Vault lint failed: {err}",
                fix="brain lint",
            )
        )
        return _finalize_group(
            checks,
            "vault lint error",
            note_count=0,
            lint_error_count=1,
            link_error_count=0,
            overdue_review_at_count=0,
            overdue_review_at=[],
        )

    note_count = len(iter_markdown_notes(projects_dir))
    wisdom_dir = vault_root / "wisdom"
    if wisdom_dir.exists() and not is_link(wisdom_dir) and wisdom_dir.is_dir():
        note_count += len(iter_markdown_notes(wisdom_dir))

    findings = report.get("findings") or []
    link_errors = [f for f in findings if "line" in f and "target" in f]
    lint_errors = [f for f in findings if not ("line" in f and "target" in f)]
    overdue = report.get("expired_review_at") or []

    if lint_errors:
        checks.append(
            _make_check(
                "vault_lint",
                "fail",
                f"{len(lint_errors)} vault metadata/repo-map lint error(s) (first: {lint_errors[0].get('note')}: {lint_errors[0].get('reason')})",
                fix="brain lint",
            )
        )
    else:
        checks.append(_make_check("vault_lint", "ok", f"0 lint errors across {note_count} note(s)"))

    if link_errors:
        checks.append(
            _make_check(
                "vault_links",
                "fail",
                f"{len(link_errors)} broken link(s) (first: {link_errors[0].get('note')}:{link_errors[0].get('line')} -> {link_errors[0].get('target')})",
                fix="brain links",
            )
        )
    else:
        checks.append(_make_check("vault_links", "ok", "0 broken internal Markdown/wikilink targets"))

    if overdue:
        checks.append(
            _make_check(
                "overdue_review_at",
                "warn",
                f"{len(overdue)} active note(s) past review_at date",
                fix="brain review",
            )
        )
    else:
        checks.append(_make_check("overdue_review_at", "ok", "0 overdue review_at notes"))

    summary = f"{note_count} notes, {len(lint_errors)} lint errors, {len(link_errors)} link errors, {len(overdue)} overdue"
    return _finalize_group(
        checks,
        summary,
        note_count=note_count,
        lint_error_count=len(lint_errors),
        link_error_count=len(link_errors),
        overdue_review_at_count=len(overdue),
        overdue_review_at=overdue,
    )


def _check_mcp_loopback(*, vault_root: Path | None, config_path: Path | None, machines_path: Path | None) -> dict:
    checks: list[dict] = []
    started = time.perf_counter()
    init_req = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": mcp_mod.SUPPORTED_PROTOCOLS[0]}}
    notif_req = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    list_req = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}

    try:
        if vault_root is not None and not is_link(vault_root) and vault_root.is_dir():
            frames = "".join(json.dumps(msg, separators=(",", ":")) + "\n" for msg in (init_req, notif_req, list_req)).encode("utf-8")
            in_stream = io.BytesIO(frames)
            out_stream = io.BytesIO()
            rc = mcp_mod.serve(
                vault_root,
                config_path=config_path,
                machines_path=machines_path,
                in_stream=in_stream,
                out_stream=out_stream,
            )
            if rc != 0:
                raise RuntimeError(f"mcp.serve returned non-zero status {rc}")
            lines = [json.loads(line.decode("utf-8")) for line in out_stream.getvalue().splitlines() if line.strip()]
            if len(lines) != 2:
                raise RuntimeError(f"expected 2 JSON-RPC responses, got {len(lines)}")
            init_resp, list_resp = lines[0], lines[1]
        else:
            dummy_root = PRODUCT
            init_resp = mcp_mod._handle_message(init_req, vault_root=dummy_root, config_path=None, machines_path=None, index=None)
            list_resp = mcp_mod._handle_message(list_req, vault_root=dummy_root, config_path=None, machines_path=None, index=None)

        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        srv_info = ((init_resp or {}).get("result") or {}).get("serverInfo") or {}
        tools = ((list_resp or {}).get("result") or {}).get("tools") or []
        tool_names = [t.get("name") for t in tools if isinstance(t, dict)]
        if srv_info.get("name") != "uzime-brain" or len(tool_names) != 5:
            raise RuntimeError(f"unexpected MCP handshake payload (server={srv_info!r}, tools={tool_names!r})")
        checks.append(
            _make_check(
                "mcp_roundtrip",
                "ok",
                f"MCP initialize + tools/list succeeded ({len(tool_names)} tools in {latency_ms:.2f} ms)",
            )
        )
        return _finalize_group(
            checks,
            f"{len(tool_names)} tools OK ({latency_ms:.2f} ms)",
            latency_ms=latency_ms,
            tool_count=len(tool_names),
            tools=tool_names,
        )
    except Exception as err:  # noqa: BLE001 — surface any MCP failure cleanly as a diagnostic check
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        checks.append(
            _make_check(
                "mcp_roundtrip",
                "fail",
                f"In-process MCP loopback failed: {err}",
                fix="Run 'brain mcp --vault <vault>' and inspect stderr output",
            )
        )
        return _finalize_group(
            checks,
            f"failed ({latency_ms:.2f} ms)",
            latency_ms=latency_ms,
            tool_count=0,
            tools=[],
        )


def run_doctor(
    *,
    vault: Path | str | None = None,
    config: Path | str | None = None,
    machines: Path | str | None = None,
    state: Path | str | None = None,
    cwd: Path | None = None,
    reveal_paths: bool = False,
) -> dict:
    started = time.perf_counter()
    active_cwd = Path(cwd if cwd is not None else Path.cwd())
    env = dict(os.environ)
    home = setup_mod._resolve_home(env)

    runtime_grp, yaml_ok, md_ok = _check_runtime()
    git_cfg_grp, ctx = _check_git_and_config(
        vault_arg=vault,
        config_arg=config,
        machines_arg=machines,
        active_cwd=active_cwd,
    )
    vault_root = ctx.get("vault_root")
    config_path = ctx.get("config_path")
    machines_path = ctx.get("machines_path")
    loaded_cfg = ctx.get("config")

    repos_grp = _check_repositories(loaded_cfg)
    clients_grp = _check_clients_and_drift(vault_root=vault_root, state_arg=state, home=home, env=env)
    vault_grp = _check_vault_health(
        vault_root=vault_root,
        config_path=config_path,
        machines_path=machines_path,
        loaded_cfg=loaded_cfg,
        yaml_ok=yaml_ok,
        md_ok=md_ok,
    )
    mcp_grp = _check_mcp_loopback(vault_root=vault_root, config_path=config_path, machines_path=machines_path)

    groups = {
        "runtime": runtime_grp,
        "git_and_config": git_cfg_grp,
        "repositories": repos_grp,
        "clients_and_drift": clients_grp,
        "vault_health": vault_grp,
        "mcp_loopback": mcp_grp,
    }
    flat_checks = [
        {"group": gname, **chk}
        for gname, grp in groups.items()
        for chk in grp["checks"]
    ]
    group_statuses = [grp["status"] for grp in groups.values()]
    overall = _worst_status(group_statuses)
    elapsed_ms = int(round((time.perf_counter() - started) * 1000.0))

    payload = {
        "version": __version__,
        "status": overall,
        "paths_redacted": not reveal_paths,
        "elapsed_ms": elapsed_ms,
        "summary": {
            "ok": sum(1 for s in group_statuses if s == "ok"),
            "warn": sum(1 for s in group_statuses if s == "warn"),
            "fail": sum(1 for s in group_statuses if s == "fail"),
            "checks_ok": sum(1 for c in flat_checks if c["status"] == "ok"),
            "checks_warn": sum(1 for c in flat_checks if c["status"] == "warn"),
            "checks_fail": sum(1 for c in flat_checks if c["status"] == "fail"),
        },
        "groups": groups,
        "checks": flat_checks,
    }
    if not reveal_paths:
        redactors = _build_redactors(home=home, vault=vault_root)
        payload = _redact_obj(payload, redactors)
    return payload


def format_doctor_text(report: dict) -> str:
    badge = {"ok": "OK", "warn": "WARN", "fail": "FAIL"}
    redact_note = "paths redacted (pass --reveal-paths for full paths)" if report["paths_redacted"] else "full paths shown"
    lines = [
        f"uzime-brain doctor v{report['version']} [{badge.get(report['status'], report['status'].upper())}] "
        f"({report['elapsed_ms']} ms, {redact_note})"
    ]
    for gname, grp in report["groups"].items():
        g_tag = badge.get(grp["status"], grp["status"].upper())
        lines.append(f"\n[{g_tag}] {gname}: {grp['summary']}")
        for chk in grp["checks"]:
            c_tag = badge.get(chk["status"], chk["status"].upper())
            lines.append(f"  - [{c_tag}] {chk['name']}: {chk['detail']}")
            if chk.get("fix") and chk["status"] in ("warn", "fail"):
                lines.append(f"    fix: {chk['fix']}")
    s = report["summary"]
    lines.append(f"\nSummary: {s['ok']} ok, {s['warn']} warn, {s['fail']} fail")
    return "\n".join(lines)


def _validate_nonempty_opt(name: str, val: str | None) -> str | None:
    if val is None:
        return None
    if not str(val).strip():
        raise ValueError(f"{name} must be a non-empty path")
    return str(val)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="brain doctor",
        description="Run fast, privacy-redacted self-service diagnostics across runtime, vault, repos, 5-client drift, and MCP",
    )
    parser.add_argument("--vault", default=None, help="Vault root directory (or UZIME_BRAIN_VAULT)")
    parser.add_argument("--config", default=None, help="Explicit brain.toml or vault.toml path")
    parser.add_argument("--machines", default=None, help="Optional machines.toml path (or UZIME_BRAIN_MACHINES)")
    parser.add_argument("--state", default=None, help="Optional install ledger directory (defaults to <vault>/.local/install)")
    parser.add_argument("--reveal-paths", action="store_true", help="Show full user home and vault paths without redaction")
    fmt = parser.add_mutually_exclusive_group()
    fmt.add_argument("--json", dest="output_json", action="store_true", help="Emit structured JSON report")
    fmt.add_argument("--text", action="store_true", help="Emit human-readable text report (default)")
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        vault = _validate_nonempty_opt("vault path", args.vault)
        cfg = _validate_nonempty_opt("config path", args.config)
        machines = _validate_nonempty_opt("machines_path", args.machines)
        state = _validate_nonempty_opt("state path", args.state)
    except ValueError as err:
        print(f"Error: {err}", file=sys.stderr)
        return 2

    report = run_doctor(
        vault=vault,
        config=cfg,
        machines=machines,
        state=state,
        reveal_paths=bool(args.reveal_paths),
    )
    if args.output_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_doctor_text(report))
    return 1 if report["summary"]["fail"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
