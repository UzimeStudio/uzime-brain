import importlib
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core" / "scripts"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import search as search_mod  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_AUTHOR_NAME": "Integration Tester",
            "GIT_AUTHOR_EMAIL": "integration@example.com",
            "GIT_COMMITTER_NAME": "Integration Tester",
            "GIT_COMMITTER_EMAIL": "integration@example.com",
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


def _init_repo(repo: Path, files: dict[str, str]) -> tuple[str, str]:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    for rel, content in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial commit")
    return _git(repo, "rev-parse", "HEAD"), _git(repo, "rev-parse", "--abbrev-ref", "HEAD")


class V2EndToEndIntegrationTests(unittest.TestCase):
    """Cross-module v2 integration across brain.toml, machines.toml, search, mcp, savepoint, and cli."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repos_root = self.root / "repos"
        self.alpha = self.repos_root / "alpha"
        self.beta = self.repos_root / "beta"
        self.head_a, self.branch_a = _init_repo(self.alpha, {"api/refund.py": "FEE = 10\n"})
        self.head_b, _ = _init_repo(self.beta, {"worker/settle.py": "RETRY = 2\n"})
        self.fake_gamma_sha = "a" * 40

        self.vault = self.root / "vault"
        alpha_dir = self.vault / "projects" / "alpha"
        (alpha_dir / "compiled").mkdir(parents=True)
        (alpha_dir / "savepoints").mkdir(parents=True)
        (self.vault / "wisdom" / "decisions").mkdir(parents=True)

        (self.vault / "brain.toml").write_text(
            "schema_version = 2\n\n"
            "[vault]\n"
            'name = "Integration Vault"\n'
            'id = "int-vault"\n\n'
            "[preferences]\n"
            'reading_language = "en"\n'
            'reply_language = "tr"\n'
            'time_zone = "UTC"\n\n'
            "[repos.alpha]\n"
            'description = "Alpha API"\n'
            f'default_branch = "{self.branch_a}"\n\n'
            "[repos.beta]\n"
            'description = "Beta Worker"\n\n'
            "[repos.gamma]\n"
            'description = "Unmapped Mobile Client"\n',
            encoding="utf-8",
            newline="\n",
        )
        self.machines = self.root / "machines.toml"
        self.machines.write_text(
            "schema_version = 1\n\n"
            "[workspace]\n"
            f"project_root = {json.dumps(self.repos_root.as_posix())}\n\n"
            "[repos.alpha]\n"
            'path = "alpha"\n\n'
            "[repos.beta]\n"
            'path = "beta"\n',
            encoding="utf-8",
            newline="\n",
        )

        (alpha_dir / "alpha.md").write_text(
            "---\n"
            "title: Alpha\n"
            "type: project\n"
            "repo: alpha\n"
            'task_source: "none"\n'
            "---\n\n"
            "# Alpha\n",
            encoding="utf-8",
            newline="\n",
        )
        (alpha_dir / "compiled" / "Alpha - Refund Contract.md").write_text(
            "---\n"
            "title: Ödeme İade Sözleşmesi\n"
            "type: compiled\n"
            "sources:\n"
            "  - repo: alpha\n"
            "    paths: [api/refund.py]\n"
            f"    commit: {self.head_a}\n"
            "    verified_on: 2026-12-01\n"
            "  - repo: beta\n"
            "    paths: [worker/settle.py]\n"
            f"    commit: {self.head_b}\n"
            "    verified_on: 2026-12-01\n"
            "---\n\n"
            "Çift yönlü ödeme iade ve şifre akışı burada tanımlanır.\n",
            encoding="utf-8",
            newline="\n",
        )
        (alpha_dir / "compiled" / "Alpha - Mobile Sync.md").write_text(
            "---\n"
            "title: Mobil İade Eşitleme\n"
            "type: compiled\n"
            "sources:\n"
            "  - repo: alpha\n"
            "    paths: [api/refund.py]\n"
            f"    commit: {self.head_a}\n"
            "    verified_on: 2026-12-01\n"
            "  - repo: gamma\n"
            "    paths: [mobile/sync.swift]\n"
            f"    commit: {self.fake_gamma_sha}\n"
            "    verified_on: 2026-12-01\n"
            "---\n\n"
            "Eşlenmemiş mobil depo için iade sözleşmesi.\n",
            encoding="utf-8",
            newline="\n",
        )
        (self.vault / "wisdom" / "decisions" / "2026-12-01-idempotent-refund.md").write_text(
            "---\n"
            "title: İade İsteklerinde İdempotency\n"
            "type: wisdom\n"
            "validity: current\n"
            "review_at: 2027-06-01\n"
            "tags: [payments]\n"
            "---\n\n"
            "Tüm ödeme iade uçları tekrar çağrılabilir olmalıdır.\n",
            encoding="utf-8",
            newline="\n",
        )
        (self.vault / "wisdom" / "decisions" / "2026-10-01-old-retry.md").write_text(
            "---\n"
            "title: Eski İade Deneme Kuralı\n"
            "type: wisdom\n"
            "validity: rejected\n"
            'rejected_reason: "Superseded by idempotency key decision"\n'
            "rejected_at: 2026-12-01\n"
            "---\n\n"
            "Sınırsız ödeme iade tekrarı reddedildi.\n",
            encoding="utf-8",
            newline="\n",
        )
        (alpha_dir / "savepoints" / "2026-12-01-refund-handoff.md").write_text(
            "---\n"
            "type: savepoint\n"
            "title: Refund contract handoff\n"
            "repo: alpha\n"
            f"branch: {self.branch_a}\n"
            f"head: {self.head_a}\n"
            "client: codex\n"
            "mode: next\n"
            f'folder: "{self.alpha.as_posix()}"\n'
            "created: 2026-12-01T10:00:00Z\n"
            'next_goal: "Verify beta settle retry behavior"\n'
            "---\n\n"
            "# Refund contract handoff\n\n"
            "Ödeme iade kontrolü için beta worker dosyasını incele.\n",
            encoding="utf-8",
            newline="\n",
        )

    def test_search_v2_cross_repo_turkish_freshness_wisdom_and_unmapped(self):
        lint = subprocess.run(
            [
                sys.executable,
                "-B",
                str(SCRIPTS / "lint.py"),
                str(self.vault / "brain.toml"),
                str(self.vault / "projects"),
                "--machines",
                str(self.machines),
                "--wisdom",
                str(self.vault / "wisdom"),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(lint.returncode, 0, lint.stdout + lint.stderr)

        initial = search_mod.search_vault(
            self.vault,
            "IADE",
            machines_path=self.machines,
            limit=10,
            check_freshness=True,
        )
        by_path = {item["path"]: item for item in initial["results"]}
        self.assertIn("projects/alpha/compiled/Alpha - Refund Contract.md", by_path)
        self.assertIn("projects/alpha/compiled/Alpha - Mobile Sync.md", by_path)
        self.assertIn("wisdom/decisions/2026-12-01-idempotent-refund.md", by_path)
        self.assertIn("projects/alpha/savepoints/2026-12-01-refund-handoff.md", by_path)
        self.assertNotIn("wisdom/decisions/2026-10-01-old-retry.md", by_path)

        self.assertEqual(
            by_path["projects/alpha/compiled/Alpha - Refund Contract.md"]["freshness"]["state"],
            "no_tracked_source_change_detected",
        )
        self.assertEqual(
            by_path["projects/alpha/compiled/Alpha - Mobile Sync.md"]["freshness"]["state"],
            "cannot_verify",
        )
        self.assertEqual(
            by_path["wisdom/decisions/2026-12-01-idempotent-refund.md"]["freshness"]["state"],
            "not_applicable",
        )
        self.assertEqual(
            by_path["projects/alpha/savepoints/2026-12-01-refund-handoff.md"]["freshness"]["state"],
            "not_applicable",
        )

        # Modify mapped beta source and verify cross-repo compiled note flips to review_needed
        (self.beta / "worker" / "settle.py").write_text("RETRY = 5\n", encoding="utf-8", newline="\n")
        after = search_mod.search_vault(
            self.vault,
            "odeme sifre iade",
            machines_path=self.machines,
            limit=10,
            check_freshness=True,
        )
        contract_hit = next(
            r for r in after["results"] if r["path"] == "projects/alpha/compiled/Alpha - Refund Contract.md"
        )
        self.assertEqual(contract_hit["freshness"]["state"], "review_needed")

        with_rejected = search_mod.search_vault(
            self.vault,
            "IADE",
            machines_path=self.machines,
            limit=10,
            check_freshness=False,
            include_rejected=True,
        )
        self.assertIn(
            "wisdom/decisions/2026-10-01-old-retry.md",
            {item["path"] for item in with_rejected["results"]},
        )

    def test_mcp_and_cli_brief_integrate_real_savepoint_and_sources(self):
        # Advance alpha with an unrelated commit (savepoint drift) and mutate beta's tracked file
        # so Refund Contract is review_needed while Mobile Sync (unmapped gamma) stays cannot_verify.
        (self.alpha / "notes.txt").write_text("handoff follow-up\n", encoding="utf-8", newline="\n")
        _git(self.alpha, "add", "notes.txt")
        _git(self.alpha, "commit", "-m", "record follow-up note")
        new_head = _git(self.alpha, "rev-parse", "HEAD")
        (self.beta / "worker" / "settle.py").write_text("RETRY = 9\n", encoding="utf-8", newline="\n")

        # 1. Real MCP subprocess calling brain_savepoint_status against merged savepoint.py (no stub)
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "brain_savepoint_status", "arguments": {"project": "alpha", "brief": True}},
            },
        ]
        stdin_bytes = b"".join(json.dumps(req).encode("utf-8") + b"\n" for req in requests)
        proc = subprocess.Popen(
            [
                sys.executable,
                "-B",
                str(SCRIPTS / "mcp.py"),
                "--vault",
                str(self.vault),
                "--machines",
                str(self.machines),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        raw_out, raw_err = proc.communicate(stdin_bytes, timeout=20)
        self.assertEqual(proc.returncode, 0, raw_err.decode("utf-8", errors="replace"))
        self.assertNotIn(b"\r\n", raw_out)
        frames = [json.loads(line.decode("utf-8")) for line in raw_out.split(b"\n") if line]
        sp_result = frames[1]["result"]
        self.assertFalse(sp_result["isError"])
        sp_data = json.loads(sp_result["content"][0]["text"])
        self.assertEqual(sp_data["storage_mode"], "vault")
        self.assertEqual(sp_data["repo_id"], "alpha")
        self.assertEqual(sp_data["repo_match"], "exact")
        self.assertEqual(sp_data["git"]["head"], new_head)
        self.assertEqual(sp_data["ancestry"], "ahead")
        self.assertEqual(sp_data["commit_gap"], 1)
        self.assertTrue(sp_data["head_mismatch"])
        self.assertEqual(sp_data["latest_savepoint"]["mode"], "next")
        self.assertEqual(sp_data["stale_notes"]["state"], "checked")
        self.assertEqual(sp_data["stale_notes"]["count"], 2)
        self.assertEqual(sp_data["stale_notes"]["review_needed"], 1)
        self.assertEqual(sp_data["stale_notes"]["cannot_verify"], 1)

        # 2. cli.py brief combining search + sources + real savepoint.py (JSON and --text)
        brief_json = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "core.scripts.cli",
                "--vault",
                str(self.vault),
                "--machines",
                str(self.machines),
                "brief",
                "iade",
                "--repo",
                "alpha",
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(brief_json.returncode, 0, brief_json.stderr)
        brief = json.loads(brief_json.stdout)
        warn_states = {w["path"]: w["state"] for w in brief["stale_warnings"]}
        self.assertEqual(warn_states["projects/alpha/compiled/Alpha - Refund Contract.md"], "review_needed")
        self.assertEqual(warn_states["projects/alpha/compiled/Alpha - Mobile Sync.md"], "cannot_verify")
        self.assertEqual(brief["savepoint"]["commit_gap"], 1)
        self.assertEqual(brief["savepoint"]["ancestry"], "ahead")
        self.assertTrue(brief["savepoint"]["mismatches"])

        brief_text = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "core.scripts.cli",
                "--vault",
                str(self.vault),
                "--machines",
                str(self.machines),
                "brief",
                "iade",
                "--repo",
                "alpha",
                "--text",
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(brief_text.returncode, 0, brief_text.stderr)
        self.assertIn("## Matching notes", brief_text.stdout)
        self.assertIn("## Stale or unverifiable warnings", brief_text.stdout)
        self.assertIn("## Latest savepoint", brief_text.stdout)
        self.assertIn("mismatch:", brief_text.stdout)

    def test_console_script_entrypoint_resolves_and_runs(self):
        with (ROOT / "pyproject.toml").open("rb") as stream:
            meta = tomllib.load(stream)
        spec = meta["project"]["scripts"]["brain"]
        self.assertEqual(spec, "core.scripts.cli:main")
        module_name, attr_name = spec.split(":", 1)
        entry = getattr(importlib.import_module(module_name), attr_name)
        self.assertTrue(callable(entry))
        res = subprocess.run(
            [sys.executable, "-B", "-c", "from core.scripts.cli import main; raise SystemExit(main(['--help']))"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("usage: brain", res.stdout)
        self.assertIn("brief", res.stdout)
        self.assertIn("savepoint", res.stdout)


if __name__ == "__main__":
    unittest.main()
