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
                                cwd=self.base, capture_output=True, text=True, encoding='utf-8')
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
            '---\ntitle: Doc\ntype: compiled\nrepo: stable-id\nsource_paths: [README.md]\n---\nSee [Old](../../../wisdom/Old.md).\n',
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

    def test_compiled_note_requires_sources_and_flags_source_files_typo(self):
        from unittest.mock import patch

        fake_home = self.base / 'isolated-home'
        fake_home.mkdir()
        env = {
            'HOME': str(fake_home),
            'USERPROFILE': str(fake_home),
            'UZIME_BRAIN_MACHINES': str(fake_home / 'machines.toml'),
        }
        with patch.dict(os.environ, env, clear=False):
            # Standalone single-folder fixture with valid source_paths passes without false-positive layout errors
            self.note.write_text(
                '---\ntitle: Valid Standalone Compiled\ntype: compiled\nrepo: stable-id\n'
                'source_paths: [README.md]\n---\nBody.\n',
                encoding='utf-8',
                newline='\n',
            )
            res_ok, rep_ok = self.run_lint()
            self.assertEqual(res_ok.returncode, 0, rep_ok)
            self.assertEqual(rep_ok['findings'], [])

            # Missing both source_paths and sources
            self.note.write_text(
                '---\ntitle: No Sources\ntype: compiled\nrepo: stable-id\n---\nBody.\n',
                encoding='utf-8',
                newline='\n',
            )
            res_missing, rep_missing = self.run_lint()
            self.assertEqual(res_missing.returncode, 1)
            self.assertTrue(
                any('source_paths' in f['reason'] and 'sources' in f['reason'] for f in rep_missing['findings']),
                rep_missing['findings'],
            )

            # Empty source_paths: []
            self.note.write_text(
                '---\ntitle: Empty Sources\ntype: compiled\nrepo: stable-id\nsource_paths: []\n---\nBody.\n',
                encoding='utf-8',
                newline='\n',
            )
            res_empty, rep_empty = self.run_lint()
            self.assertEqual(res_empty.returncode, 1)
            self.assertTrue(
                any('source_paths' in f['reason'] for f in rep_empty['findings']),
                rep_empty['findings'],
            )

            # source_files typo instead of source_paths/sources
            self.note.write_text(
                '---\ntitle: Typo Sources\ntype: compiled\nrepo: stable-id\nsource_files: [README.md]\n---\nBody.\n',
                encoding='utf-8',
                newline='\n',
            )
            res_typo, rep_typo = self.run_lint()
            self.assertEqual(res_typo.returncode, 1)
            self.assertTrue(
                any('source_files' in f['reason'] and 'source_paths' in f['reason'] and 'sources' in f['reason']
                    for f in rep_typo['findings']),
                rep_typo['findings'],
            )

            # source_files typo alongside valid source_paths (and alongside valid multi-repo sources)
            self.note.write_text(
                '---\ntitle: Typo Alongside Single\ntype: compiled\nrepo: stable-id\n'
                'source_paths: [README.md]\nsource_files: [README.md]\n---\nBody.\n',
                encoding='utf-8',
                newline='\n',
            )
            res_along1, rep_along1 = self.run_lint()
            self.assertEqual(res_along1.returncode, 1)
            self.assertTrue(any('source_files' in f['reason'] for f in rep_along1['findings']), rep_along1['findings'])

            self.note.write_text(
                '---\ntitle: Typo Alongside Multi\ntype: compiled\nsources:\n'
                '  - repo: stable-id\n    paths: [README.md]\nsource_files: [README.md]\n---\nBody.\n',
                encoding='utf-8',
                newline='\n',
            )
            res_along2, rep_along2 = self.run_lint()
            self.assertEqual(res_along2.returncode, 1)
            self.assertTrue(any('source_files' in f['reason'] for f in rep_along2['findings']), rep_along2['findings'])

    def test_vault_layout_flags_misplaced_compiled_and_non_compiled_in_compiled_dirs(self):
        from unittest.mock import patch
        sys.path.insert(0, str(ROOT / 'core/scripts'))
        import lint as lint_mod

        fake_home = self.base / 'isolated-home-layout'
        fake_home.mkdir()
        env = {
            'HOME': str(fake_home),
            'USERPROFILE': str(fake_home),
            'UZIME_BRAIN_MACHINES': str(fake_home / 'machines.toml'),
        }

        vault_dir = self.base / 'layout-vault'
        proj_dir = vault_dir / 'projects'
        wis_dir = vault_dir / 'wisdom'
        tpl_dir = vault_dir / 'templates'
        (proj_dir / 'stable-id/compiled').mkdir(parents=True)
        (proj_dir / 'stable-id/notes').mkdir(parents=True)
        (proj_dir / 'stable-id/savepoints').mkdir(parents=True)
        (proj_dir / 'contracts').mkdir(parents=True)
        wis_dir.mkdir(parents=True)
        tpl_dir.mkdir(parents=True)
        (vault_dir / 'vault.toml').write_text(self.config.read_text(encoding='utf-8'), encoding='utf-8', newline='\n')

        # Valid compiled notes + template compiled note with empty source_paths
        (proj_dir / 'stable-id/compiled/Valid.md').write_text(
            '---\ntitle: Valid\ntype: compiled\nrepo: stable-id\nsource_paths: [README.md]\n---\nOk.\n',
            encoding='utf-8',
            newline='\n',
        )
        (proj_dir / 'contracts/Shared.md').write_text(
            '---\ntitle: Shared\ntype: compiled\nsources:\n  - repo: stable-id\n    paths: [README.md]\n---\nOk.\n',
            encoding='utf-8',
            newline='\n',
        )
        (tpl_dir / 'CompiledTemplate.md').write_text(
            '---\ntitle: Template\ntype: compiled\nrepo: stable-id\nsource_paths: []\n---\nTemplate.\n',
            encoding='utf-8',
            newline='\n',
        )

        with patch.dict(os.environ, env, clear=False):
            clean = lint_mod.lint_projects(self.config, proj_dir)
            self.assertEqual(clean['findings'], [])
            clean_vault = lint_mod.lint_projects(self.config, vault_dir)
            self.assertEqual(clean_vault['findings'], [])

            # Misplaced compiled notes inside projects/ and wisdom/, plus non-compiled inside compiled/ and contracts/
            bad_files = {
                proj_dir / 'RootInProjects.md': ('RootInProjects.md', '---\ntitle: R\ntype: compiled\nrepo: stable-id\nsource_paths: [README.md]\n---\n'),
                proj_dir / 'stable-id/DirectInProject.md': ('stable-id/DirectInProject.md', '---\ntitle: D\ntype: compiled\nrepo: stable-id\nsource_paths: [README.md]\n---\n'),
                proj_dir / 'stable-id/notes/InNotes.md': ('stable-id/notes/InNotes.md', '---\ntitle: N\ntype: compiled\nrepo: stable-id\nsource_paths: [README.md]\n---\n'),
                proj_dir / 'stable-id/savepoints/InSavepoints.md': ('stable-id/savepoints/InSavepoints.md', '---\ntitle: S\ntype: compiled\nrepo: stable-id\nsource_paths: [README.md]\n---\n'),
                wis_dir / 'InWisdom.md': ('wisdom/InWisdom.md', '---\ntitle: W\ntype: compiled\nrepo: stable-id\nsource_paths: [README.md]\n---\n'),
                proj_dir / 'stable-id/compiled/WrittenInCompiled.md': ('stable-id/compiled/WrittenInCompiled.md', '---\ntitle: WC\ntype: written\nrepo: stable-id\n---\n'),
                proj_dir / 'contracts/WrittenInContracts.md': ('contracts/WrittenInContracts.md', '---\ntitle: WCon\ntype: written\nrepo: stable-id\n---\n'),
            }
            for path, (_, content) in bad_files.items():
                path.write_text(content, encoding='utf-8', newline='\n')

            report = lint_mod.lint_projects(self.config, proj_dir)
            flagged_notes = {f['note'] for f in report['findings']}
            for _, (expected_label, _) in bad_files.items():
                self.assertIn(expected_label, flagged_notes, report['findings'])
            for path in bad_files:
                path.unlink()

            # Root-level type: compiled in a vault when linting vault root is caught, while templates/CompiledTemplate.md passes
            root_compiled = vault_dir / 'RootCompiled.md'
            root_compiled.write_text(
                '---\ntitle: RootCompiled\ntype: compiled\nrepo: stable-id\nsource_paths: [README.md]\n---\n',
                encoding='utf-8',
                newline='\n',
            )
            vault_report = lint_mod.lint_projects(self.config, vault_dir)
            self.assertEqual([f['note'] for f in vault_report['findings']], ['RootCompiled.md'], vault_report['findings'])

    def test_lint_cli_emits_raw_utf8_json_for_turkish_titles_and_paths(self):
        fake_home = self.base / 'isolated-home-utf8'
        fake_home.mkdir()
        env = {
            **os.environ,
            'HOME': str(fake_home),
            'USERPROFILE': str(fake_home),
            'UZIME_BRAIN_MACHINES': str(fake_home / 'machines.toml'),
            'PYTHONIOENCODING': 'cp1252',
        }
        turkish_note = self.projects / 'Kısmi İade Şifre Doğrulama.md'
        turkish_note.write_text(
            '---\ntitle: "Kısmi İade Şifre Doğrulama — Çağrı Özet Ücret"\n'
            'type: written\nrepo: stable-id\nreview_at: 2025-01-01\n---\n'
            'Türkçe içerik: ğ ü ş ı İ ö ç.\n',
            encoding='utf-8',
            newline='\n',
        )
        proc = subprocess.run(
            [sys.executable, '-B', str(LINT), str(self.config), str(self.projects)],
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
        payload = json.loads(proc.stdout)
        self.assertEqual(payload['expired_review_at'][0]['title'], 'Kısmi İade Şifre Doğrulama — Çağrı Özet Ücret')


if __name__ == '__main__':
    unittest.main()
