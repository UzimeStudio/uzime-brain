import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _platform import skip_without_symlinks  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'core/scripts/demo.py'


class RunnableDemoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.target = self.base / 'sandbox with spaces'

    def create(self, target=None, env=None):
        return subprocess.run([sys.executable, '-B', str(SCRIPT), str(target or self.target)],
                              cwd=self.base, env=env, capture_output=True, text=True)

    def test_complete_demo_uses_own_git_evidence_and_preserves_product_fixture(self):
        original = (ROOT / 'examples/vault/projects/demo/compiled/Demo - Overview.md').read_bytes()
        result = self.create()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(Path(report['repository']), self.target / 'repos/demo')
        self.assertEqual(report['checks']['repo_map_and_links']['findings'], [])
        self.assertEqual(report['checks']['vault_links']['findings'], [])
        evidence = report['checks']['sources']['results'][0]
        self.assertEqual(evidence['state'], 'no_tracked_source_change_detected')
        actual = subprocess.check_output(['git', '-C', report['repository'], 'rev-parse', 'HEAD'], text=True).strip()
        self.assertEqual(evidence['source_commit'], actual)
        note = yaml.safe_load(Path(report['note']).read_text(encoding='utf-8').split('---', 2)[1])
        self.assertEqual(note['source_commit'], actual)
        self.assertTrue(note['verified_on'])
        self.assertEqual((ROOT / 'examples/vault/projects/demo/compiled/Demo - Overview.md').read_bytes(), original)
        self.assertEqual((self.target / 'vault/projects/demo/notes/Demo - Idea.md').read_bytes(),
                         (ROOT / 'examples/vault/projects/demo/notes/Demo - Idea.md').read_bytes())

    def test_existing_destination_refused_without_mutation(self):
        self.target.mkdir()
        keep = self.target / 'keep.txt'
        keep.write_text('user content')
        result = self.create()
        self.assertEqual(result.returncode, 2)
        self.assertEqual(keep.read_text(), 'user content')
        self.assertEqual(list(self.target.iterdir()), [keep])

    def test_repeated_run_does_not_reset_source_or_reseal_note(self):
        first = self.create()
        self.assertEqual(first.returncode, 0, first.stderr)
        report = json.loads(first.stdout)
        app = Path(report['repository']) / 'app.py'
        app.write_text(app.read_text(encoding='utf-8') + '\n', encoding='utf-8')
        note = Path(report['note'])
        before = note.read_bytes()
        repeated = self.create()
        self.assertEqual(repeated.returncode, 2)
        check = subprocess.run([sys.executable, '-B', str(ROOT / 'core/scripts/sources.py'), report['config'], report['note']],
                               capture_output=True, text=True)
        self.assertEqual(check.returncode, 1, check.stderr)
        self.assertEqual(json.loads(check.stdout)['results'][0]['state'], 'review_needed')
        self.assertEqual(note.read_bytes(), before)
        self.assertTrue(app.read_text(encoding='utf-8').endswith('\n\n'))

    def test_output_inside_product_checkout_refused(self):
        target = ROOT / ('.demo-' + self.base.name)
        result = self.create(target)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(target.exists())

    def test_user_signing_and_line_ending_settings_do_not_break_sandbox(self):
        config = self.base / 'gitconfig'
        config.write_text('[commit]\n gpgsign = true\n[core]\n autocrlf = true\n', encoding='utf-8')
        env = dict(os.environ, GIT_CONFIG_GLOBAL=str(config), GIT_CONFIG_NOSYSTEM='1')
        result = self.create(env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(config.read_text(encoding='utf-8'), '[commit]\n gpgsign = true\n[core]\n autocrlf = true\n')

    @skip_without_symlinks
    def test_dangling_symlink_destination_is_not_followed(self):
        elsewhere = self.base / 'absent'
        self.target.symlink_to(elsewhere, target_is_directory=True)
        result = self.create()
        self.assertEqual(result.returncode, 2)
        self.assertTrue(self.target.is_symlink())
        self.assertFalse(elsewhere.exists())


if __name__ == '__main__':
    unittest.main()
