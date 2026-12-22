import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import mcp  # noqa: E402
from _platform import skip_without_symlinks  # noqa: E402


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


def _encode_messages(messages: list[dict | bytes]) -> bytes:
    chunks = []
    for item in messages:
        if isinstance(item, bytes):
            chunks.append(item)
        else:
            chunks.append(json.dumps(item, ensure_ascii=False).encode("utf-8") + b"\n")
    return b"".join(chunks)


class McpSubprocessStdioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tpl_dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tpl_dir.cleanup)
        cls._tpl_repo = Path(cls._tpl_dir.name).resolve() / "demo"
        cls._tpl_commit = _init_repo(cls._tpl_repo, {"src/auth.py": "print('ok')\n"})
        cls._tpl_peer = Path(cls._tpl_dir.name).resolve() / "peer"
        cls._tpl_peer_commit = _init_repo(cls._tpl_peer, {"src/peer.py": "PEER = 1\n"})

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
            "---\ntitle: Demo\ntype: project\nrepo: demo\nsource_paths: []\n---\n\n# Demo Project\n",
            encoding="utf-8",
        )
        (proj / "compiled" / "auth.md").write_text(
            f"---\ntitle: Şifre Doğrulama\ntype: compiled\nrepo: demo\n"
            f"source_paths:\n  - src/auth.py\nsource_commit: {self.commit}\nverified_on: 2026-03-01\n---\n\n"
            "İade ve şifre kontrolü burada yapılır.\nLine two with extra characters for pagination test.\n",
            encoding="utf-8",
            newline="\r\n",
        )
        (proj / "notes" / "ideas.md").write_text(
            "---\ntitle: Ideas\ntype: written\nrepo: demo\n---\n\nPersonal scratch note.\n",
            encoding="utf-8",
        )
        (proj / "savepoints" / "2026-03-01-auth.md").write_text(
            "---\ntitle: Paused auth\ntype: savepoint\nrepo: demo\n---\n\nNext: add tests.\n",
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
        self.outside = self.root / "secret.md"
        self.outside.write_text("TOP SECRET", encoding="utf-8")

    def _run_session(self, messages: list[dict | bytes]) -> tuple[bytes, bytes, list[dict]]:
        proc = subprocess.Popen(
            [sys.executable, "-B", str(SCRIPTS / "mcp.py"), "--vault", str(self.vault)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        raw_out, raw_err = proc.communicate(_encode_messages(messages), timeout=20)
        self.assertEqual(proc.returncode, 0, raw_err.decode("utf-8", errors="replace"))
        self.assertNotIn(b"\r\n", raw_out, "CRLF leaked into MCP stdio stdout framing")
        lines = [line for line in raw_out.split(b"\n") if line]
        frames = [json.loads(line.decode("utf-8")) for line in lines]
        return raw_out, raw_err, frames

    def test_handshake_notifications_tools_list_and_framing(self):
        _, _, frames = self._run_session(
            [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "method": "notifications/custom", "params": {"x": 1}},
                {"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                {"jsonrpc": "2.0", "id": 3, "method": "ping"},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/list"},
            ]
        )
        self.assertEqual([f["id"] for f in frames], [1, 2, 3, 4])

        init1 = frames[0]["result"]
        self.assertEqual(init1["protocolVersion"], "2025-03-26")
        self.assertEqual(init1["serverInfo"], {"name": "uzime-brain", "version": "0.2.0"})
        self.assertEqual(init1["capabilities"], {"tools": {}})
        self.assertNotIn("resources", init1["capabilities"])

        self.assertEqual(frames[1]["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(frames[2]["result"], {})

        tools = frames[3]["result"]["tools"]
        self.assertEqual(len(tools), 5)
        self.assertEqual(
            [t["name"] for t in tools],
            [
                "brain_search",
                "brain_projects",
                "brain_read_note",
                "brain_check_sources",
                "brain_savepoint_status",
            ],
        )
        for tool in tools:
            self.assertEqual(
                tool["annotations"],
                {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
                tool["name"],
            )

    def test_all_five_tools_and_error_recovery_over_stdio(self):
        _, _, frames = self._run_session(
            [
                b"{broken json\n",
                {"jsonrpc": "2.0", "id": 1, "method": "unknown/method"},
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "brain_search", "arguments": {"query": "sifre iade"}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "brain_projects", "arguments": {"check_freshness": True}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "brain_read_note",
                        "arguments": {"path": "projects/demo/compiled/auth.md", "offset": 0, "max_chars": 40},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "brain_read_note",
                        "arguments": {"path": "../secret.md"},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {
                        "name": "brain_read_note",
                        "arguments": {"path": str(self.outside)},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {
                        "name": "brain_check_sources",
                        "arguments": {"notes": ["projects/demo/compiled/auth.md"]},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "tools/call",
                    "params": {
                        "name": "brain_check_sources",
                        "arguments": {"notes": ["../secret.md"]},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "tools/call",
                    "params": {
                        "name": "brain_savepoint_status",
                        "arguments": {"project": "demo", "brief": True},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {"name": "nonexistent_tool", "arguments": {}},
                },
                {"jsonrpc": "2.0", "id": 11, "method": "ping"},
            ]
        )
        self.assertEqual(frames[0]["error"]["code"], -32700)
        self.assertEqual(frames[1]["error"]["code"], -32601)

        search_res = frames[2]["result"]
        self.assertFalse(search_res["isError"])
        search_payload = json.loads(search_res["content"][0]["text"])
        self.assertEqual(search_payload["results"][0]["path"], "projects/demo/compiled/auth.md")
        self.assertEqual(
            search_payload["results"][0]["freshness"]["state"],
            "no_tracked_source_change_detected",
        )

        proj_payload = json.loads(frames[3]["result"]["content"][0]["text"])
        self.assertEqual(len(proj_payload["projects"]), 1)
        demo_row = proj_payload["projects"][0]
        self.assertEqual(demo_row["compiled"], 1)
        self.assertEqual(demo_row["written"], 1)
        self.assertEqual(demo_row["savepoints"], 1)
        self.assertEqual(demo_row["fresh"], 1)
        self.assertEqual(demo_row["review_needed"], 0)
        self.assertEqual(
            proj_payload["wisdom"],
            {"total": 0, "current": 0, "rejected": 0, "expired_review_at": 0, "review_needed": 0, "cannot_verify": 0},
        )

        read_payload = json.loads(frames[4]["result"]["content"][0]["text"])
        self.assertEqual(read_payload["offset"], 0)
        self.assertEqual(len(read_payload["content"]), 40)
        self.assertTrue(read_payload["truncated"])
        self.assertGreater(read_payload["total_chars"], 40)

        self.assertTrue(frames[5]["result"]["isError"])
        self.assertTrue(frames[6]["result"]["isError"])

        check_payload = json.loads(frames[7]["result"]["content"][0]["text"])
        self.assertFalse(frames[7]["result"]["isError"])
        self.assertEqual(check_payload["summary"]["no_tracked_source_change_detected"], 1)

        self.assertTrue(frames[8]["result"]["isError"])
        self.assertFalse(frames[9]["result"]["isError"])
        sp_payload = json.loads(frames[9]["result"]["content"][0]["text"])
        self.assertEqual(sp_payload["storage_mode"], "vault")
        self.assertEqual(sp_payload["repo_id"], "demo")
        self.assertEqual(sp_payload["savepoint_count"], 1)
        self.assertEqual(sp_payload["latest_savepoint"]["filename"], "2026-03-01-auth.md")
        self.assertEqual(sp_payload["git"]["head"], self.commit)
        self.assertEqual(sp_payload["stale_notes"]["state"], "checked")
        self.assertEqual(frames[10]["error"]["code"], -32602)
        self.assertEqual(frames[11]["result"], {})

    def test_read_note_clamps_max_chars_and_rejects_symlinks_and_git(self):
        big = self.vault / "big.md"
        big.write_text("x" * 45000, encoding="utf-8")
        clamped = mcp.read_note(self.vault, "big.md", offset=0, max_chars=999999)
        self.assertEqual(len(clamped["content"]), 40000)
        self.assertTrue(clamped["truncated"])
        min_clamped = mcp.read_note(self.vault, "big.md", offset=0, max_chars=0)
        self.assertEqual(len(min_clamped["content"]), 1)

        with self.assertRaises(ValueError):
            mcp.read_note(self.vault, ".git/config")
        with self.assertRaises(ValueError):
            mcp.read_note(self.vault, "\\\\server\\share\\file.md")
        with self.assertRaises(ValueError):
            mcp.read_note(self.vault, "big.md", offset=-1)
        with mock.patch.object(mcp, "is_link", return_value=True):
            with self.assertRaisesRegex(ValueError, "symlink"):
                mcp.read_note(self.vault, "big.md")

    @unittest.skipUnless(os.name == "nt", "NTFS directory junctions are Windows-only")
    def test_read_note_rejects_windows_ntfs_junction(self):
        outside_dir = self.root / "j_target"
        outside_dir.mkdir()
        (outside_dir / "secret.md").write_text("SECRET", encoding="utf-8")
        junction = self.vault / "j_link"
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction), str(outside_dir)],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            self.skipTest(f"mklink /J unavailable: {proc.stderr.strip()}")
        self.addCleanup(lambda: junction.rmdir() if junction.exists() else None)
        with self.assertRaisesRegex(ValueError, "symlink"):
            mcp.read_note(self.vault, "j_link/secret.md")

    @skip_without_symlinks
    def test_read_note_rejects_real_symlink(self):
        link = self.vault / "escape-link.md"
        link.symlink_to(self.outside)
        with self.assertRaisesRegex(ValueError, "symlink"):
            mcp.read_note(self.vault, "escape-link.md")

    def test_stray_stdout_inside_tool_redirected_to_stderr(self):
        def noisy_search(*args, **kwargs):
            print("NOISY DEBUG LINE")
            return {"results": []}

        stdin_buf = io.BytesIO(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 99,
                    "method": "tools/call",
                    "params": {"name": "brain_search", "arguments": {"query": "hi"}},
                }
            ).encode("utf-8")
            + b"\n"
        )
        stdout_buf = io.BytesIO()
        stderr_capture = io.StringIO()
        with mock.patch.object(mcp, "search_vault", side_effect=noisy_search):
            with mock.patch.object(sys, "stderr", stderr_capture):
                mcp.serve(self.vault, in_stream=stdin_buf, out_stream=stdout_buf)
        raw = stdout_buf.getvalue()
        self.assertNotIn(b"NOISY DEBUG LINE", raw)
        self.assertNotIn(b"\r\n", raw)
        frame = json.loads(raw.decode("utf-8"))
        self.assertEqual(frame["id"], 99)
        self.assertFalse(frame["result"]["isError"])
        self.assertIn("NOISY DEBUG LINE", stderr_capture.getvalue())

    def test_check_sources_repo_filter_surfaces_duplicate_repo_key_and_scans_wisdom(self):
        dup = self.vault / "projects" / "demo" / "compiled" / "dup-repo.md"
        dup.write_text(
            "---\ntitle: Dup Repo\ntype: compiled\nrepo: demo\nrepo: other\n"
            f"source_paths:\n  - src/auth.py\nsource_commit: {self.commit}\nverified_on: 2026-03-01\n---\n\nbody\n",
            encoding="utf-8",
        )
        wisdom_dir = self.vault / "wisdom" / "patterns"
        wisdom_dir.mkdir(parents=True)
        (wisdom_dir / "backed-wisdom.md").write_text(
            f"---\ntitle: Backed Wisdom\ntype: wisdom\nrepo: demo\n"
            f"source_paths:\n  - src/auth.py\nsource_commit: {self.commit}\nverified_on: 2026-03-01\n---\n\nbody\n",
            encoding="utf-8",
        )
        (self.repo / "src/auth.py").write_text("print('changed')\n", encoding="utf-8")

        report = mcp.check_sources(self.vault, repo="demo")
        by_name = {Path(item["note"]).name: item for item in report["results"]}
        self.assertIn("dup-repo.md", by_name)
        self.assertEqual(by_name["dup-repo.md"]["state"], "cannot_verify")
        self.assertTrue(any("unique" in r for r in by_name["dup-repo.md"]["reasons"]))
        self.assertIn("backed-wisdom.md", by_name)
        self.assertEqual(by_name["backed-wisdom.md"]["state"], "review_needed")

        all_report = mcp.check_sources(self.vault)
        self.assertIn("backed-wisdom.md", {Path(item["note"]).name for item in all_report["results"]})

    def test_cross_repo_contracts_attribution_no_phantom_row_and_wisdom_counts(self):
        peer = self.repos_root / "peer"
        shutil.copytree(self._tpl_peer, peer)
        (self.vault / "vault.toml").write_text(
            "schema_version = 1\n\n[workspace]\n"
            f"project_root = {json.dumps(self.repos_root.as_posix())}\n\n"
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n\n'
            '[repos.demo]\npath = "demo"\n\n[repos.peer]\npath = "peer"\n',
            encoding="utf-8",
        )
        contracts = self.vault / "projects" / "contracts"
        contracts.mkdir(parents=True)
        (contracts / "demo-peer.md").write_text(
            "---\ntitle: Shared Contract\ntype: compiled\nsources:\n"
            f"  - repo: demo\n    paths: [src/auth.py]\n    commit: {self.commit}\n    verified_on: 2026-03-01\n"
            f"  - repo: peer\n    paths: [src/peer.py]\n    commit: {self._tpl_peer_commit}\n    verified_on: 2026-03-01\n"
            "---\n\nContract body.\n",
            encoding="utf-8",
        )
        wdir = self.vault / "wisdom" / "decisions"
        wdir.mkdir(parents=True)
        (wdir / "active-due.md").write_text(
            "---\ntitle: Due\ntype: wisdom\nvalidity: current\nreview_at: 2020-01-01\n---\n\nDue.\n",
            encoding="utf-8",
        )
        (wdir / "active-future.md").write_text(
            "---\ntitle: Future\ntype: wisdom\nvalidity: current\nreview_at: 2099-01-01\n---\n\nFuture.\n",
            encoding="utf-8",
        )
        (wdir / "archived.md").write_text(
            '---\ntitle: Old\ntype: wisdom\nvalidity: rejected\nrejected_reason: "obsolete"\nrejected_at: 2026-01-01\nreview_at: 2020-01-01\n---\n\nOld.\n',
            encoding="utf-8",
        )
        (peer / "src/peer.py").write_text("PEER = 2\n", encoding="utf-8")

        listing = mcp.list_projects(self.vault, check_freshness=True)
        by_id = {row["id"]: row for row in listing["projects"]}
        self.assertEqual(sorted(by_id), ["demo", "peer"])
        self.assertNotIn("contracts", by_id)
        self.assertEqual(by_id["demo"]["compiled"], 2)
        self.assertEqual(by_id["demo"]["fresh"], 1)
        self.assertEqual(by_id["demo"]["review_needed"], 1)
        self.assertEqual(by_id["peer"]["compiled"], 1)
        self.assertEqual(by_id["peer"]["review_needed"], 1)
        self.assertEqual(
            listing["wisdom"],
            {"total": 3, "current": 2, "rejected": 1, "expired_review_at": 1, "review_needed": 0, "cannot_verify": 0},
        )

    def test_rejects_non_2_0_jsonrpc_version(self):
        _, _, frames = self._run_session(
            [
                {"jsonrpc": "1.0", "id": 7, "method": "ping"},
                {"jsonrpc": "2.0", "id": 8, "method": "ping"},
            ]
        )
        self.assertEqual(frames[0]["id"], 7)
        self.assertEqual(frames[0]["error"]["code"], -32600)
        self.assertEqual(frames[1]["result"], {})

    def test_savepoint_status_delegation_unmapped_refusal_and_config_error(self):
        captured = {}

        def fake_status(project_path, *, config_path=None, vault_path=None, machines_path=None, brief=False):
            captured.update(project_path=project_path, config_path=config_path, vault_path=vault_path, brief=brief)
            return {"branch": "main", "head_short": self.commit[:7], "mismatches": []}

        with mock.patch.object(mcp, "get_savepoint_status", side_effect=fake_status):
            payload, is_error = mcp.savepoint_status(self.vault, "demo", brief=True)
        self.assertFalse(is_error)
        self.assertEqual(payload["branch"], "main")
        self.assertEqual(captured["project_path"], self.repo)
        self.assertTrue(captured["brief"])

        # Unmapped repo in brain.toml must NEVER hijack an unrelated ./gamma repo in CWD (#256 #5)
        (self.vault / "vault.toml").unlink()
        (self.vault / "brain.toml").write_text(
            'schema_version = 2\n\n[vault]\nname = "V2"\n\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n\n'
            '[repos.demo]\ndescription = "Demo"\n\n[repos.gamma]\ndescription = "Unmapped"\n',
            encoding="utf-8",
        )
        machines = self.root / "machines.toml"
        machines.write_text(
            f'schema_version = 1\n\n[repos.demo]\npath = {json.dumps(self.repo.as_posix())}\n',
            encoding="utf-8",
        )
        decoy_gamma = self.root / "gamma"
        shutil.copytree(self._tpl_peer, decoy_gamma)
        old_cwd = Path.cwd()
        os.chdir(self.root)
        try:
            with self.assertRaisesRegex(ValueError, "declared in brain.toml but not mapped"):
                mcp.savepoint_status(self.vault, "gamma", machines_path=machines)
        finally:
            os.chdir(old_cwd)

        # Broken config must surface an error instead of being swallowed
        (self.vault / "brain.toml").write_text("schema_version = 'broken'\n", encoding="utf-8")
        resp = mcp._handle_message(
            {
                "jsonrpc": "2.0",
                "id": 42,
                "method": "tools/call",
                "params": {"name": "brain_savepoint_status", "arguments": {"project": str(self.repo)}},
            },
            vault_root=self.vault,
            config_path=None,
            machines_path=None,
        )
        self.assertTrue(resp["result"]["isError"])

    def test_security_boundaries_hidden_backups_double_bucketing_surrogates_and_version(self):
        import _common

        self.assertEqual(mcp.SERVER_INFO["version"], _common.__version__)

        # 1) Hidden paths (.local/install/backups/*.bak, .obsidian, dotfiles) and non-.md/.base rejected
        backup_dir = self.vault / ".local/install/backups/run-1"
        backup_dir.mkdir(parents=True)
        (backup_dir / "mcp-claude.bak").write_text('{"token": "SECRET"}', encoding="utf-8")
        (self.vault / ".obsidian").mkdir()
        (self.vault / ".obsidian/workspace.md").write_text("# Hidden md\n", encoding="utf-8")
        (self.vault / ".secret.md").write_text("# Dot note\n", encoding="utf-8")
        (self.vault / "notes.txt").write_text("plain text\n", encoding="utf-8")
        (self.vault / "Projects.base").write_text("views: []\n", encoding="utf-8")

        for forbidden in (
            ".local/install/backups/run-1/mcp-claude.bak",
            ".obsidian/workspace.md",
            ".secret.md",
            "vault.toml",
            "notes.txt",
        ):
            with self.subTest(forbidden=forbidden):
                with self.assertRaises(ValueError):
                    mcp.read_note(self.vault, forbidden)

        base_res = mcp.read_note(self.vault, "Projects.base")
        self.assertEqual(base_res["path"], "Projects.base")
        self.assertIn("views:", base_res["content"])

        # 2) Untyped note in projects/<rid>/notes/ and written-typed note in compiled/ are NEVER double-bucketed
        (self.vault / "projects/demo/notes/untyped.md").write_text(
            "---\ntitle: Untyped\nrepo: demo\n---\n\nUntyped note.\n",
            encoding="utf-8",
        )
        (self.vault / "projects/demo/compiled/written_in_compiled.md").write_text(
            "---\ntitle: WrittenInCompiled\ntype: written\nrepo: demo\n---\n\nBody.\n",
            encoding="utf-8",
        )
        listing = mcp.list_projects(self.vault, check_freshness=False)
        demo_row = listing["projects"][0]
        # compiled/ has auth.md + written_in_compiled.md = 2; notes/ has ideas.md + untyped.md = 2
        self.assertEqual(demo_row["compiled"], 2)
        self.assertEqual(demo_row["written"], 2)

        # 3) _write_frame never crashes on lone UTF-16 surrogates
        buf = io.BytesIO()
        mcp._write_frame(buf, {"jsonrpc": "2.0", "id": 1, "result": {"bad": "x\ud800y"}})
        decoded_frame = json.loads(buf.getvalue().decode("utf-8"))
        self.assertEqual(decoded_frame["id"], 1)

        # 4) Broken --config and empty --vault in mcp.main exit rc=2 immediately without serving parent
        fake_home = self.root / "mcp_home_leak"
        fake_home.mkdir()
        err_buf = io.StringIO()
        with mock.patch.object(sys, "stderr", err_buf):
            self.assertEqual(mcp.main(["--config", str(fake_home / "missing.toml")]), 2)
            self.assertEqual(mcp.main(["--vault", ""]), 2)

    def test_wisdom_freshness_in_list_projects_and_cli_status_check_freshness(self):
        import cli as cli_mod

        old_head = self.commit
        (self.repo / "src/auth.py").write_text("print('v2')\n", encoding="utf-8", newline="\n")
        _git(self.repo, "add", "src/auth.py")
        _git(self.repo, "commit", "-m", "advance auth.py")
        new_head = _git(self.repo, "rev-parse", "HEAD")

        # Refresh project compiled note to new_head so project freshness is clean
        auth_note = self.vault / "projects/demo/compiled/auth.md"
        auth_note.write_text(
            auth_note.read_text(encoding="utf-8").replace(old_head, new_head),
            encoding="utf-8",
            newline="\n",
        )

        wdir = self.vault / "wisdom"
        (wdir / "decisions").mkdir(parents=True)
        (wdir / "mistakes").mkdir(parents=True)
        (wdir / "patterns").mkdir(parents=True)
        (wdir / "decisions/stale.md").write_text(
            f"---\ntitle: Stale Wisdom\ntype: wisdom\nvalidity: current\nsources:\n"
            f"  - repo: demo\n    paths: [src/auth.py]\n    commit: {old_head}\n    verified_on: 2026-03-01\n---\n\nStale.\n",
            encoding="utf-8",
            newline="\n",
        )
        (wdir / "mistakes/unverified.md").write_text(
            "---\ntitle: Unverified Wisdom\ntype: wisdom\nvalidity: current\nrepo: demo\n"
            "source_paths: [src/auth.py]\nsource_commit: null\nverified_on: null\n---\n\nUnverified.\n",
            encoding="utf-8",
            newline="\n",
        )
        (wdir / "patterns/plain.md").write_text(
            "---\ntitle: Plain Wisdom\ntype: wisdom\nvalidity: current\n---\n\nPlain.\n",
            encoding="utf-8",
            newline="\n",
        )
        (wdir / "decisions/rejected-stale.md").write_text(
            f'---\ntitle: Rejected Stale\ntype: wisdom\nvalidity: rejected\nrejected_reason: "old"\n'
            f"rejected_at: 2026-03-05\nrepo: demo\nsource_paths: [src/auth.py]\n"
            f"source_commit: {old_head}\nverified_on: 2026-03-01\n---\n\nArchived.\n",
            encoding="utf-8",
            newline="\n",
        )

        fake_home = self.root / "isolated-home"
        fake_home.mkdir()
        env_overrides = {
            "HOME": str(fake_home),
            "USERPROFILE": str(fake_home),
            "UZIME_BRAIN_MACHINES": str(fake_home / "machines.toml"),
        }
        with mock.patch.dict(os.environ, env_overrides, clear=False):
            without_freshness = mcp.list_projects(self.vault, check_freshness=False)
            with_freshness = mcp.list_projects(self.vault, check_freshness=True)
            out_buf = io.StringIO()
            with mock.patch.object(sys, "stdout", out_buf):
                rc = cli_mod.main(["status", "--vault", str(self.vault), "--check-freshness"])

        self.assertEqual(
            without_freshness["wisdom"],
            {"total": 4, "current": 3, "rejected": 1, "expired_review_at": 0},
        )
        expected_checked_wisdom = {
            "total": 4,
            "current": 3,
            "rejected": 1,
            "expired_review_at": 0,
            "review_needed": 1,
            "cannot_verify": 1,
        }
        self.assertEqual(with_freshness["wisdom"], expected_checked_wisdom)
        self.assertEqual(rc, 0)
        cli_status = json.loads(out_buf.getvalue())
        self.assertEqual(cli_status["wisdom"], expected_checked_wisdom)

    def test_list_projects_separates_rejected_written_notes_matching_index(self):
        import cli as cli_mod
        import index as index_mod

        notes_dir = self.vault / "projects/demo/notes"
        # notes_dir already has 1 active note (ideas.md); add 1 active + 1 rejected -> 2 active, 1 archived
        (notes_dir / "second-active.md").write_text(
            "---\ntitle: Second Active\ntype: written\nrepo: demo\nvalidity: current\n---\n\nActive.\n",
            encoding="utf-8",
            newline="\n",
        )
        rejected_path = notes_dir / "archived-idea.md"
        rejected_path.write_text(
            '---\ntitle: Archived Idea\ntype: written\nrepo: demo\nvalidity: rejected\n'
            'rejected_reason: "superseded"\nrejected_at: 2026-03-10\n---\n\nArchived.\n',
            encoding="utf-8",
            newline="\n",
        )

        fake_home = self.root / "isolated-home-written"
        fake_home.mkdir()
        env_overrides = {
            "HOME": str(fake_home),
            "USERPROFILE": str(fake_home),
            "UZIME_BRAIN_MACHINES": str(fake_home / "machines.toml"),
        }
        with mock.patch.dict(os.environ, env_overrides, clear=False):
            listing = mcp.list_projects(self.vault, check_freshness=False)
            demo_row = listing["projects"][0]
            self.assertEqual(demo_row["written"], 2)
            self.assertEqual(demo_row["written_rejected"], 1)

            cfg = index_mod.load_config(self.vault / "vault.toml")
            idx_row = index_mod.summarize(cfg, self.vault / "projects", "demo")
            self.assertEqual(demo_row["written"], idx_row["written"])
            self.assertEqual(demo_row["written_rejected"], idx_row["written_rejected"])

            status_buf = io.StringIO()
            with mock.patch.object(sys, "stdout", status_buf):
                rc = cli_mod.main(["status", "--vault", str(self.vault)])
            self.assertEqual(rc, 0)
            status_row = json.loads(status_buf.getvalue())["projects"][0]
            self.assertEqual(status_row["written"], 2)
            self.assertEqual(status_row["written_rejected"], 1)

            rejected_path.unlink()
            clean_row = mcp.list_projects(self.vault, check_freshness=False)["projects"][0]
            self.assertEqual(clean_row["written"], 2)
            self.assertEqual(clean_row["written_rejected"], 0)


if __name__ == "__main__":
    unittest.main()
