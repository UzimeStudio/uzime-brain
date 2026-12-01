import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _platform import skip_without_symlinks  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LINT = ROOT / 'core/scripts/lint.py'


class TaskSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo = self.base / 'source'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '--quiet', str(self.repo)], check=True)
        (self.repo / 'docs').mkdir()
        (self.repo / 'docs/tasks.md').write_text('Tasks live here.\n', encoding='utf-8')
        self.vault = self.base / 'vault'
        self.project = self.vault / 'projects/demo'
        (self.project / 'notes').mkdir(parents=True)
        (self.project / 'notes/Demo - To-do.md').write_text(
            '---\ntitle: Demo - To-do\ntype: written\nrepo: demo\n---\nOpen work.\n', encoding='utf-8')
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
        self.card = self.project / 'demo.md'

    def write_card(self, task_source='null', body='# Demo\n', extra=''):
        self.card.write_text(f'---\ntitle: Demo\ntype: project\nrepo: demo\ntask_source: {task_source}\n{extra}---\n{body}',
                             encoding='utf-8')

    def lint(self):
        result = subprocess.run([sys.executable, '-B', str(LINT), str(self.config), str(self.project)],
                                cwd=self.base, capture_output=True, text=True)
        return result.returncode, json.loads(result.stdout)['findings']

    def assert_clean(self, task_source):
        self.write_card(task_source)
        code, findings = self.lint()
        self.assertEqual((code, findings), (0, []), task_source)

    def assert_finding(self, task_source, text, **kwargs):
        self.write_card(task_source, **kwargs)
        code, findings = self.lint()
        self.assertEqual(code, 1, task_source)
        reasons = [item['reason'] for item in findings]
        self.assertTrue(any(text in reason for reason in reasons), reasons)

    def test_undecided_and_declined_are_valid(self):
        self.assert_clean('null')
        self.assert_clean('none')

    def test_absent_field_is_treated_as_undecided(self):
        self.card.write_text('---\ntitle: Demo\ntype: project\nrepo: demo\n---\n# Demo\n', encoding='utf-8')
        self.assertEqual(self.lint(), (0, []))

    def test_each_location_kind_accepts_a_real_target(self):
        self.assert_clean('"issues:https://example.invalid/demo/issues"')
        self.assert_clean('"repo-file:docs/tasks.md"')
        self.assert_clean('"vault-note:notes/Demo - To-do.md"')

    def test_only_one_location_is_allowed(self):
        self.assert_finding('["repo-file:docs/tasks.md", "none"]', 'one string')
        self.assert_finding('7', 'one string')

    def test_unknown_kind_and_bad_issue_url(self):
        self.assert_finding('"jira:ABC"', 'must be null, none')
        self.assert_finding('"issues:http://example.invalid/x"', 'https URL')
        self.assert_finding('"issues:https://example.invalid/a b"', 'https URL')

    def test_paths_must_be_literal_and_relative(self):
        for value in ('/etc/passwd', '../outside.md', 'docs/*.md', '.git/config', 'docs\\\\tasks.md'):
            with self.subTest(value=value):
                self.assert_finding(f'"repo-file:{value}"', 'literal relative path')
        self.assert_finding('"vault-note:../../other/notes/x.md"', 'literal relative path')

    def test_missing_targets_are_findings(self):
        self.assert_finding('"repo-file:docs/missing.md"', 'does not exist in the mapped working tree')
        self.assert_finding('"vault-note:notes/Missing.md"', 'does not exist inside the project folder')

    def test_vault_note_must_live_in_notes_folder(self):
        (self.project / 'Loose.md').write_text('---\ntitle: Loose\ntype: written\nrepo: demo\n---\n', encoding='utf-8')
        self.assert_finding('"vault-note:Loose.md"', "inside the project's notes/ folder")

    @skip_without_symlinks
    def test_symlinked_targets_do_not_count(self):
        outside = self.base / 'outside.md'
        outside.write_text('x', encoding='utf-8')
        (self.repo / 'docs/link.md').symlink_to(outside)
        self.assert_finding('"repo-file:docs/link.md"', 'does not exist in the mapped working tree')

    def test_card_must_not_copy_a_checklist(self):
        for item in ('- [ ] ship it', '* [x] done', '  + [X] nested'):
            with self.subTest(item=item):
                self.assert_finding('null', 'must not carry a task checklist', body=f'# Demo\n{item}\n')

    def test_checklist_in_a_written_note_is_not_a_finding(self):
        (self.project / 'notes/Demo - To-do.md').write_text(
            '---\ntitle: Demo - To-do\ntype: written\nrepo: demo\n---\n- [ ] my own list\n', encoding='utf-8')
        self.assert_clean('"vault-note:notes/Demo - To-do.md"')

    def test_other_note_types_ignore_task_source(self):
        self.write_card('null')
        (self.project / 'notes/Demo - Idea.md').write_text(
            '---\ntitle: Demo - Idea\ntype: written\nrepo: demo\ntask_source: 7\n---\n', encoding='utf-8')
        self.assertEqual(self.lint(), (0, []))

    def test_finding_does_not_hide_the_repository_resolution(self):
        self.write_card('"repo-file:docs/missing.md"')
        result = subprocess.run([sys.executable, '-B', str(LINT), str(self.config), str(self.project)],
                                cwd=self.base, capture_output=True, text=True)
        report = json.loads(result.stdout)
        self.assertEqual(sorted(item['note'] for item in report['resolved']),
                         ['demo.md', 'notes/Demo - To-do.md'])



class UseNoteTaskAuthorityTests(unittest.TestCase):
    """The Use Project Note skill must point open-work questions at the authority, not the card."""

    def setUp(self):
        self.text = (ROOT / 'core/skills/use-project-note/SKILL.md').read_text(encoding='utf-8')
        self.section = self.text.split('## Questions about open work', 1)[1].split('\n## ', 1)[0]

    def test_section_exists_and_links_the_contract(self):
        self.assertIn('## Questions about open work', self.text)
        self.assertIn('../../project-notes.md#task-authority', self.section)
        self.assertTrue((ROOT / 'core/project-notes.md').is_file())

    def test_reads_authority_not_card(self):
        self.assertIn("authority named by the card's `task_source`", self.section)
        self.assertIn('not the card', self.section)

    def test_every_task_source_form_is_covered(self):
        for form in ('issues:', 'repo-file:', 'vault-note:', '`none`', '`null`'):
            self.assertIn(form, self.section, f'{form} not handled')


if __name__ == '__main__':
    unittest.main()
