import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core/scripts"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _platform import skip_without_symlinks  # noqa: E402

sys.path.insert(0, str(SCRIPTS))
import _common  # noqa: E402
import index as index_mod  # noqa: E402
import install as install_mod  # noqa: E402
import lint as lint_mod  # noqa: E402
import migrate as migrate_mod  # noqa: E402
import pick as pick_mod  # noqa: E402
import refresh as refresh_mod  # noqa: E402
import sources as sources_mod  # noqa: E402


def run_script(script, *args, cwd=None, env=None):
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / script), *map(str, args)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def run_with_blocked_imports(blocked, script, *args, cwd=None):
    code = (
        "import runpy, sys\n"
        f"BLOCKED = {set(blocked)!r}\n"
        "class Blocker:\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        if fullname.split('.')[0] in BLOCKED:\n"
        "            raise ModuleNotFoundError(f'blocked: {fullname}')\n"
        "        return None\n"
        "sys.meta_path.insert(0, Blocker())\n"
        f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
        f"sys.argv = [{str(SCRIPTS / script)!r}, *{list(map(str, args))!r}]\n"
        f"runpy.run_path({str(SCRIPTS / script)!r}, run_name='__main__')\n"
    )
    return subprocess.run(
        [sys.executable, "-B", "-c", code],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def git(repo, *args):
    return subprocess.run(
        [
            "git", "-C", str(repo),
            "-c", "user.name=Test",
            "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false",
            *args,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    ).stdout.strip()


def init_repo(path, files):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "--quiet", str(path)], check=True)
    for rel, content in files.items():
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    git(path, "add", "-A")
    git(path, "commit", "--quiet", "-m", "initial")
    return git(path, "rev-parse", "HEAD")


def write_vault_config(path, project_root, repos):
    lines = [
        "schema_version = 1",
        "",
        "[workspace]",
        f"project_root = {json.dumps(project_root)}",
        "",
        "[preferences]",
        'reading_language = "en"',
        'reply_language = "en"',
        'time_zone = "UTC"',
        "",
    ]
    for repo_id, rel_path in repos.items():
        lines.extend([f"[repos.{repo_id}]", f"path = {json.dumps(rel_path)}", ""])
    path.write_text("\n".join(lines), encoding="utf-8")


