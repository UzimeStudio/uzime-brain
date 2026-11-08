import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / 'core/scripts/rules.py'
INSTALL = ROOT / 'core/scripts/install.py'
FRAGMENTS = ROOT / 'core/rules'


class CatalogTests(unittest.TestCase):
    def catalog(self):
        with (FRAGMENTS / 'catalog.toml').open('rb') as stream:
            return tomllib.load(stream)['rule']

    def test_defaults_follow_decision_0015(self):
        defaults = {rule['id'] for rule in self.catalog() if rule['default']}
        self.assertEqual(defaults, {'working-principles'})

    def test_every_fragment_is_in_the_catalog_and_the_reverse(self):
        listed = {rule['file'] for rule in self.catalog()}
        on_disk = {path.name for path in FRAGMENTS.glob('*.md')}
        self.assertEqual(listed, on_disk)

    def test_fragments_are_short_plain_english_without_shouting_or_markers(self):
        for rule in self.catalog():
            text = (FRAGMENTS / rule['file']).read_text(encoding='utf-8')
            with self.subTest(rule=rule['id']):
                self.assertLessEqual(len(text), 1200)
                text.encode('ascii')
                for word in ('MUST', 'NEVER', 'ALWAYS', 'CRITICAL'):
                    self.assertNotIn(word, text)
                self.assertNotIn('uzime-brain', text)
                self.assertNotIn('<!--', text)
                self.assertTrue(text.strip())

    def test_summaries_do_not_claim_measured_benefits(self):
        for rule in self.catalog():
            summary = rule['summary'].lower()
            for claim in ('saves', 'faster', 'improves', 'better results'):
                self.assertNotIn(claim, summary, rule['id'])


class SpecTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.home = self.base / 'home'
        (self.home / '.claude').mkdir(parents=True)
        (self.home / '.codex').mkdir()
        self.claude = self.home / '.claude/CLAUDE.md'
        self.codex = self.home / '.codex/AGENTS.md'
        self.spec = self.base / 'install.toml'

    def run_rules(self, *args):
        return subprocess.run([sys.executable, '-B', str(RULES), *map(str, args)], capture_output=True, text=True)

    def run_install(self, *args):
        return subprocess.run([sys.executable, '-B', str(INSTALL), *map(str, args)], capture_output=True, text=True)

    def test_list_shows_defaults_and_sizes(self):
        rules = json.loads(self.run_rules('list').stdout)['rules']
        self.assertEqual([rule['id'] for rule in rules], ['working-principles', 'no-code-comments', 'conventional-commits'])
        self.assertTrue(all(rule['characters'] > 0 for rule in rules))

    def test_spec_installs_nothing_and_previews_as_creates(self):
        result = self.run_rules('spec', '--defaults', '--target', f'claude={self.claude}', '--target', f'codex={self.codex}',
                                '--output', self.spec)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.claude.exists() or self.codex.exists())
        plan = json.loads(self.run_install('plan', self.spec).stdout)
        self.assertEqual([(s['id'], s['action']) for s in plan['steps']],
                         [('working-principles-claude', 'create_file'), ('working-principles-codex', 'create_file')])

    def test_explicit_choice_beats_defaults_and_order_is_kept(self):
        self.assertEqual(self.run_rules('spec', '--rule', 'conventional-commits', '--rule', 'no-code-comments',
                                        '--target', f'claude={self.claude}', '--output', self.spec).returncode, 0)
        ids = [item['id'] for item in tomllib.loads(self.spec.read_text(encoding='utf-8'))['item']]
        self.assertEqual(ids, ['conventional-commits-claude', 'no-code-comments-claude'])

    def test_full_chain_preview_apply_rollback(self):
        self.claude.write_text('# Mine\n', encoding='utf-8')
        self.run_rules('spec', '--defaults', '--rule', 'no-code-comments', '--target', f'claude={self.claude}', '--output', self.spec)
        plan_hash = json.loads(self.run_install('plan', self.spec).stdout)['plan_hash']
        state = self.base / 'state'
        self.assertEqual(self.run_install('apply', self.spec, '--state', state, '--plan-hash', plan_hash).returncode, 0)
        text = self.claude.read_text(encoding='utf-8')
        self.assertIn('Think before coding.', text)
        self.assertIn('Do not write code comments.', text)
        self.assertNotIn('Conventional Commits', text)
        self.assertEqual(self.run_install('rollback', '--state', state).returncode, 0)
        self.assertEqual(self.claude.read_text(encoding='utf-8'), '# Mine\n')

    def test_refusals_write_nothing(self):
        target = f'claude={self.claude}'
        cases = {
            'no choice': ['spec', '--target', target, '--output', self.spec],
            'unknown rule': ['spec', '--rule', 'tabs-only', '--target', target, '--output', self.spec],
            'no target': ['spec', '--defaults', '--output', self.spec],
            'relative target': ['spec', '--defaults', '--target', 'claude=CLAUDE.md', '--output', self.spec],
            'bad label': ['spec', '--defaults', '--target', f'Claude Code={self.claude}', '--output', self.spec],
            'duplicate label': ['spec', '--defaults', '--target', target, '--target', f'claude={self.codex}', '--output', self.spec],
            'missing folder': ['spec', '--defaults', '--target', target, '--output', self.base / 'nowhere/install.toml'],
        }
        for name, args in cases.items():
            with self.subTest(name=name):
                self.assertEqual(self.run_rules(*args).returncode, 2, name)
        self.assertFalse(self.spec.exists())

    def test_existing_spec_is_never_overwritten(self):
        self.spec.write_text('mine\n', encoding='utf-8')
        result = self.run_rules('spec', '--defaults', '--target', f'claude={self.claude}', '--output', self.spec)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.spec.read_text(encoding='utf-8'), 'mine\n')


if __name__ == '__main__':
    unittest.main()
