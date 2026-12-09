import datetime
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'core/scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import config as config_mod  # noqa: E402
import refresh as refresh_mod  # noqa: E402
import sources as sources_mod  # noqa: E402

REFRESH = ROOT / 'core/scripts/refresh.py'
SOURCES = ROOT / 'core/scripts/sources.py'

BODY = '# Flow\n\nRequest handled in alpha.txt.\n\n## Other\n\nUnrelated section.\n'


class RefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tpl_temp = tempfile.TemporaryDirectory()
        tpl_root = Path(cls._tpl_temp.name).resolve()
        cls._tpl_repo = tpl_root / 'source'
        cls._tpl_repo.mkdir()
        subprocess.run(['git', '-C', str(cls._tpl_repo), 'init', '--quiet', '--template='], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(cls._tpl_repo), 'config', 'user.name', 'Fixture'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(cls._tpl_repo), 'config', 'user.email', 'test@example.invalid'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(cls._tpl_repo), 'config', 'commit.gpgsign', 'false'], check=True, capture_output=True)
        (cls._tpl_repo / 'src').mkdir()
        for name in ('src/alpha.txt', 'src/beta.txt', 'other.txt'):
            (cls._tpl_repo / name).write_text(f'{name}\n', encoding='utf-8')
        subprocess.run(['git', '-C', str(cls._tpl_repo), 'add', '.'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(cls._tpl_repo), 'commit', '--quiet', '-m', 'fixture'], check=True, capture_output=True)
        cls._tpl_baseline = subprocess.run(
            ['git', '-C', str(cls._tpl_repo), 'rev-parse', 'HEAD'],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        cls._tpl_changed_repo = tpl_root / 'source_changed'
        shutil.copytree(cls._tpl_repo, cls._tpl_changed_repo)
        (cls._tpl_changed_repo / 'src/alpha.txt').write_text('changed\n', encoding='utf-8')
        subprocess.run(['git', '-C', str(cls._tpl_changed_repo), 'commit', '--quiet', '-am', 'change'], check=True, capture_output=True)
        for root_dir in (cls._tpl_repo, cls._tpl_changed_repo):
            for obj in (root_dir / '.git/objects').rglob('*'):
                if obj.is_file():
                    os.chmod(obj, stat.S_IWRITE | stat.S_IREAD)

    @classmethod
    def tearDownClass(cls):
        cls._tpl_temp.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo = self.base / 'source'
        shutil.copytree(self._tpl_repo, self.repo)
        self.baseline = self._tpl_baseline
        self.vault = self.base / 'vault'
        self.project = self.vault / 'projects/demo'
        (self.project / 'compiled').mkdir(parents=True)
        (self.project / 'notes').mkdir()
        self.config = self.vault / 'vault.toml'
        self.config.write_text('''schema_version = 1
[workspace]
project_root = ".."
[preferences]
reading_language = "en"
reply_language = "en"
time_zone = "UTC"
[repos.demo]
path = "source"
''', encoding='utf-8')
        self.note = self.project / 'compiled/Demo - Flow.md'
        self._clean_baseline_repo = True
        self._tl_cache = {}
        self.write_note()

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args], capture_output=True, text=True, check=True)

    def write_note(self, newline='\n', quote='', kind='compiled', extra=''):
        front = (f'---\ntitle: Demo - Flow\ntype: {kind}\nrepo: demo\nsource_paths: [src]\n'
                 f'source_commit: {quote}{self.baseline}{quote}\nverified_on: {quote}2026-11-01{quote}  \n{extra}---\n')
        text = (front + BODY).replace('\n', newline)
        self.note.write_bytes(text.encode('utf-8'))

    def change(self, name='src/alpha.txt', commit=True):
        if name == 'src/alpha.txt' and commit and self._clean_baseline_repo:
            shutil.copytree(self._tpl_changed_repo, self.repo, dirs_exist_ok=True)
            self._clean_baseline_repo = False
            return
        self._clean_baseline_repo = False
        (self.repo / name).write_text('changed\n', encoding='utf-8')
        if commit:
            self.git('commit', '--quiet', '-am', 'change')

    def run_refresh(self, *args, note=None, cli=False):
        target = note or self.note
        if cli:
            return subprocess.run([sys.executable, '-B', str(REFRESH), str(self.config), str(target), *map(str, args)],
                                  cwd=self.base, capture_output=True, text=True)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = refresh_mod.main([str(self.config), str(target), *map(str, args)])
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 2
        return types.SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr=err.getvalue())

    def digest(self):
        return hashlib.sha256(self.note.read_bytes()).hexdigest()

    def state(self):
        cfg = config_mod.load_config(self.config)
        res, _ = sources_mod.check_note(cfg, self.note, toplevel_cache=self._tl_cache)
        return res['state']

    def test_dry_run_reports_the_change_and_writes_nothing(self):
        self.change()
        before = self.digest()
        result = self.run_refresh('--inspected', 'src/alpha.txt', '--date', '2026-11-05')
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report['status'], report['applied']), ('would_refresh', False))
        self.assertEqual(report['verified_on'], {'from': '2026-11-01', 'to': '2026-11-05'})
        self.assertEqual(report['source_commit']['from'], self.baseline)
        self.assertEqual(self.digest(), before)
        self.assertEqual(self.state(), 'review_needed')

    def test_refresh_preserves_a_preexisting_temp_named_draft(self):
        self.change()
        sibling = self.note.with_name(self.note.name + '.tmp')
        sibling.write_text('My other draft', encoding='utf-8')
        result = self.run_refresh('--inspected', 'src/alpha.txt', '--apply')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sibling.read_text(encoding='utf-8'), 'My other draft')
        self.assertEqual(self.state(), 'no_tracked_source_change_detected')

    def test_apply_edits_only_the_two_fields_and_the_checker_confirms(self):
        self.change()
        new_head = self.git('rev-parse', 'HEAD').stdout.strip()
        original = self.note.read_text(encoding='utf-8')
        result = self.run_refresh('--inspected', 'src/alpha.txt', '--date', '2026-11-05', '--apply', cli=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'refreshed')
        expected = original.replace(self.baseline, new_head).replace('2026-11-01', '2026-11-05')
        self.assertEqual(self.note.read_text(encoding='utf-8'), expected)
        self.assertEqual(self.state(), 'no_tracked_source_change_detected')
        self.assertEqual(list(self.project.rglob('*.tmp')), [])

    def test_crlf_quotes_and_trailing_spaces_are_preserved(self):
        self.write_note(newline='\r\n', quote='"')
        self.change()
        self.assertEqual(self.run_refresh('--inspected', 'src/alpha.txt', '--apply').returncode, 0)
        data = self.note.read_bytes()
        self.assertNotIn(b'\n', data.replace(b'\r\n', b''))
        self.assertIn(b'verified_on: "', data)
        self.assertIn(b'"  \r\n', data)
        self.assertTrue(data.endswith(BODY.replace('\n', '\r\n').encode('utf-8')))

    def test_every_affected_path_must_be_listed_as_inspected(self):
        self.change('src/alpha.txt', commit=False)
        self.git('commit', '--quiet', '-am', 'a')
        (self.repo / 'src/beta.txt').write_text('changed\n', encoding='utf-8')
        self.git('commit', '--quiet', '-am', 'b')
        before = self.digest()
        result = self.run_refresh('--inspected', 'src/alpha.txt', '--apply')
        self.assertEqual(result.returncode, 1)
        self.assertIn('src/beta.txt', result.stderr)
        self.assertEqual(self.digest(), before)
        self.assertEqual(self.run_refresh('--inspected', 'src/alpha.txt', 'src/beta.txt', '--apply').returncode, 0)

    def test_working_tree_only_changes_are_refused(self):
        for committed in (False, True):
            with self.subTest(committed=committed):
                self.change(commit=committed)
                if committed:
                    (self.repo / 'src/alpha.txt').write_text('edited again\n', encoding='utf-8')
                before = self.digest()
                result = self.run_refresh('--inspected', 'src/alpha.txt', '--apply')
                self.assertEqual(result.returncode, 1)
                self.assertIn('working tree or index', result.stderr)
                self.assertEqual(self.digest(), before)
                self.git('checkout', '--', '.')
                self.git('reset', '--hard', self.baseline)

    def test_untracked_and_staged_changes_are_refused(self):
        (self.repo / 'src/new.txt').write_text('new\n', encoding='utf-8')
        self.assertEqual(self.run_refresh('--inspected', 'src/new.txt', '--apply').returncode, 1)
        (self.repo / 'src/new.txt').unlink()
        (self.repo / 'src/alpha.txt').write_text('staged\n', encoding='utf-8')
        self.git('add', 'src/alpha.txt')
        self.assertEqual(self.run_refresh('--inspected', 'src/alpha.txt', '--apply').returncode, 1)

    def test_unchanged_sources_need_no_refresh(self):
        before = self.digest()
        result = self.run_refresh('--inspected', 'src/alpha.txt', '--apply')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'nothing_to_refresh')
        self.assertEqual(self.digest(), before)

    def test_irrelevant_change_does_not_move_the_baseline(self):
        self.change('other.txt')
        before = self.digest()
        self.assertEqual(json.loads(self.run_refresh('--inspected', 'other.txt', '--apply').stdout)['status'], 'nothing_to_refresh')
        self.assertEqual(self.digest(), before)

    def test_written_notes_and_cannot_verify_notes_are_refused(self):
        self.write_note(kind='written')
        before = self.digest()
        result = self.run_refresh('--inspected', 'src/alpha.txt', '--apply')
        self.assertEqual(result.returncode, 1)
        self.assertIn('no source baseline', result.stderr)
        self.assertEqual(self.digest(), before)
        self.write_note()
        self.note.write_text(self.note.read_text(encoding='utf-8').replace(self.baseline, 'f' * 40), encoding='utf-8')
        before = self.digest()
        result = self.run_refresh('--inspected', 'src/alpha.txt', '--apply')
        self.assertEqual(result.returncode, 1)
        self.assertIn('cannot establish the comparison', result.stderr)
        self.assertEqual(self.digest(), before)

    def test_unsafe_frontmatter_shape_is_refused_without_writing(self):
        self.write_note()
        text = self.note.read_text(encoding='utf-8').replace('verified_on: 2026-11-01', 'verified_on: >-\n  2026-11-01')
        self.note.write_text(text, encoding='utf-8')
        self.change()
        before = self.digest()
        result = self.run_refresh('--inspected', 'src/alpha.txt', '--apply')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.digest(), before)

    def test_bad_dates_and_missing_inspection_list_are_refused(self):
        self.change()
        for date in ('yesterday', '2999-01-01', '2026-13-40'):
            with self.subTest(date=date):
                result = self.run_refresh('--inspected', 'src/alpha.txt', '--date', date, '--apply')
                self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.run_refresh('--apply').returncode, 2)
        today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        report = json.loads(self.run_refresh('--inspected', 'src/alpha.txt').stdout)
        self.assertEqual(report['verified_on']['to'], today)

    def test_body_and_other_files_are_never_touched(self):
        self.change()
        other = self.project / 'notes/Demo - Idea.md'
        other.write_text('---\ntitle: Idea\ntype: written\nrepo: demo\n---\nMy words.\n', encoding='utf-8')
        idea = other.read_bytes()
        status = self.git('status', '--porcelain').stdout
        self.assertEqual(self.run_refresh('--inspected', 'src/alpha.txt', '--apply').returncode, 0)
        self.assertEqual(other.read_bytes(), idea)
        self.assertTrue(self.note.read_text(encoding='utf-8').endswith(BODY))
        self.assertEqual(self.git('status', '--porcelain').stdout, status)

    def test_failed_confirmation_restores_the_note(self):
        self.change()
        original = self.note.read_bytes()
        script = ROOT / 'core/scripts'
        runner = self.base / 'run.py'
        runner.write_text(f'''import sys
sys.path.insert(0, {str(script)!r})
import refresh, sources
real = refresh.check_note
calls = []
def fake(config, note):
    calls.append(1)
    result, skipped = real(config, note)
    if len(calls) > 1:
        result["state"] = "review_needed"
    return result, skipped
refresh.check_note = fake
sys.exit(refresh.main())
''', encoding='utf-8')
        result = subprocess.run([sys.executable, '-B', str(runner), str(self.config), str(self.note),
                                 '--inspected', 'src/alpha.txt', '--apply'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('restored', result.stderr)
        self.assertEqual(self.note.read_bytes(), original)


class UpdateSkillContractTests(unittest.TestCase):
    folder = ROOT / 'core/skills/update-project-note'

    def test_skill_metadata_and_implicit_policy_parse(self):
        fields = yaml.safe_load((self.folder / 'SKILL.md').read_text(encoding='utf-8').split('---', 2)[1])
        self.assertEqual(fields['name'], self.folder.name)
        self.assertTrue(fields['description'])
        policy = yaml.safe_load((self.folder / 'agents/openai.yaml').read_text(encoding='utf-8'))
        self.assertIs(policy['policy']['allow_implicit_invocation'], True)

    def test_repository_entry_routes_to_the_skill_and_the_only_baseline_tool(self):
        entry = (ROOT / 'AGENTS.md').read_text(encoding='utf-8')
        self.assertIn('core/skills/update-project-note/SKILL.md', entry)
        self.assertIn('core/scripts/refresh.py', entry)

    def test_skill_keeps_its_approval_and_working_tree_boundaries(self):
        text = (self.folder / 'SKILL.md').read_text(encoding='utf-8')
        for phrase in ('Never edit a written note', 'not approval of the draft', 'commit, stash or discard',
                       '`--inspected`', 'only after the inspection is complete'):
            self.assertIn(phrase, text)


if __name__ == '__main__':
    unittest.main()
