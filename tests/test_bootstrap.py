import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'core/scripts'
SETUP = SCRIPTS / 'setup.py'
INSTALL = SCRIPTS / 'install.py'
LINT = SCRIPTS / 'lint.py'
DEMO = SCRIPTS / 'demo.py'

sys.path.insert(0, str(SCRIPTS))
import demo as demo_mod  # noqa: E402
import install as install_mod  # noqa: E402
import setup as setup_mod  # noqa: E402


def _host_mcp_python_args(base: Path) -> list[str]:
    if any('/builds-v0/.tmp' in p.replace('\\', '/').lower() for p in (sys.executable, sys.prefix)):
        return ['--python', str(base / ('.venv/Scripts/python.exe' if os.name == 'nt' else '.venv/bin/python'))]
    return []


def _run_in_process(module, argv, cwd):
    stdout, stderr = io.StringIO(), io.StringIO()
    prev_cwd = os.getcwd()
    os.chdir(cwd)
    try:
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                code = module.main([str(a) for a in argv])
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 2
    finally:
        os.chdir(prev_cwd)
    return subprocess.CompletedProcess(args=[str(a) for a in argv], returncode=code, stdout=stdout.getvalue(), stderr=stderr.getvalue())


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.vault = self.base / 'vault'
        self.vault.mkdir()
        self.machines = self.base / 'config/machines.toml'
        self.claude = self.base / 'claude'
        self.codex = self.base / 'codex'
        self.agents = self.base / 'agents'
        self.cursor = self.base / 'cursor'
        self.opencode = self.base / 'opencode'
        self.pi = self.base / 'pi-agent'
        for folder in (self.claude, self.codex, self.agents, self.cursor, self.opencode, self.pi):
            folder.mkdir()
        self.state = self.base / 'state'

    def run_setup(self, *args):
        return _run_in_process(setup_mod, args, self.base)

    def run_install(self, *args):
        return _run_in_process(install_mod, args, self.base)

    def test_windows_store_python_detection_and_refusal(self):
        aliases = (
            r'C:\Users\alice\AppData\Local\Microsoft\WindowsApps\python.exe',
            r'C:\Users\alice\AppData\Local\Microsoft\WindowsApps\python3.exe',
            r'C:\Users\alice\AppData\Local\Microsoft\WindowsApps\python3.12.exe',
            r'C:\Users\alice\AppData\Local\Microsoft\WindowsApps\python3.13t.exe',
            r'C:\Users\alice\AppData\Local\Microsoft\WindowsApps\pythonw.exe',
            r'C:\Users\alice\AppData\Local\Microsoft\WindowsApps\Microsoft.DesktopAppInstaller_8wekyb3d8bbwe\python.exe',
            r'C:\Users\alice\AppData\Local\Microsoft\WindowsApps\PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0\python.exe',
            'C:/Users/alice/AppData/Local/Microsoft/WindowsApps/Python3.EXE',
            r'C:\WINDOWSAPPS\python.exe',
        )
        for candidate in aliases:
            with self.subTest(candidate=candidate):
                self.assertTrue(setup_mod.is_windows_store_python(candidate))

        real_pythons = (
            r'C:\Python312\python.exe',
            r'C:\Users\alice\project\.venv\Scripts\python.exe',
            '/usr/bin/python3',
            '/opt/venv/bin/python',
            '',
            None,
        )
        for candidate in real_pythons:
            with self.subTest(candidate=candidate):
                self.assertFalse(setup_mod.is_windows_store_python(candidate))

        result = self.run_setup(
            'bootstrap', '--vault', self.vault, '--claude-dir', self.claude, '--codex-dir', self.codex,
            '--with-mcp', '--state', self.state, '--python', r'C:\Users\alice\AppData\Local\Microsoft\WindowsApps\python.exe',
        )
        self.assertEqual(result.returncode, 1)
        refusal = json.loads(result.stderr)
        self.assertEqual(refusal['status'], 'refused')
        self.assertIn('WindowsApps', refusal['reason'])
        self.assertIn('Codex', refusal['reason'])
        self.assertFalse(self.state.exists())
        self.assertEqual(list(self.claude.iterdir()), [])
        self.assertEqual(list(self.codex.iterdir()), [])

    def test_ephemeral_uv_python_detection(self):
        ephemeral_paths = (
            r'C:\Users\dev\AppData\Local\uv\cache\builds-v0\.tmpAbCd12\Scripts\python.exe',
            'C:/Users/dev/AppData/Local/uv/cache/BUILDS-V0/.TMPAbCd12/Scripts/python.exe',
            r'C:\Users\dev\AppData\Local\uv\cache\builds-v0\.tmpAbCd12',
            '/home/dev/.cache/uv/builds-v0/.tmp98765/bin/python',
            '/Users/dev/Library/Caches/uv/builds-v0/.tmpFoo/bin/python3',
            '/tmp/custom-uv-cache/builds-v0/.tmpXYZ/bin/python3.12',
            Path('/home/dev/.cache/uv/builds-v0/.tmp98765/bin/python'),
            Path(r'C:\Users\dev\AppData\Local\uv\cache\builds-v0\.tmpAbCd12\Scripts\python.exe'),
        )
        for candidate in ephemeral_paths:
            with self.subTest(candidate=candidate):
                self.assertTrue(setup_mod.is_ephemeral_uv_python(candidate))

        persistent_paths = (
            r'C:\Users\dev\project\.venv\Scripts\python.exe',
            r'.venv\Scripts\python.exe',
            '/home/dev/project/.venv/bin/python',
            '.venv/bin/python',
            '~/.local/share/uv/python/cpython-3.12/bin/python3',
            '/home/dev/.local/share/uv/python/cpython-3.12.7-linux-x86_64-gnu/bin/python3',
            r'C:\Users\dev\AppData\Roaming\uv\python\cpython-3.14-windows-x86_64-none\python.exe',
            '/usr/bin/python3',
            r'C:\Python312\python.exe',
            '',
            None,
        )
        for candidate in persistent_paths:
            with self.subTest(candidate=candidate):
                self.assertFalse(setup_mod.is_ephemeral_uv_python(candidate))

        # Lexical check MUST inspect path before Path.resolve() strips builds-v0/.tmp* symlinks
        real_target = self.base / 'uv-share/python/cpython-3.12/bin/python3'
        real_target.parent.mkdir(parents=True)
        real_target.write_bytes(b'')
        ephemeral_link = self.base / 'uv/cache/builds-v0/.tmpLexical/bin/python'
        ephemeral_link.parent.mkdir(parents=True)
        with patch.object(Path, 'resolve', return_value=real_target):
            self.assertTrue(setup_mod.is_ephemeral_uv_python(ephemeral_link))
        try:
            ephemeral_link.symlink_to(real_target)
        except (OSError, NotImplementedError):
            pass
        else:
            self.assertEqual(ephemeral_link.resolve(), real_target.resolve())
            self.assertFalse(setup_mod.is_ephemeral_uv_python(real_target))
            self.assertTrue(setup_mod.is_ephemeral_uv_python(ephemeral_link))

        # detect() surfaces ephemeral_uv_python alongside windows_store_alias
        fake_home = self.base / 'detect-home'
        fake_home.mkdir()
        isolated_env = dict(
            os.environ,
            HOME=str(fake_home),
            USERPROFILE=str(fake_home),
            UZIME_BRAIN_MACHINES=str(self.machines),
        )
        for key in ('UZIME_BRAIN_VAULT', 'UZIME_BRAIN_CONFIG', 'CODEX_HOME', 'XDG_CONFIG_HOME'):
            isolated_env.pop(key, None)
        with patch.object(sys, 'executable', '/home/dev/.cache/uv/builds-v0/.tmp98765/bin/python'), \
                patch.object(sys, 'prefix', '/usr'):
            self.assertIs(setup_mod.detect(fake_home, isolated_env, ROOT)['checks']['ephemeral_uv_python'], True)
        with patch.object(sys, 'executable', '/home/dev/.local/share/uv/python/cpython-3.12/bin/python3'), \
                patch.object(sys, 'prefix', '/home/dev/.cache/uv/builds-v0/.tmp98765'):
            self.assertIs(setup_mod.detect(fake_home, isolated_env, ROOT)['checks']['ephemeral_uv_python'], True)
        with patch.object(sys, 'executable', '/home/dev/project/.venv/bin/python'), \
                patch.object(sys, 'prefix', '/home/dev/project/.venv'):
            self.assertIs(setup_mod.detect(fake_home, isolated_env, ROOT)['checks']['ephemeral_uv_python'], False)

    def test_ephemeral_uv_python_refused_by_bootstrap_with_mcp_and_persistent_python_succeeds(self):
        fake_home = self.base / 'uv-isolated-home'
        fake_home.mkdir()
        isolated_env = dict(
            os.environ,
            HOME=str(fake_home),
            USERPROFILE=str(fake_home),
            UZIME_BRAIN_MACHINES=str(self.machines),
        )
        for key in ('UZIME_BRAIN_VAULT', 'UZIME_BRAIN_CONFIG', 'CODEX_HOME', 'XDG_CONFIG_HOME'):
            isolated_env.pop(key, None)

        # 1. Explicit --python pointing to an ephemeral uv build env is refused via CLI subprocess
        for ephemeral_py in (
            r'C:\Users\dev\AppData\Local\uv\cache\builds-v0\.tmpAbCd12\Scripts\python.exe',
            '/home/dev/.cache/uv/builds-v0/.tmp98765/bin/python',
        ):
            with self.subTest(ephemeral_py=ephemeral_py):
                cli_res = subprocess.run(
                    [
                        sys.executable, '-B', str(SETUP), 'bootstrap',
                        '--vault', str(self.vault), '--claude-dir', str(self.claude), '--codex-dir', str(self.codex),
                        '--with-mcp', '--copy', '--state', str(self.state), '--python', ephemeral_py,
                    ],
                    cwd=self.base, env=isolated_env, capture_output=True, text=True, encoding='utf-8',
                )
                self.assertEqual(cli_res.returncode, 1, cli_res.stdout + cli_res.stderr)
                self.assertEqual(cli_res.stdout, '')
                refusal = json.loads(cli_res.stderr)
                self.assertEqual(refusal['status'], 'refused')
                self.assertIn('--python', refusal['reason'])
                self.assertIn('.venv', refusal['reason'])
                self.assertFalse(self.state.exists())
                self.assertEqual(list(self.claude.iterdir()), [])
                self.assertEqual(list(self.codex.iterdir()), [])

        if setup_mod.is_ephemeral_uv_python(sys.executable) or setup_mod.is_ephemeral_uv_python(sys.prefix):
            live_cli = subprocess.run(
                [
                    sys.executable, '-B', str(SETUP), 'bootstrap',
                    '--vault', str(self.vault), '--claude-dir', str(self.claude),
                    '--with-mcp', '--copy', '--state', str(self.state),
                ],
                cwd=self.base, env=isolated_env, capture_output=True, text=True, encoding='utf-8',
            )
            self.assertEqual(live_cli.returncode, 1, live_cli.stdout + live_cli.stderr)
            self.assertEqual(json.loads(live_cli.stderr)['status'], 'refused')

        # 2. Omitted --python refuses when raw sys.executable or raw sys.prefix is an ephemeral uv build env
        with patch.dict(os.environ, isolated_env, clear=True):
            with patch.object(sys, 'executable', r'C:\Users\dev\AppData\Local\uv\cache\builds-v0\.tmpAbCd12\Scripts\python.exe'), \
                    patch.object(sys, 'prefix', r'C:\Users\dev\AppData\Local\uv\cache\builds-v0\.tmpAbCd12'):
                r_exe = self.run_setup(
                    'bootstrap', '--vault', self.vault, '--claude-dir', self.claude,
                    '--with-mcp', '--copy', '--state', self.state,
                )
            self.assertEqual(r_exe.returncode, 1, r_exe.stdout + r_exe.stderr)
            ref_exe = json.loads(r_exe.stderr)
            self.assertEqual(ref_exe['status'], 'refused')
            self.assertIn('--python', ref_exe['reason'])
            self.assertIn('.venv', ref_exe['reason'])

            with patch.object(sys, 'executable', '/home/dev/.local/share/uv/python/cpython-3.12/bin/python3'), \
                    patch.object(sys, 'prefix', '/home/dev/.cache/uv/builds-v0/.tmp98765'):
                r_pfx = self.run_setup(
                    'bootstrap', '--vault', self.vault, '--claude-dir', self.claude,
                    '--with-mcp', '--copy', '--state', self.state,
                )
            self.assertEqual(r_pfx.returncode, 1, r_pfx.stdout + r_pfx.stderr)
            ref_pfx = json.loads(r_pfx.stderr)
            self.assertEqual(ref_pfx['status'], 'refused')
            self.assertIn('--python', ref_pfx['reason'])
            self.assertIn('.tmp98765', ref_pfx['reason'])
            self.assertFalse(self.state.exists())

            # 3. bootstrap WITHOUT --with-mcp is unaffected even across changing ephemeral uv .tmp environments
            with patch.object(sys, 'executable', '/home/dev/.cache/uv/builds-v0/.tmpRunOne/bin/python'), \
                    patch.object(sys, 'prefix', '/home/dev/.cache/uv/builds-v0/.tmpRunOne'):
                no_mcp_1 = self.run_setup('bootstrap', '--vault', self.vault, '--pi-dir', self.pi, '--copy', '--state', self.state)
            with patch.object(sys, 'executable', '/home/dev/.cache/uv/builds-v0/.tmpRunTwo/bin/python'), \
                    patch.object(sys, 'prefix', '/home/dev/.cache/uv/builds-v0/.tmpRunTwo'):
                no_mcp_2 = self.run_setup('bootstrap', '--vault', self.vault, '--pi-dir', self.pi, '--copy', '--state', self.state)
            self.assertEqual(no_mcp_1.returncode, 0, no_mcp_1.stderr)
            self.assertEqual(no_mcp_2.returncode, 0, no_mcp_2.stderr)
            self.assertEqual(json.loads(no_mcp_1.stdout)['plan_hash'], json.loads(no_mcp_2.stdout)['plan_hash'])

        # 4. bootstrap --with-mcp --python <persistent-venv-python> preview + --apply --plan-hash succeeds via CLI
        persistent_venv_py = str(self.base / ('.venv/Scripts/python.exe' if os.name == 'nt' else '.venv/bin/python'))
        claude_mcp_file = self.base / 'claude-mcp.json'
        cli_common = [
            sys.executable, '-B', str(SETUP), 'bootstrap',
            '--vault', str(self.vault), '--claude-dir', str(self.claude), '--claude-mcp', str(claude_mcp_file),
            '--codex-dir', str(self.codex), '--with-mcp', '--copy', '--state', str(self.state),
            '--python', persistent_venv_py,
        ]
        preview_res = subprocess.run(cli_common, cwd=self.base, env=isolated_env, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(preview_res.returncode, 0, preview_res.stdout + preview_res.stderr)
        preview_json = json.loads(preview_res.stdout)
        self.assertEqual(preview_json['status'], 'preview')
        self.assertEqual(preview_json['mcp']['python'], persistent_venv_py)

        apply_res = subprocess.run(
            [*cli_common, '--apply', '--plan-hash', preview_json['plan_hash']],
            cwd=self.base, env=isolated_env, capture_output=True, text=True, encoding='utf-8',
        )
        self.assertEqual(apply_res.returncode, 0, apply_res.stdout + apply_res.stderr)
        apply_json = json.loads(apply_res.stdout)
        self.assertEqual(apply_json['status'], 'applied')
        claude_cfg = json.loads(claude_mcp_file.read_text(encoding='utf-8'))
        self.assertEqual(claude_cfg['mcpServers']['uzime-brain']['command'], persistent_venv_py)
        codex_cfg = tomllib.loads((self.codex / 'config.toml').read_text(encoding='utf-8'))
        self.assertEqual(codex_cfg['mcp_servers']['uzime-brain']['command'], persistent_venv_py)

    def test_codex_mcp_block_uses_single_quoted_literal_strings_for_windows_paths(self):
        py = r'C:\Users\ada\.venv\Scripts\python.exe'
        mcp = r'C:\Users\ada\code\uzime-brain\core\scripts\mcp.py'
        vault = r'C:\Users\ada\Documents\My Vault'
        machines = r'C:\Users\ada\.config\uzime-brain\machines.toml'
        block = setup_mod.render_codex_mcp_block(py, mcp, vault, machines)
        self.assertIn(f"command = '{py}'", block)
        self.assertIn(f"'{mcp}'", block)
        self.assertIn(f"'{vault}'", block)
        self.assertIn(f"'{machines}'", block)
        self.assertNotIn('"', block)
        parsed = tomllib.loads(block)
        srv = parsed['mcp_servers']['uzime-brain']
        self.assertEqual(srv['command'], py)
        self.assertEqual(srv['args'], ['-B', mcp, '--vault', vault, '--machines', machines])

    def test_toml_string_edge_cases_non_bmp_del_and_single_quotes(self):
        brain = setup_mod.render_brain_config('Brain \U0001f600', 'brain', 'en', 'tr', 'Europe/Istanbul')
        self.assertNotIn('\\ud83d', brain.lower())
        self.assertEqual(tomllib.loads(brain)['vault']['name'], 'Brain \U0001f600')

        machines = setup_mod.render_machines_config('C:\\Users\\ada\\Projects \U0001f680')
        self.assertEqual(tomllib.loads(machines)['workspace']['project_root'], 'C:\\Users\\ada\\Projects \U0001f680')

        spec_text = setup_mod.format_install_spec(
            [{'id': 'emoji', 'kind': 'json', 'target': Path('/tmp/\U0001f600.json'), 'set': {'k': 'v \U0001f600\x7f'}}],
            schema_version=2,
        )
        self.assertEqual(tomllib.loads(spec_text)['item'][0]['set']['k'], 'v \U0001f600\x7f')

        for bad in ('has\x7fdel', 'line\nbreak', 'nul\x00byte', '\ud800', "C:\\a'''b"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    setup_mod.toml_literal_string(bad)

        for good in (r"C:\Users\O'Brien\vault", r"C:\a''b", r"'leading", r"C:\Users\trailing'", r"C:\Users\two''"):
            with self.subTest(good=good):
                lit = setup_mod.toml_literal_string(good)
                self.assertEqual(tomllib.loads(f'p = {lit}\n')['p'], good)

    def test_autodetect_codex_without_dot_agents_does_not_block_plan(self):
        fake_home = self.base / 'fake-home'
        (fake_home / '.codex').mkdir(parents=True)
        env = dict(os.environ, HOME=str(fake_home), USERPROFILE=str(fake_home))
        env.pop('CODEX_HOME', None)
        env.pop('XDG_CONFIG_HOME', None)
        result = subprocess.run(
            [sys.executable, '-B', str(SETUP), 'bootstrap', '--vault', str(self.vault), '--with-mcp', '--state', str(self.state), *_host_mcp_python_args(self.base)],
            cwd=self.base, env=env, capture_output=True, text=True, encoding='utf-8',
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertFalse(report['blocked'])
        self.assertEqual(Path(report['targets']['agents_dir']), (fake_home / '.agents').resolve())
        self.assertFalse((fake_home / '.agents').exists())
        self.assertEqual(report['summary'].get('refuse', 0), 0)
        self.assertFalse(self.state.exists())

        empty_home = self.base / 'no-codex-home'
        empty_home.mkdir()
        empty_env = dict(env, HOME=str(empty_home), USERPROFILE=str(empty_home))
        empty_res = subprocess.run(
            [sys.executable, '-B', str(SETUP), 'bootstrap', '--vault', str(self.vault), '--state', str(self.state)],
            cwd=self.base, env=empty_env, capture_output=True, text=True, encoding='utf-8',
        )
        self.assertEqual(empty_res.returncode, 0, empty_res.stdout + empty_res.stderr)
        self.assertIsNone(json.loads(empty_res.stdout)['targets']['agents_dir'])

    def test_bootstrap_preview_is_read_only_deterministic_and_requires_matching_hash(self):
        common = [
            'bootstrap', '--vault', self.vault, '--machines', self.machines,
            '--claude-dir', self.claude, '--codex-dir', self.codex, '--agents-dir', self.agents,
            '--cursor-dir', self.cursor, '--opencode-dir', self.opencode, '--pi-dir', self.pi,
            '--with-mcp', '--copy', '--state', self.state, *_host_mcp_python_args(self.base),
        ]
        first = self.run_setup(*common)
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self.run_setup(*common)
        self.assertEqual(second.returncode, 0, second.stderr)
        p1, p2 = json.loads(first.stdout), json.loads(second.stdout)
        self.assertFalse(p1['applied'])
        self.assertEqual(p1['status'], 'preview')
        self.assertEqual(p1['plan_hash'], p2['plan_hash'])
        self.assertFalse(self.state.exists())
        for folder in (self.claude, self.codex, self.agents, self.cursor, self.opencode, self.pi):
            self.assertEqual(list(folder.iterdir()), [])

        missing_hash = self.run_setup(*common, '--apply')
        self.assertEqual(missing_hash.returncode, 2)
        self.assertIn('--plan-hash', missing_hash.stderr)
        self.assertFalse(self.state.exists())

        wrong_hash = self.run_setup(*common, '--apply', '--plan-hash', '0' * 64)
        self.assertEqual(wrong_hash.returncode, 1)
        self.assertIn('plan hash', wrong_hash.stderr)
        self.assertFalse(self.state.exists())

    def test_bootstrap_apply_verify_idempotent_and_rollback_across_five_clients_with_mcp(self):
        user_codex = '# My Codex config\nmodel = "gpt-5"\n\n[mcp_servers.keep]\ncommand = \'keep-me\'\n'
        (self.codex / 'config.toml').write_text(user_codex, encoding='utf-8', newline='\n')
        claude_mcp_path = self.claude.parent / '.claude.json'
        user_claude_mcp = json.dumps({'mcpServers': {'keep': {'command': 'other'}}}, indent=2) + '\n'
        claude_mcp_path.write_text(user_claude_mcp, encoding='utf-8', newline='\n')
        user_cursor_mcp = json.dumps({'mcpServers': {'keep_cursor': {'command': 'cur'}}}, indent=2) + '\n'
        (self.cursor / 'mcp.json').write_text(user_cursor_mcp, encoding='utf-8', newline='\n')
        user_opencode_mcp = json.dumps({'mcp': {'keep_oc': {'type': 'local', 'command': ['oc'], 'enabled': True}}}, indent=2) + '\n'
        (self.opencode / 'opencode.json').write_text(user_opencode_mcp, encoding='utf-8', newline='\n')

        common = [
            'bootstrap', '--vault', self.vault, '--machines', self.machines,
            '--claude-dir', self.claude, '--codex-dir', self.codex, '--agents-dir', self.agents,
            '--cursor-dir', self.cursor, '--opencode-dir', self.opencode, '--pi-dir', self.pi,
            '--with-mcp', '--copy', '--state', self.state, *_host_mcp_python_args(self.base),
        ]
        preview = json.loads(self.run_setup(*common).stdout)
        applied = self.run_setup(*common, '--apply', '--plan-hash', preview['plan_hash'])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        report = json.loads(applied.stdout)
        self.assertEqual(report['status'], 'applied')

        # 1. Claude Code: skills, brain-reviewer.md, and <claude.parent>/.claude.json
        self.assertTrue((self.claude / 'skills/setup/SKILL.md').is_file())
        self.assertTrue((self.claude / 'agents/brain-reviewer.md').is_file())
        claude_mcp_text = claude_mcp_path.read_text(encoding='utf-8')
        self.assertNotIn('${CLAUDE_PLUGIN_ROOT}', claude_mcp_text)
        claude_mcp = json.loads(claude_mcp_text)
        self.assertIn('keep', claude_mcp['mcpServers'])
        srv = claude_mcp['mcpServers']['uzime-brain']
        self.assertTrue(Path(srv['command']).is_absolute())
        self.assertEqual(srv['args'][0], '-B')
        self.assertTrue(Path(srv['args'][1]).is_absolute() and srv['args'][1].endswith('mcp.py'))
        self.assertIn('--vault', srv['args'])
        self.assertIn('--machines', srv['args'])

        # 2. Codex: ~/.agents/skills, brain-reviewer.toml, and hash-managed config.toml block
        self.assertTrue((self.agents / 'skills/setup/SKILL.md').is_file())
        self.assertTrue((self.codex / 'agents/brain-reviewer.toml').is_file())
        codex_text = (self.codex / 'config.toml').read_text(encoding='utf-8')
        self.assertIn('# BEGIN uzime-brain:mcp-codex sha256=', codex_text)
        self.assertIn('# END uzime-brain:mcp-codex', codex_text)
        parsed_codex = tomllib.loads(codex_text)
        self.assertEqual(parsed_codex['model'], 'gpt-5')
        self.assertEqual(parsed_codex['mcp_servers']['keep']['command'], 'keep-me')
        self.assertEqual(parsed_codex['mcp_servers']['uzime-brain']['args'][0], '-B')

        # 3. Cursor: skills, brain-reviewer.md, and <cursor>/mcp.json
        self.assertTrue((self.cursor / 'skills/setup/SKILL.md').is_file())
        self.assertTrue((self.cursor / 'agents/brain-reviewer.md').is_file())
        cursor_mcp = json.loads((self.cursor / 'mcp.json').read_text(encoding='utf-8'))
        self.assertIn('keep_cursor', cursor_mcp['mcpServers'])
        self.assertEqual(cursor_mcp['mcpServers']['uzime-brain']['command'], srv['command'])
        self.assertEqual(cursor_mcp['mcpServers']['uzime-brain']['args'], srv['args'])

        # 4. OpenCode: skills and <opencode>/opencode.json legacy fallback when mcp.<other>.type already exists
        self.assertTrue((self.opencode / 'skills/setup/SKILL.md').is_file())
        opencode_mcp = json.loads((self.opencode / 'opencode.json').read_text(encoding='utf-8'))
        self.assertIn('keep_oc', opencode_mcp['mcp'])
        oc_srv = opencode_mcp['mcp']['uzime-brain']
        self.assertEqual(oc_srv['type'], 'local')
        self.assertNotIn('enabled', oc_srv)
        self.assertEqual(oc_srv['command'], [srv['command'], *srv['args']])

        # 5. Pi: skills only (CLI-first via brain brief, zero MCP files)
        self.assertTrue((self.pi / 'skills/setup/SKILL.md').is_file())
        self.assertEqual([p.name for p in self.pi.iterdir()], ['skills'])

        # install.py status --check-drift confirms zero drift across all 5 clients
        status_res = self.run_install('status', '--state', self.state, '--check-drift')
        self.assertEqual(status_res.returncode, 0, status_res.stderr)
        status_data = json.loads(status_res.stdout)
        self.assertFalse(status_data['has_drift'])
        self.assertTrue(all(item['present_and_unmodified'] for item in status_data['runs'][-1]['items']))

        # Re-running bootstrap is a no-op
        preview2 = json.loads(self.run_setup(*common).stdout)
        again = json.loads(self.run_setup(*common, '--apply', '--plan-hash', preview2['plan_hash']).stdout)
        self.assertEqual(again['status'], 'nothing_to_do')

        # Rollback restores exact pre-install bytes and removes copied skills/agents across all 5 clients
        rb = self.run_install('rollback', '--state', self.state)
        self.assertEqual(rb.returncode, 0, rb.stdout + rb.stderr)
        self.assertEqual((self.codex / 'config.toml').read_text(encoding='utf-8'), user_codex)
        self.assertEqual(claude_mcp_path.read_text(encoding='utf-8'), user_claude_mcp)
        self.assertEqual((self.cursor / 'mcp.json').read_text(encoding='utf-8'), user_cursor_mcp)
        self.assertEqual((self.opencode / 'opencode.json').read_text(encoding='utf-8'), user_opencode_mcp)
        for folder in (self.claude, self.agents, self.cursor, self.opencode, self.pi):
            self.assertFalse((folder / 'skills').exists())
        self.assertFalse((self.claude / 'agents').exists())
        self.assertFalse((self.codex / 'agents').exists())
        self.assertFalse((self.cursor / 'agents').exists())

    def test_autodetect_discovers_all_five_real_clients_and_skips_junction_client_dir(self):
        fake_home = self.base / 'auto-home'
        for rel in ('.claude', '.codex', '.agents', '.config/opencode', '.pi/agent'):
            (fake_home / rel).mkdir(parents=True)
        outside_cursor = self.base / 'outside-cursor'
        outside_cursor.mkdir()
        junc_cursor = fake_home / '.cursor'
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(outside_cursor), str(junc_cursor))
            self.addCleanup(lambda: os.rmdir(junc_cursor) if junc_cursor.is_junction() else None)
        else:
            with patch('os.name', os.name):
                try:
                    junc_cursor.symlink_to(outside_cursor, target_is_directory=True)
                except (OSError, NotImplementedError):
                    pass

        env = dict(os.environ, HOME=str(fake_home), USERPROFILE=str(fake_home))
        env.pop('CODEX_HOME', None)
        env.pop('XDG_CONFIG_HOME', None)
        with patch.dict(os.environ, env, clear=True):
            res = self.run_setup('bootstrap', '--vault', self.vault, '--with-mcp', '--copy', '--state', self.state, *_host_mcp_python_args(self.base))
        self.assertEqual(res.returncode, 0, res.stderr)
        report = json.loads(res.stdout)
        targets = report['targets']
        self.assertEqual(Path(targets['claude_dir']), (fake_home / '.claude').resolve())
        self.assertEqual(Path(targets['codex_dir']), (fake_home / '.codex').resolve())
        self.assertEqual(Path(targets['agents_dir']), (fake_home / '.agents').resolve())
        self.assertEqual(Path(targets['opencode_dir']), (fake_home / '.config/opencode').resolve())
        self.assertEqual(Path(targets['pi_dir']), (fake_home / '.pi/agent').resolve())
        if os.path.lexists(junc_cursor):
            self.assertIsNone(targets['cursor_dir'], 'junction/symlink client dir must not be auto-detected')

    def test_bootstrap_refuses_state_sources_junction_without_writing_outside(self):
        outside = self.base / 'outside-sources'
        outside.mkdir()
        self.state.mkdir(parents=True)
        sources_link = self.state / 'sources'
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(outside), str(sources_link))
            self.addCleanup(lambda: os.rmdir(sources_link) if sources_link.is_junction() else None)
        else:
            try:
                sources_link.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest('symlinks unavailable')

        res = subprocess.run(
            [
                sys.executable, '-B', str(SETUP), 'bootstrap',
                '--vault', str(self.vault), '--codex-dir', str(self.codex),
                '--with-mcp', '--copy', '--state', str(self.state),
                '--apply', '--plan-hash', 'a' * 64,
            ],
            cwd=self.base, capture_output=True, text=True, encoding='utf-8',
        )
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertEqual(json.loads(res.stderr)['status'], 'refused')
        self.assertEqual(list(outside.iterdir()), [], 'must never write mcp-codex.toml outside state/')

    def _make_dir_link_or_skip(self, target_dir: Path, link_path: Path):
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(target_dir), str(link_path))
            self.addCleanup(lambda p=link_path: os.rmdir(p) if p.is_junction() else None)
        else:
            try:
                link_path.symlink_to(target_dir, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest('symlinks unavailable')

    def test_junction_ancestors_refused_for_claude_mcp_explicit_client_dir_vault_and_env_homes(self):
        outside = self.base / 'outside-targets'
        (outside / 'cursor').mkdir(parents=True)
        (outside / 'opencode').mkdir(parents=True)
        (outside / 'nested_codex').mkdir(parents=True)
        (outside / 'vault').mkdir(parents=True)
        secret_json = outside / 'secret.json'
        secret_json.write_text('{"secret": true}\n', encoding='utf-8')

        junc = self.base / 'junc-parent'
        self._make_dir_link_or_skip(outside, junc)

        # 1. --claude-mcp through junction directory must refuse without modifying secret.json
        r_cmcp = self.run_setup(
            'bootstrap', '--vault', self.vault, '--claude-dir', self.claude,
            '--claude-mcp', junc / 'secret.json', '--with-mcp', '--copy', '--state', self.state, *_host_mcp_python_args(self.base),
        )
        self.assertEqual(r_cmcp.returncode, 1)
        self.assertEqual(json.loads(r_cmcp.stderr)['status'], 'refused')
        self.assertEqual(secret_json.read_text(encoding='utf-8'), '{"secret": true}\n')

        # 2a. --cursor-dir under junction ancestor must refuse
        r_cdir = self.run_setup(
            'bootstrap', '--vault', self.vault, '--cursor-dir', junc / 'cursor',
            '--with-mcp', '--copy', '--state', self.state, *_host_mcp_python_args(self.base),
        )
        self.assertEqual(r_cdir.returncode, 1)
        self.assertEqual(json.loads(r_cdir.stderr)['status'], 'refused')
        self.assertEqual(list((outside / 'cursor').iterdir()), [])

        # 2b. --vault under junction ancestor must refuse
        r_vault = self.run_setup(
            'bootstrap', '--vault', junc / 'vault', '--pi-dir', self.pi, '--copy', '--state', self.state,
        )
        self.assertEqual(r_vault.returncode, 1)
        self.assertEqual(json.loads(r_vault.stderr)['status'], 'refused')

        # 4. Junctioned XDG_CONFIG_HOME and CODEX_HOME skipped in both detect and bootstrap auto-detect
        clean_home = self.base / 'clean-home'
        clean_home.mkdir()
        env = dict(
            os.environ,
            HOME=str(clean_home),
            USERPROFILE=str(clean_home),
            XDG_CONFIG_HOME=str(junc),
            CODEX_HOME=str(junc / 'nested_codex'),
        )
        with patch.dict(os.environ, env, clear=True):
            det = json.loads(self.run_setup('detect').stdout)
            self.assertFalse(det['agents']['opencode']['home']['exists'])
            self.assertFalse(det['agents']['codex']['home']['exists'])
            boot = json.loads(self.run_setup('bootstrap', '--vault', self.vault, '--state', self.state).stdout)
            self.assertIsNone(boot['targets']['opencode_dir'])
            self.assertIsNone(boot['targets']['codex_dir'])

    def test_windows_symlink_fallback_auto_copies_claude_codex_and_cursor_agents(self):
        fake_agents = self.base / 'fake-agents'
        (fake_agents / 'codex').mkdir(parents=True)
        (fake_agents / 'brain-reviewer.md').write_text('---\nname: brain-reviewer\n---\nbody\n', encoding='utf-8')
        (fake_agents / 'codex/brain-reviewer.toml').write_text('sandbox_mode = "read-only"\n', encoding='utf-8')

        args = argparse.Namespace(
            vault=self.vault, machines=None, claude_dir=self.claude, codex_dir=self.codex,
            agents_dir=None, cursor_dir=self.cursor, opencode_dir=None, pi_dir=None,
            claude_mcp=None, with_mcp=False, copy=False, state=self.state,
            python=None, apply=False, plan_hash=None,
        )
        buf = io.StringIO()
        with patch.object(setup_mod, 'AGENTS', fake_agents), \
                patch.object(setup_mod, 'supports_file_symlinks', return_value=False), \
                redirect_stdout(buf):
            code = setup_mod.cmd_bootstrap(args)
        self.assertEqual(code, 0)
        preview = json.loads(buf.getvalue())
        self.assertEqual(preview['modes'], {'skills': 'link', 'agents': 'copy', 'agent_mode_reason': 'windows_symlink_fallback'})

        by_id = {step['id']: step for step in preview['steps']}
        for agent_id in ('agent-brain-reviewer-claude', 'agent-brain-reviewer-codex', 'agent-brain-reviewer-cursor'):
            self.assertEqual(by_id[agent_id]['kind'], 'copy')
            self.assertEqual(by_id[agent_id]['action'], 'create_copy')

        args.apply = True
        args.plan_hash = preview['plan_hash']
        with patch.object(setup_mod, 'AGENTS', fake_agents), \
                patch.object(setup_mod, 'supports_file_symlinks', return_value=False), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(setup_mod.cmd_bootstrap(args), 0)
        self.assertTrue((self.claude / 'agents/brain-reviewer.md').is_file())
        self.assertFalse((self.claude / 'agents/brain-reviewer.md').is_symlink())
        self.assertTrue((self.cursor / 'agents/brain-reviewer.md').is_file())
        self.assertEqual((self.codex / 'agents/brain-reviewer.toml').read_text(encoding='utf-8'), 'sandbox_mode = "read-only"\n')
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)


