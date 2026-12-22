"""On-demand algorithmic ceiling and vault scale benchmark for uzime-brain.

Profiles:
- quick (< 2.5s): verifies O(Repos) Git subprocess ceiling (<= 8 calls across 25 drifted notes),
  O(1) review-package Git subprocess ceiling (<= 10 calls + SA-1 Tier 0 packing ahead of alphabetical
  aaa_docs/*), and warm VaultSearchIndex 0-reparse invariance.
- full (pre-release / workflow_dispatch): benchmarks a 1,600-note polyrepo + monorepo v2 vault,
  50-call warm MCP latency (p50/p95 + 0 reparse), wiki-graph lint + links, and a 250-file review-package.

Runs strictly inside an isolated $TEMP sandbox outside the product checkout and cleans up automatically.
"""

import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
PRODUCT = HERE.parent
SCRIPTS = PRODUCT / "core/scripts"
for _p in (str(PRODUCT), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.scripts._common import clean_git_env, configure_utf8_stdio  # noqa: E402
from core.scripts import config as config_mod  # noqa: E402
from core.scripts import links as links_mod  # noqa: E402
from core.scripts import lint as lint_mod  # noqa: E402
from core.scripts import mcp as mcp_mod  # noqa: E402
from core.scripts import search as search_mod  # noqa: E402
from core.scripts import sources as sources_mod  # noqa: E402
from core.scripts import workspace as workspace_mod  # noqa: E402


def _make_writable_and_retry(func, path, _exc):
    with contextlib_suppress_oserror():
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    func(path)


@contextmanager
def contextlib_suppress_oserror():
    try:
        yield
    except OSError:
        pass


def _prepare_sandbox_dir(profile: str, dest: Path | None) -> Path:
    if dest is None:
        raw = Path(tempfile.mkdtemp(prefix=f"brain-scale-{profile}-"))
        created_temp = True
    else:
        raw = Path(dest)
        if os.path.lexists(raw):
            raise ValueError("destination already exists; choose a new directory")
        created_temp = False
    resolved = raw.resolve()
    if resolved.is_relative_to(PRODUCT):
        if created_temp and resolved.exists():
            shutil.rmtree(resolved, ignore_errors=True)
        raise ValueError("choose a destination outside the product checkout")
    if not created_temp:
        resolved.mkdir(parents=True, exist_ok=False)
    return resolved


def _git_setup(repo_dir: Path, hooks_dir: Path, *args: str) -> str:
    env = clean_git_env()
    cmd = [
        "git",
        "-c", "user.name=Brain Scale",
        "-c", "user.email=scale@example.invalid",
        "-c", "commit.gpgsign=false",
        "-c", "core.autocrlf=false",
        "-c", f"core.hooksPath={hooks_dir}",
        "-C", str(repo_dir),
        *args,
    ]
    res = subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=True,
    )
    return res.stdout


@contextmanager
def _count_git_subprocesses():
    counter = {"calls": 0}
    orig_run = subprocess.run

    def _wrapped_run(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and cmd:
            first = Path(str(cmd[0])).stem.lower()
            if first == "git":
                counter["calls"] += 1
        return orig_run(cmd, *args, **kwargs)

    subprocess.run = _wrapped_run
    try:
        yield counter
    finally:
        subprocess.run = orig_run


@contextmanager
def _count_doc_builds():
    counter = {"builds": 0}
    orig_build = search_mod._build_doc

    def _wrapped_build(vault_root: Path, note_path: Path):
        counter["builds"] += 1
        return orig_build(vault_root, note_path)

    search_mod._build_doc = _wrapped_build
    try:
        yield counter
    finally:
        search_mod._build_doc = orig_build


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, math.ceil((pct / 100.0) * len(sorted_vals)) - 1))
    return round(sorted_vals[idx], 3)


