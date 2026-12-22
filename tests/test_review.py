import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _platform import skip_without_symlinks  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / 'core/scripts/review.py'
LINKS = ROOT / 'core/scripts/links.py'


class PendingReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo = self.base / 'source'
        self.repo.mkdir()
        self.git('init', '--quiet')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'test@example.invalid')
        for name in ('alpha.txt', 'beta.txt', 'gamma.txt'):
            (self.repo / name).write_text(f'{name}\n', encoding='utf-8')
        self.git('add', '.')
        self.git('commit', '--quiet', '-m', 'fixture')
        self.baseline = self.git('rev-parse', 'HEAD').stdout.strip()
        self.vault = self.base / 'vault'
        self.projects = self.vault / 'projects'
        (self.projects / 'demo/compiled').mkdir(parents=True)
        (self.projects / 'demo/notes').mkdir()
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
        self.output = self.vault / 'Pending review.md'

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args], capture_output=True, text=True, check=True)

    def compiled(self, name, source, commit='baseline'):
        value = self.baseline if commit == 'baseline' else commit
        commit_line = 'null' if value is None else value
        verified = 'null' if value is None else '2026-11-01'
        path = self.projects / 'demo/compiled' / f'{name}.md'
        path.write_text(f'---\ntitle: {name}\ntype: compiled\nrepo: demo\nsource_paths: [{source}]\n'
                        f'source_commit: {commit_line}\nverified_on: {verified}\n---\nBody.\n', encoding='utf-8')
        return path

    def written(self, name, extra=''):
        path = self.projects / 'demo/notes' / f'{name}.md'
        path.write_text(f'---\ntitle: {name}\ntype: written\nrepo: demo\n{extra}---\nMy words.\n', encoding='utf-8')
        return path

    def run_review(self, *args):
        arguments = args or (self.config, self.projects, self.output)
        return subprocess.run([sys.executable, '-B', str(REVIEW), *map(str, arguments)],
                              cwd=self.base, capture_output=True, text=True, encoding='utf-8')

    def digest(self):
        files = sorted(self.projects.rglob('*.md')) + sorted(self.repo.rglob('*.txt'))
        return {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in files}

    def build_mixed_vault(self):
        self.compiled('Demo - Clean', 'alpha.txt')
        self.compiled('Demo - Changed', 'beta.txt')
        self.compiled('Demo - Unverified', 'gamma.txt', commit=None)
        self.written('Demo - Idea')
        self.written('Demo - Idea Turkish', 'language: tr\n')
        (self.projects / 'demo/demo.md').write_text(
            '---\ntitle: Demo\ntype: project\nrepo: demo\nsource_paths: []\nsource_commit: null\nverified_on: null\n---\nCard.\n',
            encoding='utf-8')
        (self.repo / 'beta.txt').write_text('changed\n', encoding='utf-8')
        self.git('commit', '--quiet', '-am', 'change beta')

    def test_report_lists_pending_notes_and_excludes_written_and_navigation(self):
        self.build_mixed_vault()
        result = self.run_review()
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual((summary['checked'], summary['skipped'], summary['review_needed'], summary['cannot_verify']),
                         (3, 3, 1, 1))
        text = self.output.read_text(encoding='utf-8')
        self.assertIn('Review needed: 1. Cannot verify: 1. No tracked-source change detected: 1. Skipped', text)
        self.assertIn('Demo - Changed', text)
        self.assertIn('Demo - Unverified', text)
        self.assertNotIn('Demo - Clean', text)
        self.assertNotIn('Demo - Idea', text)
        self.assertIn('`beta.txt` (committed)', text)
        self.assertIn('2026-11-01 at `' + self.baseline[:12] + '`', text)
        self.assertIn('| never |', text)

    def test_report_is_marked_as_a_snapshot_with_a_timestamp(self):
        self.build_mixed_vault()
        self.run_review()
        text = self.output.read_text(encoding='utf-8')
        stamp = re.search(r'^generated_at: (\S+)$', text, re.MULTILINE).group(1)
        self.assertRegex(stamp, r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        self.assertIn(f'Generated at {stamp}. This is a snapshot, not a live check', text)
        self.assertIn('does not verify, update or rewrite any note', text)

    def test_links_resolve_and_report_has_no_private_paths(self):
        self.build_mixed_vault()
        self.run_review()
        text = self.output.read_text(encoding='utf-8')
        self.assertIn('(projects/demo/compiled/Demo%20-%20Changed.md)', text)
        links = subprocess.run([sys.executable, '-B', str(LINKS), str(self.vault)], capture_output=True, text=True)
        self.assertEqual(links.returncode, 0, links.stdout + links.stderr)
        self.assertNotIn(str(self.base), text)

    def test_generation_changes_no_note_and_no_source(self):
        self.build_mixed_vault()
        before = self.digest()
        status = self.git('status', '--porcelain').stdout
        self.assertEqual(self.run_review().returncode, 0)
        self.assertEqual(self.digest(), before)
        self.assertEqual(self.git('status', '--porcelain').stdout, status)
        self.assertEqual(list(self.vault.glob('*.tmp')), [])

    def test_working_tree_edit_appears_without_a_new_commit(self):
        self.compiled('Demo - Clean', 'alpha.txt')
        self.run_review()
        self.assertIn('No note needs review', self.output.read_text(encoding='utf-8'))
        (self.repo / 'alpha.txt').write_text('edited\n', encoding='utf-8')
        self.run_review()
        text = self.output.read_text(encoding='utf-8')
        self.assertIn('Demo - Clean', text)
        self.assertIn('`alpha.txt` (unstaged)', text)

    def test_regeneration_replaces_only_a_previous_report(self):
        self.compiled('Demo - Changed', 'beta.txt')
        self.assertEqual(self.run_review().returncode, 0)
        (self.repo / 'beta.txt').write_text('changed\n', encoding='utf-8')
        self.git('commit', '--quiet', '-am', 'change')
        self.assertEqual(self.run_review().returncode, 0)
        self.assertIn('Demo - Changed', self.output.read_text(encoding='utf-8'))

    def test_report_preserves_a_preexisting_temp_named_draft(self):
        sibling = self.output.with_name(self.output.name + '.tmp')
        sibling.write_text('Unrelated report draft', encoding='utf-8')
        result = self.run_review()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sibling.read_text(encoding='utf-8'), 'Unrelated report draft')

    def test_existing_user_file_is_never_overwritten(self):
        self.output.write_text('# My own page\n', encoding='utf-8')
        result = self.run_review()
        self.assertEqual(result.returncode, 2)
        self.assertIn('not a previous pending-review report', result.stderr)
        self.assertEqual(self.output.read_text(encoding='utf-8'), '# My own page\n')

    def test_output_inside_project_folder_is_refused(self):
        result = self.run_review(self.config, self.projects, self.projects / 'demo/Pending review.md')
        self.assertEqual(result.returncode, 2)
        self.assertIn('outside the project-note folder', result.stderr)
        self.assertFalse((self.projects / 'demo/Pending review.md').exists())

    def test_missing_output_folder_and_bad_inputs_fail_without_writing(self):
        missing = self.vault / 'nowhere/Pending review.md'
        self.assertEqual(self.run_review(self.config, self.projects, missing).returncode, 2)
        self.assertEqual(self.run_review(self.config, self.vault / 'absent', self.output).returncode, 2)
        self.assertEqual(self.run_review(self.base / 'no.toml', self.projects, self.output).returncode, 2)
        self.assertFalse(self.output.exists())

    def test_unreachable_repository_is_reported_as_cannot_verify(self):
        self.compiled('Demo - Clean', 'alpha.txt')
        self.config.write_text(self.config.read_text(encoding='utf-8').replace('path = "source"', 'path = "gone"'),
                               encoding='utf-8')
        self.assertEqual(self.run_review().returncode, 0)
        text = self.output.read_text(encoding='utf-8')
        self.assertIn('cannot_verify', text)
        self.assertIn('Cannot verify: 1', text)

    def test_empty_project_folder_is_stated_not_called_clean(self):
        self.assertEqual(self.run_review().returncode, 0)
        text = self.output.read_text(encoding='utf-8')
        self.assertIn('No source-backed project notes were found', text)
        self.assertNotIn('No note needs review', text)

    def test_table_cells_survive_pipes_in_reasons(self):
        self.compiled('Demo - Odd', '"a|b.txt"')
        self.assertEqual(self.run_review().returncode, 0)
        rows = [line for line in self.output.read_text(encoding='utf-8').splitlines() if line.startswith('| [Demo - Odd]')]
        self.assertEqual(len(rows), 1)
        self.assertIn("a\\|b.txt", rows[0])
        self.assertEqual(len(re.split(r'(?<!\\)\|', rows[0])), 7)

    @skip_without_symlinks
    def test_symlinked_output_is_refused(self):
        target = self.base / 'elsewhere.md'
        target.write_text('---\ntype: pending-review\n---\n', encoding='utf-8')
        self.output.symlink_to(target)
        self.assertEqual(self.run_review().returncode, 2)
        self.assertEqual(target.read_text(encoding='utf-8'), '---\ntype: pending-review\n---\n')

    def test_sibling_wisdom_and_scheduled_review_due_are_included(self):
        sys.path.insert(0, str(ROOT / 'core/scripts'))
        import links as links_mod
        import review as review_mod

        wisdom = self.vault / 'wisdom'
        wisdom.mkdir()
        (wisdom / 'DueRule.md').write_text(
            f'---\ntitle: DueRule\ntype: wisdom\nvalidity: current\nreview_at: 2025-05-01\n'
            f'repo: demo\nsource_paths: [alpha.txt]\nsource_commit: {self.baseline}\nverified_on: 2026-11-01\n---\nBody.\n',
            encoding='utf-8',
        )
        (self.repo / 'alpha.txt').write_text('edited\n', encoding='utf-8')
        q = review_mod.queue_report(self.config, self.projects, today='2026-12-09')
        self.assertEqual(q['review_needed'], 1)
        self.assertEqual(len(q['expired_review_at']), 1)
        summary = review_mod.write_report(self.config, self.projects, self.output, today='2026-12-09')
        self.assertEqual(summary['expired_review_at'], 1)
        text = self.output.read_text(encoding='utf-8')
        self.assertIn('## Scheduled review due', text)
        self.assertIn('(wisdom/DueRule.md)', text)
        self.assertEqual(links_mod.check_links(self.vault)['findings'], [])

    def test_review_json_queue_and_summary_emit_raw_utf8_for_turkish_notes(self):
        import os

        fake_home = self.base / 'isolated-home-utf8'
        fake_home.mkdir()
        env = {
            **os.environ,
            'HOME': str(fake_home),
            'USERPROFILE': str(fake_home),
            'UZIME_BRAIN_MACHINES': str(fake_home / 'machines.toml'),
            'PYTHONIOENCODING': 'cp1252',
        }
        turkish_note = self.projects / 'demo/compiled/Kısmi İade Şifre Doğrulama.md'
        turkish_note.write_text(
            f'---\ntitle: "Kısmi İade Şifre Doğrulama — Çağrı Özet Ücret"\n'
            f'type: compiled\nrepo: demo\nsource_paths: [beta.txt]\n'
            f'source_commit: {self.baseline}\nverified_on: 2026-11-01\nreview_at: 2025-01-01\n---\nBody.\n',
            encoding='utf-8',
            newline='\n',
        )
        (self.repo / 'beta.txt').write_text('changed\n', encoding='utf-8', newline='\n')
        proc = subprocess.run(
            [sys.executable, '-B', str(REVIEW), str(self.config), str(self.projects), '--json-queue'],
            cwd=self.base,
            env=env,
            capture_output=True,
            text=True,
            encoding='utf-8',
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('Kısmi İade Şifre Doğrulama', proc.stdout)
        self.assertIn('Çağrı Özet Ücret', proc.stdout)
        self.assertNotIn('\\u0131', proc.stdout)
        self.assertNotIn('\\u0130', proc.stdout)
        self.assertNotIn('\\u015f', proc.stdout.lower())
        self.assertNotIn('\\u011f', proc.stdout.lower())
        queue = json.loads(proc.stdout)
        self.assertEqual(queue['expired_review_at'][0]['title'], 'Kısmi İade Şifre Doğrulama — Çağrı Özet Ücret')

        tr_output = self.vault / 'Kısmi İade İnceleme.md'
        proc_out = subprocess.run(
            [sys.executable, '-B', str(REVIEW), str(self.config), str(self.projects), str(tr_output)],
            cwd=self.base,
            env=env,
            capture_output=True,
            text=True,
            encoding='utf-8',
        )
        self.assertEqual(proc_out.returncode, 0, proc_out.stderr)
        self.assertIn('Kısmi İade İnceleme.md', proc_out.stdout)
        self.assertNotIn('\\u0131', proc_out.stdout)


if __name__ == '__main__':
    unittest.main()