class PortableVaultV2Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.vault = self.base / 'my-vault'
        self.vault.mkdir()
        self.machines = self.base / 'local-cfg/machines.toml'

    def run_setup(self, *args):
        return _run_in_process(setup_mod, args, self.base)

    def test_init_v2_dry_run_apply_scaffold_lint_and_bootstrap_machines_binding(self):
        args = [
            'init', '--vault', self.vault, '--format', 'v2', '--vault-name', 'Work Brain',
            '--machines', self.machines, '--name', 'Ada Lovelace',
            '--reading-language', 'en', '--reply-language', 'tr',
            '--time-zone', 'Europe/Istanbul', '--project-root', '~/Projects',
        ]
        dry = self.run_setup(*args)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_report = json.loads(dry.stdout)
        self.assertFalse(dry_report['applied'])
        self.assertIn('brain.toml', dry_report['draft'])
        self.assertIn('machines.toml', dry_report['draft'])
        self.assertIn('Projects.base', dry_report['draft'])
        self.assertEqual(list(self.vault.iterdir()), [])
        self.assertFalse(self.machines.exists())

        applied = self.run_setup(*args, '--apply')
        self.assertEqual(applied.returncode, 0, applied.stderr)
        brain = tomllib.loads((self.vault / 'brain.toml').read_text(encoding='utf-8'))
        self.assertEqual(brain['schema_version'], 2)
        self.assertEqual(brain['vault'], {'name': 'Work Brain', 'id': 'work-brain'})
        self.assertEqual(brain['preferences'], {'reading_language': 'en', 'reply_language': 'tr', 'time_zone': 'Europe/Istanbul'})
        self.assertEqual(brain['repos'], {})
        self.assertNotIn('workspace', brain)

        machines = tomllib.loads(self.machines.read_text(encoding='utf-8'))
        self.assertEqual(machines['schema_version'], 1)
        self.assertEqual(Path(machines['default_vault']).resolve(), self.vault.resolve())
        self.assertEqual(Path(machines['vaults']['work-brain']['path']).resolve(), self.vault.resolve())
        self.assertEqual(machines['workspace']['project_root'], '~/Projects')
        self.assertTrue((self.vault / 'Projects.base').is_file())

        again = self.run_setup(*args, '--apply')
        self.assertEqual(again.returncode, 2)
        self.assertIn('never overwritten', again.stderr)

        # Scaffold on brain.toml creates projects/ and wisdom/{decisions,patterns,mistakes}/ so lint.py works immediately
        sc = self.run_setup('scaffold', '--vault', self.vault, '--apply')
        self.assertEqual(sc.returncode, 0, sc.stderr)
        sc_report = json.loads(sc.stdout)
        for expected_dir in ('projects/', 'wisdom/', 'wisdom/decisions/', 'wisdom/patterns/', 'wisdom/mistakes/'):
            self.assertIn(expected_dir, sc_report['create'])
            self.assertTrue((self.vault / expected_dir.rstrip('/')).is_dir())
        self.assertIn('Projects.base', sc_report['kept'])

        lint_res = subprocess.run(
            [sys.executable, '-B', str(LINT), str(self.vault / 'brain.toml'), str(self.vault / 'projects'), '--machines', str(self.machines)],
            capture_output=True, text=True, encoding='utf-8',
        )
        self.assertEqual(lint_res.returncode, 0, lint_res.stderr)
        self.assertEqual(json.loads(lint_res.stdout)['findings'], [])

        # Bootstrap with inline # comments in machines.toml updates default_vault & path cleanly on --apply
        partial_machines = self.base / 'partial/machines.toml'
        partial_machines.parent.mkdir()
        partial_machines.write_text(
            'schema_version = 1 # local machine mappings\n\n'
            '[vaults.work-brain] # vault section comment\n\n'
            '[repos]\n',
            encoding='utf-8',
        )
        pi_dir = self.base / 'pi-client'
        pi_dir.mkdir()
        prev = json.loads(self.run_setup('bootstrap', '--vault', self.vault, '--machines', partial_machines, '--pi-dir', pi_dir, '--copy').stdout)
        self.assertEqual(prev['machines_binding']['action'], 'update')
        self.assertNotIn('default_vault', tomllib.loads(partial_machines.read_text(encoding='utf-8')))

        app = self.run_setup('bootstrap', '--vault', self.vault, '--machines', partial_machines, '--pi-dir', pi_dir, '--copy', '--apply', '--plan-hash', prev['plan_hash'])
        self.assertEqual(app.returncode, 0, app.stderr)
        updated_m = tomllib.loads(partial_machines.read_text(encoding='utf-8'))
        self.assertEqual(Path(updated_m['default_vault']).resolve(), self.vault.resolve())
        self.assertEqual(Path(updated_m['vaults']['work-brain']['path']).resolve(), self.vault.resolve())

    def test_scaffold_refuses_junctioned_vault_and_junctioned_vault_subfolder(self):
        outside_vault = self.base / 'outside-vault'
        outside_vault.mkdir()
        (outside_vault / 'brain.toml').write_text('schema_version = 2\n[vault]\nname = "V"\n[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n[repos]\n', encoding='utf-8')
        outside_tpl = self.base / 'outside-templates'
        outside_tpl.mkdir()

        junc_vault = self.base / 'junc-vault'
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(outside_vault), str(junc_vault))
            self.addCleanup(lambda: os.rmdir(junc_vault) if junc_vault.is_junction() else None)
        else:
            try:
                junc_vault.symlink_to(outside_vault, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest('symlinks unavailable')

        # 3a. --vault <junc_vault> refused
        r1 = self.run_setup('scaffold', '--vault', junc_vault, '--format', 'v2', '--apply')
        self.assertEqual(r1.returncode, 1)
        self.assertEqual(json.loads(r1.stderr)['status'], 'refused')
        self.assertEqual([p.name for p in outside_vault.iterdir()], ['brain.toml'])

        # 3b. real vault with vault/templates -> outside_tpl junction refused
        (self.vault / 'brain.toml').write_text((outside_vault / 'brain.toml').read_text(encoding='utf-8'), encoding='utf-8')
        tpl_link = self.vault / 'templates'
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(outside_tpl), str(tpl_link))
            self.addCleanup(lambda: os.rmdir(tpl_link) if tpl_link.is_junction() else None)
        else:
            tpl_link.symlink_to(outside_tpl, target_is_directory=True)

        r2 = self.run_setup('scaffold', '--vault', self.vault, '--format', 'v2', '--apply')
        self.assertEqual(r2.returncode, 1)
        self.assertEqual(json.loads(r2.stderr)['status'], 'refused')
        self.assertEqual(list(outside_tpl.iterdir()), [], 'must never write templates outside vault/')

    def test_skills_and_agents_copy_mode_emit_v2_spec(self):
        spec_skills = self.base / 'skills.toml'
        res = self.run_setup('skills', '--skill', 'setup', '--mode', 'copy', '--folder', f'claude={self.base / "sk"}', '--output', spec_skills)
        self.assertEqual(res.returncode, 0, res.stderr)
        parsed = tomllib.loads(spec_skills.read_text(encoding='utf-8'))
        self.assertEqual(parsed['schema_version'], 2)
        self.assertEqual(parsed['item'][0]['kind'], 'copy')

        spec_agents = self.base / 'agents.toml'
        res2 = self.run_setup('agents', '--mode', 'copy', '--folder', f'claude={self.base / "ag"}', '--output', spec_agents)
        self.assertEqual(res2.returncode, 0, res2.stderr)
        parsed2 = tomllib.loads(spec_agents.read_text(encoding='utf-8'))
        self.assertEqual(parsed2['schema_version'], 2)
        self.assertEqual(parsed2['item'][0]['kind'], 'copy')

    def test_detect_runs_without_yaml_or_markdown_it(self):
        code = (
            'import sys, runpy\n'
            f'sys.path.insert(0, {str(SCRIPTS)!r})\n'
            "sys.modules['yaml'] = None\nsys.modules['markdown_it'] = None\n"
            "sys.argv = ['setup.py', 'detect']\n"
            f'runpy.run_path({str(SETUP)!r}, run_name="__main__")\n'
        )
        res = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        report = json.loads(res.stdout)
        self.assertIs(report['checks']['requirements_importable'], False)
        self.assertIn('windows_store_alias', report['checks'])
        for client in ('claude', 'codex', 'cursor', 'opencode', 'pi'):
            self.assertIn(client, report['agents'])

    def test_zero_flag_scaffold_and_bootstrap_use_configured_v2_vault_and_machines(self):
        init_res = self.run_setup(
            'init', '--vault', self.vault, '--format', 'v2', '--vault-name', 'Zero Flag Brain',
            '--machines', self.machines, '--name', 'Ada Lovelace',
            '--reading-language', 'en', '--reply-language', 'en', '--time-zone', 'UTC', '--apply',
        )
        self.assertEqual(init_res.returncode, 0, init_res.stderr)

        pi_dir = self.base / 'pi-zero'
        pi_dir.mkdir()
        claude_dir = self.base / 'claude-zero'
        claude_dir.mkdir()
        env = dict(os.environ, UZIME_BRAIN_MACHINES=str(self.machines))
        env.pop('UZIME_BRAIN_VAULT', None)
        env.pop('UZIME_BRAIN_CONFIG', None)

        with patch.dict(os.environ, env, clear=True):
            # Zero-flag scaffold --example --apply resolves vault via machines.toml and copies all 6 example files
            sc = self.run_setup('scaffold', '--example', '--apply')
            self.assertEqual(sc.returncode, 0, sc.stderr)
            self.assertTrue((self.vault / 'example/About this example.md').is_file())
            self.assertTrue((self.vault / 'example/shelf/shelf.md').is_file())
            self.assertTrue((self.vault / 'example/shelf/compiled/Shelf - Overview.md').is_file())
            self.assertTrue((self.vault / 'example/shelf/notes/Shelf - Idea.md').is_file())

            # Zero-flag bootstrap --with-mcp resolves both vault and machines.toml
            boot = self.run_setup('bootstrap', '--claude-dir', claude_dir, '--pi-dir', pi_dir, '--with-mcp', '--copy', *_host_mcp_python_args(self.base))
            self.assertEqual(boot.returncode, 0, boot.stderr)
            report = json.loads(boot.stdout)
            self.assertEqual(Path(report['vault']).resolve(), self.vault.resolve())
            self.assertEqual(Path(report['machines']).resolve(), self.machines.resolve())
            self.assertEqual(Path(report['mcp']['vault']).resolve(), self.vault.resolve())
            self.assertEqual(Path(report['mcp']['machines']).resolve(), self.machines.resolve())
            self.assertIn('brain install rollback', report['rollback'])

    def test_wheel_mode_defaults_to_copy_allows_explicit_link_and_never_falls_back_to_site_packages_vault(self):
        fake_pkg = self.base / 'fake-site-packages'
        (fake_pkg / 'core/skills/setup').mkdir(parents=True)
        (fake_pkg / 'core/skills/setup/SKILL.md').write_text('---\nname: setup\n---\n', encoding='utf-8')
        (fake_pkg / 'core/agents').mkdir(parents=True)
        (fake_pkg / 'core/agents/brain-reviewer.md').write_text('---\nname: brain-reviewer\n---\n', encoding='utf-8')
        (fake_pkg / 'core/scripts').mkdir(parents=True)
        (fake_pkg / 'core/scripts/mcp.py').write_text('# stub\n', encoding='utf-8')

        empty_home = self.base / 'wheel-home'
        empty_home.mkdir()
        pi_dir = self.base / 'wheel-pi'
        pi_dir.mkdir()
        env = dict(os.environ, HOME=str(empty_home), USERPROFILE=str(empty_home), UZIME_BRAIN_MACHINES='')
        env.pop('UZIME_BRAIN_VAULT', None)
        env.pop('UZIME_BRAIN_CONFIG', None)

        with patch.object(setup_mod, 'PRODUCT', fake_pkg), \
                patch.object(setup_mod, 'SKILLS', fake_pkg / 'core/skills'), \
                patch.object(setup_mod, 'AGENTS', fake_pkg / 'core/agents'), \
                patch.dict(os.environ, env, clear=True):
            # Unconfigured zero-flag bootstrap & scaffold in wheel mode refuse instead of targeting site-packages/vault
            r_boot = self.run_setup('bootstrap', '--pi-dir', pi_dir)
            self.assertEqual(r_boot.returncode, 2)
            self.assertIn('pass --vault <dir> or configure default_vault', r_boot.stderr)
            self.assertFalse((fake_pkg / 'vault').exists())

            r_scaf = self.run_setup('scaffold')
            self.assertEqual(r_scaf.returncode, 2)
            self.assertIn('pass --vault <dir> or configure default_vault', r_scaf.stderr)

            # With --vault, wheel bootstrap defaults skill_mode & agent_mode to copy
            r_def = self.run_setup('bootstrap', '--vault', self.vault, '--pi-dir', pi_dir)
            self.assertEqual(r_def.returncode, 0, r_def.stderr)
            rep_def = json.loads(r_def.stdout)
            self.assertEqual(rep_def['modes'], {'skills': 'copy', 'agents': 'copy', 'agent_mode_reason': 'wheel_install_default'})

            # Explicit --link in wheel mode uses link mode for skills
            r_lnk = self.run_setup('bootstrap', '--vault', self.vault, '--pi-dir', pi_dir, '--link')
            self.assertEqual(r_lnk.returncode, 0, r_lnk.stderr)
            rep_lnk = json.loads(r_lnk.stdout)
            self.assertEqual(rep_lnk['modes']['skills'], 'link')

            # Combining --copy and --link is rejected
            r_both = self.run_setup('bootstrap', '--vault', self.vault, '--pi-dir', pi_dir, '--copy', '--link')
            self.assertEqual(r_both.returncode, 2)
            self.assertIn('cannot combine --copy and --link', r_both.stderr)

    def test_scaffold_example_raises_when_example_notes_missing_and_machines_binding_handles_bom_and_spaces(self):
        empty_notes = self.base / 'empty-example-notes'
        empty_notes.mkdir()
        with patch.object(setup_mod, 'EXAMPLE_NOTES', empty_notes):
            with self.assertRaises(ValueError):
                setup_mod.scaffold_files(True, include_base=True)

        # BOM-prefixed brain.toml + BOM-prefixed machines.toml with trailing spaces (no # comment)
        (self.vault / 'brain.toml').write_bytes(
            b'\xef\xbb\xbfschema_version = 2\n[vault]\nname = "BOM Vault"\nid = "bom-vault"\n'
            b'[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n[repos]\n'
        )
        self.machines.parent.mkdir(parents=True, exist_ok=True)
        self.machines.write_bytes(b'\xef\xbb\xbfschema_version = 1   \n\n[vaults.bom-vault]   \n\n[repos]\n')

        synced = setup_mod._sync_v2_machines_binding(self.vault, self.machines, apply=True)
        self.assertEqual(synced['action'], 'update')
        self.assertFalse(self.machines.read_bytes().startswith(b'\xef\xbb\xbf'))
        parsed = tomllib.loads(self.machines.read_text(encoding='utf-8'))
        self.assertEqual(Path(parsed['default_vault']).resolve(), self.vault.resolve())
        self.assertEqual(Path(parsed['vaults']['bom-vault']['path']).resolve(), self.vault.resolve())


