import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / 'core/scripts/install.py'


def git(path, *args):
    return subprocess.run(['git', '-C', str(path), '-c', 'user.name=Fixture', '-c', 'user.email=t@example.invalid',
                           '-c', 'commit.gpgsign=false', *args], capture_output=True, text=True, check=True)


class UpdateFlowTests(unittest.TestCase):
    """Follows core/updating.md with a fictional product repository standing in for Brain."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.origin = self.base / 'origin.git'
        subprocess.run(['git', 'init', '--quiet', '--bare', str(self.origin)], check=True)
        self.product = self.base / 'product'
        subprocess.run(['git', 'clone', '--quiet', str(self.origin), str(self.product)], capture_output=True, check=True)
        (self.product / 'rules').mkdir()
        self.rules = self.product / 'rules/code-rules.md'
        self.rules.write_text('Rules version one.\n', encoding='utf-8')
        git(self.product, 'add', '.')
        git(self.product, 'commit', '--quiet', '-m', 'v1')
        git(self.product, 'push', '--quiet', 'origin', 'HEAD')
        self.vault = self.base / 'vault'
        (self.vault / 'projects/demo').mkdir(parents=True)
        (self.vault / 'vault.toml').write_text('schema_version = 1\n', encoding='utf-8')
        (self.vault / 'projects/demo/demo.md').write_text('---\ntitle: Demo\n---\nMy card.\n', encoding='utf-8')
        self.home = self.base / 'home'
        (self.home / '.claude').mkdir(parents=True)
        self.claude = self.home / '.claude/CLAUDE.md'
        self.claude.write_text('# My own rules\nBe kind.\n', encoding='utf-8')
        self.state = self.vault / '.local/install'
        self.spec = self.vault / 'install.toml'
        self.spec.write_text(f'''schema_version = 1
[[item]]
id = "code-rules"
kind = "block"
target = {json.dumps(str(self.claude))}
source = {json.dumps(str(self.rules))}
''', encoding='utf-8')

    def install(self, *args):
        return subprocess.run([sys.executable, '-B', str(INSTALL), *map(str, args)], capture_output=True, text=True)

    def preview(self):
        result = self.install('plan', self.spec)
        return result, json.loads(result.stdout)

    def apply(self):
        plan = self.preview()[1]
        return self.install('apply', self.spec, '--state', self.state, '--plan-hash', plan['plan_hash'])

    def vault_digest(self):
        return {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(self.vault.rglob('*')) if path.is_file() and '.local' not in path.parts}

    def publish_update(self, text):
        other = self.base / 'maintainer'
        subprocess.run(['git', 'clone', '--quiet', str(self.origin), str(other)], capture_output=True, check=True)
        (other / 'rules/code-rules.md').write_text(text, encoding='utf-8')
        git(other, 'commit', '--quiet', '-am', 'v2')
        git(other, 'push', '--quiet', 'origin', 'HEAD')

    def test_product_update_refreshes_the_installed_copy_and_leaves_user_data_alone(self):
        self.assertEqual(self.apply().returncode, 0)
        installed = self.claude.read_text(encoding='utf-8')
        self.assertIn('Rules version one.', installed)
        notes = self.vault_digest()

        self.assertEqual(self.preview()[1]['steps'][0]['action'], 'unchanged')
        self.publish_update('Rules version two.\n')
        self.assertEqual(self.preview()[1]['steps'][0]['action'], 'unchanged', 'a fetch alone must not change the plan')
        git(self.product, 'pull', '--quiet', '--ff-only')
        self.assertEqual(self.preview()[1]['steps'][0]['action'], 'replace_block')
        self.assertEqual(self.claude.read_text(encoding='utf-8'), installed, 'previewing writes nothing')

        self.assertEqual(self.apply().returncode, 0)
        updated = self.claude.read_text(encoding='utf-8')
        self.assertIn('Rules version two.', updated)
        self.assertNotIn('version one', updated)
        self.assertTrue(updated.startswith('# My own rules\nBe kind.\n'))
        self.assertEqual(self.vault_digest(), notes)

        self.assertEqual(self.install('rollback', '--state', self.state).returncode, 0)
        self.assertEqual(self.claude.read_text(encoding='utf-8'), installed)
        self.assertEqual(self.vault_digest(), notes)
        self.assertEqual(self.install('rollback', '--state', self.state).returncode, 0)
        self.assertEqual(self.claude.read_text(encoding='utf-8'), '# My own rules\nBe kind.\n')
        self.assertEqual(self.vault_digest(), notes)

    def test_hand_edited_block_stops_the_update_with_nothing_written(self):
        self.assertEqual(self.apply().returncode, 0)
        edited = self.claude.read_text(encoding='utf-8').replace('version one', 'version ONE')
        self.claude.write_text(edited, encoding='utf-8')
        self.publish_update('Rules version two.\n')
        git(self.product, 'pull', '--quiet', '--ff-only')
        result, plan = self.preview()
        self.assertEqual((result.returncode, plan['steps'][0]['action']), (1, 'refuse'))
        self.assertEqual(self.apply().returncode, 1)
        self.assertEqual(self.claude.read_text(encoding='utf-8'), edited)

    def test_apply_after_the_target_changed_since_the_preview_is_refused(self):
        plan_hash = self.preview()[1]['plan_hash']
        self.claude.write_text(self.claude.read_text(encoding='utf-8') + 'Added meanwhile.\n', encoding='utf-8')
        result = self.install('apply', self.spec, '--state', self.state, '--plan-hash', plan_hash)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('uzime-brain', self.claude.read_text(encoding='utf-8'))


class VaultIsIgnoredTests(unittest.TestCase):
    def test_user_data_paths_are_ignored_by_git_but_the_readme_is_not(self):
        if not (ROOT / '.git').exists():
            self.skipTest('not a Git checkout')
        for path in ('vault/vault.toml', 'vault/Me.local.md', 'vault/projects/demo/demo.md', 'vault/.local/install/ledger.json'):
            with self.subTest(path=path):
                result = subprocess.run(['git', '-C', str(ROOT), 'check-ignore', '-q', path])
                self.assertEqual(result.returncode, 0, path)
        self.assertNotEqual(subprocess.run(['git', '-C', str(ROOT), 'check-ignore', '-q', 'vault/README.md']).returncode, 0)


if __name__ == '__main__':
    unittest.main()
