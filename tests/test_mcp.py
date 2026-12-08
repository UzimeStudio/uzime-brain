import io
import json
import os
import subprocess
import sys
import tempfile
import types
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
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repos_root = self.root / "repos"
        self.repo = self.repos_root / "demo"
        self.commit = _init_repo(self.repo, {"src/auth.py": "print('ok')\n"})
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
        self.assertTrue(frames[10]["result"]["isError"])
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

    def test_check_sources_repo_filter_surfaces_duplicate_repo_key(self):
        dup = self.vault / "projects" / "demo" / "compiled" / "dup-repo.md"
        dup.write_text(
            "---\ntitle: Dup Repo\ntype: compiled\nrepo: demo\nrepo: other\n"
            f"source_paths:\n  - src/auth.py\nsource_commit: {self.commit}\nverified_on: 2026-03-01\n---\n\nbody\n",
            encoding="utf-8",
        )
        report = mcp.check_sources(self.vault, repo="demo")
        by_name = {Path(item["note"]).name: item for item in report["results"]}
        self.assertIn("dup-repo.md", by_name)
        self.assertEqual(by_name["dup-repo.md"]["state"], "cannot_verify")
        self.assertTrue(any("unique" in r for r in by_name["dup-repo.md"]["reasons"]))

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

    def test_savepoint_status_delegates_when_module_present(self):
        fake_mod = types.ModuleType("savepoint")
        captured = {}

        def fake_status(project_path, *, config_path=None, vault_path=None, machines_path=None, brief=False):
            captured.update(
                project_path=project_path,
                config_path=config_path,
                vault_path=vault_path,
                brief=brief,
            )
            return {"branch": "main", "head_short": self.commit[:7], "mismatches": []}

        fake_mod.get_savepoint_status = fake_status
        with mock.patch.dict(sys.modules, {"savepoint": fake_mod}):
            payload, is_error = mcp.savepoint_status(self.vault, "demo", brief=True)
        self.assertFalse(is_error)
        self.assertEqual(payload["branch"], "main")
        self.assertEqual(captured["project_path"], self.repo)
        self.assertTrue(captured["brief"])

    def test_savepoint_status_reports_missing_module_gracefully(self):
        with mock.patch.dict(sys.modules, {"savepoint": None}):
            payload, is_error = mcp.savepoint_status(self.vault, "demo", brief=True)
        self.assertTrue(is_error)
        self.assertFalse(payload["available"])
        self.assertIn("error", payload)


if __name__ == "__main__":
    unittest.main()