def _write_utf8(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def _write_v2_config(vault_dir: Path, machines_path: Path, repo_names: list[str]) -> Path:
    brain_lines = [
        "schema_version = 2",
        "",
        "[vault]",
        'name = "Scale Benchmark Vault"',
        'id = "scale-vault"',
        "",
        "[preferences]",
        'reading_language = "en"',
        'reply_language = "en"',
        'time_zone = "UTC"',
        "",
    ]
    machines_lines = [
        "schema_version = 1",
        f"default_vault = {json.dumps(vault_dir.as_posix())}",
        "",
        "[workspace]",
        'project_root = "repos"',
        "",
    ]
    for rid in repo_names:
        brain_lines.extend([f"[repos.{rid}]", f'description = "{rid} benchmark repo"', ""])
        machines_lines.extend([f"[repos.{rid}]", f"path = {json.dumps(rid)}", ""])
    brain_toml = vault_dir / "brain.toml"
    _write_utf8(brain_toml, "\n".join(brain_lines))
    _write_utf8(machines_path, "\n".join(machines_lines))
    return brain_toml


def _fast_import_two_commits(
    repo_dir: Path,
    hooks_dir: Path,
    base_files: dict[str, str],
    branch_name: str,
    branch_updates: dict[str, str],
) -> str:
    """Initialize repo with `main` (:1) and `branch_name` (:2) in 3 Git calls via fast-import."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git_setup(repo_dir, hooks_dir, "init", "--quiet", "-b", "main")
    marks_file = repo_dir.parent / f".marks-{repo_dir.name}"

    chunks: list[bytes] = [
        b"commit refs/heads/main\n",
        b"mark :1\n",
        b"committer Brain Scale <scale@example.invalid> 1733011200 +0000\n",
        b"data 15\nBaseline commit\n",
    ]
    for rel_path, content in base_files.items():
        raw = content.encode("utf-8")
        chunks.append(f"M 100644 inline {rel_path}\ndata {len(raw)}\n".encode("utf-8"))
        chunks.append(raw)
        chunks.append(b"\n")

    chunks.extend([
        f"commit refs/heads/{branch_name}\n".encode("utf-8"),
        b"mark :2\n",
        b"committer Brain Scale <scale@example.invalid> 1733014800 +0000\n",
        b"data 14\nFeature commit\n",
        b"from :1\n",
    ])
    for rel_path, content in branch_updates.items():
        raw = content.encode("utf-8")
        chunks.append(f"M 100644 inline {rel_path}\ndata {len(raw)}\n".encode("utf-8"))
        chunks.append(raw)
        chunks.append(b"\n")
    chunks.append(b"done\n")

    env = clean_git_env()
    subprocess.run(
        [
            "git",
            "-c", "core.autocrlf=false",
            "-c", f"core.hooksPath={hooks_dir}",
            "-C", str(repo_dir),
            "fast-import",
            "--done",
            "--quiet",
            f"--export-marks={marks_file}",
        ],
        input=b"".join(chunks),
        env=env,
        capture_output=True,
        timeout=60,
        check=True,
    )
    _git_setup(repo_dir, hooks_dir, "checkout", "--quiet", branch_name)
    base_sha = ""
    for line in marks_file.read_text(encoding="utf-8").splitlines():
        if line.startswith(":1 "):
            base_sha = line.split()[1].strip()
            break
    marks_file.unlink(missing_ok=True)
    if not base_sha:
        raise RuntimeError("failed to read :1 baseline SHA from git fast-import marks")
    return base_sha


def _build_review_repo(
    repo_dir: Path,
    hooks_dir: Path,
    *,
    code_files: int,
    test_files: int,
    prose_files: int,
    prose_repeat: int,
) -> str:
    base_files: dict[str, str] = {
        "docs/domain.md": (
            "# Domain\n\n## Business rules\n- BR-1 — Auth tokens expire cleanly.\n\n"
            "## Invariants\n- INV-1 — Signatures are verified in constant time.\n\n"
            "## Sensitive areas\n- SA-1 — Token boundary in `zzz_security/auth_guard.py`.\n"
        ),
        "specs/active/0001-auth-guard.md": (
            "# Spec 0001 — Auth Guard Hardening\n\nStatus: In progress\nMode: strict\n"
            "Sensitive area: SA-1\nSelf-check: done\n\n## Scope\nHarden `zzz_security/auth_guard.py`.\n"
        ),
        "zzz_security/auth_guard.py": "def verify_token(tok: str) -> bool:\n    return bool(tok)\n",
        "uv.lock": "version = 1\n",
    }
    for idx in range(code_files):
        base_files[f"src/mod_{idx:03d}.py"] = f"VALUE_{idx} = {idx}\n"
    for idx in range(test_files):
        base_files[f"tests/test_{idx:03d}.py"] = f"def test_{idx}():\n    assert True\n"
    for idx in range(prose_files):
        base_files[f"aaa_docs/guide_{idx:03d}.md"] = f"# Guide {idx}\n\nBaseline prose.\n"

    filler = ("Detailed architecture prose paragraph filling diff budget safely. " * prose_repeat) + "\n"
    branch_updates: dict[str, str] = {
        "zzz_security/auth_guard.py": (
            "import hmac\n\ndef verify_token(tok: str, expected: str) -> bool:\n"
            "    return bool(tok) and hmac.compare_digest(tok, expected)\n"
        ),
        "uv.lock": "version = 2\n" + ("# lock entry\n" * 80),
    }
    for idx in range(code_files):
        branch_updates[f"src/mod_{idx:03d}.py"] = f"VALUE_{idx} = {idx + 1000}\n"
    for idx in range(test_files):
        branch_updates[f"tests/test_{idx:03d}.py"] = f"def test_{idx}():\n    assert {idx + 1} > 0\n"
    for idx in range(prose_files):
        branch_updates[f"aaa_docs/guide_{idx:03d}.md"] = f"# Guide {idx}\n\n{filler}"

    return _fast_import_two_commits(
        repo_dir, hooks_dir, base_files, "feat/0001-auth-guard", branch_updates
    )


def _run_quick_profile(root: Path, enforce_budgets: bool) -> dict:
    t_total = time.perf_counter()
    hooks_dir = root / ".empty-hooks"
    hooks_dir.mkdir()
    vault_dir = root / "vault"
    machines_path = root / "machines.toml"
    repo_dir = root / "repos/core-app"

    base_files: dict[str, str] = {
        "docs/domain.md": (
            "# Domain\n\n## Business rules\n- BR-1 — Auth tokens expire cleanly.\n\n"
            "## Invariants\n- INV-1 — Signatures are verified in constant time.\n\n"
            "## Sensitive areas\n- SA-1 — Token boundary in `zzz_security/auth_guard.py`.\n"
        ),
        "specs/active/0001-auth-guard.md": (
            "# Spec 0001 — Auth Guard Hardening\n\nStatus: In progress\nMode: strict\n"
            "Sensitive area: SA-1\nSelf-check: done\n\n## Scope\nHarden `zzz_security/auth_guard.py`.\n"
        ),
        "zzz_security/auth_guard.py": "def verify_token(tok: str) -> bool:\n    return bool(tok)\n",
    }
    for idx in range(25):
        base_files[f"src/mod_{idx:02d}.py"] = f"def handler_{idx}(x):\n    return x + {idx}\n"
    for idx in range(14):
        base_files[f"aaa_docs/guide_{idx:02d}.md"] = f"# Guide {idx}\n\nBaseline prose.\n"

    filler = ("Detailed architecture prose paragraph filling diff budget safely. " * 35) + "\n"
    branch_updates: dict[str, str] = {
        "zzz_security/auth_guard.py": (
            "import hmac\n\ndef verify_token(tok: str, expected: str) -> bool:\n"
            "    return bool(tok) and hmac.compare_digest(tok, expected)\n"
        ),
    }
    for idx in range(20):
        branch_updates[f"src/mod_{idx:02d}.py"] = f"def handler_{idx}(x):\n    return x + {idx} + 100\n"
    for idx in range(14):
        branch_updates[f"aaa_docs/guide_{idx:02d}.md"] = f"# Guide {idx}\n\n{filler}"

    base_sha = _fast_import_two_commits(
        repo_dir, hooks_dir, base_files, "feat/0001-auth-guard", branch_updates
    )
    for idx in range(20, 25):
        _write_utf8(repo_dir / f"src/mod_{idx:02d}.py", f"def handler_{idx}(x):\n    return x - {idx}  # dirty\n")

    brain_toml = _write_v2_config(vault_dir, machines_path, ["core-app"])
    _write_utf8(
        vault_dir / "projects/core-app/core-app.md",
        "---\ntitle: Core App\ntype: project\nrepo: core-app\nsource_paths: []\nsource_commit: null\nverified_on: null\n---\n\n# Core App\n",
    )
    compiled_notes: list[Path] = []
    for idx in range(25):
        np = vault_dir / f"projects/core-app/compiled/note_{idx:02d}.md"
        _write_utf8(
            np,
            f"---\ntitle: Module {idx:02d} Flow\ntype: compiled\nrepo: core-app\n"
            f"source_paths:\n  - src/mod_{idx:02d}.py\nsource_commit: {base_sha}\n"
            f"verified_on: 2026-12-01\ntags:\n  - core\n---\n\n# Module {idx:02d} Flow\n\n"
            f"Handles `handler_{idx}` routing and `camelToken{idx}` validation.\n",
        )
        compiled_notes.append(np)
    for idx in range(10):
        _write_utf8(
            vault_dir / f"wisdom/patterns/pattern_{idx:02d}.md",
            f"---\ntitle: Resilience Pattern {idx:02d}\ntype: wisdom\ncreated: 2026-12-01\nvalidity: current\n---\n\n"
            f"# Resilience Pattern {idx:02d}\n\nIdempotent retry guard `retryGuard{idx}` ve oturum doğrulaması.\n",
        )

    loaded_cfg = config_mod.load_config(brain_toml, machines_path=machines_path)
    t_src = time.perf_counter()
    with _count_git_subprocesses() as src_git:
        repo_cache: dict = {}
        tl_cache: dict = {}
        src_results = []
        for np in compiled_notes:
            res, _ = sources_mod.check_note(
                loaded_cfg, np.resolve(), repo_cache=repo_cache, toplevel_cache=tl_cache
            )
            if res is not None:
                src_results.append(res)
        sources_mod.finalize_repo_cache(repo_cache, src_results)
    sources_ms = round((time.perf_counter() - t_src) * 1000.0, 2)
    drifted_count = sum(1 for r in src_results if r["state"] == "review_needed")

    t_rev = time.perf_counter()
    with _count_git_subprocesses() as rev_git:
        pkg = workspace_mod.build_review_package(repo_dir, max_bytes=12288)
    review_ms = round((time.perf_counter() - t_rev) * 1000.0, 2)

    tracked_by_path = {item["path"]: item for item in pkg["tracked_files"]}
    tier0_included = bool(tracked_by_path.get("zzz_security/auth_guard.py", {}).get("included"))
    prose_omitted = sum(
        1 for item in pkg["tracked_files"] if item["path"].startswith("aaa_docs/") and not item["included"]
    )

    warm_queries = (
        "handler_03",
        "camelToken12",
        "retryGuard4",
        "oturum doğrulaması",
        "Module 19 Flow",
        "Resilience Pattern",
        "handler_21 NOT Pattern",
        "src/mod_08.py",
        "camel token 12",
        "idempotent retry guard",
    )
    with search_mod.VaultSearchIndex(vault_dir) as idx:
        t_cold = time.perf_counter()
        cold_stats = idx.sync()
        cold_ms = round((time.perf_counter() - t_cold) * 1000.0, 2)

        warm_latencies: list[float] = []
        warm_reparsed = 0
        with _count_doc_builds() as doc_builds:
            for q in warm_queries:
                tq = time.perf_counter()
                search_mod.search_vault(vault_dir, q, check_freshness=False, index=idx)
                warm_latencies.append((time.perf_counter() - tq) * 1000.0)
                warm_reparsed += idx.last_sync_stats["parsed"]
        warm_reparsed += doc_builds["builds"]

    warm_sorted = sorted(warm_latencies)
    total_ms = round((time.perf_counter() - t_total) * 1000.0, 2)

    budget_checks = {
        "drifted_notes_eq_25": drifted_count == 25,
        "sources_git_subprocesses_le_8": src_git["calls"] <= 8,
        "review_git_subprocesses_le_10": rev_git["calls"] <= 10,
        "review_tier0_sa1_included": tier0_included,
        "review_prose_overflowed": prose_omitted >= 1,
        "warm_reparsed_eq_0": warm_reparsed == 0,
    }
    passed = all(budget_checks.values()) if enforce_budgets else True
    return {
        "profile": "quick",
        "enforce_budgets": enforce_budgets,
        "passed": all(budget_checks.values()),
        "exit_ok": passed,
        "total_ms": total_ms,
        "budget_checks": budget_checks,
        "sources_check": {
            "repos": 1,
            "checked_notes": len(src_results),
            "drifted_notes": drifted_count,
            "git_subprocesses": src_git["calls"],
            "ceiling": 8,
            "elapsed_ms": sources_ms,
        },
        "review_package": {
            "changed_files": len(pkg["tracked_files"]),
            "git_subprocesses": rev_git["calls"],
            "ceiling": 10,
            "tier0_sa1_included": tier0_included,
            "alphabetical_prose_omitted": prose_omitted,
            "used_bytes": pkg["budget"]["used_bytes"],
            "max_bytes": pkg["budget"]["max_bytes"],
            "elapsed_ms": review_ms,
        },
        "warm_search": {
            "indexed_notes": cold_stats["added"],
            "cold_sync_ms": cold_ms,
            "warm_queries": len(warm_queries),
            "warm_reparsed": warm_reparsed,
            "p50_ms": _percentile(warm_sorted, 50),
            "p95_ms": _percentile(warm_sorted, 95),
        },
    }


def _run_full_profile(root: Path, enforce_budgets: bool) -> dict:
    t_total = time.perf_counter()
    hooks_dir = root / ".empty-hooks"
    hooks_dir.mkdir()
    vault_dir = root / "vault"
    machines_path = root / "machines.toml"
    repos_root = root / "repos"
    repos_root.mkdir(parents=True)

    repo_names = [f"service-{i}" for i in range(1, 6)] + ["monorepo-core"]
    tpl_repo = root / "_tpl_repo"
    tpl_repo.mkdir()
    _git_setup(tpl_repo, hooks_dir, "init", "--quiet", "-b", "main")
    for mod_i in range(100):
        _write_utf8(tpl_repo / f"pkg/mod_{mod_i:03d}.py", f"def fn_{mod_i}(v):\n    return v + {mod_i}\n")
    _git_setup(tpl_repo, hooks_dir, "add", "--all")
    _git_setup(tpl_repo, hooks_dir, "commit", "--quiet", "-m", "Template baseline")
    base_sha = _git_setup(tpl_repo, hooks_dir, "rev-parse", "HEAD").strip()
    for mod_i in range(0, 40):
        _write_utf8(tpl_repo / f"pkg/mod_{mod_i:03d}.py", f"def fn_{mod_i}(v):\n    return v + {mod_i} + 500\n")
    _git_setup(tpl_repo, hooks_dir, "add", "--all")
    _git_setup(tpl_repo, hooks_dir, "commit", "--quiet", "-m", "Template drift commit")

    for rid in repo_names:
        shutil.copytree(tpl_repo, repos_root / rid)

    brain_toml = _write_v2_config(vault_dir, machines_path, repo_names)
    _write_utf8(
        vault_dir / "Vault Map.md",
        "---\ntitle: Vault Map\ntype: vault-map\n---\n\n# Vault Map\n\n"
        + "\n".join(f"- [[projects/{rid}/{rid}]]" for rid in repo_names)
        + "\n",
    )

    source_notes: list[Path] = []
    # 6 cards + 6 * 100 compiled + 6 * 99 written = 1,200 project notes + 400 wisdom notes = 1,600 notes
    for rid in repo_names:
        compiled_links = [f"- [[projects/{rid}/compiled/comp_{i:03d}]]" for i in range(100)]
        written_links = [f"- [[projects/{rid}/notes/note_{i:03d}]]" for i in range(99)]
        _write_utf8(
            vault_dir / f"projects/{rid}/{rid}.md",
            f"---\ntitle: {rid} Card\ntype: project\nrepo: {rid}\nsource_paths: []\n"
            f"source_commit: null\nverified_on: null\n---\n\n# {rid} Card\n\n"
            + "\n".join(compiled_links + written_links)
            + "\n",
        )
        for i in range(100):
            cp = vault_dir / f"projects/{rid}/compiled/comp_{i:03d}.md"
            _write_utf8(
                cp,
                f"---\ntitle: {rid} Compiled {i:03d}\ntype: compiled\nrepo: {rid}\n"
                f"source_paths:\n  - pkg/mod_{i:03d}.py\nsource_commit: {base_sha}\n"
                f"verified_on: 2026-12-01\ntags:\n  - compiled\n  - {rid}\n---\n\n"
                f"# {rid} Compiled {i:03d}\n\nTracks `fn_{i}` and `serviceHandler{i}` in `{rid}`.\n",
            )
            source_notes.append(cp)
        for i in range(99):
            _write_utf8(
                vault_dir / f"projects/{rid}/notes/note_{i:03d}.md",
                f"---\ntitle: {rid} Design Note {i:03d}\ntype: written\nrepo: {rid}\n"
                f"created: 2026-12-01\nvalidity: current\n---\n\n"
                f"# {rid} Design Note {i:03d}\n\nDesign synthesis for `{rid}` module {i:03d} ve yetkilendirme akışı.\n",
            )

    for i in range(400):
        slot = ("decisions", "patterns", "mistakes")[i % 3]
        validity = "rejected" if (i % 40 == 39) else "current"
        extra = (
            "rejected_reason: Superseded in scale benchmark.\nrejected_at: 2026-12-02\n"
            if validity == "rejected"
            else ""
        )
        _write_utf8(
            vault_dir / f"wisdom/{slot}/wis_{i:03d}.md",
            f"---\ntitle: Wisdom Entry {i:03d}\ntype: wisdom\ncreated: 2026-12-01\n"
            f"validity: {validity}\n{extra}tags:\n  - wisdom\n---\n\n"
            f"# Wisdom Entry {i:03d}\n\nCross-project lesson `wisdomToken{i}` and mutabakat kontrolü. "
            f"Links [[projects/service-1/service-1]].\n",
        )

    loaded_cfg = config_mod.load_config(brain_toml, machines_path=machines_path)
    t_src = time.perf_counter()
    with _count_git_subprocesses() as src_git:
        repo_cache: dict = {}
        tl_cache: dict = {}
        src_results = []
        for np in source_notes:
            res, _ = sources_mod.check_note(
                loaded_cfg, np.resolve(), repo_cache=repo_cache, toplevel_cache=tl_cache
            )
            if res is not None:
                src_results.append(res)
        sources_mod.finalize_repo_cache(repo_cache, src_results)
    sources_ms = round((time.perf_counter() - t_src) * 1000.0, 2)

    t_lint = time.perf_counter()
    lint_report = lint_mod.lint_projects(
        brain_toml,
        vault_dir / "projects",
        machines_path=machines_path,
        wisdom_path=vault_dir / "wisdom",
        graph=True,
    )
    lint_ms = round((time.perf_counter() - t_lint) * 1000.0, 2)

    t_links = time.perf_counter()
    links_report = links_mod.check_links(vault_dir)
    links_ms = round((time.perf_counter() - t_links) * 1000.0, 2)

    with search_mod.VaultSearchIndex(vault_dir) as idx:
        t_cold = time.perf_counter()
        cold_stats = idx.sync()
        cold_ms = round((time.perf_counter() - t_cold) * 1000.0, 2)

        mcp_latencies: list[float] = []
        warm_reparsed = 0
        with _count_doc_builds() as doc_builds:
            for call_i in range(50):
                t_call = time.perf_counter()
                if call_i % 5 == 4:
                    mcp_mod.list_projects(
                        vault_dir, config_path=brain_toml, machines_path=machines_path, check_freshness=False, index=idx
                    )
                elif call_i % 5 == 3:
                    mcp_mod.read_note(vault_dir, f"projects/service-1/compiled/comp_{call_i:03d}.md")
                else:
                    search_mod.search_vault(
                        vault_dir,
                        f"serviceHandler{call_i} OR wisdomToken{call_i * 3}",
                        config_path=brain_toml,
                        machines_path=machines_path,
                        check_freshness=False,
                        index=idx,
                    )
                mcp_latencies.append((time.perf_counter() - t_call) * 1000.0)
                warm_reparsed += idx.last_sync_stats["parsed"]
        warm_reparsed += doc_builds["builds"]

    rev_repo = root / "review-250"
    # 1 SA-1 + 120 code + 60 tests + 68 prose + 1 lockfile = 250 changed tracked files
    _build_review_repo(rev_repo, hooks_dir, code_files=120, test_files=60, prose_files=68, prose_repeat=30)
    t_rev = time.perf_counter()
    with _count_git_subprocesses() as rev_git:
        pkg = workspace_mod.build_review_package(rev_repo, max_bytes=65536)
    review_ms = round((time.perf_counter() - t_rev) * 1000.0, 2)

    tracked_by_path = {item["path"]: item for item in pkg["tracked_files"]}
    tier0_included = bool(tracked_by_path.get("zzz_security/auth_guard.py", {}).get("included"))
    prose_omitted = sum(
        1 for item in pkg["tracked_files"] if item["path"].startswith("aaa_docs/") and not item["included"]
    )

    mcp_sorted = sorted(mcp_latencies)
    total_ms = round((time.perf_counter() - t_total) * 1000.0, 2)
    git_ceiling = 8 * len(repo_names)

    budget_checks = {
        "vault_notes_ge_1600": cold_stats["added"] >= 1600,
        "sources_git_subprocesses_le_8_per_repo": src_git["calls"] <= git_ceiling,
        "lint_zero_errors": len(lint_report["findings"]) == 0,
        "links_zero_errors": len(links_report["findings"]) == 0,
        "warm_mcp_reparsed_eq_0": warm_reparsed == 0,
        "warm_mcp_p95_le_250ms": _percentile(mcp_sorted, 95) <= 250.0,
        "review_250_git_subprocesses_le_10": rev_git["calls"] <= 10,
        "review_250_tier0_sa1_included": tier0_included,
    }
    passed = all(budget_checks.values()) if enforce_budgets else True
    return {
        "profile": "full",
        "enforce_budgets": enforce_budgets,
        "passed": all(budget_checks.values()),
        "exit_ok": passed,
        "total_ms": total_ms,
        "budget_checks": budget_checks,
        "sources_check": {
            "repos": len(repo_names),
            "checked_notes": len(src_results),
            "drifted_notes": sum(1 for r in src_results if r["state"] == "review_needed"),
            "git_subprocesses": src_git["calls"],
            "ceiling": git_ceiling,
            "elapsed_ms": sources_ms,
        },
        "vault_audit": {
            "lint_graph_ms": lint_ms,
            "lint_findings": len(lint_report["findings"]),
            "links_checked": links_report["checked_notes"],
            "links_ms": links_ms,
            "links_findings": len(links_report["findings"]),
        },
        "warm_mcp": {
            "indexed_notes": cold_stats["added"],
            "cold_sync_ms": cold_ms,
            "warm_calls": len(mcp_latencies),
            "warm_reparsed": warm_reparsed,
            "p50_ms": _percentile(mcp_sorted, 50),
            "p95_ms": _percentile(mcp_sorted, 95),
        },
        "review_package": {
            "changed_files": len(pkg["tracked_files"]),
            "git_subprocesses": rev_git["calls"],
            "ceiling": 10,
            "tier0_sa1_included": tier0_included,
            "alphabetical_prose_omitted": prose_omitted,
            "used_bytes": pkg["budget"]["used_bytes"],
            "max_bytes": pkg["budget"]["max_bytes"],
            "elapsed_ms": review_ms,
        },
    }


def run_scale_benchmark(*, profile: str = "quick", enforce_budgets: bool = False, dest: Path | None = None) -> dict:
    if profile not in ("quick", "full"):
        raise ValueError(f"unsupported profile: {profile!r}")
    sandbox_root = _prepare_sandbox_dir(profile, dest)
    try:
        if profile == "quick":
            return _run_quick_profile(sandbox_root, enforce_budgets)
        return _run_full_profile(sandbox_root, enforce_budgets)
    finally:
        if sandbox_root.exists():
            shutil.rmtree(sandbox_root, onexc=_make_writable_and_retry)


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Run isolated algorithmic ceiling and vault scale benchmarks (quick or full)"
    )
    parser.add_argument("--profile", choices=("quick", "full"), default="quick", help="Benchmark profile")
    parser.add_argument("--enforce-budgets", action="store_true", help="Exit 1 if any ceiling or latency budget fails")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report")
    args = parser.parse_args(argv)
    try:
        report = run_scale_benchmark(profile=args.profile, enforce_budgets=args.enforce_budgets)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        print(f"Scale benchmark failed: {error}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    else:
        status = "PASS" if report["passed"] else "FAIL"
        src = report["sources_check"]
        rev = report["review_package"]
        warm = report.get("warm_search") or report.get("warm_mcp")
        warm_calls = warm.get("warm_queries", warm.get("warm_calls"))
        print(
            f"Scale benchmark [{args.profile}] [{status}] total={report['total_ms']:.1f}ms | "
            f"sources: {src['git_subprocesses']}/{src['ceiling']} git calls ({src['checked_notes']} notes, {src['elapsed_ms']:.1f}ms) | "
            f"review-package: {rev['git_subprocesses']}/{rev['ceiling']} git calls ({rev['changed_files']} files, SA-1={rev['tier0_sa1_included']}, {rev['elapsed_ms']:.1f}ms) | "
            f"warm index: {warm_calls} calls p50={warm['p50_ms']:.2f}ms p95={warm['p95_ms']:.2f}ms reparsed={warm['warm_reparsed']}"
        )
    return 0 if report["exit_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
