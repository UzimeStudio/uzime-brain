import ast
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
import unicodedata
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core" / "scripts"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import _common  # noqa: E402
import cli as cli_mod  # noqa: E402
import config as config_mod  # noqa: E402
import mcp as mcp_mod  # noqa: E402
import refresh as refresh_mod  # noqa: E402
import search as search_mod  # noqa: E402
import setup as setup_mod  # noqa: E402
import sources as sources_mod  # noqa: E402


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


class PackageImportAndMcpSdkCoexistenceTests(unittest.TestCase):
    OWNED_QUALIFIED_SCRIPTS = (
        "cli.py",
        "mcp.py",
        "search.py",
        "savepoint.py",
        "setup.py",
        "migrate.py",
        "pick.py",
        "refresh.py",
    )

    def test_preloaded_external_mcp_sdk_coexists_with_cli_and_module_identity(self):
        code = (
            "import io, sys, types\n"
            "from contextlib import redirect_stdout\n"
            f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "ext_mcp = types.ModuleType('mcp')\n"
            "ext_mcp.EXTERNAL_SDK = True\n"
            "sys.modules['mcp'] = ext_mcp\n"
            "import _common\n"
            "from core.scripts import install\n"
            "assert install.Refusal is _common.Refusal, 'Refusal class split across import styles'\n"
            "assert sys.modules.get('_common') is sys.modules.get('core.scripts._common')\n"
            "assert str(_common.PRODUCT) in sys.path\n"
            "import core.scripts.cli as cli\n"
            "buf = io.StringIO()\n"
            "try:\n"
            "    with redirect_stdout(buf):\n"
            "        cli.main(['--version'])\n"
            "except SystemExit as exc:\n"
            "    assert exc.code in (0, None), exc.code\n"
            "assert '0.2.0' in buf.getvalue(), buf.getvalue()\n"
            "assert sys.modules['mcp'] is ext_mcp\n"
            "print('COEXIST_OK')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        self.assertIn("COEXIST_OK", proc.stdout)

    def test_owned_scripts_use_package_qualified_sibling_imports(self):
        bare_siblings = {
            "_common",
            "_tz_win",
            "cli",
            "config",
            "demo",
            "index",
            "install",
            "links",
            "lint",
            "mcp",
            "migrate",
            "pick",
            "refresh",
            "review",
            "rules",
            "savepoint",
            "search",
            "setup",
            "sources",
            "workspace",
        }
        offenders = []
        for script_name in self.OWNED_QUALIFIED_SCRIPTS:
            tree = ast.parse((SCRIPTS / script_name).read_text(encoding="utf-8"), filename=script_name)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.split(".", 1)[0] in bare_siblings:
                            offenders.append(f"{script_name}:{node.lineno}: import {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    if node.module.split(".", 1)[0] in bare_siblings:
                        offenders.append(f"{script_name}:{node.lineno}: from {node.module} import ...")
        self.assertEqual(offenders, [], "\n".join(offenders))


class RefreshConcurrencyWorktreeAndMachinesLockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tpl_dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tpl_dir.cleanup)
        tpl_root = Path(cls._tpl_dir.name).resolve()
        cls._tpl_repo = tpl_root / "tpl-svc"
        cls._base_head = _init_repo(cls._tpl_repo, {"src/svc.py": "V = 1\n"})

        cls._wt_primary = cls._tpl_repo
        cls._wt_linked = tpl_root / "wt-linked" / "alpha-feat"
        cls._wt_linked.parent.mkdir(parents=True, exist_ok=True)
        _git(cls._wt_primary, "worktree", "add", "--quiet", "-b", "feat/refresh-wt", str(cls._wt_linked), "HEAD")
        (cls._wt_linked / "src" / "svc.py").write_text("V = 99\n", encoding="utf-8", newline="\n")
        _git(cls._wt_linked, "commit", "-am", "worktree commit", "--quiet")
        cls._wt_head = _git(cls._wt_linked, "rev-parse", "HEAD")

        cls._changed_repos = {f"service-{idx}": (cls._wt_linked, cls._wt_head) for idx in range(1, 5)}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()

    def test_four_parallel_refresh_repo_subprocesses_preserve_all_four_baselines(self):
        vault = self.base / "vault"
        contracts = vault / "projects" / "contracts"
        contracts.mkdir(parents=True)
        cfg_lines = [
            "schema_version = 1",
            "",
            "[workspace]",
            f"project_root = {json.dumps(self.base.as_posix())}",
            "",
            "[preferences]",
            'reading_language = "en"',
            'reply_language = "en"',
            'time_zone = "UTC"',
            "",
        ]
        src_lines = ["---", "title: Mesh Contract", "type: compiled", "sources:"]
        expected_heads = {}
        for rid, (rpath, new_head) in sorted(self._changed_repos.items()):
            cfg_lines.extend([f"[repos.{rid}]", f"path = {json.dumps(rpath.as_posix())}", ""])
            src_lines.extend(
                [
                    f"  - repo: {rid}",
                    "    paths:",
                    "      - src/svc.py",
                    f"    commit: {self._base_head}",
                    "    verified_on: 2026-12-01",
                ]
            )
            expected_heads[rid] = new_head
        src_lines.extend(["---", "", "Shared mesh contract.", ""])
        cfg_path = vault / "vault.toml"
        cfg_path.write_text("\n".join(cfg_lines), encoding="utf-8", newline="\n")
        note_path = contracts / "mesh.md"
        note_path.write_text("\n".join(src_lines), encoding="utf-8", newline="\n")

        barrier = threading.Barrier(4)

        def _run_one(rid: str) -> subprocess.CompletedProcess:
            barrier.wait(timeout=5.0)
            return subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(SCRIPTS / "refresh.py"),
                    str(cfg_path),
                    str(note_path),
                    "--repo",
                    rid,
                    "--inspected",
                    "src/svc.py",
                    "--date",
                    "2026-12-22",
                    "--apply",
                ],
                cwd=str(self.base),
                capture_output=True,
                text=True,
                encoding="utf-8",
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            procs = list(pool.map(_run_one, sorted(expected_heads)))

        for proc in procs:
            self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
            self.assertEqual(json.loads(proc.stdout)["status"], "refreshed")

        self.assertTrue(Path(str(note_path) + ".lock").is_file())
        loaded_cfg = config_mod.load_config(cfg_path)
        repo_cache: dict = {}
        res, _ = sources_mod.check_note(loaded_cfg, note_path, repo_cache=repo_cache)
        sources_mod.finalize_repo_cache(repo_cache, [res])
        self.assertEqual(res["state"], "no_tracked_source_change_detected", res)
        actual_heads = {entry["repo"]: entry["source_commit"] for entry in res["sources"]}
        self.assertEqual(actual_heads, expected_heads)

    def test_refresh_linked_worktree_cwd_overlay_and_setup_machines_lock(self):
        primary = self._wt_primary
        wt = self._wt_linked
        wt_head = self._wt_head

        vault = self.base / "v2-vault"
        (vault / "projects" / "alpha" / "compiled").mkdir(parents=True)
        brain_toml = vault / "brain.toml"
        brain_toml.write_text(
            'schema_version = 2\n\n[vault]\nname = "WT"\nid = "wt"\n\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n\n'
            '[repos.alpha]\ndescription = "Alpha"\n',
            encoding="utf-8",
            newline="\n",
        )
        machines_toml = self.base / "cfg" / "machines.toml"
        machines_toml.parent.mkdir(parents=True)
        machines_toml.write_text(
            f"schema_version = 1\ndefault_vault = {json.dumps(vault.as_posix())}\n\n"
            f"[repos.alpha]\npath = {json.dumps(primary.as_posix())}\n",
            encoding="utf-8",
            newline="\n",
        )
        note = vault / "projects" / "alpha" / "compiled" / "svc.md"
        note.write_text(
            f"---\ntitle: Svc\ntype: compiled\nrepo: alpha\nsource_paths:\n  - src/svc.py\n"
            f"source_commit: {self._base_head}\nverified_on: 2026-12-01\n---\n\nBody.\n",
            encoding="utf-8",
            newline="\n",
        )

        old_cwd = Path.cwd()
        os.chdir(wt)
        try:
            report = refresh_mod.refresh(
                brain_toml,
                note,
                ["src/svc.py"],
                "2026-12-22",
                True,
                machines_path=machines_toml,
                toplevel_cache={wt.resolve(): None},
            )
        finally:
            os.chdir(old_cwd)

        self.assertEqual(report["status"], "refreshed")
        self.assertEqual(report["source_commit"]["to"], wt_head)
        self.assertIn(f"source_commit: {wt_head}", note.read_text(encoding="utf-8"))

        # setup._sync_v2_machines_binding must acquire machines_path + ".lock"
        sync_machines = self.base / "cfg" / "sync-machines.toml"
        res = setup_mod._sync_v2_machines_binding(vault, sync_machines, apply=True)
        self.assertEqual(res["action"], "create")
        self.assertTrue(Path(str(sync_machines) + ".lock").is_file())


class FastStatelessSearchAndWarmMemoryIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.vault = self.root / "vault"
        (self.vault / "projects" / "demo" / "compiled").mkdir(parents=True)
        (self.vault / "projects" / "demo" / "notes").mkdir(parents=True)
        (self.vault / "wisdom" / "decisions").mkdir(parents=True)

    def test_csafeloader_unique_keys_and_turkish_fold_ascii_unicode_parity(self):
        loader_cls = _common.get_unique_safe_loader(("source_commit", "commit"))
        if hasattr(yaml, "CSafeLoader"):
            self.assertTrue(issubclass(loader_cls, yaml.CSafeLoader))
        meta, err = _common.parse_frontmatter_checked("title: Ok\nsource_commit: 0000123456\ncommit: 12345e6\n", is_raw_yaml=True)
        self.assertIsNone(err)
        self.assertEqual(meta["source_commit"], "0000123456")
        self.assertEqual(meta["commit"], "12345e6")
        dup_meta, dup_err = _common.parse_frontmatter_checked("title: A\ntitle: B\n", is_raw_yaml=True)
        self.assertIsNone(dup_meta)
        self.assertIn("unique", dup_err)

        samples = [
            "",
            "pure ASCII camelCase calculateRefundFee 12345",
            "İSTANBUL Işıklandırma Şifre Çözüm Ödeme Ücret Çağrı",
            "I\u0307ade C\u0327ag\u0306rı O\u0308deme kâr café naïve",
        ]
        tmap = str.maketrans("İIıĞğŞşÇçÖöÜü", "iiiggssccoouu")
        for sample in samples:
            ref_decomp = unicodedata.normalize("NFKD", sample.translate(tmap).lower())
            expected = "".join(ch for ch in ref_decomp if unicodedata.category(ch) != "Mn")
            self.assertEqual(_common.turkish_fold(sample), expected)

    def test_vault_search_index_incremental_sync_mcp_warm_reuse_and_zero_disk_cache(self):
        (self.vault / "projects" / "demo" / "demo.md").write_text(
            "---\ntitle: Demo\ntype: project\nrepo: demo\nsource_paths: []\n---\n\n# Demo\n",
            encoding="utf-8",
        )
        n1 = self.vault / "projects" / "demo" / "notes" / "one.md"
        n2 = self.vault / "projects" / "demo" / "notes" / "two.md"
        w1 = self.vault / "wisdom" / "decisions" / "rule.md"
        n1.write_text("---\ntitle: Alpha Note\ntype: written\nrepo: demo\n---\n\nalphaonlymarker body.\n", encoding="utf-8")
        n2.write_text("---\ntitle: Beta Note\ntype: written\nrepo: demo\n---\n\nbetaonlymarker body.\n", encoding="utf-8")
        w1.write_text("---\ntitle: Rule\ntype: wisdom\nvalidity: current\n---\n\nwisdomonlymarker.\n", encoding="utf-8")

        self.assertTrue(hasattr(search_mod, "VaultSearchIndex"), "VaultSearchIndex class missing from search.py")
        idx = search_mod.VaultSearchIndex(self.vault)
        self.addCleanup(idx.close)

        with mock.patch.object(search_mod, "_build_doc", wraps=search_mod._build_doc) as spy:
            r1 = search_mod.search_vault(self.vault, "alphaonlymarker", check_freshness=False, index=idx)
            self.assertEqual(len(r1["results"]), 1)
            self.assertEqual(spy.call_count, 4)

            # Warm hit: 0 files re-parsed across search_vault and mcp.list_projects!
            spy.reset_mock()
            r2 = search_mod.search_vault(self.vault, "betaonlymarker", check_freshness=False, index=idx)
            self.assertEqual(len(r2["results"]), 1)
            p_warm = mcp_mod.list_projects(self.vault, check_freshness=False, index=idx)
            self.assertEqual(p_warm["projects"][0]["written"], 2)
            self.assertEqual(spy.call_count, 0)

            # Mutate 1 note (changing size + mtime_ns): exactly 1 file re-parsed!
            spy.reset_mock()
            n2.write_text(
                "---\ntitle: Beta Updated\ntype: written\nrepo: demo\n---\n\ngammaonlyreplacement extended body.\n",
                encoding="utf-8",
            )
            os.utime(n2, ns=(n2.stat().st_mtime_ns + 1_000_000, n2.stat().st_mtime_ns + 1_000_000))
            r3 = search_mod.search_vault(self.vault, "gammaonlyreplacement", check_freshness=False, index=idx)
            self.assertEqual(len(r3["results"]), 1)
            self.assertEqual(spy.call_count, 1)
            r_old = search_mod.search_vault(self.vault, "betaonlymarker", check_freshness=False, index=idx)
            self.assertEqual(r_old["results"], [])

            # Delete 1 note: 0 files re-parsed, deleted note purged from FTS5!
            spy.reset_mock()
            n2.unlink()
            r4 = search_mod.search_vault(self.vault, "gammaonlyreplacement", check_freshness=False, index=idx)
            self.assertEqual(r4["results"], [])
            self.assertEqual(spy.call_count, 0)

        # Also verify mcp.serve reuses warm index across stdio requests with 0 re-parses on warm hits
        req_stream = io.BytesIO(
            b"".join(
                json.dumps(msg).encode("utf-8") + b"\n"
                for msg in (
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "brain_search", "arguments": {"query": "alphaonlymarker", "check_freshness": False}}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "brain_search", "arguments": {"query": "wisdomonlymarker", "check_freshness": False}}},
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "brain_projects", "arguments": {"check_freshness": False}}},
                )
            )
        )
        out_stream = io.BytesIO()
        with mock.patch.object(search_mod, "_build_doc", wraps=search_mod._build_doc) as mcp_spy:
            mcp_mod.serve(self.vault, in_stream=req_stream, out_stream=out_stream)
        # Only 3 remaining notes parsed once on request 1; requests 2 & 3 parse 0 notes!
        self.assertEqual(mcp_spy.call_count, 3)

        # ZERO disk SQLite cache files anywhere in vault or temp root
        disk_caches = [p for p in self.root.rglob("*") if p.suffix.lower() in (".db", ".sqlite", ".sqlite3")]
        self.assertEqual(disk_caches, [])


class SearchIrQualityLifecycleAndFiltersTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.vault = self.root / "vault"
        self.vault.mkdir()

    def test_code_token_subsplitting_bidirectional_matching(self):
        (self.vault / "code.md").write_text(
            "---\ntitle: Billing Engine\ntype: written\n---\n\n"
            "Calls `calculateRefundFee` and `parseHTTPResponse` on checkout.\n",
            encoding="utf-8",
        )
        (self.vault / "prose-full.md").write_text(
            "---\ntitle: Full Policy\ntype: written\n---\n\n"
            "Explains how to calculate refund fee charges to customers.\n",
            encoding="utf-8",
        )
        (self.vault / "prose.md").write_text(
            "---\ntitle: Support Policy\ntype: written\n---\n\n"
            "Explains when to refund fee charges to customers.\n",
            encoding="utf-8",
        )

        by_words = search_mod.search_vault(self.vault, "refund fee", check_freshness=False)
        self.assertIn("code.md", [r["path"] for r in by_words["results"]])

        by_pascal = search_mod.search_vault(self.vault, "RefundFee", check_freshness=False)
        self.assertIn("code.md", [r["path"] for r in by_pascal["results"]])
        self.assertIn("prose.md", [r["path"] for r in by_pascal["results"]])

        by_acronym = search_mod.search_vault(self.vault, "HTTP response", check_freshness=False)
        self.assertEqual([r["path"] for r in by_acronym["results"]], ["code.md"])

        by_camel_to_prose = search_mod.search_vault(self.vault, "calculateRefundFee", check_freshness=False)
        hit_paths = [r["path"] for r in by_camel_to_prose["results"]]
        self.assertIn("code.md", hit_paths)
        self.assertIn("prose-full.md", hit_paths)
        self.assertEqual(hit_paths[0], "code.md")

        # Even when exact/all-subword notes are excluded, querying "calculateRefundFee" matches "refund fee"!
        by_camel_partial = search_mod.search_vault(
            self.vault, "calculateRefundFee -checkout -how", check_freshness=False
        )
        self.assertEqual([r["path"] for r in by_camel_partial["results"]], ["prose.md"])

    def test_turkish_prefix_and_wildcard_and_not_exclusions(self):
        (self.vault / "active-tr.md").write_text(
            "---\ntitle: Aydınlatma\ntype: written\n---\n\n"
            "Işıklandırma sistemi ve komisyonu hesaplama modülü.\n",
            encoding="utf-8",
        )
        (self.vault / "legacy-tr.md").write_text(
            "---\ntitle: Eski Aydınlatma\ntype: written\n---\n\n"
            "Işıklandırma legacy komisyonu not is or here.\n",
            encoding="utf-8",
        )
        (self.vault / "noise-not.md").write_text(
            "---\ntitle: Noise\ntype: written\n---\n\n"
            "This note contains words like not and or everywhere.\n",
            encoding="utf-8",
        )

        r_isik = search_mod.search_vault(self.vault, "Işık", check_freshness=False)
        self.assertEqual(r_isik["match_mode"], "prefix_and")
        self.assertEqual({r["path"] for r in r_isik["results"]}, {"active-tr.md", "legacy-tr.md"})

        r_kom = search_mod.search_vault(self.vault, "komisyon", check_freshness=False)
        self.assertEqual(r_kom["match_mode"], "prefix_and")
        self.assertEqual({r["path"] for r in r_kom["results"]}, {"active-tr.md", "legacy-tr.md"})

        r_wild = search_mod.search_vault(self.vault, "hesapla*", check_freshness=False)
        self.assertEqual([r["path"] for r in r_wild["results"]], ["active-tr.md"])

        r_not = search_mod.search_vault(self.vault, "Işık komisyon NOT legacy", check_freshness=False)
        self.assertEqual([r["path"] for r in r_not["results"]], ["active-tr.md"])

        r_minus = search_mod.search_vault(self.vault, "Işık komisyon -legacy", check_freshness=False)
        self.assertEqual([r["path"] for r in r_minus["results"]], ["active-tr.md"])

        # Fallback never polluted by literal "not" / "or"
        r_no_pollute = search_mod.search_vault(self.vault, "hesaplama nonexistentxyz NOT legacy", check_freshness=False)
        self.assertEqual([r["path"] for r in r_no_pollute["results"]], ["active-tr.md"])

    def test_lifecycle_demotion_meta_exclusion_inferred_repo_centered_snippet_and_filters(self):
        # 1) Generated meta files + Me.local.md excluded by default
        (self.vault / "Projects.md").write_text("---\ntitle: Projects\ntype: project-index\n---\n\nquorumtoken\n", encoding="utf-8")
        (self.vault / "Pending review.md").write_text("---\ntitle: Pending\ntype: pending-review\n---\n\nquorumtoken\n", encoding="utf-8")
        (self.vault / "Vault Map.md").write_text("---\ntitle: Map\ntype: vault-map\n---\n\nquorumtoken\n", encoding="utf-8")
        (self.vault / "Log.md").write_text("---\ntitle: Log\ntype: log\n---\n\nquorumtoken\n", encoding="utf-8")
        (self.vault / "Me.local.md").write_text("# Local identity\n\nquorumtoken\n", encoding="utf-8")

        # 2) Superseded active note vs current replacement + overdue review_at note
        wdir = self.vault / "wisdom" / "decisions"
        wdir.mkdir(parents=True)
        (wdir / "old-quorum.md").write_text(
            "---\ntitle: Quorum v1\ntype: wisdom\nvalidity: current\ntags: [consensus, legacy]\n---\n\n"
            "quorumtoken quorumtoken quorumtoken old architecture.\n",
            encoding="utf-8",
        )
        (wdir / "new-quorum.md").write_text(
            "---\ntitle: Quorum v2\ntype: wisdom\nvalidity: current\nsupersedes: old-quorum.md\ntags: [consensus, v2]\n---\n\n"
            "quorumtoken current architecture.\n",
            encoding="utf-8",
        )
        (wdir / "overdue-quorum.md").write_text(
            "---\ntitle: Quorum Review\ntype: wisdom\nvalidity: current\nreview_at: 2020-01-01\ntags: [consensus]\n---\n\n"
            "quorumtoken overdue check.\n",
            encoding="utf-8",
        )

        # 3) Inferred repo from projects/<repo_id>/... when frontmatter omits repo:, plus long line for centered snippet
        pnotes = self.vault / "projects" / "payments-api" / "notes"
        pnotes.mkdir(parents=True)
        long_line = ("fillerword " * 28) + "centeredtargetneedle right in context " + ("tailword " * 12)
        (pnotes / "implicit-repo.md").write_text(
            f"---\ntitle: Implicit Repo Memo\ntype: written\ntags: [payments, consensus]\n---\n\n{long_line}\nquorumtoken\n",
            encoding="utf-8",
        )

        res = search_mod.search_vault(self.vault, "quorumtoken", check_freshness=False)
        paths = [r["path"] for r in res["results"]]
        for meta_file in ("Projects.md", "Pending review.md", "Vault Map.md", "Log.md", "Me.local.md"):
            self.assertNotIn(meta_file, paths)

        by_path = {r["path"]: r for r in res["results"]}
        self.assertGreater(by_path["wisdom/decisions/new-quorum.md"]["score"], by_path["wisdom/decisions/old-quorum.md"]["score"])
        self.assertIn("wisdom/decisions/new-quorum.md", by_path["wisdom/decisions/old-quorum.md"]["superseded_by"])
        self.assertTrue(by_path["wisdom/decisions/overdue-quorum.md"]["review_overdue"])
        self.assertEqual(by_path["projects/payments-api/notes/implicit-repo.md"]["repo"], "payments-api")

        # Centered snippet contains token beyond char 220
        snip_res = search_mod.search_vault(self.vault, "centeredtargetneedle", check_freshness=False)
        self.assertIn("centeredtargetneedle", snip_res["results"][0]["snippet"])

        # CLI search supports --tag (repeatable), --project, and --exclude-superseded
        cli_out = io.StringIO()
        with contextlib.redirect_stdout(cli_out):
            rc = cli_mod.main(
                [
                    "search",
                    "--vault",
                    str(self.vault),
                    "quorumtoken",
                    "--tag",
                    "consensus",
                    "--exclude-superseded",
                    "--no-freshness",
                ]
            )
        self.assertEqual(rc, 0)
        cli_paths = [r["path"] for r in json.loads(cli_out.getvalue())["results"]]
        self.assertNotIn("wisdom/decisions/old-quorum.md", cli_paths)
        self.assertIn("wisdom/decisions/new-quorum.md", cli_paths)

        cli_proj_out = io.StringIO()
        with contextlib.redirect_stdout(cli_proj_out):
            rc_p = cli_mod.main(
                [
                    "search",
                    "--vault",
                    str(self.vault),
                    "quorumtoken",
                    "--project",
                    "payments-api",
                    "--tag",
                    "payments",
                    "--tag",
                    "consensus",
                    "--no-freshness",
                ]
            )
        self.assertEqual(rc_p, 0)
        self.assertEqual(
            [r["path"] for r in json.loads(cli_proj_out.getvalue())["results"]],
            ["projects/payments-api/notes/implicit-repo.md"],
        )

        # MCP brain_search supports project, tags, and exclude_superseded
        mcp_resp = mcp_mod._handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "brain_search",
                    "arguments": {
                        "query": "quorumtoken",
                        "tags": ["consensus"],
                        "exclude_superseded": True,
                        "check_freshness": False,
                    },
                },
            },
            vault_root=self.vault,
            config_path=None,
            machines_path=None,
        )
        self.assertFalse(mcp_resp["result"]["isError"], mcp_resp)
        mcp_paths = [r["path"] for r in json.loads(mcp_resp["result"]["content"][0]["text"])["results"]]
        self.assertNotIn("wisdom/decisions/old-quorum.md", mcp_paths)
        self.assertIn("wisdom/decisions/new-quorum.md", mcp_paths)


