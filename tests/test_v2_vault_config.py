import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core/scripts"
sys.path.insert(0, str(SCRIPTS))

import config as config_mod  # noqa: E402
import index as index_mod  # noqa: E402
import lint as lint_mod  # noqa: E402
import sources as sources_mod  # noqa: E402


def run_script(name, *args, cwd=None):
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / name), *map(str, args)],
        cwd=cwd,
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
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.vault = self.base / "vault"
        self.vault.mkdir()
        self.brain = self.vault / "brain.toml"
        self.brain.write_text(BRAIN_TOML, encoding="utf-8")
        self.machines = self.base / "machines.toml"
        self.repos_root = self.base / "repos"
        self.alpha = self.repos_root / "alpha"
        self.beta = self.repos_root / "beta"
        self.head_alpha = init_repo(self.alpha, {"api.py": "v1\n"})
        self.head_beta = init_repo(self.beta, {"web.py": "v1\n"})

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
        example_brain = ROOT / "examples/brain.toml"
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
        # Refuses cleanly without --machines
        refused = run_script("pick.py", "map", self.brain, "--id", "alpha", "--path", self.alpha, "--apply")
        self.assertEqual(refused.returncode, 2)
        self.assertIn("--machines", refused.stderr)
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


if __name__ == "__main__":
    unittest.main()
