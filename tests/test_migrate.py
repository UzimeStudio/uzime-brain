import builtins
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
MIGRATE = ROOT / 'core/scripts/migrate.py'
LINT = ROOT / 'core/scripts/lint.py'
LINKS = ROOT / 'core/scripts/links.py'
SOURCES = ROOT / 'core/scripts/sources.py'


def run(*args):
    return subprocess.run([sys.executable, '-B', *map(str, args)], capture_output=True, text=True, encoding='utf-8')


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'commit.gpgsign=false', *args],
                          capture_output=True, text=True, check=True).stdout.strip()


def frontmatter(path):
    return yaml.safe_load(path.read_text(encoding='utf-8').split('---', 2)[1])


def digest(folder):
    return {path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in folder.rglob('*') if path.is_file()}


class MigrateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.repo = base / 'repos/demo'
        (self.repo / 'docs').mkdir(parents=True)
        (self.repo / 'README.md').write_text('# Demo\n', encoding='utf-8')
        (self.repo / 'app.py').write_text('print(1)\n', encoding='utf-8')
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', 'init')
        self.full = git(self.repo, 'rev-parse', 'HEAD')
        short = self.full[:7]
        self.vault = base / 'vault'
        self.projects = self.vault / 'projects'
        self.projects.mkdir(parents=True)
        self.config = self.vault / 'vault.toml'
        self.config.write_text('schema_version = 1\n\n[workspace]\nproject_root = "../repos"\n\n[preferences]\nreading_language = "tr"\n'
                               'reply_language = "tr"\ntime_zone = "Europe/Istanbul"\n\n[repos.demo]\npath = "demo"\n', encoding='utf-8')
        self.old = base / 'old/01_Projects/Demo'
        (self.old / 'Akışlar').mkdir(parents=True)
        self.write('Demo.md', f'---\ntitle: Demo\ncreated: 2026-08-24\ntags: [tur/proje, proje/demo]\nrepo: demo\nkaynak_yollar: [README.md]\n'
                              f'kaynak_commit: {short}\ndogrulandi: 2026-11-02\n---\n\n# Demo\n\n- [[Demo - Flow]]\n- [[Projeler MOC]]\n')
        self.write('Akışlar/Demo - Flow.md', f'---\ntitle: Demo - Flow\ntags: [tur/akis]\nkaynak_yollar: [app.py]\nkaynak_commit: {short}\n'
                                            f'dogrulandi: 2026-11-02\n---\n\nSee [[Demo]] and [[Demo - Idea|the idea]].\n\n![[diagram.png]]\n')
        self.write('Demo - Idea.md', '---\ntitle: Demo - Idea\ntags: [tur/fikir]\n---\n\nBack to [the card](Demo.md). Plain [site](https://example.com).\n')
        self.write('Demo - Old.md', '---\ntitle: Demo - Old\nkaynak_yollar: [docs]\nkaynak_commit: deadbee\ndogrulandi: 2026-10-01\n---\n\nOld.\n')
        self.target = self.projects / 'demo'

    def write(self, name, text):
        (self.old / name).write_text(text, encoding='utf-8')

    def migrate(self, *extra, source=None, repo='demo'):
        return run(MIGRATE, self.config, source or self.old, '--repo', repo, '--projects', self.projects, *extra)

    def report(self, *extra):
        result = self.migrate(*extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_the_preview_writes_nothing_and_says_what_it_would_do(self):
        report = self.report()
        self.assertFalse(report['applied'])
        self.assertFalse(self.target.exists())
        self.assertEqual(report['summary'], {'project': 1, 'compiled': 2, 'written': 1, 'verified': 2, 'links_outside': 2})

    def test_notes_land_where_brain_expects_them_with_brain_fields(self):
        self.report('--apply')
        self.assertEqual(sorted(path.relative_to(self.target).as_posix() for path in self.target.rglob('*.md')),
                         ['compiled/Demo - Flow.md', 'compiled/Demo - Old.md', 'demo.md', 'notes/Demo - Idea.md'])
        card = frontmatter(self.target / 'demo.md')
        self.assertEqual((card['type'], card['repo'], card['source_paths'], card['source_commit'], str(card['verified_on'])),
                         ('project', 'demo', ['README.md'], self.full, '2026-11-02'))
        self.assertIsNone(card['task_source'])
        self.assertEqual(card['tags'], ['tur/proje', 'proje/demo'])
        self.assertEqual(str(card['created']), '2026-08-24')
        for old_key in ('kaynak_yollar', 'kaynak_commit', 'dogrulandi'):
            self.assertNotIn(old_key, card)
        self.assertEqual(frontmatter(self.target / 'notes/Demo - Idea.md')['type'], 'written')

    def test_a_commit_the_repository_does_not_know_stays_unverified(self):
        report = self.report('--apply')
        old = frontmatter(self.target / 'compiled/Demo - Old.md')
        self.assertEqual((old['type'], old['source_paths'], old['source_commit'], old['verified_on']), ('compiled', ['docs'], None, None))
        warned = [note for note in report['notes'] if note['target'].endswith('Demo - Old.md')][0]
        self.assertTrue(any('unverified' in warning for warning in warned['warnings']))

    def test_links_follow_the_renamed_card_and_links_outside_become_plain_text(self):
        report = self.report('--apply')
        card = (self.target / 'demo.md').read_text(encoding='utf-8')
        flow = (self.target / 'compiled/Demo - Flow.md').read_text(encoding='utf-8')
        idea = (self.target / 'notes/Demo - Idea.md').read_text(encoding='utf-8')
        self.assertIn('[[Demo - Flow]]', card)
        self.assertIn('- Projeler MOC', card)
        self.assertIn('[[demo|Demo]]', flow)
        self.assertIn('[[Demo - Idea|the idea]]', flow)
        self.assertNotIn('![[diagram.png]]', flow)
        self.assertIn('[[demo|the card]]', idea)
        self.assertIn('[site](https://example.com)', idea)
        outside = [link for note in report['notes'] for link in note['links_outside']]
        self.assertEqual(sorted(outside), ['![[diagram.png]]', '[[Projeler MOC]]'])

    def test_the_result_passes_brains_own_checks_and_the_source_check_works(self):
        self.report('--apply')
        self.assertEqual(json.loads(run(LINT, self.config, self.projects).stdout)['findings'], [])
        self.assertEqual(json.loads(run(LINKS, self.projects).stdout)['findings'], [])
        flow = self.target / 'compiled/Demo - Flow.md'
        self.assertEqual(json.loads(run(SOURCES, self.config, flow).stdout)['results'][0]['state'], 'no_tracked_source_change_detected')
        (self.repo / 'app.py').write_text('print(2)\n', encoding='utf-8')
        self.assertEqual(json.loads(run(SOURCES, self.config, flow).stdout)['results'][0]['state'], 'review_needed')

    def test_the_old_vault_is_never_changed(self):
        before = digest(self.old)
        self.report('--apply')
        self.assertEqual(digest(self.old), before)

    def test_refusals_change_nothing(self):
        (self.old / 'Copy').mkdir()
        cases = {
            'unmapped repository': (lambda: self.migrate(repo='other'), 'not mapped'),
            'duplicate names': (lambda: (self.write('Copy/Demo - Old.md', 'x\n'), self.migrate())[1], 'share a name'),
        }
        for name, (call, fragment) in cases.items():
            with self.subTest(name):
                result = call()
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertIn(fragment, result.stderr)
                self.assertFalse(self.target.exists())
        (self.old / 'Copy/Demo - Old.md').unlink()
        self.target.mkdir()
        (self.target / 'mine.md').write_text('mine\n', encoding='utf-8')
        result = self.migrate('--apply')
        self.assertEqual(result.returncode, 2)
        self.assertIn('nothing is merged', result.stderr)
        self.assertEqual([path.name for path in self.target.iterdir()], ['mine.md'])

    def test_a_file_that_appears_during_the_write_is_kept_and_the_rest_is_undone(self):
        spec = importlib.util.spec_from_file_location('migrate_under_test', MIGRATE)
        module = importlib.util.module_from_spec(spec)
        with patch.object(sys, 'path', [str(ROOT / 'core/scripts'), *sys.path]):
            spec.loader.exec_module(module)
            config = module.load_config(self.config)
        destination, items = module.plan(config, self.old, 'demo', self.projects, None)
        raced = Path(items[-1]['target'])

        def racing_open(path, *args, **kwargs):
            if Path(path) == raced and not raced.exists():
                raced.write_text('mine\n', encoding='utf-8')
            return builtins.open(path, *args, **kwargs)

        module.open = racing_open
        with self.assertRaises(FileExistsError):
            module.apply(destination, items)
        self.assertEqual(raced.read_text(encoding='utf-8'), 'mine\n')
        self.assertEqual([path for path in destination.rglob('*.md')], [raced])

    def test_the_card_must_be_clear_or_named(self):
        (self.old / 'Demo.md').rename(self.old / 'Overview.md')
        result = self.migrate()
        self.assertEqual(result.returncode, 2)
        self.assertIn('--card', result.stderr)
        report = self.report('--card', 'Overview.md', '--apply')
        self.assertEqual(report['summary']['project'], 1)
        self.assertEqual(frontmatter(self.target / 'demo.md')['title'], 'Demo')

    def test_v2_brain_toml_with_machines_flag_and_configuration_error_message(self):
        brain = self.vault / 'brain.toml'
        brain.write_text(
            'schema_version = 2\n\n[vault]\nname = "Demo Vault"\nid = "demo-vault"\n\n'
            '[preferences]\nreading_language = "tr"\nreply_language = "tr"\ntime_zone = "Europe/Istanbul"\n\n'
            '[repos.demo]\ndescription = "Demo"\n',
            encoding='utf-8',
        )
        machines = self.vault.parent / 'machines.toml'
        machines.write_text(
            'schema_version = 1\n\n[workspace]\nproject_root = "repos"\n\n[repos.demo]\npath = "demo"\n',
            encoding='utf-8',
        )
        env = dict(os.environ, UZIME_BRAIN_MACHINES='')
        unmapped = subprocess.run(
            [sys.executable, '-B', str(MIGRATE), str(brain), str(self.old), '--repo', 'demo', '--projects', str(self.projects)],
            capture_output=True, text=True, encoding='utf-8', env=env,
        )
        self.assertEqual(unmapped.returncode, 2)
        self.assertIn('not mapped in configuration', unmapped.stderr)

        mapped = run(MIGRATE, brain, self.old, '--machines', machines, '--repo', 'demo', '--projects', self.projects, '--apply')
        self.assertEqual(mapped.returncode, 0, mapped.stderr)
        self.assertEqual(json.loads(run(LINT, brain, self.projects, '--machines', machines).stdout)['findings'], [])

    def test_junction_and_symlink_subfolders_inside_old_vault_never_leak_outside_files(self):
        outside = self.old.parent / 'outside_secret'
        outside.mkdir(parents=True)
        (outside / 'secret.md').write_text('---\ntitle: Secret\n---\nTop secret outside vault.\n', encoding='utf-8')
        if os.name == 'nt':
            import _winapi

            junc = self.old / 'junc_sub'
            _winapi.CreateJunction(str(outside), str(junc))
            self.addCleanup(lambda: os.rmdir(junc) if junc.exists() or os.path.lexists(junc) else None)
            card_escape = self.migrate('--card', 'junc_sub/secret.md')
            self.assertEqual(card_escape.returncode, 2)
            report = self.report('--apply')
            sources = [Path(item['source']).name for item in report['notes']]
            self.assertNotIn('secret.md', sources)
            self.assertEqual(list(self.target.rglob('*secret*')), [])

            root_junc = self.old.parent / 'junc_root'
            _winapi.CreateJunction(str(self.old), str(root_junc))
            self.addCleanup(lambda: os.rmdir(root_junc) if root_junc.exists() or os.path.lexists(root_junc) else None)
            root_res = self.migrate(source=root_junc)
            self.assertEqual(root_res.returncode, 2)
            self.assertIn('symbolic link', root_res.stderr)
        else:
            sys.path.insert(0, str(ROOT / 'core/scripts'))
            import _common
            import migrate as migrate_mod

            linked_sub = self.old / 'linked_sub'
            linked_sub.mkdir()
            (linked_sub / 'secret.md').write_text('---\ntitle: Secret\n---\nSecret.\n', encoding='utf-8')
            real_is_link = _common.is_link
            linked_targets = {linked_sub, linked_sub.resolve()}
            fake_is_link = lambda p: Path(p) in linked_targets or Path(p).resolve() in linked_targets or real_is_link(p)
            with patch.object(_common, 'is_link', fake_is_link), patch.object(migrate_mod, 'is_link', fake_is_link):
                _, items = migrate_mod.plan(migrate_mod.load_config(self.config), self.old, 'demo', self.projects, None)
            self.assertNotIn('secret.md', [Path(item['source']).name for item in items])


class MigrateWiringTests(unittest.TestCase):
    def test_add_project_offers_the_conversion_with_a_preview(self):
        skill = (ROOT / 'core/skills/add-project/SKILL.md').read_text(encoding='utf-8')
        for phrase in ('core/scripts/migrate.py', 'without `--apply`', 'never changes the old vault'):
            self.assertIn(phrase, skill)


if __name__ == '__main__':
    unittest.main()
