import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _platform import skip_without_symlinks  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'core/scripts'))
import install as install_mod  # noqa: E402
INSTALL = ROOT / 'core/scripts/install.py'
RULES = 'Write the least code.\nTouch only what is needed.\n'
SYMLINKS = skip_without_symlinks


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.home = self.base / 'home'
        (self.home / '.claude').mkdir(parents=True)
        self.state = self.base / 'vault/.local/install'
        self.rules = self.base / 'rules.md'
        self.rules.write_text(RULES, encoding='utf-8')
        self.claude = self.home / '.claude/CLAUDE.md'

    def spec(self, *items):
        parts = ['schema_version = 1\n']
        for item in items:
            parts.append('[[item]]\n' + ''.join(f'{key} = {json.dumps(str(value))}\n' for key, value in item.items()))
        path = self.base / 'install.toml'
        path.write_text('\n'.join(parts), encoding='utf-8')
        return path

    def block(self, target=None, item_id='code-rules', source=None):
        return {'id': item_id, 'kind': 'block', 'target': target or self.claude, 'source': source or self.rules}

    def run_install(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        prev_cwd = os.getcwd()
        os.chdir(self.base)
        try:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                try:
                    code = install_mod.main([str(a) for a in args])
                except SystemExit as exc:
                    code = exc.code if isinstance(exc.code, int) else 2
        finally:
            os.chdir(prev_cwd)
        return subprocess.CompletedProcess(args=[str(INSTALL), *map(str, args)], returncode=code, stdout=stdout.getvalue(), stderr=stderr.getvalue())

    def run_install_cli(self, *args):
        return subprocess.run([sys.executable, '-B', str(INSTALL), *map(str, args)], cwd=self.base, capture_output=True, text=True)

    def plan(self, spec):
        result = self.run_install('plan', spec)
        return result, json.loads(result.stdout)

    def apply(self, spec, plan_hash=None):
        if plan_hash is None:
            plan_hash = self.plan(spec)[1]['plan_hash']
        return self.run_install('apply', spec, '--state', self.state, '--plan-hash', plan_hash)

    def rollback(self, *extra):
        return self.run_install('rollback', '--state', self.state, *extra)

    def test_plan_writes_nothing_and_binds_the_hash(self):
        spec = self.spec(self.block())
        result = self.run_install_cli('plan', spec)
        plan = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(plan['steps'][0]['action'], 'create_file')
        self.assertFalse(self.claude.exists())
        self.assertFalse(self.state.exists())
        self.assertEqual(self.plan(spec)[1]['plan_hash'], plan['plan_hash'])

    def test_apply_needs_the_previewed_hash(self):
        spec = self.spec(self.block())
        for bad in ('0' * 64, 'not-a-hash'):
            result = self.apply(spec, bad)
            self.assertEqual(result.returncode, 1)
            self.assertIn('plan hash', result.stderr)
        self.assertFalse(self.claude.exists())
        self.assertFalse(self.state.exists())

    def test_stale_hash_is_refused_after_the_target_changes(self):
        spec = self.spec(self.block())
        plan_hash = self.plan(spec)[1]['plan_hash']
        self.claude.write_text('appeared after preview\n', encoding='utf-8')
        self.assertEqual(self.apply(spec, plan_hash).returncode, 1)
        self.assertEqual(self.claude.read_text(encoding='utf-8'), 'appeared after preview\n')

    def test_create_file_then_rollback_removes_it(self):
        spec = self.spec(self.block())
        self.assertEqual(self.apply(spec).returncode, 0)
        text = self.claude.read_text(encoding='utf-8')
        self.assertIn(RULES, text)
        self.assertTrue(text.startswith('<!-- BEGIN uzime-brain:code-rules sha256='))
        self.assertEqual(self.rollback().returncode, 0)
        self.assertFalse(self.claude.exists())

    def test_append_preserves_existing_content_and_rollback_restores_bytes(self):
        for original in (b'# Mine\nMy rule.\n', b'# Mine\nno trailing newline', b'# Mine\n\n', b''):
            with self.subTest(original=original):
                self.claude.write_bytes(original)
                spec = self.spec(self.block())
                self.assertEqual(self.apply(spec).returncode, 0)
                after = self.claude.read_bytes()
                self.assertTrue(after.startswith(original))
                self.assertIn(RULES.encode(), after)
                backup = next((self.state / 'backups').rglob('code-rules.bak'))
                self.assertEqual(backup.read_bytes(), original)
                self.assertEqual(self.rollback().returncode, 0)
                if original:
                    self.assertEqual(self.claude.read_bytes(), original)
                else:
                    self.assertFalse(self.claude.exists() and self.claude.stat().st_size)
                    self.claude.unlink(missing_ok=True)
                shutil.rmtree(self.state)

    def test_second_apply_changes_nothing_and_update_replaces_only_the_block(self):
        self.claude.write_text('# Mine\nBefore.\n', encoding='utf-8')
        spec = self.spec(self.block())
        self.assertEqual(self.apply(spec).returncode, 0)
        again = self.apply(spec)
        self.assertEqual(json.loads(again.stdout)['status'], 'nothing_to_do')
        self.claude.write_text(self.claude.read_text(encoding='utf-8') + 'After.\n', encoding='utf-8')
        self.rules.write_text('New rules only.\n', encoding='utf-8')
        self.assertEqual(self.plan(spec)[1]['steps'][0]['action'], 'replace_block')
        self.assertEqual(self.apply(spec).returncode, 0)
        text = self.claude.read_text(encoding='utf-8')
        self.assertIn('New rules only.', text)
        self.assertNotIn('Write the least code.', text)
        self.assertTrue(text.startswith('# Mine\nBefore.\n'))
        self.assertTrue(text.endswith('After.\n'))
        self.assertEqual(self.rollback().returncode, 0)
        restored = self.claude.read_text(encoding='utf-8')
        self.assertIn('Write the least code.', restored)
        self.assertNotIn('New rules only.', restored)
        self.assertTrue(restored.endswith('After.\n'))

    def test_hand_edited_block_blocks_the_whole_plan(self):
        other = self.home / '.claude/OTHER.md'
        spec = self.spec(self.block(), self.block(other, 'second'))
        self.assertEqual(self.apply(spec).returncode, 0)
        text = self.claude.read_text(encoding='utf-8').replace('least code', 'MOST code')
        self.claude.write_text(text, encoding='utf-8')
        other.unlink()
        self.rules.write_text('Different.\n', encoding='utf-8')
        result, plan = self.plan(spec)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(plan['steps'][0]['action'], 'refuse')
        self.assertEqual(self.apply(spec, plan['plan_hash']).returncode, 1)
        self.assertFalse(other.exists())
        self.assertEqual(self.claude.read_text(encoding='utf-8'), text)

    def test_line_endings_crlf_kept_and_mixed_refused(self):
        self.claude.write_bytes(b'# Mine\r\nLine.\r\n')
        spec = self.spec(self.block())
        self.assertEqual(self.apply(spec).returncode, 0)
        data = self.claude.read_bytes()
        self.assertNotIn(b'\n', data.replace(b'\r\n', b''))
        self.assertEqual(self.rollback().returncode, 0)
        self.assertEqual(self.claude.read_bytes(), b'# Mine\r\nLine.\r\n')
        self.claude.write_bytes(b'one\r\ntwo\n')
        self.assertEqual(self.plan(spec)[1]['steps'][0]['action'], 'refuse')

    def test_unreadable_and_odd_targets_are_refused(self):
        self.claude.write_bytes(b'\xff\xfe binary')
        self.assertEqual(self.plan(self.spec(self.block()))[1]['steps'][0]['action'], 'refuse')
        folder = self.home / '.claude/a-folder'
        folder.mkdir()
        self.assertEqual(self.plan(self.spec(self.block(folder)))[1]['steps'][0]['action'], 'refuse')
        missing = self.home / 'nowhere/CLAUDE.md'
        self.assertEqual(self.plan(self.spec(self.block(missing)))[1]['steps'][0]['action'], 'refuse')

    @SYMLINKS
    def test_symlinked_target_is_never_written_through(self):
        real = self.base / 'dotfiles.md'
        real.write_text('real\n', encoding='utf-8')
        self.claude.symlink_to(real)
        plan = self.plan(self.spec(self.block()))[1]
        self.assertEqual(plan['steps'][0]['action'], 'refuse')
        self.assertEqual(real.read_text(encoding='utf-8'), 'real\n')

    @SYMLINKS
    def test_links_create_unchanged_refuse_and_roll_back(self):
        skill = self.base / 'skills/update-project-note'
        skill.mkdir(parents=True)
        (self.home / '.claude/skills').mkdir()
        target = self.home / '.claude/skills/update-project-note'
        link = {'id': 'skill', 'kind': 'link', 'target': target, 'source': skill}
        spec = self.spec(link)
        self.assertEqual(self.plan(spec)[1]['steps'][0]['action'], 'create_link')
        self.assertEqual(self.apply(spec).returncode, 0)
        self.assertEqual(target.resolve(), skill.resolve())
        self.assertEqual(self.plan(spec)[1]['steps'][0]['action'], 'unchanged')
        self.assertEqual(self.rollback().returncode, 0)
        self.assertFalse(os.path.lexists(target))
        target.mkdir()
        self.assertEqual(self.plan(spec)[1]['steps'][0]['action'], 'refuse')
        self.assertTrue(target.is_dir())
        target.rmdir()
        link['target'] = self.home / 'no-parent/skill'
        self.assertEqual(self.plan(self.spec(link))[1]['steps'][0]['action'], 'refuse')

    def test_rollback_does_not_touch_a_hand_edited_block(self):
        self.claude.write_text('# Mine\n', encoding='utf-8')
        self.assertEqual(self.apply(self.spec(self.block())).returncode, 0)
        edited = self.claude.read_text(encoding='utf-8').replace('least code', 'MOST code')
        self.claude.write_text(edited, encoding='utf-8')
        result = self.rollback()
        self.assertEqual(result.returncode, 1)
        self.assertIn('edited or removed', result.stdout)
        self.assertEqual(self.claude.read_text(encoding='utf-8'), edited)
        status = json.loads(self.run_install('status', '--state', self.state).stdout)
        self.assertFalse(status['runs'][0]['items'][0]['present_and_unmodified'])

    def test_rollback_keeps_user_text_added_after_install(self):
        self.claude.write_text('# Mine\n', encoding='utf-8')
        self.assertEqual(self.apply(self.spec(self.block())).returncode, 0)
        self.claude.write_text(self.claude.read_text(encoding='utf-8') + 'Added later.\n', encoding='utf-8')
        self.assertEqual(self.rollback().returncode, 0)
        self.assertEqual(self.claude.read_text(encoding='utf-8'), '# Mine\nAdded later.\n')

    def test_created_file_with_user_text_added_is_kept(self):
        self.assertEqual(self.apply(self.spec(self.block())).returncode, 0)
        self.claude.write_text(self.claude.read_text(encoding='utf-8') + 'Mine now.\n', encoding='utf-8')
        self.assertEqual(self.rollback().returncode, 0)
        self.assertEqual(self.claude.read_text(encoding='utf-8').strip(), 'Mine now.')

    def test_status_and_double_rollback(self):
        self.assertEqual(self.apply(self.spec(self.block())).returncode, 0)
        status = json.loads(self.run_install('status', '--state', self.state).stdout)
        self.assertTrue(status['runs'][0]['items'][0]['present_and_unmodified'])
        self.assertEqual(self.rollback().returncode, 0)
        self.assertEqual(self.rollback().returncode, 1)

    def test_failure_midway_rolls_back_earlier_items(self):
        other = self.home / '.claude/OTHER.md'
        spec = self.spec(self.block(), self.block(other, 'second'))
        runner = self.base / 'run.py'
        runner.write_text(f'''import sys
sys.path.insert(0, {str(ROOT / "core/scripts")!r})
import install
real = install.apply_step
def fake(item, step, backups):
    if item["id"] == "second":
        raise OSError("disk full")
    return real(item, step, backups)
install.apply_step = fake
sys.exit(install.main())
''', encoding='utf-8')
        plan_hash = self.plan(spec)[1]['plan_hash']
        result = subprocess.run([sys.executable, '-B', str(runner), 'apply', str(spec), '--state', str(self.state),
                                 '--plan-hash', plan_hash], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('rolled back', result.stderr)
        self.assertFalse(self.claude.exists())
        self.assertFalse(other.exists())
        self.assertFalse((self.state / 'ledger.json').exists())

    def test_state_inside_the_product_is_refused(self):
        self.addCleanup(shutil.rmtree, ROOT / 'core/state', True)
        spec = self.spec(self.block())
        plan_hash = self.plan(spec)[1]['plan_hash']
        result = subprocess.run([sys.executable, '-B', str(INSTALL), 'apply', str(spec), '--state', str(ROOT / 'core/state'),
                                 '--plan-hash', plan_hash], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('outside the product', result.stderr)
        self.assertFalse((ROOT / 'core/state').exists())
        self.assertFalse(self.claude.exists())

    def test_existing_temp_named_file_survives_updates(self):
        self.claude.write_text('# Mine\n', encoding='utf-8')
        sibling = self.claude.with_name(self.claude.name + '.uzime-tmp')
        sibling.write_text('Unrelated draft', encoding='utf-8')
        self.assertEqual(self.apply(self.spec(self.block())).returncode, 0)
        self.assertEqual(sibling.read_text(encoding='utf-8'), 'Unrelated draft')

    @SYMLINKS
    def test_existing_temp_symlink_cannot_redirect_an_update(self):
        self.claude.write_text('# Mine\n', encoding='utf-8')
        victim = self.base / 'unrelated.md'
        victim.write_text('Keep this', encoding='utf-8')
        self.claude.with_name(self.claude.name + '.uzime-tmp').symlink_to(victim)
        self.assertEqual(self.apply(self.spec(self.block())).returncode, 0)
        self.assertEqual(victim.read_text(encoding='utf-8'), 'Keep this')
        self.assertFalse(self.claude.is_symlink())

    def test_ledger_save_failure_restores_modified_targets(self):
        self.claude.write_text('My original rules\n', encoding='utf-8')
        spec = self.spec(self.block())
        runner = self.base / 'ledger_failure.py'
        runner.write_text(f"""import sys
sys.path.insert(0, {str(ROOT / "core/scripts")!r})
import install
def fail(*args):
    raise OSError("ledger disk full")
install.save_ledger = fail
sys.exit(install.main())
""", encoding='utf-8')
        result = subprocess.run([sys.executable, str(runner), 'apply', str(spec), '--state', str(self.state),
                                 '--plan-hash', self.plan(spec)[1]['plan_hash']], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('rolled back', result.stderr)
        self.assertEqual(self.claude.read_text(encoding='utf-8'), 'My original rules\n')
        self.assertFalse((self.state / 'ledger.json').exists())

    def test_invalid_ledger_is_refused_before_any_target_write(self):
        for contents in ('not JSON', '{}', '{"runs": {}}', '{"runs": [null]}'):
            with self.subTest(contents=contents):
                self.state.mkdir(parents=True, exist_ok=True)
                (self.state / 'ledger.json').write_text(contents, encoding='utf-8')
                result = self.apply(self.spec(self.block()))
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.claude.exists())
                self.assertEqual((self.state / 'ledger.json').read_text(encoding='utf-8'), contents)

    def test_partial_rollback_can_resume_after_resolving_the_conflict(self):
        other = self.home / '.claude/OTHER.md'
        self.assertEqual(self.apply(self.spec(self.block(), self.block(other, 'second'))).returncode, 0)
        installed = self.claude.read_text(encoding='utf-8')
        self.claude.write_text(installed.replace('least code', 'MOST code'), encoding='utf-8')
        self.assertEqual(self.rollback().returncode, 1)
        self.assertFalse(other.exists())
        self.claude.write_text(installed, encoding='utf-8')
        result = self.rollback()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.claude.exists())
        ledger = json.loads((self.state / 'ledger.json').read_text(encoding='utf-8'))
        self.assertTrue(ledger['runs'][-1]['rolled_back'])

    def test_spec_validation(self):
        bad = {
            'duplicate id': [self.block(), self.block(self.home / '.claude/B.md')],
            'unknown kind': [{'id': 'x', 'kind': 'copy', 'target': self.claude, 'source': self.rules}],
            'bad id': [self.block(item_id='Bad Id')],
            'relative target': [self.block(target='relative/CLAUDE.md')],
            'missing source': [self.block(source=self.base / 'nope.md')],
        }
        for name, items in bad.items():
            with self.subTest(name=name):
                result = self.run_install('plan', self.spec(*items))
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        marked = self.base / 'marked.md'
        marked.write_text('<!-- BEGIN uzime-brain:evil sha256=x -->\n', encoding='utf-8')
        self.assertEqual(self.run_install('plan', self.spec(self.block(source=marked))).returncode, 1)
        huge = self.base / 'huge.md'
        huge.write_text('x' * 70000, encoding='utf-8')
        self.assertEqual(self.run_install('plan', self.spec(self.block(source=huge))).returncode, 1)

    def test_relative_source_resolves_from_the_spec_folder(self):
        spec = self.spec({'id': 'rel', 'kind': 'block', 'target': self.claude, 'source': 'rules.md'})
        self.assertEqual(self.plan(spec)[0].returncode, 0)

    def test_nothing_outside_the_listed_targets_and_state_changes(self):
        bystander = self.home / '.claude/settings.json'
        bystander.write_text('{"keep": true}\n', encoding='utf-8')
        self.claude.write_text('# Mine\n', encoding='utf-8')
        before = {path: path.read_bytes() for path in self.home.rglob('*') if path.is_file()}
        self.assertEqual(self.apply(self.spec(self.block())).returncode, 0)
        self.assertEqual(bystander.read_bytes(), before[bystander])
        self.assertEqual(sorted(path.name for path in self.home.rglob('*')), sorted(['.claude', 'CLAUDE.md', 'settings.json']))


if __name__ == '__main__':
    unittest.main()
