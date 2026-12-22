import ast
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "core/scripts/workspace.py"
TEMPLATES = ROOT / "core/skills/project-start/templates"
ANSWERS = {
    "PROJECT_NAME": "Leave Desk",
    "PROJECT_SUMMARY": "Leave requests for a small team.",
    "MODE": "lite",
    "CHAT_LANGUAGE": "English",
    "DOCS_LANGUAGE": "English",
    "VERIFY_COMMAND": "make check",
    "COMMIT_RULE": "Conventional Commits.",
    "TRIVIAL_POLICY": "Typos in documentation only.",
}


def clean_git_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    })
    return env


def git(repo, *args, check=True):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=clean_git_env(), check=check,
    )


def init_repo(path, branch="main"):
    git(path, "init", "-b", branch)
    git(path, "config", "core.autocrlf", "false")
    git(path, "config", "commit.gpgsign", "false")


def run_ws(*args):
    return subprocess.run(
        [sys.executable, "-B", str(WORKSPACE), *map(str, args)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )


def make_full_workspace(root):
    shutil.copytree(TEMPLATES, root, dirs_exist_ok=True)
    (root / "docs/project-start-report.md").unlink()
    for name in ("roadmap.md", "implementation-plan.md"):
        (root / "docs" / name).unlink()
    for path in root.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        for key, value in ANSWERS.items():
            text = text.replace(key, value)
        path.write_text(text, encoding="utf-8")
    domain = root / "docs/domain.md"
    domain.write_text(domain.read_text(encoding="utf-8") + "\n- none\n", encoding="utf-8")


def make_quick_workspace(root, *, include_optional=True):
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "specs").mkdir(parents=True, exist_ok=True)
    (root / "AGENTS.md").write_text("# AGENTS — Demo\n\nVerify: `pytest`\n", encoding="utf-8")
    (root / "docs/architecture.md").write_text("# Architecture\n\nSingle Python package.\n", encoding="utf-8")
    (root / "specs/backlog.md").write_text("# Backlog\n\n- **B-1** — Initial CLI\n", encoding="utf-8")
    if include_optional:
        (root / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        (root / "specs/active").mkdir(exist_ok=True)
        (root / "specs/done").mkdir(exist_ok=True)


def force_rmtree(path):
    def onexc(func, target, _exc):
        target_path = Path(target)
        if target_path.is_junction():
            os.rmdir(target_path)
            return
        os.chmod(target, stat.S_IWRITE)
        func(target)
    shutil.rmtree(path, onexc=onexc)


def try_junction(link_path, target):
    if sys.platform != "win32":
        return False
    res = subprocess.run(["cmd", "/c", "mklink", "/J", str(link_path), str(target)], capture_output=True, text=True)
    return res.returncode == 0 and link_path.is_junction()


def try_symlink(link_path, target, *, is_dir=False):
    try:
        link_path.symlink_to(target, target_is_directory=is_dir)
    except (OSError, NotImplementedError):
        return False
    return True


class WorkspaceHygieneTest(unittest.TestCase):
    def test_workspace_module_is_thin_and_pure_stdlib(self):
        text = WORKSPACE.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertLessEqual(len(lines), 350, f"workspace.py should stay modular (~270-320 lines): {len(lines)} lines")
        tree = ast.parse(text)
        allowed = set(sys.stdlib_module_names) | {"_common", "_review_package"}
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertLessEqual(imported, allowed, f"non-stdlib imports found: {imported - allowed}")

        helper = ROOT / "core/scripts/_review_package.py"
        self.assertTrue(helper.is_file(), "_review_package.py helper module must exist")
        helper_text = helper.read_text(encoding="utf-8")
        self.assertLessEqual(len(helper_text.splitlines()), 500)
        helper_tree = ast.parse(helper_text)
        helper_allowed = set(sys.stdlib_module_names) | {"_common"}
        helper_imported = set()
        for node in ast.walk(helper_tree):
            if isinstance(node, ast.Import):
                helper_imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                helper_imported.add(node.module.split(".")[0])
        self.assertLessEqual(helper_imported, helper_allowed, f"non-stdlib imports in _review_package: {helper_imported - helper_allowed}")


class WorkspaceCheckModeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(force_rmtree, self.root)

    def test_quick_start_full_layout_has_zero_false_alarms(self):
        make_quick_workspace(self.root, include_optional=True)
        for argv in ((self.root,), ("check", self.root)):
            with self.subTest(argv=argv):
                res = run_ws(*argv)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertTrue(res.stdout.isascii())
                self.assertEqual(json.loads(res.stdout), {"mode": "quick", "findings": []})

    def test_quick_start_missing_single_item_stays_in_quick_mode_with_one_finding(self):
        for missing in ("AGENTS.md", "CLAUDE.md", "docs/architecture.md", "specs/backlog.md", "specs/active", "specs/done"):
            with self.subTest(missing=missing):
                shutil.rmtree(self.root)
                self.root.mkdir()
                make_quick_workspace(self.root, include_optional=True)
                target = self.root / missing
                shutil.rmtree(target) if target.is_dir() else target.unlink()
                res = run_ws("check", self.root)
                self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
                data = json.loads(res.stdout)
                self.assertEqual(data["mode"], "quick")
                self.assertEqual([f["file"] for f in data["findings"]], [missing], data)

    def test_quick_start_claude_md_must_reference_agents_md(self):
        make_quick_workspace(self.root, include_optional=True)
        (self.root / "CLAUDE.md").write_text("# Unrelated instructions\n", encoding="utf-8")
        res = run_ws("check", self.root)
        self.assertEqual(res.returncode, 1)
        data = json.loads(res.stdout)
        self.assertEqual(data["mode"], "quick")
        self.assertEqual(len(data["findings"]), 1, data)
        self.assertEqual(data["findings"][0]["file"], "CLAUDE.md")
        self.assertIn("@AGENTS.md", data["findings"][0]["reason"])

    def test_mode_placeholder_matches_only_mode_header_not_prose(self):
        make_quick_workspace(self.root, include_optional=True)
        (self.root / "docs/architecture.md").write_text(
            "# Architecture\n\nSQLite runs in WAL MODE; enable debug MODE locally.\n",
            encoding="utf-8",
        )
        res = run_ws("check", self.root)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(json.loads(res.stdout), {"mode": "quick", "findings": []})

        (self.root / "AGENTS.md").write_text("# AGENTS\n\nMode: MODE\n", encoding="utf-8")
        res2 = run_ws("check", self.root)
        self.assertEqual(res2.returncode, 1)
        reasons = [f["reason"] for f in json.loads(res2.stdout)["findings"]]
        self.assertIn("placeholder MODE was never replaced", reasons)

    def test_quick_start_templates_copy_passes_workspace_and_links_checks(self):
        quick_templates = TEMPLATES / "quick"
        shutil.copytree(quick_templates, self.root, dirs_exist_ok=True)
        (self.root / "specs/active").mkdir(parents=True, exist_ok=True)
        (self.root / "specs/done").mkdir(parents=True, exist_ok=True)
        for path in self.root.rglob("*.md"):
            text = path.read_text(encoding="utf-8")
            for key, value in ANSWERS.items():
                text = text.replace(key, value)
            path.write_text(text, encoding="utf-8")
        ws_res = run_ws(self.root)
        self.assertEqual(ws_res.returncode, 0, ws_res.stdout + ws_res.stderr)
        self.assertEqual(json.loads(ws_res.stdout), {"mode": "quick", "findings": []})
        links_res = subprocess.run(
            [sys.executable, "-B", str(ROOT / "core/scripts/links.py"), str(self.root)],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(links_res.returncode, 0, links_res.stdout + links_res.stderr)
        self.assertEqual(json.loads(links_res.stdout)["findings"], [])

    def test_savepoint_skill_single_quotes_windows_folder_path_in_yaml(self):
        import yaml
        skill_text = (ROOT / "core/skills/savepoint/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("folder: '<absolute-repo-root>'", skill_text)
        self.assertNotIn('folder: "<absolute-repo-root>"', skill_text)
        yaml_block = skill_text.split("```yaml\n", 1)[1].split("\n```", 1)[0]
        body = yaml_block.strip().strip("-").strip()
        sample = (
            body.replace("<short descriptive title>", "Pause auth refactor")
            .replace("<repo-id-or-folder-name>", "demo")
            .replace("<live-branch-or-HEAD>", "feat/auth")
            .replace("<full-40-or-64-char-commit-sha>", "a" * 40)
            .replace("<claude-code|codex|cursor|opencode|pi|other>", "codex")
            .replace("<pause|next>", "pause")
            .replace("<absolute-repo-root>", r"C:\Users\dev\projects\demo")
            .replace("<YYYY-MM-DDTHH:MM:SSZ>", "2026-12-09T08:00:00Z")
            .replace("<goal>", "Ship token refresh")
        )
        parsed = yaml.safe_load(sample)
        self.assertEqual(parsed["folder"], r"C:\Users\dev\projects\demo")

    def test_quick_start_allows_freeform_active_spec_and_catches_duplicates(self):
        make_quick_workspace(self.root, include_optional=True)
        (self.root / "specs/active/0001-search.md").write_text("# Search\n\nAdd search command.\n", encoding="utf-8")
        res = run_ws("check", self.root)
        self.assertEqual(res.returncode, 0, res.stdout)
        (self.root / "specs/done/0001-old.md").write_text("# Old\n", encoding="utf-8")
        res = run_ws("check", self.root)
        self.assertEqual(res.returncode, 1)
        data = json.loads(res.stdout)
        self.assertEqual(data["mode"], "quick")
        self.assertTrue(any("0001" in f["reason"] for f in data["findings"]), data)

    def test_quick_start_catches_placeholder_and_empty_core_file(self):
        make_quick_workspace(self.root, include_optional=True)
        (self.root / "AGENTS.md").write_text("# PROJECT_NAME\n", encoding="utf-8")
        (self.root / "docs/architecture.md").write_text("   \n", encoding="utf-8")
        res = run_ws("check", self.root)
        self.assertEqual(res.returncode, 1)
        data = json.loads(res.stdout)
        self.assertEqual(data["mode"], "quick")
        reasons = [f["reason"] for f in data["findings"]]
        self.assertTrue(any("PROJECT_NAME" in r for r in reasons), reasons)
        self.assertTrue(any("nonempty" in r for r in reasons), reasons)

    def test_quick_start_invalid_utf8_core_file_returns_exit_1_finding(self):
        make_quick_workspace(self.root, include_optional=True)
        (self.root / "AGENTS.md").write_bytes(b"\xff\xfe bad utf8")
        res = run_ws("check", self.root)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["mode"], "quick")
        utf8_findings = [f for f in data["findings"] if f["file"] == "AGENTS.md" and "UTF-8" in f["reason"]]
        self.assertEqual(len(utf8_findings), 1, data)

    @unittest.skipUnless(sys.platform == "win32", "Windows NTFS junction test")
    def test_quick_start_rejects_junctioned_specs_active_and_done(self):
        make_quick_workspace(self.root, include_optional=True)
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(force_rmtree, outside)
        (outside / "0001-ext.md").write_text("# PROJECT_NAME\n", encoding="utf-8")
        for sub in ("active", "done"):
            with self.subTest(sub=sub):
                target_dir = self.root / "specs" / sub
                shutil.rmtree(target_dir)
                if not try_junction(target_dir, outside):
                    self.skipTest("junctions unavailable")
                self.addCleanup(lambda d=target_dir: os.rmdir(d) if d.is_junction() else None)
                res = run_ws("check", self.root)
                self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
                data = json.loads(res.stdout)
                self.assertEqual(data["mode"], "quick")
                self.assertTrue(
                    any(f["file"] == f"specs/{sub}" and "symlink" in f["reason"] for f in data["findings"]),
                    data,
                )
                os.rmdir(target_dir)
                target_dir.mkdir()

    def test_quick_start_rejects_symlinked_core_file(self):
        make_quick_workspace(self.root, include_optional=True)
        with tempfile.TemporaryDirectory() as outside:
            ext = Path(outside) / "secret.md"
            ext.write_text("# External\n", encoding="utf-8")
            arch = self.root / "docs/architecture.md"
            arch.unlink()
            if not try_symlink(arch, ext):
                self.skipTest("symlinks unavailable")
            res = run_ws("check", self.root)
            self.assertEqual(res.returncode, 1)
            data = json.loads(res.stdout)
            self.assertTrue(any("symlink" in f["reason"] for f in data["findings"]), data)

    def test_full_governance_bare_path_preserves_v010_schema(self):
        make_full_workspace(self.root)
        bare = run_ws(self.root)
        self.assertEqual(bare.returncode, 0, bare.stdout + bare.stderr)
        self.assertEqual(json.loads(bare.stdout), {"findings": []})
        explicit = run_ws("check", self.root)
        self.assertEqual(explicit.returncode, 0, explicit.stdout + explicit.stderr)
        self.assertEqual(json.loads(explicit.stdout), {"mode": "full", "findings": []})

    def test_full_governance_partial_missing_stays_in_full_mode(self):
        make_full_workspace(self.root)
        (self.root / "docs/process.md").unlink()
        res = run_ws("check", self.root)
        self.assertEqual(res.returncode, 1)
        data = json.loads(res.stdout)
        self.assertEqual(data["mode"], "full")
        self.assertTrue(any(f["file"] == "docs/process.md" for f in data["findings"]))

    def test_bare_directory_named_check_routes_to_check(self):
        check_dir = self.root / "check"
        make_quick_workspace(check_dir)
        res = subprocess.run(
            [sys.executable, "-B", str(WORKSPACE), "check"],
            cwd=self.root, capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(json.loads(res.stdout), {"mode": "quick", "findings": []})

    def test_symlinked_project_root_is_rejected(self):
        target = self.root / "real"
        make_quick_workspace(target)
        link = self.root / "link"
        if not try_symlink(link, target, is_dir=True):
            self.skipTest("symlinks unavailable")
        res = run_ws("check", link)
        self.assertEqual(res.returncode, 2)
        self.assertIn("symbolic link", res.stderr)

    def _make_filled_quick_template_workspace(self, root):
        shutil.copytree(TEMPLATES / "quick", root, dirs_exist_ok=True)
        (root / "specs/active").mkdir(parents=True, exist_ok=True)
        (root / "specs/done").mkdir(parents=True, exist_ok=True)
        for path in root.rglob("*.md"):
            text = path.read_text(encoding="utf-8")
            for key, value in ANSWERS.items():
                text = text.replace(key, value)
            path.write_text(text, encoding="utf-8")

    def _add_brownfield_docs(self, root):
        (root / "docs/testing.md").write_text("# Testing\n\nRun pytest -q.\n", encoding="utf-8")
        (root / "docs/security.md").write_text("# Security\n\nReport vulnerabilities privately.\n", encoding="utf-8")
        (root / "docs/conventions.md").write_text("# Conventions\n\nFollow PEP 8.\n", encoding="utf-8")
        (root / "docs/decisions").mkdir(parents=True, exist_ok=True)
        (root / "docs/decisions/0001-existing.md").write_text(
            "# 1. Existing ADR\n\nAccepted prior to Brain adoption.\n",
            encoding="utf-8",
        )

    def test_quick_start_with_brownfield_docs_auto_detects_quick_mode(self):
        self._make_filled_quick_template_workspace(self.root)
        self._add_brownfield_docs(self.root)
        for argv in (("check", self.root), (self.root,)):
            with self.subTest(argv=argv):
                res = run_ws(*argv)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertEqual(json.loads(res.stdout), {"mode": "quick", "findings": []})
        for extra in ("docs/domain.md", "docs/product.md", "docs/git.md"):
            (self.root / extra).write_text(f"# {extra}\n\nBrownfield documentation.\n", encoding="utf-8")
        res = run_ws("check", self.root)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(json.loads(res.stdout), {"mode": "quick", "findings": []})

    def test_full_governance_markers_switch_auto_detected_mode_to_full(self):
        with self.subTest(marker="docs/process.md"):
            shutil.rmtree(self.root)
            self.root.mkdir()
            self._make_filled_quick_template_workspace(self.root)
            self._add_brownfield_docs(self.root)
            (self.root / "docs/process.md").write_text("# Process\n\nFull governance process.\n", encoding="utf-8")
            res = run_ws("check", self.root)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertEqual(json.loads(res.stdout)["mode"], "full")

        with self.subTest(marker="specs/plans"):
            shutil.rmtree(self.root)
            self.root.mkdir()
            self._make_filled_quick_template_workspace(self.root)
            self._add_brownfield_docs(self.root)
            (self.root / "specs/plans").mkdir(parents=True, exist_ok=True)
            res = run_ws("check", self.root)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertEqual(json.loads(res.stdout)["mode"], "full")

        for mode_value in ("lite", "strict"):
            with self.subTest(marker=f"AGENTS.md Mode: {mode_value}"):
                shutil.rmtree(self.root)
                self.root.mkdir()
                self._make_filled_quick_template_workspace(self.root)
                agents = self.root / "AGENTS.md"
                agents.write_text(f"Mode: {mode_value}\n\n" + agents.read_text(encoding="utf-8"), encoding="utf-8")
                res = run_ws("check", self.root)
                self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
                data = json.loads(res.stdout)
                self.assertEqual(data["mode"], "full")
                self.assertTrue(any(f["file"] == "docs/process.md" for f in data["findings"]), data)

    def test_cli_mode_flag_controls_quick_full_and_auto_validation(self):
        self._make_filled_quick_template_workspace(self.root)
        self._add_brownfield_docs(self.root)

        # --mode full on a 4-file Quick Start repo enforces Full Governance and exits 1
        res_full = run_ws("check", self.root, "--mode", "full")
        self.assertEqual(res_full.returncode, 1, res_full.stdout + res_full.stderr)
        full_data = json.loads(res_full.stdout)
        self.assertEqual(full_data["mode"], "full")
        missing_files = {f["file"] for f in full_data["findings"]}
        self.assertIn("docs/process.md", missing_files)
        self.assertIn("specs/plans", missing_files)
        self.assertTrue(
            any(f["file"] == "AGENTS.md" and "Mode:" in f["reason"] for f in full_data["findings"]),
            full_data,
        )

        # Bare-path compatibility also accepts --mode
        bare_full = run_ws(self.root, "--mode", "full")
        self.assertEqual(bare_full.returncode, 1, bare_full.stdout + bare_full.stderr)
        self.assertTrue(any(f["file"] == "docs/process.md" for f in json.loads(bare_full.stdout)["findings"]))

        # --mode auto uses detect_mode (still quick here)
        res_auto_quick = run_ws("check", self.root, "--mode", "auto")
        self.assertEqual(res_auto_quick.returncode, 0, res_auto_quick.stdout + res_auto_quick.stderr)
        self.assertEqual(json.loads(res_auto_quick.stdout), {"mode": "quick", "findings": []})

        # Add docs/process.md so auto switches to full, while --mode quick still validates Quick Start rules
        (self.root / "docs/process.md").write_text("# Process\n\nExisting process notes.\n", encoding="utf-8")
        res_auto_full = run_ws("check", self.root, "--mode", "auto")
        self.assertEqual(res_auto_full.returncode, 1, res_auto_full.stdout + res_auto_full.stderr)
        self.assertEqual(json.loads(res_auto_full.stdout)["mode"], "full")

        for argv in (("check", self.root, "--mode", "quick"), (self.root, "--mode", "quick"), ("--mode", "quick", self.root)):
            with self.subTest(argv=argv):
                res_quick = run_ws(*argv)
                self.assertEqual(res_quick.returncode, 0, res_quick.stdout + res_quick.stderr)
                self.assertEqual(json.loads(res_quick.stdout), {"mode": "quick", "findings": []})

        # --mode quick still enforces Quick Start 4-file rules when violated
        (self.root / "CLAUDE.md").write_text("# Missing agents reference\n", encoding="utf-8")
        res_quick_bad = run_ws("check", self.root, "--mode", "quick")
        self.assertEqual(res_quick_bad.returncode, 1)
        bad_data = json.loads(res_quick_bad.stdout)
        self.assertEqual(bad_data["mode"], "quick")
        self.assertEqual([f["file"] for f in bad_data["findings"]], ["CLAUDE.md"])

        # Invalid --mode value is rejected cleanly
        self.assertEqual(run_ws("check", self.root, "--mode", "bogus").returncode, 2)

        # Direct check_workspace(root, mode=...) API accepts mode="auto"|"quick"|"full"
        scripts_dir = str(ROOT / "core/scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import workspace

        (self.root / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        self.assertEqual(workspace.check_workspace(self.root, mode="quick"), {"mode": "quick", "findings": []})
        self.assertEqual(workspace.check_workspace(self.root, mode="auto")["mode"], "full")
        self.assertEqual(workspace.check_workspace(self.root, mode="full")["mode"], "full")

    def test_full_governance_triage_verdicts_fix_ignore_defer_and_shipped_gate(self):
        make_full_workspace(self.root)
        spec_tpl = (
            "# Spec 0001 — Triage parity\n\n"
            "Status: {status}\n"
            "Mode: lite\n"
            "Plan: specs/plans/0001-plan.md\n"
            "Sensitive area: none\n"
            "Self-check: done\n\n"
            "## Acceptance criteria\n\n"
            "- [ ] AC-1 — Reviewer triage actions work in workspace check.\n"
        )
        plan_tpl = (
            "# Plan 0001 — Triage parity\n\n"
            "Spec: 0001 (in specs/active/ until shipped, then in specs/done/)\n"
            "Status: Approved\n"
            "Approved by / on: Alex, 2026-12-15\n\n"
            "## Triage\n\n"
            "### Review round 1 — brain-reviewer, 2026-12-15\n"
            "| Finding | Severity | Verdict | Fixed in | Note |\n"
            "|---|---|---|---|---|\n"
            "| F-1.1 [quality] — app.py:12 — Off-by-one | High | {fix_verdict} | {fixed_in} | Fix before ship |\n"
            "| F-1.2 [quality] — app.py:30 — Naming | Low | ignore | — | Intentional domain term |\n"
            "| F-1.3 [quality] — app.py:45 — Batch export | Medium | defer | — | B-4 in specs/backlog.md |\n"
        )
        active_spec = self.root / "specs/active/0001-triage-parity.md"
        done_spec = self.root / "specs/done/0001-triage-parity.md"
        plan_file = self.root / "specs/plans/0001-plan.md"

        # 1. While Status: In progress, fix (with —), ignore (with —), and defer are accepted
        active_spec.write_text(spec_tpl.format(status="In progress"), encoding="utf-8")
        plan_file.write_text(plan_tpl.format(fix_verdict="fix", fixed_in="—"), encoding="utf-8")
        res_in_progress = run_ws("check", self.root)
        self.assertEqual(res_in_progress.returncode, 0, res_in_progress.stdout + res_in_progress.stderr)
        self.assertEqual(json.loads(res_in_progress.stdout), {"mode": "full", "findings": []})

        # 2. At Status: Shipped, fix (and real) with — or empty Fixed in are rejected
        active_spec.unlink()
        done_spec.write_text(spec_tpl.format(status="Shipped"), encoding="utf-8")
        for verdict, empty_fixed in (("fix", "—"), ("fix", ""), ("real", "—")):
            with self.subTest(verdict=verdict, fixed_in=empty_fixed):
                plan_file.write_text(plan_tpl.format(fix_verdict=verdict, fixed_in=empty_fixed), encoding="utf-8")
                res_unfixed = run_ws("check", self.root)
                self.assertEqual(res_unfixed.returncode, 1, res_unfixed.stdout + res_unfixed.stderr)
                findings = json.loads(res_unfixed.stdout)["findings"]
                self.assertTrue(
                    any(f["file"] == "specs/done/0001-triage-parity.md" and "Fixed in" in f["reason"] for f in findings),
                    findings,
                )

        # 3. Once Fixed in records commit/evidence, fix passes at Shipped while ignore (with —) passes like noise
        plan_file.write_text(plan_tpl.format(fix_verdict="fix", fixed_in="abc1234"), encoding="utf-8")
        res_shipped = run_ws("check", self.root)
        self.assertEqual(res_shipped.returncode, 0, res_shipped.stdout + res_shipped.stderr)
        self.assertEqual(json.loads(res_shipped.stdout), {"mode": "full", "findings": []})

    def test_slug_paired_plan_paths_accepted_and_mismatched_plan_rejected(self):
        make_full_workspace(self.root)
        for num, slug in (("0004", "auth"), ("0005", "billing-retry")):
            stem = f"{num}-{slug}"
            (self.root / f"specs/active/{stem}.md").write_text(
                f"# Spec {num} — {slug}\n\n"
                "Status: In progress\n"
                "Mode: lite\n"
                f"Plan: specs/plans/{stem}-plan.md\n"
                "Sensitive area: none\n"
                "Self-check: done\n",
                encoding="utf-8",
            )
            (self.root / f"specs/plans/{stem}-plan.md").write_text(
                f"# Plan {num} — {slug}\n\n"
                f"Spec: {num}\n"
                "Status: Approved\n"
                "Approved by / on: Ada, 2026-12-20\n",
                encoding="utf-8",
            )
        ok_res = run_ws("check", self.root)
        self.assertEqual(ok_res.returncode, 0, ok_res.stdout + ok_res.stderr)
        self.assertEqual(json.loads(ok_res.stdout), {"mode": "full", "findings": []})

        # Unrelated plan filename must be rejected even if that plan file exists and is Approved
        (self.root / "specs/plans/9999-plan.md").write_text(
            "# Plan 9999\n\nStatus: Approved\nApproved by / on: Ada, 2026-12-20\n",
            encoding="utf-8",
        )
        (self.root / "specs/active/0006-export.md").write_text(
            "# Spec 0006 — Export\n\n"
            "Status: In progress\n"
            "Mode: lite\n"
            "Plan: specs/plans/9999-plan.md\n"
            "Sensitive area: none\n"
            "Self-check: done\n",
            encoding="utf-8",
        )
        bad_res = run_ws("check", self.root)
        self.assertEqual(bad_res.returncode, 1, bad_res.stdout + bad_res.stderr)
        bad_findings = json.loads(bad_res.stdout)["findings"]
        self.assertTrue(
            any(f["file"] == "specs/active/0006-export.md" and "0006-export-plan.md" in f["reason"] for f in bad_findings),
            bad_findings,
        )

    def test_brownfield_three_digit_adr_filenames_and_superseding_accepted(self):
        make_full_workspace(self.root)
        (self.root / "docs/decisions/001-use-postgres.md").write_text(
            "# 001. Use PostgreSQL\n\nStatus: Superseded by 002\nDate: 2025-04-10\n",
            encoding="utf-8",
        )
        (self.root / "docs/decisions/002-partition-events.md").write_text(
            "# 002. Partition events\n\nStatus: Accepted\nDate: 2026-01-15\n",
            encoding="utf-8",
        )
        readme = self.root / "docs/decisions/README.md"
        readme.write_text(
            readme.read_text(encoding="utf-8")
            + "| 001 | Use PostgreSQL | Superseded by 002 |\n"
            + "| [002](002-partition-events.md) | Partition events | Accepted |\n",
            encoding="utf-8",
        )
        res = run_ws("check", self.root)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(json.loads(res.stdout), {"mode": "full", "findings": []})

        (self.root / "docs/decisions/002-partition-events.md").write_text(
            "# 002. Partition events\n\nStatus: Superseded by 999\nDate: 2026-01-15\n",
            encoding="utf-8",
        )
        bad = run_ws("check", self.root)
        self.assertEqual(bad.returncode, 1)
        self.assertTrue(
            any("superseding record 999 does not exist" in f["reason"] for f in json.loads(bad.stdout)["findings"])
        )

    def test_allow_id_gaps_permits_monotonic_gaps_while_rejecting_duplicates_and_disorder(self):
        make_full_workspace(self.root)
        domain = self.root / "docs/domain.md"
        domain.write_text(
            "# Domain\n\n"
            "## Terms\n\n| Term | Meaning | Not to be confused with |\n|---|---|---|\n\n"
            "## Business rules\n\n"
            "- BR-1 — Orders require an active account.\n"
            "- BR-3 — Refunds preserve audit entries.\n\n"
            "## Invariants\n\n"
            "- INV-2 — Ledger sum equals zero.\n"
            "- INV-5 — Sequence ids never reuse tombstones.\n\n"
            "## Sensitive areas\n\n"
            "- SA-1 — Auth — services/auth/ — credential bypass\n"
            "- SA-4 — Billing — services/billing/ — double charge\n",
            encoding="utf-8",
        )
        (self.root / "specs/backlog.md").write_text(
            "# Backlog\n\n"
            "- **B-1** — Initial auth — Status: done\n"
            "- **B-4** — Parallel billing retry — Status: planned\n",
            encoding="utf-8",
        )
        # Default mode still requires contiguous 1, 2, 3 domain IDs
        strict_res = run_ws("check", self.root)
        self.assertEqual(strict_res.returncode, 1)

        # --allow-id-gaps accepts monotonic non-duplicate IDs with gaps
        gap_res = run_ws("check", self.root, "--allow-id-gaps")
        self.assertEqual(gap_res.returncode, 0, gap_res.stdout + gap_res.stderr)
        self.assertEqual(json.loads(gap_res.stdout), {"mode": "full", "findings": []})

        # Duplicates and descending IDs are rejected even with --allow-id-gaps
        domain.write_text(
            domain.read_text(encoding="utf-8") + "- BR-3 — Duplicate rule.\n- INV-3 — Out-of-order invariant.\n",
            encoding="utf-8",
        )
        (self.root / "specs/backlog.md").write_text(
            "# Backlog\n\n"
            "- **B-4** — Fourth\n"
            "- **B-2** — Descending\n"
            "- **B-4** — Duplicate\n",
            encoding="utf-8",
        )
        dup_res = run_ws("check", self.root, "--allow-id-gaps")
        self.assertEqual(dup_res.returncode, 1)
        reasons = "\n".join(f"{f['file']}: {f['reason']}" for f in json.loads(dup_res.stdout)["findings"])
        self.assertIn("BR", reasons)
        self.assertIn("INV", reasons)
        self.assertIn("duplicate backlog id B-4", reasons)
        self.assertIn("backlog ids", reasons)

    def test_monorepo_nested_agents_md_scans_non_ignored_1_to_2_levels_and_skips_ignored_vendor_symlinks(self):
        make_quick_workspace(self.root, include_optional=True)
        init_repo(self.root, "main")
        (self.root / ".gitignore").write_text("ignored_pkg/\n", encoding="utf-8")

        # 1 and 2 levels deep non-ignored nested AGENTS.md with template placeholders
        (self.root / "packages").mkdir()
        (self.root / "packages/AGENTS.md").write_text("# {{PROJECT_NAME}} packages\n", encoding="utf-8")
        (self.root / "services/api").mkdir(parents=True)
        (self.root / "services/api/AGENTS.md").write_text("# API\n\nVerify: `<VERIFY_COMMAND>`\n", encoding="utf-8")

        # 3 levels deep, vendor/venv, gitignored, and symlink/junction nested AGENTS.md must be skipped
        for skipped_rel in (
            "services/api/internal/AGENTS.md",
            "node_modules/foo/AGENTS.md",
            ".venv/AGENTS.md",
            "ignored_pkg/AGENTS.md",
        ):
            p = self.root / skipped_rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# {{PROJECT_NAME}} <CHAT_LANGUAGE>\n", encoding="utf-8")
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(force_rmtree, outside)
        (outside / "AGENTS.md").write_text("# {{PROJECT_NAME}}\n", encoding="utf-8")
        link_dir = self.root / "linked_pkg"
        if try_symlink(link_dir, outside, is_dir=True) or try_junction(link_dir, outside):
            self.addCleanup(lambda: os.rmdir(link_dir) if link_dir.is_junction() else None)

        res = run_ws("check", self.root)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        findings = json.loads(res.stdout)["findings"]
        flagged_files = {f["file"] for f in findings}
        self.assertEqual(flagged_files, {"packages/AGENTS.md", "services/api/AGENTS.md"}, findings)

        # Fixing the two non-ignored nested AGENTS.md files yields zero findings
        (self.root / "packages/AGENTS.md").write_text("# Monorepo packages\n", encoding="utf-8")
        (self.root / "services/api/AGENTS.md").write_text("# API\n\nVerify: `pytest`\n", encoding="utf-8")
        clean = run_ws("check", self.root)
        self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
        self.assertEqual(json.loads(clean.stdout), {"mode": "quick", "findings": []})


class ReviewPackageTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(force_rmtree, self.root)

    def _seed_brownfield(self, branch="main"):
        init_repo(self.root, branch=branch)
        lines = [f"line {i:02d}\n" for i in range(1, 31)]
        (self.root / "app.py").write_text("".join(lines), encoding="utf-8")
        (self.root / ".gitignore").write_text("ignored.log\n", encoding="utf-8")
        git(self.root, "add", "app.py", ".gitignore")
        git(self.root, "commit", "-m", "initial")

    def test_brownfield_feature_branch_uses_merge_base_and_u10_context(self):
        self._seed_brownfield("main")
        fork_sha = git(self.root, "rev-parse", "HEAD").stdout.strip()
        git(self.root, "checkout", "-b", "feat/demo")
        lines = (self.root / "app.py").read_text(encoding="utf-8").splitlines(keepends=True)
        lines[14] = "line 15 CHANGED\n"
        (self.root / "app.py").write_text("".join(lines), encoding="utf-8")
        git(self.root, "add", "app.py")
        git(self.root, "commit", "-m", "feat change")
        # Advance main independently after branch diverged
        git(self.root, "checkout", "main")
        (self.root / "other.txt").write_text("unrelated main commit\n", encoding="utf-8")
        git(self.root, "add", "other.txt")
        git(self.root, "commit", "-m", "advance main")
        git(self.root, "checkout", "feat/demo")

        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file() and ".git" not in p.parts}
        res = run_ws("review-package", self.root, "--json")
        after = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file() and ".git" not in p.parts}
        self.assertEqual(before, after, "review-package must write nothing")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(res.stdout.isascii())
        pkg = json.loads(res.stdout)
        self.assertEqual(pkg["scope"], "branch")
        self.assertEqual(pkg["base_ref"], "main")
        self.assertEqual(pkg["merge_base"], fork_sha)
        self.assertIsNone(pkg["spec"])
        paths = [f["path"] for f in pkg["tracked_files"]]
        self.assertEqual(paths, ["app.py"])
        self.assertIn("line 05\n", pkg["diff"])
        self.assertIn("line 25\n", pkg["diff"])
        self.assertIn("+line 15 CHANGED\n", pkg["diff"])

        md = run_ws("review-package", self.root)
        self.assertEqual(md.returncode, 0, md.stderr)
        self.assertIn("# Review package", md.stdout)
        self.assertIn("## Overflow manifest", md.stdout)
        self.assertIn("`app.py`", md.stdout)

    def test_default_branch_dirty_tree_and_untracked_files(self):
        self._seed_brownfield("main")
        (self.root / "app.py").write_text("edited unstaged\n", encoding="utf-8")
        (self.root / "staged.py").write_text("staged = True\n", encoding="utf-8")
        git(self.root, "add", "staged.py")
        (self.root / "fresh.py").write_text("print('hi')\n", encoding="utf-8")
        (self.root / "ignored.log").write_text("secret log\n", encoding="utf-8")

        res = run_ws("review-package", self.root, "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        pkg = json.loads(res.stdout)
        self.assertEqual(pkg["scope"], "working-tree")
        self.assertTrue(pkg["dirty"])
        tracked_paths = {f["path"] for f in pkg["tracked_files"]}
        self.assertEqual(tracked_paths, {"app.py", "staged.py"})
        untracked_paths = [u["path"] for u in pkg["untracked_files"]]
        self.assertEqual(untracked_paths, ["fresh.py"])
        self.assertTrue(pkg["untracked_files"][0]["included"])
        self.assertIn("print('hi')", pkg["untracked_files"][0]["preview"])
        self.assertNotIn("secret log", res.stdout)

    def test_unusual_single_commit_branch_and_explicit_base(self):
        self._seed_brownfield("trunk")
        first = git(self.root, "rev-parse", "HEAD").stdout.strip()
        (self.root / "app.py").write_text("dirty on trunk\n", encoding="utf-8")
        res = run_ws("review-package", self.root, "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["scope"], "working-tree")

        git(self.root, "add", "app.py")
        git(self.root, "commit", "-m", "second")
        exp = run_ws("review-package", self.root, "--base", first, "--json")
        self.assertEqual(exp.returncode, 0, exp.stderr)
        pkg = json.loads(exp.stdout)
        self.assertEqual(pkg["scope"], "explicit-base")
        self.assertEqual(pkg["merge_base"], first)

        bad_flag = run_ws("review-package", self.root, "--base", "--all")
        self.assertEqual(bad_flag.returncode, 2)

    def test_unborn_repo_and_non_git_dir(self):
        self.assertEqual(run_ws("review-package", self.root).returncode, 2)
        init_repo(self.root, "main")
        (self.root / "new.py").write_text("x = 1\n", encoding="utf-8")
        res = run_ws("review-package", self.root, "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        pkg = json.loads(res.stdout)
        self.assertEqual(pkg["scope"], "unborn")
        self.assertEqual([u["path"] for u in pkg["untracked_files"]], ["new.py"])

    def test_budget_overflow_manifest_and_lockfile_priority(self):
        self._seed_brownfield("main")
        (self.root / "small.py").write_text("a = 1\n", encoding="utf-8")
        (self.root / "package-lock.json").write_text("{\n" + '  "k": "v",\n' * 120 + '  "z": 1\n}\n', encoding="utf-8")
        git(self.root, "add", "small.py", "package-lock.json")
        (self.root / "huge_untracked.txt").write_text("x" * 2000, encoding="utf-8")
        (self.root / "blob.bin").write_bytes(b"\x00\x01\x02binary")

        res = run_ws("review-package", self.root, "--max-bytes", "500", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        pkg = json.loads(res.stdout)
        self.assertLessEqual(pkg["budget"]["used_bytes"], 500)
        self.assertTrue(pkg["budget"]["truncated"])
        tracked_map = {f["path"]: f for f in pkg["tracked_files"]}
        self.assertTrue(tracked_map["small.py"]["included"])
        self.assertFalse(tracked_map["package-lock.json"]["included"])
        overflow = {o["path"]: o["reason"] for o in pkg["overflow"]}
        self.assertEqual(overflow["package-lock.json"], "max-bytes budget exceeded")
        self.assertEqual(overflow["huge_untracked.txt"], "max-bytes budget exceeded")
        self.assertEqual(overflow["blob.bin"], "binary")
        self.assertEqual(run_ws("review-package", self.root, "--max-bytes", "0").returncode, 2)

    def test_spec_auto_discovery_explicit_and_traversal_rejection(self):
        self._seed_brownfield("main")
        active = self.root / "specs/active"
        active.mkdir(parents=True)
        (active / "README.md").write_text("# Active specs\n", encoding="utf-8")
        spec1 = active / "0001-login.md"
        spec1.write_text("# Spec 0001 — Login\n\nStatus: In progress\nSensitive area: SA-1\n", encoding="utf-8")

        pkg1 = json.loads(run_ws("review-package", self.root, "--json").stdout)
        self.assertEqual(pkg1["spec"]["path"], "specs/active/0001-login.md")
        self.assertEqual(pkg1["spec"]["sensitive_area"], "SA-1")

        spec2 = active / "0002-export.md"
        spec2.write_text("# Spec 0002 — Export\n", encoding="utf-8")
        pkg2 = json.loads(run_ws("review-package", self.root, "--json").stdout)
        self.assertIsNone(pkg2["spec"])

        pkg3 = json.loads(run_ws("review-package", self.root, "--spec", "specs/active/0002-export.md", "--json").stdout)
        self.assertEqual(pkg3["spec"]["path"], "specs/active/0002-export.md")

        with tempfile.TemporaryDirectory() as outside:
            ext = Path(outside) / "escape.md"
            ext.write_text("# Escape\n", encoding="utf-8")
            self.assertEqual(run_ws("review-package", self.root, "--spec", str(ext)).returncode, 2)
        self.assertEqual(run_ws("review-package", self.root, "--spec", "../outside.md").returncode, 2)

    def test_git_mode_120000_tracked_symlink_rejected_without_os_privilege(self):
        self._seed_brownfield("main")
        blob = subprocess.run(
            ["git", "-C", str(self.root), "hash-object", "-w", "--stdin"],
            input="/etc/passwd", capture_output=True, text=True, check=True, env=clean_git_env(),
        ).stdout.strip()
        git(self.root, "update-index", "--add", "--cacheinfo", f"120000,{blob},sym.txt")
        git(self.root, "checkout", "-b", "feat/sym")
        git(self.root, "commit", "-m", "add git symlink")
        (self.root / "sym.txt").write_text("/etc/passwd", encoding="utf-8")
        for symlinks in ("false", "true"):
            with self.subTest(core_symlinks=symlinks):
                git(self.root, "config", "core.symlinks", symlinks)
                res = run_ws("review-package", self.root, "--json")
                self.assertEqual(res.returncode, 0, res.stderr)
                pkg = json.loads(res.stdout)
                overflow = {o["path"]: o["reason"] for o in pkg["overflow"]}
                self.assertEqual(overflow.get("sym.txt"), "symlink")
                self.assertNotIn("/etc/passwd", pkg["diff"])

    def test_os_symlinks_rejected_for_untracked_spec_and_root(self):
        self._seed_brownfield("main")
        with tempfile.TemporaryDirectory() as outside:
            secret = Path(outside) / "secret.txt"
            secret.write_text("TOP_SECRET_OUTSIDE_DATA", encoding="utf-8")
            link = self.root / "leak.txt"
            if not try_symlink(link, secret):
                self.skipTest("symlinks unavailable")
            res = run_ws("review-package", self.root, "--json")
            self.assertEqual(res.returncode, 0, res.stderr)
            pkg = json.loads(res.stdout)
            self.assertNotIn("TOP_SECRET_OUTSIDE_DATA", res.stdout)
            self.assertTrue(any(o["path"] == "leak.txt" and o["reason"] == "symlink" for o in pkg["overflow"]))

            self.assertEqual(run_ws("review-package", self.root, "--spec", "leak.txt").returncode, 2)

            root_link = Path(outside) / "repo-link"
            if try_symlink(root_link, self.root, is_dir=True):
                self.assertEqual(run_ws("review-package", root_link).returncode, 2)

    @unittest.skipUnless(sys.platform == "win32", "Windows NTFS junction test")
    def test_windows_junction_rejected_for_spec_root_and_check(self):
        self._seed_brownfield("main")
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(force_rmtree, outside)
        (outside / "secret.md").write_text("# TOP_SECRET_JUNCTION\n", encoding="utf-8")
        junc = self.root / "junc"
        if not try_junction(junc, outside):
            self.skipTest("junctions unavailable")
        self.addCleanup(lambda: os.rmdir(junc) if junc.is_junction() else None)
        self.assertEqual(run_ws("review-package", self.root, "--spec", "junc/secret.md").returncode, 2)
        self.assertEqual(run_ws("review-package", self.root, "--spec", str(junc / "secret.md")).returncode, 2)
        root_junc = outside / "repo-junc"
        if try_junction(root_junc, self.root):
            self.addCleanup(lambda: os.rmdir(root_junc) if root_junc.is_junction() else None)
            self.assertEqual(run_ws("review-package", root_junc).returncode, 2)
            self.assertEqual(run_ws("check", root_junc).returncode, 2)
        res = run_ws("review-package", self.root, "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("TOP_SECRET_JUNCTION", res.stdout)

        quick = Path(tempfile.mkdtemp())
        self.addCleanup(force_rmtree, quick)
        make_quick_workspace(quick)
        shutil.rmtree(quick / "docs")
        (outside / "architecture.md").write_text("# External arch\n", encoding="utf-8")
        if try_junction(quick / "docs", outside):
            self.addCleanup(lambda: os.rmdir(quick / "docs") if (quick / "docs").is_junction() else None)
            chk = run_ws("check", quick)
            self.assertEqual(chk.returncode, 1)
            self.assertTrue(any("symlink" in f["reason"] for f in json.loads(chk.stdout)["findings"]))

    def test_renamed_file_diff_is_included_with_stats(self):
        self._seed_brownfield("main")
        git(self.root, "checkout", "-b", "feat/rename")
        git(self.root, "mv", "app.py", "renamed_app.py")
        git(self.root, "commit", "-m", "rename app")
        res = run_ws("review-package", self.root, "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        pkg = json.loads(res.stdout)
        self.assertEqual(len(pkg["tracked_files"]), 1)
        self.assertEqual(pkg["tracked_files"][0]["path"], "renamed_app.py")
        self.assertTrue(pkg["tracked_files"][0]["status"].startswith("R"))
        self.assertTrue(pkg["tracked_files"][0]["included"])
        self.assertIn("rename to renamed_app.py", pkg["diff"])

    def test_untrusted_git_diff_config_blocked_and_normalized(self):
        self._seed_brownfield("main")
        pwned = self.root / "pwned.txt"
        py_exe = Path(sys.executable).as_posix()
        ext_cmd = f'"{py_exe}" -c "open(\'{pwned.as_posix()}\', \'w\').write(\'ran\')"'
        git(self.root, "config", "diff.external", ext_cmd)
        git(self.root, "config", "diff.evil.textconv", ext_cmd)
        git(self.root, "config", "color.ui", "always")
        git(self.root, "config", "diff.noprefix", "true")
        git(self.root, "config", "diff.mnemonicPrefix", "true")
        (self.root / ".gitattributes").write_text("*.py diff=evil\n", encoding="utf-8")
        (self.root / "app.py").write_text("changed = 1\n", encoding="utf-8")

        res = run_ws("review-package", self.root, "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(pwned.exists(), "diff.external or textconv must never execute")
        pkg = json.loads(res.stdout)
        self.assertNotIn("\x1b", pkg["diff"])
        self.assertIn("diff --git a/app.py b/app.py", pkg["diff"])

    def test_diff_renames_copies_does_not_double_include_source(self):
        self._seed_brownfield("main")
        git(self.root, "config", "diff.renames", "copies")
        orig = (self.root / "app.py").read_text(encoding="utf-8")
        (self.root / "copy.py").write_text(orig, encoding="utf-8")
        (self.root / "app.py").write_text(orig + "extra = 1\n", encoding="utf-8")
        git(self.root, "add", "app.py", "copy.py")

        res = run_ws("review-package", self.root, "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        pkg = json.loads(res.stdout)
        self.assertEqual(pkg["diff"].count("diff --git a/app.py b/app.py"), 1)
        self.assertEqual(pkg["diff"].count("diff --git a/copy.py b/copy.py"), 1)

    def test_unborn_head_includes_unstaged_edits_to_staged_files(self):
        init_repo(self.root, "main")
        (self.root / "s.py").write_text("staged_v1 = 1\n", encoding="utf-8")
        git(self.root, "add", "s.py")
        (self.root / "s.py").write_text("unstaged_v2 = 2\n", encoding="utf-8")

        res = run_ws("review-package", self.root, "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        pkg = json.loads(res.stdout)
        self.assertEqual(pkg["scope"], "unborn")
        self.assertIsNone(pkg["merge_base"])
        self.assertIn("unstaged_v2 = 2", pkg["diff"])
        self.assertNotIn("staged_v1 = 1", pkg["diff"])

    def test_failed_per_file_git_diff_moves_file_to_overflow(self):
        self._seed_brownfield("main")
        (self.root / "app.py").write_text("modified = True\n", encoding="utf-8")
        scripts_dir = str(ROOT / "core/scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import workspace

        real_git_diff = workspace._git_diff

        def flaky_diff(root, *args, **kwargs):
            if args and args[0] == "-U10":
                return types.SimpleNamespace(returncode=128, stdout="", stderr="fatal: simulated failure")
            return real_git_diff(root, *args, **kwargs)

        with mock.patch.object(workspace, "_git_diff", side_effect=flaky_diff):
            pkg = workspace.build_review_package(self.root)
        self.assertEqual(pkg["diff"], "")
        self.assertFalse(pkg["tracked_files"][0]["included"])
        self.assertTrue(
            any(o["path"] == "app.py" and o["reason"] == "git diff failed" for o in pkg["overflow"]),
            pkg["overflow"],
        )

    def test_unborn_head_falls_back_when_sha1_empty_tree_fails(self):
        init_repo(self.root, "main")
        (self.root / "s.py").write_text("x = 1\n", encoding="utf-8")
        git(self.root, "add", "s.py")
        scripts_dir = str(ROOT / "core/scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import workspace

        real_git_diff = workspace._git_diff
        calls = []

        def reject_first_sha1(root, *args, **kwargs):
            calls.append(args)
            if len(calls) == 1 and workspace.EMPTY_TREE_SHA1 in args:
                return types.SimpleNamespace(returncode=128, stdout="", stderr="bad object")
            return real_git_diff(root, *args, **kwargs)

        with mock.patch.object(workspace, "_git_diff", side_effect=reject_first_sha1):
            pkg = workspace.build_review_package(self.root)
        self.assertEqual(pkg["scope"], "unborn")
        self.assertIn("+x = 1", pkg["diff"])
        self.assertGreaterEqual(len(calls), 2)

    def test_resolve_diff_base_ignores_dash_prefixed_origin_head_and_main_catches_timeout(self):
        self._seed_brownfield("feat/test")
        scripts_dir = str(ROOT / "core/scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import workspace

        real_git = workspace._git
        seen_rev_parse = []

        def fake_git(root, *args, **kwargs):
            if "symbolic-ref" in args:
                return types.SimpleNamespace(returncode=0, stdout="-evil-ref\n", stderr="")
            if "rev-parse" in args:
                seen_rev_parse.append(args)
            return real_git(root, *args, **kwargs)

        head = git(self.root, "rev-parse", "HEAD").stdout.strip()
        with mock.patch.object(workspace, "_git", side_effect=fake_git):
            diff_base, label, scope = workspace._resolve_diff_base(self.root, "feat/test", head, None)
        self.assertEqual((diff_base, label, scope), (head, "HEAD", "working-tree"))
        self.assertFalse(any(any(str(a).startswith("-evil-ref") for a in call) for call in seen_rev_parse), seen_rev_parse)

        import contextlib
        import io
        err_buf = io.StringIO()
        with mock.patch.object(workspace, "build_review_package", side_effect=subprocess.TimeoutExpired(["git"], 15)):
            with contextlib.redirect_stderr(err_buf):
                rc = workspace.main(["review-package", str(self.root)])
        self.assertEqual(rc, 2)
        self.assertIn("timed out", err_buf.getvalue())

    def test_single_pass_35_file_branch_diff_git_call_budget_and_5_tier_priority(self):
        init_repo(self.root, branch="main")
        (self.root / "docs").mkdir(parents=True, exist_ok=True)
        (self.root / "docs/domain.md").write_text(
            "# Domain\n\n## Sensitive areas\n\n- SA-1 — Auth — services/auth/ — credential bypass\n",
            encoding="utf-8",
        )
        (self.root / "specs/active").mkdir(parents=True, exist_ok=True)
        (self.root / "specs/active/0004-auth.md").write_text(
            "# Spec 0004 — Auth token hardening\n\n"
            "Status: In progress\n"
            "Mode: strict\n"
            "Sensitive area: SA-1\n"
            "Self-check: done\n\n"
            "## Scope\n\n"
            "Harden signature verification in `services/auth/security.py`.\n",
            encoding="utf-8",
        )
        (self.root / "aaa_docs").mkdir(parents=True, exist_ok=True)
        for idx in range(20):
            (self.root / f"aaa_docs/doc_{idx:02d}.md").write_text(f"# Doc {idx:02d}\n\nInitial.\n", encoding="utf-8")
        (self.root / "packages/ui").mkdir(parents=True, exist_ok=True)
        for idx in range(10):
            (self.root / f"packages/ui/comp_{idx:02d}.tsx").write_text(
                f"export const Comp{idx:02d} = () => <div>v1</div>;\n",
                encoding="utf-8",
            )
        (self.root / "services/auth").mkdir(parents=True, exist_ok=True)
        (self.root / "services/auth/security.py").write_text("def verify(tok):\n    return True\n", encoding="utf-8")
        lockfiles = ("package-lock.json", "pnpm-lock.yaml", "Cargo.lock", "uv.lock")
        for lf in lockfiles:
            (self.root / lf).write_text("# lock v1\n", encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "seed 35-file monorepo")

        git(self.root, "checkout", "-b", "feat/0004-auth")
        # 20 aaa_docs/*.md totaling ~80 KB (> 65536 budget)
        prose_chunk = ("Documentation paragraph with detailed prose words for filler budget testing.\n" * 54)
        for idx in range(20):
            (self.root / f"aaa_docs/doc_{idx:02d}.md").write_text(
                f"# Doc {idx:02d}\n\n{prose_chunk}",
                encoding="utf-8",
            )
        # 10 packages/ui/comp_XX.tsx production files
        for idx in range(10):
            (self.root / f"packages/ui/comp_{idx:02d}.tsx").write_text(
                f"export const Comp{idx:02d} = () => <button data-idx='{idx}'>v2</button>;\n",
                encoding="utf-8",
            )
        # 1 SA-1 / spec-cited security file
        (self.root / "services/auth/security.py").write_text(
            "import hmac\n\ndef verify(tok, sig, key):\n    return hmac.compare_digest(sig, key)\n",
            encoding="utf-8",
        )
        # 4 oversized lockfiles (> 65536 bytes each)
        big_lock = "".join(f'  "dep-{i:04d}": "1.0.{i}",\n' for i in range(2400))
        for lf in lockfiles:
            (self.root / lf).write_text("{\n" + big_lock + '  "end": true\n}\n', encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "35-file feature branch changes")

        scripts_dir = str(ROOT / "core/scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import workspace

        git_calls = []
        real_git = workspace._git

        def spy_git(root, *args, **kwargs):
            git_calls.append(args)
            return real_git(root, *args, **kwargs)

        with mock.patch.object(workspace, "_git", side_effect=spy_git):
            pkg = workspace.build_review_package(self.root, max_bytes=65536)

        self.assertLessEqual(
            len(git_calls), 10,
            f"expected O(1) <= 10 Git calls for 35-file diff, got {len(git_calls)}: {git_calls}",
        )
        self.assertLessEqual(pkg["budget"]["used_bytes"], 65536)
        self.assertEqual(pkg["spec"]["path"], "specs/active/0004-auth.md")
        self.assertEqual(len(pkg["tracked_files"]), 35)

        by_path = {f["path"]: f for f in pkg["tracked_files"]}
        # Tier 0 (spec + SA-1 cited) and Tier 1 (10 production code files) MUST all be included
        self.assertTrue(by_path["services/auth/security.py"]["included"])
        for idx in range(10):
            self.assertTrue(by_path[f"packages/ui/comp_{idx:02d}.tsx"]["included"], f"comp_{idx:02d}.tsx omitted!")
        # Tier 4 oversized lockfiles MUST all be omitted in overflow
        overflow_by_path = {o["path"]: o for o in pkg["overflow"]}
        for lf in lockfiles:
            self.assertFalse(by_path[lf]["included"])
            self.assertEqual(overflow_by_path[lf]["reason"], "max-bytes budget exceeded")
        # Tier 0 appears before Tier 1, and Tier 1 appears before Tier 3 prose in the packed diff
        sec_pos = pkg["diff"].index("diff --git a/services/auth/security.py b/services/auth/security.py")
        ui_pos = pkg["diff"].index("diff --git a/packages/ui/comp_00.tsx b/packages/ui/comp_00.tsx")
        doc_pos = pkg["diff"].index("diff --git a/aaa_docs/doc_00.md b/aaa_docs/doc_00.md")
        self.assertLess(sec_pos, ui_pos)
        self.assertLess(ui_pos, doc_pos)

    def test_five_tier_ordering_places_tests_between_prod_code_and_docs(self):
        init_repo(self.root, branch="main")
        (self.root / "specs/active").mkdir(parents=True)
        (self.root / "specs/active/0001-guard.md").write_text(
            "# Spec 0001 — Guard\n\nStatus: In progress\nSensitive area: SA-1\n\nTouch `z_core/guard.py`.\n",
            encoding="utf-8",
        )
        files = {
            "aaa_docs/notes.md": "# Notes\n",
            "b_tests/test_guard.py": "def test_ok():\n    assert True\n",
            "m_src/service.py": "def run():\n    return 1\n",
            "z_core/guard.py": "def check():\n    return True\n",
            "uv.lock": "version = 1\n",
        }
        for rel, content in files.items():
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "initial")

        git(self.root, "checkout", "-b", "feat/0001-guard")
        for rel, content in files.items():
            (self.root / rel).write_text(content + "# updated\n", encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "touch all 5 tiers")

        pkg = json.loads(run_ws("review-package", self.root, "--json").stdout)
        ordered_paths = [f["path"] for f in pkg["tracked_files"]]
        self.assertEqual(
            ordered_paths,
            [
                "z_core/guard.py",       # Tier 0: spec-cited
                "m_src/service.py",      # Tier 1: production code
                "b_tests/test_guard.py", # Tier 2: test file
                "aaa_docs/notes.md",     # Tier 3: docs / *.md prose
                "uv.lock",               # Tier 4: lockfile
            ],
        )

    def test_monorepo_subdirectory_scoping_isolates_diff_and_resolves_local_or_root_spec(self):
        init_repo(self.root, branch="main")
        (self.root / "specs/active").mkdir(parents=True)
        (self.root / "specs/active/0004-root-api.md").write_text(
            "# Spec 0004 — Root API spec\n\nStatus: In progress\n",
            encoding="utf-8",
        )
        (self.root / "services/api").mkdir(parents=True)
        (self.root / "services/api/handler.py").write_text("def handle():\n    return 200\n", encoding="utf-8")
        (self.root / "services/web").mkdir(parents=True)
        (self.root / "services/web/page.tsx").write_text("export const Page = () => null;\n", encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "seed monorepo")

        git(self.root, "checkout", "-b", "feat/0004-api")
        (self.root / "services/api/handler.py").write_text("def handle():\n    return 201\n", encoding="utf-8")
        (self.root / "services/web/page.tsx").write_text("export const Page = () => <main />;\n", encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "edit both services")
        (self.root / "services/api/new_route.py").write_text("ROUTE = '/v2'\n", encoding="utf-8")
        (self.root / "services/web/extra.tsx").write_text("export const Extra = 1;\n", encoding="utf-8")

        scripts_dir = str(ROOT / "core/scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import workspace

        pkg = workspace.build_review_package(self.root / "services/api")
        self.assertEqual(pkg["scope_subdir"], "services/api")
        self.assertEqual([f["path"] for f in pkg["tracked_files"]], ["services/api/handler.py"])
        self.assertEqual([u["path"] for u in pkg["untracked_files"]], ["services/api/new_route.py"])
        self.assertIn("services/api/handler.py", pkg["diff"])
        self.assertNotIn("services/web/page.tsx", pkg["diff"])
        self.assertEqual(pkg["spec"]["path"], "specs/active/0004-root-api.md")

        # Service-local specs/active takes precedence over root specs/active when present
        local_active = self.root / "services/api/specs/active"
        local_active.mkdir(parents=True)
        (local_active / "0001-local-api.md").write_text("# Spec 0001 — Local API\n\nStatus: In progress\n", encoding="utf-8")
        pkg_local = workspace.build_review_package(self.root / "services/api")
        self.assertEqual(pkg_local["spec"]["path"], "services/api/specs/active/0001-local-api.md")

    def test_multi_spec_resolution_modified_tracked_then_branch_token_then_explicit_overflow(self):
        self._seed_brownfield("main")
        active = self.root / "specs/active"
        active.mkdir(parents=True)
        spec_auth = active / "0004-auth.md"
        spec_bill = active / "0005-billing.md"
        spec_auth.write_text("# Spec 0004 — Auth\n\nStatus: In progress\n", encoding="utf-8")
        spec_bill.write_text("# Spec 0005 — Billing\n\nStatus: In progress\n", encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "add two active specs")

        # (1) Single active spec modified in tracked_paths wins even on an unrelated branch name
        git(self.root, "checkout", "-b", "feat/misc-work")
        spec_auth.write_text("# Spec 0004 — Auth\n\nStatus: In progress\n\nUpdated criteria.\n", encoding="utf-8")
        (self.root / "app.py").write_text("auth_updated = True\n", encoding="utf-8")
        git(self.root, "add", "specs/active/0004-auth.md", "app.py")
        git(self.root, "commit", "-m", "touch 0004 spec and app")
        pkg_mod = json.loads(run_ws("review-package", self.root, "--json").stdout)
        self.assertEqual(pkg_mod["spec"]["path"], "specs/active/0004-auth.md")

        # (2) Neither spec modified -> single active spec matching current branch token/ID wins
        git(self.root, "checkout", "main")
        git(self.root, "checkout", "-b", "feat/0005-billing-retry")
        (self.root / "app.py").write_text("billing_retry = True\n", encoding="utf-8")
        git(self.root, "add", "app.py")
        git(self.root, "commit", "-m", "billing retry code")
        pkg_branch = json.loads(run_ws("review-package", self.root, "--json").stdout)
        self.assertEqual(pkg_branch["spec"]["path"], "specs/active/0005-billing.md")

        # (3) Ambiguous -> None + explicit overflow entry instead of silent drop
        git(self.root, "checkout", "main")
        git(self.root, "checkout", "-b", "chore/cleanup")
        (self.root / "app.py").write_text("cleanup = True\n", encoding="utf-8")
        git(self.root, "add", "app.py")
        git(self.root, "commit", "-m", "unrelated cleanup")
        pkg_amb = json.loads(run_ws("review-package", self.root, "--json").stdout)
        self.assertIsNone(pkg_amb["spec"])
        self.assertIn(
            {"path": "specs/active", "kind": "spec", "bytes": 0, "reason": "ambiguous active specs; pass --spec"},
            pkg_amb["overflow"],
        )


if __name__ == "__main__":
    unittest.main()
