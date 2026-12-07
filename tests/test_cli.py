import json
import os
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
    _git(repo, "init")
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

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repos_root = self.root / "repos"
        self.repo = self.repos_root / "demo"
        self.commit = _init_repo(self.repo, {"src/billing.py": "RATE = 1\n"})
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

    def _run_cli(self, *args: str, as_module: bool = False) -> subprocess.CompletedProcess:
        cmd = (
            [sys.executable, "-B", "-m", "core.scripts.cli", *args]
            if as_module
            else [sys.executable, "-B", str(CLI), *args]
        )
        return subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")

    def test_pyproject_metadata_and_console_script(self):
        with (ROOT / "pyproject.toml").open("rb") as stream:
            data = tomllib.load(stream)
        self.assertEqual(data["project"]["name"], "uzime-brain")
        self.assertEqual(data["project"]["version"], "0.2.0")
        self.assertEqual(data["project"]["requires-python"], ">=3.11")
        self.assertEqual(data["project"]["scripts"]["brain"], "core.scripts.cli:main")

    def test_help_and_version_work_via_script_and_module(self):
        for as_module in (False, True):
            with self.subTest(as_module=as_module):
                res = self._run_cli("--help", as_module=as_module)
                self.assertEqual(res.returncode, 0, res.stderr)
                for name in self.EXPECTED_SUBCOMMANDS:
                    self.assertIn(name, res.stdout)
        ver = self._run_cli("--version")
        self.assertEqual(ver.returncode, 0)
        self.assertIn("0.2.0", ver.stdout)

    def test_search_accepts_vault_before_or_after_subcommand(self):
        first = self._run_cli("--vault", str(self.vault), "search", "odeme ucret")
        self.assertEqual(first.returncode, 0, first.stderr)
        data1 = json.loads(first.stdout)
        self.assertEqual(data1["results"][0]["path"], "projects/demo/compiled/billing.md")
        self.assertEqual(data1["results"][0]["freshness"]["state"], "no_tracked_source_change_detected")

        second = self._run_cli("search", "--vault", str(self.vault), "IADE", "--no-freshness")
        self.assertEqual(second.returncode, 0, second.stderr)
        data2 = json.loads(second.stdout)
        self.assertEqual(data2["results"][0]["freshness"], {"state": "skipped"})

    def test_brief_combines_matches_stale_warnings_and_savepoint_fallback(self):
        (self.repo / "src/billing.py").write_text("RATE = 2\n", encoding="utf-8")
        res = self._run_cli("--vault", str(self.vault), "brief", "ucret", "--repo", "demo")
        self.assertEqual(res.returncode, 0, res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["matches"][0]["path"], "projects/demo/compiled/billing.md")
        self.assertEqual(len(payload["stale_warnings"]), 1)
        self.assertEqual(payload["stale_warnings"][0]["state"], "review_needed")
        self.assertIsNotNone(payload["savepoint"])

        text_res = self._run_cli("brief", "--vault", str(self.vault), "ucret", "--repo", "demo", "--text")
        self.assertEqual(text_res.returncode, 0, text_res.stderr)
        self.assertIn("Matching notes", text_res.stdout)
        self.assertIn("Stale or unverifiable warnings", text_res.stdout)

        no_query = self._run_cli("brief", "--vault", str(self.vault), "--repo", "demo")
        self.assertEqual(no_query.returncode, 0, no_query.stderr)
        nq_payload = json.loads(no_query.stdout)
        self.assertEqual(nq_payload["matches"], [])
        self.assertEqual(nq_payload["stale_warnings"][0]["path"], "projects/demo/compiled/billing.md")

    def test_read_projects_status_and_check(self):
        read_res = self._run_cli(
            "read", "--vault", str(self.vault), "projects/demo/compiled/billing.md", "--max-chars", "25"
        )
        self.assertEqual(read_res.returncode, 0, read_res.stderr)
        read_data = json.loads(read_res.stdout)
        self.assertEqual(len(read_data["content"]), 25)
        self.assertTrue(read_data["truncated"])

        raw_res = self._run_cli("read", "--vault", str(self.vault), "projects/demo/notes/memo.md", "--raw")
        self.assertEqual(raw_res.returncode, 0, raw_res.stderr)
        self.assertIn("Backlog note.", raw_res.stdout)

        escape = self._run_cli("read", "--vault", str(self.vault), "../outside.md")
        self.assertEqual(escape.returncode, 2)

        proj_res = self._run_cli("projects", "--vault", str(self.vault), "--check-freshness")
        self.assertEqual(proj_res.returncode, 0, proj_res.stderr)
        proj_data = json.loads(proj_res.stdout)
        self.assertEqual(proj_data["projects"][0]["compiled"], 1)
        self.assertEqual(proj_data["projects"][0]["written"], 1)
        self.assertEqual(proj_data["projects"][0]["fresh"], 1)

        status_res = self._run_cli("status", "--vault", str(self.vault))
        self.assertEqual(status_res.returncode, 0, status_res.stderr)
        self.assertTrue(json.loads(status_res.stdout)["configured"])

        fresh_chk = self._run_cli("check", "--vault", str(self.vault), "--repo", "demo")
        self.assertEqual(fresh_chk.returncode, 0, fresh_chk.stderr)
        (self.repo / "src/billing.py").write_text("RATE = 9\n", encoding="utf-8")
        stale_chk = self._run_cli("check", "--vault", str(self.vault), "--repo", "demo")
        self.assertEqual(stale_chk.returncode, 1, stale_chk.stderr)

    def test_passthrough_subcommands(self):
        detect = self._run_cli("setup", "detect")
        self.assertEqual(detect.returncode, 0, detect.stderr)
        self.assertIn("checks", json.loads(detect.stdout))

        links = self._run_cli("--vault", str(self.vault), "links")
        self.assertEqual(links.returncode, 0, links.stderr)

        refresh_help = self._run_cli("refresh", "--help")
        self.assertEqual(refresh_help.returncode, 0, refresh_help.stderr)
        self.assertIn("--inspected", refresh_help.stdout)

        sp_help = self._run_cli("savepoint", "--help")
        if not (ROOT / "core" / "scripts" / "savepoint.py").is_file():
            self.assertEqual(sp_help.returncode, 2)
            self.assertIn("savepoint.py", sp_help.stderr)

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

        # Unsupported global flag on passthrough command must error instead of silently dropping
        bad = self._run_cli("--vault", str(self.vault), "demo", str(self.root / "sandbox"))
        self.assertEqual(bad.returncode, 2)
        self.assertIn("--vault", bad.stderr)
        bad_sp = self._run_cli("--vault", str(self.vault), "savepoint", "init-local", str(self.repo))
        self.assertEqual(bad_sp.returncode, 2)
        self.assertIn("--vault", bad_sp.stderr)
        bad_links = self._run_cli("--vault", str(self.vault), "links", str(self.vault))
        self.assertEqual(bad_links.returncode, 2)
        self.assertIn("--vault", bad_links.stderr)


if __name__ == "__main__":
    unittest.main()
