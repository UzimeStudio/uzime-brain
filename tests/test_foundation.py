import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('config', ROOT / 'core/scripts/config.py')
CONFIG = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CONFIG)


class FoundationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.path = self.base / 'vault.toml'
        self.text = (ROOT / 'examples/vault.toml').read_text(encoding='utf-8')
        self.path.write_text(self.text, encoding='utf-8')

    def test_relative_paths_are_config_relative(self):
        result = CONFIG.load_config(self.path)
        self.assertEqual(result['project_root'], self.base / 'repos')
        self.assertEqual(result['repos']['demo'], self.base / 'repos/demo')
        self.assertEqual(result['preferences']['reading_language'], 'en')

    def test_absolute_paths_are_preserved(self):
        other = (self.base / 'separate-project').as_posix()
        self.path.write_text(self.text.replace('path = "demo"', f'path = "{other}"'), encoding='utf-8')
        self.assertEqual(CONFIG.load_config(self.path)['repos']['demo'], self.base / 'separate-project')

    def test_schema_rejects_unknown_version_and_boolean(self):
        for version in ('2', 'true'):
            with self.subTest(version=version):
                self.path.write_text(self.text.replace('schema_version = 1', f'schema_version = {version}'), encoding='utf-8')
                with self.assertRaises(ValueError):
                    CONFIG.load_config(self.path)

    def test_required_preference_is_not_silently_defaulted(self):
        self.path.write_text(self.text.replace('time_zone = "UTC"', ''), encoding='utf-8')
        with self.assertRaises(ValueError):
            CONFIG.load_config(self.path)

    def test_invalid_repository_path_rejected(self):
        self.path.write_text(self.text.replace('path = "demo"', 'path = 42'), encoding='utf-8')
        with self.assertRaises(ValueError):
            CONFIG.load_config(self.path)

    def test_template_allows_empty_repo_map_before_import(self):
        result = CONFIG.load_config(ROOT / 'core/templates/vault.toml')
        self.assertEqual(result['repos'], {})

    def test_bad_toml_returns_nonzero_cli_status(self):
        self.path.write_text('invalid = [', encoding='utf-8')
        result = subprocess.run([sys.executable, str(ROOT / 'core/scripts/config.py'), str(self.path)], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Invalid configuration:', result.stderr)

    def test_cli_is_independent_of_cwd_and_does_not_write(self):
        before = {p.relative_to(self.base): p.read_bytes() for p in self.base.rglob('*') if p.is_file()}
        result = subprocess.run([sys.executable, str(ROOT / 'core/scripts/config.py'), str(self.path)], cwd=self.base, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"repositories": 1', result.stdout)
        after = {p.relative_to(self.base): p.read_bytes() for p in self.base.rglob('*') if p.is_file()}
        self.assertEqual(before, after)

    def test_user_data_ignored_but_product_scaffolds_tracked(self):
        for path in ('vault/vault.toml', 'vault/Me.local.md', 'vault/projects/demo/notes.md', 'vault/.local/private.txt'):
            with self.subTest(path=path):
                result = subprocess.run(['git', 'check-ignore', '--no-index', '--quiet', path], cwd=ROOT)
                self.assertEqual(result.returncode, 0)
        for path in ('vault/README.md', 'examples/vault.toml', 'core/templates/vault.toml'):
            with self.subTest(path=path):
                result = subprocess.run(['git', 'check-ignore', '--no-index', '--quiet', path], cwd=ROOT)
                self.assertEqual(result.returncode, 1)
        tracked = subprocess.check_output(['git', 'ls-files', 'vault'], cwd=ROOT, text=True).splitlines()
        self.assertTrue(set(tracked).issubset({'vault/README.md'}))


if __name__ == '__main__':
    unittest.main()
