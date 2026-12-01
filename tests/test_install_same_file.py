import importlib.util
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
INSTALL = ROOT / 'core/scripts/install.py'
SYMLINKS = skip_without_symlinks
NAMES = ('working-principles', 'no-code-comments', 'conventional-commits')


def load_install():
    spec = importlib.util.spec_from_file_location('install_under_test', INSTALL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SameFileTests(unittest.TestCase):
    """Several items aimed at one target must be planned in order and must never overwrite each other."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.home = self.base / 'home'
        (self.home / '.claude').mkdir(parents=True)
        self.state = self.base / 'vault/.local/install'
        self.target = self.home / '.claude/CLAUDE.md'
        self.sources = {}
        for name in NAMES:
            self.sources[name] = self.base / f'{name}.md'
            self.sources[name].write_text(f'Rule text of {name}.\n', encoding='utf-8')

    def spec(self, *items):
        parts = ['schema_version = 1\n']
        for item in items:
            parts.append('[[item]]\n' + ''.join(f'{key} = {json.dumps(str(value))}\n' for key, value in item.items()))
        path = self.base / 'install.toml'
        path.write_text('\n'.join(parts), encoding='utf-8')
        return path

    def blocks(self, target=None):
        return [{'id': name, 'kind': 'block', 'target': target or self.target, 'source': self.sources[name]} for name in NAMES]

    def run_install(self, *args):
        return subprocess.run([sys.executable, '-B', str(INSTALL), *map(str, args)], cwd=self.base, capture_output=True, text=True)

    def plan(self, spec):
        result = self.run_install('plan', spec)
        return result, json.loads(result.stdout)

    def apply(self, spec):
        plan = self.plan(spec)[1]
        return self.run_install('apply', spec, '--state', self.state, '--plan-hash', plan['plan_hash'])

    def status(self):
        return json.loads(self.run_install('status', '--state', self.state).stdout)['runs'][-1]['items']

    def assert_all_blocks_present(self, path):
        text = path.read_text(encoding='utf-8')
        for name in NAMES:
            self.assertIn(f'BEGIN uzime-brain:{name} ', text, f'{name} block missing from:\n{text}')
            self.assertIn(f'Rule text of {name}.', text)

    def test_three_blocks_into_a_new_file_plan_create_then_append_and_all_survive(self):
        spec = self.spec(*self.blocks())
        result, plan = self.plan(spec)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([step['action'] for step in plan['steps']], ['create_file', 'append_block', 'append_block'])
        self.assertFalse(self.target.exists(), 'planning must write nothing')
        applied = self.apply(spec)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assert_all_blocks_present(self.target)
        self.assertTrue(all(item['present_and_unmodified'] for item in self.status()), self.status())

    def test_a_second_run_changes_nothing(self):
        spec = self.spec(*self.blocks())
        self.assertEqual(self.apply(spec).returncode, 0)
        before = self.target.read_bytes()
        _, plan = self.plan(spec)
        self.assertEqual([step['action'] for step in plan['steps']], ['unchanged'] * 3)
        self.assertEqual(json.loads(self.apply(spec).stdout)['status'], 'nothing_to_do')
        self.assertEqual(self.target.read_bytes(), before)

    def test_rollback_removes_a_file_all_three_blocks_created(self):
        spec = self.spec(*self.blocks())
        self.assertEqual(self.apply(spec).returncode, 0)
        rolled = self.run_install('rollback', '--state', self.state)
        self.assertEqual(rolled.returncode, 0, rolled.stdout + rolled.stderr)
        self.assertFalse(self.target.exists())

    def test_blocks_into_an_existing_file_keep_its_content_and_roll_back_to_the_same_bytes(self):
        self.target.write_bytes(b'My own rules.\n')
        spec = self.spec(*self.blocks())
        _, plan = self.plan(spec)
        self.assertEqual([step['action'] for step in plan['steps']], ['append_block'] * 3)
        self.assertEqual(self.apply(spec).returncode, 0)
        self.assertTrue(self.target.read_text(encoding='utf-8').startswith('My own rules.\n'))
        self.assert_all_blocks_present(self.target)
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertEqual(self.target.read_bytes(), b'My own rules.\n')

    def test_later_items_are_planned_against_the_file_as_earlier_items_leave_it(self):
        self.target.write_bytes(b'My own rules.\n')
        _, plan = self.plan(self.spec(*self.blocks()))
        hashes = [step['current_sha256'] for step in plan['steps']]
        self.assertEqual(len(set(hashes)), 3, hashes)
        import hashlib
        self.assertEqual(hashes[0], hashlib.sha256(b'My own rules.\n').hexdigest())

    def test_two_json_settings_into_a_new_file_both_land(self):
        settings = self.home / '.claude/settings.json'
        first = {'id': 'attribution-commit', 'kind': 'json', 'target': settings}
        spec_path = self.base / 'json.toml'
        spec_path.write_text('schema_version = 1\n\n[[item]]\nid = "one"\nkind = "json"\ntarget = %s\n[item.set]\n"attribution.commit" = ""\n\n'
                             '[[item]]\nid = "two"\nkind = "json"\ntarget = %s\n[item.set]\n"attribution.pr" = ""\n'
                             % (json.dumps(str(settings)), json.dumps(str(settings))), encoding='utf-8')
        _, plan = self.plan(spec_path)
        self.assertEqual([step['action'] for step in plan['steps']], ['create_file', 'set_json'])
        self.assertEqual(self.apply(spec_path).returncode, 0)
        self.assertEqual(json.loads(settings.read_text(encoding='utf-8')), {'attribution': {'commit': '', 'pr': ''}})
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertFalse(settings.exists())
        del first

    def test_a_json_item_after_a_block_in_the_same_new_file_is_refused_not_corrupted(self):
        spec = self.spec({'id': 'rules', 'kind': 'block', 'target': self.target, 'source': self.sources['no-code-comments']})
        extra = self.base / 'both.toml'
        extra.write_text(spec.read_text(encoding='utf-8') + '\n[[item]]\nid = "j"\nkind = "json"\ntarget = %s\n[item.set]\n"a.b" = "c"\n'
                         % json.dumps(str(self.target)), encoding='utf-8')
        result, plan = self.plan(extra)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(plan['steps'][1]['action'], 'refuse')
        self.assertFalse(self.target.exists())

    @SYMLINKS
    def test_two_links_to_one_new_path(self):
        source_a, source_b = self.base / 'a', self.base / 'b'
        source_a.mkdir()
        source_b.mkdir()
        link = self.home / 'skill-link'
        same = self.base / 'same.toml'
        same.write_text('schema_version = 1\n\n' + '\n'.join(
            f'[[item]]\nid = "{name}"\nkind = "link"\ntarget = {json.dumps(str(link))}\nsource = {json.dumps(str(source_a))}\n' for name in ('one', 'two')),
            encoding='utf-8')
        self.assertEqual([step['action'] for step in self.plan(same)[1]['steps']], ['create_link', 'unchanged'])
        different = self.base / 'different.toml'
        different.write_text('schema_version = 1\n\n[[item]]\nid = "one"\nkind = "link"\ntarget = %s\nsource = %s\n\n'
                             '[[item]]\nid = "two"\nkind = "link"\ntarget = %s\nsource = %s\n'
                             % tuple(json.dumps(str(v)) for v in (link, source_a, link, source_b)), encoding='utf-8')
        result, plan = self.plan(different)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(plan['steps'][1]['action'], 'refuse')
        self.assertFalse(os.path.lexists(link))

    def test_create_file_never_replaces_a_file_that_appeared_after_the_preview(self):
        """The apply step itself must refuse, independently of the plan hash."""
        install = load_install()
        item = {'id': 'working-principles', 'kind': 'block', 'target': self.target, 'source': self.sources['working-principles'],
                'content': 'Rule text of working-principles.\n'}
        self.target.write_bytes(b'Someone else wrote this first.\n')
        with self.assertRaises(install.Refusal):
            install.apply_step(item, {'action': 'create_file', 'target': str(self.target)}, self.base / 'backups')
        self.assertEqual(self.target.read_bytes(), b'Someone else wrote this first.\n')
        json_item = {'id': 'j', 'kind': 'json', 'target': self.target, 'source': None, 'set': {'a.b': 'c'}}
        with self.assertRaises(install.Refusal):
            install.apply_step(json_item, {'action': 'create_file', 'target': str(self.target)}, self.base / 'backups')
        self.assertEqual(self.target.read_bytes(), b'Someone else wrote this first.\n')

    def test_the_rules_tool_spec_installs_every_chosen_rule_into_a_new_file(self):
        """The Setup path: rules.py writes one item per rule and per target, and all must end up installed."""
        spec = self.base / 'rules.toml'
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'core/scripts/rules.py'), 'spec', '--rule', 'working-principles', '--rule', 'no-code-comments',
                                 '--rule', 'conventional-commits', '--target', f'claude={self.target}', '--output', str(spec)],
                                cwd=self.base, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        applied = self.apply(spec)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        text = self.target.read_text(encoding='utf-8')
        self.assertEqual(text.count('BEGIN uzime-brain:'), 3, text)
        self.assertTrue(all(item['present_and_unmodified'] for item in self.status()))


class DocumentationTests(unittest.TestCase):
    def test_install_guide_describes_ordered_planning_and_the_exclusive_create(self):
        guide = (ROOT / 'core/install.md').read_bytes().decode().replace('\r\n', '\n')
        for phrase in ('**Several items on one target.**', 'planned in the order of the spec', 'show `create_file` once and `append_block`',
                       'refuses, with the run rolled back, rather than replace a file that appeared after the preview'):
            self.assertIn(phrase, guide)

    def test_setup_verifies_with_status_before_reporting(self):
        skill = (ROOT / 'core/skills/setup/SKILL.md').read_bytes().decode().replace('\r\n', '\n')
        for phrase in ('Verify before you report', '`present_and_unmodified` is true', 'Never report "applied" from the apply output alone'):
            self.assertIn(phrase, skill)


if __name__ == '__main__':
    unittest.main()
