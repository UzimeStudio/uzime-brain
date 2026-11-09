import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'core/scripts/config.py'
TOML = '''schema_version = 1

[workspace]
project_root = "projects"

[preferences]
reading_language = "en"
reply_language = "tr"
time_zone = "Europe/Istanbul"

[repos]
'''


def identity(reading='en', reply='tr', zone='Europe/Istanbul'):
    return (f'# Local identity\n\n- Name: Ada\n- Reading language: {reading}\n- Reply language: {reply}\n'
            f'- Time zone: {zone}\n- Working preferences:\n  - Short answers\n')


class IdentityConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.vault = Path(self.temp.name).resolve()
        self.config = self.vault / 'vault.toml'
        self.config.write_text(TOML, encoding='utf-8')
        self.me = self.vault / 'Me.local.md'

    def run_config(self):
        result = subprocess.run([sys.executable, '-B', str(CONFIG), str(self.config)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout), result.stderr

    def test_matching_files_leave_the_output_unchanged(self):
        self.me.write_text(identity(), encoding='utf-8')
        report, stderr = self.run_config()
        self.assertEqual(report, {'status': 'valid', 'repositories': 0})
        self.assertEqual(stderr, '')

    def test_missing_identity_file_is_fine(self):
        report, stderr = self.run_config()
        self.assertEqual(report, {'status': 'valid', 'repositories': 0})
        self.assertEqual(stderr, '')

    def test_each_disagreement_is_reported_and_exit_stays_zero(self):
        self.me.write_text(identity(reading='tr', reply='en', zone='UTC'), encoding='utf-8')
        report, stderr = self.run_config()
        self.assertEqual(report['status'], 'valid')
        self.assertEqual(len(report['warnings']), 3)
        for label in ('Reading language', 'Reply language', 'Time zone'):
            self.assertTrue(any(w.startswith(label) for w in report['warnings']), label)
        self.assertEqual(stderr.count('Warning:'), 3)

    def test_unfilled_lines_and_letter_case_are_not_disagreements(self):
        self.me.write_text(identity(reading='', reply='TR', zone='europe/istanbul'), encoding='utf-8')
        report, _ = self.run_config()
        self.assertNotIn('warnings', report)

    def test_windows_line_endings_and_trailing_spaces_are_accepted(self):
        self.me.write_bytes(identity(reply='tr  ').replace('\n', '\r\n').encode('utf-8'))
        report, _ = self.run_config()
        self.assertNotIn('warnings', report)

    def test_unreadable_identity_file_is_ignored(self):
        self.me.write_bytes(b'\xff\xfe\x00 not utf-8 \xff')
        report, _ = self.run_config()
        self.assertEqual(report['status'], 'valid')

    def test_the_check_changes_nothing(self):
        self.me.write_text(identity(reading='de'), encoding='utf-8')
        before = {p.name: p.read_bytes() for p in self.vault.iterdir()}
        self.run_config()
        self.assertEqual({p.name: p.read_bytes() for p in self.vault.iterdir()}, before)

    def test_a_disagreement_never_makes_the_configuration_invalid(self):
        sys.path.insert(0, str(ROOT / 'core/scripts'))
        import config
        self.me.write_text(identity(reading='de'), encoding='utf-8')
        self.assertEqual(config.load_config(self.config)['preferences']['reading_language'], 'en')

    def test_template_and_docs_tell_the_user_to_keep_them_equal(self):
        template = (ROOT / 'core/templates/Me.local.md').read_bytes().decode()
        self.assertIn('Keep them equal', template)
        docs = (ROOT / 'core/configuration.md').read_bytes().decode()
        self.assertIn('`warnings`', docs)
        self.assertIn('exit status `0`', docs)


if __name__ == '__main__':
    unittest.main()
