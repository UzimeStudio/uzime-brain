import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import cli as cli_mod  # noqa: E402
CLI = SCRIPTS / "cli.py"


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_AUTHOR_NAME": "Test User",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test User",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
    )
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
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


class BrainCliTests(unittest.TestCase):
    EXPECTED_SUBCOMMANDS = (
        "search",
        "brief",
        "projects",
        "read",
        "check",
        "status",
        "config",
        "pick",
        "migrate",
        "rules",
        "workspace",
        "refresh",
        "lint",
        "links",
        "index",
        "review",
        "savepoint",
        "review-package",
        "demo",
        "mcp",
        "setup",
        "install",
    )

    @classmethod
    def setUpClass(cls):
        cls._tpl_dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tpl_dir.cleanup)
        cls._tpl_repo = Path(cls._tpl_dir.name).resolve() / "demo"
        cls._tpl_commit = _init_repo(cls._tpl_repo, {"src/billing.py": "RATE = 1\n"})

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repos_root = self.root / "repos"
        self.repo = self.repos_root / "demo"
        shutil.copytree(self._tpl_repo, self.repo)
        self.commit = self._tpl_commit
        self.vault = self.root / "vault"
        proj = self.vault / "projects" / "demo"
        (proj / "compiled").mkdir(parents=True)
        (proj / "notes").mkdir(parents=True)
        (proj / "savepoints").mkdir(parents=True)
        (proj / "demo.md").write_text(
            "---\ntitle: Demo\ntype: project\nrepo: demo\nsource_paths: []\n---\n\n# Demo\n",
            encoding="utf-8",
        )
        (proj / "compiled" / "billing.md").write_text(
            f"---\ntitle: Ödeme Ücretleri\ntype: compiled\nrepo: demo\n"
            f"source_paths:\n  - src/billing.py\nsource_commit: {self.commit}\nverified_on: 2026-03-01\n---\n\n"
            "Ücret hesaplama ve iade kuralları.\n",
            encoding="utf-8",
        )
        (proj / "notes" / "memo.md").write_text(
            "---\ntitle: Memo\ntype: written\nrepo: demo\n---\n\nBacklog note.\n",
            encoding="utf-8",
        )
        (self.vault / "vault.toml").write_text(
            "schema_version = 1\n\n"
            "[workspace]\n"
            f"project_root = {json.dumps(self.repos_root.as_posix())}\n\n"
            "[preferences]\n"
            'reading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n\n'
            "[repos.demo]\n"
            'path = "demo"\n',
            encoding="utf-8",
        )

    def _run_cli_inproc(self, *args: str, cwd: Path | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        out_buf, err_buf = io.StringIO(), io.StringIO()
        old_cwd = Path.cwd()
        env_ctx = mock.patch.dict(os.environ, env, clear=False) if env is not None else contextlib.nullcontext()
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

    def _run_cli_subproc(self, *args: str, as_module: bool = False, cwd: Path = ROOT, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        cmd = (
            [sys.executable, "-B", "-m", "core.scripts.cli", *args]
            if as_module
            else [sys.executable, "-B", str(CLI), *args]
        )
        return subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8")

    def test_pyproject_metadata_and_console_script(self):
        with (ROOT / "pyproject.toml").open("rb") as stream:
            data = tomllib.load(stream)
        self.assertEqual(data["project"]["name"], "uzime-brain")
        self.assertEqual(data["project"]["version"], "0.2.0")
        self.assertEqual(data["project"]["requires-python"], ">=3.12")
        self.assertEqual(data["project"]["scripts"]["brain"], "core.scripts.cli:main")

    def test_help_and_version_work_via_script_and_module(self):
        res_script = self._run_cli_subproc("--help", as_module=False)
        self.assertEqual(res_script.returncode, 0, res_script.stderr)
        for name in self.EXPECTED_SUBCOMMANDS:
            self.assertIn(name, res_script.stdout)

        ver = self._run_cli_subproc("--version", as_module=True)
        self.assertEqual(ver.returncode, 0, ver.stderr)
        self.assertIn("0.2.0", ver.stdout)

    def test_search_accepts_vault_before_or_after_subcommand(self):
        first = self._run_cli_inproc("--vault", str(self.vault), "search", "odeme ucret")
        self.assertEqual(first.returncode, 0, first.stderr)
        data1 = json.loads(first.stdout)
        self.assertEqual(data1["results"][0]["path"], "projects/demo/compiled/billing.md")
        self.assertEqual(data1["results"][0]["freshness"]["state"], "no_tracked_source_change_detected")

        second = self._run_cli_inproc("search", "--vault", str(self.vault), "IADE", "--no-freshness")
        self.assertEqual(second.returncode, 0, second.stderr)
        data2 = json.loads(second.stdout)
        self.assertEqual(data2["results"][0]["freshness"], {"state": "skipped"})

    def test_brief_combines_matches_stale_warnings_and_savepoint_fallback(self):
        (self.repo / "src/billing.py").write_text("RATE = 2\n", encoding="utf-8")
        res = self._run_cli_inproc("--vault", str(self.vault), "brief", "ucret", "--repo", "demo")
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["matches"][0]["path"], "projects/demo/compiled/billing.md")
        self.assertEqual(len(payload["stale_warnings"]), 1)
        self.assertEqual(payload["stale_warnings"][0]["state"], "review_needed")
        self.assertIsNotNone(payload["savepoint"])

        text_res = self._run_cli_inproc("brief", "--vault", str(self.vault), "ucret", "--repo", "demo", "--text")
        self.assertEqual(text_res.returncode, 0, text_res.stderr)
        self.assertIn("Matching notes", text_res.stdout)
        self.assertIn("Stale or unverifiable warnings", text_res.stdout)

        no_query = self._run_cli_inproc("brief", "--vault", str(self.vault), "--repo", "demo")
        self.assertEqual(no_query.returncode, 0, no_query.stderr)
        nq_payload = json.loads(no_query.stdout)
        self.assertEqual(nq_payload["match_mode"], "recent")
        self.assertEqual(
            [m["path"] for m in nq_payload["matches"]],
            ["projects/demo/demo.md", "projects/demo/compiled/billing.md", "projects/demo/notes/memo.md"],
        )
        self.assertEqual(nq_payload["stale_warnings"][0]["path"], "projects/demo/compiled/billing.md")

    def test_read_projects_status_and_check_including_directory_and_v2_machines(self):
        read_res = self._run_cli_inproc(
            "read", "--vault", str(self.vault), "projects/demo/compiled/billing.md", "--max-chars", "25"
        )
        self.assertEqual(read_res.returncode, 0, read_res.stderr)
        read_data = json.loads(read_res.stdout)
        self.assertEqual(len(read_data["content"]), 25)
        self.assertTrue(read_data["truncated"])

        raw_res = self._run_cli_inproc("read", "--vault", str(self.vault), "projects/demo/notes/memo.md", "--raw")
        self.assertEqual(raw_res.returncode, 0, raw_res.stderr)
        self.assertIn("Backlog note.", raw_res.stdout)

        escape = self._run_cli_inproc("read", "--vault", str(self.vault), "../outside.md")
        self.assertEqual(escape.returncode, 2)

        # --config accepting a vault directory (#256 #11)
        proj_res = self._run_cli_inproc("--config", str(self.vault), "projects", "--check-freshness")
        self.assertEqual(proj_res.returncode, 0, proj_res.stderr)
        proj_data = json.loads(proj_res.stdout)
        self.assertTrue(proj_data["configured"])
        self.assertEqual(proj_data["projects"][0]["compiled"], 1)
        self.assertEqual(proj_data["projects"][0]["written"], 1)
        self.assertEqual(proj_data["projects"][0]["fresh"], 1)
        self.assertIn("wisdom", proj_data)

        status_res = self._run_cli_inproc("status", "--vault", str(self.vault))
        self.assertEqual(status_res.returncode, 0, status_res.stderr)
        st_payload = json.loads(status_res.stdout)
        self.assertTrue(st_payload["configured"])
        self.assertIn("wisdom", st_payload)

        fresh_chk = self._run_cli_inproc("check", str(self.vault), "--repo", "demo")
        self.assertEqual(fresh_chk.returncode, 0, fresh_chk.stderr)
        (self.repo / "src/billing.py").write_text("RATE = 9\n", encoding="utf-8")
        stale_chk = self._run_cli_inproc("check", "--vault", str(self.vault), "--repo", "demo")
        self.assertEqual(stale_chk.returncode, 1, stale_chk.stderr)

    def test_zero_flag_discovery_from_mapped_repo_cwd_and_v2_check_machines(self):
        ind_vault = self.root / "ind-vault"
        shutil.move(str(self.vault), str(ind_vault))
        (ind_vault / "vault.toml").unlink()
        (ind_vault / "brain.toml").write_text(
            'schema_version = 2\n\n[vault]\nname = "Ind Vault"\nid = "ind"\n\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n\n'
            '[repos.demo]\ndescription = "Demo service"\n',
            encoding="utf-8",
        )
        (ind_vault / "projects" / "demo" / "savepoints" / "2026-12-07-work.md").write_text(
            f"---\ntype: savepoint\ntitle: Billing pause\nrepo: demo\nbranch: main\nhead: {self.commit}\nmode: pause\n---\n\nPaused.\n",
            encoding="utf-8",
        )
        fake_home = self.root / "fake-home"
        machines = fake_home / ".config" / "uzime-brain" / "machines.toml"
        machines.parent.mkdir(parents=True)
        machines.write_text(
            f'schema_version = 1\ndefault_vault = {json.dumps(ind_vault.as_posix())}\n\n'
            f'[vaults.ind]\npath = {json.dumps(ind_vault.as_posix())}\n\n'
            f'[repos.demo]\npath = {json.dumps(self.repo.as_posix())}\n',
            encoding="utf-8",
        )

        # brain check brain.toml --machines ... --projects ... (#256 #2)
        chk_v2 = self._run_cli_inproc(
            "check",
            str(ind_vault / "brain.toml"),
            "--machines",
            str(machines),
            "--projects",
            str(ind_vault / "projects"),
        )
        self.assertEqual(chk_v2.returncode, 0, chk_v2.stderr)
        self.assertEqual(json.loads(chk_v2.stdout)["results"][0]["state"], "no_tracked_source_change_detected")

        # Mutate billing.py and run zero-flag CLI commands from inside self.repo with temporary HOME
        (self.repo / "src/billing.py").write_text("RATE = 42\n", encoding="utf-8")
        sub_env = {k: v for k, v in os.environ.items() if not k.startswith("UZIME_BRAIN_")}
        sub_env["HOME"] = str(fake_home)
        sub_env["USERPROFILE"] = str(fake_home)

        s_res = self._run_cli_subproc("search", "iade", cwd=self.repo, env=sub_env)
        self.assertEqual(s_res.returncode, 0, s_res.stderr)
        s_data = json.loads(s_res.stdout)
        self.assertEqual(Path(s_data["vault"]), ind_vault)
        self.assertEqual(s_data["results"][0]["freshness"]["state"], "review_needed")

        b_res = self._run_cli_inproc("brief", cwd=self.repo, env={"HOME": str(fake_home), "USERPROFILE": str(fake_home)})
        self.assertEqual(b_res.returncode, 0, b_res.stderr)
        b_data = json.loads(b_res.stdout)
        self.assertEqual(b_data["repo"], "demo")
        self.assertTrue(b_data["matches"])
        self.assertEqual(b_data["stale_warnings"][0]["state"], "review_needed")
        self.assertEqual(b_data["savepoint"]["storage_mode"], "vault")
        self.assertEqual(b_data["savepoint"]["repo_id"], "demo")

        bq_res = self._run_cli_inproc("brief", "ucret", cwd=self.repo, env={"HOME": str(fake_home), "USERPROFILE": str(fake_home)})
        self.assertEqual(bq_res.returncode, 0, bq_res.stderr)
        bq_data = json.loads(bq_res.stdout)
        self.assertEqual(bq_data["savepoint"]["storage_mode"], "vault")
        self.assertEqual(bq_data["stale_warnings"][0]["state"], "review_needed")

        st_res = self._run_cli_inproc("status", cwd=self.repo, env={"HOME": str(fake_home), "USERPROFILE": str(fake_home)})
        self.assertEqual(st_res.returncode, 0, st_res.stderr)
        st_data = json.loads(st_res.stdout)
        self.assertEqual(st_data["savepoint"]["repo_id"], "demo")

        sp_res = self._run_cli_inproc("savepoint", "status", ".", "--json", cwd=self.repo, env={"HOME": str(fake_home), "USERPROFILE": str(fake_home)})
        self.assertEqual(sp_res.returncode, 0, sp_res.stderr)
        self.assertEqual(json.loads(sp_res.stdout)["storage_mode"], "vault")

    def test_18_script_passthrough_routing_and_global_forwarding(self):
        detect = self._run_cli_inproc("setup", "detect")
        self.assertEqual(detect.returncode, 0, detect.stderr)
        self.assertIn("checks", json.loads(detect.stdout))

        links = self._run_cli_inproc("--vault", str(self.vault), "links")
        self.assertEqual(links.returncode, 0, links.stderr)

        cfg_res = self._run_cli_inproc("--vault", str(self.vault), "config")
        self.assertEqual(cfg_res.returncode, 0, cfg_res.stderr)
        self.assertEqual(json.loads(cfg_res.stdout)["status"], "valid")

        lint_res = self._run_cli_inproc("--vault", str(self.vault), "lint")
        self.assertEqual(lint_res.returncode, 0, lint_res.stderr)
        self.assertEqual(json.loads(lint_res.stdout)["findings"], [])

        rev_res = self._run_cli_inproc("--vault", str(self.vault), "review", "--json-queue")
        self.assertEqual(rev_res.returncode, 0, rev_res.stderr)
        self.assertEqual(json.loads(rev_res.stdout)["checked"], 1)

        idx_res = self._run_cli_inproc("--vault", str(self.vault), "index")
        self.assertEqual(idx_res.returncode, 0, idx_res.stderr)
        self.assertTrue((self.vault / "Projects.md").is_file())

        pick_res = self._run_cli_inproc("--vault", str(self.vault), "pick", "list")
        self.assertEqual(pick_res.returncode, 0, pick_res.stderr)

        rules_res = self._run_cli_inproc("rules", "list")
        self.assertEqual(rules_res.returncode, 0, rules_res.stderr)
        self.assertIn("rules", json.loads(rules_res.stdout))

        for cmd in ("refresh", "savepoint", "migrate", "workspace", "install", "demo"):
            help_res = self._run_cli_inproc(cmd, "--help")
            self.assertEqual(help_res.returncode, 0, f"{cmd} --help failed: {help_res.stderr}")

        # NEVER forward --machines to setup scaffold (#256 #3)
        bad_scaffold = self._run_cli_inproc(
            "--machines", str(self.root / "m.toml"), "setup", "scaffold", "--vault", str(self.vault)
        )
        self.assertEqual(bad_scaffold.returncode, 2)
        self.assertIn("--machines", bad_scaffold.stderr)

    def test_format_brief_text_reads_nested_git_savepoint_schema(self):
        rendered = cli_mod._format_brief_text(
            {
                "vault": str(self.vault),
                "query": "ucret",
                "match_mode": "and",
                "matches": [],
                "stale_warnings": [],
                "savepoint": {
                    "git": {"branch": "feat/demo", "head_short": "8127186", "head": "8127186" + "0" * 33},
                    "mismatches": ["branch differs"],
                },
            }
        )
        self.assertIn("Branch `feat/demo` at `8127186`", rendered)
        self.assertIn("mismatch: branch differs", rendered)

    def test_passthrough_forwards_supported_globals_and_rejects_unsupported(self):
        captured_argv = []
        fake_sp = types.ModuleType("savepoint")

        def fake_sp_main():
            captured_argv.append(list(sys.argv))
            return 0

        fake_sp.main = fake_sp_main
        machines = self.root / "machines.toml"
        with mock.patch.dict(sys.modules, {"savepoint": fake_sp}):
            rc = cli_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--machines",
                    str(machines),
                    "savepoint",
                    "status",
                    str(self.repo),
                    "--brief",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertEqual(
            captured_argv[0],
            [
                "savepoint.py",
                "status",
                str(self.repo),
                "--brief",
                "--vault",
                str(self.vault),
                "--machines",
                str(machines),
            ],
        )

        bad = self._run_cli_inproc("--vault", str(self.vault), "demo", str(self.root / "sandbox"))
        self.assertEqual(bad.returncode, 2)
        self.assertIn("--vault", bad.stderr)
        bad_sp = self._run_cli_inproc("--vault", str(self.vault), "savepoint", "init-local", str(self.repo))
        self.assertEqual(bad_sp.returncode, 2)
        self.assertIn("--vault", bad_sp.stderr)
        bad_links = self._run_cli_inproc("--vault", str(self.vault), "links", str(self.vault))
        self.assertEqual(bad_links.returncode, 2)
        self.assertIn("--vault", bad_links.stderr)

    def test_security_boundaries_trailing_passthrough_globals_setup_default_vault_and_brief_project_error(self):
        # 1) Broken --config NEVER exposes parent directory; empty/whitespace --vault/--config/--machines rejected
        leak_parent = self.root / "home_leak_dir"
        leak_parent.mkdir()
        (leak_parent / "leak.md").write_text("# TopSecretParentToken\n", encoding="utf-8")
        bad_cfg = self._run_cli_inproc("--config", str(leak_parent / "typo.toml"), "search", "TopSecretParentToken", "--no-freshness")
        self.assertEqual(bad_cfg.returncode, 2)
        self.assertNotIn("TopSecretParentToken", bad_cfg.stdout)

        for bad_args in (
            ("--vault", "", "status"),
            ("--config", "   ", "status"),
            ("--machines", "", "status"),
            ("status", "--vault", ""),
            ("lint", "--vault", ""),
        ):
            with self.subTest(bad_args=bad_args):
                res = self._run_cli_inproc(*bad_args)
                self.assertEqual(res.returncode, 2)

        ws_env_res = self._run_cli_inproc("status", env={"UZIME_BRAIN_VAULT": "   "})
        self.assertEqual(ws_env_res.returncode, 2)

        # --vault <dir>/vault.toml (file path) works cleanly
        toml_vault_res = self._run_cli_inproc("--vault", str(self.vault / "vault.toml"), "status")
        self.assertEqual(toml_vault_res.returncode, 0, toml_vault_res.stderr)
        self.assertTrue(json.loads(toml_vault_res.stdout)["configured"])

        # 2) Trailing --vault / --config / --machines AFTER passthrough subcommands
        for trailing_cmd in (
            ("lint", "--vault", str(self.vault)),
            ("index", "--vault", str(self.vault)),
            ("review", "--json-queue", "--vault", str(self.vault)),
            ("pick", "list", "--vault", str(self.vault)),
            ("config", "--vault", str(self.vault)),
            ("links", "--vault", str(self.vault)),
            ("refresh", "projects/demo/compiled/billing.md", "--inspected", "src/billing.py", "--vault", str(self.vault)),
        ):
            with self.subTest(trailing_cmd=trailing_cmd):
                t_res = self._run_cli_inproc(*trailing_cmd)
                self.assertEqual(t_res.returncode, 0, f"{trailing_cmd}: {t_res.stderr}")

        mig_repo = self.repos_root / "mig"
        shutil.copytree(self._tpl_repo, mig_repo)
        (self.vault / "vault.toml").write_text(
            (self.vault / "vault.toml").read_text(encoding="utf-8") + '\n[repos.mig]\npath = "mig"\n',
            encoding="utf-8",
        )
        obs_src = self.root / "obsidian_src"
        obs_src.mkdir()
        (obs_src / "Note.md").write_text("---\ntitle: Note\n---\n\nBody.\n", encoding="utf-8")
        mig_res = self._run_cli_inproc("migrate", str(obs_src), "--repo", "mig", "--card", "Note.md", "--vault", str(self.vault))
        self.assertEqual(mig_res.returncode, 0, mig_res.stderr)

        # 3) brain setup scaffold / bootstrap auto-supply resolved default_vault (and machines for bootstrap)
        v2_vault = self.root / "v2-auto-vault"
        v2_vault.mkdir()
        (v2_vault / "brain.toml").write_text(
            'schema_version = 2\n\n[vault]\nname = "AutoV2"\nid = "autov2"\n\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n',
            encoding="utf-8",
        )
        fake_home = self.root / "setup-home"
        machines = fake_home / ".config/uzime-brain/machines.toml"
        machines.parent.mkdir(parents=True)
        machines.write_text(
            f'schema_version = 1\ndefault_vault = {json.dumps(v2_vault.as_posix())}\n\n'
            f'[vaults.autov2]\npath = {json.dumps(v2_vault.as_posix())}\n',
            encoding="utf-8",
        )
        captured_setup = []
        fake_setup = types.ModuleType("setup")
        fake_setup.main = lambda: (captured_setup.append(list(sys.argv)), 0)[1]
        clean_env = {
            "HOME": str(fake_home),
            "USERPROFILE": str(fake_home),
            "UZIME_BRAIN_VAULT": "",
            "UZIME_BRAIN_CONFIG": "",
            "UZIME_BRAIN_MACHINES": "",
        }
        with tempfile.TemporaryDirectory() as ext_tmp:
            outside_cwd = Path(ext_tmp).resolve()
            with mock.patch.dict(sys.modules, {"setup": fake_setup}):
                sc_res = self._run_cli_inproc("setup", "scaffold", cwd=outside_cwd, env={**clean_env, "UZIME_BRAIN_MACHINES": str(machines)})
                bs_res = self._run_cli_inproc("setup", "bootstrap", "--with-mcp", cwd=outside_cwd, env={**clean_env, "UZIME_BRAIN_MACHINES": str(machines)})
            self.assertEqual(sc_res.returncode, 0, sc_res.stderr)
            self.assertEqual(bs_res.returncode, 0, bs_res.stderr)
            self.assertEqual(captured_setup[0], ["setup.py", "scaffold", "--vault", str(v2_vault)])
            self.assertEqual(
                captured_setup[1],
                ["setup.py", "bootstrap", "--with-mcp", "--vault", str(v2_vault), "--machines", str(machines.resolve())],
            )

            # 4) Explicit --project failure on brain brief exits rc=2, and queryless brief excludes templates/ & example/
            (self.vault / "templates").mkdir()
            (self.vault / "templates/Area note.md").write_text("# Template Boilerplate\n", encoding="utf-8")
            (self.vault / "example/shelf").mkdir(parents=True)
            (self.vault / "example/shelf/shelf.md").write_text("# Example Shelf\n", encoding="utf-8")

            bad_brief_proj = self._run_cli_inproc("brief", "--vault", str(self.vault), "--project", str(self.root / "nonexistent-proj"))
            self.assertEqual(bad_brief_proj.returncode, 2)
            self.assertIn("Error:", bad_brief_proj.stderr)

            clean_brief = self._run_cli_inproc("brief", "--vault", str(self.vault), cwd=outside_cwd)
            self.assertEqual(clean_brief.returncode, 0, clean_brief.stderr)
            brief_paths = [m["path"] for m in json.loads(clean_brief.stdout)["matches"]]
            self.assertTrue(all(not p.startswith(("templates/", "example/")) for p in brief_paths), brief_paths)

    def _isolated_env(self, subdir: str = "isolated-home") -> dict[str, str]:
        fake_home = self.root / subdir
        fake_home.mkdir(parents=True, exist_ok=True)
        machines = fake_home / ".config" / "uzime-brain" / "machines.toml"
        return {
            "HOME": str(fake_home),
            "USERPROFILE": str(fake_home),
            "UZIME_BRAIN_VAULT": "",
            "UZIME_BRAIN_CONFIG": "",
            "UZIME_BRAIN_MACHINES": str(machines) if machines.exists() else "",
        }

    def test_help_savepoint_describes_real_subcommands_without_plan(self):
        sub_env = {k: v for k, v in os.environ.items() if not k.startswith("UZIME_BRAIN_")}
        sub_env.update(self._isolated_env("help-home"))
        res = self._run_cli_subproc("--help", env=sub_env)
        self.assertEqual(res.returncode, 0, res.stderr)
        norm_help = " ".join(res.stdout.split())
        self.assertNotIn("Inspect, plan, or initialize", norm_help)
        self.assertIn(
            "Inspect status, draft paths, or initialize local savepoints (status, draft-path, init-local)",
            norm_help,
        )

    def test_brief_text_shows_no_savepoint_recorded_and_affected_paths(self):
        (self.repo / "src/billing.py").write_text("RATE = 2\n", encoding="utf-8", newline="\n")
        res = self._run_cli_inproc(
            "brief", "--vault", str(self.vault), "ucret", "--repo", "demo", "--text",
            env=self._isolated_env("brief-no-sp-home"),
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("## Latest savepoint", res.stdout)
        self.assertIn("- (no savepoint recorded yet)", res.stdout)
        self.assertIn(f"Branch `main` at `{self.commit[:7]}`", res.stdout)
        self.assertIn("## Stale or unverifiable warnings", res.stdout)
        self.assertIn("[src/billing.py]", res.stdout)

        multi_rendered = cli_mod._format_brief_text(
            {
                "vault": str(self.vault),
                "query": None,
                "match_mode": "recent",
                "matches": [],
                "stale_warnings": [
                    {
                        "path": "projects/demo/compiled/refund.md",
                        "state": "review_needed",
                        "reasons": ["declared sources changed"],
                        "affected_paths": [
                            {"path": "src/refund.py", "changes": ["unstaged"]},
                            {"repo": "checkout-web", "path": "src/cart.ts", "changes": ["committed"]},
                        ],
                    },
                    {
                        "path": "projects/demo/compiled/unmapped.md",
                        "state": "cannot_verify",
                        "reasons": ["repo unmapped"],
                        "affected_paths": [],
                    },
                ],
                "savepoint": None,
            }
        )
        self.assertIn("[src/refund.py, checkout-web:src/cart.ts]", multi_rendered)
        self.assertNotIn("[]", multi_rendered)

    def test_brief_text_shows_latest_savepoint_filename_mode_and_next_goal(self):
        sp_dir = self.vault / "projects" / "demo" / "savepoints"
        (sp_dir / "2026-12-08-handoff.md").write_text(
            "---\n"
            "type: savepoint\n"
            "title: Refund handoff\n"
            "repo: demo\n"
            "branch: main\n"
            f"head: {self.commit}\n"
            "mode: next\n"
            "created: 2026-12-08T10:00:00Z\n"
            'next_goal: "Verify partial refund rounding"\n'
            "---\n\n"
            "Handoff details.\n",
            encoding="utf-8",
            newline="\n",
        )
        env = self._isolated_env("brief-sp-home")
        res = self._run_cli_inproc("brief", "--vault", str(self.vault), "ucret", "--repo", "demo", "--text", env=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("(no savepoint recorded yet)", res.stdout)
        self.assertIn("2026-12-08-handoff.md", res.stdout)
        self.assertIn("projects/demo/savepoints/2026-12-08-handoff.md", res.stdout)
        self.assertIn("mode: `next`", res.stdout)
        self.assertIn("Verify partial refund rounding", res.stdout)

        (sp_dir / "2026-12-09-paused.md").write_text(
            "---\n"
            "type: savepoint\n"
            "title: Billing pause\n"
            "repo: demo\n"
            "branch: main\n"
            f"head: {self.commit}\n"
            "mode: pause\n"
            "created: 2026-12-09T10:00:00Z\n"
            "---\n\n"
            "Paused.\n",
            encoding="utf-8",
            newline="\n",
        )
        pause_res = self._run_cli_inproc("brief", "--vault", str(self.vault), "ucret", "--repo", "demo", "--text", env=env)
        self.assertEqual(pause_res.returncode, 0, pause_res.stderr)
        self.assertIn("2026-12-09-paused.md", pause_res.stdout)
        self.assertIn("mode: `pause`", pause_res.stdout)
        self.assertNotIn("Next goal:", pause_res.stdout)

    def test_zero_dep_missing_yaml_and_markdown_it_emit_clean_actionable_error_without_traceback(self):
        sub_env = {k: v for k, v in os.environ.items() if not k.startswith("UZIME_BRAIN_")}
        sub_env.update(self._isolated_env("zero-dep-home"))

        def _run_zero_dep(*cli_args: str) -> subprocess.CompletedProcess:
            script = (
                "import sys\n"
                f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
                "sys.modules['yaml'] = None\n"
                "sys.modules['markdown_it'] = None\n"
                "import cli\n"
                f"sys.exit(cli.main({list(cli_args)!r}))\n"
            )
            return subprocess.run(
                [sys.executable, "-B", "-c", script],
                cwd=str(self.root),
                env=sub_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )

        for args in (
            ("lint", "--help"),
            ("links", "--help"),
            ("check", str(self.vault), "--projects", str(self.vault / "projects")),
        ):
            with self.subTest(args=args):
                res = _run_zero_dep(*args)
                self.assertEqual(res.returncode, 2, f"{args}: stdout={res.stdout!r} stderr={res.stderr!r}")
                self.assertNotIn("Traceback", res.stderr)
                self.assertNotIn("Traceback", res.stdout)
                self.assertIn("requirements.txt", res.stderr)
                self.assertIn("pip install -r requirements.txt", res.stderr)

        json_res = _run_zero_dep("lint", "--json")
        self.assertEqual(json_res.returncode, 2, json_res.stderr)
        self.assertNotIn("Traceback", json_res.stderr)
        json_payload = json.loads(json_res.stdout)
        self.assertIn("requirements.txt", json_payload["error"])

        # Unrelated internal ModuleNotFoundError is never swallowed
        with mock.patch.object(cli_mod.importlib, "import_module", side_effect=ModuleNotFoundError("No module named 'internal_bug'", name="internal_bug")):
            with self.assertRaises(ModuleNotFoundError):
                cli_mod._dispatch_script("lint", ["--help"])

    def test_mcp_stderr_reconfigures_utf8_under_cp1252_while_keeping_binary_stdout(self):
        sub_env = {k: v for k, v in os.environ.items() if not k.startswith("UZIME_BRAIN_")}
        sub_env.update(self._isolated_env("mcp-utf8-home"))
        sub_env["PYTHONUTF8"] = "0"
        sub_env["PYTHONIOENCODING"] = "cp1252"
        missing_turkish_vault = self.root / "Çağrı-Şirket-İğne"
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "mcp.py"), "--vault", str(missing_turkish_vault)],
            cwd=str(self.root),
            env=sub_env,
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, b"")
        stderr_utf8 = proc.stderr.decode("utf-8")
        self.assertIn("Çağrı-Şirket-İğne", stderr_utf8)


if __name__ == "__main__":
    unittest.main()
