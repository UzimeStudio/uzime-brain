import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'core/scripts'
SETUP = SCRIPTS / 'setup.py'
INSTALL = SCRIPTS / 'install.py'
DEMO = SCRIPTS / 'demo.py'

sys.path.insert(0, str(SCRIPTS))
import setup as setup_mod  # noqa: E402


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
        self.claude.mkdir()
        self.codex.mkdir()
        self.agents.mkdir()
        self.state = self.base / 'state'

    def run_setup(self, *args):
        return subprocess.run(
            [sys.executable, '-B', str(SETUP), *map(str, args)],
            cwd=self.base,
            capture_output=True,
            text=True,
            encoding='utf-8',
        )

    def run_install(self, *args):
        return subprocess.run(
            [sys.executable, '-B', str(INSTALL), *map(str, args)],
            cwd=self.base,
            capture_output=True,
            text=True,
            encoding='utf-8',
        )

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
            'bootstrap',
            '--vault', self.vault,
            '--claude-dir', self.claude,
            '--codex-dir', self.codex,
            '--with-mcp',
            '--state', self.state,
            '--python', r'C:\Users\alice\AppData\Local\Microsoft\WindowsApps\python.exe',
        )
        self.assertEqual(result.returncode, 1)
        refusal = json.loads(result.stderr)
        self.assertEqual(refusal['status'], 'refused')
        self.assertIn('WindowsApps', refusal['reason'])
        self.assertIn('Codex', refusal['reason'])
        self.assertFalse(self.state.exists())
        self.assertEqual(list(self.claude.iterdir()), [])
        self.assertEqual(list(self.codex.iterdir()), [])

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
        # Non-BMP emoji and DEL must produce valid TOML 1.0.0 without UTF-16 surrogates
        brain = setup_mod.render_brain_config('Brain \U0001f600', 'brain', 'en', 'tr', 'Europe/Istanbul')
        self.assertNotIn('\\ud83d', brain.lower())
        self.assertEqual(tomllib.loads(brain)['vault']['name'], 'Brain \U0001f600')

        machines = setup_mod.render_machines_config('C:\\Users\\ada\\Projects \U0001f680')
        self.assertEqual(tomllib.loads(machines)['workspace']['project_root'], 'C:\\Users\\ada\\Projects \U0001f680')

        spec_text = setup_mod._format_install_spec_v2([
            {'id': 'emoji', 'kind': 'json', 'target': Path('/tmp/\U0001f600.json'), 'set': {'k': 'v \U0001f600\x7f'}},
        ])
        self.assertEqual(tomllib.loads(spec_text)['item'][0]['set']['k'], 'v \U0001f600\x7f')

        # DEL (0x7F), control chars, lone surrogates, and triple single quotes rejected in literal strings
        for bad in ('has\x7fdel', 'line\nbreak', 'nul\x00byte', '\ud800', "C:\\a'''b"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    setup_mod.toml_literal_string(bad)

        # Single quotes including leading and 1-2 trailing single quotes round-trip via '''...'''
        for good in (r"C:\Users\O'Brien\vault", r"C:\a''b", r"'leading", r"C:\Users\trailing'", r"C:\Users\two''"):
            with self.subTest(good=good):
                lit = setup_mod.toml_literal_string(good)
                self.assertEqual(tomllib.loads(f'p = {lit}\n')['p'], good)

    def test_autodetect_codex_without_dot_agents_does_not_block_plan(self):
        fake_home = self.base / 'fake-home'
        (fake_home / '.codex').mkdir(parents=True)
        env = dict(os.environ, HOME=str(fake_home), USERPROFILE=str(fake_home))
        env.pop('CODEX_HOME', None)
        result = subprocess.run(
            [sys.executable, '-B', str(SETUP), 'bootstrap', '--vault', str(self.vault), '--with-mcp', '--state', str(self.state)],
            cwd=self.base,
            env=env,
            capture_output=True,
            text=True,
            encoding='utf-8',
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertFalse(report['blocked'])
        self.assertIsNone(report['targets']['agents_dir'])
        self.assertTrue(any('.agents' in w for w in report.get('warnings', [])))
        self.assertEqual(report['summary'].get('refuse', 0), 0)
        self.assertFalse(self.state.exists())

    def test_bootstrap_preview_is_read_only_deterministic_and_requires_matching_hash(self):
        common = [
            'bootstrap',
            '--vault', self.vault,
            '--machines', self.machines,
            '--claude-dir', self.claude,
            '--codex-dir', self.codex,
            '--agents-dir', self.agents,
            '--with-mcp',
            '--copy',
            '--state', self.state,
        ]
        first = self.run_setup(*common)
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self.run_setup(*common)
        self.assertEqual(second.returncode, 0, second.stderr)
        p1 = json.loads(first.stdout)
        p2 = json.loads(second.stdout)
        self.assertFalse(p1['applied'])
        self.assertEqual(p1['status'], 'preview')
        self.assertEqual(p1['plan_hash'], p2['plan_hash'])
        self.assertFalse(self.state.exists())
        self.assertEqual(list(self.claude.iterdir()), [])
        self.assertEqual(list(self.codex.iterdir()), [])
        self.assertEqual(list(self.agents.iterdir()), [])

        # Missing --plan-hash refused
        missing_hash = self.run_setup(*common, '--apply')
        self.assertEqual(missing_hash.returncode, 2)
        self.assertIn('--plan-hash', missing_hash.stderr)
        self.assertFalse(self.state.exists())

        # Wrong --plan-hash refused
        wrong_hash = self.run_setup(*common, '--apply', '--plan-hash', '0' * 64)
        self.assertEqual(wrong_hash.returncode, 1)
        self.assertIn('plan hash', wrong_hash.stderr)
        self.assertFalse(self.state.exists())

    def test_bootstrap_apply_verify_idempotent_and_rollback_with_mcp(self):
        user_codex = '# My Codex config\nmodel = "gpt-5"\n\n[mcp_servers.keep]\ncommand = \'keep-me\'\n'
        (self.codex / 'config.toml').write_text(user_codex, encoding='utf-8', newline='\n')
        user_claude_mcp = json.dumps({'mcpServers': {'keep': {'command': 'other'}}}, indent=2) + '\n'
        (self.claude / 'mcp.json').write_text(user_claude_mcp, encoding='utf-8', newline='\n')

        common = [
            'bootstrap',
            '--vault', self.vault,
            '--machines', self.machines,
            '--claude-dir', self.claude,
            '--codex-dir', self.codex,
            '--agents-dir', self.agents,
            '--with-mcp',
            '--copy',
            '--state', self.state,
        ]
        preview = json.loads(self.run_setup(*common).stdout)
        applied = self.run_setup(*common, '--apply', '--plan-hash', preview['plan_hash'])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        report = json.loads(applied.stdout)
        self.assertEqual(report['status'], 'applied')

        # Claude skills, reviewer agent, and MCP JSON installed without ${CLAUDE_PLUGIN_ROOT}
        self.assertTrue((self.claude / 'skills/setup/SKILL.md').is_file())
        self.assertTrue((self.claude / 'agents/brain-reviewer.md').is_file())
        self.assertTrue((self.agents / 'skills/setup/SKILL.md').is_file())
        claude_mcp_text = (self.claude / 'mcp.json').read_text(encoding='utf-8')
        self.assertNotIn('${CLAUDE_PLUGIN_ROOT}', claude_mcp_text)
        claude_mcp = json.loads(claude_mcp_text)
        self.assertIn('keep', claude_mcp['mcpServers'])
        srv = claude_mcp['mcpServers']['uzime-brain']
        self.assertTrue(Path(srv['command']).is_absolute())
        self.assertEqual(srv['args'][0], '-B')
        self.assertTrue(Path(srv['args'][1]).is_absolute())
        self.assertTrue(srv['args'][1].endswith('mcp.py'))
        self.assertIn('--vault', srv['args'])
        self.assertIn('--machines', srv['args'])

        # Codex config.toml preserves user config and embeds hash-managed single-quoted block
        codex_text = (self.codex / 'config.toml').read_text(encoding='utf-8')
        self.assertIn('# BEGIN uzime-brain:mcp-codex sha256=', codex_text)
        self.assertIn('# END uzime-brain:mcp-codex', codex_text)
        parsed_codex = tomllib.loads(codex_text)
        self.assertEqual(parsed_codex['model'], 'gpt-5')
        self.assertEqual(parsed_codex['mcp_servers']['keep']['command'], 'keep-me')
        self.assertEqual(parsed_codex['mcp_servers']['uzime-brain']['args'][0], '-B')

        # install.py status --check-drift confirms zero drift
        status_res = self.run_install('status', '--state', self.state, '--check-drift')
        self.assertEqual(status_res.returncode, 0, status_res.stderr)
        status_data = json.loads(status_res.stdout)
        self.assertFalse(status_data['has_drift'])
        self.assertTrue(all(item['present_and_unmodified'] for item in status_data['runs'][-1]['items']))

        # Re-running bootstrap is a no-op
        preview2 = json.loads(self.run_setup(*common).stdout)
        again = json.loads(self.run_setup(*common, '--apply', '--plan-hash', preview2['plan_hash']).stdout)
        self.assertEqual(again['status'], 'nothing_to_do')

        # Rollback restores exact pre-install bytes and removes copied skills/agents
        rb = self.run_install('rollback', '--state', self.state)
        self.assertEqual(rb.returncode, 0, rb.stdout + rb.stderr)
        self.assertEqual((self.codex / 'config.toml').read_text(encoding='utf-8'), user_codex)
        self.assertEqual((self.claude / 'mcp.json').read_text(encoding='utf-8'), user_claude_mcp)
        self.assertFalse((self.claude / 'skills').exists())
        self.assertFalse((self.claude / 'agents').exists())
        self.assertFalse((self.agents / 'skills').exists())

    def test_windows_symlink_fallback_auto_copies_claude_and_codex_agents(self):
        fake_agents = self.base / 'fake-agents'
        (fake_agents / 'codex').mkdir(parents=True)
        (fake_agents / 'brain-reviewer.md').write_text('---\nname: brain-reviewer\n---\nbody\n', encoding='utf-8')
        (fake_agents / 'codex/brain-reviewer.toml').write_text('sandbox_mode = "read-only"\n', encoding='utf-8')

        args = argparse.Namespace(
            vault=self.vault,
            machines=None,
            claude_dir=self.claude,
            codex_dir=self.codex,
            agents_dir=None,
            claude_mcp=None,
            with_mcp=False,
            copy=False,
            state=self.state,
            python=None,
            apply=False,
            plan_hash=None,
        )
        buf = io.StringIO()
        with patch.object(setup_mod, 'AGENTS', fake_agents), \
                patch.object(setup_mod, 'supports_file_symlinks', return_value=False), \
                redirect_stdout(buf):
            code = setup_mod.cmd_bootstrap(args)
        self.assertEqual(code, 0)
        preview = json.loads(buf.getvalue())
        self.assertEqual(preview['modes']['skills'], 'link')
        self.assertEqual(preview['modes']['agents'], 'copy')
        self.assertEqual(preview['modes']['agent_mode_reason'], 'windows_symlink_fallback')

        by_id = {step['id']: step for step in preview['steps']}
        self.assertEqual(by_id['agent-brain-reviewer-claude']['kind'], 'copy')
        self.assertEqual(by_id['agent-brain-reviewer-claude']['action'], 'create_copy')
        self.assertEqual(by_id['agent-brain-reviewer-codex']['kind'], 'copy')
        self.assertEqual(by_id['agent-brain-reviewer-codex']['action'], 'create_copy')

        # Apply the auto-copy agents (also verify skill dir links work on Windows via junction/symlink)
        args.apply = True
        args.plan_hash = preview['plan_hash']
        buf2 = io.StringIO()
        with patch.object(setup_mod, 'AGENTS', fake_agents), \
                patch.object(setup_mod, 'supports_file_symlinks', return_value=False), \
                redirect_stdout(buf2):
            code2 = setup_mod.cmd_bootstrap(args)
        self.assertEqual(code2, 0)
        self.assertTrue((self.claude / 'agents/brain-reviewer.md').is_file())
        self.assertFalse((self.claude / 'agents/brain-reviewer.md').is_symlink())
        self.assertTrue((self.codex / 'agents/brain-reviewer.toml').is_file())
        self.assertEqual((self.codex / 'agents/brain-reviewer.toml').read_text(encoding='utf-8'), 'sandbox_mode = "read-only"\n')

        # Clean up junctions/copies via rollback before TemporaryDirectory cleanup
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
        return subprocess.run(
            [sys.executable, '-B', str(SETUP), *map(str, args)],
            cwd=self.base,
            capture_output=True,
            text=True,
            encoding='utf-8',
        )

    def test_init_v2_dry_run_and_apply_with_machines_and_projects_base(self):
        args = [
            'init',
            '--vault', self.vault,
            '--format', 'v2',
            '--vault-name', 'Work Brain',
            '--machines', self.machines,
            '--name', 'Ada Lovelace',
            '--reading-language', 'en',
            '--reply-language', 'tr',
            '--time-zone', 'Europe/Istanbul',
            '--project-root', '~/Projects',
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
        self.assertEqual(machines['workspace']['project_root'], '~/Projects')
        self.assertTrue((self.vault / 'Projects.base').is_file())

        # Never overwrites existing files
        again = self.run_setup(*args, '--apply')
        self.assertEqual(again.returncode, 2)
        self.assertIn('never overwritten', again.stderr)

        # Scaffold on brain.toml vault creates wisdom/ and keeps existing Projects.base
        sc = self.run_setup('scaffold', '--vault', self.vault, '--apply')
        self.assertEqual(sc.returncode, 0, sc.stderr)
        sc_report = json.loads(sc.stdout)
        self.assertIn('wisdom/', sc_report['create'])
        self.assertIn('Projects.base', sc_report['kept'])
        self.assertTrue((self.vault / 'wisdom').is_dir())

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


class LiveStalenessDemoTests(unittest.TestCase):
    def test_live_staleness_json_and_human_output(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            dest_json = base / 'demo-json'
            res = subprocess.run(
                [sys.executable, '-B', str(DEMO), str(dest_json), '--live-staleness'],
                capture_output=True,
                text=True,
                encoding='utf-8',
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = json.loads(res.stdout)
            self.assertEqual(payload['before_state'], 'no_tracked_source_change_detected')
            self.assertEqual(payload['after_state'], 'review_needed')
            self.assertEqual(payload['changed_file'], 'app.py')
            self.assertEqual(payload['affected_paths'], ['app.py'])
            self.assertEqual(Path(payload['root']), dest_json)
            self.assertIsInstance(payload['elapsed_ms'], int)
            self.assertGreaterEqual(payload['elapsed_ms'], 0)
            self.assertNotEqual(payload['baseline_commit'], payload['new_commit'])

            dest_human = base / 'demo-human'
            res_h = subprocess.run(
                [sys.executable, '-B', str(DEMO), str(dest_human), '--live-staleness', '--human'],
                capture_output=True,
                text=True,
                encoding='utf-8',
            )
            self.assertEqual(res_h.returncode, 0, res_h.stderr)
            self.assertIn('no_tracked_source_change_detected', res_h.stdout)
            self.assertIn('review_needed', res_h.stdout)
            self.assertIn('app.py', res_h.stdout)


if __name__ == '__main__':
    unittest.main()
