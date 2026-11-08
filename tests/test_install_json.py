import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / 'core/scripts/install.py'
HIDE = {'attribution.commit': '', 'attribution.pr': ''}


def toml_value(value):
    return json.dumps(value) if isinstance(value, str) else str(value).lower()


class JsonItemTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.home = self.base / 'home'
        (self.home / '.claude').mkdir(parents=True)
        self.settings = self.home / '.claude/settings.json'
        self.state = self.base / 'state'

    def spec(self, values=None, target=None, extra=''):
        lines = ['schema_version = 1', '', '[[item]]', 'id = "claude-attribution"', 'kind = "json"',
                 f'target = {json.dumps(str(target or self.settings))}', extra, '[item.set]']
        lines += [f'{json.dumps(key)} = {toml_value(value)}' for key, value in (HIDE if values is None else values).items()]
        path = self.base / 'install.toml'
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        return path

    def run_install(self, *args):
        return subprocess.run([sys.executable, '-B', str(INSTALL), *map(str, args)], capture_output=True, text=True)

    def plan(self, spec):
        result = self.run_install('plan', spec)
        return result, json.loads(result.stdout)

    def apply(self, spec):
        return self.run_install('apply', spec, '--state', self.state, '--plan-hash', self.plan(spec)[1]['plan_hash'])

    def rollback(self):
        return self.run_install('rollback', '--state', self.state)

    def write(self, data, indent=2, trailing=True):
        self.settings.write_text(json.dumps(data, indent=indent) + ('\n' if trailing else ''), encoding='utf-8')

    def read(self):
        return json.loads(self.settings.read_text(encoding='utf-8'))

    def test_missing_file_is_created_and_rollback_removes_it(self):
        spec = self.spec()
        self.assertEqual(self.plan(spec)[1]['steps'][0]['action'], 'create_file')
        self.assertFalse(self.settings.exists())
        self.assertEqual(self.apply(spec).returncode, 0)
        self.assertEqual(self.read(), {'attribution': {'commit': '', 'pr': ''}})
        self.assertTrue(self.settings.read_text(encoding='utf-8').endswith('}\n'))
        self.assertEqual(self.rollback().returncode, 0)
        self.assertFalse(self.settings.exists())

    def test_other_keys_order_and_indent_survive_and_rollback_restores_bytes(self):
        for indent in (2, 4):
            with self.subTest(indent=indent):
                self.write({'model': 'x', 'permissions': {'allow': ['Bash(ls)']}, 'theme': 'dark'}, indent=indent)
                original = self.settings.read_bytes()
                spec = self.spec()
                step = self.plan(spec)[1]['steps'][0]
                self.assertEqual((step['action'], [c['path'] for c in step['changes']]), ('set_json', ['attribution.commit', 'attribution.pr']))
                self.assertEqual(self.apply(spec).returncode, 0)
                data = self.read()
                self.assertEqual(list(data), ['model', 'permissions', 'theme', 'attribution'])
                self.assertEqual(data['permissions'], {'allow': ['Bash(ls)']})
                self.assertIn(' ' * indent + '"model"', self.settings.read_text(encoding='utf-8'))
                self.assertEqual(next((self.state / 'backups').rglob('claude-attribution.bak')).read_bytes(), original)
                self.assertEqual(self.rollback().returncode, 0)
                self.assertEqual(self.settings.read_bytes(), original)
                shutil.rmtree(self.state)

    def test_an_existing_different_value_is_shown_and_restored(self):
        self.write({'attribution': {'commit': 'Co-authored-by: Someone <x@example.invalid>', 'pr': ''}, 'keep': 1})
        spec = self.spec()
        changes = self.plan(spec)[1]['steps'][0]['changes']
        self.assertEqual(changes, [{'path': 'attribution.commit', 'from': 'Co-authored-by: Someone <x@example.invalid>', 'to': ''}])
        self.assertEqual(self.apply(spec).returncode, 0)
        self.assertEqual(self.read()['attribution'], {'commit': '', 'pr': ''})
        self.assertEqual(self.rollback().returncode, 0)
        self.assertEqual(self.read()['attribution']['commit'], 'Co-authored-by: Someone <x@example.invalid>')

    def test_already_set_values_are_unchanged_and_second_apply_does_nothing(self):
        self.write({'attribution': {'commit': '', 'pr': ''}})
        spec = self.spec()
        self.assertEqual(self.plan(spec)[1]['steps'][0]['action'], 'unchanged')
        self.assertEqual(json.loads(self.apply(spec).stdout)['status'], 'nothing_to_do')

    def test_types_matter_so_false_is_not_zero(self):
        self.write({'flag': 0})
        spec = self.spec({'flag': False})
        self.assertEqual(self.plan(spec)[1]['steps'][0]['action'], 'set_json')

    def test_unreadable_targets_are_refused_and_untouched(self):
        cases = {
            'comment': '{\n  // note\n  "a": 1\n}\n',
            'trailing comma': '{"a": 1,}',
            'array': '[1, 2]',
            'duplicate keys': '{"a": 1, "a": 2}',
            'parent not object': '{"attribution": "text"}',
            'not json': 'hello',
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                self.settings.write_text(text, encoding='utf-8')
                result, plan = self.plan(self.spec())
                self.assertEqual((result.returncode, plan['steps'][0]['action']), (1, 'refuse'), name)
                self.assertEqual(self.settings.read_text(encoding='utf-8'), text)

    def test_rollback_keeps_edits_made_after_install_to_other_keys(self):
        self.write({'model': 'x'})
        self.assertEqual(self.apply(self.spec()).returncode, 0)
        data = self.read()
        data['theme'] = 'light'
        self.write(data)
        self.assertEqual(self.rollback().returncode, 0)
        self.assertEqual(self.read(), {'model': 'x', 'theme': 'light'})

    def test_rollback_refuses_when_our_setting_was_changed_and_touches_nothing(self):
        self.write({'model': 'x'})
        self.assertEqual(self.apply(self.spec()).returncode, 0)
        data = self.read()
        data['attribution']['commit'] = 'my own text'
        data['attribution']['pr'] = 'also mine'
        self.write(data)
        before = self.settings.read_bytes()
        result = self.rollback()
        self.assertEqual(result.returncode, 1)
        self.assertIn('changed or removed', result.stdout)
        self.assertEqual(self.settings.read_bytes(), before)
        status = json.loads(self.run_install('status', '--state', self.state).stdout)
        self.assertFalse(status['runs'][0]['items'][0]['present_and_unmodified'])

    def test_created_file_keeps_user_keys_added_later(self):
        self.assertEqual(self.apply(self.spec()).returncode, 0)
        data = self.read()
        data['model'] = 'x'
        self.write(data)
        self.assertEqual(self.rollback().returncode, 0)
        self.assertEqual(self.read(), {'model': 'x'})

    def test_crlf_json_keeps_its_line_endings(self):
        self.settings.write_bytes(b'{\r\n  "model": "x"\r\n}\r\n')
        self.assertEqual(self.apply(self.spec()).returncode, 0)
        data = self.settings.read_bytes()
        self.assertNotIn(b'\n', data.replace(b'\r\n', b''))
        self.assertEqual(self.rollback().returncode, 0)
        self.assertEqual(self.settings.read_bytes(), b'{\r\n  "model": "x"\r\n}\r\n')

    def test_stale_plan_hash_after_the_file_changes(self):
        spec = self.spec()
        plan_hash = self.plan(spec)[1]['plan_hash']
        self.write({'changed': True})
        result = self.run_install('apply', spec, '--state', self.state, '--plan-hash', plan_hash)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.read(), {'changed': True})

    def test_spec_validation(self):
        bad = {
            'no settings': self.spec({}),
            'bad key': self.spec({'bad key!': 'x'}),
            'list value': self.spec({'a': 'x'}, extra='source = "x"'),
        }
        for name, spec in bad.items():
            with self.subTest(name=name):
                self.assertEqual(self.run_install('plan', spec).returncode, 1, name)
        spec = self.base / 'list.toml'
        spec.write_text(f'schema_version = 1\n[[item]]\nid = "x"\nkind = "json"\ntarget = {json.dumps(str(self.settings))}\n[item.set]\na = [1, 2]\n', encoding='utf-8')
        self.assertEqual(self.run_install('plan', spec).returncode, 1)

    def test_missing_folder_is_refused(self):
        spec = self.spec(target=self.home / 'nowhere/settings.json')
        self.assertEqual(self.plan(spec)[1]['steps'][0]['action'], 'refuse')


if __name__ == '__main__':
    unittest.main()
