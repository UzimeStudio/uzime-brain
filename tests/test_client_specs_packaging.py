import fnmatch
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core/scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from _common import split_frontmatter_raw  # noqa: E402
import install as install_mod  # noqa: E402
import links as links_mod  # noqa: E402
import setup as setup_mod  # noqa: E402


def _run_in_process(module, argv, cwd):
    stdout, stderr = io.StringIO(), io.StringIO()
    prev_cwd = os.getcwd()
    os.chdir(cwd)
    try:
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                code = module.main([str(a) for a in argv])
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 2
    finally:
        os.chdir(prev_cwd)
    return subprocess.CompletedProcess(
        args=[str(a) for a in argv],
        returncode=code,
        stdout=stdout.getvalue(),
        stderr=stderr.getvalue(),
    )


class ClientSpecsAndPackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.vault = self.base / "vault"
        self.vault.mkdir()
        self.state = self.base / "state"
        self.persistent_py = str(
            self.base / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
        )

    def run_setup(self, *args):
        return _run_in_process(setup_mod, args, self.base)

    def run_install(self, *args):
        return _run_in_process(install_mod, args, self.base)

    def test_ephemeral_uv_python_guards_uvx_archive_and_environments_and_allows_persistent_uv_tools(self):
        ephemeral_candidates = (
            r"C:\Users\dev\AppData\Local\uv\cache\builds-v0\.tmpAbCd12\Scripts\python.exe",
            "/home/dev/.cache/uv/builds-v1/.tmp9876/bin/python",
            r"C:\Users\dev\AppData\Local\uv\cache\archive-v0\AbCdEf123456\Scripts\python.exe",
            "/home/dev/.cache/uv/archive-v0/4a8b9c0d1e2f/bin/python3",
            "/Users/dev/Library/Caches/uv/archive-v1/xyz987/bin/python",
            r"C:\Users\dev\AppData\Local\uv\cache\environments-v2\uzime-brain-9f8e7d6c\Scripts\python.exe",
            "/home/dev/.cache/uv/environments-v2/uzime-brain-deadbeef/bin/python",
            "/Users/dev/Library/Caches/uv/environments-v0/pkg-123/bin/python3.12",
        )
        for cand in ephemeral_candidates:
            with self.subTest(ephemeral=cand):
                self.assertTrue(setup_mod.is_ephemeral_uv_python(cand), cand)

        persistent_candidates = (
            r"C:\Users\dev\AppData\Roaming\uv\tools\uzime-brain\Scripts\python.exe",
            r"C:\Users\dev\AppData\Local\uv\tools\uzime-brain\Scripts\python.exe",
            "/home/dev/.local/share/uv/tools/uzime-brain/bin/python",
            "/Users/dev/.local/share/uv/tools/uzime-brain/bin/python3",
            r"C:\Users\dev\AppData\Roaming\uv\python\cpython-3.12.7-windows-x86_64-none\python.exe",
            "/home/dev/.local/share/uv/python/cpython-3.12.7-linux-x86_64-gnu/bin/python3",
            r"C:\Users\dev\repo\.venv\Scripts\python.exe",
            "/home/dev/repo/.venv/bin/python",
        )
        for cand in persistent_candidates:
            with self.subTest(persistent=cand):
                self.assertFalse(setup_mod.is_ephemeral_uv_python(cand), cand)

        claude_dir = self.base / "claude"
        claude_dir.mkdir()
        for uvx_py in (
            r"C:\Users\dev\AppData\Local\uv\cache\archive-v0\AbCdEf123456\Scripts\python.exe",
            "/home/dev/.cache/uv/environments-v2/uzime-brain-deadbeef/bin/python",
        ):
            with self.subTest(refused_bootstrap_py=uvx_py):
                res = self.run_setup(
                    "bootstrap",
                    "--vault",
                    self.vault,
                    "--claude-dir",
                    claude_dir,
                    "--with-mcp",
                    "--copy",
                    "--state",
                    self.state,
                    "--python",
                    uvx_py,
                )
                self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
                refusal = json.loads(res.stderr)
                self.assertEqual(refusal["status"], "refused")
                self.assertIn("uv tool install uzime-brain", refusal["reason"])
                self.assertIn("--python", refusal["reason"])

    def test_wheel_mode_build_mcp_args_emits_module_flag_and_skills_agents_default_to_copy(self):
        fake_pkg = self.base / "site-packages-root"
        (fake_pkg / "core/skills/setup").mkdir(parents=True)
        (fake_pkg / "core/skills/setup/SKILL.md").write_text("---\nname: setup\n---\n", encoding="utf-8")
        (fake_pkg / "core/agents").mkdir(parents=True)
        (fake_pkg / "core/agents/brain-reviewer.md").write_text("---\nname: brain-reviewer\n---\n", encoding="utf-8")
        (fake_pkg / "core/scripts").mkdir(parents=True)
        mcp_script = fake_pkg / "core/scripts/mcp.py"
        mcp_script.write_text("# stub\n", encoding="utf-8")
        machines = self.base / "machines.toml"

        with (
            patch.object(setup_mod, "PRODUCT", fake_pkg),
            patch.object(setup_mod, "SKILLS", fake_pkg / "core/skills"),
            patch.object(setup_mod, "AGENTS", fake_pkg / "core/agents"),
        ):
            wheel_args = setup_mod.build_mcp_args(mcp_script, self.vault, machines)
            self.assertEqual(
                wheel_args,
                ["-B", "-m", "core.scripts.mcp", "--vault", str(self.vault), "--machines", str(machines)],
            )
            codex_block = setup_mod.render_codex_mcp_block(self.persistent_py, mcp_script, self.vault, None)
            self.assertEqual(
                tomllib.loads(codex_block)["mcp_servers"]["uzime-brain"]["args"],
                ["-B", "-m", "core.scripts.mcp", "--vault", str(self.vault)],
            )

            skills_spec = self.base / "wheel-skills.toml"
            r_sk = self.run_setup(
                "skills",
                "--skill",
                "setup",
                "--folder",
                f"claude={self.base / 'cl-sk'}",
                "--output",
                skills_spec,
            )
            self.assertEqual(r_sk.returncode, 0, r_sk.stderr)
            self.assertEqual(json.loads(r_sk.stdout)["mode"], "copy")
            parsed_sk = tomllib.loads(skills_spec.read_text(encoding="utf-8"))
            self.assertEqual(parsed_sk["schema_version"], 2)
            self.assertEqual(parsed_sk["item"][0]["kind"], "copy")

            agents_spec = self.base / "wheel-agents.toml"
            r_ag = self.run_setup(
                "agents",
                "--client",
                "claude",
                "--folder",
                f"claude={self.base / 'cl-ag'}",
                "--output",
                agents_spec,
            )
            self.assertEqual(r_ag.returncode, 0, r_ag.stderr)
            self.assertEqual(json.loads(r_ag.stdout)["mode"], "copy")
            parsed_ag = tomllib.loads(agents_spec.read_text(encoding="utf-8"))
            self.assertEqual(parsed_ag["schema_version"], 2)
            self.assertEqual(parsed_ag["item"][0]["kind"], "copy")

            explicit_link_spec = self.base / "wheel-explicit-link.toml"
            r_lnk = self.run_setup(
                "skills",
                "--skill",
                "setup",
                "--mode",
                "link",
                "--folder",
                f"claude={self.base / 'cl-lnk'}",
                "--output",
                explicit_link_spec,
            )
            self.assertEqual(r_lnk.returncode, 0, r_lnk.stderr)
            self.assertEqual(json.loads(r_lnk.stdout)["mode"], "link")

        # Checkout mode preserves script path and link default
        checkout_args = setup_mod.build_mcp_args(ROOT / "core/scripts/mcp.py", self.vault)
        self.assertEqual(checkout_args, ["-B", str(ROOT / "core/scripts/mcp.py"), "--vault", str(self.vault)])

    def test_opencode_v2_mcp_servers_schema_legacy_fallback_and_jsonc_detection(self):
        # 1. Fresh opencode_dir writes v2 mcp.servers.uzime-brain without "enabled": True
        opencode_v2 = self.base / "opencode-v2"
        opencode_v2.mkdir()
        (opencode_v2 / "opencode.jsonc").write_text("// user jsonc override\n{}\n", encoding="utf-8")

        common_v2 = [
            "bootstrap",
            "--vault",
            self.vault,
            "--opencode-dir",
            opencode_v2,
            "--with-mcp",
            "--copy",
            "--state",
            self.state,
            "--python",
            self.persistent_py,
        ]
        prev_v2 = self.run_setup(*common_v2)
        self.assertEqual(prev_v2.returncode, 0, prev_v2.stderr)
        prev_v2_data = json.loads(prev_v2.stdout)
        self.assertTrue(
            any("opencode.jsonc" in w for w in prev_v2_data.get("warnings", [])),
            prev_v2_data.get("warnings"),
        )

        app_v2 = self.run_setup(*common_v2, "--apply", "--plan-hash", prev_v2_data["plan_hash"])
        self.assertEqual(app_v2.returncode, 0, app_v2.stderr)
        written_v2 = json.loads((opencode_v2 / "opencode.json").read_text(encoding="utf-8"))
        self.assertIn("servers", written_v2["mcp"])
        srv_v2 = written_v2["mcp"]["servers"]["uzime-brain"]
        self.assertEqual(srv_v2["type"], "local")
        self.assertNotIn("enabled", srv_v2)
        self.assertEqual(srv_v2["command"][0], self.persistent_py)

        drift = json.loads(self.run_install("status", "--state", self.state, "--check-drift").stdout)
        self.assertFalse(drift["has_drift"])
        self.assertEqual(self.run_install("rollback", "--state", self.state).returncode, 0)
        self.assertFalse((opencode_v2 / "opencode.json").exists())

        # 2. Existing legacy v1 opencode.json (direct mcp.<other>.type without mcp.servers) falls back to mcp.uzime-brain
        opencode_v1 = self.base / "opencode-v1"
        opencode_v1.mkdir()
        legacy_raw = json.dumps({"mcp": {"legacy_srv": {"type": "local", "command": ["echo"]}}}, indent=2) + "\n"
        (opencode_v1 / "opencode.json").write_text(legacy_raw, encoding="utf-8", newline="\n")
        state_v1 = self.base / "state-v1"
        common_v1 = [
            "bootstrap",
            "--vault",
            self.vault,
            "--opencode-dir",
            opencode_v1,
            "--with-mcp",
            "--copy",
            "--state",
            state_v1,
            "--python",
            self.persistent_py,
        ]
        prev_v1 = json.loads(self.run_setup(*common_v1).stdout)
        app_v1 = self.run_setup(*common_v1, "--apply", "--plan-hash", prev_v1["plan_hash"])
        self.assertEqual(app_v1.returncode, 0, app_v1.stderr)
        written_v1 = json.loads((opencode_v1 / "opencode.json").read_text(encoding="utf-8"))
        self.assertNotIn("servers", written_v1["mcp"])
        self.assertIn("legacy_srv", written_v1["mcp"])
        self.assertEqual(written_v1["mcp"]["uzime-brain"]["type"], "local")
        self.assertEqual(self.run_install("rollback", "--state", state_v1).returncode, 0)
        self.assertEqual((opencode_v1 / "opencode.json").read_text(encoding="utf-8"), legacy_raw)

        # 3. detect() surfaces opencode.jsonc existence
        fake_home = self.base / "oc-home"
        oc_cfg_dir = fake_home / ".config/opencode"
        oc_cfg_dir.mkdir(parents=True)
        (oc_cfg_dir / "opencode.jsonc").write_text("{}\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("UZIME_BRAIN_")}
        env.update(HOME=str(fake_home), USERPROFILE=str(fake_home))
        env.pop("XDG_CONFIG_HOME", None)
        det = setup_mod.detect(fake_home, env, ROOT)
        oc_facts = det["agents"]["opencode"]
        has_jsonc_flag = any(
            isinstance(v, dict) and v.get("path", "").endswith("opencode.jsonc") and v.get("exists") is True
            for v in oc_facts.values()
        )
        has_jsonc_warn = any("opencode.jsonc" in w for w in det.get("warnings", []))
        self.assertTrue(has_jsonc_flag or has_jsonc_warn, f"detect() did not surface opencode.jsonc: {det}")

    def test_codex_autodetect_creates_missing_dot_agents_skills_and_rolls_back(self):
        fake_home = self.base / "codex-fresh-home"
        (fake_home / ".codex").mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("UZIME_BRAIN_")}
        env.update(HOME=str(fake_home), USERPROFILE=str(fake_home))
        env.pop("CODEX_HOME", None)
        env.pop("XDG_CONFIG_HOME", None)

        with patch.dict(os.environ, env, clear=True):
            # Preview works in default link mode (not just --copy) without creating ~/.agents early
            prev_link = self.run_setup("bootstrap", "--vault", self.vault, "--state", self.state)
            self.assertEqual(prev_link.returncode, 0, prev_link.stdout + prev_link.stderr)
            rep_link = json.loads(prev_link.stdout)
            self.assertFalse(rep_link["blocked"], rep_link["steps"])
            self.assertEqual(rep_link["summary"].get("refuse", 0), 0)
            self.assertEqual(Path(rep_link["targets"]["agents_dir"]), (fake_home / ".agents").resolve())
            self.assertFalse((fake_home / ".agents").exists(), "preview must not create ~/.agents")

            app_link = self.run_setup(
                "bootstrap",
                "--vault",
                self.vault,
                "--state",
                self.state,
                "--apply",
                "--plan-hash",
                rep_link["plan_hash"],
            )
            self.assertEqual(app_link.returncode, 0, app_link.stdout + app_link.stderr)
            self.assertTrue((fake_home / ".agents/skills/setup/SKILL.md").is_file())

            status_res = json.loads(self.run_install("status", "--state", self.state, "--check-drift").stdout)
            self.assertFalse(status_res["has_drift"])

            rb = self.run_install("rollback", "--state", self.state)
            self.assertEqual(rb.returncode, 0, rb.stdout + rb.stderr)
            self.assertFalse((fake_home / ".agents").exists())

        # Negative safety check: symlinked/junctioned ~/.agents is NOT auto-targeted
        outside_agents = self.base / "outside-agents"
        outside_agents.mkdir()
        link_agents = fake_home / ".agents"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(outside_agents), str(link_agents))
            self.addCleanup(lambda: os.rmdir(link_agents) if os.path.lexists(link_agents) and link_agents.is_junction() else None)
        else:
            link_agents.symlink_to(outside_agents, target_is_directory=True)

        with patch.dict(os.environ, env, clear=True):
            prev_junc = json.loads(self.run_setup("bootstrap", "--vault", self.vault, "--state", self.base / "st2").stdout)
            self.assertIsNone(prev_junc["targets"]["agents_dir"])
            self.assertEqual(list(outside_agents.iterdir()), [])

    def test_detect_configured_vault_takes_precedence_over_checkout_vault(self):
        fake_home = self.base / "det-home"
        fake_home.mkdir()
        fake_checkout = self.base / "brain-checkout"
        (fake_checkout / ".git").mkdir(parents=True)
        (fake_checkout / "vault").mkdir(parents=True)

        ext_vault = self.base / "external-v2-vault"
        machines_file = fake_home / ".config/uzime-brain/machines.toml"
        init_res = self.run_setup(
            "init",
            "--format",
            "v2",
            "--vault",
            ext_vault,
            "--vault-name",
            "External Brain",
            "--machines",
            machines_file,
            "--name",
            "Ada Lovelace",
            "--reading-language",
            "en",
            "--reply-language",
            "en",
            "--time-zone",
            "UTC",
            "--apply",
        )
        self.assertEqual(init_res.returncode, 0, init_res.stderr)

        env = {k: v for k, v in os.environ.items() if not k.startswith("UZIME_BRAIN_")}
        env.update(HOME=str(fake_home), USERPROFILE=str(fake_home))
        report = setup_mod.detect(fake_home, env, fake_checkout)
        self.assertIsNotNone(report["configured_vault"])
        self.assertEqual(Path(report["configured_vault"]["vault_root"]).resolve(), ext_vault.resolve())
        self.assertTrue(report["existing_files"]["brain_toml"]["exists"])
        self.assertEqual(
            Path(report["existing_files"]["brain_toml"]["path"]).resolve(),
            (ext_vault / "brain.toml").resolve(),
        )
        self.assertTrue(report["existing_files"]["identity"]["exists"])
        self.assertEqual(
            Path(report["existing_files"]["identity"]["path"]).resolve(),
            (ext_vault / "Me.local.md").resolve(),
        )

    def test_brain_reviewer_frontmatter_has_cursor_readonly_and_byte_exact_codex_sync(self):
        md_path = ROOT / "core/agents/brain-reviewer.md"
        toml_path = ROOT / "core/agents/codex/brain-reviewer.toml"
        md_text = md_path.read_text(encoding="utf-8")
        fm_raw, md_body, _ = split_frontmatter_raw(md_text, strict=True)
        fm = yaml.safe_load(fm_raw)
        self.assertIs(fm.get("readonly"), True)
        self.assertEqual(fm.get("name"), "brain-reviewer")

        toml_data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        self.assertEqual(
            md_body.lstrip("\n").rstrip("\n").encode("utf-8"),
            toml_data["developer_instructions"].rstrip("\n").encode("utf-8"),
        )

    def test_projects_base_sidebar_null_guards_rejected_filter_and_review_due_view(self):
        base_path = ROOT / "core/templates/vault/Projects.base"
        raw = base_path.read_text(encoding="utf-8")
        self.assertLessEqual(len(raw.splitlines()), 140)
        data = yaml.safe_load(raw)

        top_filters = data["filters"]["and"]
        this_file_exprs = [expr for expr in top_filters if "this.file" in expr]
        self.assertEqual(len(this_file_exprs), 3)
        for expr in this_file_exprs:
            self.assertTrue(expr.startswith("!this.file || "), f"missing sidebar null guard: {expr!r}")

        views = data["views"]
        self.assertEqual(
            [v["name"] for v in views],
            ["Projects", "Compiled Notes", "Written, Wisdom & Savepoints", "Review Due"],
        )
        by_name = {v["name"]: v for v in views}

        wws_filters = by_name["Written, Wisdom & Savepoints"]["filters"]
        self.assertIn("and", wws_filters)
        self.assertIn('validity != "rejected"', wws_filters["and"])
        or_clauses = [item["or"] for item in wws_filters["and"] if isinstance(item, dict) and "or" in item]
        self.assertEqual(len(or_clauses), 1)
        for expected_type in ('type == "written"', 'type == "wisdom"', 'type == "savepoint"'):
            self.assertIn(expected_type, or_clauses[0])

        review_due = by_name["Review Due"]
        self.assertEqual(review_due["type"], "table")
        self.assertEqual(
            review_due["filters"],
            {"and": ['validity != "rejected"', "review_at", "date(review_at) <= today()"]},
        )
        self.assertEqual(
            review_due.get("sort"),
            [{"property": "review_at", "direction": "ASC"}],
        )

    def test_copied_skills_outside_repo_are_link_clean_and_update_note_mentions_source_renames(self):
        isolated_skills = self.base / "isolated-copied-skills"
        shutil.copytree(ROOT / "core/skills", isolated_skills)
        report = links_mod.check_links(isolated_skills)
        self.assertGreaterEqual(report["checked_notes"], 13)
        self.assertEqual(report["findings"], [])

        for skill_name in ("add-project", "setup", "use-project-note", "update-project-note"):
            skill_path = ROOT / "core/skills" / skill_name / "SKILL.md"
            text = skill_path.read_text(encoding="utf-8")
            self.assertLessEqual(len(text.splitlines()), 140, skill_name)
            self.assertNotIn("../../", text, f"{skill_name}/SKILL.md still has escaping ../../ link")

        upd_text = (ROOT / "core/skills/update-project-note/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("source_paths", upd_text)
        self.assertRegex(upd_text, r"renamed|deleted")

    def test_manifest_in_includes_tests_measurement_and_root_metadata_while_pruning_evals(self):
        manifest_path = ROOT / "MANIFEST.in"
        self.assertTrue(manifest_path.is_file(), "MANIFEST.in must exist")
        raw_lines = [ln.strip() for ln in manifest_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(
            raw_lines,
            [
                "include requirements.txt .gitattributes NOTICE CHANGELOG.md",
                "recursive-include tests *.py",
                "recursive-include measurement *.py *.json *.md",
                "prune **/evals",
                "global-exclude *.pyc __pycache__",
            ],
        )

        def _eval_manifest(tree_root: Path, lines: list[str], seed: set[str] | None = None) -> set[str]:
            selected = set(seed or ())
            for line in lines:
                parts = line.split()
                cmd = parts[0]
                if cmd == "include":
                    for pat in parts[1:]:
                        for match in tree_root.glob(pat):
                            if match.is_file():
                                selected.add(match.relative_to(tree_root).as_posix())
                elif cmd == "recursive-include":
                    sub_root = tree_root / parts[1]
                    if sub_root.is_dir():
                        for pat in parts[2:]:
                            for match in sub_root.rglob(pat):
                                if match.is_file():
                                    selected.add(match.relative_to(tree_root).as_posix())
                elif cmd == "prune":
                    pat = parts[1].replace("\\", "/")
                    tail = pat[3:] if pat.startswith("**/") else pat
                    selected = {
                        rel
                        for rel in selected
                        if not (
                            rel == tail
                            or rel.startswith(tail + "/")
                            or f"/{tail}/" in rel
                            or rel.endswith(f"/{tail}")
                            or fnmatch.fnmatch(rel, pat)
                        )
                    }
                elif cmd == "global-exclude":
                    pats = parts[1:]
                    selected = {
                        rel
                        for rel in selected
                        if not any(
                            fnmatch.fnmatch(Path(rel).name, pat)
                            or any(fnmatch.fnmatch(seg, pat) for seg in rel.split("/"))
                            for pat in pats
                        )
                    }
                else:
                    self.fail(f"unsupported MANIFEST.in directive: {line!r}")
            return selected

        normalized = _eval_manifest(ROOT, raw_lines)
        for required in (
            "requirements.txt",
            ".gitattributes",
            "NOTICE",
            "CHANGELOG.md",
            "tests/_platform.py",
            "tests/run_parallel.py",
            "measurement/detect.py",
        ):
            self.assertIn(required, normalized)
        self.assertFalse(any("/evals/" in p or p.startswith("evals/") for p in normalized))
        self.assertFalse(any(p.endswith(".pyc") or "__pycache__" in p for p in normalized))

        # Adversarial proof that prune **/evals and global-exclude *.pyc __pycache__ drop evals and bytecode
        synthetic = self.base / "sdist-tree"
        for rel in (
            "requirements.txt",
            ".gitattributes",
            "NOTICE",
            "CHANGELOG.md",
            "tests/_platform.py",
            "tests/run_parallel.py",
            "tests/evals/should_prune.py",
            "tests/__pycache__/cached.cpython-312.pyc",
            "measurement/detect.py",
            "measurement/evals/secret.json",
            "core/skills/setup/evals/cases.json",
        ):
            target = synthetic / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("x\n", encoding="utf-8")
        synth_selected = _eval_manifest(
            synthetic,
            raw_lines,
            seed={"core/skills/setup/SKILL.md", "core/skills/setup/evals/cases.json"},
        )
        self.assertIn("tests/_platform.py", synth_selected)
        self.assertIn("tests/run_parallel.py", synth_selected)
        self.assertIn("measurement/detect.py", synth_selected)
        self.assertNotIn("tests/evals/should_prune.py", synth_selected)
        self.assertNotIn("measurement/evals/secret.json", synth_selected)
        self.assertNotIn("core/skills/setup/evals/cases.json", synth_selected)
        self.assertNotIn("tests/__pycache__/cached.cpython-312.pyc", synth_selected)


if __name__ == "__main__":
    unittest.main()
