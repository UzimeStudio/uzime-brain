import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _common  # noqa: E402
import search  # noqa: E402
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


def _write_vault_toml(vault: Path, project_root: Path, repos: dict[str, str]) -> Path:
    lines = [
        "schema_version = 1",
        "",
        "[workspace]",
        f"project_root = {json.dumps(project_root.as_posix())}",
        "",
        "[preferences]",
        'reading_language = "en"',
        'reply_language = "en"',
        'time_zone = "UTC"',
        "",
        "[repos]",
    ]
    for repo_id, path_str in repos.items():
        lines.extend([f"[repos.{repo_id}]", f"path = {json.dumps(path_str)}"])
    cfg = vault / "vault.toml"
    cfg.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return cfg


class TurkishFoldTests(unittest.TestCase):
    PAIRS = [
        ("İade", "iade", "IADE"),
        ("Işık", "ışık", "isik"),
        ("Şifre", "sifre", "SIFRE"),
        ("Ödeme", "odeme", "ODEME"),
        ("Ücret", "ucret", "UCRET"),
        ("Çağrı", "cagri", "CAGRI"),
        ("Bağlantı", "baglanti", "BAGLANTI"),
        ("İstanbul", "istanbul", "İSTANBUL"),
        ("Güvenlik", "guvenlik", "GÜVENLİK"),
        ("Müşteri", "musteri", "MÜŞTERİ"),
        ("Çözüm", "cozum", "ÇÖZÜM"),
        ("Diyarbakır", "diyarbakir", "DİYARBAKIR"),
    ]

    def test_turkish_fold_pairs_identical(self):
        for a, b, c in self.PAIRS:
            with self.subTest(pair=(a, b, c)):
                folded_a = search.turkish_fold(a)
                self.assertEqual(folded_a, search.turkish_fold(b))
                self.assertEqual(folded_a, search.turkish_fold(c))
                self.assertTrue(folded_a.isascii(), folded_a)

    def test_turkish_fold_handles_nfd_combining_marks(self):
        self.assertEqual(search.turkish_fold("I\u0307ade"), "iade")
        self.assertEqual(search.turkish_fold("C\u0327ag\u0306rı"), "cagri")
        self.assertEqual(search.turkish_fold("O\u0308deme"), "odeme")
        self.assertEqual(search.turkish_fold(""), "")

    def test_turkish_recall_in_fts5(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "vault"
            vault.mkdir()
            for index, (original, _, _) in enumerate(self.PAIRS):
                (vault / f"note-{index}.md").write_text(
                    f"---\ntitle: {original} Akışı\ntype: written\n---\n\n# {original}\n\nDetaylar: {original} süreci.\n",
                    encoding="utf-8",
                )
            for index, (_, ascii_query, upper_query) in enumerate(self.PAIRS):
                expected = f"note-{index}.md"
                with self.subTest(query=ascii_query):
                    res_ascii = search.search_vault(vault, ascii_query, check_freshness=False)
                    self.assertTrue(res_ascii["results"], f"no hit for {ascii_query}")
                    self.assertEqual(res_ascii["results"][0]["path"], expected)
                    res_upper = search.search_vault(vault, upper_query, check_freshness=False)
                    self.assertEqual(res_upper["results"][0]["path"], expected)


class SearchRankingAndFilterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.vault = self.root / "vault"
        self.vault.mkdir()

    def test_source_paths_ranks_above_body_mention(self):
        (self.vault / "auth-spec.md").write_text(
            "---\ntitle: Session Layer\ntype: compiled\nrepo: api\nsource_paths:\n  - src/auth.py\n---\n\nHandles login tokens.\n",
            encoding="utf-8",
        )
        (self.vault / "changelog-note.md").write_text(
            "---\ntitle: Release Notes\ntype: written\nrepo: api\n---\n\n"
            "General release checklist referencing src/auth.py in passing with extra filler words "
            "about deployment pipelines, database backups, alerts, dashboards, and rollout windows.\n",
            encoding="utf-8",
        )
        report = search.search_vault(self.vault, "src/auth.py", check_freshness=False)
        self.assertEqual(len(report["results"]), 2)
        self.assertEqual(report["results"][0]["path"], "auth-spec.md")

    def test_parse_scalar_backslash_unescape_order(self):
        self.assertEqual(_common._parse_yaml_scalar(r'"C:\\new\\test"'), r"C:\new\test")
        self.assertEqual(_common._parse_yaml_scalar(r'"tab\\there"'), r"tab\there")
        self.assertEqual(_common._parse_yaml_scalar(r'"quote \"ok\"\nline2"'), 'quote "ok"\nline2')
        self.assertEqual(_common._parse_yaml_scalar(r'"yaml\0\\n"'), "yaml\x00\\n")

    def test_all_digit_source_commit_preserved_as_string(self):
        text = "---\ntitle: Digit SHA\ntype: compiled\nsource_commit: 1234567890\ncommit: 0000123456\n---\n\nbody\n"
        meta, err = _common.parse_frontmatter_checked(text)
        self.assertIsNone(err)
        self.assertIsInstance(meta["source_commit"], str)
        self.assertEqual(meta["source_commit"], "1234567890")
        self.assertIsInstance(meta["commit"], str)
        self.assertEqual(meta["commit"], "0000123456")

    def test_hostile_queries_never_raise_operational_error(self):
        (self.vault / "sample.md").write_text(
            "---\ntitle: Foo Bar\ntype: written\n---\n\nContains foo-bar, a:b, or, not, near, and src/auth.py.\n",
            encoding="utf-8",
        )
        hostile = [
            "OR",
            "NOT",
            "AND",
            "NEAR",
            "foo-bar",
            "a:b",
            '"unclosed',
            "'single",
            "((unbalanced",
            ":",
            "---",
            "***",
            "auth*",
            "^title:foo",
            'foo "bar baz',
            "",
            "   ",
        ]
        for query in hostile:
            with self.subTest(query=query):
                report = search.search_vault(self.vault, query, check_freshness=False)
                self.assertIn("results", report)
                self.assertIsInstance(report["results"], list)

    def test_or_fallback_when_and_returns_zero(self):
        (self.vault / "billing.md").write_text(
            "---\ntitle: Billing\ntype: written\n---\n\nHandles invoice generation.\n",
            encoding="utf-8",
        )
        and_report = search.search_vault(self.vault, "billing invoice", check_freshness=False)
        self.assertEqual(and_report["match_mode"], "and")
        self.assertEqual(len(and_report["results"]), 1)

        or_report = search.search_vault(self.vault, "invoice nonexistentterm", check_freshness=False)
        self.assertEqual(or_report["match_mode"], "or_fallback")
        self.assertEqual(or_report["results"][0]["path"], "billing.md")

    def test_rejected_validity_excluded_by_default(self):
        (self.vault / "old.md").write_text(
            "---\ntitle: Legacy Queue\ntype: wisdom\nvalidity: rejected\n---\n\nAbandoned rabbit queue.\n",
            encoding="utf-8",
        )
        (self.vault / "new.md").write_text(
            "---\ntitle: Active Queue\ntype: wisdom\nvalidity: current\nsupersedes: old.md\nreview_at: 2026-12-01\n---\n\nActive queue.\n",
            encoding="utf-8",
        )
        default_res = search.search_vault(self.vault, "queue", check_freshness=False)
        self.assertEqual([r["path"] for r in default_res["results"]], ["new.md"])
        all_res = search.search_vault(self.vault, "queue", check_freshness=False, include_rejected=True)
        self.assertEqual({r["path"] for r in all_res["results"]}, {"old.md", "new.md"})

    def test_multi_repo_sources_and_filters_with_and_without_pyyaml(self):
        (self.vault / "contract.md").write_text(
            "---\n"
            "title: Auth Contract\n"
            "type: compiled\n"
            "aliases:\n"
            "  - 'Token: Handshake'\n"
            "tags: [auth, contract]\n"
            "sources:\n"
            "  - repo: api\n"
            "    paths:\n"
            "      - src/auth.py\n"
            "      - src/jwt.py\n"
            "    commit: 0123456789abcdef0123456789abcdef01234567\n"
            "    verified_on: 2026-01-10\n"
            "  -\n"
            "    repo: web\n"
            "    paths: [src/login.ts]\n"
            "    commit: fedcba9876543210fedcba9876543210fedcba98\n"
            "    verified_on: 2026-01-10\n"
            "---\n\nCross-repo token exchange.\n",
            encoding="utf-8",
        )
        for disable_yaml in (False, True):
            with self.subTest(disable_yaml=disable_yaml):
                ctx = mock.patch.dict(sys.modules, {"yaml": None}) if disable_yaml else contextlib.nullcontext()
                with ctx:
                    res = search.search_vault(self.vault, "src/login.ts", repo="web", note_type="compiled", check_freshness=False)
                    self.assertEqual(len(res["results"]), 1)
                    hit = res["results"][0]
                    self.assertEqual(hit["repos"], ["api", "web"])
                    self.assertIn("src/auth.py", hit["source_paths"])
                    self.assertIn("src/login.ts", hit["source_paths"])
                    self.assertEqual(hit["aliases"], ["Token: Handshake"])
                    miss = search.search_vault(self.vault, "src/login.ts", repo="other", check_freshness=False)
                    self.assertEqual(miss["results"], [])

    def test_skips_hidden_and_ignored_dirs_and_code_fence_hashes(self):
        for skipped in (".git", ".obsidian", ".local", "node_modules", "__pycache__"):
            folder = self.vault / skipped
            folder.mkdir()
            (folder / "secret.md").write_text("# Secretneedle\n", encoding="utf-8")
        (self.vault / ".hidden.md").write_text("# Secretneedle\n", encoding="utf-8")
        (self.vault / "visible.md").write_text(
            "---\ntitle: Visible\ntype: written\n---\n\n```python\n# not a heading\n```\n\n# Real Heading\n",
            encoding="utf-8",
        )
        res = search.search_vault(self.vault, "secretneedle", check_freshness=False)
        self.assertEqual(res["total_indexed"], 1)
        self.assertEqual(res["results"], [])
        self.assertEqual(
            search.extract_headings("```python\n# fake\n```\n# Real\n~~~\n## also fake\n~~~\n## Real Two\n"),
            ["Real", "Real Two"],
        )

    def test_skips_symlink_files_via_is_link_guard(self):
        (self.vault / "real.md").write_text("---\ntitle: Keep\ntype: written\n---\n\nneedle\n", encoding="utf-8")
        linked = self.vault / "linked.md"
        linked.write_text("---\ntitle: Skip\ntype: written\n---\n\nneedle\n", encoding="utf-8")
        with mock.patch.object(search, "is_link", side_effect=lambda p: Path(p).name == "linked.md"):
            res = search.search_vault(self.vault, "needle", check_freshness=False)
        self.assertEqual([r["path"] for r in res["results"]], ["real.md"])

    @unittest.skipUnless(os.name == "nt", "NTFS directory junctions are Windows-only")
    def test_skips_windows_ntfs_junction(self):
        outside_dir = self.root / "junction_target"
        outside_dir.mkdir()
        (outside_dir / "escaped.md").write_text("# JunctionSecret\n", encoding="utf-8")
        junction = self.vault / "junction-dir"
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction), str(outside_dir)],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            self.skipTest(f"mklink /J unavailable: {proc.stderr.strip()}")
        self.addCleanup(lambda: junction.rmdir() if junction.exists() else None)
        (self.vault / "inside.md").write_text("# SafeNote\n", encoding="utf-8")
        res = search.search_vault(self.vault, "junctionsecret", check_freshness=False)
        self.assertEqual(res["total_indexed"], 1)
        self.assertEqual(res["results"], [])

    @skip_without_symlinks
    def test_skips_real_symlinks(self):
        outside = self.root / "outside.md"
        outside.write_text("# OutsideSecret\n", encoding="utf-8")
        outside_dir = self.root / "outside_dir"
        outside_dir.mkdir()
        (outside_dir / "nested.md").write_text("# OutsideSecret\n", encoding="utf-8")
        (self.vault / "link-file.md").symlink_to(outside)
        (self.vault / "link-dir").symlink_to(outside_dir, target_is_directory=True)
        (self.vault / "ok.md").write_text("# InsideNote\n", encoding="utf-8")
        res = search.search_vault(self.vault, "outsidesecret", check_freshness=False)
        self.assertEqual(res["total_indexed"], 1)
        self.assertEqual(res["results"], [])


class SearchFreshnessAndBackendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tpl_dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tpl_dir.cleanup)
        cls._tpl_repo = Path(cls._tpl_dir.name).resolve() / "demo"
        cls._tpl_commit = _init_repo(cls._tpl_repo, {"src/auth.py": "def login():\n    return True\n"})

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repos_root = self.root / "repos"
        self.repo = self.repos_root / "demo"
        shutil.copytree(self._tpl_repo, self.repo)
        self.commit = self._tpl_commit
        self.vault = self.root / "vault"
        self.notes_dir = self.vault / "projects" / "demo" / "compiled"
        self.notes_dir.mkdir(parents=True)
        self.cfg = _write_vault_toml(self.vault, self.repos_root, {"demo": "demo"})

    def _write_compiled(self, name: str, title: str, body: str) -> Path:
        path = self.notes_dir / name
        path.write_text(
            f"---\ntitle: {title}\ntype: compiled\nrepo: demo\n"
            f"source_paths:\n  - src/auth.py\nsource_commit: {self.commit}\nverified_on: 2026-03-01\n---\n\n{body}\n",
            encoding="utf-8",
        )
        return path

    def test_live_freshness_fresh_then_stale_including_source_backed_wisdom(self):
        self._write_compiled("auth.md", "Auth Token", "Token validation logic.")
        (self.vault / "wisdom.md").write_text(
            "---\ntitle: Token Lesson\ntype: wisdom\n---\n\nAlways rotate tokens.\n",
            encoding="utf-8",
        )
        (self.vault / "wisdom").mkdir()
        (self.vault / "wisdom" / "backed.md").write_text(
            f"---\ntitle: Backed Token Rule\ntype: wisdom\nrepo: demo\n"
            f"source_paths:\n  - src/auth.py\nsource_commit: {self.commit}\nverified_on: 2026-03-01\n---\n\n"
            "Token invariant backed by code.\n",
            encoding="utf-8",
        )
        (self.vault / "savepoint.md").write_text(
            "---\ntitle: Token Savepoint\ntype: savepoint\n---\n\nPaused mid token refactor.\n",
            encoding="utf-8",
        )
        fresh = search.search_vault(self.vault, "token")
        by_path = {item["path"]: item for item in fresh["results"]}
        self.assertEqual(
            by_path["projects/demo/compiled/auth.md"]["freshness"]["state"],
            "no_tracked_source_change_detected",
        )
        self.assertEqual(
            by_path["wisdom/backed.md"]["freshness"]["state"],
            "no_tracked_source_change_detected",
        )
        self.assertEqual(by_path["wisdom.md"]["freshness"], {"state": "not_applicable"})
        self.assertEqual(by_path["savepoint.md"]["freshness"], {"state": "not_applicable"})

        (self.repo / "src/auth.py").write_text("def login():\n    return False\n", encoding="utf-8")
        stale = search.search_vault(self.vault, "token")
        stale_by_path = {item["path"]: item for item in stale["results"]}
        self.assertEqual(stale_by_path["projects/demo/compiled/auth.md"]["freshness"]["state"], "review_needed")
        self.assertEqual(stale_by_path["wisdom/backed.md"]["freshness"]["state"], "review_needed")
        self.assertEqual(stale_by_path["wisdom.md"]["freshness"], {"state": "not_applicable"})

    def test_only_top_k_hits_are_checked_with_git(self):
        for i in range(5):
            self._write_compiled(f"n{i}.md", f"Auth Note {i}", "sharedkeyword details.")
        import sources

        with mock.patch.object(sources, "check_note", wraps=sources.check_note) as spy:
            report = search.search_vault(self.vault, "sharedkeyword", limit=2)
        self.assertEqual(len(report["results"]), 2)
        self.assertEqual(report["total_matches"], 5)
        self.assertEqual(spy.call_count, 2)

    def test_unconfigured_vault_returns_unconfigured_state(self):
        self._write_compiled("auth.md", "Auth", "tokenflow")
        self.cfg.unlink()
        report = search.search_vault(self.vault, "tokenflow")
        self.assertEqual(report["results"][0]["freshness"], {"state": "unconfigured"})

    def test_missing_pyyaml_returns_unavailable_without_pyyaml_in_subprocess(self):
        self._write_compiled("auth.md", "Ödeme Akışı", "İade token kontrolü.")
        code = (
            "import json, sys\n"
            f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
            "sys.modules['yaml'] = None\n"
            "import search\n"
            f"res = search.search_vault({str(self.vault)!r}, 'iade')\n"
            "print(json.dumps(res))\n"
        )
        proc = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, check=True)
        payload = json.loads(proc.stdout)
        self.assertEqual(len(payload["results"]), 1)
        self.assertEqual(payload["results"][0]["freshness"], {"state": "unavailable_without_pyyaml"})

    def test_supports_v2_load_config_machines_path_signature(self):
        self._write_compiled("auth.md", "Auth", "machinetest")
        captured = {}

        def fake_load(path, *, machines_path=None):
            captured["path"] = path
            captured["machines_path"] = machines_path
            return {"project_root": self.repos_root, "repos": {"demo": self.repo}, "preferences": {}}

        machines = self.root / "machines.toml"
        with mock.patch.object(search.config_mod, "load_config", new=fake_load):
            report = search.search_vault(self.vault, "machinetest", machines_path=machines)
        self.assertEqual(captured["machines_path"], machines)
        self.assertEqual(report["results"][0]["freshness"]["state"], "no_tracked_source_change_detected")

    def test_duplicate_yaml_type_key_never_bypasses_freshness(self):
        dup = self.vault / "projects" / "demo" / "dup-type.md"
        dup.write_text(
            "---\ntitle: Duplicate Type Needle\ntype: compiled\ntype: written\nrepo: demo\n"
            f"source_paths:\n  - src/auth.py\nsource_commit: {self.commit}\nverified_on: 2026-03-01\n---\n\nduptypeneedle\n",
            encoding="utf-8",
        )
        res_yaml = search.search_vault(self.vault, "duptypeneedle", check_freshness=True)
        self.assertEqual(len(res_yaml["results"]), 1)
        self.assertEqual(res_yaml["results"][0]["freshness"]["state"], "cannot_verify")
        self.assertTrue(any("unique" in r for r in res_yaml["results"][0]["freshness"]["reasons"]))

        with mock.patch.dict(sys.modules, {"yaml": None}):
            res_stdlib = search.search_vault(self.vault, "duptypeneedle", check_freshness=True)
        self.assertEqual(res_stdlib["results"][0]["freshness"]["state"], "cannot_verify")
        self.assertTrue(any("unique" in r for r in res_stdlib["results"][0]["freshness"]["reasons"]))

    def test_symlinked_explicit_config_rejected(self):
        self._write_compiled("auth.md", "Auth", "cfglinkneedle")
        with mock.patch.object(search, "is_link", side_effect=lambda p: Path(p).name == "vault.toml"):
            res = search.search_vault(self.vault, "cfglinkneedle", config_path=self.cfg)
        self.assertEqual(res["results"][0]["freshness"]["state"], "cannot_verify")
        self.assertTrue(any("symlink" in r for r in res["results"][0]["freshness"]["reasons"]))

    def test_qmd_backend_missing_binary_and_containment(self):
        self._write_compiled("auth.md", "Auth", "qmdhit")
        real_run = subprocess.run

        def missing_qmd(cmd, *args, **kwargs):
            if cmd and cmd[0] == "qmd":
                raise FileNotFoundError("qmd")
            return real_run(cmd, *args, **kwargs)

        with mock.patch.object(search.subprocess, "run", side_effect=missing_qmd):
            with self.assertRaisesRegex(RuntimeError, "qmd"):
                search.search_vault(self.vault, "qmdhit", backend="qmd")

        outside = self.root / "escape.md"
        outside.write_text("# Secret\n", encoding="utf-8")
        for hidden_dir in (".obsidian", ".git", "node_modules"):
            folder = self.vault / hidden_dir
            folder.mkdir(exist_ok=True)
            (folder / "hidden.md").write_text("# Hidden\n", encoding="utf-8")
        fake_stdout = json.dumps(
            [
                {"path": str(outside), "score": 9.9},
                {"path": "../escape.md", "score": 8.8},
                {"path": ".obsidian/hidden.md", "score": 7.7},
                {"path": ".git/hidden.md", "score": 7.6},
                {"path": "node_modules/hidden.md", "score": 7.5},
                {"path": "file://evil.example/share/note.md", "score": 7.4},
                {"path": "projects/demo/compiled/auth.md", "score": 5.5},
            ]
        )
        fake_proc = subprocess.CompletedProcess(["qmd"], 0, stdout=fake_stdout, stderr="")
        captured_cmds = []

        def fake_qmd(cmd, *args, **kwargs):
            if cmd and cmd[0] == "qmd":
                captured_cmds.append(list(cmd))
                return fake_proc
            return real_run(cmd, *args, **kwargs)

        with mock.patch.object(search.subprocess, "run", side_effect=fake_qmd):
            report = search.search_vault(self.vault, "--collection=evil", backend="qmd")
        self.assertEqual(captured_cmds, [["qmd", "query", "--json", "--", "--collection=evil"]])
        self.assertEqual([r["path"] for r in report["results"]], ["projects/demo/compiled/auth.md"])
        self.assertEqual(report["results"][0]["freshness"]["state"], "no_tracked_source_change_detected")

    def test_500_note_in_memory_latency_sanity(self):
        bulk = self.vault / "bulk"
        bulk.mkdir()
        for i in range(499):
            (bulk / f"note-{i:03d}.md").write_text(
                f"---\ntitle: Service Note {i}\ntype: written\ntags: [service, area-{i % 10}]\n---\n\n"
                f"# Overview {i}\n\nStandard architecture documentation block {i} covering workers and routing.\n",
                encoding="utf-8",
            )
        (bulk / "target.md").write_text(
            "---\ntitle: Özel İade Kuralları\ntype: written\ntags: [odeme]\n---\n\n# İade\n\nBenzersiz müşteri akışı.\n",
            encoding="utf-8",
        )
        start = time.perf_counter()
        report = search.search_vault(self.vault, "ozel iade musteri", check_freshness=False)
        elapsed = time.perf_counter() - start
        self.assertGreaterEqual(report["total_indexed"], 500)
        self.assertEqual(report["results"][0]["path"], "bulk/target.md")
        self.assertLess(elapsed, 15.0, f"500-note search took {elapsed:.2f}s")

    def test_skips_top_level_templates_and_example_and_isolates_surrogate_and_handles_8dot3_and_broken_config(self):
        # 1) Top-level templates/ and example/ skipped, while nested projects/.../templates/ is kept
        (self.vault / "templates").mkdir()
        (self.vault / "templates/Area note.md").write_text("# Boilernoise Area\n", encoding="utf-8")
        (self.vault / "example/shelf").mkdir(parents=True)
        (self.vault / "example/shelf/shelf.md").write_text("# Boilernoise Shelf\n", encoding="utf-8")
        (self.notes_dir / "templates").mkdir()
        (self.notes_dir / "templates/email.md").write_text(
            "---\ntitle: Email Template\ntype: written\nrepo: demo\n---\n\nBoilernoise real project template.\n",
            encoding="utf-8",
        )
        res = search.search_vault(self.vault, "boilernoise", check_freshness=False)
        self.assertEqual([r["path"] for r in res["results"]], ["projects/demo/compiled/templates/email.md"])

        # 2) Poisoned surrogate escape in one note does not crash stdlib FTS5 search
        (self.vault / "poison.md").write_text(
            '---\ntitle: "Poison \\uD800"\ntype: compiled\nrepo: demo\n---\n\nsurrogateneedle\n',
            encoding="utf-8",
        )
        (self.vault / "healthy.md").write_text(
            "---\ntitle: Healthy\ntype: written\n---\n\nsurrogateneedle\n",
            encoding="utf-8",
        )
        with mock.patch.dict(sys.modules, {"yaml": None}):
            s_res = search.search_vault(self.vault, "surrogateneedle", check_freshness=True)
        self.assertIn("healthy.md", {r["path"] for r in s_res["results"]})

        # 3) Windows 8.3 short path resolved by _resolve_qmd_path
        if os.name == "nt":
            import ctypes

            long_vault = self.root / "VeryLongVaultDirectoryForQmdShortPath"
            long_sub = long_vault / "projects/demo/compiled"
            long_sub.mkdir(parents=True)
            long_note = long_sub / "auth.md"
            long_note.write_text("# Auth\n", encoding="utf-8")
            buf = ctypes.create_unicode_buffer(512)
            rc = ctypes.windll.kernel32.GetShortPathNameW(str(long_note), buf, 512)
            if rc and Path(buf.value) != long_note:
                resolved_qmd = search._resolve_qmd_path(long_vault.resolve(), buf.value)
                self.assertEqual(resolved_qmd, long_note.resolve())

        # 4) Broken --config and empty --vault in search.main fail rc=2 without indexing parent/cwd
        fake_home = self.root / "fake_home_leak"
        fake_home.mkdir()
        (fake_home / "private.md").write_text("# TopSecretHomeToken\n", encoding="utf-8")
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc_cfg = search.main(["TopSecretHomeToken", "--config", str(fake_home / "typo.toml"), "--no-freshness"])
        self.assertEqual(rc_cfg, 2)
        self.assertNotIn("TopSecretHomeToken", out_buf.getvalue())

        err_empty = io.StringIO()
        with contextlib.redirect_stderr(err_empty):
            rc_empty = search.main(["needle", "--vault", ""])
        self.assertEqual(rc_empty, 2)


if __name__ == "__main__":
    unittest.main()
