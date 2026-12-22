import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
MEASUREMENT = ROOT / 'measurement'
sys.path.insert(0, str(MEASUREMENT))

import fixture  # noqa: E402


def digest(folder):
    return {str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(folder.rglob('*')) if path.is_file() and '__pycache__' not in path.parts}


def scope(note):
    text = (MEASUREMENT / 'vault/projects/shelf/compiled' / note).read_bytes().decode('utf-8').replace('\r\n', '\n')
    return yaml.safe_load(text.split('---', 2)[1])['source_paths']


class FixtureShapeTests(unittest.TestCase):
    def test_about_eight_source_files_one_setting_file_outside_every_note(self):
        sources = sorted(path.relative_to(MEASUREMENT / 'repo').as_posix() for path in (MEASUREMENT / 'repo').rglob('*.py'))
        self.assertEqual(len(sources), 8, sources)
        self.assertIn('settings.py', sources)
        for note in fixture.COMPILED:
            self.assertNotIn('settings.py', scope(note), note)

    def test_every_listed_source_exists(self):
        for note in fixture.COMPILED:
            for entry in scope(note):
                self.assertTrue((MEASUREMENT / 'repo' / entry).exists(), f'{note}: {entry}')

    def test_flows_cross_files(self):
        checkout = scope('Shelf - Checkout flow.md')
        returns = scope('Shelf - Returns and fees.md')
        self.assertGreaterEqual(len(set(checkout) - {'shelf/cli.py'}), 3)
        self.assertGreaterEqual(len(set(returns) - {'shelf/cli.py'}), 3)
        self.assertEqual(set(checkout) & {'shelf/fees.py', 'shelf/returns.py'}, set())

    def test_cases_cover_every_change_and_use_known_labels(self):
        cases = fixture.load_cases()['cases']
        self.assertEqual({case['change'] for case in cases}, set(fixture.CHANGES))
        self.assertEqual(len({case['id'] for case in cases}), len(cases))
        states = {'no_tracked_source_change_detected', 'review_needed', 'cannot_verify'}
        for case in cases:
            self.assertEqual(set(case['labels']), set(fixture.NOTE_IDS), case['id'])
            for label in case['labels'].values():
                self.assertIn(label['expected_state'], states)
                self.assertIn(label['true_impact'], {'yes', 'none', 'unknown'})
                self.assertEqual(label['true_impact'] == 'unknown', label['expected_state'] == 'cannot_verify')


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()

    def test_build_makes_an_independent_repository_and_checks_the_scenario(self):
        sandbox = fixture.build(self.base / 'fx')
        repo = sandbox['repo']
        self.assertEqual(repo.head(), sandbox['baseline'])
        self.assertEqual(repo.git('status', '--porcelain').strip(), '')
        self.assertEqual(Path(repo.git('rev-parse', '--show-toplevel').strip()).resolve(), repo.path.resolve())
        for path in sandbox['notes'].values():
            text = path.read_bytes().decode('utf-8')
            self.assertIn(sandbox['baseline'], text)

    def test_destination_must_be_new_and_outside_the_product(self):
        (self.base / 'taken').mkdir()
        with self.assertRaises(ValueError):
            fixture.build(self.base / 'taken')
        with self.assertRaises(ValueError):
            fixture.build(ROOT / 'measurement-sandbox-should-not-exist')
        self.assertFalse((ROOT / 'measurement-sandbox-should-not-exist').exists())

    def test_read_only_git_objects_can_be_removed(self):
        """Windows refuses to delete read-only files; the repo_missing case must clear the flag first."""
        locked = self.base / 'locked.bin'
        locked.write_bytes(b'x')
        os.chmod(locked, stat.S_IREAD)
        fixture._make_writable_and_retry(os.unlink, str(locked), PermissionError())
        self.assertFalse(locked.exists())

    def test_repo_missing_case_removes_a_real_repository(self):
        sandbox = fixture.build_case(self.base / 'gone', 'D14')
        self.assertFalse(sandbox['repo'].path.exists())

    def test_unknown_case_is_refused(self):
        with self.assertRaises(ValueError):
            fixture.build_case(self.base / 'fx', 'D99')

    def test_cli_applies_a_case(self):
        result = subprocess.run([sys.executable, '-B', str(MEASUREMENT / 'fixture.py'), str(self.base / 'cli'), '--case', 'D05'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        info = json.loads(result.stdout)
        status = subprocess.run(['git', '-C', info['repository'], 'status', '--porcelain'], capture_output=True, text=True).stdout
        self.assertIn('shelf/loans.py', status)


class DetectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = digest(MEASUREMENT / 'repo'), digest(MEASUREMENT / 'vault')
        cls.result = subprocess.run([sys.executable, '-B', str(MEASUREMENT / 'detect.py')], capture_output=True, text=True)
        cls.report = json.loads(cls.result.stdout) if cls.result.stdout else {'rows': [], 'summary': {}}

    def test_checker_matches_every_written_label(self):
        wrong = [f'{r["case"]}/{r["note"]}: expected {r["expected_state"]}, got {r["actual_state"]} ({r["reasons"]})'
                 for r in self.report['rows'] if r['actual_state'] != r['expected_state']]
        self.assertEqual(wrong, [], self.result.stderr)
        self.assertEqual(self.result.returncode, 0, self.result.stderr)
        self.assertEqual(self.report['summary']['rows'], 3 * len(fixture.load_cases()['cases']))

    def test_the_designed_limits_are_measured_not_hidden(self):
        rows = {(r['case'], r['note']): r for r in self.report['rows']}
        for key in (('D11', 'checkout'), ('D12', 'returns')):
            self.assertEqual(rows[key]['actual_state'], 'no_tracked_source_change_detected')
            self.assertEqual(rows[key]['true_impact'], 'yes')
        for key in (('D03', 'checkout'), ('D08', 'checkout')):
            self.assertEqual(rows[key]['actual_state'], 'review_needed')
            self.assertEqual(rows[key]['true_impact'], 'none')
        self.assertEqual(self.report['summary']['misses'], 2)

    def test_each_change_kind_reports_its_path(self):
        rows = {(r['case'], r['note']): r for r in self.report['rows']}
        self.assertTrue(any('unstaged' in path for path in rows[('D05', 'checkout')]['affected_paths']))
        self.assertTrue(any('staged' in path and 'unstaged' not in path for path in rows[('D06', 'checkout')]['affected_paths']))
        self.assertTrue(any('untracked' in path and 'audit.py' in path for path in rows[('D07', 'overview')]['affected_paths']))

    def test_run_never_modifies_the_committed_fixture(self):
        self.assertEqual((digest(MEASUREMENT / 'repo'), digest(MEASUREMENT / 'vault')), self.before)

    def test_single_case_selection(self):
        result = subprocess.run([sys.executable, '-B', str(MEASUREMENT / 'detect.py'), '--case', 'D11'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({row['case'] for row in json.loads(result.stdout)['rows']}, {'D11'})
        unknown = subprocess.run([sys.executable, '-B', str(MEASUREMENT / 'detect.py'), '--case', 'D99'], capture_output=True, text=True)
        self.assertEqual(unknown.returncode, 2)

    def test_non_ascii_temp_with_pythonutf8_disabled_and_cp1252(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            turkish_tmp = base / 'Çağrı-Şirket-İğne'
            turkish_tmp.mkdir()
            fake_home = base / 'isolated-home'
            fake_home.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith('UZIME_BRAIN_')}
            env.update(
                {
                    'HOME': str(fake_home),
                    'USERPROFILE': str(fake_home),
                    'TEMP': str(turkish_tmp),
                    'TMP': str(turkish_tmp),
                    'TMPDIR': str(turkish_tmp),
                    'PYTHONUTF8': '0',
                    'PYTHONIOENCODING': 'cp1252',
                }
            )
            detect_res = subprocess.run(
                [sys.executable, '-B', str(MEASUREMENT / 'detect.py'), '--case', 'D01'],
                env=env,
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
            )
            self.assertEqual(detect_res.returncode, 0, detect_res.stderr)
            report = json.loads(detect_res.stdout)
            self.assertEqual({row['case'] for row in report['rows']}, {'D01'})
            self.assertEqual(report['summary']['disagree'], 0)

            fx_dest = turkish_tmp / 'fx-Çağrı'
            fx_res = subprocess.run(
                [sys.executable, '-B', str(MEASUREMENT / 'fixture.py'), str(fx_dest), '--case', 'D01'],
                env=env,
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
            )
            self.assertEqual(fx_res.returncode, 0, fx_res.stderr)
            self.assertIn('Çağrı-Şirket-İğne', json.loads(fx_res.stdout)['root'])


if __name__ == '__main__':
    unittest.main()
