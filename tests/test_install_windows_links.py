import argparse
import errno
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
REAL_SYMLINK = Path.symlink_to
REAL_IS_JUNCTION = Path.is_junction
REAL_IS_SYMLINK = Path.is_symlink
REAL_UNLINK = os.unlink
REAL_RMDIR = os.rmdir


def load_install():
    spec = importlib.util.spec_from_file_location('install_windows_under_test', ROOT / 'core/scripts/install.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def windows_privilege_error():
    error = OSError(22, 'A required privilege is not held by the client')
    error.winerror = 1314
    return error


def refuse_symlinks(path, *args, **kwargs):
    raise windows_privilege_error()


class FakeWindows:
    """Stands in for Windows without the symbolic-link privilege: symlinks refused, junctions allowed and not reported as symlinks."""

    def __init__(self):
        self.junctions = set()

    def create_junction(self, source, link):
        os.symlink(source, link, target_is_directory=True)
        self.junctions.add(os.path.abspath(link))

    def is_symlink(self, path):
        return os.path.abspath(path) not in self.junctions and REAL_IS_SYMLINK(path)

    def is_junction(self, path):
        return os.path.abspath(path) in self.junctions or REAL_IS_JUNCTION(path)

    def rmdir(self, path, **kwargs):
        if kwargs or os.path.abspath(path) not in self.junctions:
            return REAL_RMDIR(path, **kwargs)
        self.junctions.discard(os.path.abspath(path))
        REAL_UNLINK(path)

    def __enter__(self):
        winapi = types.SimpleNamespace(CreateJunction=self.create_junction)
        self.patches = [patch.object(Path, 'symlink_to', refuse_symlinks), patch.dict(sys.modules, {'_winapi': winapi}),
                        patch.object(Path, 'is_junction', lambda path: self.is_junction(path)),
                        patch.object(Path, 'is_symlink', lambda path: self.is_symlink(path)), patch('os.rmdir', self.rmdir)]
        for item in self.patches:
            item.start()
        return self

    def __exit__(self, *exc):
        for item in reversed(self.patches):
            item.stop()


@unittest.skipIf(os.name == 'nt', 'simulates Windows with real symbolic links')
class WindowsLinkTests(unittest.TestCase):
    """Without Developer Mode or an administrator terminal, Windows refuses symbolic links (WinError 1314)."""

    def setUp(self):
        self.install = load_install()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.skills = self.base / 'home/.claude/skills'
        self.skills.mkdir(parents=True)
        self.state = self.base / 'state'
        self.spec = self.write_spec([(self.skills / name, ROOT / 'core/skills' / name, False) for name in ('setup', 'translate')])

    def write_spec(self, items):
        path = self.base / 'links.toml'
        path.write_text('schema_version = 1\n\n' + ''.join(
            '[[item]]\nid = "item-%d"\nkind = "link"\ntarget = %s\nsource = %s\n%s\n'
            % (number, json.dumps(str(target)), json.dumps(str(source)), 'create_folder = true\n' if folder else '')
            for number, (target, source, folder) in enumerate(items)), encoding='utf-8')
        return path

    def run_command(self, name, **extra):
        args = argparse.Namespace(spec=self.spec, state=self.state, run=None, **extra)
        output = io.StringIO()
        with redirect_stdout(output):
            code = getattr(self.install, f'cmd_{name}')(args)
        return code, json.loads(output.getvalue())

    def plan(self):
        return self.run_command('plan')[1]

    def test_skill_folders_become_junctions_that_preview_status_and_rollback_understand(self):
        with FakeWindows() as windows:
            plan = self.plan()
            self.assertEqual([step['action'] for step in plan['steps']], ['create_link', 'create_link'])
            code, applied = self.run_command('apply', plan_hash=plan['plan_hash'])
            self.assertEqual(code, 0)
            self.assertEqual(len(windows.junctions), 2)
            self.assertEqual((self.skills / 'setup' / 'SKILL.md').read_text(encoding='utf-8')[:3], '---')
            self.assertEqual([step['action'] for step in self.plan()['steps']], ['unchanged', 'unchanged'])
            ledger = json.loads((self.state / 'ledger.json').read_text(encoding='utf-8'))
            self.assertEqual([record['link_type'] for record in ledger['runs'][-1]['items']], ['junction', 'junction'])
            status = self.run_command('status')[1]
            self.assertTrue(all(item['present_and_unmodified'] for item in status['runs'][-1]['items']))
            self.assertEqual(self.run_command('rollback')[0], 0)
            self.assertEqual(list(self.skills.iterdir()), [])
            self.assertEqual(windows.junctions, set())

    def test_where_symbolic_links_work_nothing_changes(self):
        plan = self.plan()
        self.assertEqual(self.run_command('apply', plan_hash=plan['plan_hash'])[0], 0)
        ledger = json.loads((self.state / 'ledger.json').read_text(encoding='utf-8'))
        self.assertEqual([record['link_type'] for record in ledger['runs'][-1]['items']], ['symlink', 'symlink'])
        self.assertTrue((self.skills / 'setup').is_symlink())

    def test_a_file_link_cannot_be_a_junction_so_it_is_refused_with_guidance_and_cleaned_up(self):
        agents = self.base / 'home/.claude/agents'
        self.spec = self.write_spec([(agents / 'brain-reviewer.md', ROOT / 'core/agents/brain-reviewer.md', True)])
        with FakeWindows() as windows:
            plan = self.plan()
            with self.assertRaises(self.install.Refusal) as caught:
                self.run_command('apply', plan_hash=plan['plan_hash'])
            self.assertEqual(windows.junctions, set())
        message = str(caught.exception)
        for phrase in ('install failed and was rolled back', 'Developer Mode', 'administrator'):
            self.assertIn(phrase, message)
        self.assertFalse(agents.exists())

    def test_a_failure_after_a_junction_rolls_the_junction_back(self):
        agents = self.base / 'home/.claude/agents'
        agents.mkdir(parents=True)
        self.spec = self.write_spec([(self.skills / 'setup', ROOT / 'core/skills/setup', False),
                                     (agents / 'brain-reviewer.md', ROOT / 'core/agents/brain-reviewer.md', False)])
        with FakeWindows() as windows:
            plan = self.plan()
            with self.assertRaises(self.install.Refusal):
                self.run_command('apply', plan_hash=plan['plan_hash'])
            self.assertEqual(windows.junctions, set())
        self.assertEqual(list(self.skills.iterdir()), [])

    def test_other_link_errors_keep_their_own_message(self):
        def disk_error(path, *args, **kwargs):
            raise OSError(28, 'No space left on device')

        plan = self.plan()
        with patch.object(Path, 'symlink_to', disk_error), self.assertRaises(self.install.Refusal) as caught:
            self.run_command('apply', plan_hash=plan['plan_hash'])
        self.assertIn('No space left on device', str(caught.exception))
        self.assertNotIn('Developer Mode', str(caught.exception))

    def test_replacing_a_link_never_falls_back_to_a_junction(self):
        with FakeWindows() as windows, self.assertRaises(self.install.Refusal) as caught:
            self.install.replace_link_with(self.skills / 'setup', ROOT / 'core/skills/setup', True)
        self.assertIn('Developer Mode', str(caught.exception))
        self.assertEqual(windows.junctions, set())


@unittest.skipUnless(os.name == 'nt', 'Windows-only real NTFS junction test')
class RealWindowsJunctionTests(unittest.TestCase):
    """Exercise genuine Windows NTFS junctions without mocking _winapi.CreateJunction."""

    def setUp(self):
        self.install = load_install()
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.skills = self.base / 'home/.claude/skills'
        self.skills.mkdir(parents=True)
        self.state = self.base / 'state'
        self._junction_targets = []
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self._remove_remaining_junctions)

    def _remove_remaining_junctions(self):
        candidates = list(self._junction_targets)
        if self.skills.is_dir():
            candidates.extend(self.skills.iterdir())
        seen = set()
        for path in candidates:
            key = str(path)
            if key in seen:
                continue
            seen.add(key)
            if path.is_junction():
                os.rmdir(path)

    def write_spec(self, items):
        path = self.base / 'links.toml'
        path.write_text('schema_version = 1\n\n' + ''.join(
            '[[item]]\nid = "item-%d"\nkind = "link"\ntarget = %s\nsource = %s\n%s\n'
            % (number, json.dumps(str(target)), json.dumps(str(source)), 'create_folder = true\n' if folder else '')
            for number, (target, source, folder) in enumerate(items)), encoding='utf-8')
        return path

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, '-B', str(ROOT / 'core/scripts/install.py'), *map(str, args)],
            cwd=self.base,
            capture_output=True,
            text=True,
            encoding='utf-8',
        )

    def run_in_process(self, spec, name, **extra):
        args = argparse.Namespace(spec=spec, state=self.state, run=None, **extra)
        output = io.StringIO()
        with redirect_stdout(output):
            code = getattr(self.install, f'cmd_{name}')(args)
        return code, json.loads(output.getvalue())

    def test_real_cli_skill_folder_plan_apply_status_replan_and_rollback(self):
        source = ROOT / 'core/skills/setup'
        original_skill = (source / 'SKILL.md').read_bytes()
        target = self.skills / 'setup'
        self._junction_targets.append(target)
        spec = self.write_spec([(target, source, False)])

        planned = self.run_cli('plan', spec)
        self.assertEqual(planned.returncode, 0, planned.stderr)
        plan = json.loads(planned.stdout)
        self.assertEqual([step['action'] for step in plan['steps']], ['create_link'])

        applied = self.run_cli('apply', spec, '--state', self.state, '--plan-hash', plan['plan_hash'])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertTrue(target.is_junction() or target.is_symlink())
        self.assertTrue((target / 'SKILL.md').read_text(encoding='utf-8').startswith('---'))

        ledger = json.loads((self.state / 'ledger.json').read_text(encoding='utf-8'))
        expected_type = 'junction' if target.is_junction() else 'symlink'
        self.assertEqual(ledger['runs'][-1]['items'][0]['link_type'], expected_type)

        status = json.loads(self.run_cli('status', '--state', self.state).stdout)
        self.assertTrue(status['runs'][-1]['items'][0]['present_and_unmodified'])

        replanned = json.loads(self.run_cli('plan', spec).stdout)
        self.assertEqual([step['action'] for step in replanned['steps']], ['unchanged'])

        rolled = self.run_cli('rollback', '--state', self.state)
        self.assertEqual(rolled.returncode, 0, rolled.stdout + rolled.stderr)
        self.assertFalse(os.path.lexists(target))
        self.assertEqual((source / 'SKILL.md').read_bytes(), original_skill)

    def test_forced_winerror_1314_creates_real_ntfs_junction_and_rolls_back(self):
        source = ROOT / 'core/skills/setup'
        original_skill = (source / 'SKILL.md').read_bytes()
        target = self.skills / 'setup'
        self._junction_targets.append(target)
        spec = self.write_spec([(target, source, False)])

        def refuse_eperm(path, *args, **kwargs):
            error = OSError(errno.EPERM, 'A required privilege is not held by the client')
            error.winerror = 1314
            raise error

        with patch.object(Path, 'symlink_to', refuse_eperm):
            _, plan = self.run_in_process(spec, 'plan')
            self.assertEqual([step['action'] for step in plan['steps']], ['create_link'])
            code, _ = self.run_in_process(spec, 'apply', plan_hash=plan['plan_hash'])
            self.assertEqual(code, 0)
            self.assertTrue(target.is_junction())
            self.assertFalse(target.is_symlink())
            self.assertTrue((target / 'SKILL.md').read_text(encoding='utf-8').startswith('---'))

            ledger = json.loads((self.state / 'ledger.json').read_text(encoding='utf-8'))
            self.assertEqual(ledger['runs'][-1]['items'][0]['link_type'], 'junction')

            _, replan = self.run_in_process(spec, 'plan')
            self.assertEqual([step['action'] for step in replan['steps']], ['unchanged'])

            _, status = self.run_in_process(spec, 'status')
            self.assertTrue(status['runs'][-1]['items'][0]['present_and_unmodified'])

            code, _ = self.run_in_process(spec, 'rollback')
            self.assertEqual(code, 0)
            self.assertFalse(os.path.lexists(target))
            self.assertEqual((source / 'SKILL.md').read_bytes(), original_skill)

    def test_forced_winerror_1314_refuses_file_link_and_cleans_created_folder(self):
        agents = self.base / 'home/.claude/agents'
        target = agents / 'brain-reviewer.md'
        spec = self.write_spec([(target, ROOT / 'core/agents/brain-reviewer.md', True)])

        def refuse_eperm(path, *args, **kwargs):
            error = OSError(errno.EPERM, 'A required privilege is not held by the client')
            error.winerror = 1314
            raise error

        with patch.object(Path, 'symlink_to', refuse_eperm):
            _, plan = self.run_in_process(spec, 'plan')
            with self.assertRaises(self.install.Refusal) as caught:
                self.run_in_process(spec, 'apply', plan_hash=plan['plan_hash'])
        message = str(caught.exception)
        for phrase in ('install failed and was rolled back', 'Developer Mode', 'administrator'):
            self.assertIn(phrase, message)
        self.assertFalse(agents.exists())


if __name__ == '__main__':
    unittest.main()
