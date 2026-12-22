import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = ROOT / "core/scripts"
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from _platform import can_create_symlinks  # noqa: E402
import config as config_mod  # noqa: E402
import links as links_mod  # noqa: E402
import lint as lint_mod  # noqa: E402
import refresh as refresh_mod  # noqa: E402
import sources as sources_mod  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()


def _make_objects_writable(repo: Path) -> None:
    git_dir = repo / ".git"
    if git_dir.is_dir():
        for obj in git_dir.rglob("*"):
            if obj.is_file():
                os.chmod(obj, stat.S_IWRITE | stat.S_IREAD)


def _call_main(module, *args) -> types.SimpleNamespace:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = module.main([*map(str, args)])
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    return types.SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr=err.getvalue())


class BrownfieldGitAndWikilinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tpl_temp = tempfile.TemporaryDirectory()
        tpl_root = Path(cls._tpl_temp.name).resolve()

        # 1. Unified 2-commit brownfield template repository:
        #    _c1: src/api/refunds/{a.py,b.py} + src/pay.py
        #    _c2 (HEAD): git mv src/pay.py -> src/billing/pay.py + both refund files updated
        cls._tpl_repo = tpl_root / "repo"
        cls._tpl_repo.mkdir()
        subprocess.run(["git", "init", "--quiet", "--template=", str(cls._tpl_repo)], check=True)
        (cls._tpl_repo / ".gitignore").write_text(
            "__pycache__/\nnode_modules/\n.pytest_cache/\ndist/\n.env\n",
            encoding="utf-8",
            newline="\n",
        )
        (cls._tpl_repo / "src/api/refunds").mkdir(parents=True)
        (cls._tpl_repo / "src/api/refunds/a.py").write_text("def refund_a():\n    return 1\n", encoding="utf-8", newline="\n")
        (cls._tpl_repo / "src/api/refunds/b.py").write_text("def refund_b():\n    return 2\n", encoding="utf-8", newline="\n")
        (cls._tpl_repo / "src/pay.py").write_text("def pay():\n    return True\n", encoding="utf-8", newline="\n")
        _git(cls._tpl_repo, "add", "-A")
        _git(cls._tpl_repo, "commit", "--quiet", "-m", "initial baseline")
        cls._c1 = _git(cls._tpl_repo, "rev-parse", "HEAD")

        (cls._tpl_repo / "src/billing").mkdir(parents=True)
        _git(cls._tpl_repo, "mv", "src/pay.py", "src/billing/pay.py")
        (cls._tpl_repo / "src/api/refunds/a.py").write_text("def refund_a():\n    return 11\n", encoding="utf-8", newline="\n")
        (cls._tpl_repo / "src/api/refunds/b.py").write_text("def refund_b():\n    return 22\n", encoding="utf-8", newline="\n")
        _git(cls._tpl_repo, "add", "-A")
        _git(cls._tpl_repo, "commit", "--quiet", "-m", "move pay.py and update refunds")
        cls._c2 = _git(cls._tpl_repo, "rev-parse", "HEAD")
        cls._dir_changed_head = cls._c2

        # Non-ancestor pre-rebase commit object + pruned post-squash-merge commit SHA in _tpl_repo
        c1_tree = _git(cls._tpl_repo, "rev-parse", f"{cls._c1}^{{tree}}")
        cls._non_ancestor_sha = _git(cls._tpl_repo, "commit-tree", c1_tree, "-p", cls._c1, "-m", "pre-rebase commit")
        cls._squashed_orphan_sha = _git(
            cls._tpl_repo, "commit-tree", c1_tree, "-p", cls._c1, "-m", "feature work before squash"
        )
        orphan_obj = cls._tpl_repo / ".git/objects" / cls._squashed_orphan_sha[:2] / cls._squashed_orphan_sha[2:]
        os.chmod(orphan_obj, stat.S_IWRITE | stat.S_IREAD)
        orphan_obj.unlink()
        cls._squashed_head = cls._c2
        (cls._tpl_repo / ".env").write_text("SECRET_KEY=hunter2\n", encoding="utf-8", newline="\n")

        # 2. Shallow clone fixture (.git/shallow anchored at _c2, missing _c1)
        cls._tpl_shallow = tpl_root / "shallow"
        shutil.copytree(cls._tpl_repo, cls._tpl_shallow)
        (cls._tpl_shallow / ".git/shallow").write_text(f"{cls._c2}\n", encoding="utf-8", newline="\n")
        c1_obj = cls._tpl_shallow / ".git/objects" / cls._c1[:2] / cls._c1[2:]
        os.chmod(c1_obj, stat.S_IWRITE | stat.S_IREAD)
        c1_obj.unlink()

        # 3. Mutable working copy shared sequentially across mutating tests (reset cleanly per use)
        cls._work_repo = tpl_root / "work"
        shutil.copytree(cls._tpl_repo, cls._work_repo)

        cls._tl_cache = {}
        for repo_dir in (cls._tpl_repo, cls._tpl_shallow, cls._work_repo):
            _make_objects_writable(repo_dir)

    @classmethod
    def tearDownClass(cls):
        cls._tpl_temp.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.vault = self.base / "vault"
        (self.vault / "projects/api-python/compiled").mkdir(parents=True)
        (self.vault / "projects/contracts").mkdir(parents=True)
        (self.vault / "wisdom/decisions").mkdir(parents=True)

    def _copy_repo(self, src: Path, name: str = "api-python") -> Path:
        dest = self.base / name
        shutil.copytree(src, dest)
        return dest

    def _write_vault_config(self, repo_path: Path | str = "api-python") -> Path:
        cfg_path = self.vault / "vault.toml"
        rendered = repo_path.as_posix() if isinstance(repo_path, Path) else repo_path
        cfg_path.write_text(
            f'schema_version = 1\n'
            f'[workspace]\nproject_root = ".."\n'
            f'[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n'
            f'[repos.api-python]\npath = "{rendered}"\n',
            encoding="utf-8",
            newline="\n",
        )
        return cfg_path

    # ------------------------------------------------------------------
    # (A) Directory source_paths with .gitignore'd artifacts, shallow & submodule
    # ------------------------------------------------------------------
    def test_a1_directory_scope_allows_gitignored_build_artifacts_and_detects_tracked_changes(self):
        repo = self._work_repo
        cfg_path = self._write_vault_config(repo)
        cfg = config_mod.load_config(cfg_path)

        # Populate gitignored build/cache artifacts inside declared directory scope
        pycache = repo / "src/api/refunds/__pycache__"
        pycache.mkdir(parents=True, exist_ok=True)
        (pycache / "service.cpython-312.pyc").write_bytes(b"\xcb\r\r\nfake-bytecode")
        node_mod = repo / "src/api/refunds/node_modules/helper"
        node_mod.mkdir(parents=True, exist_ok=True)
        (node_mod / "index.js").write_text("module.exports = {};\n", encoding="utf-8", newline="\n")
        self.addCleanup(lambda: shutil.rmtree(pycache, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(repo / "src/api/refunds/node_modules", ignore_errors=True))

        note = self.vault / "projects/api-python/compiled/Refunds.md"
        note.write_text(
            f"---\n"
            f"title: Refunds\n"
            f"type: compiled\n"
            f"repo: api-python\n"
            f'source_paths: ["src/api/refunds"]\n'
            f"source_commit: {self._c2}\n"
            f"verified_on: 2026-11-01\n"
            f"---\n"
            f"# Refunds\n",
            encoding="utf-8",
            newline="\n",
        )

        # Must pass in both direct mode (repo_cache=None) and batch mode (repo_cache={})
        res_direct, skipped = sources_mod.check_note(cfg, note, toplevel_cache=self._tl_cache)
        self.assertIsNone(skipped)
        self.assertEqual(res_direct["state"], "no_tracked_source_change_detected", res_direct)

        cache = {}
        res_cached, _ = sources_mod.check_note(cfg, note, repo_cache=cache, toplevel_cache=self._tl_cache)
        self.assertEqual(res_cached["state"], "no_tracked_source_change_detected", res_cached)

        # Modifying a tracked .py file in the same directory must report review_needed
        a_py = repo / "src/api/refunds/a.py"
        orig_a = a_py.read_text(encoding="utf-8")
        self.addCleanup(lambda: a_py.write_text(orig_a, encoding="utf-8", newline="\n"))
        a_py.write_text("def refund_a():\n    return 99\n", encoding="utf-8", newline="\n")
        res_changed, _ = sources_mod.check_note(cfg, note, toplevel_cache=self._tl_cache)
        self.assertEqual(res_changed["state"], "review_needed", res_changed)
        self.assertEqual(
            res_changed["affected_paths"],
            [{"path": "src/api/refunds/a.py", "changes": ["unstaged"]}],
        )

    def test_a2_explicit_gitignored_file_scope_still_reports_cannot_verify(self):
        cfg_path = self._write_vault_config(self._tpl_repo)
        cfg = config_mod.load_config(cfg_path)

        note = self.vault / "projects/api-python/compiled/EnvNote.md"
        note.write_text(
            f"---\n"
            f"title: EnvNote\n"
            f"type: compiled\n"
            f"repo: api-python\n"
            f'source_paths: [".env"]\n'
            f"source_commit: {self._c2}\n"
            f"verified_on: 2026-11-01\n"
            f"---\n"
            f"Secrets are never verified.\n",
            encoding="utf-8",
            newline="\n",
        )
        res, _ = sources_mod.check_note(cfg, note, toplevel_cache=self._tl_cache)
        self.assertEqual(res["state"], "cannot_verify", res)
        self.assertTrue(
            any("no Git-visible source evidence for scope: '.env'" in r for r in res["reasons"]),
            res["reasons"],
        )

    def test_a3_shallow_clone_and_submodule_scope_report_actionable_reasons(self):
        cfg_shallow = {"repos": {"api-python": self._tpl_shallow}}
        note = self.vault / "projects/api-python/compiled/Shallow.md"
        note.write_text(
            f"---\n"
            f"title: Shallow\n"
            f"type: compiled\n"
            f"repo: api-python\n"
            f'source_paths: ["src/api/refunds"]\n'
            f"source_commit: {self._c1}\n"
            f"verified_on: 2026-11-01\n"
            f"---\n",
            encoding="utf-8",
            newline="\n",
        )
        res_shallow, _ = sources_mod.check_note(cfg_shallow, note, toplevel_cache=self._tl_cache)
        self.assertEqual(res_shallow["state"], "cannot_verify", res_shallow)
        self.assertTrue(
            any("shallow" in r.lower() for r in res_shallow["reasons"]),
            res_shallow["reasons"],
        )

        # 160000 submodule gitlink in scope (both direct submodule path and nested file inside submodule)
        _git(self._work_repo, "update-index", "--add", "--cacheinfo", f"160000,{self._c1},src/vendor_sub")
        self.addCleanup(lambda: _git(self._work_repo, "update-index", "--force-remove", "src/vendor_sub"))
        cfg_sub = {"repos": {"api-python": self._work_repo}}
        sub_cache = {}
        for scope in ("src/vendor_sub", "src/vendor_sub/inner.py"):
            with self.subTest(scope=scope):
                note.write_text(
                    f"---\n"
                    f"title: Submod\n"
                    f"type: compiled\n"
                    f"repo: api-python\n"
                    f'source_paths: ["{scope}"]\n'
                    f"source_commit: {self._c2}\n"
                    f"verified_on: 2026-11-01\n"
                    f"---\n",
                    encoding="utf-8",
                    newline="\n",
                )
                res_direct, _ = sources_mod.check_note(cfg_sub, note, toplevel_cache=self._tl_cache)
                self.assertEqual(res_direct["state"], "cannot_verify", res_direct)
                self.assertTrue(
                    any("submodule" in r.lower() for r in res_direct["reasons"]),
                    res_direct["reasons"],
                )
                res_cached, _ = sources_mod.check_note(cfg_sub, note, repo_cache=sub_cache, toplevel_cache=self._tl_cache)
                self.assertEqual(res_cached["state"], "cannot_verify", res_cached)
                self.assertTrue(
                    any("submodule" in r.lower() for r in res_cached["reasons"]),
                    res_cached["reasons"],
                )

    # ------------------------------------------------------------------
    # (B) Cross-layer wisdom/ <-> projects/ Obsidian [[wikilink]] & aliases
    # ------------------------------------------------------------------
    def _populate_cross_layer_vault(self):
        cfg_path = self._write_vault_config(self._tpl_repo)

        refund_service = self.vault / "projects/api-python/compiled/API Python - Refund Service.md"
        refund_service.write_text(
            f"---\n"
            f"title: API Python - Refund Service\n"
            f"type: compiled\n"
            f"repo: api-python\n"
            f'source_paths: ["src/api/refunds"]\n'
            f"source_commit: {self._c2}\n"
            f"verified_on: 2026-11-01\n"
            f'aliases: ["RefundAlias"]\n'
            f"---\n"
            f"# Refund Service\n\n"
            f"Governed by [[adr]] (also [[wisdom/decisions/adr]]).\n",
            encoding="utf-8",
            newline="\n",
        )
        refund_contract = self.vault / "projects/contracts/Refund Contract.md"
        refund_contract.write_text(
            f"---\n"
            f"title: Refund Contract\n"
            f"type: compiled\n"
            f"repo: api-python\n"
            f'source_paths: ["src/billing/pay.py"]\n'
            f"source_commit: {self._c2}\n"
            f"verified_on: 2026-11-01\n"
            f"---\n"
            f"# Refund Contract\n",
            encoding="utf-8",
            newline="\n",
        )
        adr = self.vault / "wisdom/decisions/adr.md"
        adr.write_text(
            "---\n"
            "title: Refund Idempotency ADR\n"
            "type: wisdom\n"
            "validity: current\n"
            "---\n"
            "Links across vault layers:\n"
            "- [[API Python - Refund Service]]\n"
            "- [[projects/api-python/compiled/API Python - Refund Service]]\n"
            "- [[../../projects/contracts/Refund Contract]]\n"
            "- [[RefundAlias]]\n",
            encoding="utf-8",
            newline="\n",
        )
        return cfg_path, refund_service, refund_contract, adr

    def test_b1_cross_layer_wikilinks_and_aliases_pass_links_and_lint(self):
        cfg_path, _, _, _ = self._populate_cross_layer_vault()

        links_res = _call_main(links_mod, self.vault)
        self.assertEqual(links_res.returncode, 0, links_res.stdout + links_res.stderr)
        self.assertEqual(json.loads(links_res.stdout)["findings"], [])

        lint_res = _call_main(lint_mod, cfg_path, self.vault / "projects")
        self.assertEqual(lint_res.returncode, 0, lint_res.stdout + lint_res.stderr)
        self.assertEqual(json.loads(lint_res.stdout)["findings"], [])

    def test_b2_broken_wikilink_and_symlinked_note_are_caught_as_findings(self):
        cfg_path, refund_service, _, adr = self._populate_cross_layer_vault()

        # 1. Broken [[NonExistentNote]] wikilink fails both links.py and lint.py with exit 1
        orig_adr = adr.read_text(encoding="utf-8")
        adr.write_text(orig_adr + "- [[NonExistentNote]]\n", encoding="utf-8", newline="\n")

        links_broken = _call_main(links_mod, self.vault)
        self.assertEqual(links_broken.returncode, 1)
        self.assertTrue(
            any(f.get("target") == "NonExistentNote" for f in json.loads(links_broken.stdout)["findings"]),
            links_broken.stdout,
        )

        lint_broken = _call_main(lint_mod, cfg_path, self.vault / "projects")
        self.assertEqual(lint_broken.returncode, 1)
        self.assertTrue(
            any(f.get("target") == "NonExistentNote" for f in json.loads(lint_broken.stdout)["findings"]),
            lint_broken.stdout,
        )
        adr.write_text(orig_adr, encoding="utf-8", newline="\n")

        # 2. Symlinked note is caught as a finding (exit 1)
        sym_note = self.vault / "wisdom/decisions/sym.md"
        if can_create_symlinks():
            sym_note.symlink_to(refund_service)
            self.assertEqual(_call_main(links_mod, self.vault).returncode, 1)
            lint_sym = _call_main(lint_mod, cfg_path, self.vault / "projects")
            self.assertEqual(lint_sym.returncode, 1)
            self.assertTrue(
                any("symlinked" in f["reason"] for f in json.loads(lint_sym.stdout)["findings"]),
                lint_sym.stdout,
            )
        else:
            sym_note.write_text(orig_adr, encoding="utf-8", newline="\n")
            real_is_link = lint_mod.is_link
            fake_is_link = lambda p: True if Path(p).resolve() == sym_note.resolve() else real_is_link(p)
            with patch.object(links_mod, "is_link", fake_is_link), patch.object(lint_mod, "is_link", fake_is_link):
                self.assertEqual(_call_main(links_mod, self.vault).returncode, 1)
                lint_sym = _call_main(lint_mod, cfg_path, self.vault / "projects")
                self.assertEqual(lint_sym.returncode, 1)
                self.assertTrue(
                    any("symlinked" in f["reason"] for f in json.loads(lint_sym.stdout)["findings"]),
                    lint_sym.stdout,
                )

    # ------------------------------------------------------------------
    # (C) Post-git-mv refresh.py dry-run / --apply parity & directory --inspected
    # ------------------------------------------------------------------
    def test_c1_post_git_mv_refresh_dry_run_refuses_matching_apply(self):
        cfg_path = self._write_vault_config(self._tpl_repo)

        note = self.vault / "projects/api-python/compiled/Pay.md"
        note.write_text(
            f"---\n"
            f"title: Pay\n"
            f"type: compiled\n"
            f"repo: api-python\n"
            f'source_paths: ["src/pay.py"]\n'
            f"source_commit: {self._c1}\n"
            f"verified_on: 2026-11-01\n"
            f"---\n"
            f"# Pay\n",
            encoding="utf-8",
            newline="\n",
        )
        before = hashlib.sha256(note.read_bytes()).hexdigest()

        # Dry-run (without --apply) MUST refuse with exit 1 mentioning 'src/pay.py' and HEAD
        dry = _call_main(refresh_mod, cfg_path, note, "--inspected", "src/pay.py")
        self.assertEqual(dry.returncode, 1, dry.stdout + dry.stderr)
        dry_err = json.loads(dry.stderr)
        self.assertEqual(dry_err["status"], "refused")
        self.assertIn("'src/pay.py'", dry_err["reason"])
        self.assertIn("HEAD", dry_err["reason"])

        # --apply MUST refuse with the same actionable reason without touching the note
        with self.assertRaises(refresh_mod.Refusal) as app_ctx:
            refresh_mod.refresh(
                cfg_path, note, ["src/pay.py"], None, True, toplevel_cache=self._tl_cache
            )
        self.assertEqual(str(app_ctx.exception), dry_err["reason"])
        self.assertEqual(hashlib.sha256(note.read_bytes()).hexdigest(), before)

    def test_c2_directory_inspected_prefix_matching_accepted(self):
        cfg_path = self._write_vault_config(self._tpl_repo)

        # Direct unit check of _check_affected prefix matching vs partial omission
        affected = [
            {"path": "src/api/refunds/a.py", "changes": ["committed"]},
            {"path": "src/api/refunds/b.py", "changes": ["committed"]},
        ]
        with self.assertRaises(refresh_mod.Refusal) as partial_ctx:
            refresh_mod._check_affected(affected, {"src/api/refunds/a.py"})
        self.assertIn("src/api/refunds/b.py", str(partial_ctx.exception))
        refresh_mod._check_affected(affected, {"src/api/refunds"})
        refresh_mod._check_affected(affected, {"src/api/refunds/a.py", "src/api/refunds/b.py"})

        # End-to-end refresh with directory --inspected src/api/refunds
        note = self.vault / "projects/api-python/compiled/RefundDir.md"
        note.write_text(
            f"---\n"
            f"title: RefundDir\n"
            f"type: compiled\n"
            f"repo: api-python\n"
            f'source_paths: ["src/api/refunds"]\n'
            f"source_commit: {self._c1}\n"
            f"verified_on: 2026-11-01\n"
            f"---\n"
            f"# RefundDir\n",
            encoding="utf-8",
            newline="\n",
        )
        payload = refresh_mod.refresh(
            cfg_path,
            note,
            ["src/api/refunds"],
            "2026-11-08",
            True,
            toplevel_cache=self._tl_cache,
        )
        self.assertEqual(payload["status"], "refreshed")
        self.assertEqual(payload["source_commit"], {"from": self._c1, "to": self._dir_changed_head})

    # ------------------------------------------------------------------
    # (D) Post-squash-merge / rebase recovery (refresh.py --reverify)
    # ------------------------------------------------------------------
    def test_d1_squash_merge_gc_and_rebase_reverify_reanchors_cleanly(self):
        cfg_path = self._write_vault_config(self._tpl_repo)
        cfg = config_mod.load_config(cfg_path)

        note = self.vault / "projects/api-python/compiled/Reverify-gc.md"
        note.write_text(
            f"---\n"
            f"title: Reverify GC\n"
            f"type: compiled\n"
            f"repo: api-python\n"
            f'source_paths: ["src/api/refunds", "src/billing/pay.py"]\n'
            f"source_commit: {self._squashed_orphan_sha}\n"
            f"verified_on: 2026-11-01\n"
            f"---\n"
            f"# Reverify\n",
            encoding="utf-8",
            newline="\n",
        )

        # Normal refresh.py refuses and hints about --reverify (when state == cannot_verify)
        with self.assertRaises(refresh_mod.Refusal) as norm_ctx:
            refresh_mod.plan(
                cfg, note, {"src/api/refunds", "src/billing/pay.py"}, None, toplevel_cache=self._tl_cache
            )
        self.assertIn("--reverify", str(norm_ctx.exception))

        # --reverify dry-run plan succeeds without touching disk
        before = hashlib.sha256(note.read_bytes()).hexdigest()
        _, dry_change = refresh_mod.plan(
            cfg,
            note,
            {"src/api/refunds", "src/billing/pay.py"},
            "2026-11-12",
            reverify=True,
            toplevel_cache=self._tl_cache,
        )
        self.assertEqual(dry_change["source_commit"], self._squashed_head)
        self.assertEqual(hashlib.sha256(note.read_bytes()).hexdigest(), before)

        # CLI --reverify --apply re-anchors source_commit to HEAD, updates verified_on, and confirms freshness
        app = _call_main(
            refresh_mod,
            cfg_path,
            note,
            "--reverify",
            "--inspected",
            "src/api/refunds",
            "src/billing/pay.py",
            "--date",
            "2026-11-12",
            "--apply",
        )
        self.assertEqual(app.returncode, 0, app.stderr)
        app_payload = json.loads(app.stdout)
        self.assertEqual((app_payload["status"], app_payload["applied"]), ("refreshed", True))
        self.assertEqual(app_payload["source_commit"], {"from": self._squashed_orphan_sha, "to": self._squashed_head})
        self.assertEqual(app_payload["verified_on"], {"from": "2026-11-01", "to": "2026-11-12"})

        # Non-ancestor (post-rebase) baseline commit also hints --reverify on normal plan and recovers via reverify=True
        rebase_note = self.vault / "projects/api-python/compiled/Reverify-rebase.md"
        rebase_note.write_text(
            f"---\n"
            f"title: Reverify Rebase\n"
            f"type: compiled\n"
            f"repo: api-python\n"
            f'source_paths: ["src/api/refunds", "src/billing/pay.py"]\n'
            f"source_commit: {self._non_ancestor_sha}\n"
            f"verified_on: 2026-11-01\n"
            f"---\n",
            encoding="utf-8",
            newline="\n",
        )
        with self.assertRaises(refresh_mod.Refusal) as reb_err:
            refresh_mod.plan(
                cfg, rebase_note, {"src/api/refunds", "src/billing/pay.py"}, "2026-11-12", toplevel_cache=self._tl_cache
            )
        self.assertIn("--reverify", str(reb_err.exception))
        _, reb_change = refresh_mod.plan(
            cfg,
            rebase_note,
            {"src/api/refunds", "src/billing/pay.py"},
            "2026-11-12",
            reverify=True,
            toplevel_cache=self._tl_cache,
        )
        self.assertEqual(reb_change["source_commit"], self._squashed_head)

    def test_d2_reverify_refuses_omitted_declared_paths_dirty_worktree_missing_head_path_and_unmapped_repo(self):
        cfg_clean_path = self._write_vault_config(self._tpl_repo)
        cfg_clean = config_mod.load_config(cfg_clean_path)

        note = self.vault / "projects/api-python/compiled/ReverifyNeg.md"
        note.write_text(
            f"---\n"
            f"title: ReverifyNeg\n"
            f"type: compiled\n"
            f"repo: api-python\n"
            f'source_paths: ["src/api/refunds", "src/billing/pay.py"]\n'
            f"source_commit: {self._squashed_orphan_sha}\n"
            f"verified_on: 2026-11-01\n"
            f"---\n"
            f"# ReverifyNeg\n",
            encoding="utf-8",
            newline="\n",
        )
        before = hashlib.sha256(note.read_bytes()).hexdigest()

        # 1. --inspected omits 'src/billing/pay.py' -> CLI refused (exit 1)
        omit = _call_main(
            refresh_mod, cfg_clean_path, note, "--reverify", "--inspected", "src/api/refunds", "--apply"
        )
        self.assertEqual(omit.returncode, 1)
        self.assertEqual(json.loads(omit.stderr)["status"], "refused")
        self.assertIn("src/billing/pay.py", json.loads(omit.stderr)["reason"])
        self.assertEqual(hashlib.sha256(note.read_bytes()).hexdigest(), before)

        # 2. Declared path missing at HEAD -> refused
        gone_note = self.vault / "projects/api-python/compiled/GoneAtHead.md"
        gone_note.write_text(
            f"---\n"
            f"title: GoneAtHead\n"
            f"type: compiled\n"
            f"repo: api-python\n"
            f'source_paths: ["src/does_not_exist.py"]\n'
            f"source_commit: {self._squashed_orphan_sha}\n"
            f"verified_on: 2026-11-01\n"
            f"---\n",
            encoding="utf-8",
            newline="\n",
        )
        with self.assertRaises(refresh_mod.Refusal) as gone_ctx:
            refresh_mod.plan(
                cfg_clean, gone_note, {"src/does_not_exist.py"}, None, reverify=True, toplevel_cache=self._tl_cache
            )
        self.assertIn("no longer exists at HEAD", str(gone_ctx.exception))

        # 3. Unmapped repository & missing repo folder -> refused
        cfg_unmapped = {"repos": {}, "unmapped_repos": ["api-python"]}
        with self.assertRaises(refresh_mod.Refusal):
            refresh_mod.plan(
                cfg_unmapped,
                note,
                {"src/api/refunds", "src/billing/pay.py"},
                None,
                reverify=True,
                toplevel_cache=self._tl_cache,
            )

        cfg_missing = {"repos": {"api-python": self.base / "missing-repo-dir"}}
        with self.assertRaises(refresh_mod.Refusal):
            refresh_mod.plan(
                cfg_missing,
                note,
                {"src/api/refunds", "src/billing/pay.py"},
                None,
                reverify=True,
                toplevel_cache=self._tl_cache,
            )

        # 4. Dirty working tree in declared scope (untracked & unstaged) -> refused
        dirty_repo = self._work_repo
        cfg_dirty = {"repos": {"api-python": dirty_repo}}
        dirty_file = dirty_repo / "src/api/refunds/untracked_temp.py"
        dirty_file.write_text("x = 1\n", encoding="utf-8", newline="\n")
        try:
            with self.assertRaises(refresh_mod.Refusal) as untracked_ctx:
                refresh_mod.plan(
                    cfg_dirty,
                    note,
                    {"src/api/refunds", "src/billing/pay.py"},
                    None,
                    reverify=True,
                    toplevel_cache=self._tl_cache,
                )
            self.assertIn("clean working tree", str(untracked_ctx.exception))
        finally:
            dirty_file.unlink(missing_ok=True)

        pay_file = dirty_repo / "src/billing/pay.py"
        orig_pay = pay_file.read_text(encoding="utf-8")
        pay_file.write_text("# dirty\n" + orig_pay, encoding="utf-8", newline="\n")
        try:
            with self.assertRaises(refresh_mod.Refusal) as unstaged_ctx:
                refresh_mod.plan(
                    cfg_dirty,
                    note,
                    {"src/api/refunds", "src/billing/pay.py"},
                    None,
                    reverify=True,
                    toplevel_cache=self._tl_cache,
                )
            self.assertIn("clean working tree", str(unstaged_ctx.exception))
        finally:
            pay_file.write_text(orig_pay, encoding="utf-8", newline="\n")
        self.assertEqual(hashlib.sha256(note.read_bytes()).hexdigest(), before)


if __name__ == "__main__":
    unittest.main()
