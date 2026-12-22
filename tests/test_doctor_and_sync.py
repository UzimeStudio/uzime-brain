import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core" / "scripts"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from core.scripts import cli as cli_mod  # noqa: E402
from core.scripts import demo as demo_mod  # noqa: E402
from core.scripts import install as install_mod  # noqa: E402
from core.scripts import setup as setup_mod  # noqa: E402


def _rmtree_force(path: Path) -> None:
    def _onexc(func, target, _exc):
        with contextlib.suppress(OSError):
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
            func(target)

    if path.exists():
        shutil.rmtree(path, onexc=_onexc)


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_AUTHOR_NAME": "Test User",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test User",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
            "GIT_OPTIONAL_LOCKS": "0",
        }
    )
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(repo: Path, files: dict[str, str]) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    for rel, content in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return _git(repo, "rev-parse", "HEAD")


def _run_inproc(module, argv: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    old_cwd = Path.cwd()
    env_ctx = mock.patch.dict(os.environ, env, clear=True) if env is not None else contextlib.nullcontext()
    try:
        if cwd is not None:
            os.chdir(cwd)
        with env_ctx, contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            try:
                rc = module.main([str(a) for a in argv])
            except SystemExit as exc:
                rc = 0 if exc.code is None else (exc.code if isinstance(exc.code, int) else 2)
    finally:
        if cwd is not None:
            os.chdir(old_cwd)
    return subprocess.CompletedProcess([str(a) for a in argv], rc, stdout=out_buf.getvalue(), stderr=err_buf.getvalue())


def _make_dir_link(target: Path, link_path: Path) -> None:
    try:
        link_path.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name == "nt":
            import _winapi

            jtarget = str(target.resolve()) if target.exists() else str(target.absolute())
            _winapi.CreateJunction(jtarget, str(link_path))
        else:
            raise


_MODULE_TPL_DIR: tempfile.TemporaryDirectory | None = None
_MODULE_TPL_REPO: Path | None = None
_MODULE_TPL_COMMIT: str | None = None


def setUpModule():
    global _MODULE_TPL_DIR, _MODULE_TPL_REPO, _MODULE_TPL_COMMIT
    _MODULE_TPL_DIR = tempfile.TemporaryDirectory()
    _MODULE_TPL_REPO = Path(_MODULE_TPL_DIR.name).resolve() / "demo"
    _MODULE_TPL_COMMIT = _init_repo(_MODULE_TPL_REPO, {"src/billing.py": "RATE = 1\n", "README.md": "# Demo\n"})


def tearDownModule():
    global _MODULE_TPL_DIR
    if _MODULE_TPL_DIR is not None:
        _rmtree_force(Path(_MODULE_TPL_DIR.name))
        _MODULE_TPL_DIR.cleanup()
        _MODULE_TPL_DIR = None


class DoctorAndSyncTestBase(unittest.TestCase):
    NEEDS_GIT_REPO = True

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(lambda: _rmtree_force(Path(self.temp.name)))
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.home = self.base / "user-secret-home"
        self.home.mkdir()
        self.repos_root = self.base / "repos"
        self.repo = self.repos_root / "demo"
        assert _MODULE_TPL_REPO is not None and _MODULE_TPL_COMMIT is not None
        self.commit = _MODULE_TPL_COMMIT
        if self.NEEDS_GIT_REPO:
            shutil.copytree(_MODULE_TPL_REPO, self.repo)
        else:
            (self.repo / ".git").mkdir(parents=True, exist_ok=True)
        self.vault = self.home / "private-vault"
        self.machines = self.home / ".config" / "uzime-brain" / "machines.toml"
        self.persistent_py = str(
            self.base / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
        )
        self._init_v2_vault()

    def _isolated_env(self, **extra: str) -> dict[str, str]:
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("UZIME_BRAIN_") and k not in ("CODEX_HOME", "XDG_CONFIG_HOME")
        }
        env.update(
            {
                "HOME": str(self.home),
                "USERPROFILE": str(self.home),
                "APPDATA": str(self.home / "AppData"),
                "XDG_CONFIG_HOME": str(self.home / ".config"),
            }
        )
        env.update(extra)
        return env

    def _init_v2_vault(self) -> None:
        self.vault.mkdir(parents=True, exist_ok=True)
        self.machines.parent.mkdir(parents=True, exist_ok=True)
        (self.vault / "brain.toml").write_text(
            'schema_version = 2\n\n[vault]\nname = "Private Vault"\nid = "priv"\n\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n\n'
            '[repos.demo]\ndescription = "Demo service"\n',
            encoding="utf-8",
            newline="\n",
        )
        (self.vault / "Me.local.md").write_text(
            "# Local identity\n\n- Name: Ada\n- Reading language: en\n- Reply language: en\n- Time zone: UTC\n",
            encoding="utf-8",
            newline="\n",
        )
        for sub in ("projects/demo/compiled", "projects/demo/notes", "projects/demo/savepoints", "wisdom/decisions"):
            (self.vault / sub).mkdir(parents=True, exist_ok=True)
        (self.vault / "projects/demo/demo.md").write_text(
            "---\ntitle: Demo\ntype: project\nrepo: demo\nsource_paths: []\n---\n\n# Demo\n\nSee [[billing]].\n",
            encoding="utf-8",
            newline="\n",
        )
        (self.vault / "projects/demo/compiled/billing.md").write_text(
            f"---\ntitle: Ödeme Ücretleri\ntype: compiled\nrepo: demo\n"
            f"source_paths:\n  - src/billing.py\nsource_commit: {self.commit}\nverified_on: 2026-11-01\n---\n\n"
            "Ücret hesaplama ve iade kuralları. Back to [[demo]].\n",
            encoding="utf-8",
            newline="\n",
        )
        (self.vault / "projects/demo/notes/memo.md").write_text(
            "---\ntitle: Memo\ntype: written\nrepo: demo\n---\n\nBacklog note for [[demo]].\n",
            encoding="utf-8",
            newline="\n",
        )
        (self.vault / "wisdom/decisions/rule.md").write_text(
            "---\ntitle: Refund Window\ntype: wisdom\nvalidity: current\nreview_at: 2099-01-01\n---\n\n"
            "Keep refund fees crisp.\n",
            encoding="utf-8",
            newline="\n",
        )
        self.machines.write_text(
            f'schema_version = 1\ndefault_vault = {json.dumps(self.vault.as_posix())}\n\n'
            f'[vaults.priv]\npath = {json.dumps(self.vault.as_posix())}\n\n'
            f'[repos.demo]\npath = {json.dumps(self.repo.as_posix())}\n',
            encoding="utf-8",
            newline="\n",
        )