class LiveStalenessDemoTests(unittest.TestCase):
    def test_live_staleness_json_human_formatting_and_cp1252_turkish_stdio(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            dest = base / 'şahin_demo'
            res = subprocess.run(
                [sys.executable, '-B', str(DEMO), str(dest), '--live-staleness'],
                capture_output=True, text=True, encoding='utf-8',
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = json.loads(res.stdout)
            self.assertEqual(payload['before_state'], 'no_tracked_source_change_detected')
            self.assertEqual(payload['after_state'], 'review_needed')
            self.assertEqual(payload['changed_file'], 'app.py')
            self.assertEqual(payload['affected_paths'], ['app.py'])
            self.assertEqual(Path(payload['root']), dest)
            self.assertIsInstance(payload['elapsed_ms'], int)
            self.assertGreaterEqual(payload['elapsed_ms'], 0)
            self.assertNotEqual(payload['baseline_commit'], payload['new_commit'])

            human_text = demo_mod._format_human_live(payload)
            self.assertIn('no_tracked_source_change_detected', human_text)
            self.assertIn('review_needed', human_text)
            self.assertIn('app.py', human_text)
            self.assertIn('şahin_demo', human_text)

            # Verify configure_utf8_stdio() prevents UnicodeEncodeError under cp1252 stdout
            raw_buf = io.BytesIO()
            cp1252_stdout = io.TextIOWrapper(raw_buf, encoding='cp1252', errors='strict')
            with patch.object(sys, 'stdout', cp1252_stdout), \
                    patch.object(sys, 'argv', ['demo.py', str(dest), '--live-staleness', '--human']), \
                    patch.object(demo_mod, 'run_live_staleness_demo', return_value=payload):
                self.assertEqual(demo_mod.main(), 0)
                cp1252_stdout.flush()
            self.assertIn('şahin_demo', raw_buf.getvalue().decode('utf-8'))


if __name__ == '__main__':
    unittest.main()
