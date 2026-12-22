import datetime
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _platform import skip_without_symlinks  # noqa: E402
sys.path.insert(0, str(ROOT / 'core/scripts'))
SPEC = importlib.util.spec_from_file_location('sources', ROOT / 'core/scripts/sources.py')
SOURCES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SOURCES)


class SourceChangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tpl_temp = tempfile.TemporaryDirectory()
        cls._tpl_repo = Path(cls._tpl_temp.name).resolve() / 'source repository'
        cls._tpl_repo.mkdir()
        subprocess.run(['git', '-C', str(cls._tpl_repo), 'init', '--quiet', '--template='], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(cls._tpl_repo), 'config', 'user.name', 'Fixture'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(cls._tpl_repo), 'config', 'user.email', 'test@example.invalid'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(cls._tpl_repo), 'config', 'commit.gpgsign', 'false'], check=True, capture_output=True)
        (cls._tpl_repo / 'src').mkdir()
        (cls._tpl_repo / 'src/entry.txt').write_text('original\n', encoding='utf-8')
        (cls._tpl_repo / 'other.txt').write_text('other\n', encoding='utf-8')
        subprocess.run(['git', '-C', str(cls._tpl_repo), 'add', '.'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(cls._tpl_repo), 'commit', '--quiet', '-m', 'baseline'], check=True, capture_output=True)
        cls._tpl_baseline = subprocess.run(
            ['git', '-C', str(cls._tpl_repo), 'rev-parse', 'HEAD'],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        for obj in (cls._tpl_repo / '.git/objects').rglob('*'):
            if obj.is_file():
                os.chmod(obj, stat.S_IWRITE | stat.S_IREAD)

    @classmethod
    def tearDownClass(cls):
        cls._tpl_temp.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo = self.base / 'source repository'
        shutil.copytree(self._tpl_repo, self.repo)
        self.file = self.repo / 'src/entry.txt'
        self.baseline = self._tpl_baseline
        self.note = self.base / 'note.md'
        self.metadata = {'title': 'Fixture', 'type': 'compiled', 'repo': 'demo', 'source_paths': ['src'],
                         'source_commit': self.baseline, 'verified_on': '2026-11-04'}
        self.config = {'repos': {'demo': self.repo}}
        self._tl_cache = {}
        self.config_path = self.base / 'vault.toml'
        self.config_path.write_text('''schema_version = 1
[workspace]
project_root = "."
[preferences]
reading_language = "en"
reply_language = "en"
time_zone = "UTC"
[repos.demo]
path = "source repository"
''', encoding='utf-8')

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args], check=True, capture_output=True, text=True)

    def commit(self, title):
        self.git('add', '.')
        self.git('commit', '-m', title)

    def check(self, **metadata):
        import yaml
        self.note.write_text('---\n' + yaml.safe_dump(self.metadata | metadata) + '---\nDo not rewrite.\n', encoding='utf-8')
        result, skipped = SOURCES.check_note(self.config, self.note, toplevel_cache=self._tl_cache)
        self.assertIsNone(skipped)
        return result

    def assert_change(self, kind, path='src/entry.txt'):
        result = self.check()
        self.assertEqual(result['state'], 'review_needed', result)
        record = next(item for item in result['affected_paths'] if item['path'] == path)
        self.assertIn(kind, record['changes'])

    def test_unchanged_and_unrelated_changes(self):
        self.assertEqual(self.check()['state'], 'no_tracked_source_change_detected')
        (self.repo / 'other.txt').write_text('changed\n')
        self.commit('unrelated')
        (self.repo / 'outside.txt').write_text('untracked outside scope')
        self.assertEqual(self.check()['state'], 'no_tracked_source_change_detected')

    def test_committed_change_and_revert_still_prompt_review(self):
        self.file.write_text('change\n')
        self.commit('change')
        self.assert_change('committed')
        self.file.write_text('original\n')
        self.commit('revert')
        self.assert_change('committed')

    def test_unstaged_formatting_change_is_signal_not_semantic_verdict(self):
        self.file.write_text(' original\n')
        self.assert_change('unstaged')

    def test_staged_and_unstaged_cannot_cancel_each_other(self):
        self.file.write_text('staged change\n')
        self.git('add', '.')
        self.file.write_text('original\n')
        result = self.check()
        self.assertEqual(result['affected_paths'][0]['changes'], ['staged', 'unstaged'])

    def test_relevant_untracked_change(self):
        (self.repo / 'src/new file.txt').write_text('new')
        self.assert_change('untracked', 'src/new file.txt')

    def test_move_and_delete_keep_original_path(self):
        self.git('mv', 'src/entry.txt', 'moved.txt')
        self.assert_change('staged')
        self.commit('move outside scope')
        self.assert_change('committed')

    def test_unstaged_deletion(self):
        self.file.unlink()
        self.assert_change('unstaged')

    def test_missing_baseline_and_bad_date_cannot_verify(self):
        for values in ({'source_commit': None}, {'verified_on': None}, {'source_commit': 'HEAD'},
                       {'source_commit': 'a' * 40}, {'source_commit': datetime.date(2026, 1, 1)},
                       {'verified_on': '2026-02-30'}, {'verified_on': '20261104'}):
            with self.subTest(values=values):
                result = self.check(**values)
                self.assertEqual(result['state'], 'cannot_verify')
                json.dumps(result)

    def test_missing_repository_and_unknown_id(self):
        self.assertEqual(self.check(repo='unknown')['state'], 'cannot_verify')
        self.config['repos']['demo'] = self.base / 'absent'
        self.assertEqual(self.check()['state'], 'cannot_verify')

    def test_non_ancestor_baseline_cannot_verify(self):
        self.git('checkout', '--orphan', 'unrelated')
        self.file.write_text('new history')
        self.commit('unrelated root')
        self.assertEqual(self.check()['state'], 'cannot_verify')

    def test_unsafe_and_nonexistent_scopes(self):
        for scope in ('../outside', '/tmp', 'C:/outside', 'src/*.txt', 'src\\entry.txt', '.git', 'absent'):
            with self.subTest(scope=scope):
                self.assertEqual(self.check(source_paths=[scope])['state'], 'cannot_verify')
        for paths in ([], 'src', [None]):
            self.assertEqual(self.check(source_paths=paths)['state'], 'cannot_verify')

    def test_literal_path_does_not_use_git_pathspec_magic(self):
        name = ':literal.txt'
        if os.name == 'nt':
            name = 'literal space.txt'
        (self.repo / name).write_text('new')
        result = self.check(source_paths=[name])
        self.assertEqual(result['state'], 'review_needed', result)
        self.assertEqual(result['affected_paths'][0]['path'], name)

    def test_ignored_declared_source_cannot_be_called_clean(self):
        (self.repo / '.gitignore').write_text('src/private.txt\n')
        (self.repo / 'src/private.txt').write_text('ignored')
        self.assertEqual(self.check()['state'], 'cannot_verify')

    def test_assume_unchanged_and_sparse_flags_cannot_hide_changes(self):
        for flag, undo in (('--assume-unchanged', '--no-assume-unchanged'), ('--skip-worktree', '--no-skip-worktree')):
            self.git('update-index', flag, 'src/entry.txt')
            self.assertEqual(self.check()['state'], 'cannot_verify')
            self.git('update-index', undo, 'src/entry.txt')

    def test_written_and_navigation_notes_skipped(self):
        import yaml
        for data in ({'type': 'written', 'repo': 'demo'}, {'type': 'project', 'source_paths': [], 'source_commit': None, 'verified_on': None}):
            self.note.write_text('---\n' + yaml.safe_dump(data) + '---\n')
            result, skipped = SOURCES.check_note(self.config, self.note)
            self.assertIsNone(result)
            self.assertTrue(skipped['reason'])

    def test_project_source_claims_are_checked(self):
        self.file.write_text('change')
        self.assertEqual(self.check(type='project')['state'], 'review_needed')

    def test_no_cache_based_only_on_head(self):
        self.assertEqual(self.check()['state'], 'no_tracked_source_change_detected')
        self.file.write_text('change')
        self.assert_change('unstaged')
        self.file.write_text('original\n')
        self.assertEqual(self.check()['state'], 'no_tracked_source_change_detected')

    def test_empty_directory_not_source_evidence(self):
        (self.repo / 'empty').mkdir()
        self.assertEqual(self.check(source_paths=['empty'])['state'], 'cannot_verify')

    @skip_without_symlinks
    def test_symlink_scope_cannot_hide_external_changes(self):
        outside = self.base / 'external.txt'
        outside.write_text('external')
        (self.repo / 'src/link').symlink_to(outside)
        self.assertEqual(self.check()['state'], 'cannot_verify')
        self.assertEqual(self.check(source_paths=['src/link'])['state'], 'cannot_verify')

    def test_submodule_scope_requires_explicit_support(self):
        self.git('update-index', '--add', '--cacheinfo', '160000,' + self.baseline + ',src/submodule')
        self.assertEqual(self.check()['state'], 'cannot_verify')

    def test_duplicate_frontmatter_is_not_silently_overridden(self):
        self.note.write_text('---\nrepo: demo\nrepo: elsewhere\n---\n')
        result, _ = SOURCES.check_note(self.config, self.note)
        self.assertEqual(result['state'], 'cannot_verify')
        self.assertIn('unique', result['reasons'][0])

    def test_access_failures_and_timeouts_are_unverifiable(self):
        for failure in (OSError('access denied'), subprocess.TimeoutExpired('git', 20)):
            with self.subTest(failure=str(failure)), patch.object(SOURCES, 'git', side_effect=failure):
                result = self.check()
                self.assertEqual(result['state'], 'cannot_verify')
                self.assertTrue(result['reasons'])

    def test_merge_history_retains_changed_source_paths(self):
        branch = self.git('branch', '--show-current').stdout.strip()
        self.git('checkout', '-b', 'feature')
        self.file.write_text('feature change')
        self.commit('feature source')
        self.git('checkout', branch)
        (self.repo / 'other.txt').write_text('main change')
        self.commit('unrelated main change')
        self.git('merge', '--no-ff', 'feature', '-m', 'merge feature')
        self.assert_change('committed')

    def test_cli_is_read_only_and_handles_selected_notes_independently(self):
        self.check()
        before = {p.relative_to(self.base): p.read_bytes() for p in self.base.rglob('*') if p.is_file()}
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'core/scripts/sources.py'), str(self.config_path), str(self.note), str(self.base / 'missing.md')], capture_output=True, text=True, cwd=self.base)
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual([item['state'] for item in report['results']], ['no_tracked_source_change_detected', 'cannot_verify'])
        self.assertIn('checked_at', report)
        after = {p.relative_to(self.base): p.read_bytes() for p in self.base.rglob('*') if p.is_file()}
        self.assertEqual(before, after)


if __name__ == '__main__':
    unittest.main()
