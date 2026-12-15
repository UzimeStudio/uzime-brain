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


class RepoMapLintTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.config = self.base / 'settings/vault.toml'
        self.config.parent.mkdir()
        self.projects = self.base / 'private-project-notes'
        self.projects.mkdir()
        self.repo = self.base / 'repositories/actual-project'
        self.init_repo(self.repo)
        self.configure('../repositories', 'actual-project')
        self.note = self.projects / 'Unrelated title.md'
        self.note.write_text('---\ntitle: Any title\nrepo: stable-id\n---\nBody\n', encoding='utf-8')

    def git(self, *args):
        return subprocess.run(['git', *map(str, args)], check=True, capture_output=True, text=True)

    def init_repo(self, path):
        path.mkdir(parents=True)
        self.git('init', path)

    def configure(self, root, repo):
        text = f'''schema_version = 1
[workspace]
project_root = {json.dumps(root)}
[preferences]
reading_language = "en"
reply_language = "en"
time_zone = "UTC"
[repos.stable-id]
path = {json.dumps(repo)}
'''
        self.config.write_text(text, encoding='utf-8')

    def run_lint(self, projects=None):
        result = subprocess.run([sys.executable, '-B', str(LINT), str(self.config), str(projects or self.projects)],
                                cwd=self.base, capture_output=True, text=True)
        return result, json.loads(result.stdout) if result.stdout else None

    def test_relative_map_is_cwd_and_note_name_independent(self):
        result, report = self.run_lint()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report['resolved'], [{'note': self.note.name, 'repo': 'stable-id', 'repository': str(self.repo)}])

    def test_absolute_map_outside_project_root(self):
        other = self.base / 'elsewhere/external'
        self.init_repo(other)
        self.configure('../unused-root', other.as_posix())
        result, report = self.run_lint()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report['resolved'][0]['repository'], str(other))

    def test_unknown_id_does_not_fall_back_to_title(self):
        self.note.write_text('---\nrepo: actual-project\n---\n', encoding='utf-8')
        result, report = self.run_lint()
        self.assertEqual(result.returncode, 1)
        self.assertIn('not configured', report['findings'][0]['reason'])
        self.assertEqual(report['resolved'], [])

    def test_missing_non_git_and_nested_paths_report_findings(self):
        plain = self.base / 'plain'
        plain.mkdir()
        nested = self.repo / 'nested'
        nested.mkdir()
        for path, reason in ((self.base / 'missing', 'missing'), (plain, 'not an accessible'), (nested, 'not a subdirectory')):
            with self.subTest(path=path):
                self.configure('../repositories', path.as_posix())
                result, report = self.run_lint()
                self.assertEqual(result.returncode, 1)
                self.assertIn(reason, report['findings'][0]['reason'])

    def test_git_worktree_supported(self):
        self.git('-C', self.repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '--allow-empty', '-m', 'fixture')
        worktree = self.base / 'linked-tree'
        self.git('-C', self.repo, 'worktree', 'add', '--detach', worktree)
        self.configure('../repositories', worktree.as_posix())
        result, report = self.run_lint()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report['resolved'][0]['repository'], str(worktree))

    def test_bad_frontmatter_does_not_hide_other_notes(self):
        bad = self.projects / 'broken.md'
        for text in ('no frontmatter', '---\nrepo: stable-id\n', '---\nrepo: [\n---\n', '---\nrepo: 42\n---\n', '---\n- list\n---\n'):
            with self.subTest(text=text):
                bad.write_text(text, encoding='utf-8')
                result, report = self.run_lint()
                self.assertEqual(result.returncode, 1)
                self.assertEqual(len(report['resolved']), 1)
                self.assertEqual(report['findings'][0]['note'], 'broken.md')

    def test_written_note_mapping_is_not_a_source_expiry_check(self):
        self.note.write_text('---\ntype: written\nrepo: stable-id\n---\nMy idea\n', encoding='utf-8')
        result, report = self.run_lint()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('freshness', json.dumps(report))

    def test_only_explicit_tree_read_and_no_user_files_changed(self):
        outside = self.base / 'identity.md'
        outside.write_text('not YAML', encoding='utf-8')
        source = self.repo / 'source.txt'
        source.write_text('unchanged', encoding='utf-8')
        before = {p.relative_to(self.base): p.read_bytes() for p in self.base.rglob('*') if p.is_file()}
        result, report = self.run_lint()
        after = {p.relative_to(self.base): p.read_bytes() for p in self.base.rglob('*') if p.is_file()}
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(report['resolved']), 1)
        self.assertEqual(before, after)

    def test_empty_projects_not_an_import(self):
        self.note.unlink()
        result, report = self.run_lint()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(report, {'findings': [], 'resolved': []})

    def test_bad_config_and_missing_projects_are_operational_errors(self):
        result, report = self.run_lint(self.base / 'missing')
        self.assertEqual(result.returncode, 2)
        self.assertIsNone(report)
        self.config.write_text('broken = [', encoding='utf-8')
        result, report = self.run_lint()
        self.assertEqual(result.returncode, 2)
        self.assertIn('Cannot lint repository mappings:', result.stderr)

    @skip_without_symlinks
    def test_linked_note_is_not_read(self):
        linked = self.projects / 'link.md'
        linked.symlink_to(self.note)
        result, report = self.run_lint()
        self.assertEqual(result.returncode, 1)
        self.assertIn('symlinked', report['findings'][0]['reason'])

    def test_auto_discovers_sibling_wisdom_and_checks_supersedes_and_review_at(self):
        sys.path.insert(0, str(ROOT / 'core/scripts'))
        import lint as lint_mod

        vault_dir = self.base / 'v2-vault'
        proj_dir = vault_dir / 'projects'
        wis_dir = vault_dir / 'wisdom'
        (proj_dir / 'stable-id/compiled').mkdir(parents=True)
        wis_dir.mkdir(parents=True)
        doc = proj_dir / 'stable-id/compiled/Doc.md'
        doc.write_text(
            '---\ntitle: Doc\ntype: compiled\nrepo: stable-id\n---\nSee [Old](../../../wisdom/Old.md).\n',
            encoding='utf-8',
        )
        (wis_dir / 'Old.md').write_text(
            '---\ntitle: Old\ntype: wisdom\nvalidity: current\nreview_at: 2025-01-01\n---\n'
            'See [Doc](../projects/stable-id/compiled/Doc.md).\n',
            encoding='utf-8',
        )
        (wis_dir / 'New.md').write_text(
            '---\ntitle: New\ntype: wisdom\nvalidity: current\nsupersedes: Old.md\n---\nReplacement.\n',
            encoding='utf-8',
        )
        report = lint_mod.lint_projects(self.config, proj_dir, today='2026-12-09')
        self.assertEqual(report['findings'], [])
        self.assertEqual([x['note'] for x in report['expired_review_at']], ['wisdom/Old.md'])
        self.assertEqual(report['superseded_active'], [{'note': 'wisdom/Old.md', 'superseded_by': ['wisdom/New.md']}])

    def test_supersedes_same_title_on_rejected_note_does_not_emit_false_self_cycle(self):
        sys.path.insert(0, str(ROOT / 'core/scripts'))
        import lint as lint_mod

        vault_dir = self.base / 'same-title-vault'
        proj_dir = vault_dir / 'projects'
        wis_dir = vault_dir / 'wisdom/decisions'
        proj_dir.mkdir(parents=True)
        wis_dir.mkdir(parents=True)
        (wis_dir / '2025-auth.md').write_text(
            '---\ntitle: "Auth Token Policy"\ntype: wisdom\nvalidity: rejected\n'
            'rejected_reason: "Replaced by rotation policy"\nrejected_at: 2026-01-10\n---\nOld.\n',
            encoding='utf-8',
        )
        (wis_dir / '2026-auth.md').write_text(
            '---\ntitle: "Auth Token Policy"\ntype: wisdom\nvalidity: current\n'
            'supersedes: "Auth Token Policy"\n---\nNew.\n',
            encoding='utf-8',
        )
        report = lint_mod.lint_projects(self.config, proj_dir, today='2026-12-09')
        self.assertEqual(report['findings'], [])

        # Genuine single-note self-supersede by title still triggers cycle finding
        (wis_dir / '2026-self.md').write_text(
            '---\ntitle: "Solo Self Cycle"\ntype: wisdom\nvalidity: current\n'
            'supersedes: "Solo Self Cycle"\n---\nSelf.\n',
            encoding='utf-8',
        )
        bad = lint_mod.lint_projects(self.config, proj_dir, today='2026-12-09')
        self.assertTrue(any('supersedes cycle detected' in f['reason'] for f in bad['findings']), bad['findings'])


if __name__ == '__main__':
    unittest.main()
