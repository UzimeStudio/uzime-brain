import argparse
import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load_install():
    spec = importlib.util.spec_from_file_location('install_windows_under_test', ROOT / 'core/scripts/install.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def windows_privilege_error():
    error = OSError(22, 'A required privilege is not held by the client')
    error.winerror = 1314
    return error


class WindowsLinkPrivilegeTests(unittest.TestCase):
    """Without Developer Mode or an administrator terminal, Windows refuses symbolic links (WinError 1314)."""

    def setUp(self):
        self.install = load_install()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.skills = self.base / 'home/.claude/skills'
        self.skills.mkdir(parents=True)
        self.spec = self.base / 'links.toml'
        items = ''.join('[[item]]\nid = "%s-claude"\nkind = "link"\ntarget = %s\nsource = %s\n\n'
                        % (name, json.dumps(str(self.skills / name)), json.dumps(str(ROOT / 'core/skills' / name)))
                        for name in ('setup', 'translate'))
        self.spec.write_text('schema_version = 1\n\n' + items, encoding='utf-8')

    def apply(self, symlink_to):
        plan = self.install.build_plan(self.install.load_spec(self.spec))
        args = argparse.Namespace(spec=self.spec, state=self.base / 'state', plan_hash=plan['plan_hash'])
        with patch.object(Path, 'symlink_to', symlink_to), redirect_stdout(io.StringIO()):
            return self.install.cmd_apply(args)

    @unittest.skipIf(os.name == 'nt', 'the first link is a real symbolic link')
    def test_the_refusal_says_how_to_allow_links_and_nothing_is_left_behind(self):
        real = Path.symlink_to
        calls = []

        def first_link_then_refuse(path, *args, **kwargs):
            calls.append(path)
            if len(calls) > 1:
                raise windows_privilege_error()
            return real(path, *args, **kwargs)

        with self.assertRaises(self.install.Refusal) as caught:
            self.apply(first_link_then_refuse)
        message = str(caught.exception)
        self.assertIn('install failed and was rolled back', message)
        self.assertIn('Developer Mode', message)
        self.assertIn('administrator', message)
        self.assertEqual(list(self.skills.iterdir()), [])

    def test_other_link_errors_keep_their_own_message(self):
        def disk_error(path, *args, **kwargs):
            raise OSError(28, 'No space left on device')

        with self.assertRaises(self.install.Refusal) as caught:
            self.apply(disk_error)
        self.assertIn('No space left on device', str(caught.exception))
        self.assertNotIn('Developer Mode', str(caught.exception))

    def test_a_folder_created_for_the_link_is_removed_again(self):
        agents = self.base / 'home/.claude/agents'
        self.spec.write_text('schema_version = 1\n\n[[item]]\nid = "agent-claude"\nkind = "link"\ntarget = %s\nsource = %s\ncreate_folder = true\n'
                             % (json.dumps(str(agents / 'brain-reviewer.md')), json.dumps(str(ROOT / 'core/agents/brain-reviewer.md'))),
                             encoding='utf-8')
        with self.assertRaises(self.install.Refusal) as caught:
            self.apply(lambda path, *a, **k: (_ for _ in ()).throw(windows_privilege_error()))
        self.assertIn('Developer Mode', str(caught.exception))
        self.assertFalse(agents.exists())

    def test_a_replaced_link_gets_the_same_guidance(self):
        with patch.object(Path, 'symlink_to', lambda path, *a, **k: (_ for _ in ()).throw(windows_privilege_error())):
            with self.assertRaises(self.install.Refusal) as caught:
                self.install.replace_link_with(self.skills / 'setup', ROOT / 'core/skills/setup', True)
        self.assertIn('Developer Mode', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