class CommonModuleTests(unittest.TestCase):
    def test_common_imports_cleanly_without_third_party_packages(self):
        code = (
            "import sys\n"
            "class Blocker:\n"
            "    def find_spec(self, fullname, path=None, target=None):\n"
            "        if fullname.split('.')[0] in {'yaml', 'markdown_it'}:\n"
            "            raise ModuleNotFoundError(fullname)\n"
            "        return None\n"
        ) + f"sys.meta_path.insert(0, Blocker())\nsys.path.insert(0, {str(SCRIPTS)!r})\nimport _common\nprint(_common.PRODUCT)\n"
        result = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_all_scripts_support_package_import_without_sys_path_bootstrap(self):
        from concurrent.futures import ThreadPoolExecutor

        with tempfile.TemporaryDirectory() as temp_home:
            env = {
                k: v
                for k, v in os.environ.items()
                if k != "PYTHONPATH" and not k.startswith("UZIME_BRAIN_")
            }
            env["HOME"] = temp_home
            env["USERPROFILE"] = temp_home
            modules = sorted(p.stem for p in SCRIPTS.glob("*.py") if p.stem != "__init__")
            self.assertGreaterEqual(len(modules), 18)

            def _import_one(mod_name):
                res = subprocess.run(
                    [sys.executable, "-B", "-c", f"import core.scripts.{mod_name}"],
                    cwd=ROOT,
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                return mod_name, res

            with ThreadPoolExecutor(max_workers=6) as pool:
                outcomes = list(pool.map(_import_one, modules))
            failures = [f"{name}: {res.stderr.strip()}" for name, res in outcomes if res.returncode != 0]
            self.assertEqual(failures, [], "\n".join(failures))

    def test_backward_compat_reexports_and_unified_refusal(self):
        self.assertIs(install_mod.Refusal, _common.Refusal)
        self.assertIs(refresh_mod.Refusal, _common.Refusal)
        self.assertIs(install_mod.atomic_write, _common.atomic_write)
        self.assertIs(install_mod.is_link, _common.is_link)
        self.assertIs(lint_mod.check_repository, _common.check_repository)
        self.assertIs(lint_mod.read_frontmatter, _common.read_frontmatter)
        self.assertIs(lint_mod.safe_relative_path, _common.safe_relative_path)
        self.assertIsNotNone(lint_mod.UniqueSafeLoader)
        self.assertIs(sources_mod.is_iso_date, _common.is_iso_date)
        self.assertIs(migrate_mod.is_iso_date, _common.is_iso_date)
        self.assertIs(refresh_mod.is_iso_date, _common.is_iso_date)
        import datetime as _dt
        import importlib
        import inspect
        import mcp as mcp_mod

        self.assertIs(mcp_mod.is_iso_date, _common.is_iso_date)
        self.assertTrue(_common.is_iso_date("2026-11-05"))
        self.assertTrue(_common.is_iso_date(_dt.date(2026, 11, 5)))
        self.assertFalse(_common.is_iso_date(_dt.datetime(2026, 11, 5, 12, 0)))
        self.assertFalse(_common.is_iso_date("2026-02-30"))
        self.assertFalse(_common.is_iso_date("2026-11-5"))

        for script_path in sorted(SCRIPTS.glob("*.py")):
            if script_path.stem.startswith("_"):
                continue
            mod = importlib.import_module(script_path.stem)
            sig = inspect.signature(mod.main)
            params = list(sig.parameters.values())
            self.assertGreaterEqual(len(params), 1, f"{script_path.name}.main must accept argv=None")
            self.assertIsNone(params[0].default, f"{script_path.name}.main first parameter must default to None")

        import config as config_mod

        with tempfile.TemporaryDirectory() as tmp:
            vdir = Path(tmp) / "v2-cp1252"
            vdir.mkdir()
            (vdir / "brain.toml").write_text(
                'schema_version = 2\n[vault]\nname = "Şahin Hafıza"\n'
                '[preferences]\nreading_language = "tr"\nreply_language = "tr"\ntime_zone = "Europe/Istanbul"\n',
                encoding="utf-8",
            )
            (vdir / "Me.local.md").write_text("- Reading language: Türkçe (Özel)\n", encoding="utf-8")
            out_raw, err_raw = io.BytesIO(), io.BytesIO()
            out_cp = io.TextIOWrapper(out_raw, encoding="cp1252", errors="strict")
            err_cp = io.TextIOWrapper(err_raw, encoding="cp1252", errors="strict")
            with patch.object(sys, "stdout", out_cp), patch.object(sys, "stderr", err_cp):
                rc = config_mod.main([str(vdir)])
                out_cp.flush()
                err_cp.flush()
            self.assertEqual(rc, 0)
            out_txt = out_raw.getvalue().decode("utf-8")
            err_txt = err_raw.getvalue().decode("utf-8")
            self.assertIn("Şahin Hafıza", out_txt)
            self.assertNotIn("\\u015f", out_txt.lower())
            self.assertIn("Türkçe (Özel)", err_txt)

    def test_make_item_id_enforces_64_char_limit(self):
        self.assertEqual(_common.make_item_id("working-principles", "claude"), "working-principles-claude")
        with self.assertRaises(ValueError):
            _common.make_item_id("a" * 55, "b" * 12)
        with self.assertRaises(ValueError):
            _common.make_item_id("Bad_Id", "claude")

    def test_split_frontmatter_raw_and_refresh_ignore_indented_dashes_in_block_scalar(self):
        text = "---\ntitle: Demo\ndesc: |\n  line1\n  ---\n  line2\nsource_commit: " + "a" * 40 + "\nverified_on: 2026-11-01\n---\nBody.\n"
        raw_yaml, body, end = _common.split_frontmatter_raw(text, strict=True)
        self.assertEqual(body, "Body.\n")
        self.assertEqual(end, 9)
        data = _common.parse_frontmatter(raw_yaml)
        self.assertEqual(data["desc"], "line1\n---\nline2\n")
        updated = refresh_mod.rewritten(text, "b" * 40, "2026-11-02")
        self.assertIn("  ---\n  line2\n", updated)
        self.assertIn("source_commit: " + "b" * 40, updated)
        self.assertTrue(updated.endswith("---\nBody.\n"))

    def test_check_repository_ignores_polluted_git_env_vars(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            repo_a = base / "repo-a"
            repo_b = base / "repo-b"
            init_repo(repo_a, {"a.txt": "a\n"})
            init_repo(repo_b, {"b.txt": "b\n"})
            polluted = {
                "GIT_DIR": str(repo_b / ".git"),
                "GIT_WORK_TREE": str(repo_b),
                "GIT_INDEX_FILE": str(repo_b / ".git/index"),
                "GIT_COMMON_DIR": str(repo_b / ".git"),
            }
            with patch.dict(os.environ, polluted):
                lint_mod.check_repository(repo_a)

    def test_configure_utf8_stdio_turkish_fold_and_slugify(self):
        raw_buf = io.BytesIO()
        wrapper = io.TextIOWrapper(raw_buf, encoding="ascii", errors="strict")
        string_stream = io.StringIO()
        with patch.object(sys, "stdout", wrapper), patch.object(sys, "stderr", string_stream):
            _common.configure_utf8_stdio()
            self.assertEqual(wrapper.encoding.lower(), "utf-8")
            self.assertEqual(wrapper.errors, "replace")

        self.assertEqual(_common.turkish_fold(""), "")
        self.assertEqual(_common.turkish_fold("İSTANBUL İstanbul Iğdır"), "istanbul istanbul igdir")
        self.assertEqual(_common.turkish_fold("Şahin Ödeme Ücret Çözüm kâr"), "sahin odeme ucret cozum kar")

        self.assertEqual(_common.slugify("Şahin Ödeme API!"), "sahin-odeme-api")
        self.assertEqual(_common.slugify("a" * 63 + "-bbb", max_len=64), "a" * 63)
        self.assertEqual(_common.slugify("!!!"), "project")
        self.assertEqual(_common.slugify("!!!", fallback=""), "")
        with self.assertRaises(ValueError):
            _common.slugify(None)

    def test_toml_strings_and_format_install_spec_v1_v2(self):
        import tomllib

        basic = _common.toml_basic_string("Brain \U0001f600\x7f C:\\path")
        self.assertNotIn("\\ud83d", basic.lower())
        self.assertEqual(tomllib.loads(f"v = {basic}\n")["v"], "Brain \U0001f600\x7f C:\\path")
        with self.assertRaises(ValueError):
            _common.toml_basic_string("\ud800")

        for good in (r"C:\Users\ada\vault", r"C:\Users\O'Brien\vault", r"C:\a''b", r"'lead", r"trail'", r"two''"):
            lit = _common.toml_literal_string(good)
            self.assertEqual(tomllib.loads(f"v = {lit}\n")["v"], good)
        for bad in ("has\x7fdel", "line\nbreak", "tab\there", "nul\x00byte", "\ud800", "C:\\a'''b"):
            with self.assertRaises(ValueError):
                _common.toml_literal_string(bad)

        spec_v1 = _common.format_install_spec(
            [{"id": "attr-claude", "kind": "json", "target": Path("/tmp/s.json"), "set": {"a.b": "ok", "n": 2, "on": True}}]
        )
        parsed_v1 = tomllib.loads(spec_v1)
        self.assertEqual(parsed_v1["schema_version"], 1)
        self.assertEqual(parsed_v1["item"][0]["set"], {"a.b": "ok", "n": 2, "on": True})

        spec_v2 = _common.format_install_spec(
            [
                {
                    "id": "mcp-cursor",
                    "kind": "json",
                    "target": Path("/tmp/\U0001f600.json"),
                    "create_folder": True,
                    "set": {
                        "mcpServers.uzime-brain.command": "python",
                        "mcpServers.uzime-brain.args": ["-B", "mcp.py", "del\x7f"],
                        "mcpServers.uzime-brain.enabled": True,
                    },
                },
                {
                    "id": "rules-codex",
                    "kind": "block",
                    "target": Path("/tmp/AGENTS.md"),
                    "source": Path("/tmp/rule.md"),
                    "marker_style": "hash",
                },
            ],
            schema_version=2,
        )
        parsed_v2 = tomllib.loads(spec_v2)
        self.assertEqual(parsed_v2["schema_version"], 2)
        self.assertEqual(parsed_v2["item"][0]["set"]["mcpServers.uzime-brain.args"], ["-B", "mcp.py", "del\x7f"])
        self.assertEqual(parsed_v2["item"][1]["marker_style"], "hash")

    def test_first_link_ancestor_and_resolve_within_root(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            root = base / "vault"
            (root / "projects/demo").mkdir(parents=True)
            note = root / "projects/demo/note.md"
            note.write_text("# Note\n", encoding="utf-8")
            outside = base / "outside"
            outside.mkdir()
            (outside / "secret.md").write_text("secret\n", encoding="utf-8")

            self.assertIsNone(_common.first_link_ancestor(root / "state/backups/run-1/file.bak", root))
            with self.assertRaises(ValueError):
                _common.first_link_ancestor(outside / "secret.md", root)

            self.assertEqual(_common.resolve_within_root(root, "projects/demo/note.md"), note)
            self.assertEqual(_common.resolve_within_root(root, r"projects\demo\note.md"), note)
            self.assertEqual(_common.resolve_within_root(root, "projects/demo/future.md"), root / "projects/demo/future.md")

            for bad in (
                "",
                "   ",
                ".",
                "..",
                "../outside/secret.md",
                "projects/../../outside/secret.md",
                "/etc/passwd",
                r"\Windows\win.ini",
                r"\\server\share\file.md",
                "//server/share/file.md",
                "C:/Windows/win.ini",
                "C:relative.md",
                "note\x00.md",
                ".git/config",
                "projects/.GIT/HEAD",
            ):
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError):
                        _common.resolve_within_root(root, bad)

            fake_link_dir = root / "state/backups"
            real_is_link = _common.is_link
            with patch.object(_common, "is_link", side_effect=lambda p: Path(p) == fake_link_dir or real_is_link(p)):
                # Detects link ancestor even when deeper components do not exist yet
                deep_target = root / "state/backups/20261209/item.bak"
                self.assertEqual(_common.first_link_ancestor(deep_target, root), fake_link_dir)
                self.assertTrue(_common.has_symlink_ancestor(deep_target, root))
                with self.assertRaisesRegex(ValueError, "symlink"):
                    _common.resolve_within_root(root, "state/backups/20261209/item.bak")

            if os.name == "nt":
                import _winapi

                junc = root / "junc_sub"
                _winapi.CreateJunction(str(outside), str(junc))
                try:
                    self.assertEqual(_common.first_link_ancestor(junc / "nonexistent/deep.md", root), junc)
                    with self.assertRaisesRegex(ValueError, "symlink"):
                        _common.resolve_within_root(root, "junc_sub/secret.md")
                finally:
                    os.rmdir(junc)

    def test_parse_frontmatter_checked_pyyaml_and_stdlib_parity(self):
        complex_note = (
            "---\n"
            'title: "Fix #42" # inline double-quoted comment\n'
            "folder: 'C:\\Users\\ada\\repo' # single-quoted Windows path\n"
            "owner: 'O''Brien #1' # escaped single quote\n"
            r'win_escaped: "C:\\new\\test"' + "\n"
            r'nul_escaped: "yaml\0\\n"' + "\n"
            "enabled: true\n"
            "archived: false\n"
            "empty_goal: null\n"
            "tilde_null: ~\n"
            "count: 42\n"
            "source_commit: 0000123456\n"
            "commit: 12345e6\n"
            'tags: [auth, "b, #c", \'d\']\n'
            "aliases:\n"
            "  - 'Token: Handshake'\n"
            "  - Plain Alias\n"
            "sources:\n"
            "  - repo: alpha\n"
            "    paths:\n"
            "      - src/a.py\n"
            "      - src/b.py\n"
            "    commit: 0123456789\n"
            "  -\n"
            "    repo: beta\n"
            "    paths:\n"
            "      - web/c.ts\n"
            "    commit: 9876543210\n"
            "---\n"
            "Body text.\n"
        )
        dup_top = "---\ntitle: One\ntype: compiled\ntype: written\n---\nBody.\n"
        dup_inline_source = "---\nsources:\n  - repo: alpha\n    paths: [a.py]\n    repo: beta\n---\nBody.\n"
        dup_bare_source = "---\nsources:\n  -\n    repo: alpha\n    repo: beta\n---\nBody.\n"
        unclosed = "---\ntitle: Broken\nBody without closing fence.\n"

        for disable_yaml in (False, True):
            with self.subTest(disable_yaml=disable_yaml):
                ctx = patch.dict(sys.modules, {"yaml": None}) if disable_yaml else redirect_stderr(io.StringIO())
                with ctx:
                    self.assertEqual(_common.parse_frontmatter_checked("# No frontmatter\n"), ({}, None))
                    meta_unclosed, err_unclosed = _common.parse_frontmatter_checked(unclosed)
                    self.assertIsNone(meta_unclosed)
                    self.assertEqual(err_unclosed, "unclosed YAML frontmatter")

                    meta, err = _common.parse_frontmatter_checked(complex_note)
                    self.assertIsNone(err)
                    self.assertEqual(meta["title"], "Fix #42")
                    self.assertEqual(meta["folder"], r"C:\Users\ada\repo")
                    self.assertEqual(meta["owner"], "O'Brien #1")
                    self.assertEqual(meta["win_escaped"], r"C:\new\test")
                    self.assertEqual(meta["nul_escaped"], "yaml\x00\\n")
                    self.assertIs(meta["enabled"], True)
                    self.assertIs(meta["archived"], False)
                    self.assertIsNone(meta["empty_goal"])
                    self.assertIsNone(meta["tilde_null"])
                    self.assertEqual(meta["count"], 42)
                    self.assertEqual(meta["source_commit"], "0000123456")
                    self.assertIsInstance(meta["source_commit"], str)
                    self.assertEqual(meta["commit"], "12345e6")
                    self.assertIsInstance(meta["commit"], str)
                    self.assertEqual(meta["tags"], ["auth", "b, #c", "d"])
                    self.assertEqual(meta["aliases"], ["Token: Handshake", "Plain Alias"])
                    self.assertEqual(
                        meta["sources"],
                        [
                            {"repo": "alpha", "paths": ["src/a.py", "src/b.py"], "commit": "0123456789"},
                            {"repo": "beta", "paths": ["web/c.ts"], "commit": "9876543210"},
                        ],
                    )

                    raw_meta, raw_err = _common.parse_frontmatter_checked("title: Raw\nsource_commit: 007\n", is_raw_yaml=True)
                    self.assertIsNone(raw_err)
                    self.assertEqual(raw_meta, {"title": "Raw", "source_commit": "007"})

                    for bad_dup in (dup_top, dup_inline_source, dup_bare_source):
                        d_meta, d_err = _common.parse_frontmatter_checked(bad_dup)
                        self.assertIsNone(d_meta)
                        self.assertEqual(d_err, "frontmatter keys must be unique strings")

    def test_canonical_version_constant_and_stdlib_yaml_surrogate_and_scalar_parity(self):
        self.assertEqual(getattr(_common, "__version__", None), "0.2.0")

        surrogate_note = "---\ntitle: \"Poison \\uD800\"\n---\nBody.\n"
        empty_maps_note = "---\nextra: {}\nspaced: {  }\nurl: https://example.com\ntask: repo-file:TODO.md\n---\nBody.\n"
        unquoted_colon_notes = (
            "---\ntitle: Project: Overview\n---\nBody.\n",
            "---\ntitle: Trailing:\n---\nBody.\n",
        )
        for disable_yaml in (False, True):
            with self.subTest(disable_yaml=disable_yaml):
                ctx = patch.dict(sys.modules, {"yaml": None}) if disable_yaml else redirect_stderr(io.StringIO())
                with ctx:
                    s_meta, s_err = _common.parse_frontmatter_checked(surrogate_note)
                    self.assertIsNone(s_meta)
                    self.assertIsNotNone(s_err)

                    m_meta, m_err = _common.parse_frontmatter_checked(empty_maps_note)
                    self.assertIsNone(m_err)
                    self.assertEqual(m_meta["extra"], {})
                    self.assertEqual(m_meta["spaced"], {})
                    self.assertEqual(m_meta["url"], "https://example.com")
                    self.assertEqual(m_meta["task"], "repo-file:TODO.md")

                    for bad_colon in unquoted_colon_notes:
                        c_meta, c_err = _common.parse_frontmatter_checked(bad_colon)
                        self.assertIsNone(c_meta, bad_colon)
                        self.assertIsNotNone(c_err, bad_colon)


class PickRefactorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.projects = self.base / "projects"
        self.projects.mkdir()
        self.repo_a = self.projects / "alpha"
        init_repo(self.repo_a, {"README.md": "# Alpha\n", "docs/process.md": "# Process\n"})
        self.repo_b = self.projects / "beta"
        init_repo(self.repo_b, {"README.md": "# Beta\n"})
        self.repo_nested = self.projects / "org/gamma"
        init_repo(self.repo_nested, {"README.md": "# Gamma\n"})
        self.config = self.base / "vault.toml"
        write_vault_config(self.config, "projects", {"alpha": "alpha"})

    def test_pick_is_stdlib_only_without_yaml_or_markdown_it(self):
        result = run_with_blocked_imports({"yaml", "markdown_it"}, "pick.py", "list", self.config)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        by_folder = {item["folder"]: item for item in data["candidates"]}
        self.assertIn("docs/process.md", by_folder["alpha"]["found"])
        self.assertNotIn("docs/process.md", by_folder["beta"]["found"])

    def test_pick_uses_bfs_order_when_limit_truncates(self):
        # Under depth=2 with LIMIT=2, BFS must return depth-1 repos (alpha, beta) before depth-2 (org/gamma)
        with patch.object(pick_mod, "LIMIT", 2):
            found = pick_mod.find_repositories(self.projects, 2)
        self.assertEqual([path.name for path in found], ["alpha", "beta"])

    def test_pick_resolve_by_id_and_cwd(self):
        by_id = run_script("pick.py", "resolve", self.config, "--id", "alpha")
        self.assertEqual(by_id.returncode, 0, by_id.stderr)
        payload = json.loads(by_id.stdout)
        self.assertEqual(payload["id"], "alpha")
        self.assertEqual(Path(payload["path"]), self.repo_a)
        self.assertTrue(payload["exists"])
        self.assertTrue(payload["has_process"])

        subdir = self.repo_a / "docs"
        by_cwd = run_script("pick.py", "resolve", self.config, "--cwd", subdir)
        self.assertEqual(by_cwd.returncode, 0, by_cwd.stderr)
        cwd_payload = json.loads(by_cwd.stdout)
        self.assertEqual(cwd_payload["id"], "alpha")
        self.assertEqual(cwd_payload["relative"], "docs")
        self.assertTrue(cwd_payload["has_process"])

        missing = run_script("pick.py", "resolve", self.config, "--id", "nope")
        self.assertEqual(missing.returncode, 2)
        outside = run_script("pick.py", "resolve", self.config, "--cwd", self.base)
        self.assertEqual(outside.returncode, 2)

    def test_pick_map_handles_subprocess_timeout_cleanly(self):
        stderr = io.StringIO()
        with patch.object(pick_mod, "check_repository", side_effect=subprocess.TimeoutExpired(["git"], 10)):
            with patch.object(sys, "argv", ["pick.py", "map", str(self.config), "--id", "beta", "--path", str(self.repo_b)]):
                with redirect_stderr(stderr):
                    code = pick_mod.main()
        self.assertEqual(code, 2)
        self.assertIn("timed out", stderr.getvalue())


class SourcesCacheAndSelectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo_a = self.base / "repos/alpha"
        self.repo_b = self.base / "repos/beta"
        self.head_a = init_repo(self.repo_a, {"a1.py": "1\n", "a2.py": "2\n"})
        self.head_b = init_repo(self.repo_b, {"b1.py": "1\n"})
        self.vault = self.base / "vault"
        self.projects = self.vault / "projects"
        (self.projects / "alpha/compiled").mkdir(parents=True)
        (self.projects / "beta/compiled").mkdir(parents=True)
        self.config_path = self.vault / "vault.toml"
        write_vault_config(self.config_path, "../repos", {"alpha": "alpha", "beta": "beta"})
        self.note_a1 = self._write_note(self.projects / "alpha/compiled/A1.md", "alpha", "a1.py", self.head_a)
        self.note_a2 = self._write_note(self.projects / "alpha/compiled/A2.md", "alpha", "a2.py", self.head_a)
        self.note_b1 = self._write_note(self.projects / "beta/compiled/B1.md", "beta", "b1.py", self.head_b)

    def _write_note(self, path, repo_id, src, commit):
        path.write_text(
            f"---\ntitle: {path.stem}\ntype: compiled\nrepo: {repo_id}\nsource_paths: [{src}]\n"
            f"source_commit: {commit}\nverified_on: 2026-11-01\n---\nBody.\n",
            encoding="utf-8",
        )
        return path

    def test_sources_runs_without_markdown_it(self):
        result = run_with_blocked_imports({"markdown_it"}, "sources.py", self.config_path, self.note_a1)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["results"][0]["state"], "no_tracked_source_change_detected")

    def test_repo_cache_reuses_repository_checks_and_head(self):
        config = sources_mod.load_config(self.config_path)
        calls = []
        real_check_repo = sources_mod.check_repository
        real_git = sources_mod.git

        def counting_check_repo(repo):
            calls.append(("check_repo", repo))
            return real_check_repo(repo)

        def counting_git(repo, *args):
            calls.append(("git", args[0]))
            return real_git(repo, *args)

        repo_cache = {}
        results = []
        with patch.object(sources_mod, "check_repository", counting_check_repo), patch.object(sources_mod, "git", counting_git):
            for note in (self.note_a1, self.note_a2):
                res, _ = sources_mod.check_note(config, note, repo_cache=repo_cache)
                results.append(res)
            sources_mod.finalize_repo_cache(repo_cache, results)
        self.assertEqual([r["state"] for r in results], ["no_tracked_source_change_detected", "no_tracked_source_change_detected"])
        self.assertEqual(sum(1 for kind, _ in calls if kind == "check_repo"), 1)
        # Only 1 start rev-parse HEAD + 1 baseline rev-parse + 1 finalize rev-parse HEAD = 3 total rev-parse calls across 2 notes
        self.assertEqual(sum(1 for kind, cmd in calls if kind == "git" and cmd == "rev-parse"), 3)

    def test_mid_batch_head_drift_downgrades_repo_results_to_cannot_verify(self):
        config = sources_mod.load_config(self.config_path)
        repo_cache = {}
        res_a1, _ = sources_mod.check_note(config, self.note_a1, repo_cache=repo_cache)
        res_b1, _ = sources_mod.check_note(config, self.note_b1, repo_cache=repo_cache)
        self.assertEqual(res_a1["state"], "no_tracked_source_change_detected")
        self.assertEqual(res_b1["state"], "no_tracked_source_change_detected")
        # Commit in alpha mid-batch; beta stays stable
        (self.repo_a / "a1.py").write_text("changed\n", encoding="utf-8")
        git(self.repo_a, "commit", "--quiet", "-am", "mid-batch commit")
        res_a2, _ = sources_mod.check_note(config, self.note_a2, repo_cache=repo_cache)
        results = [res_a1, res_a2, res_b1]
        sources_mod.finalize_repo_cache(repo_cache, results)
        for alpha_res in (res_a1, res_a2):
            self.assertEqual(alpha_res["state"], "cannot_verify")
            self.assertIn("HEAD changed during the check", alpha_res["reasons"][0])
            self.assertEqual(alpha_res["affected_paths"], [])
            self.assertNotIn("head", alpha_res)
        self.assertEqual(res_b1["state"], "no_tracked_source_change_detected")

    def test_projects_and_repo_selectors(self):
        # Misfiled note inside alpha/ with frontmatter repo: beta must follow frontmatter, not folder name
        misfiled = self._write_note(self.projects / "alpha/compiled/Misfiled.md", "beta", "b1.py", self.head_b)
        # Broken note inside alpha/ without valid repo still surfaces under --repo alpha as cannot_verify
        broken = self.projects / "alpha/compiled/Broken.md"
        broken.write_text("---\ntitle: [unclosed\n---\nBroken.\n", encoding="utf-8")

        only_alpha = run_script("sources.py", self.config_path, "--projects", self.projects, "--repo", "alpha")
        self.assertEqual(only_alpha.returncode, 1, only_alpha.stderr)
        alpha_results = json.loads(only_alpha.stdout)["results"]
        alpha_notes = {Path(item["note"]).name for item in alpha_results}
        self.assertEqual(alpha_notes, {"A1.md", "A2.md", "Broken.md"})
        self.assertNotIn("Misfiled.md", alpha_notes)

        only_beta = run_script("sources.py", self.config_path, "--projects", self.projects, "--repo", "beta")
        self.assertEqual(only_beta.returncode, 0, only_beta.stderr)
        beta_notes = {Path(item["note"]).name for item in json.loads(only_beta.stdout)["results"]}
        self.assertEqual(beta_notes, {"B1.md", "Misfiled.md"})

        misfiled.unlink()
        broken.unlink()
        all_notes = run_script("sources.py", self.config_path, "--projects", self.projects)
        self.assertEqual(all_notes.returncode, 0, all_notes.stderr)
        self.assertEqual(len(json.loads(all_notes.stdout)["results"]), 3)

        bad_repo = run_script("sources.py", self.config_path, "--projects", self.projects, "--repo", "unknown")
        self.assertEqual(bad_repo.returncode, 2)
        no_target = run_script("sources.py", self.config_path)
        self.assertEqual(no_target.returncode, 2)

    def test_check_note_preserves_all_digit_40_char_source_commit_as_string(self):
        digit_sha = "0123456789" * 4
        note = self._write_note(self.projects / "alpha/compiled/DigitSha.md", "alpha", "a1.py", digit_sha)
        config = sources_mod.load_config(self.config_path)
        result, _ = sources_mod.check_note(config, note)
        self.assertEqual(result["source_commit"], digit_sha)
        # Reaches git baseline lookup instead of failing YAML int type validation
        self.assertEqual(result["reasons"], ["baseline commit is unavailable in the mapped repository"])

    def test_select_notes_scans_sibling_wisdom_deduplicates_dotdot_and_resolves_8dot3(self):
        wisdom_dir = self.vault / "wisdom/patterns"
        wisdom_dir.mkdir(parents=True)
        backed_w = wisdom_dir / "BackedRule.md"
        backed_w.write_text(
            f"---\ntitle: BackedRule\ntype: wisdom\nrepo: alpha\nsource_paths: [a1.py]\n"
            f"source_commit: {self.head_a}\nverified_on: 2026-11-01\n---\nBody.\n",
            encoding="utf-8",
        )
        plain_w = wisdom_dir / "PlainRule.md"
        plain_w.write_text("---\ntitle: PlainRule\ntype: wisdom\n---\nBody.\n", encoding="utf-8")

        all_res = run_script("sources.py", self.config_path, "--projects", self.projects)
        self.assertEqual(all_res.returncode, 0, all_res.stderr)
        payload = json.loads(all_res.stdout)
        self.assertEqual({Path(r["note"]).name for r in payload["results"]}, {"A1.md", "A2.md", "B1.md", "BackedRule.md"})
        self.assertEqual({Path(s["note"]).name for s in payload["skipped"]}, {"PlainRule.md"})

        # Passing compiled/../compiled/A1.md alongside --projects must deduplicate to a single A1.md entry
        dotdot_a1 = self.projects / "alpha/compiled/../compiled/A1.md"
        cfg = sources_mod.load_config(self.config_path)
        deduped = sources_mod._select_notes(cfg, [dotdot_a1], self.projects, "alpha")
        self.assertEqual([p.name for p in deduped].count("A1.md"), 1)
        self.assertEqual({p.name for p in deduped}, {"A1.md", "A2.md", "BackedRule.md"})

        if os.name == "nt":
            import ctypes

            long_vault = self.base / "VeryLongVaultDirectoryForShortPathTest"
            long_projects = long_vault / "projects"
            long_compiled = long_projects / "alpha/compiled"
            long_compiled.mkdir(parents=True)
            long_note = self._write_note(long_compiled / "ShortCheck.md", "alpha", "a1.py", self.head_a)
            buf = ctypes.create_unicode_buffer(512)
            rc = ctypes.windll.kernel32.GetShortPathNameW(str(long_compiled), buf, 512)
            if rc and Path(buf.value) != long_compiled:
                short_compiled = Path(buf.value)
                self.assertEqual(
                    sources_mod.note_repo_ids(
                        None,
                        note_path=short_compiled / "Broken.md",
                        projects_root=long_projects.resolve(),
                    ),
                    {"alpha"},
                )
                short_selected = sources_mod._select_notes(
                    cfg, [short_compiled / "ShortCheck.md"], long_projects, "alpha"
                )
                self.assertEqual(len(short_selected), 1)
                self.assertEqual(short_selected[0], long_note.resolve())


class MigrateRefactorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo = self.base / "repos/demo"
        self.full = init_repo(self.repo, {"app.py": "print(1)\n"})
        self.vault = self.base / "vault"
        self.projects = self.vault / "projects"
        self.projects.mkdir(parents=True)
        self.config = self.vault / "vault.toml"
        write_vault_config(self.config, "../repos", {"demo": "demo"})

    def test_split_note_preserves_all_digit_octal_and_scientific_short_shas(self):
        note = self.base / "sample.md"
        for short_sha in ("2992068", "0123456", "0000123", "1234e56", "12345e6"):
            with self.subTest(short_sha=short_sha):
                note.write_text(
                    f"---\ntitle: Sample\nkaynak_yollar: [app.py]\nkaynak_commit: {short_sha}\ndogrulandi: 2026-11-01\n---\nBody.\n",
                    encoding="utf-8",
                )
                data, body = migrate_mod.split_note(note)
                self.assertEqual(data["kaynak_commit"], short_sha)
                self.assertIsInstance(data["kaynak_commit"], str)
                self.assertEqual(body, "Body.\n")

    def test_full_commit_coerces_int_and_caches_and_ignores_git_dir_env(self):
        other = self.base / "repos/other"
        init_repo(other, {"other.txt": "x\n"})
        polluted = {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}
        cache = {}
        with patch.dict(os.environ, polluted):
            resolved = migrate_mod.full_commit(self.repo, self.full[:7], cache=cache)
        self.assertEqual(resolved, self.full)
        self.assertEqual(cache[self.full[:7]], self.full)
        # Defense-in-depth: integer value still coerced to string before validation
        with patch.object(migrate_mod, "run_git") as mock_git:
            mock_git.return_value = subprocess.CompletedProcess(["git"], 0, stdout=self.full + "\n", stderr="")
            self.assertEqual(migrate_mod.full_commit(self.repo, 2992068), self.full)
            self.assertEqual(mock_git.call_args.args[4], "2992068^{commit}")

    def test_rewrite_links_preserves_fenced_and_inline_code_blocks(self):
        body = (
            "Real [[Demo]] and [[Outside Note]] and [`Demo`](Demo.md).\n\n"
            "Inline code: `[[InlineOutside]]` and `[bad](missing.md)` and ``[[DoubleTick]]``.\n\n"
            "```python\n"
            "x = [[FencedOutside]]\n"
            "y = [code](other.md)\n"
            "```\n\n"
            "~~~markdown\n"
            "[[TildeOutside]] and [tilde](nope.md)\n"
            "~~~\n"
        )
        outside = []
        rewritten = migrate_mod.rewrite_links(body, {"Demo": "demo"}, {"Demo"}, outside)
        self.assertIn("Real [[demo|Demo]] and Outside Note and [[demo|`Demo`]].", rewritten)
        self.assertIn("`[[InlineOutside]]`", rewritten)
        self.assertIn("`[bad](missing.md)`", rewritten)
        self.assertIn("``[[DoubleTick]]``", rewritten)
        self.assertIn("x = [[FencedOutside]]", rewritten)
        self.assertIn("y = [code](other.md)", rewritten)
        self.assertIn("[[TildeOutside]] and [tilde](nope.md)", rewritten)
        self.assertEqual(outside, ["[[Outside Note]]"])


class RefreshRefactorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo = self.base / "repos/demo"
        self.baseline = init_repo(self.repo, {"app.py": "print(1)\n"})
        (self.repo / "app.py").write_text("print(2)\n", encoding="utf-8")
        self.head = git(self.repo, "commit", "--quiet", "-am", "update")
        self.vault = self.base / "vault"
        self.projects = self.vault / "projects/demo/compiled"
        self.projects.mkdir(parents=True)
        self.config = self.vault / "vault.toml"
        write_vault_config(self.config, "../repos", {"demo": "demo"})

    def _note(self, commit_line):
        path = self.projects / "Demo - Overview.md"
        path.write_text(
            f"---\ntitle: Demo\ntype: compiled\nrepo: demo\nsource_paths: [app.py]\n"
            f"source_commit: {commit_line}\nverified_on: 2026-11-01\n---\nBody.\n",
            encoding="utf-8",
        )
        return path

    def test_dry_run_validates_rewritten_frontmatter_format(self):
        # Inline YAML comment is valid YAML for sources.py, but not a plain 'key: value' line for refresh.py
        note = self._note(f"{self.baseline} # inline comment")
        result = run_script("refresh.py", self.config, note, "--inspected", "app.py")
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stderr)
        self.assertEqual(payload["status"], "refused")
        self.assertIn("source_commit", payload["reason"])

    def test_invalid_calendar_date_returns_refusal_json_exit_1(self):
        note = self._note(self.baseline)
        result = run_script("refresh.py", self.config, note, "--inspected", "app.py", "--date", "2026-02-30")
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stderr)
        self.assertEqual(payload["status"], "refused")
        self.assertIn("date", payload["reason"])

    def test_atomic_write_symlink_refusal_is_caught_as_refresh_refusal(self):
        note = self._note(self.baseline)
        stderr = io.StringIO()
        with patch.object(refresh_mod, "atomic_write", side_effect=_common.Refusal("target is a symbolic link; refusing to replace it")):
            with patch.object(sys, "argv", ["refresh.py", str(self.config), str(note), "--inspected", "app.py", "--apply"]):
                with redirect_stderr(stderr):
                    code = refresh_mod.main()
        self.assertEqual(code, 1)
        payload = json.loads(stderr.getvalue())
        self.assertEqual(payload["status"], "refused")
        self.assertIn("symbolic link", payload["reason"])


class ReviewIndexLintRefactorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo = self.base / "repos/demo"
        self.baseline = init_repo(self.repo, {"app.py": "print(1)\n"})
        self.vault = self.base / "vault"
        self.projects = self.vault / "projects"
        (self.projects / "demo/compiled").mkdir(parents=True)
        self.config = self.vault / "vault.toml"
        write_vault_config(self.config, "../repos", {"demo": "demo"})
        (self.projects / "demo/demo.md").write_text(
            "---\ntitle: Demo\ntype: project\nrepo: demo\nsource_paths: []\nsource_commit: null\nverified_on: null\n---\nCard.\n",
            encoding="utf-8",
        )
        (self.projects / "demo/compiled/Demo - App.md").write_text(
            f"---\ntitle: Demo - App\ntype: compiled\nrepo: demo\nsource_paths: [app.py]\n"
            f"source_commit: {self.baseline}\nverified_on: 2026-11-01\n---\nBody.\n",
            encoding="utf-8",
        )

    def test_review_handles_corrupt_yaml_in_existing_output_cleanly(self):
        output = self.vault / "Pending review.md"
        output.write_text("---\ntitle: [unclosed\n---\nBody.\n", encoding="utf-8")
        result = run_script("review.py", self.config, self.projects, output)
        self.assertEqual(result.returncode, 2)
        self.assertIn("not a previous pending-review report", result.stderr)

    def test_index_handles_corrupt_yaml_in_existing_output_cleanly(self):
        output = self.vault / "Projects.md"
        output.write_text("---\ntitle: [unclosed\n---\nBody.\n", encoding="utf-8")
        result = run_script("index.py", self.config, self.projects, output)
        self.assertEqual(result.returncode, 2)
        self.assertIn("not a previous project-index report", result.stderr)

    def test_review_json_queue_is_read_only_and_skips_dotfiles(self):
        (self.projects / ".obsidian").mkdir()
        (self.projects / ".obsidian/workspace.md").write_text("not frontmatter\n", encoding="utf-8")
        (self.repo / "app.py").write_text("print(2)\n", encoding="utf-8")
        result = run_script("review.py", self.config, self.projects, "--json-queue")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["checked"], 1)
        self.assertEqual(payload["review_needed"], 1)
        self.assertEqual(payload["cannot_verify"], 0)
        self.assertEqual(len(payload["pending"]), 1)
        self.assertEqual(payload["pending"][0]["affected_paths"], [{"path": "app.py", "changes": ["unstaged"]}])
        self.assertFalse((self.vault / "Pending review.md").exists())
        # Reject passing output alongside --json-queue
        conflict = run_script("review.py", self.config, self.projects, self.vault / "Pending review.md", "--json-queue")
        self.assertEqual(conflict.returncode, 2)
        # lint.py also skips dotfiles under projects/
        lint_res = run_script("lint.py", self.config, self.projects)
        self.assertEqual(lint_res.returncode, 0, lint_res.stdout + lint_res.stderr)

    def test_index_reports_cannot_verify_and_rejects_symlinked_card_mocked(self):
        output = self.vault / "Projects.md"
        card = self.projects / "demo/demo.md"
        real_is_link = _common.is_link
        fake_is_link = lambda path: True if Path(path).resolve() == card.resolve() else real_is_link(path)
        with patch.object(_common, "is_link", fake_is_link), patch.object(index_mod, "is_link", fake_is_link), patch.object(sources_mod, "is_link", fake_is_link):
            summary = index_mod.write_index(self.config, self.projects, output)
        self.assertEqual(summary["imported"], 0)
        self.assertEqual(summary["cannot_verify"], 1)
        text = output.read_text(encoding="utf-8")
        self.assertIn("symlinked card not inspected", text)
        self.assertNotIn("(projects/demo/demo.md)", text)

    def test_index_rejects_symlinked_project_folder_and_compiled_subfolder_mocked(self):
        output = self.vault / "Projects.md"
        folder = self.projects / "demo"
        compiled_dir = folder / "compiled"
        real_is_link = _common.is_link
        fake_folder_link = lambda path: True if Path(path) == folder else real_is_link(path)
        with patch.object(_common, "is_link", fake_folder_link), patch.object(index_mod, "is_link", fake_folder_link):
            summary = index_mod.write_index(self.config, self.projects, output)
        self.assertEqual(summary["imported"], 0)
        self.assertEqual(summary["cannot_verify"], 1)
        self.assertNotIn("(projects/demo/demo.md)", output.read_text(encoding="utf-8"))

        fake_compiled_link = lambda path: True if Path(path) == compiled_dir else real_is_link(path)
        with patch.object(_common, "is_link", fake_compiled_link), patch.object(index_mod, "is_link", fake_compiled_link):
            summary = index_mod.write_index(self.config, self.projects, output)
        self.assertEqual(summary["imported"], 1)
        self.assertEqual(summary["cannot_verify"], 1)
        self.assertIn("0 | 0 | never | 0 changed, 1 cannot verify", output.read_text(encoding="utf-8"))

    @skip_without_symlinks
    def test_index_rejects_real_symlinked_card(self):
        output = self.vault / "Projects.md"
        card = self.projects / "demo/demo.md"
        real_target = self.base / "outside-card.md"
        real_target.write_text(card.read_text(encoding="utf-8"), encoding="utf-8")
        card.unlink()
        card.symlink_to(real_target)
        result = run_script("index.py", self.config, self.projects, output)
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["imported"], 0)
        self.assertEqual(summary["cannot_verify"], 1)
        text = output.read_text(encoding="utf-8")
        self.assertIn("symlinked card not inspected", text)
        self.assertNotIn("(projects/demo/demo.md)", text)


if __name__ == "__main__":
    unittest.main()
