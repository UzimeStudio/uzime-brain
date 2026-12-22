import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core" / "scripts"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

import _common  # noqa: E402
import cli as cli_mod  # noqa: E402
import config as config_mod  # noqa: E402
import install as install_mod  # noqa: E402
import pick as pick_mod  # noqa: E402
import savepoint as savepoint_mod  # noqa: E402
from _platform import can_create_symlinks  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    res = _common.run_git(
        repo,
        "-c",
        "user.name=Test User",
        "-c",
        "user.email=test@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "-c",
        "core.autocrlf=false",
        *args,
        strip_all_git=True,
        check=True,
    )
    return res.stdout.strip()


def _init_repo(repo: Path, files: dict[str, str]) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "--quiet", "-b", "main")
    for rel, content in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "--quiet", "-m", "initial")
    return _git(repo, "rev-parse", "HEAD")


def _run_cli_inproc(*args: str, cwd: Path | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    old_cwd = Path.cwd()
    env_ctx = mock.patch.dict(os.environ, env, clear=True) if env is not None else contextlib.nullcontext()
    try:
        if cwd is not None:
            os.chdir(cwd)
        with env_ctx, contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            try:
                rc = cli_mod.main(list(args))
            except SystemExit as exc:
                rc = 0 if exc.code is None else (exc.code if isinstance(exc.code, int) else 1)
    finally:
        if cwd is not None:
            os.chdir(old_cwd)
    return subprocess.CompletedProcess(list(args), rc, stdout=out_buf.getvalue(), stderr=err_buf.getvalue())


class WorktreeAndConcurrencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tpl_tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tpl_tmp.cleanup)
        tpl_root = Path(cls._tpl_tmp.name).resolve()

        # Shared primary repo + 2 linked git worktrees (reused directly without extra copytree)
        cls._shared_repos_root = tpl_root / "shared-repos"
        cls._shared_alpha = cls._shared_repos_root / "alpha"
        cls._tpl_head = _init_repo(
            cls._shared_alpha,
            {
                "src/api.py": "VERSION = 1\n",
                "README.md": "# Service\n",
            },
        )
        cls._tpl_repo = cls._shared_alpha
        cls._shared_wt_a = cls._shared_repos_root / "alpha-wt-a"
        cls._shared_wt_b = tpl_root / "ext-worktrees" / "alpha-wt-b"
        cls._shared_wt_b.parent.mkdir(parents=True, exist_ok=True)
        _git(cls._shared_alpha, "worktree", "add", "--quiet", "-b", "feat/wt-a", str(cls._shared_wt_a), "HEAD")
        _git(cls._shared_alpha, "worktree", "add", "--quiet", "-b", "feat/wt-b", str(cls._shared_wt_b), "HEAD")
        cls._shared_head_b = cls._tpl_head
        (cls._shared_wt_a / "src" / "api.py").write_text("VERSION = 2\n", encoding="utf-8", newline="\n")

        # Lightweight 0-commit template for read-only service-1..4 repos
        bare_wt = tpl_root / "min-repo"
        bare_wt.mkdir(parents=True)
        _git(bare_wt, "init", "--quiet", "-b", "main")
        cls._min_repo = bare_wt
        cls._service_repos = {}
        for idx in range(1, 5):
            rid = f"service-{idx}"
            rpath = tpl_root / "services" / rid
            shutil.copytree(bare_wt, rpath)
            cls._service_repos[rid] = rpath

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()

    def _clone_min(self, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self._min_repo, dest)

    def _isolated_env(self, home_dir: Path, **extra: str) -> dict[str, str]:
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("UZIME_BRAIN_") and not k.startswith("GIT_")
        }
        home_dir.mkdir(parents=True, exist_ok=True)
        env["HOME"] = str(home_dir)
        env["USERPROFILE"] = str(home_dir)
        env.update(extra)
        return env

    # --- (A) Cross-OS file_lock & Win32 atomic_write Resilience ---

    def test_a1_file_lock_cross_process_contention_timeout_and_persistence(self):
        lock_path = self.base / "locks" / "shared.lock"
        probe_code = (
            "import sys\n"
            f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
            "import _common\n"
            "try:\n"
            "    with _common.file_lock(sys.argv[1], timeout=float(sys.argv[2])):\n"
            "        print('ACQUIRED')\n"
            "except _common.Refusal as err:\n"
            "    print(f'REFUSED:{err}', file=sys.stderr)\n"
            "    sys.exit(3)\n"
        )
        with _common.file_lock(lock_path, timeout=2.0):
            self.assertTrue(lock_path.is_file())
            contended = subprocess.run(
                [sys.executable, "-B", "-c", probe_code, str(lock_path), "0.15"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(contended.returncode, 3, contended.stdout + contended.stderr)
            self.assertIn("timed out waiting for lock", contended.stderr)

        # Lock file MUST remain on disk after release, and a subsequent locker acquires immediately.
        self.assertTrue(lock_path.is_file())
        reacquired = []

        def _reacquire():
            with _common.file_lock(lock_path, timeout=1.0):
                reacquired.append(True)

        t = threading.Thread(target=_reacquire)
        t.start()
        t.join(timeout=2.0)
        self.assertEqual(reacquired, [True])

    def test_a2_file_lock_rejects_symlink_or_junction(self):
        real_file = self.base / "real.lock"
        real_file.write_bytes(b"")
        fake_link = self.base / "mocked-link.lock"
        fake_link.write_bytes(b"")
        real_is_link = _common.is_link
        with mock.patch.object(_common, "is_link", side_effect=lambda p: Path(p) == fake_link or real_is_link(p)):
            with self.assertRaises(_common.Refusal):
                with _common.file_lock(fake_link, timeout=0.2):
                    pass

        if can_create_symlinks():
            sym_lock = self.base / "sym.lock"
            sym_lock.symlink_to(real_file)
            with self.assertRaises(_common.Refusal):
                with _common.file_lock(sym_lock, timeout=0.2):
                    pass

        if os.name == "nt":
            import _winapi

            real_dir = self.base / "real-lock-dir"
            real_dir.mkdir()
            junc_dir = self.base / "junc-lock-dir"
            _winapi.CreateJunction(str(real_dir), str(junc_dir))
            self.addCleanup(lambda: os.rmdir(junc_dir) if os.path.lexists(junc_dir) else None)
            with self.assertRaises(_common.Refusal):
                with _common.file_lock(junc_dir / "nested.lock", timeout=0.2):
                    pass

    def test_a3_atomic_write_retries_transient_win32_sharing_violation(self):
        target = self.base / "target.toml"
        target.write_bytes(b"old\n")
        real_replace = Path.replace
        attempts = []

        def flaky_replace(self_path, dst):
            attempts.append(len(attempts) + 1)
            if len(attempts) <= 4:
                err = PermissionError("sharing violation")
                err.winerror = 32 if len(attempts) % 2 else 5
                raise err
            return real_replace(self_path, dst)

        with mock.patch.object(Path, "replace", autospec=True, side_effect=flaky_replace):
            _common.atomic_write(target, b"new\n")
        self.assertEqual(len(attempts), 5)
        self.assertEqual(target.read_bytes(), b"new\n")

        # Exhausting all 6 attempts re-raises PermissionError and cleans up temp file
        fail_attempts = []

        def always_locked(self_path, dst):
            fail_attempts.append(1)
            err = PermissionError("locked")
            err.winerror = 32
            raise err

        with mock.patch.object(Path, "replace", autospec=True, side_effect=always_locked):
            with self.assertRaises(PermissionError):
                _common.atomic_write(target, b"never\n")
        self.assertEqual(len(fail_attempts), 6)
        self.assertEqual(target.read_bytes(), b"new\n")
        self.assertEqual(list(self.base.glob(".uzime-write-*")), [])

        # Non-Windows / non-sharing PermissionError (winerror=None) raises immediately without retrying
        immediate_attempts = []

        def non_sharing_error(self_path, dst):
            immediate_attempts.append(1)
            raise PermissionError("POSIX EACCES")

        with mock.patch.object(Path, "replace", autospec=True, side_effect=non_sharing_error):
            with self.assertRaises(PermissionError):
                _common.atomic_write(target, b"immediate\n")
        self.assertEqual(len(immediate_attempts), 1)

    # --- (B) Concurrent Multi-Agent Write Safety ---

    def test_b1_concurrent_pick_map_preserves_all_four_mappings_without_split_brain(self):
        vault = self.base / "v2-vault"
        vault.mkdir()
        brain_toml = vault / "brain.toml"
        brain_toml.write_text(
            'schema_version = 2\n\n[vault]\nname = "Concurrent Vault"\nid = "conc-vault"\n\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n',
            encoding="utf-8",
            newline="\n",
        )
        machines_toml = self.base / "cfg" / "machines.toml"
        machines_toml.parent.mkdir(parents=True)
        repos = dict(self._service_repos)

        barrier = threading.Barrier(4)
        env = self._isolated_env(self.base / "home-b1")

        def _worker(item):
            rid, rpath = item
            barrier.wait(timeout=5.0)
            return subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(SCRIPTS / "pick.py"),
                    "map",
                    str(brain_toml),
                    "--machines",
                    str(machines_toml),
                    "--id",
                    rid,
                    "--path",
                    str(rpath),
                    "--apply",
                ],
                cwd=str(self.base),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(_worker, sorted(repos.items())))

        for proc in outcomes:
            self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")

        loaded = config_mod.load_config(brain_toml, machines_path=machines_toml)
        self.assertEqual(sorted(loaded["declared_repos"]), ["service-1", "service-2", "service-3", "service-4"])
        self.assertEqual(loaded["repos"], repos)
        self.assertEqual(loaded["unmapped_repos"], [])

        # Shared existing machines.toml is NEVER unlinked on rollback failure
        extra_repo = self._tpl_repo
        before_machines = machines_toml.read_bytes()
        before_brain = brain_toml.read_bytes()
        real_load = pick_mod.load_config
        calls = []

        def fail_on_reload(path, *, machines_path=None):
            calls.append(1)
            if len(calls) >= 3:
                raise ValueError("simulated post-write reload error")
            return real_load(path, machines_path=machines_path)

        with mock.patch.object(pick_mod, "load_config", side_effect=fail_on_reload), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = pick_mod.main(
                ["map", str(brain_toml), "--machines", str(machines_toml), "--id", "service-5", "--path", str(extra_repo), "--apply"]
            )
        self.assertEqual(rc, 2)
        self.assertTrue(machines_toml.is_file())
        self.assertEqual(machines_toml.read_bytes(), before_machines)
        self.assertEqual(brain_toml.read_bytes(), before_brain)

    def test_b2_concurrent_install_apply_records_all_four_runs_in_shared_ledger(self):
        state_dir = self.base / "install-state"
        targets_dir = self.base / "targets"
        targets_dir.mkdir()
        src_file = self.base / "rule.md"
        src_file.write_text("Prefer small changes.\n", encoding="utf-8", newline="\n")

        specs = []
        for idx in range(1, 5):
            target = targets_dir / f"client-{idx}.md"
            spec = self.base / f"spec-{idx}.toml"
            spec.write_text(
                "schema_version = 2\n\n"
                "[[item]]\n"
                f'id = "rule-{idx}"\n'
                'kind = "block"\n'
                f"target = {json.dumps(str(target))}\n"
                f"source = {json.dumps(str(src_file))}\n",
                encoding="utf-8",
                newline="\n",
            )
            plan = install_mod.build_plan(install_mod.load_spec(spec))
            specs.append((spec, target, plan["plan_hash"]))

        barrier = threading.Barrier(4)

        def _apply_one(entry):
            spec, _, plan_hash = entry
            barrier.wait(timeout=5.0)
            return subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(SCRIPTS / "install.py"),
                    "apply",
                    str(spec),
                    "--state",
                    str(state_dir),
                    "--plan-hash",
                    plan_hash,
                ],
                cwd=str(self.base),
                capture_output=True,
                text=True,
                encoding="utf-8",
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_apply_one, specs))

        for proc in results:
            self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")

        for _, target, _ in specs:
            self.assertTrue(target.is_file())

        ledger = install_mod.load_ledger(state_dir)
        self.assertEqual(len(ledger["runs"]), 4)
        run_ids = [r["id"] for r in ledger["runs"]]
        self.assertEqual(len(set(run_ids)), 4, f"duplicate run_ids: {run_ids}")
        recorded_targets = {Path(item["target"]) for r in ledger["runs"] for item in r["items"]}
        self.assertEqual(recorded_targets, {t for _, t, _ in specs})

        # Rollback works cleanly under ledger.lock
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rb_rc = install_mod.main(["rollback", "--state", str(state_dir)])
        self.assertEqual(rb_rc, 0)
        self.assertEqual(sum(1 for r in install_mod.load_ledger(state_dir)["runs"] if r["rolled_back"]), 1)

    def test_b3_savepoint_draft_path_and_concurrent_exclusive_write_never_collide(self):
        repo = self.base / "sp-repo"
        self._clone_min(repo)
        head = self._tpl_head
        savepoint_mod.init_local(repo, apply=True)

        p1 = savepoint_mod.draft_path(repo, "Auth Handoff", today="2026-12-22")
        self.assertEqual(p1.name, "2026-12-22-auth-handoff.md")
        p1.write_text("---\ntype: savepoint\n---\n\nFirst.\n", encoding="utf-8", newline="\n")

        p2 = savepoint_mod.draft_path(repo, "Auth Handoff", today="2026-12-22")
        self.assertEqual(p2.name, "2026-12-22-auth-handoff-2.md")
        p2.write_text("---\ntype: savepoint\n---\n\nSecond.\n", encoding="utf-8", newline="\n")

        p3 = savepoint_mod.draft_path(repo, "Auth Handoff", today="2026-12-22")
        self.assertEqual(p3.name, "2026-12-22-auth-handoff-3.md")

        # 8 concurrent writers with identical slug & date never clobber one another
        barrier = threading.Barrier(8)

        def _write_worker(idx: int) -> Path:
            content = (
                "---\n"
                "type: savepoint\n"
                f'title: "Worker {idx}"\n'
                "branch: main\n"
                f"head: {head}\n"
                "mode: pause\n"
                "---\n\n"
                f"Payload from worker {idx}.\n"
            )
            barrier.wait(timeout=5.0)
            return savepoint_mod.write_savepoint(repo, "swarm-checkpoint", content, today="2026-12-22")

        with ThreadPoolExecutor(max_workers=8) as pool:
            written_paths = list(pool.map(_write_worker, range(1, 9)))

        self.assertEqual(len(set(written_paths)), 8)
        expected_names = {"2026-12-22-swarm-checkpoint.md"} | {
            f"2026-12-22-swarm-checkpoint-{i}.md" for i in range(2, 9)
        }
        self.assertEqual({p.name for p in written_paths}, expected_names)
        payloads = {p.read_text(encoding="utf-8") for p in written_paths}
        self.assertEqual(len(payloads), 8)

    # --- (C) Zero-Flag Linked git worktree Parity & Symlink Containment ---

    def test_c1_symlink_and_junction_worktree_containment(self):
        wt_real = self._shared_wt_a
        vault = self.base / "vault"
        vault.mkdir()
        cfg_file = vault / "vault.toml"
        cfg_file.write_text(
            "schema_version = 1\n\n"
            "[workspace]\n"
            f"project_root = {json.dumps(self._shared_repos_root.as_posix())}\n\n"
            "[preferences]\n"
            'reading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n\n'
            "[repos.alpha]\n"
            'path = "alpha"\n',
            encoding="utf-8",
            newline="\n",
        )
        loaded_cfg = config_mod.load_config(cfg_file)

        link_paths = []
        (self.base / "worktrees").mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            import _winapi

            junc_wt = self.base / "worktrees" / "wt-junction"
            _winapi.CreateJunction(str(wt_real), str(junc_wt))
            self.addCleanup(lambda: os.rmdir(junc_wt) if os.path.lexists(junc_wt) else None)
            link_paths.append(junc_wt)
        if can_create_symlinks():
            sym_wt = self.base / "worktrees" / "wt-symlink"
            sym_wt.symlink_to(wt_real, target_is_directory=True)
            link_paths.append(sym_wt)

        for wt_link in link_paths:
            with self.subTest(wt_link=wt_link.name):
                self.assertIsNone(config_mod.git_common_root(wt_link))
                self.assertIsNone(config_mod.git_common_root(wt_link / "src"))
                self.assertEqual(config_mod.match_repo_for_cwd(loaded_cfg, wt_link), (None, None))
                ctx = config_mod.resolve_runtime_context(vault=vault, cwd=wt_link / "src", machines=False)
                self.assertIsNone(ctx["matched_repo_id"])
                self.assertIsNone(ctx["active_worktree_path"])
                self.assertFalse(ctx["is_worktree"])
                with self.assertRaises(ValueError):
                    savepoint_mod.get_savepoint_status(wt_link, config_path=cfg_file)
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    rc = pick_mod.main(["resolve", str(cfg_file), "--cwd", str(wt_link)])
                self.assertEqual(rc, 2)

        # Also test mocked symlinked .git inside worktree (runs on all platforms without OS link privileges)
        real_is_link = _common.is_link
        dot_git = wt_real / ".git"
        with mock.patch.object(_common, "is_link", side_effect=lambda p: Path(p) == dot_git or real_is_link(p)), \
                mock.patch.object(config_mod, "is_link", side_effect=lambda p: Path(p) == dot_git or real_is_link(p)), \
                mock.patch.object(savepoint_mod, "is_link", side_effect=lambda p: Path(p) == dot_git or real_is_link(p)):
            self.assertIsNone(config_mod.git_common_root(wt_real))
            with self.assertRaises(ValueError):
                savepoint_mod.get_savepoint_status(wt_real, config_path=cfg_file)

    def test_c2_home_vault_folder_does_not_hijack_unrelated_projects_ahead_of_machines_toml(self):
        fake_home = self.base / "fake-home"
        home_vault = fake_home / "vault"
        home_vault.mkdir(parents=True)
        (home_vault / "brain.toml").write_text(
            'schema_version = 2\n[vault]\nname = "Stray Home Vault"\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n',
            encoding="utf-8",
            newline="\n",
        )
        real_vault = self.base / "work-vault"
        real_vault.mkdir(parents=True)
        (real_vault / "brain.toml").write_text(
            'schema_version = 2\n[vault]\nname = "Work Vault"\nid = "work"\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n'
            '[repos.app]\ndescription = "Work App"\n',
            encoding="utf-8",
            newline="\n",
        )
        work_repo = fake_home / "code" / "work-app"
        self._clone_min(work_repo)

        machines = fake_home / ".config" / "uzime-brain" / "machines.toml"
        machines.parent.mkdir(parents=True)
        machines.write_text(
            f"schema_version = 1\ndefault_vault = {json.dumps(real_vault.as_posix())}\n\n"
            f"[vaults.work]\npath = {json.dumps(real_vault.as_posix())}\n\n"
            f"[repos.app]\npath = {json.dumps(work_repo.as_posix())}\n",
            encoding="utf-8",
            newline="\n",
        )

        env = self._isolated_env(fake_home)
        with mock.patch.dict(os.environ, env, clear=True):
            ctx = config_mod.resolve_runtime_context(cwd=work_repo)
            self.assertEqual(ctx["vault_root"], real_vault)
            self.assertEqual(ctx["matched_repo_id"], "app")

            # Direct cwd == fake_home or cwd inside fake_home/vault still discovers ~/vault/brain.toml
            ctx_home = config_mod.resolve_runtime_context(cwd=fake_home)
            self.assertEqual(ctx_home["vault_root"], home_vault)
            ctx_inside_hv = config_mod.resolve_runtime_context(cwd=home_vault)
            self.assertEqual(ctx_inside_hv["vault_root"], home_vault)

    def test_c3_worktree_runtime_context_cli_overlay_savepoint_branch_isolation_and_pick_parity(self):
        repos_root = self._shared_repos_root
        alpha = self._shared_alpha
        base_head = self._tpl_head
        wt_a = self._shared_wt_a
        wt_b = self._shared_wt_b
        head_b = self._shared_head_b

        vault = self.base / "v2-vault"
        proj_dir = vault / "projects" / "alpha"
        (proj_dir / "compiled").mkdir(parents=True)
        (proj_dir / "savepoints").mkdir(parents=True)
        brain_toml = vault / "brain.toml"
        brain_toml.write_text(
            'schema_version = 2\n\n[vault]\nname = "WT Vault"\nid = "wt-vault"\n\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n\n'
            '[repos.alpha]\ndescription = "Alpha Service"\n',
            encoding="utf-8",
            newline="\n",
        )
        (proj_dir / "alpha.md").write_text(
            "---\ntitle: Alpha\ntype: project\nrepo: alpha\nsource_paths: []\n---\n\n# Alpha\n",
            encoding="utf-8",
            newline="\n",
        )
        (proj_dir / "compiled" / "api.md").write_text(
            "---\n"
            "title: API Version Contract\n"
            "type: compiled\n"
            "repo: alpha\n"
            "source_paths:\n  - src/api.py\n"
            f"source_commit: {base_head}\n"
            "verified_on: 2026-12-20\n"
            "---\n\n"
            "API version endpoint contract.\n",
            encoding="utf-8",
            newline="\n",
        )

        # Write two savepoints: older one for wt_a (feat/wt-a), newer one for sibling wt_b (feat/wt-b)
        sp_dir = proj_dir / "savepoints"
        (sp_dir / "2026-12-22-wt-a.md").write_text(
            "---\n"
            "type: savepoint\n"
            'title: "WT-A checkpoint"\n'
            "repo: alpha\n"
            "branch: feat/wt-a\n"
            f"head: {base_head}\n"
            f"folder: {json.dumps(str(wt_a))}\n"
            "mode: next\n"
            "created: 2026-12-22T10:00:00Z\n"
            'next_goal: "Finish API v2"\n'
            "---\n\nWT-A body.\n",
            encoding="utf-8",
            newline="\n",
        )
        (sp_dir / "2026-12-22-wt-b.md").write_text(
            "---\n"
            "type: savepoint\n"
            'title: "WT-B checkpoint"\n'
            "repo: alpha\n"
            "branch: feat/wt-b\n"
            f"head: {head_b}\n"
            f"folder: {json.dumps(str(wt_b))}\n"
            "mode: pause\n"
            "created: 2026-12-22T11:00:00Z\n"
            "---\n\nWT-B body.\n",
            encoding="utf-8",
            newline="\n",
        )

        fake_home = self.base / "home-c3"
        machines = fake_home / ".config" / "uzime-brain" / "machines.toml"
        machines.parent.mkdir(parents=True)
        machines.write_text(
            f"schema_version = 1\ndefault_vault = {json.dumps(vault.as_posix())}\n\n"
            f"[workspace]\nproject_root = {json.dumps(repos_root.as_posix())}\n\n"
            f"[vaults.wt-vault]\npath = {json.dumps(vault.as_posix())}\n\n"
            '[repos.alpha]\npath = "alpha"\n',
            encoding="utf-8",
            newline="\n",
        )
        env = self._isolated_env(fake_home)

        # 1) resolve_runtime_context & effective_repo_config
        with mock.patch.dict(os.environ, env, clear=True):
            ctx_wt = config_mod.resolve_runtime_context(cwd=wt_a / "src")
            self.assertEqual(ctx_wt["matched_repo_id"], "alpha")
            self.assertEqual(ctx_wt["matched_repo_path"], alpha)
            self.assertEqual(ctx_wt["active_worktree_path"], wt_a)
            self.assertTrue(ctx_wt["is_worktree"])
            eff_cfg = config_mod.effective_repo_config(ctx_wt["config"], ctx_wt)
            self.assertEqual(eff_cfg["repos"]["alpha"], wt_a)
            self.assertEqual(ctx_wt["config"]["repos"]["alpha"], alpha)

            ctx_primary = config_mod.resolve_runtime_context(cwd=alpha)
            self.assertEqual(ctx_primary["matched_repo_path"], alpha)
            self.assertIsNone(ctx_primary["active_worktree_path"])
            self.assertFalse(ctx_primary["is_worktree"])

        # 2) savepoint.py: concurrent read-only status across wt_a + primary verifies staleness overlay & branch isolation
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_wt = pool.submit(savepoint_mod.get_savepoint_status, wt_a, config_path=brain_toml, machines_path=machines, brief=True)
            fut_pri = pool.submit(savepoint_mod.get_savepoint_status, alpha, config_path=brain_toml, machines_path=machines, brief=True)
            sp_wt_a, sp_primary = fut_wt.result(), fut_pri.result()
        self.assertEqual(sp_wt_a["latest_savepoint"]["filename"], "2026-12-22-wt-a.md")
        self.assertEqual(sp_wt_a["latest_other_branch_savepoint"]["filename"], "2026-12-22-wt-b.md")
        self.assertFalse(sp_wt_a["branch_mismatch"])
        self.assertFalse(sp_wt_a["folder_mismatch"])
        self.assertFalse(sp_wt_a["head_mismatch"])
        self.assertEqual(sp_wt_a["mismatches"], [])
        self.assertEqual(sp_wt_a["stale_notes"]["review_needed"], 1)
        self.assertEqual(sp_primary["stale_notes"]["count"], 0)

        # 3) Zero-flag & explicit cli.py inside wt_a: search, check, status --check-freshness, brief + --machines setup scaffold
        s_res = _run_cli_inproc("--vault", str(vault), "--machines", str(machines), "search", "version", cwd=wt_a, env=env)
        self.assertEqual(s_res.returncode, 0, s_res.stderr)
        self.assertEqual(json.loads(s_res.stdout)["results"][0]["freshness"]["state"], "review_needed")

        c_res = _run_cli_inproc("check", cwd=wt_a, env=env)
        self.assertEqual(c_res.returncode, 1, c_res.stderr)
        self.assertEqual(json.loads(c_res.stdout)["summary"]["review_needed"], 1)

        st_res = _run_cli_inproc("--vault", str(vault), "--machines", str(machines), "status", "--check-freshness", cwd=wt_a, env=env)
        self.assertEqual(st_res.returncode, 0, st_res.stderr)
        st_data = json.loads(st_res.stdout)
        self.assertEqual(st_data["projects"][0]["review_needed"], 1)
        self.assertEqual(st_data["savepoint"]["git"]["branch"], "feat/wt-a")
        self.assertEqual(Path(st_data["savepoint"]["git"]["repo_root"]), wt_a)

        br_res = _run_cli_inproc("brief", "version", cwd=wt_a, env=env)
        self.assertEqual(br_res.returncode, 0, br_res.stderr)
        br_data = json.loads(br_res.stdout)
        self.assertEqual(br_data["stale_warnings"][0]["state"], "review_needed")
        self.assertEqual(br_data["savepoint"]["git"]["branch"], "feat/wt-a")
        self.assertEqual(br_data["savepoint"]["latest_savepoint"]["filename"], "2026-12-22-wt-a.md")
        self.assertEqual(br_data["savepoint"]["mismatches"], [])

        sc_res = _run_cli_inproc("--machines", str(machines), "setup", "scaffold", cwd=self.base, env=self._isolated_env(self.base / "empty-home"))
        self.assertEqual(sc_res.returncode, 0, sc_res.stderr)
        self.assertEqual(Path(json.loads(sc_res.stdout)["vault"]), vault)

        # 4) pick.py: list worktree_of, map refusal on linked worktree, resolve --cwd worktree_path + is_worktree
        list_out = io.StringIO()
        with contextlib.redirect_stdout(list_out):
            self.assertEqual(pick_mod.main(["list", str(brain_toml), "--machines", str(machines)]), 0)
        by_folder = {c["folder"]: c for c in json.loads(list_out.getvalue())["candidates"]}
        self.assertEqual(by_folder["alpha-wt-a"]["already_mapped_as"], "alpha")
        self.assertEqual(by_folder["alpha-wt-a"]["worktree_of"], "alpha")

        map_err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(map_err):
            map_rc = pick_mod.main(["map", str(brain_toml), "--machines", str(machines), "--id", "alpha-wt", "--path", str(wt_a)])
        self.assertEqual(map_rc, 2)
        self.assertIn("alpha", map_err.getvalue())
        self.assertIn("worktree", map_err.getvalue().lower())

        res_out = io.StringIO()
        with contextlib.redirect_stdout(res_out):
            self.assertEqual(pick_mod.main(["resolve", str(brain_toml), "--machines", str(machines), "--cwd", str(wt_a / "src")]), 0)
        res_payload = json.loads(res_out.getvalue())
        self.assertEqual(res_payload["id"], "alpha")
        self.assertEqual(Path(res_payload["path"]), alpha)
        self.assertEqual(Path(res_payload["worktree_path"]), wt_a)
        self.assertTrue(res_payload["is_worktree"])
        self.assertEqual(res_payload["relative"], "src")


if __name__ == "__main__":
    unittest.main()