class BrainDoctorTests(DoctorAndSyncTestBase):
    def test_doctor_healthy_vault_speed_redaction_and_reveal_paths(self):
        from core.scripts import doctor as doctor_mod

        env = self._isolated_env()
        started = time.perf_counter()
        res_json = _run_inproc(cli_mod, ["doctor", "--json"], cwd=self.repo, env=env)
        wall_ms = (time.perf_counter() - started) * 1000.0
        self.assertEqual(res_json.returncode, 0, res_json.stderr + res_json.stdout)
        self.assertLess(wall_ms, 500.0, f"brain doctor exceeded 500ms budget ({wall_ms:.1f}ms)")

        payload = json.loads(res_json.stdout)
        self.assertIn(payload["status"], ("ok", "warn"))
        self.assertEqual(payload["summary"]["fail"], 0)
        self.assertTrue(payload["paths_redacted"])
        self.assertLess(payload["elapsed_ms"], 500)

        expected_groups = (
            "runtime",
            "git_and_config",
            "repositories",
            "clients_and_drift",
            "vault_health",
            "mcp_loopback",
        )
        self.assertEqual(tuple(payload["groups"].keys()), expected_groups)
        for gname in expected_groups:
            grp = payload["groups"][gname]
            self.assertIn(grp["status"], ("ok", "warn"))
            self.assertIsInstance(grp["checks"], list)

        mcp_grp = payload["groups"]["mcp_loopback"]
        self.assertEqual(mcp_grp["status"], "ok")
        self.assertEqual(mcp_grp["tool_count"], 5)
        self.assertGreaterEqual(mcp_grp["latency_ms"], 0)

        # Default privacy redaction hides both user home and vault directory in JSON and text modes
        rendered_text = doctor_mod.format_doctor_text(payload)
        for secret in (str(self.home), self.home.as_posix(), str(self.vault), self.vault.as_posix(), "user-secret-home", "private-vault"):
            self.assertNotIn(secret, res_json.stdout)
            self.assertNotIn(secret, rendered_text)
        self.assertIn("<vault>", res_json.stdout)
        self.assertIn("<vault>", rendered_text)

        # --reveal-paths (and explicit --text CLI flag) exposes real filesystem paths
        revealed = _run_inproc(cli_mod, ["doctor", "--json", "--reveal-paths"], cwd=self.repo, env=env)
        self.assertEqual(revealed.returncode, 0, revealed.stderr)
        rev_payload = json.loads(revealed.stdout)
        self.assertFalse(rev_payload["paths_redacted"])
        self.assertEqual(Path(rev_payload["groups"]["git_and_config"]["vault_root"]).resolve(), self.vault.resolve())
        self.assertIn("user-secret-home", revealed.stdout)
        self.assertIn("private-vault", revealed.stdout)

        # --text, --help exit 0 and bad CLI usage exits 2
        with mock.patch.object(doctor_mod, "run_doctor", return_value=payload):
            res_text_cli = _run_inproc(cli_mod, ["doctor", "--text"], cwd=self.repo, env=env)
        self.assertEqual(res_text_cli.returncode, 0, res_text_cli.stderr)
        self.assertIn("<vault>", res_text_cli.stdout)
        self.assertEqual(_run_inproc(cli_mod, ["doctor", "--help"], cwd=self.repo, env=env).returncode, 0)
        bad = _run_inproc(cli_mod, ["doctor", "--json", "--text"], cwd=self.repo, env=env)
        self.assertEqual(bad.returncode, 2)

    def test_doctor_stdlib_first_without_pyyaml_or_markdown_it(self):
        env = self._isolated_env()
        code = (
            "import sys\n"
            "class Blocker:\n"
            "    def find_spec(self, fullname, path=None, target=None):\n"
            "        if fullname.split('.')[0] in {'yaml', 'markdown_it'}:\n"
            "            raise ModuleNotFoundError(f'blocked: {fullname}', name=fullname.split('.')[0])\n"
            "        return None\n"
            "sys.meta_path.insert(0, Blocker())\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "from core.scripts import cli\n"
            "sys.exit(cli.main(['doctor', '--json']))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code],
            cwd=str(self.repo),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertIn(proc.returncode, (0, 1), proc.stderr + proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)
        payload = json.loads(proc.stdout)
        opt_checks = [c for c in payload["groups"]["runtime"]["checks"] if c["name"] == "optional_dependencies"]
        self.assertEqual(len(opt_checks), 1)
        self.assertIn(opt_checks[0]["status"], ("warn", "fail"))
        self.assertIn("pip install -r requirements.txt", opt_checks[0]["fix"])
        self.assertEqual(payload["groups"]["mcp_loopback"]["status"], "ok")

    def test_doctor_detects_all_six_group_warnings_and_hard_failures(self):
        from core.scripts import doctor as doctor_mod

        # 1. Me.local.md parity mismatch + unmapped repo + shallow clone + active git worktree + retired v0.1.0 & dangling links + overdue review_at
        (self.vault / "Me.local.md").write_text(
            "# Local identity\n\n- Reading language: tr\n- Reply language: en\n- Time zone: UTC\n",
            encoding="utf-8",
            newline="\n",
        )
        (self.vault / "brain.toml").write_text(
            (self.vault / "brain.toml").read_text(encoding="utf-8") + '\n[repos.unmapped-api]\ndescription = "Not cloned"\n',
            encoding="utf-8",
            newline="\n",
        )
        # Mark demo repo shallow via .git/shallow
        (self.repo / ".git" / "shallow").write_text(f"{self.commit}\n", encoding="utf-8", newline="\n")
        # Add linked git worktree
        wt_dir = self.base / "demo-wt"
        _git(self.repo, "worktree", "add", "-b", "feat/wt", str(wt_dir))

        # Add retired v0.1.0 skill link and a dangling skill link across client folders
        claude_skills = self.home / ".claude" / "skills"
        cursor_skills = self.home / ".cursor" / "skills"
        claude_skills.mkdir(parents=True)
        cursor_skills.mkdir(parents=True)
        retired_src = self.base / "retired-src"
        retired_src.mkdir()
        _make_dir_link(retired_src, claude_skills / "new-feature")
        absent_src = self.base / "dangling-absent"
        absent_src.mkdir()
        _make_dir_link(absent_src, cursor_skills / "custom-broken")
        absent_src.rmdir()

        # Overdue review_at note
        (self.vault / "wisdom/decisions/rule.md").write_text(
            "---\ntitle: Expired Rule\ntype: wisdom\nvalidity: current\nreview_at: 2020-01-01\n---\n\nOld.\n",
            encoding="utf-8",
            newline="\n",
        )

        env = self._isolated_env()
        with mock.patch.object(sys, "executable", r"C:\Users\alice\AppData\Local\Microsoft\WindowsApps\python.exe"):
            warn_res = _run_inproc(doctor_mod, ["--json"], cwd=wt_dir, env=env)
        self.assertEqual(warn_res.returncode, 0, warn_res.stderr + warn_res.stdout)
        warn_payload = json.loads(warn_res.stdout)
        self.assertEqual(warn_payload["status"], "warn")
        self.assertEqual(warn_payload["groups"]["runtime"]["status"], "warn")
        self.assertEqual(warn_payload["groups"]["git_and_config"]["status"], "warn")
        self.assertTrue(warn_payload["groups"]["git_and_config"]["is_worktree"])
        self.assertEqual(warn_payload["groups"]["repositories"]["status"], "warn")
        self.assertIn("unmapped-api", warn_payload["groups"]["repositories"]["unmapped_repos"])
        self.assertIn("demo", warn_payload["groups"]["repositories"]["shallow_repos"])
        self.assertEqual(warn_payload["groups"]["clients_and_drift"]["status"], "warn")
        self.assertTrue(any("new-feature" in item["skill"] for item in warn_payload["groups"]["clients_and_drift"]["retired_v01_skills"]))
        self.assertTrue(any("custom-broken" in item["name"] for item in warn_payload["groups"]["clients_and_drift"]["dangling_links"]))
        self.assertEqual(warn_payload["groups"]["vault_health"]["status"], "warn")
        self.assertEqual(warn_payload["groups"]["vault_health"]["overdue_review_at_count"], 1)

        # 2. Hard failure checks exit 1: missing mapped repo dir + broken vault link
        (self.vault / "projects/demo/notes/memo.md").write_text(
            "---\ntitle: Memo\ntype: written\nrepo: demo\n---\n\nBroken [target](missing-file.md).\n",
            encoding="utf-8",
            newline="\n",
        )
        _rmtree_force(wt_dir)
        _rmtree_force(self.repo)

        fail_res = _run_inproc(cli_mod, ["doctor", "--json", "--vault", str(self.vault), "--machines", str(self.machines)], cwd=ROOT, env=env)
        self.assertEqual(fail_res.returncode, 1, fail_res.stderr + fail_res.stdout)
        fail_payload = json.loads(fail_res.stdout)
        self.assertEqual(fail_payload["status"], "fail")
        self.assertEqual(fail_payload["groups"]["repositories"]["status"], "fail")
        self.assertEqual(fail_payload["groups"]["vault_health"]["status"], "fail")
        self.assertGreaterEqual(fail_payload["groups"]["vault_health"]["link_error_count"], 1)


class StatefulSyncTests(DoctorAndSyncTestBase):
    NEEDS_GIT_REPO = False

    def setUp(self):
        super().setUp()
        fsync_patcher = mock.patch("os.fsync", lambda _fd: None)
        fsync_patcher.start()
        self.addCleanup(fsync_patcher.stop)
        self.claude = self.home / ".claude"
        self.codex = self.home / ".codex"
        self.agents = self.home / ".agents"
        self.cursor = self.home / ".cursor"
        self.opencode = self.home / ".config" / "opencode"
        self.pi = self.home / ".pi" / "agent"
        for d in (self.claude, self.codex, self.agents, self.cursor, self.opencode, self.pi):
            d.mkdir(parents=True, exist_ok=True)
        self.state = self.vault / ".local" / "install"

    def test_bootstrap_persists_profile_and_zero_arg_sync_updates_drifted_copies_and_legacy_ledger_fallback(self):
        env = self._isolated_env()
        fake_skills = self.base / "fast-skills"
        (fake_skills / "setup").mkdir(parents=True)
        (fake_skills / "setup" / "SKILL.md").write_text("---\nname: setup\n---\n", encoding="utf-8", newline="\n")
        fake_agents = self.base / "fake-agents"
        shutil.copytree(ROOT / "core" / "agents", fake_agents)

        boot_args = [
            "bootstrap",
            "--vault",
            str(self.vault),
            "--machines",
            str(self.machines),
            "--copy",
            "--with-mcp",
            "--python",
            self.persistent_py,
        ]
        with mock.patch.object(setup_mod, "SKILLS", fake_skills), mock.patch.object(setup_mod, "AGENTS", fake_agents):
            prev = _run_inproc(setup_mod, boot_args, cwd=self.repo, env=env)
            self.assertEqual(prev.returncode, 0, prev.stderr)
            self.assertFalse((self.state / "profile.json").exists())

            prev_data = json.loads(prev.stdout)
            app = _run_inproc(setup_mod, [*boot_args, "--apply", "--plan-hash", prev_data["plan_hash"]], cwd=self.repo, env=env)
            self.assertEqual(app.returncode, 0, app.stderr)

            profile_file = self.state / "profile.json"
            self.assertTrue(profile_file.is_file())
            profile = json.loads(profile_file.read_text(encoding="utf-8"))
            self.assertEqual(profile["schema_version"], 1)
            self.assertIs(profile["copy"], True)
            self.assertIs(profile["with_mcp"], True)
            self.assertEqual(profile["python"], self.persistent_py)
            self.assertEqual(Path(profile["vault"]).resolve(), self.vault.resolve())
            self.assertEqual(Path(profile["machines"]).resolve(), self.machines.resolve())
            self.assertEqual(len(profile["installed_item_ids"]), 12)  # 1 skill * 5 clients + 3 reviewer agents + 4 MCP configs
            for key in ("claude_dir", "codex_dir", "agents_dir", "cursor_dir", "opencode_dir", "pi_dir"):
                self.assertIsNotNone(profile["client_dirs"][key], key)

            # Simulate upstream source update
            (fake_agents / "brain-reviewer.md").write_text(
                (fake_agents / "brain-reviewer.md").read_text(encoding="utf-8") + "\n<!-- sync v2 -->\n",
                encoding="utf-8",
                newline="\n",
            )

            # Zero-arg `brain sync` preview without re-typing --copy --with-mcp --python
            sync_prev = _run_inproc(cli_mod, ["sync"], cwd=self.repo, env=env)
            self.assertEqual(sync_prev.returncode, 0, sync_prev.stderr + sync_prev.stdout)
            sp_data = json.loads(sync_prev.stdout)
            self.assertEqual(sp_data["status"], "preview")
            self.assertEqual(sp_data["summary"].get("replace_copy"), 2)

            sync_app = _run_inproc(cli_mod, ["sync", "--apply", "--plan-hash", sp_data["plan_hash"]], cwd=self.repo, env=env)
            self.assertEqual(sync_app.returncode, 0, sync_app.stderr + sync_app.stdout)
            self.assertIn("<!-- sync v2 -->", (self.claude / "agents/brain-reviewer.md").read_text(encoding="utf-8"))
            self.assertIn("<!-- sync v2 -->", (self.cursor / "agents/brain-reviewer.md").read_text(encoding="utf-8"))

            # Delete profile.json to test legacy ledger.json inference fallback via `brain setup sync`
            profile_file.unlink()
            (fake_agents / "brain-reviewer.md").write_text(
                (fake_agents / "brain-reviewer.md").read_text(encoding="utf-8") + "<!-- sync v3 -->\n",
                encoding="utf-8",
                newline="\n",
            )
            leg_prev = _run_inproc(cli_mod, ["setup", "sync"], cwd=self.repo, env=env)
            self.assertEqual(leg_prev.returncode, 0, leg_prev.stderr + leg_prev.stdout)
            leg_data = json.loads(leg_prev.stdout)
            self.assertEqual(leg_data["profile_source"], "inferred_from_ledger")
            self.assertEqual(leg_data["modes"]["skills"], "copy")
            self.assertEqual(leg_data["mcp"]["python"], self.persistent_py)

            leg_app = _run_inproc(
                cli_mod,
                ["setup", "sync", "--apply", "--plan-hash", leg_data["plan_hash"]],
                cwd=self.repo,
                env=env,
            )
            self.assertEqual(leg_app.returncode, 0, leg_app.stderr + leg_app.stdout)
            self.assertTrue(profile_file.is_file())
            self.assertIn("<!-- sync v3 -->", (self.claude / "agents/brain-reviewer.md").read_text(encoding="utf-8"))

    def test_sync_copy_to_link_and_link_to_copy_transitions_and_drift_clean(self):
        env = self._isolated_env()
        # Use smaller fake skills dir (2 skills) for fast copy <-> link transition + rollback testing
        fake_skills = self.base / "small-skills"
        for sname in ("setup", "fix-bug"):
            (fake_skills / sname).mkdir(parents=True)
            (fake_skills / sname / "SKILL.md").write_text(f"---\nname: {sname}\n---\n", encoding="utf-8", newline="\n")

        with mock.patch.object(setup_mod, "SKILLS", fake_skills):
            b_prev = json.loads(
                _run_inproc(
                    setup_mod,
                    ["bootstrap", "--vault", str(self.vault), "--claude-dir", str(self.claude), "--pi-dir", str(self.pi), "--copy"],
                    cwd=self.repo,
                    env=env,
                ).stdout
            )
            b_app = _run_inproc(
                setup_mod,
                [
                    "bootstrap", "--vault", str(self.vault), "--claude-dir", str(self.claude), "--pi-dir", str(self.pi),
                    "--copy", "--apply", "--plan-hash", b_prev["plan_hash"],
                ],
                cwd=self.repo,
                env=env,
            )
            self.assertEqual(b_app.returncode, 0, b_app.stderr)
            self.assertFalse(install_mod.is_link(self.claude / "skills/setup"))

            # Transition copy -> link
            to_link_prev = _run_inproc(setup_mod, ["sync", "--vault", str(self.vault), "--link"], cwd=self.repo, env=env)
            self.assertEqual(to_link_prev.returncode, 0, to_link_prev.stderr + to_link_prev.stdout)
            tl_data = json.loads(to_link_prev.stdout)
            self.assertFalse(tl_data["blocked"])
            to_link_app = _run_inproc(
                setup_mod,
                ["sync", "--vault", str(self.vault), "--link", "--apply", "--plan-hash", tl_data["plan_hash"]],
                cwd=self.repo,
                env=env,
            )
            self.assertEqual(to_link_app.returncode, 0, to_link_app.stderr + to_link_app.stdout)
            self.assertTrue(install_mod.is_link(self.claude / "skills/setup"))
            self.assertTrue(install_mod.is_link(self.pi / "skills/fix-bug"))

            drift1 = json.loads(_run_inproc(install_mod, ["status", "--state", str(self.state), "--check-drift"]).stdout)
            self.assertFalse(drift1["has_drift"], drift1)

            # Transition link -> copy
            to_copy_prev = _run_inproc(setup_mod, ["sync", "--vault", str(self.vault), "--copy"], cwd=self.repo, env=env)
            self.assertEqual(to_copy_prev.returncode, 0, to_copy_prev.stderr + to_copy_prev.stdout)
            tc_data = json.loads(to_copy_prev.stdout)
            to_copy_app = _run_inproc(
                setup_mod,
                ["sync", "--vault", str(self.vault), "--copy", "--apply", "--plan-hash", tc_data["plan_hash"]],
                cwd=self.repo,
                env=env,
            )
            self.assertEqual(to_copy_app.returncode, 0, to_copy_app.stderr + to_copy_app.stdout)
            self.assertFalse(install_mod.is_link(self.claude / "skills/setup"))
            self.assertTrue((self.claude / "skills/setup/SKILL.md").is_file())

            drift2 = json.loads(_run_inproc(install_mod, ["status", "--state", str(self.state), "--check-drift"]).stdout)
            self.assertFalse(drift2["has_drift"], drift2)

            # Rollback link -> copy restores links!
            rb = _run_inproc(install_mod, ["rollback", "--state", str(self.state)])
            self.assertEqual(rb.returncode, 0, rb.stderr + rb.stdout)
            self.assertTrue(install_mod.is_link(self.claude / "skills/setup"))

            # Security boundary: tampered link pointing outside Brain is refused on link -> copy transition
            outside_dir = self.base / "unowned-target"
            outside_dir.mkdir()
            install_mod.remove_link(self.claude / "skills/setup")
            _make_dir_link(outside_dir, self.claude / "skills/setup")
            tampered_res = _run_inproc(setup_mod, ["sync", "--vault", str(self.vault), "--copy"], cwd=self.repo, env=env)
            self.assertEqual(tampered_res.returncode, 1)
            self.assertTrue(json.loads(tampered_res.stdout)["blocked"])

    def test_sync_keep_modified_partial_sync_and_retired_skill_removal(self):
        env = self._isolated_env()
        fake_skills = self.base / "dyn-skills"
        fake_agents = self.base / "dyn-agents"
        shutil.copytree(ROOT / "core" / "agents", fake_agents)
        for sname in ("setup", "legacy-retired"):
            (fake_skills / sname).mkdir(parents=True)
            (fake_skills / sname / "SKILL.md").write_text(f"---\nname: {sname}\n---\nv1\n", encoding="utf-8", newline="\n")

        with mock.patch.object(setup_mod, "SKILLS", fake_skills), mock.patch.object(setup_mod, "AGENTS", fake_agents):
            # Bootstrap all 5 clients in copy mode
            b_prev = json.loads(_run_inproc(setup_mod, ["bootstrap", "--vault", str(self.vault), "--copy"], cwd=self.repo, env=env).stdout)
            b_app = _run_inproc(
                setup_mod,
                ["bootstrap", "--vault", str(self.vault), "--copy", "--apply", "--plan-hash", b_prev["plan_hash"]],
                cwd=self.repo,
                env=env,
            )
            self.assertEqual(b_app.returncode, 0, b_app.stderr)

            # User hand-edits 1 copied file (claude brain-reviewer.md), upstream updates setup/SKILL.md, adds brand-new, retires legacy-retired
            hand_edited = self.claude / "agents" / "brain-reviewer.md"
            hand_edited.write_text("USER CUSTOM REVIEWER\n", encoding="utf-8", newline="\n")
            (fake_skills / "setup" / "SKILL.md").write_text("---\nname: setup\n---\nv2-updated\n", encoding="utf-8", newline="\n")
            (fake_skills / "brand-new").mkdir()
            (fake_skills / "brand-new" / "SKILL.md").write_text("---\nname: brand-new\n---\nnew\n", encoding="utf-8", newline="\n")
            _rmtree_force(fake_skills / "legacy-retired")

            # Without --keep-modified, sync refuses to overwrite the user's hand-edited reviewer
            blocked_res = _run_inproc(setup_mod, ["sync", "--vault", str(self.vault)], cwd=self.repo, env=env)
            self.assertEqual(blocked_res.returncode, 1)
            self.assertTrue(json.loads(blocked_res.stdout)["blocked"])

            # With --keep-modified, sync skips the 1 modified item (action: "keep_modified"), updates all other items, installs brand-new, and plans remove_retired!
            km_prev = _run_inproc(setup_mod, ["sync", "--vault", str(self.vault), "--keep-modified"], cwd=self.repo, env=env)
            self.assertEqual(km_prev.returncode, 0, km_prev.stderr + km_prev.stdout)
            km_data = json.loads(km_prev.stdout)
            self.assertFalse(km_data["blocked"])
            self.assertEqual(km_data["summary"].get("keep_modified"), 1)
            self.assertEqual(km_data["summary"].get("create_copy"), 5)  # brand-new across 5 clients
            self.assertEqual(km_data["summary"].get("replace_copy"), 5)  # setup across 5 clients
            self.assertEqual(km_data["summary"].get("remove_retired"), 5)  # legacy-retired across 5 clients

            km_app = _run_inproc(
                setup_mod,
                ["sync", "--vault", str(self.vault), "--keep-modified", "--apply", "--plan-hash", km_data["plan_hash"]],
                cwd=self.repo,
                env=env,
            )
            self.assertEqual(km_app.returncode, 0, km_app.stderr + km_app.stdout)

            # Verify hand-edited file was preserved, while all 5 clients got brand-new, updated setup, and removed legacy-retired (with backup!)
            self.assertEqual(hand_edited.read_text(encoding="utf-8"), "USER CUSTOM REVIEWER\n")
            for cdir in (self.claude, self.agents, self.cursor, self.opencode, self.pi):
                self.assertIn("v2-updated", (cdir / "skills/setup/SKILL.md").read_text(encoding="utf-8"))
                self.assertTrue((cdir / "skills/brand-new/SKILL.md").is_file())
                self.assertFalse((cdir / "skills/legacy-retired").exists())

            updated_profile = json.loads((self.state / "profile.json").read_text(encoding="utf-8"))
            self.assertIn("brand-new-claude", updated_profile["installed_item_ids"])
            self.assertNotIn("legacy-retired-claude", updated_profile["installed_item_ids"])
            self.assertIn("agent-brain-reviewer-claude", updated_profile["installed_item_ids"])

            run_id = json.loads(km_app.stdout)["run"]
            self.assertTrue((self.state / "backups" / run_id / "legacy-retired-claude.bak" / "SKILL.md").is_file())

            # Rollback of sync run restores retired skill from backup and removes brand-new skill
            rb_sync = _run_inproc(install_mod, ["rollback", "--state", str(self.state)])
            self.assertEqual(rb_sync.returncode, 0, rb_sync.stderr + rb_sync.stdout)
            self.assertTrue((self.claude / "skills/legacy-retired/SKILL.md").is_file())
            self.assertFalse((self.claude / "skills/brand-new").exists())

            # Corrupt schema_version in profile.json is refused cleanly
            (self.state / "profile.json").write_text('{"schema_version": 99}\n', encoding="utf-8", newline="\n")
            bad_prof = _run_inproc(setup_mod, ["sync", "--vault", str(self.vault)], cwd=self.repo, env=env)
            self.assertEqual(bad_prof.returncode, 1)
            self.assertEqual(json.loads(bad_prof.stderr)["status"], "refused")


class CliTextParityAndDemoCleanupTests(DoctorAndSyncTestBase):
    def test_cli_text_and_json_parity_for_search_projects_status_check_and_brief(self):
        env = self._isolated_env()
        v_flags = ["--vault", str(self.vault), "--machines", str(self.machines)]
        fake_sp = (
            {
                "available": True,
                "repo_id": "demo",
                "storage_mode": "vault",
                "latest_savepoint": None,
                "git": {"branch": "main", "head_short": self.commit[:7], "head": self.commit, "dirty_staged": 0, "dirty_unstaged": 0, "untracked": 0},
                "mismatches": [],
            },
            False,
        )

        fake_check = {
            "checked_at": "2026-12-22T00:00:00+00:00",
            "results": [{"note": "projects/demo/compiled/billing.md", "state": "no_tracked_source_change_detected", "reasons": [], "affected_paths": []}],
            "skipped": [],
            "summary": {"total": 1, "no_tracked_source_change_detected": 1, "review_needed": 0, "cannot_verify": 0, "skipped": 0},
        }
        with mock.patch.object(cli_mod, "savepoint_status", return_value=fake_sp), mock.patch.object(
            cli_mod, "check_sources", return_value=fake_check
        ):
            for cmd_base, text_needles in (
                (["search", *v_flags, "odeme ucret", "--no-freshness"], ("billing.md", "Ödeme Ücretleri")),
                (["projects", *v_flags], ("demo", "compiled")),
                (["status", *v_flags, "--project", "demo"], ("Brain status", "demo", "Latest savepoint")),
                (["check", *v_flags], ("billing.md", "no_tracked_source_change_detected")),
                (["brief", *v_flags, "odeme", "--no-freshness"], ("Matching notes", "billing.md")),
            ):
                with self.subTest(cmd=cmd_base[0]):
                    res_def = _run_inproc(cli_mod, cmd_base, cwd=self.repo, env=env)
                    res_js = _run_inproc(cli_mod, [*cmd_base, "--json"], cwd=self.repo, env=env)
                    res_txt = _run_inproc(cli_mod, [*cmd_base, "--text"], cwd=self.repo, env=env)
                    self.assertEqual(res_def.returncode, 0, res_def.stderr)
                    self.assertEqual(res_js.returncode, 0, res_js.stderr)
                    self.assertEqual(res_txt.returncode, 0, res_txt.stderr)
                    self.assertEqual(json.loads(res_def.stdout), json.loads(res_js.stdout))
                    with self.assertRaises(json.JSONDecodeError):
                        json.loads(res_txt.stdout)
                    for needle in text_needles:
                        self.assertIn(needle, res_txt.stdout)

                    res_both = _run_inproc(cli_mod, [*cmd_base, "--json", "--text"], cwd=self.repo, env=env)
                    self.assertEqual(res_both.returncode, 2)

        # Live unmocked Git `brain check --text` exits 1 when source drifted and names changed path
        (self.repo / "src/billing.py").write_text("RATE = 99\n", encoding="utf-8", newline="\n")
        stale_txt = _run_inproc(cli_mod, ["check", *v_flags, "--text"], cwd=self.repo, env=env)
        self.assertEqual(stale_txt.returncode, 1)
        self.assertIn("review_needed", stale_txt.stdout)
        self.assertIn("src/billing.py", stale_txt.stdout)


class DemoSandboxCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(lambda: _rmtree_force(Path(self.temp.name)))
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()

    def test_demo_live_staleness_auto_cleans_omitted_temp_dir_unless_keep_sandbox(self):
        def _fake_live_demo(destination: Path) -> dict:
            pack_obj = destination / "repos/demo/.git/objects/pack/pack-demo.idx"
            pack_obj.parent.mkdir(parents=True, exist_ok=True)
            pack_obj.write_bytes(b"readonly-git-object")
            os.chmod(pack_obj, stat.S_IREAD)
            return {
                "root": str(destination),
                "before_state": "no_tracked_source_change_detected",
                "after_state": "review_needed",
                "baseline_commit": "1111111" + "0" * 33,
                "new_commit": "2222222" + "0" * 33,
                "changed_file": "app.py",
                "affected_paths": ["app.py"],
                "elapsed_ms": 12,
            }

        with mock.patch.object(demo_mod, "run_live_staleness_demo", side_effect=_fake_live_demo):
            # 1. Omitted destination cleans up automatically before exit (including Windows read-only .git objects)
            res_clean = _run_inproc(demo_mod, ["--live-staleness"], cwd=self.base)
            self.assertEqual(res_clean.returncode, 0, res_clean.stderr)
            clean_payload = json.loads(res_clean.stdout)
            auto_root = Path(clean_payload["root"])
            self.assertTrue(auto_root.parent.name.startswith("uzime-brain-demo-"))
            self.assertFalse(auto_root.exists(), f"auto temp sandbox was not cleaned up: {auto_root}")
            self.assertFalse(auto_root.parent.exists(), f"auto temp parent dir was not cleaned up: {auto_root.parent}")

            # 2. --keep-sandbox preserves auto-allocated temp directory
            res_keep = _run_inproc(demo_mod, ["--live-staleness", "--keep-sandbox"], cwd=self.base)
            self.assertEqual(res_keep.returncode, 0, res_keep.stderr)
            keep_payload = json.loads(res_keep.stdout)
            kept_root = Path(keep_payload["root"])
            self.addCleanup(lambda: _rmtree_force(kept_root.parent))
            self.assertTrue(kept_root.is_dir(), f"--keep-sandbox failed to preserve {kept_root}")

            # 3. Explicit destination is always preserved on disk
            explicit_dest = self.base / "explicit-demo-sandbox"
            res_exp = _run_inproc(demo_mod, [str(explicit_dest), "--live-staleness"], cwd=self.base)
            self.assertEqual(res_exp.returncode, 0, res_exp.stderr)
            self.assertTrue(explicit_dest.is_dir())


if __name__ == "__main__":
    unittest.main()