class McpSpec20251125HardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = Path(self.tmp.name).resolve() / "vault"
        self.vault.mkdir()
        (self.vault / "note.md").write_text("---\ntitle: Hello\ntype: written\n---\n\nWorld.\n", encoding="utf-8")

    def test_mcp_protocol_2025_11_25_line_budget_id_validation_4mib_cap_and_32602_errors(self):
        mcp_text = (SCRIPTS / "mcp.py").read_text(encoding="utf-8")
        mcp_lines = mcp_text.splitlines()
        self.assertLessEqual(len(mcp_lines), 500, f"mcp.py exceeded 500 lines: {len(mcp_lines)}")
        self.assertIn("newline-delimited stdio JSON-RPC 2.0", mcp_lines[0])
        self.assertEqual(
            mcp_mod.SUPPORTED_PROTOCOLS,
            ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"),
        )

        oversized_line = b'{"jsonrpc":"2.0","id":999,"method":"ping","pad":"' + (b"x" * (4 * 1024 * 1024 + 256)) + b'"}\n'
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "id": None, "method": "ping"},
            {"jsonrpc": "2.0", "id": True, "method": "ping"},
            {"jsonrpc": "2.0", "id": [1, 2], "method": "ping"},
            {"jsonrpc": "2.0", "id": {"k": 1}, "method": "ping"},
            {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "unknown_tool", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "brain_read_note", "arguments": "bad"}},
            {"jsonrpc": "2.0", "id": 13, "method": "tools/call", "params": {"name": "brain_read_note", "arguments": {"path": "../escape.md"}}},
            oversized_line,
            {"jsonrpc": "2.0", "id": "after-oversized", "method": "ping"},
        ]
        raw_in = b"".join(
            m if isinstance(m, bytes) else (json.dumps(m).encode("utf-8") + b"\n")
            for m in messages
        )
        out_buf = io.BytesIO()
        t0 = time.perf_counter()
        rc = mcp_mod.serve(self.vault, in_stream=io.BytesIO(raw_in), out_stream=out_buf)
        elapsed = time.perf_counter() - t0
        self.assertEqual(rc, 0)
        self.assertLess(elapsed, 2.0)

        frames = [json.loads(line.decode("utf-8")) for line in out_buf.getvalue().splitlines() if line]
        self.assertEqual(len(frames), 12)
        self.assertEqual(frames[0]["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(frames[1]["result"]["protocolVersion"], "2025-06-18")
        # Invalid IDs -> -32600
        for idx in (2, 3, 4, 5):
            self.assertEqual(frames[idx]["error"]["code"], -32600, frames[idx])
        # Unknown tool & malformed tools/call envelopes -> -32602
        for idx in (6, 7, 8):
            self.assertEqual(frames[idx]["error"]["code"], -32602, frames[idx])
        # Tool runtime/argument ValueError -> result: {isError: True}
        self.assertTrue(frames[9]["result"]["isError"])
        # Oversized > 4 MiB line -> -32600 or -32700, followed cleanly by next frame
        self.assertIn(frames[10]["error"]["code"], (-32600, -32700))
        self.assertEqual(frames[11]["id"], "after-oversized")
        self.assertEqual(frames[11]["result"], {})


if __name__ == "__main__":
    unittest.main()
