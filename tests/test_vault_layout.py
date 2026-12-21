import json
import shutil
import subprocess
import sys
import tempfile
import types
import argparse
import importlib.util
import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'core/scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import index as index_mod  # noqa: E402
import links as links_mod  # noqa: E402
import review as review_mod  # noqa: E402

SETUP = ROOT / 'core/scripts/setup.py'
INDEX = ROOT / 'core/scripts/index.py'
LINKS = ROOT / 'core/scripts/links.py'
DEMO = ROOT / 'core/scripts/demo.py'
SCAFFOLD = {'Vault Map.md', 'Log.md', 'Projects.md', 'templates/Daily note.md', 'templates/Permanent note.md',
            'templates/Source note.md', 'templates/Area note.md'}


def run(*args):
    return subprocess.run([sys.executable, '-B', *map(str, args)], capture_output=True, text=True, encoding='utf-8')


def files(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob('*') if path.is_file()}


class ScaffoldTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name).resolve() / 'vault'
        self.vault.mkdir()
        shutil.copy(ROOT / 'core/templates/vault.toml', self.vault / 'vault.toml')

    def scaffold(self, *extra, cli=False):
        if cli:
            result = run(SETUP, 'scaffold', '--vault', self.vault, *extra)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        spec = importlib.util.spec_from_file_location('setup_scaffold_fast', SETUP)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch.object(sys, 'argv', ['setup.py', 'scaffold', '--vault', str(self.vault), *map(str, extra)]):
            code = module.main()
        self.assertEqual(code, 0, err.getvalue())
        return json.loads(out.getvalue())

    def test_the_preview_writes_nothing_and_lists_what_it_would_create(self):
        before = files(self.vault)
        report = self.scaffold()
        self.assertEqual(files(self.vault), before)
        self.assertEqual(set(report['create']), SCAFFOLD | {'inbox/', 'areas/'})
        self.assertEqual(report['kept'], [])

    def test_apply_creates_the_layout_and_its_links_resolve(self):
        self.scaffold('--apply', cli=True)
        for name in SCAFFOLD:
            self.assertTrue((self.vault / name).is_file(), name)
        self.assertTrue((self.vault / 'inbox').is_dir() and (self.vault / 'areas').is_dir())
        self.assertFalse((self.vault / 'example').exists())
        self.assertEqual(links_mod.check_links(self.vault)['findings'], [])
        self.assertIn('[Projects](Projects.md)', (self.vault / 'Vault Map.md').read_text(encoding='utf-8'))
        self.assertIn('{{date:YYYY-MM-DD}}', (self.vault / 'templates/Daily note.md').read_text(encoding='utf-8'))

    def test_an_existing_file_or_folder_is_kept_untouched(self):
        (self.vault / 'Vault Map.md').write_text('my own map\n', encoding='utf-8')
        (self.vault / 'inbox').mkdir()
        (self.vault / 'inbox/2026-11-28.md').write_text('mine\n', encoding='utf-8')
        report = self.scaffold('--apply')
        self.assertIn('Vault Map.md', report['kept'])
        self.assertNotIn('inbox/', report['create'])
        self.assertEqual((self.vault / 'Vault Map.md').read_text(encoding='utf-8'), 'my own map\n')
        self.assertEqual((self.vault / 'inbox/2026-11-28.md').read_text(encoding='utf-8'), 'mine\n')

    def test_a_second_run_creates_nothing(self):
        self.scaffold('--apply', '--example')
        before = files(self.vault)
        report = self.scaffold('--apply', '--example')
        self.assertEqual(report['create'], [])
        self.assertEqual(files(self.vault), before)

    def test_the_example_is_fictional_outside_projects_and_self_contained(self):
        report = self.scaffold('--apply', '--example')
        example = {name for name in report['create'] if name.startswith('example/')}
        self.assertIn('example/shelf/shelf.md', example)
        self.assertIn('example/About this example.md', example)
        self.assertEqual(len(example), 6)
        self.assertFalse((self.vault / 'projects').exists())
        self.assertIn('fictional', (self.vault / 'example/About this example.md').read_text(encoding='utf-8'))
        self.assertEqual(links_mod.check_links(self.vault)['findings'], [])

    def test_a_file_that_appears_after_the_preview_is_never_overwritten_and_nothing_is_left_half_done(self):
        spec = importlib.util.spec_from_file_location('setup_scaffold_under_test', SETUP)
        module = importlib.util.module_from_spec(spec)
        with patch.object(sys, 'path', [str(ROOT / 'core/scripts'), *sys.path]):
            spec.loader.exec_module(module)
        (self.vault / 'Log.md').write_text('mine\n', encoding='utf-8')
        real = os.path.lexists
        pretend_missing = lambda path: False if Path(path).name == 'Log.md' else real(path)
        args = argparse.Namespace(vault=self.vault, example=False, apply=True)
        with patch.object(module.os.path, 'lexists', pretend_missing), redirect_stdout(io.StringIO()):
            with self.assertRaises(FileExistsError):
                module.cmd_scaffold(args)
        self.assertEqual((self.vault / 'Log.md').read_text(encoding='utf-8'), 'mine\n')
        self.assertEqual(sorted(path.name for path in self.vault.iterdir()), ['Log.md', 'vault.toml'])

    def test_a_file_that_appears_inside_a_new_folder_is_kept_and_the_rest_is_undone(self):
        spec = importlib.util.spec_from_file_location('setup_scaffold_race', SETUP)
        module = importlib.util.module_from_spec(spec)
        with patch.object(sys, 'path', [str(ROOT / 'core/scripts'), *sys.path]):
            spec.loader.exec_module(module)
        raced = self.vault / 'templates/Source note.md'
        raced_resolved = raced.resolve()

        def racing_open(path, *args, **kwargs):
            if Path(path).resolve() == raced_resolved and not raced.exists():
                raced.write_text('mine\n', encoding='utf-8')
            return open(path, *args, **kwargs)

        module.open = racing_open
        args = argparse.Namespace(vault=self.vault, example=False, apply=True)
        with redirect_stdout(io.StringIO()), self.assertRaises(FileExistsError):
            module.cmd_scaffold(args)
        self.assertEqual(raced.read_text(encoding='utf-8'), 'mine\n')
        self.assertEqual(sorted(path.relative_to(self.vault).as_posix() for path in self.vault.rglob('*')),
                         ['templates', 'templates/Source note.md', 'vault.toml'])

    def test_it_needs_a_configured_vault(self):
        (self.vault / 'vault.toml').unlink()
        result = run(SETUP, 'scaffold', '--vault', self.vault)
        self.assertEqual(result.returncode, 2)
        self.assertIn('run init first', result.stderr)


class ProjectIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import datetime
        import yaml
        from _common import split_frontmatter_raw

        cls._tpl_temp = tempfile.TemporaryDirectory()
        cls._tpl_demo = Path(cls._tpl_temp.name) / 'demo'
        repo = cls._tpl_demo / 'repos/demo'
        repo.mkdir(parents=True)
        for name in ('README.md', 'app.py'):
            shutil.copyfile(ROOT / 'examples/repos/demo' / name, repo / name)
        git_cmd = ['git', '-c', 'user.name=Brain Demo', '-c', 'user.email=demo@example.invalid', '-c', 'commit.gpgsign=false']
        subprocess.run([*git_cmd, 'init', '--quiet', '--template=', str(repo)], check=True, capture_output=True)
        subprocess.run([*git_cmd, '-C', str(repo), 'add', '--', 'README.md', 'app.py'], check=True, capture_output=True)
        subprocess.run([*git_cmd, '-C', str(repo), 'commit', '--quiet', '-m', 'Fictional demo baseline'], check=True, capture_output=True)
        baseline = subprocess.run([*git_cmd, '-C', str(repo), 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()
        shutil.copyfile(ROOT / 'examples/vault.toml', cls._tpl_demo / 'vault.toml')
        shutil.copytree(ROOT / 'examples/vault', cls._tpl_demo / 'vault')
        overview = cls._tpl_demo / 'vault/projects/demo/compiled/Demo - Overview.md'
        text = overview.read_text(encoding='utf-8')
        header, body, _ = split_frontmatter_raw(text, strict=True)
        fields = yaml.safe_load(header)
        fields.update(source_commit=baseline, verified_on=datetime.datetime.now(datetime.timezone.utc).date().isoformat())
        overview.write_text('---\n' + yaml.safe_dump(fields, sort_keys=False) + '---\n' + body, encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls._tpl_temp.cleanup()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name) / 'demo'
        shutil.copytree(self._tpl_demo, self.base)
        self.config, self.projects, self.output = self.base / 'vault.toml', self.base / 'vault/projects', self.base / 'vault/Projects.md'

    def index(self, output=None, *, cli=False):
        target = output or self.output
        if cli:
            return run(INDEX, self.config, self.projects, target)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = index_mod.main([str(self.config), str(self.projects), str(target)])
        return types.SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr=err.getvalue())

    def rows(self):
        return [line for line in self.output.read_text(encoding='utf-8').splitlines() if line.startswith('| ') and not line.startswith('| Project')]

    def test_index_preserves_a_preexisting_temp_named_draft(self):
        sibling = self.output.with_name(self.output.name + '.tmp')
        sibling.write_text('Unrelated project draft', encoding='utf-8')
        result = self.index()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sibling.read_text(encoding='utf-8'), 'Unrelated project draft')

    def test_an_imported_project_is_listed_with_its_counts_and_verification(self):
        result = self.index(cli=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual((summary['projects'], summary['imported'], summary['review_needed']), (1, 1, 0))
        self.assertEqual(len(self.rows()), 1)
        row = self.rows()[0]
        self.assertIn('[demo](projects/demo/demo.md)', row)
        self.assertRegex(row, r'\| 1 \| 1 \| \d{4}-\d{2}-\d{2} \| 0 changed \|$')
        self.assertIn('type: project-index', self.output.read_text(encoding='utf-8'))

    def test_counts_and_the_oldest_verification_come_from_every_note(self):
        compiled = self.projects / 'demo/compiled'
        original = next(compiled.glob('*.md'))
        text = original.read_text(encoding='utf-8')
        older = text.replace('Demo - Overview', 'Demo - Zz older').replace(next(line for line in text.splitlines() if line.startswith('verified_on:')),
                                                                       "verified_on: '2026-01-02'")
        (compiled / 'Demo - Zz older.md').write_text(older, encoding='utf-8')
        self.assertEqual(self.index().returncode, 0)
        self.assertRegex(self.rows()[0], r'\| 2 \| 1 \| 2026-01-02 \| 0 changed \|$')

    def test_a_changed_source_is_counted(self):
        with (self.base / 'repos/demo/app.py').open('a', encoding='utf-8') as stream:
            stream.write('# changed\n')
        self.assertEqual(json.loads(self.index().stdout)['review_needed'], 1)
        self.assertIn('| 1 changed |', self.rows()[0])

    def test_a_mapped_repository_without_a_card_is_marked_not_imported(self):
        with self.config.open('a', encoding='utf-8') as stream:
            stream.write('\n[repos.other]\npath = "demo"\n')
        self.index()
        self.assertTrue(any(row.startswith('| other | not imported yet') for row in self.rows()))

    def test_with_no_repository_the_page_explains_how_to_add_one(self):
        text = self.config.read_text(encoding='utf-8')
        self.config.write_text(text[:text.index('[repos.demo]')] + '[repos]\n', encoding='utf-8')
        self.assertEqual(self.index().returncode, 0)
        page = self.output.read_text(encoding='utf-8')
        self.assertIn('No project is mapped yet', page)
        self.assertEqual(self.rows(), [])

    def test_the_map_link_appears_only_when_the_map_exists(self):
        self.index()
        self.assertNotIn('Vault%20Map.md', self.output.read_text(encoding='utf-8'))
        (self.output.parent / 'Vault Map.md').write_text('# map\n', encoding='utf-8')
        self.index()
        self.assertIn('[Vault Map](Vault%20Map.md)', self.output.read_text(encoding='utf-8'))
        self.assertEqual(links_mod.check_links(self.output.parent)['findings'], [])

    def test_it_never_replaces_another_file_or_writes_inside_the_projects_folder(self):
        foreign = self.output.parent / 'Notes.md'
        foreign.write_text('mine\n', encoding='utf-8')
        result = self.index(foreign)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(foreign.read_text(encoding='utf-8'), 'mine\n')
        self.assertEqual(self.index(self.projects / 'Projects.md').returncode, 2)
        self.assertFalse((self.projects / 'Projects.md').exists())

    def test_the_scaffold_placeholder_is_replaced(self):
        shutil.copy(ROOT / 'core/templates/vault/Projects.md', self.output)
        self.assertEqual(self.index().returncode, 0)
        self.assertNotIn('Not generated yet', self.output.read_text(encoding='utf-8'))

    def test_note_link_normalizes_resolved_note_against_unresolved_output_alias(self):
        alias_root = self.base / 'alias_root'
        real_vault = self.output.parent.resolve()
        if os.name == 'nt':
            import _winapi

            _winapi.CreateJunction(str(real_vault), str(alias_root))
            self.addCleanup(lambda: os.rmdir(alias_root) if alias_root.is_junction() else None)
        else:
            alias_root.symlink_to(real_vault, target_is_directory=True)
        resolved_card = (self.projects / 'demo/demo.md').resolve()
        unresolved_output = alias_root / 'Projects.md'
        self.assertEqual(review_mod.note_link(resolved_card, unresolved_output), '[demo](projects/demo/demo.md)')

    def test_wisdom_freshness_counts_appear_in_summary_and_rendered_page(self):
        repo = self.base / 'repos/demo'
        git_cmd = ['git', '-c', 'user.name=Brain Demo', '-c', 'user.email=demo@example.invalid', '-c', 'commit.gpgsign=false']
        old_head = subprocess.run([*git_cmd, '-C', str(repo), 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()
        (repo / 'app.py').write_text((repo / 'app.py').read_text(encoding='utf-8') + '# v2\n', encoding='utf-8', newline='\n')
        subprocess.run([*git_cmd, '-C', str(repo), 'add', '--', 'app.py'], check=True, capture_output=True)
        subprocess.run([*git_cmd, '-C', str(repo), 'commit', '--quiet', '-m', 'Advance app.py'], check=True, capture_output=True)
        new_head = subprocess.run([*git_cmd, '-C', str(repo), 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()

        # Keep project compiled note fresh at new_head so only wisdom/ has stale/unverifiable notes
        overview = self.projects / 'demo/compiled/Demo - Overview.md'
        overview.write_text(
            overview.read_text(encoding='utf-8').replace(old_head, new_head),
            encoding='utf-8',
            newline='\n',
        )

        wisdom_dir = self.output.parent / 'wisdom'
        (wisdom_dir / 'decisions').mkdir(parents=True, exist_ok=True)
        (wisdom_dir / 'patterns').mkdir(parents=True, exist_ok=True)
        # Note: examples/vault/wisdom/decisions/Demo - Blank Name Rule.md is already 1 active unbacked note
        (wisdom_dir / 'decisions/stale-backed.md').write_text(
            f'---\ntitle: Stale Wisdom\ntype: wisdom\nvalidity: current\nsources:\n'
            f'  - repo: demo\n    paths: [app.py]\n    commit: {old_head}\n    verified_on: 2026-03-01\n---\nStale.\n',
            encoding='utf-8',
            newline='\n',
        )
        (wisdom_dir / 'patterns/unverifiable-backed.md').write_text(
            '---\ntitle: Unverified Wisdom\ntype: wisdom\nvalidity: current\nrepo: demo\n'
            'source_paths: [app.py]\nsource_commit: null\nverified_on: null\n---\nDraft.\n',
            encoding='utf-8',
            newline='\n',
        )
        (wisdom_dir / 'decisions/rejected-stale.md').write_text(
            f'---\ntitle: Archived Stale Wisdom\ntype: wisdom\nvalidity: rejected\n'
            f'rejected_reason: Superseded\nrejected_at: 2026-03-10\nrepo: demo\n'
            f'source_paths: [app.py]\nsource_commit: {old_head}\nverified_on: 2026-03-01\n---\nArchived.\n',
            encoding='utf-8',
            newline='\n',
        )

        fake_home = self.base / 'isolated-home'
        fake_home.mkdir()
        env_overrides = {
            'HOME': str(fake_home),
            'USERPROFILE': str(fake_home),
            'UZIME_BRAIN_MACHINES': str(fake_home / 'machines.toml'),
        }
        with patch.dict(os.environ, env_overrides, clear=False):
            result = self.index()
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary['review_needed'], 1)
        self.assertEqual(summary['cannot_verify'], 1)
        self.assertEqual(
            summary['wisdom'],
            {
                'total': 4,
                'current': 3,
                'rejected': 1,
                'expired_review_at': 0,
                'review_needed': 1,
                'cannot_verify': 1,
            },
        )
        page = self.output.read_text(encoding='utf-8')
        self.assertIn('## Wisdom', page)
        self.assertIn('4 total (3 active, 1 archived); **1** review needed; **1** cannot verify.', page)

        # Once active stale/unverifiable wisdom notes are removed, zero counts do not clutter the Wisdom line
        (wisdom_dir / 'decisions/stale-backed.md').unlink()
        (wisdom_dir / 'patterns/unverifiable-backed.md').unlink()
        with patch.dict(os.environ, env_overrides, clear=False):
            clean_res = self.index()
        self.assertEqual(clean_res.returncode, 0, clean_res.stderr)
        clean_summary = json.loads(clean_res.stdout)
        self.assertEqual(clean_summary['review_needed'], 0)
        self.assertEqual(clean_summary['cannot_verify'], 0)
        self.assertEqual(
            clean_summary['wisdom'],
            {
                'total': 2,
                'current': 1,
                'rejected': 1,
                'expired_review_at': 0,
                'review_needed': 0,
                'cannot_verify': 0,
            },
        )
        self.assertIn('Durable wisdom notes in `wisdom/`: 2 total (1 active, 1 archived).', self.output.read_text(encoding='utf-8'))

    def test_rejected_project_notes_are_separated_from_active_written_notes(self):
        import config as config_mod

        fake_home = self.base / 'isolated-home-notes'
        fake_home.mkdir()
        env_overrides = {
            'HOME': str(fake_home),
            'USERPROFILE': str(fake_home),
            'UZIME_BRAIN_MACHINES': str(fake_home / 'machines.toml'),
        }
        notes_dir = self.projects / 'demo/notes'
        # demo/notes already contains 1 active written note from examples/vault; add 1 active + 1 rejected -> 2 active, 1 archived
        (notes_dir / 'Second Active.md').write_text(
            '---\ntitle: Second Active\ntype: written\nrepo: demo\nvalidity: current\n---\nActive note.\n',
            encoding='utf-8',
            newline='\n',
        )
        rejected_note = notes_dir / 'Archived Idea.md'
        rejected_note.write_text(
            '---\ntitle: Archived Idea\ntype: written\nrepo: demo\nvalidity: rejected\n'
            'rejected_reason: Superseded by new refund flow\nrejected_at: 2026-03-10\n---\nOld idea.\n',
            encoding='utf-8',
            newline='\n',
        )
        with patch.dict(os.environ, env_overrides, clear=False):
            cfg = config_mod.load_config(self.config)
            row = index_mod.summarize(cfg, self.projects, 'demo')
            self.assertEqual(row['written'], 2)
            self.assertEqual(row['written_rejected'], 1)

            result = self.index()
            self.assertEqual(result.returncode, 0, result.stderr)
            summary = json.loads(result.stdout)
            self.assertEqual(summary['written'], 2)
            self.assertEqual(summary['written_rejected'], 1)
            self.assertRegex(self.rows()[0], r'\| 1 \| 2 active, 1 archived \| \d{4}-\d{2}-\d{2} \| 0 changed \|$')

            # Removing the rejected note leaves 0 rejected -> renders plain '2' in Your notes
            rejected_note.unlink()
            clean_res = self.index()
            self.assertEqual(clean_res.returncode, 0, clean_res.stderr)
            clean_summary = json.loads(clean_res.stdout)
            self.assertEqual(clean_summary['written'], 2)
            self.assertEqual(clean_summary['written_rejected'], 0)
            self.assertRegex(self.rows()[0], r'\| 1 \| 2 \| \d{4}-\d{2}-\d{2} \| 0 changed \|$')


class SkillWiringTests(unittest.TestCase):
    def read(self, name):
        return (ROOT / f'core/skills/{name}/SKILL.md').read_text(encoding='utf-8')

    def test_setup_lays_out_the_vault_explains_an_empty_one_and_writes_the_list(self):
        skill = self.read('setup')
        for phrase in ('setup.py scaffold --vault <Brain>/vault', '--example', 'never replaces a file',
                       'If the developer maps no project', 'core/scripts/index.py'):
            self.assertIn(phrase, skill)

    def test_imports_and_updates_log_and_refresh_the_list(self):
        for name, kind in (('add-project', 'import'), ('update-project-note', 'update')):
            skill = self.read(name)
            self.assertIn(f'`## [YYYY-MM-DD] {kind} | <project>`', skill, name)
            self.assertIn('never edit earlier entries', skill, name)
            self.assertIn('core/scripts/index.py', skill, name)

    def test_the_log_kinds_the_skills_use_are_listed_in_the_log(self):
        log = (ROOT / 'core/templates/vault/Log.md').read_text(encoding='utf-8')
        for kind in ('setup', 'import', 'update'):
            self.assertIn(f'`{kind}`', log)


if __name__ == '__main__':
    unittest.main()
