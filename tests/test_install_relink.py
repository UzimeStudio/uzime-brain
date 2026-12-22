import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _platform import skip_without_symlinks  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / 'core/scripts/install.py'


def load_install():
    spec = importlib.util.spec_from_file_location('install_relink_under_test', INSTALL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_link(path):
    raw = os.readlink(path)
    if os.name == 'nt' and raw.startswith('\\\\?\\'):
        return '\\\\' + raw[8:] if raw.startswith('\\\\?\\UNC\\') else raw[4:]
    return raw


class RelinkTests(unittest.TestCase):
    """A skill link left by another Brain checkout is replaced only through a previewed replace_link."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.skills = self.base / 'home/.claude/skills'
        self.skills.mkdir(parents=True)
        self.old_checkout = self.base / 'testt/uzime-brain'
        (self.old_checkout / 'core/skills/setup').mkdir(parents=True)
        (self.old_checkout / 'core/skills/setup/SKILL.md').write_text('old copy\n', encoding='utf-8')
        subprocess.run(['git', 'init', '-q', str(self.old_checkout)], check=True)
        subprocess.run(['git', '-C', str(self.old_checkout), 'remote', 'add', 'origin',
                        'git@github.com:UzimeStudio/uzime-brain.git'], check=True)
        self.source = ROOT / 'core/skills/setup'
        self.target = self.skills / 'setup'
        self.state = self.base / 'state'

    def spec(self, target=None, source=None, create_folder=False):
        path = self.base / 'links.toml'
        path.write_text('schema_version = 1\n\n[[item]]\nid = "setup-claude"\nkind = "link"\ntarget = %s\nsource = %s\n%s'
                        % (json.dumps(str(target or self.target)), json.dumps(str(source or self.source)),
                           'create_folder = true\n' if create_folder else ''), encoding='utf-8')
        return path

    def run_install(self, *args):
        return subprocess.run([sys.executable, '-B', str(INSTALL), *map(str, args)], capture_output=True, text=True)

    def plan(self, spec):
        result = self.run_install('plan', spec)
        return result, json.loads(result.stdout)

    @skip_without_symlinks
    def test_a_link_into_another_checkout_is_previewed_replaced_and_rolled_back(self):
        old = self.old_checkout / 'core/skills/setup'
        self.target.symlink_to(old, target_is_directory=True)
        spec = self.spec()
        result, plan = self.plan(spec)
        self.assertEqual(result.returncode, 0, result.stdout)
        step = plan['steps'][0]
        self.assertEqual(step['action'], 'replace_link')
        self.assertEqual(step['current_link'], str(old))
        applied = self.run_install('apply', spec, '--state', self.state, '--plan-hash', plan['plan_hash'])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual(self.target.resolve(), self.source.resolve())
        status = json.loads(self.run_install('status', '--state', self.state).stdout)
        self.assertTrue(status['runs'][0]['items'][0]['present_and_unmodified'])
        self.assertEqual(self.plan(spec)[1]['steps'][0]['action'], 'unchanged')
        rolled = self.run_install('rollback', '--state', self.state)
        self.assertEqual(rolled.returncode, 0, rolled.stdout)
        self.assertEqual(read_link(self.target), str(old))

    @skip_without_symlinks
    def test_a_dangling_link_from_a_deleted_checkout_is_refused(self):
        old = self.old_checkout / 'core/skills/setup'
        self.target.symlink_to(old, target_is_directory=True)
        shutil.rmtree(self.base / 'testt')
        result, plan = self.plan(self.spec())
        self.assertEqual(result.returncode, 1)
        self.assertEqual(plan['steps'][0]['action'], 'refuse')
        self.assertEqual(read_link(self.target), str(old))

    @skip_without_symlinks
    def test_matching_path_in_an_unrelated_checkout_is_refused(self):
        subprocess.run(['git', '-C', str(self.old_checkout), 'remote', 'set-url', 'origin',
                        'https://github.com/example/another-project.git'], check=True)
        old = self.old_checkout / 'core/skills/setup'
        self.target.symlink_to(old, target_is_directory=True)
        result, plan = self.plan(self.spec())
        self.assertEqual(result.returncode, 1)
        self.assertEqual(plan['steps'][0]['action'], 'refuse')
        self.assertEqual(read_link(self.target), str(old))

    @skip_without_symlinks
    def test_relink_and_rollback_preserve_an_existing_temp_named_file(self):
        old = self.old_checkout / 'core/skills/setup'
        self.target.symlink_to(old, target_is_directory=True)
        sibling = self.target.with_name(self.target.name + '.uzime-tmp')
        sibling.write_bytes(b'user content')
        spec = self.spec()
        _, plan = self.plan(spec)
        self.assertEqual(self.run_install('apply', spec, '--state', self.state,
                                          '--plan-hash', plan['plan_hash']).returncode, 0)
        self.assertEqual(sibling.read_bytes(), b'user content')
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertEqual(sibling.read_bytes(), b'user content')
        self.assertEqual(read_link(self.target), str(old))

    def test_failed_symlink_does_not_leave_a_new_agents_folder(self):
        install = load_install()
        target = self.base / 'agents/brain-reviewer.md'
        item = dict(id='reviewer', kind='link', target=target,
                    source=ROOT / 'core/agents/brain-reviewer.md', create_folder=True)
        step = install.plan_item(item)
        with patch.object(Path, 'symlink_to', side_effect=PermissionError('symlinks unavailable')):
            with self.assertRaises(PermissionError):
                install.apply_step(item, step, self.base / 'backups')
        self.assertFalse(target.parent.exists())

    @skip_without_symlinks
    def test_links_to_anything_else_are_still_refused(self):
        other_skill = self.old_checkout / 'core/skills/other'
        other_skill.mkdir(parents=True)
        elsewhere = self.base / 'my-own-setup'
        elsewhere.mkdir()
        for current in (other_skill, elsewhere):
            with self.subTest(current=current):
                self.target.unlink(missing_ok=True)
                self.target.symlink_to(current, target_is_directory=True)
                result, plan = self.plan(self.spec())
                self.assertEqual(result.returncode, 1)
                self.assertEqual(plan['steps'][0]['action'], 'refuse')
                self.assertEqual(read_link(self.target), str(current))

    def test_a_real_folder_is_never_replaced(self):
        self.target.mkdir()
        (self.target / 'SKILL.md').write_text('mine\n', encoding='utf-8')
        result, plan = self.plan(self.spec())
        self.assertEqual(plan['steps'][0]['action'], 'refuse')
        self.assertEqual((self.target / 'SKILL.md').read_text(encoding='utf-8'), 'mine\n')

    @skip_without_symlinks
    def test_a_link_changed_after_the_preview_is_not_replaced(self):
        old = self.old_checkout / 'core/skills/setup'
        self.target.symlink_to(old, target_is_directory=True)
        spec = self.spec()
        stale_hash = self.plan(spec)[1]['plan_hash']
        moved = self.base / 'other/uzime-brain/core/skills/setup'
        moved.mkdir(parents=True)
        self.target.unlink()
        self.target.symlink_to(moved, target_is_directory=True)
        refused = self.run_install('apply', spec, '--state', self.state, '--plan-hash', stale_hash)
        self.assertEqual(refused.returncode, 1)
        self.assertEqual(read_link(self.target), str(moved))
        install = load_install()
        item = {'id': 'setup-claude', 'kind': 'link', 'target': self.target, 'source': self.source}
        with self.assertRaises(install.Refusal):
            install.apply_step(item, {'action': 'replace_link', 'target': str(self.target), 'current_link': str(old)}, self.base / 'b')
        self.assertEqual(read_link(self.target), str(moved))

    @skip_without_symlinks
    def test_the_reviewer_agent_link_is_handled_the_same_way(self):
        agents = self.base / 'home/.claude/agents'
        agents.mkdir(parents=True)
        old = self.old_checkout / 'core/agents/brain-reviewer.md'
        old.parent.mkdir(parents=True)
        old.write_text('old\n', encoding='utf-8')
        target = agents / 'brain-reviewer.md'
        target.symlink_to(old)
        source = ROOT / 'core/agents/brain-reviewer.md'
        _, plan = self.plan(self.spec(target, source))
        self.assertEqual(plan['steps'][0]['action'], 'replace_link')

    @skip_without_symlinks
    def test_a_missing_agents_folder_is_created_with_the_link_and_removed_on_rollback(self):
        agents = self.base / 'home/.claude/agents'
        target = agents / 'brain-reviewer.md'
        source = ROOT / 'core/agents/brain-reviewer.md' if (ROOT / 'core/agents/brain-reviewer.md').exists() else self.source / 'SKILL.md'
        self.assertEqual(self.plan(self.spec(target, source))[1]['steps'][0]['action'], 'refuse')
        spec = self.spec(target, source, create_folder=True)
        result, plan = self.plan(spec)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual((plan['steps'][0]['action'], plan['steps'][0]['create_folder']), ('create_link', str(agents)))
        self.assertFalse(agents.exists(), 'planning must create nothing')
        self.assertEqual(self.run_install('apply', spec, '--state', self.state, '--plan-hash', plan['plan_hash']).returncode, 0)
        self.assertTrue(target.is_symlink())
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertFalse(agents.exists())

    def test_a_folder_two_levels_missing_is_still_refused(self):
        target = self.base / 'nowhere/deeper/brain-reviewer.md'
        result, plan = self.plan(self.spec(target, self.source / 'SKILL.md', create_folder=True))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(plan['steps'][0]['action'], 'refuse')
        self.assertFalse((self.base / 'nowhere').exists())

    def test_the_guide_documents_the_action(self):
        guide = (ROOT / 'core/install.md').read_text(encoding='utf-8')
        self.assertIn('| `replace_link` |', guide)
        self.assertIn('another Brain checkout', guide)

    def test_windows_extended_length_readlink_prefix_is_stripped_in_plan_apply_and_rollback(self):
        install = load_install()
        old = (self.old_checkout / 'core/skills/setup').resolve()
        self.target.mkdir()
        prefixed = '\\\\?\\' + str(old)
        item = {'id': 'setup-claude', 'kind': 'link', 'target': self.target, 'source': self.source.resolve()}
        replaced_calls = []

        def fake_replace(target, source, is_directory, **kwargs):
            replaced_calls.append((target, source, is_directory, kwargs))
            return 'symlink'

        with (
            patch.object(install, '_IS_WINDOWS', True, create=True),
            patch.object(install, 'is_link', side_effect=lambda p: Path(p) == self.target),
            patch.object(install.os, 'readlink', return_value=prefixed),
            patch.object(install, 'replace_link_with', side_effect=fake_replace),
        ):
            self.assertEqual(install._strip_extended_prefix('\\\\?\\UNC\\srv\\share\\setup'), '\\\\srv\\share\\setup')
            step = install.plan_item(item)
            self.assertEqual(step['action'], 'replace_link')
            self.assertEqual(step['current_link'], str(old))
            record = install.apply_step(item, step, self.base / 'backups')
            self.assertEqual(record['previous_link'], str(old))
            self.assertEqual(replaced_calls[-1][3]['previous_link'], str(old))

        with (
            patch.object(install, '_IS_WINDOWS', True, create=True),
            patch.object(install, 'is_link', side_effect=lambda p: Path(p) == self.target),
            patch.object(
                Path,
                'resolve',
                autospec=True,
                side_effect=lambda p, *a, **kw: self.source.resolve() if p == self.target else Path(os.path.realpath(p)),
            ),
            patch.object(install.os, 'readlink', return_value='\\\\?\\' + str(self.source.resolve())),
            patch.object(install, 'replace_link_with', side_effect=fake_replace),
        ):
            install.undo_record(record)
            self.assertEqual(replaced_calls[-1][3]['previous_link'], str(self.source.resolve()))



class CreateFolderOptionTests(unittest.TestCase):
    def test_create_folder_is_only_accepted_on_a_link(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            (base / 'rules.md').write_text('rule\n', encoding='utf-8')
            spec = base / 'spec.toml'
            spec.write_text('schema_version = 1\n\n[[item]]\nid = "rules"\nkind = "block"\ntarget = %s\nsource = "rules.md"\ncreate_folder = true\n'
                            % json.dumps(str(base / 'missing/CLAUDE.md')), encoding='utf-8')
            result = subprocess.run([sys.executable, '-B', str(INSTALL), 'plan', str(spec)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            refusal = json.loads(result.stderr)
            self.assertEqual(refusal['status'], 'refused')
            self.assertIn('create_folder', refusal['reason'])
            self.assertFalse((base / 'missing').exists())


if __name__ == '__main__':
    unittest.main()
