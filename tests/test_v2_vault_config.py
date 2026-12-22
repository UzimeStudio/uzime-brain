import json
import os
import posixpath
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core/scripts"
sys.path.insert(0, str(SCRIPTS))

import config as config_mod  # noqa: E402
import index as index_mod  # noqa: E402
import lint as lint_mod  # noqa: E402
import sources as sources_mod  # noqa: E402


def run_script(name, *args, cwd=None, env=None):
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / name), *map(str, args)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def init_repo(path, files=None):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "--quiet", str(path)], check=True)
    for rel, content in (files or {"README.md": "# Fixture\n"}).items():
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(
        [
            "git", "-C", str(path),
            "-c", "user.name=Fixture",
            "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false",
            "add", "-A",
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            "git", "-C", str(path),
            "-c", "user.name=Fixture",
            "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false",
            "commit", "--quiet", "-m", "initial",
        ],
        check=True,
        capture_output=True,
    )
    return subprocess.run(
        ["git", "-C", str(path), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


BRAIN_TOML = """schema_version = 2

[vault]
name = "Studio Vault"
id = "studio-main"

[preferences]
reading_language = "en"
reply_language = "en"
time_zone = "UTC"

[repos.alpha]
description = "Alpha API"
default_branch = "main"
remote = "https://example.invalid/studio/alpha.git"

[repos.beta]
description = "Beta Web"
default_branch = "main"
"""

V1_TOML = """schema_version = 1

[workspace]
project_root = "repos"

[preferences]
reading_language = "en"
reply_language = "en"
time_zone = "UTC"

[repos.demo]
path = "demo"
"""


class V2VaultConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tpl_temp = tempfile.TemporaryDirectory()
        tpl_base = Path(cls._tpl_temp.name).resolve()
        cls._tpl_alpha = tpl_base / "alpha"
        cls._tpl_beta = tpl_base / "beta"
        cls._tpl_head_alpha = init_repo(cls._tpl_alpha, {"api.py": "v1\n"})
        cls._tpl_head_beta = init_repo(cls._tpl_beta, {"web.py": "v1\n"})

    @classmethod
    def tearDownClass(cls):
        cls._tpl_temp.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.isolated_home = self.base / "isolated-home"
        self.isolated_home.mkdir()
        env_overrides = {"HOME": str(self.isolated_home), "USERPROFILE": str(self.isolated_home)}
        self._env_patch = mock.patch.dict(os.environ, env_overrides, clear=False)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)
        for var in ("UZIME_BRAIN_VAULT", "UZIME_BRAIN_CONFIG", "UZIME_BRAIN_MACHINES"):
            if var in os.environ:
                del os.environ[var]
        self.vault = self.base / "vault"
        self.vault.mkdir()
        self.brain = self.vault / "brain.toml"
        self.brain.write_text(BRAIN_TOML, encoding="utf-8")
        self.machines = self.base / "machines.toml"
        self.repos_root = self.base / "repos"
        self.repos_root.mkdir()
        self.alpha = self.repos_root / "alpha"
        self.beta = self.repos_root / "beta"
        shutil.copytree(self._tpl_alpha, self.alpha)
        shutil.copytree(self._tpl_beta, self.beta)
        self.head_alpha = self._tpl_head_alpha
        self.head_beta = self._tpl_head_beta

    def test_default_machines_path_constant(self):
        self.assertEqual(config_mod.DEFAULT_MACHINES_PATH, Path("~/.config/uzime-brain/machines.toml"))

    def test_resolve_vault_config_prefers_brain_over_vault_in_directory(self):
        v1 = self.vault / "vault.toml"
        v1.write_text(V1_TOML, encoding="utf-8")
        cfg_path, m_path = config_mod.resolve_vault_config(self.vault)
        self.assertEqual(cfg_path, self.brain)
        self.assertIsNone(m_path)

        self.brain.unlink()
        cfg_path, m_path = config_mod.resolve_vault_config(self.vault)
        self.assertEqual(cfg_path, v1)
        self.assertIsNone(m_path)

        v1.unlink()
        with self.assertRaises(ValueError):
            config_mod.resolve_vault_config(self.vault)

    def test_resolve_vault_config_explicit_file_and_machines(self):
        cfg_path, m_path = config_mod.resolve_vault_config(self.brain)
        self.assertEqual(cfg_path, self.brain)
        self.assertIsNone(m_path)

        cfg_path, m_path = config_mod.resolve_vault_config(self.brain, machines_path=self.machines)
        self.assertEqual(cfg_path, self.brain)
        self.assertEqual(m_path, self.machines)

        with self.assertRaises(ValueError):
            config_mod.resolve_vault_config(self.brain, machines_path="   ")

    def test_v1_backwards_compat_additive_keys_and_cli_shape(self):
        v1_dir = self.base / "v1"
        v1_dir.mkdir()
        v1_path = v1_dir / "vault.toml"
        v1_path.write_text(V1_TOML, encoding="utf-8")
        cfg = config_mod.load_config(v1_path)
        self.assertEqual(cfg["schema_version"], 1)
        self.assertEqual(cfg["vault_root"], v1_dir)
        self.assertEqual(cfg["project_root"], v1_dir / "repos")
        self.assertEqual(cfg["repos"], {"demo": v1_dir / "repos/demo"})
        self.assertEqual(cfg["declared_repos"], {"demo": {"path": "demo"}})
        self.assertEqual(cfg["unmapped_repos"], [])
        self.assertIsNone(cfg["machines_path"])
        self.assertEqual(cfg["preferences"], {"reading_language": "en", "reply_language": "en", "time_zone": "UTC"})

        cli = run_script("config.py", v1_path)
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assertEqual(json.loads(cli.stdout), {"status": "valid", "repositories": 1})

        self.machines.write_text("schema_version = 1\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            config_mod.load_config(v1_path, machines_path=self.machines)

    def test_v2_loads_without_machines_file_and_never_crashes(self):
        cfg = config_mod.load_config(self.brain)
        self.assertEqual(cfg["schema_version"], 2)
        self.assertEqual(cfg["vault"], {"name": "Studio Vault", "id": "studio-main"})
        self.assertEqual(cfg["vault_root"], self.vault)
        self.assertIsNone(cfg["project_root"])
        self.assertEqual(cfg["repos"], {})
        self.assertEqual(sorted(cfg["declared_repos"]), ["alpha", "beta"])
        self.assertEqual(cfg["declared_repos"]["alpha"]["default_branch"], "main")
        self.assertEqual(cfg["unmapped_repos"], ["alpha", "beta"])
        self.assertIsNone(cfg["machines_path"])

        # Passing the vault directory also works and compares Me.local.md inside the vault
        (self.vault / "Me.local.md").write_text("- Reading language: tr\n", encoding="utf-8")
        cli = run_script("config.py", self.vault)
        self.assertEqual(cli.returncode, 0, cli.stderr)
        report = json.loads(cli.stdout)
        self.assertEqual(report["status"], "valid")
        self.assertEqual(report["schema_version"], 2)
        self.assertEqual(report["repositories"], 0)
        self.assertEqual(report["declared_repositories"], 2)
        self.assertEqual(report["unmapped_repositories"], ["alpha", "beta"])
        self.assertEqual(len(report["warnings"]), 1)

    def test_v2_optional_repos_table_may_be_omitted(self):
        self.brain.write_text(
            'schema_version = 2\n[vault]\nname = "Minimal"\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n',
            encoding="utf-8",
        )
        cfg = config_mod.load_config(self.brain)
        self.assertEqual(cfg["declared_repos"], {})
        self.assertEqual(cfg["unmapped_repos"], [])
        self.assertEqual(cfg["repos"], {})

    def test_v2_machines_relative_to_project_root_and_parent_and_vault_override(self):
        override_alpha = self.base / "override-alpha"
        init_repo(override_alpha)
        other_repo = self.base / "other-vault-repo"
        init_repo(other_repo)

        # Without project_root: relative paths resolve from machines.toml parent
        self.machines.write_text(
            'schema_version = 1\n[repos.alpha]\npath = "repos/alpha"\n',
            encoding="utf-8",
        )
        cfg = config_mod.load_config(self.brain, machines_path=self.machines)
        self.assertIsNone(cfg["project_root"])
        self.assertEqual(cfg["repos"], {"alpha": self.alpha})
        self.assertEqual(cfg["unmapped_repos"], ["beta"])
        self.assertEqual(cfg["machines_path"], self.machines)

        # With project_root + matching vault override + non-matching vault ignored
        self.machines.write_text(
            f"""schema_version = 1

[workspace]
project_root = "repos"

[repos.alpha]
path = "alpha"

[vaults.studio-main.repos.alpha]
path = {json.dumps(override_alpha.as_posix())}

[vaults.other-vault.repos.beta]
path = {json.dumps(other_repo.as_posix())}
""",
            encoding="utf-8",
        )
        cfg2 = config_mod.load_config(self.brain, machines_path=self.machines)
        self.assertEqual(cfg2["project_root"], self.repos_root)
        self.assertEqual(cfg2["repos"], {"alpha": override_alpha})
        self.assertEqual(cfg2["unmapped_repos"], ["beta"])

        # Non-matching vault id does not get studio-main override
        self.brain.write_text(BRAIN_TOML.replace('id = "studio-main"', 'id = "another"'), encoding="utf-8")
        cfg3 = config_mod.load_config(self.brain, machines_path=self.machines)
        self.assertEqual(cfg3["repos"], {"alpha": self.alpha})

        # Per-vault workspace.project_root override works when vault.id matches
        self.brain.write_text(BRAIN_TOML, encoding="utf-8")
        alt_root = self.base / "alt-root"
        alt_beta = alt_root / "beta"
        init_repo(alt_beta)
        self.machines.write_text(
            """schema_version = 1

[vaults.studio-main.workspace]
project_root = "alt-root"

[vaults.studio-main.repos.beta]
path = "beta"
""",
            encoding="utf-8",
        )
        cfg4 = config_mod.load_config(self.brain, machines_path=self.machines)
        self.assertEqual(cfg4["project_root"], alt_root)
        self.assertEqual(cfg4["repos"], {"beta": alt_beta})
        self.assertEqual(cfg4["unmapped_repos"], ["alpha"])

    def test_v2_rejects_local_paths_workspace_and_invalid_fields(self):
        bad_brains = [
            ("non-empty path", BRAIN_TOML + 'path = "repos/beta"\n', "machines.toml"),
            ("non-string path", BRAIN_TOML + "path = 42\n", "machines.toml"),
            ("workspace table", BRAIN_TOML + '\n[workspace]\nproject_root = "repos"\n', "machines.toml"),
            ("missing vault", BRAIN_TOML.replace("[vault]", "[other]"), "vault"),
            ("empty vault name", BRAIN_TOML.replace('name = "Studio Vault"', 'name = "  "'), "name"),
            ("empty vault id", BRAIN_TOML.replace('id = "studio-main"', 'id = ""'), "id"),
            ("bad schema version", BRAIN_TOML.replace("schema_version = 2", "schema_version = 3"), "schema_version"),
            ("bool schema version", BRAIN_TOML.replace("schema_version = 2", "schema_version = true"), "schema_version"),
            ("empty default_branch", BRAIN_TOML.replace('default_branch = "main"', 'default_branch = ""'), "default_branch"),
            ("non-string description", BRAIN_TOML.replace('description = "Alpha API"', "description = 7"), "description"),
        ]
        for label, content, hint in bad_brains:
            with self.subTest(label=label):
                self.brain.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError) as ctx:
                    config_mod.load_config(self.brain)
                self.assertIn(hint, str(ctx.exception))

        self.brain.write_text(BRAIN_TOML, encoding="utf-8")
        # Missing explicit machines.toml raises FileNotFoundError
        with self.assertRaises(FileNotFoundError):
            config_mod.load_config(self.brain, machines_path=self.base / "missing-machines.toml")

        # Invalid machines.toml schema_version
        for bad_version in ("2", "true"):
            self.machines.write_text(f"schema_version = {bad_version}\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                config_mod.load_config(self.brain, machines_path=self.machines)

    def test_checked_in_fictional_examples_validate(self):
        example_brain = ROOT / "examples/vault/brain.toml"
        example_machines = ROOT / "examples/machines.toml"
        without = run_script("config.py", example_brain)
        self.assertEqual(without.returncode, 0, without.stderr)
        data_without = json.loads(without.stdout)
        self.assertEqual(data_without["repositories"], 0)
        self.assertEqual(data_without["unmapped_repositories"], ["demo", "ledger"])

        with_m = run_script("config.py", example_brain, "--machines", example_machines)
        self.assertEqual(with_m.returncode, 0, with_m.stderr)
        data_with = json.loads(with_m.stdout)
        self.assertEqual(data_with["repositories"], 1)
        self.assertEqual(data_with["unmapped_repositories"], ["ledger"])

    def test_pick_map_list_and_resolve_with_brain_toml(self):
        before_brain = self.brain.read_bytes()
        isolated_env = dict(os.environ, HOME=str(self.isolated_home), USERPROFILE=str(self.isolated_home))
        isolated_env.pop("UZIME_BRAIN_MACHINES", None)
        default_machines = self.isolated_home / ".config/uzime-brain/machines.toml"

        # Auto-defaults to DEFAULT_MACHINES_PATH without --machines and previews dry-run without mutating $HOME
        auto_dry = run_script("pick.py", "map", self.brain, "--id", "gamma", "--path", self.alpha, env=isolated_env)
        self.assertEqual(auto_dry.returncode, 0, auto_dry.stderr)
        auto_report = json.loads(auto_dry.stdout)
        self.assertFalse(auto_report["applied"])
        self.assertEqual(Path(auto_report["machines"]), default_machines.resolve())
        self.assertIn("default_vault =", auto_report["would_append"])
        self.assertIn("[vaults.studio-main]", auto_report["would_append"])
        self.assertIn("[repos.gamma]", auto_report["would_append"])
        self.assertEqual(auto_report["would_append_brain"], "[repos.gamma]")
        self.assertFalse((self.isolated_home / ".config").exists())
        self.assertEqual(self.brain.read_bytes(), before_brain)

        # UZIME_BRAIN_MACHINES overrides DEFAULT_MACHINES_PATH on dry-run without creating parent folders
        env_machines = self.base / "env-config/machines.toml"
        env_dry = run_script(
            "pick.py", "map", self.brain, "--id", "gamma", "--path", self.alpha,
            env=dict(isolated_env, UZIME_BRAIN_MACHINES=str(env_machines)),
        )
        self.assertEqual(env_dry.returncode, 0, env_dry.stderr)
        env_report = json.loads(env_dry.stdout)
        self.assertFalse(env_report["applied"])
        self.assertEqual(Path(env_report["machines"]), env_machines.resolve())
        self.assertIn("[repos.gamma]", env_report["would_append"])
        self.assertEqual(env_report["would_append_brain"], "[repos.gamma]")
        self.assertFalse(env_machines.parent.exists())
        self.assertEqual(self.brain.read_bytes(), before_brain)

        # list without project_root fails cleanly with exit 2 (no traceback)
        no_root = run_script("pick.py", "list", self.brain)
        self.assertEqual(no_root.returncode, 2)
        self.assertIn("project_root", no_root.stderr)

        # map dry-run targeting a brand-new machines.toml writes nothing
        dry = run_script("pick.py", "map", self.brain, "--machines", self.machines, "--id", "alpha", "--path", self.alpha)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_report = json.loads(dry.stdout)
        self.assertFalse(dry_report["applied"])
        self.assertIn("schema_version = 1", dry_report["would_append"])
        self.assertFalse(self.machines.exists())

        # map --apply creates machines.toml while leaving brain.toml untouched
        created = run_script("pick.py", "map", self.brain, "--machines", self.machines, "--id", "alpha", "--path", self.alpha, "--apply")
        self.assertEqual(created.returncode, 0, created.stderr)
        self.assertEqual(self.brain.read_bytes(), before_brain)
        self.assertEqual(config_mod.load_config(self.brain, machines_path=self.machines)["repos"]["alpha"], self.alpha)

        # map --apply appends second repo preserving existing comments
        self.machines.write_text("# laptop mappings\nschema_version = 1\n\n[workspace]\nproject_root = \"repos\"\n\n[repos.alpha]\npath = \"alpha\"\n", encoding="utf-8")
        appended = run_script("pick.py", "map", self.brain, "--machines", self.machines, "--id", "beta", "--path", self.beta, "--apply")
        self.assertEqual(appended.returncode, 0, appended.stderr)
        self.assertIn("# laptop mappings", self.machines.read_text(encoding="utf-8"))
        cfg = config_mod.load_config(self.brain, machines_path=self.machines)
        self.assertEqual(cfg["repos"], {"alpha": self.alpha, "beta": self.beta})
        self.assertEqual(cfg["unmapped_repos"], [])

        # list & resolve work with --machines
        listed = run_script("pick.py", "list", self.brain, "--machines", self.machines)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(len(json.loads(listed.stdout)["candidates"]), 2)

        resolved = run_script("pick.py", "resolve", self.brain, "--machines", self.machines, "--id", "alpha")
        self.assertEqual(resolved.returncode, 0, resolved.stderr)
        self.assertEqual(Path(json.loads(resolved.stdout)["path"]), self.alpha)

        # resolve reports unmapped declared repo clearly when machines omitted
        unmapped_res = run_script("pick.py", "resolve", self.brain, "--id", "alpha")
        self.assertEqual(unmapped_res.returncode, 2)
        self.assertIn("not mapped on this machine", unmapped_res.stderr)

    def test_pick_map_succeeds_with_per_vault_workspace_project_root_override(self):
        vault_ws = self.base / "vault-ws"
        vault_beta = vault_ws / "beta"
        init_repo(vault_beta, {"web.py": "v1\n"})
        self.machines.write_text(
            f"""schema_version = 1

[workspace]
project_root = "repos"

[repos.alpha]
path = "alpha"

[vaults.studio-main.workspace]
project_root = {json.dumps(vault_ws.as_posix())}
""",
            encoding="utf-8",
        )
        res = run_script("pick.py", "map", self.brain, "--machines", self.machines, "--id", "beta", "--path", vault_beta, "--apply")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        cfg = config_mod.load_config(self.brain, machines_path=self.machines)
        self.assertEqual(cfg["repos"]["beta"], vault_beta)
        self.assertEqual(cfg["repos"]["alpha"], self.alpha)

        # Also works when top-level [workspace] is absent and only per-vault workspace is set
        vault_gamma = vault_ws / "gamma"
        init_repo(vault_gamma, {"g.py": "v1\n"})
        self.machines.write_text(
            f"""schema_version = 1

[vaults.studio-main.workspace]
project_root = {json.dumps(vault_ws.as_posix())}
""",
            encoding="utf-8",
        )
        res2 = run_script("pick.py", "map", self.brain, "--machines", self.machines, "--id", "gamma", "--path", vault_gamma, "--apply")
        self.assertEqual(res2.returncode, 0, res2.stderr + res2.stdout)
        self.assertEqual(config_mod.load_config(self.brain, machines_path=self.machines)["repos"]["gamma"], vault_gamma)

    def test_index_handles_unmapped_declared_repos_and_none_project_root(self):
        projects = self.vault / "projects"
        (projects / "alpha/compiled").mkdir(parents=True)
        (projects / "alpha/alpha.md").write_text(
            "---\ntitle: Alpha\ntype: project\nrepo: alpha\nsource_paths: []\nsource_commit: null\nverified_on: null\n---\nCard.\n",
            encoding="utf-8",
        )
        (projects / "alpha/compiled/Contract.md").write_text(
            f"---\ntitle: Contract\ntype: compiled\nsources:\n"
            f"  - repo: alpha\n    paths: [api.py]\n    commit: {self.head_alpha}\n    verified_on: 2026-10-05\n"
            f"  - repo: beta\n    paths: [web.py]\n    commit: {self.head_beta}\n    verified_on: 2026-09-12\n"
            f"---\nContract body.\n",
            encoding="utf-8",
        )
        # machines.toml without project_root, mapping only alpha (beta unmapped)
        self.machines.write_text('schema_version = 1\n[repos.alpha]\npath = "repos/alpha"\n', encoding="utf-8")
        output = self.vault / "Projects.md"
        summary = index_mod.write_index(self.brain, projects, output, machines_path=self.machines)
        self.assertEqual(summary["projects"], 2)
        self.assertEqual(summary["imported"], 1)
        self.assertEqual(summary["cannot_verify"], 1)
        self.assertEqual(summary["unmapped"], ["beta"])
        page = output.read_text(encoding="utf-8")
        self.assertIn("2026-09-12", page)
        self.assertIn("| beta | not mapped on this machine |", page)
        self.assertIn("brain.toml", page)
        self.assertIn("\n```bash\nbrain index\n```\n", page)

        # Works cleanly with no --machines at all
        cli = run_script("index.py", self.brain, projects, output)
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assertEqual(json.loads(cli.stdout)["unmapped"], ["alpha", "beta"])

    def test_wisdom_templates_skip_in_sources_and_pass_lint(self):
        templates_dir = ROOT / "core/templates/wisdom"
        for name in ("decision.md", "mistake.md", "pattern.md"):
            template = templates_dir / name
            self.assertTrue(template.is_file(), name)
            result, skipped = sources_mod.check_note({"repos": {}}, template)
            self.assertIsNone(result)
            self.assertEqual(skipped["reason"], "wisdom note; no source-expiry rule")
        projects = self.vault / "projects"
        projects.mkdir()
        report = lint_mod.lint_projects(self.brain, projects, wisdom_path=templates_dir)
        self.assertEqual(report["findings"], [])
        self.assertEqual(len(report["resolved"]), 3)

    def test_pyproject_packaging_and_gitignore_invariants(self):
        with (ROOT / "pyproject.toml").open("rb") as stream:
            pyproject = tomllib.load(stream)
        self.assertEqual(pyproject["project"]["requires-python"], ">=3.12")
        find_cfg = pyproject["tool"]["setuptools"]["packages"]["find"]
        self.assertEqual(find_cfg["include"], ["core*", "examples*"])
        self.assertEqual(find_cfg["exclude"], ["*.evals", "*.evals.*"])
        pkg_data = pyproject["tool"]["setuptools"]["package-data"]["*"]
        for pattern in ("**/*.md", "**/*.toml", "**/*.yaml", "**/*.json", "**/*.base", "**/*.py"):
            self.assertIn(pattern, pkg_data)
        excl_data = pyproject["tool"]["setuptools"]["exclude-package-data"]["*"]
        self.assertIn("evals/*", excl_data)
        self.assertIn("**/evals/*", excl_data)

        gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        for entry in ("uv.lock", "build/", "dist/", "*.egg-info/"):
            self.assertIn(entry, gitignore)

    def test_load_machines_default_vault_and_vault_paths_and_example(self):
        example_m = config_mod.load_machines(ROOT / "examples/machines.toml")
        self.assertEqual(example_m["default_vault"], (ROOT / "examples/vault").resolve())
        self.assertEqual(example_m["vault_paths"], {"fictional-studio": (ROOT / "examples/vault").resolve()})

        vault_two = self.base / "vault-two"
        vault_two.mkdir()
        self.machines.write_text(
            'schema_version = 1\ndefault_vault = "vault"\n\n'
            '[vaults.studio-main]\npath = "vault"\n\n'
            '[vaults.second]\npath = "~/second-vault"\n',
            encoding="utf-8",
        )
        loaded = config_mod.load_machines(self.machines)
        self.assertEqual(loaded["default_vault"], self.vault)
        self.assertEqual(
            loaded["vault_paths"],
            {
                "studio-main": self.vault,
                "second": (self.isolated_home / "second-vault").resolve(),
            },
        )

    def test_symlink_and_junction_rejection_in_config_and_machines(self):
        self.machines.write_text('schema_version = 1\n[repos.alpha]\npath = "repos/alpha"\n', encoding="utf-8")

        with mock.patch.object(config_mod, "is_link", side_effect=lambda p: Path(p).name == "brain.toml"):
            with self.assertRaisesRegex(ValueError, "symlinked configuration files are not read"):
                config_mod.resolve_vault_config(self.vault)
            with self.assertRaisesRegex(ValueError, "symlinked configuration files are not read"):
                config_mod.load_config(self.brain)

        with mock.patch.object(config_mod, "is_link", side_effect=lambda p: Path(p).name == "machines.toml"):
            with self.assertRaisesRegex(ValueError, "symlinked configuration files are not read"):
                config_mod.load_machines(self.machines)
            with self.assertRaisesRegex(ValueError, "symlinked configuration files are not read"):
                config_mod.load_config(self.brain, machines_path=self.machines)

        if os.name == "nt":
            import _winapi

            junc_vault = self.base / "junc-vault"
            _winapi.CreateJunction(str(self.vault), str(junc_vault))
            try:
                with self.assertRaisesRegex(ValueError, "symlinked configuration files are not read"):
                    config_mod.resolve_vault_config(junc_vault)
                with self.assertRaisesRegex(ValueError, "symlinked configuration files are not read"):
                    config_mod.load_config(junc_vault)
            finally:
                os.rmdir(junc_vault)

    def test_load_config_accepts_directory_and_auto_discovers_machines_for_v2_only(self):
        # Directory accepted directly by load_config for both v2 and v1
        cfg_dir = config_mod.load_config(self.vault)
        self.assertEqual(cfg_dir["schema_version"], 2)
        self.assertEqual(cfg_dir["vault_root"], self.vault)
        self.assertIsNone(cfg_dir["machines_path"])

        # Default machines.toml under ~/.config/uzime-brain/machines.toml auto-discovered for v2
        default_m = self.isolated_home / ".config/uzime-brain/machines.toml"
        default_m.parent.mkdir(parents=True)
        default_m.write_text(
            f"schema_version = 1\n[repos.alpha]\npath = {json.dumps(self.alpha.as_posix())}\n",
            encoding="utf-8",
        )
        auto_cfg = config_mod.load_config(self.vault)
        self.assertEqual(auto_cfg["machines_path"], default_m.resolve())
        self.assertEqual(auto_cfg["repos"], {"alpha": self.alpha})

        # machines_path=False explicitly disables auto-discovery
        disabled_cfg = config_mod.load_config(self.vault, machines_path=False)
        self.assertIsNone(disabled_cfg["machines_path"])
        self.assertEqual(disabled_cfg["repos"], {})

        # UZIME_BRAIN_MACHINES="" explicitly disables auto-discovery (even when default file exists)
        with mock.patch.dict(os.environ, {"UZIME_BRAIN_MACHINES": ""}):
            env_disabled = config_mod.load_config(self.vault)
            self.assertIsNone(env_disabled["machines_path"])
            self.assertEqual(env_disabled["repos"], {})

        # Non-empty UZIME_BRAIN_MACHINES overrides default machines.toml
        env_m = self.base / "env-machines.toml"
        env_m.write_text(
            f"schema_version = 1\n[repos.beta]\npath = {json.dumps(self.beta.as_posix())}\n",
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"UZIME_BRAIN_MACHINES": str(env_m)}):
            env_cfg = config_mod.load_config(self.vault)
            self.assertEqual(env_cfg["machines_path"], env_m.resolve())
            self.assertEqual(env_cfg["repos"], {"beta": self.beta})

            # v1 vault.toml NEVER auto-loads machines.toml even when env & default machines exist
            v1_dir = self.base / "v1-vault"
            v1_dir.mkdir()
            (v1_dir / "vault.toml").write_text(V1_TOML, encoding="utf-8")
            v1_cfg = config_mod.load_config(v1_dir)
            self.assertEqual(v1_cfg["schema_version"], 1)
            self.assertIsNone(v1_cfg["machines_path"])

        # Symlinked ~/.config/uzime-brain/machines.toml is rejected on auto-discovery
        with mock.patch.object(config_mod, "is_link", side_effect=lambda p: Path(p) == default_m):
            with self.assertRaisesRegex(ValueError, "symlinked configuration files are not read"):
                config_mod.load_config(self.vault)

    def test_git_common_root_and_match_repo_for_cwd_including_linked_worktree(self):
        nested = self.alpha / "packages/nested"
        init_repo(nested, {"n.py": "1\n"})
        worktree_dir = self.base / "alpha-worktree"
        subprocess.run(
            ["git", "-C", str(self.alpha), "worktree", "add", "--quiet", "-b", "wt-branch", str(worktree_dir)],
            check=True,
            capture_output=True,
        )
        (worktree_dir / "sub").mkdir()

        self.assertEqual(config_mod.git_common_root(self.alpha), self.alpha)
        self.assertEqual(config_mod.git_common_root(worktree_dir / "sub"), self.alpha)
        self.assertIsNone(config_mod.git_common_root(self.base))

        fake_cfg = {"repos": {"alpha": self.alpha, "nested": nested, "beta": self.beta}}
        # Longest prefix wins
        self.assertEqual(config_mod.match_repo_for_cwd(fake_cfg, nested), ("nested", nested))
        self.assertEqual(config_mod.match_repo_for_cwd(fake_cfg, self.alpha), ("alpha", self.alpha))
        # Linked worktree matches alpha via git-common-dir
        self.assertEqual(config_mod.match_repo_for_cwd(fake_cfg, worktree_dir / "sub"), ("alpha", self.alpha))
        self.assertEqual(config_mod.match_repo_for_cwd(fake_cfg, self.base), (None, None))

    def test_resolve_runtime_context_discovery_order_and_worktrees(self):
        with tempfile.TemporaryDirectory() as outside_tmp:
            outside = Path(outside_tmp).resolve()
            fake_product = outside / "product"
            (fake_product / ".git").mkdir(parents=True)
            (fake_product / "vault").mkdir(parents=True)
            (fake_product / "vault/README.md").write_text("# Unconfigured product vault\n", encoding="utf-8")
            unmapped_cwd = outside / "scratch"
            unmapped_cwd.mkdir()

            ext_alpha = outside / "code/alpha"
            ext_beta = outside / "code/beta"
            shutil.copytree(self.alpha, ext_alpha)
            shutil.copytree(self.beta, ext_beta)

            work_vault = outside / "work-vault"
            work_vault.mkdir()
            (work_vault / "brain.toml").write_text(
                'schema_version = 2\n[vault]\nname = "Work"\nid = "work"\n'
                '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n'
                '[repos.beta]\ndescription = "Beta"\n',
                encoding="utf-8",
            )

            # 0) Unconfigured existing vault -> config_path=None, config=None, config_error=None (distinct from real errors)
            ctx_fallback = config_mod.resolve_runtime_context(cwd=unmapped_cwd, product_root=fake_product)
            self.assertEqual(ctx_fallback["vault_root"], fake_product / "vault")
            self.assertIsNone(ctx_fallback["config_path"])
            self.assertIsNone(ctx_fallback["config"])
            self.assertIsNone(ctx_fallback["config_error"])

            empty_vault = outside / "empty-vault"
            empty_vault.mkdir()
            ctx_empty = config_mod.resolve_runtime_context(vault=empty_vault, machines=False)
            self.assertEqual(ctx_empty["vault_root"], empty_vault)
            self.assertIsNone(ctx_empty["config_path"])
            self.assertIsNone(ctx_empty["config"])
            self.assertIsNone(ctx_empty["config_error"])

            # Real errors (missing vault dir, missing explicit config file, symlinked brain.toml) set config_error
            ctx_missing_v = config_mod.resolve_runtime_context(vault=outside / "no-such-vault", machines=False)
            self.assertIsNotNone(ctx_missing_v["config_error"])
            ctx_missing_c = config_mod.resolve_runtime_context(config=outside / "no-such.toml", machines=False)
            self.assertIsNotNone(ctx_missing_c["config_error"])
            with mock.patch.object(config_mod, "is_link", side_effect=lambda p: Path(p).name == "brain.toml"):
                ctx_sym = config_mod.resolve_runtime_context(vault=self.vault, machines=False)
                self.assertEqual(ctx_sym["config_error"], "symlinked configuration files are not read")

            # 1) Walk cwd & parents for brain.toml or vault/brain.toml
            vault_sub = self.vault / "projects/alpha"
            vault_sub.mkdir(parents=True)
            ctx_walk = config_mod.resolve_runtime_context(cwd=vault_sub, product_root=fake_product)
            self.assertEqual(ctx_walk["vault_root"], self.vault)
            self.assertEqual(ctx_walk["config_path"], self.brain)
            self.assertIsNone(ctx_walk["config_error"])

            # Also walks parent with vault/brain.toml (configured checkout layout)
            checkout_sub = self.base / "core/scripts"
            checkout_sub.mkdir(parents=True)
            ctx_walk_checkout = config_mod.resolve_runtime_context(cwd=checkout_sub, product_root=fake_product)
            self.assertEqual(ctx_walk_checkout["vault_root"], self.vault)
            self.assertEqual(ctx_walk_checkout["config_path"], self.brain)

            # Checked-in fictional fixtures inside product_root (examples/vault/brain.toml, measurement/vault) are NEVER treated as live user vaults
            (fake_product / "examples/repos/demo").mkdir(parents=True)
            (fake_product / "examples/vault").mkdir(parents=True)
            (fake_product / "examples/vault/brain.toml").write_text(BRAIN_TOML, encoding="utf-8")
            (fake_product / "measurement/vault").mkdir(parents=True)
            (fake_product / "measurement/vault/vault.toml").write_text(V1_TOML, encoding="utf-8")
            ctx_fixture_ignored = config_mod.resolve_runtime_context(
                cwd=fake_product / "examples/repos/demo",
                product_root=fake_product,
            )
            self.assertEqual(ctx_fixture_ignored["vault_root"], fake_product / "vault")
            self.assertIsNone(ctx_fixture_ignored["config"])

            # 2) machines.toml auto-discovery: CWD repo match (including worktree!) -> default_vault -> single vault
            default_m = self.isolated_home / ".config/uzime-brain/machines.toml"
            default_m.parent.mkdir(parents=True, exist_ok=True)
            default_m.write_text(
                f"""schema_version = 1
default_vault = {json.dumps(self.vault.as_posix())}

[repos.alpha]
path = {json.dumps(ext_alpha.as_posix())}

[vaults.studio-main]
path = {json.dumps(self.vault.as_posix())}

[vaults.work]
path = {json.dumps(work_vault.as_posix())}

[vaults.work.repos.beta]
path = {json.dumps(ext_beta.as_posix())}
""",
                encoding="utf-8",
            )

            # Even from inside product_root/examples/repos/demo, real machines.toml default_vault wins over examples/vault/brain.toml
            ctx_fixture_with_machines = config_mod.resolve_runtime_context(
                cwd=fake_product / "examples/repos/demo",
                product_root=fake_product,
            )
            self.assertEqual(ctx_fixture_with_machines["vault_root"], self.vault)

            # Inside beta worktree -> picks work_vault (because vaults.work maps beta!)
            beta_wt = outside / "beta-wt"
            subprocess.run(
                ["git", "-C", str(ext_beta), "worktree", "add", "--quiet", "-b", "wt-beta", str(beta_wt)],
                check=True,
                capture_output=True,
            )
            ctx_beta = config_mod.resolve_runtime_context(cwd=beta_wt, product_root=fake_product)
            self.assertEqual(ctx_beta["vault_root"], work_vault)
            self.assertEqual(ctx_beta["matched_repo_id"], "beta")
            self.assertEqual(ctx_beta["matched_repo_path"], ext_beta)

            # Inside alpha -> picks studio-main (declares alpha)
            ctx_alpha = config_mod.resolve_runtime_context(cwd=ext_alpha, product_root=fake_product)
            self.assertEqual(ctx_alpha["vault_root"], self.vault)
            self.assertEqual(ctx_alpha["matched_repo_id"], "alpha")
            self.assertEqual(ctx_alpha["matched_repo_path"], ext_alpha)

            # Regression: default_vault NOT listed under [vaults.<id>].path still beats an unrelated [vaults.work]
            # that neither declares alpha nor overrides alpha under [vaults.work.repos]
            unlisted_default_m = outside / "unlisted-default-machines.toml"
            unlisted_default_m.write_text(
                f"""schema_version = 1
default_vault = {json.dumps(self.vault.as_posix())}

[repos.alpha]
path = {json.dumps(ext_alpha.as_posix())}

[repos.beta]
path = {json.dumps(ext_beta.as_posix())}

[vaults.work]
path = {json.dumps(work_vault.as_posix())}
""",
                encoding="utf-8",
            )
            ctx_unlisted_def = config_mod.resolve_runtime_context(
                machines=unlisted_default_m,
                cwd=ext_alpha,
                product_root=fake_product,
            )
            self.assertEqual(ctx_unlisted_def["vault_root"], self.vault)
            self.assertEqual(ctx_unlisted_def["matched_repo_id"], "alpha")
            ctx_other_declared = config_mod.resolve_runtime_context(
                machines=unlisted_default_m,
                cwd=ext_beta,
                product_root=fake_product,
            )
            # Note: self.vault ALSO declares beta in BRAIN_TOML; remove beta from self.brain to verify work_vault wins when only work_vault declares beta
            self.brain.write_text(BRAIN_TOML.split("[repos.beta]")[0], encoding="utf-8")
            ctx_only_work_declares_beta = config_mod.resolve_runtime_context(
                machines=unlisted_default_m,
                cwd=ext_beta,
                product_root=fake_product,
            )
            self.assertEqual(ctx_only_work_declares_beta["vault_root"], work_vault)
            self.assertEqual(ctx_only_work_declares_beta["matched_repo_id"], "beta")
            self.brain.write_text(BRAIN_TOML, encoding="utf-8")

            # Inside unconfigured product checkout -> ignores empty product/vault, picks default_vault!
            ctx_from_prod = config_mod.resolve_runtime_context(cwd=fake_product, product_root=fake_product)
            self.assertEqual(ctx_from_prod["vault_root"], self.vault)
            self.assertIsNone(ctx_from_prod["matched_repo_id"])

            # Without default_vault and only a single existing [vaults.<id>].path -> picks that single vault
            default_m.write_text(
                f"schema_version = 1\n[vaults.work]\npath = {json.dumps(work_vault.as_posix())}\n",
                encoding="utf-8",
            )
            ctx_single = config_mod.resolve_runtime_context(cwd=fake_product, product_root=fake_product)
            self.assertEqual(ctx_single["vault_root"], work_vault)

            # Directory passed as explicit config= resolves vault_root to that directory (not parent!)
            ctx_dir_cfg = config_mod.resolve_runtime_context(config=self.vault, cwd=ext_alpha, product_root=fake_product)
            self.assertEqual(ctx_dir_cfg["vault_root"], self.vault)
            self.assertEqual(ctx_dir_cfg["config_path"], self.brain)

            # Wheel install in site-packages (no .git) never leaks site-packages/vault when unconfigured
            wheel_product = outside / "site-packages"
            wheel_product.mkdir()
            ctx_wheel = config_mod.resolve_runtime_context(
                cwd=unmapped_cwd, product_root=wheel_product, machines=False
            )
            self.assertIsNone(ctx_wheel["vault_root"])
            self.assertIsNone(ctx_wheel["config_error"])

    def test_git_bash_home_utf8_bom_whitespace_envs_and_broken_config_no_parent_exposure(self):
        # 1) Windows Git Bash nonexistent POSIX HOME falls back to USERPROFILE
        default_m = self.isolated_home / ".config/uzime-brain/machines.toml"
        default_m.parent.mkdir(parents=True, exist_ok=True)
        default_m.write_bytes(
            b"\xef\xbb\xbf"
            + (
                f"schema_version = 1\ndefault_vault = {json.dumps(self.vault.as_posix())}\n\n"
                f"[vaults.studio-main]\npath = {json.dumps(self.vault.as_posix())}\n\n"
                f"[repos.alpha]\npath = {json.dumps(self.alpha.as_posix())}\n"
            ).encode("utf-8")
        )
        # UTF-8 BOM on brain.toml and Me.local.md (line-1 Reading language mismatch)
        self.brain.write_bytes(b"\xef\xbb\xbf" + BRAIN_TOML.encode("utf-8"))
        (self.vault / "Me.local.md").write_bytes(b"\xef\xbb\xbf- Reading language: tr\n- Reply language: en\n")

        class _PosixTildePath:
            def __init__(self, raw: str) -> None:
                self._raw = raw

            def __str__(self) -> str:
                return self._raw

            def expanduser(self) -> Path:
                return Path(posixpath.expanduser(self._raw))

        with mock.patch.object(config_mod, "_IS_WINDOWS", True), mock.patch.dict(
            os.environ,
            {"HOME": "/c/nonexistent-gitbash-home", "USERPROFILE": str(self.isolated_home)},
            clear=False,
        ):
            for patched_default in (
                config_mod.DEFAULT_MACHINES_PATH,
                _PosixTildePath("~/.config/uzime-brain/machines.toml"),
            ):
                with mock.patch.object(config_mod, "DEFAULT_MACHINES_PATH", patched_default):
                    cand = config_mod._default_machines_candidate()
                    self.assertEqual(cand.resolve(), default_m.resolve())
            outside_cwd = self.base / "unmapped-cwd"
            outside_cwd.mkdir()
            ctx = config_mod.resolve_runtime_context(cwd=outside_cwd)
            self.assertIsNone(ctx["config_error"])
            self.assertEqual(ctx["vault_root"], self.vault)
            self.assertEqual(ctx["config"]["repos"], {"alpha": self.alpha})

        warnings = config_mod.identity_warnings(self.brain, {"reading_language": "en", "reply_language": "en", "time_zone": "UTC"})
        self.assertEqual(len(warnings), 1)
        self.assertIn("Reading language", warnings[0])

        # BOM v1 vault.toml also loads cleanly
        v1_bom = self.base / "bom-v1.toml"
        v1_bom.write_bytes(b"\xef\xbb\xbf" + V1_TOML.encode("utf-8"))
        self.assertEqual(config_mod.load_config(v1_bom)["schema_version"], 1)

        # 2) Whitespace-only UZIME_BRAIN_{VAULT,CONFIG,MACHINES} rejected
        for env_key in ("UZIME_BRAIN_VAULT", "UZIME_BRAIN_CONFIG", "UZIME_BRAIN_MACHINES"):
            with self.subTest(env_key=env_key), mock.patch.dict(os.environ, {env_key: "   "}, clear=False):
                bad_ctx = config_mod.resolve_runtime_context(cwd=self.base)
                self.assertIsNotNone(bad_ctx["config_error"])
                self.assertIn("must be a non-empty path", bad_ctx["config_error"])

        # 3) Missing or symlinked explicit --config NEVER exposes raw_cfg.parent as vault_root
        missing_cfg = self.isolated_home / "typo_brain.toml"
        ctx_typo = config_mod.resolve_runtime_context(config=missing_cfg, machines=False)
        self.assertIsNotNone(ctx_typo["config_error"])
        self.assertIsNone(ctx_typo["vault_root"])

    def test_resolve_runtime_context_explicit_machines_beats_cwd_checkout_vault(self):
        local_checkout = self.base / "local-checkout"
        (local_checkout / ".git").mkdir(parents=True)
        (local_checkout / "vault").mkdir(parents=True)
        (local_checkout / "vault/vault.toml").write_text(V1_TOML, encoding="utf-8")

        ext_vault = self.base / "ext-v2-vault"
        ext_vault.mkdir()
        (ext_vault / "brain.toml").write_text(BRAIN_TOML, encoding="utf-8")
        ext_machines = self.base / "ext-machines.toml"
        ext_machines.write_text(
            f"""schema_version = 1
default_vault = {json.dumps(ext_vault.as_posix())}

[repos.alpha]
path = {json.dumps(self.alpha.as_posix())}
""",
            encoding="utf-8",
        )

        # 1) Checkout has local v1 vault/vault.toml; explicit --machines must resolve ext_vault without v1/machines collision
        ctx_v1_checkout = config_mod.resolve_runtime_context(
            machines=ext_machines,
            cwd=local_checkout,
            product_root=local_checkout,
        )
        self.assertIsNone(ctx_v1_checkout["config_error"])
        self.assertEqual(ctx_v1_checkout["vault_root"], ext_vault)
        self.assertEqual(ctx_v1_checkout["machines_path"], ext_machines)
        self.assertEqual(ctx_v1_checkout["config"]["repos"], {"alpha": self.alpha})

        # 2) Checkout has local v2 vault/brain.toml; both explicit machines= and UZIME_BRAIN_MACHINES beat CWD walk
        (local_checkout / "vault/vault.toml").unlink()
        (local_checkout / "vault/brain.toml").write_text(
            'schema_version = 2\n[vault]\nname = "Local Checkout Vault"\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n',
            encoding="utf-8",
        )
        ctx_v2_checkout = config_mod.resolve_runtime_context(
            machines=ext_machines,
            cwd=local_checkout,
            product_root=local_checkout,
        )
        self.assertIsNone(ctx_v2_checkout["config_error"])
        self.assertEqual(ctx_v2_checkout["vault_root"], ext_vault)
        self.assertEqual(ctx_v2_checkout["machines_path"], ext_machines)

        with mock.patch.dict(os.environ, {"UZIME_BRAIN_MACHINES": str(ext_machines)}, clear=False):
            ctx_env_machines = config_mod.resolve_runtime_context(
                cwd=local_checkout,
                product_root=local_checkout,
            )
            self.assertIsNone(ctx_env_machines["config_error"])
            self.assertEqual(ctx_env_machines["vault_root"], ext_vault)
            self.assertEqual(ctx_env_machines["machines_path"], ext_machines)

    def test_resolve_runtime_context_explicit_machines_with_missing_default_vault_never_falls_back(self):
        local_checkout = self.base / "checkout-with-local-vault"
        (local_checkout / ".git").mkdir(parents=True)
        (local_checkout / "vault").mkdir(parents=True)
        (local_checkout / "vault/brain.toml").write_text(
            'schema_version = 2\n[vault]\nname = "Local Checkout Vault"\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n',
            encoding="utf-8",
        )
        missing_default = self.base / "missing-default-vault"
        bad_machines = self.base / "missing-default-machines.toml"
        bad_machines.write_text(
            f"""schema_version = 1
default_vault = {json.dumps(missing_default.as_posix())}

[repos.alpha]
path = {json.dumps(self.alpha.as_posix())}
""",
            encoding="utf-8",
        )

        # 1) Explicit machines= with nonexistent default_vault inside a checkout with valid local vault/brain.toml
        ctx_explicit_v2 = config_mod.resolve_runtime_context(
            machines=bad_machines,
            cwd=local_checkout,
            product_root=local_checkout,
        )
        self.assertIsNone(ctx_explicit_v2["vault_root"])
        self.assertIsNone(ctx_explicit_v2["config_path"])
        self.assertIsNone(ctx_explicit_v2["config"])
        self.assertIsNotNone(ctx_explicit_v2["config_error"])
        self.assertIn("default_vault", ctx_explicit_v2["config_error"])
        self.assertIn("missing-default-vault", ctx_explicit_v2["config_error"])

        # 2) UZIME_BRAIN_MACHINES with nonexistent default_vault inside a checkout with valid local vault/vault.toml
        (local_checkout / "vault/brain.toml").unlink()
        (local_checkout / "vault/vault.toml").write_text(V1_TOML, encoding="utf-8")
        with mock.patch.dict(os.environ, {"UZIME_BRAIN_MACHINES": str(bad_machines)}, clear=False):
            ctx_env_v1 = config_mod.resolve_runtime_context(
                cwd=local_checkout,
                product_root=local_checkout,
            )
        self.assertIsNone(ctx_env_v1["vault_root"])
        self.assertIsNone(ctx_env_v1["config_path"])
        self.assertIsNone(ctx_env_v1["config"])
        self.assertIsNotNone(ctx_env_v1["config_error"])
        self.assertIn("default_vault", ctx_env_v1["config_error"])
        self.assertIn("missing-default-vault", ctx_env_v1["config_error"])

        # 3) Implicit ~/.config/uzime-brain/machines.toml with missing default_vault STILL preserves CWD vault discovery
        default_m = self.isolated_home / ".config/uzime-brain/machines.toml"
        default_m.parent.mkdir(parents=True, exist_ok=True)
        default_m.write_text(bad_machines.read_text(encoding="utf-8"), encoding="utf-8")
        ctx_implicit_cwd = config_mod.resolve_runtime_context(
            cwd=local_checkout,
            product_root=local_checkout,
        )
        self.assertIsNone(ctx_implicit_cwd["config_error"])
        self.assertEqual(ctx_implicit_cwd["vault_root"], local_checkout / "vault")


if __name__ == "__main__":
    unittest.main()
