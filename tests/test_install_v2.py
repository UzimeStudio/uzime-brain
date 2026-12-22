import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'core/scripts'
INSTALL = SCRIPTS / 'install.py'
sys.path.insert(0, str(SCRIPTS))
import _common  # noqa: E402
import _tz_win  # noqa: E402
import install as install_mod  # noqa: E402
import setup as setup_mod  # noqa: E402


class InstallV2Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.home = self.base / 'home'
        (self.home / '.claude').mkdir(parents=True)
        (self.home / '.codex').mkdir(parents=True)
        self.state = self.base / 'state'

    def write_spec(self, text, name='spec.toml'):
        path = self.base / name
        path.write_text(text, encoding='utf-8', newline='\n')
        return path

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
        return subprocess.CompletedProcess(
            args=[str(INSTALL), *map(str, args)],
            returncode=code,
            stdout=stdout.getvalue(),
            stderr=stderr.getvalue(),
        )

    def plan(self, spec, use_state=False):
        args = ['plan', spec]
        if use_state:
            args.extend(['--state', self.state])
        result = self.run_install(*args)
        payload = json.loads(result.stdout) if result.stdout.strip() else json.loads(result.stderr)
        return result, payload

    def apply(self, spec, plan_hash=None, use_state=False):
        if plan_hash is None:
            plan_hash = self.plan(spec, use_state=use_state)[1]['plan_hash']
        return self.run_install('apply', spec, '--state', self.state, '--plan-hash', plan_hash)

    def status(self, check_drift=True):
        args = ['status', '--state', self.state]
        if check_drift:
            args.append('--check-drift')
        result = self.run_install(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_copy_file_plan_apply_drift_update_and_rollback(self):
        src = self.base / 'agent.md'
        src.write_text('v1 reviewer\n', encoding='utf-8')
        target = self.home / '.claude/agents/brain-reviewer.md'
        spec = self.write_spec(
            'schema_version = 2\n\n'
            '[[item]]\n'
            'id = "agent-copy"\n'
            'kind = "copy"\n'
            f'target = {json.dumps(str(target))}\n'
            f'source = {json.dumps(str(src))}\n'
            'create_folder = true\n'
        )
        res, plan = self.plan(spec)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(plan['steps'][0]['action'], 'create_copy')
        self.assertFalse(target.parent.exists())

        self.assertEqual(self.apply(spec, plan['plan_hash']).returncode, 0)
        self.assertEqual(target.read_text(encoding='utf-8'), 'v1 reviewer\n')
        st = self.status(check_drift=True)
        self.assertFalse(st['has_drift'])
        item = st['runs'][-1]['items'][0]
        self.assertTrue(item['present_and_unmodified'])
        self.assertFalse(item['drifted'])

        # Idempotent re-plan
        self.assertEqual(self.plan(spec, use_state=True)[1]['steps'][0]['action'], 'unchanged')

        # Source changes -> drift reported as source_changed
        src.write_text('v2 reviewer\n', encoding='utf-8')
        st_drift = self.status(check_drift=True)
        self.assertTrue(st_drift['has_drift'])
        item = st_drift['runs'][-1]['items'][0]
        self.assertTrue(item['present_and_unmodified'])
        self.assertTrue(item['drifted'])
        self.assertTrue(item['source_changed'])
        self.assertFalse(item['target_modified'])

        # Replacing copy without --state refuses
        no_state_res, no_state_plan = self.plan(spec, use_state=False)
        self.assertEqual(no_state_res.returncode, 1)
        self.assertEqual(no_state_plan['steps'][0]['action'], 'refuse')

        # Replacing copy WITH --state backs up and updates cleanly
        upd_res, upd_plan = self.plan(spec, use_state=True)
        self.assertEqual(upd_res.returncode, 0, upd_res.stderr)
        self.assertEqual(upd_plan['steps'][0]['action'], 'replace_copy')
        self.assertEqual(self.apply(spec, upd_plan['plan_hash']).returncode, 0)
        self.assertEqual(target.read_text(encoding='utf-8'), 'v2 reviewer\n')

        # After update, superseded run 1 does not trigger false has_drift
        st_after = self.status(check_drift=True)
        self.assertFalse(st_after['has_drift'])
        self.assertTrue(st_after['runs'][0]['items'][0]['superseded'])
        self.assertFalse(st_after['runs'][1]['items'][0]['drifted'])

        # Rollback run 2 restores v1 from backup
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertEqual(target.read_text(encoding='utf-8'), 'v1 reviewer\n')

        # Rollback run 1 removes file and empty agents folder
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertFalse(target.exists())
        self.assertFalse(target.parent.exists())

    def test_copy_directory_tree_update_and_rollback(self):
        src_dir = self.base / 'skill-src'
        (src_dir / 'nested').mkdir(parents=True)
        (src_dir / 'SKILL.md').write_text('skill v1\n', encoding='utf-8')
        (src_dir / 'nested/ref.md').write_text('ref v1\n', encoding='utf-8')
        target_dir = self.home / '.claude/skills/demo-skill'
        spec = self.write_spec(
            'schema_version = 2\n\n'
            '[[item]]\n'
            'id = "skill-copy"\n'
            'kind = "copy"\n'
            f'target = {json.dumps(str(target_dir))}\n'
            f'source = {json.dumps(str(src_dir))}\n'
            'create_folder = true\n'
        )
        self.assertEqual(self.apply(spec).returncode, 0)
        self.assertEqual((target_dir / 'nested/ref.md').read_text(encoding='utf-8'), 'ref v1\n')

        (src_dir / 'SKILL.md').write_text('skill v2\n', encoding='utf-8')
        (src_dir / 'nested/extra.md').write_text('added\n', encoding='utf-8')
        self.assertEqual(self.apply(spec, use_state=True).returncode, 0)
        self.assertEqual((target_dir / 'SKILL.md').read_text(encoding='utf-8'), 'skill v2\n')
        self.assertTrue((target_dir / 'nested/extra.md').is_file())

        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertEqual((target_dir / 'SKILL.md').read_text(encoding='utf-8'), 'skill v1\n')
        self.assertFalse((target_dir / 'nested/extra.md').exists())

    def test_copy_external_edit_detected_by_check_drift_and_blocks_overwrite_and_rollback(self):
        src = self.base / 'agent.md'
        src.write_text('original\n', encoding='utf-8')
        target = self.home / '.claude/agent.md'
        spec = self.write_spec(
            'schema_version = 2\n\n'
            '[[item]]\n'
            'id = "agent-copy"\n'
            'kind = "copy"\n'
            f'target = {json.dumps(str(target))}\n'
            f'source = {json.dumps(str(src))}\n'
        )
        self.assertEqual(self.apply(spec).returncode, 0)

        target.write_text('user edited this\n', encoding='utf-8')
        st = self.status(check_drift=True)
        self.assertTrue(st['has_drift'])
        item = st['runs'][-1]['items'][0]
        self.assertFalse(item['present_and_unmodified'])
        self.assertTrue(item['drifted'])
        self.assertTrue(item['target_modified'])
        self.assertIn('target_modified', item['drift_reasons'])

        # Plan refuses to replace hand-edited copy
        res, plan = self.plan(spec, use_state=True)
        self.assertEqual(res.returncode, 1)
        self.assertEqual(plan['steps'][0]['action'], 'refuse')

        # Rollback refuses and preserves user edit
        rb = self.run_install('rollback', '--state', self.state)
        self.assertEqual(rb.returncode, 1)
        self.assertEqual(target.read_text(encoding='utf-8'), 'user edited this\n')

    def test_copy_rejected_on_schema_v1_and_self_nested_target_rejected(self):
        src = self.base / 'folder'
        src.mkdir()
        (src / 'a.txt').write_text('hi\n', encoding='utf-8')
        v1 = self.write_spec(
            'schema_version = 1\n\n'
            '[[item]]\nid = "c"\nkind = "copy"\n'
            f'target = {json.dumps(str(self.home / ".claude/c"))}\n'
            f'source = {json.dumps(str(src))}\n',
            'v1.toml',
        )
        res = self.run_install('plan', v1)
        self.assertEqual(res.returncode, 1)
        self.assertIn('schema_version = 2', res.stderr)

        nested = self.write_spec(
            'schema_version = 2\n\n'
            '[[item]]\nid = "c"\nkind = "copy"\n'
            f'target = {json.dumps(str(src / "sub"))}\n'
            f'source = {json.dumps(str(src))}\n',
            'nested.toml',
        )
        res, plan = self.plan(nested)
        self.assertEqual(res.returncode, 1)
        self.assertEqual(plan['steps'][0]['action'], 'refuse')

    def test_hash_managed_block_for_toml_preserves_user_config_and_detects_drift(self):
        config_toml = self.home / '.codex/config.toml'
        original = (
            '# User Codex config\n'
            'model = "gpt-5"\n\n'
            '[mcp_servers.other]\n'
            "command = 'other-tool'\n"
        )
        config_toml.write_text(original, encoding='utf-8', newline='\n')
        block_src = self.base / 'mcp.toml'
        block_src.write_text(
            '[mcp_servers.uzime-brain]\n'
            "command = 'C:\\Python312\\python.exe'\n"
            "args = ['-B', 'C:\\brain\\core\\scripts\\mcp.py', '--vault', 'C:\\vault']\n",
            encoding='utf-8',
            newline='\n',
        )
        spec = self.write_spec(
            'schema_version = 2\n\n'
            '[[item]]\n'
            'id = "mcp-codex"\n'
            'kind = "block"\n'
            f'target = {json.dumps(str(config_toml))}\n'
            f'source = {json.dumps(str(block_src))}\n'
        )
        res, plan = self.plan(spec)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(plan['steps'][0]['action'], 'append_block')
        self.assertEqual(plan['steps'][0]['marker_style'], 'hash')

        self.assertEqual(self.apply(spec, plan['plan_hash']).returncode, 0)
        text = config_toml.read_text(encoding='utf-8')
        self.assertIn('# BEGIN uzime-brain:mcp-codex sha256=', text)
        self.assertIn('# END uzime-brain:mcp-codex', text)
        self.assertNotIn('<!-- BEGIN', text)

        parsed = tomllib.loads(text)
        self.assertEqual(parsed['model'], 'gpt-5')
        self.assertEqual(parsed['mcp_servers']['other']['command'], 'other-tool')
        self.assertEqual(parsed['mcp_servers']['uzime-brain']['command'], 'C:\\Python312\\python.exe')
        self.assertEqual(parsed['mcp_servers']['uzime-brain']['args'][1], 'C:\\brain\\core\\scripts\\mcp.py')

        # Re-apply is idempotent
        again = self.apply(spec)
        self.assertEqual(json.loads(again.stdout)['status'], 'nothing_to_do')

        # Clean drift status
        self.assertFalse(self.status(check_drift=True)['has_drift'])

        # Hand-edit inside managed hash block is caught
        saved = config_toml.read_text(encoding='utf-8')
        config_toml.write_text(saved.replace('gpt-5', 'gpt-5').replace('C:\\vault', 'C:\\hacked'), encoding='utf-8')
        drift = self.status(check_drift=True)
        self.assertTrue(drift['has_drift'])
        self.assertTrue(drift['runs'][-1]['items'][0]['target_modified'])
        self.assertEqual(self.plan(spec)[1]['steps'][0]['action'], 'refuse')
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 1)

        # Restore managed block, then update source -> replace_block
        config_toml.write_text(saved, encoding='utf-8')
        block_src.write_text(
            '[mcp_servers.uzime-brain]\n'
            "command = 'C:\\Python313\\python.exe'\n"
            "args = ['-B', 'C:\\brain\\core\\scripts\\mcp.py', '--vault', 'C:\\vault2']\n",
            encoding='utf-8',
            newline='\n',
        )
        self.assertEqual(self.plan(spec)[1]['steps'][0]['action'], 'replace_block')
        self.assertEqual(self.apply(spec).returncode, 0)
        parsed2 = tomllib.loads(config_toml.read_text(encoding='utf-8'))
        self.assertEqual(parsed2['mcp_servers']['uzime-brain']['command'], 'C:\\Python313\\python.exe')
        self.assertEqual(parsed2['model'], 'gpt-5')

        # Roll back twice restores exact original bytes
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertEqual(config_toml.read_text(encoding='utf-8'), original)

    def test_hash_block_preserves_crlf_and_refuses_malformed_marker(self):
        config_toml = self.home / '.codex/config.toml'
        config_toml.write_bytes(b'model = "gpt-5"\r\n')
        block_src = self.base / 'b.toml'
        block_src.write_text("[mcp_servers.test]\ncommand = 'py'\n", encoding='utf-8')
        spec = self.write_spec(
            'schema_version = 2\n\n[[item]]\nid = "mcp-test"\nkind = "block"\n'
            f'target = {json.dumps(str(config_toml))}\n'
            f'source = {json.dumps(str(block_src))}\n'
        )
        self.assertEqual(self.apply(spec).returncode, 0)
        raw = config_toml.read_bytes()
        self.assertNotIn(b'\n', raw.replace(b'\r\n', b''))
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertEqual(config_toml.read_bytes(), b'model = "gpt-5"\r\n')

        config_toml.write_text('# BEGIN uzime-brain:mcp-test sha256=bad\n', encoding='utf-8')
        self.assertEqual(self.plan(spec)[1]['steps'][0]['action'], 'refuse')

    def test_hash_block_prefix_ids_and_trailing_end_garbage(self):
        config_toml = self.home / '.codex/config.toml'
        src_long = self.base / 'long.toml'
        src_short = self.base / 'short.toml'
        src_long.write_text("[mcp_servers.a]\ncommand = 'a'\n", encoding='utf-8')
        src_short.write_text("[mcp_servers.b]\ncommand = 'b'\n", encoding='utf-8')
        spec = self.write_spec(
            'schema_version = 2\n\n'
            '[[item]]\nid = "mcp-codex"\nkind = "block"\n'
            f'target = {json.dumps(str(config_toml))}\nsource = {json.dumps(str(src_long))}\n\n'
            '[[item]]\nid = "mcp"\nkind = "block"\n'
            f'target = {json.dumps(str(config_toml))}\nsource = {json.dumps(str(src_short))}\n',
            'prefix-ids.toml',
        )
        res, plan = self.plan(spec)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual([s['action'] for s in plan['steps']], ['create_file', 'append_block'])
        self.assertEqual(self.apply(spec, plan['plan_hash']).returncode, 0)
        parsed = tomllib.loads(config_toml.read_text(encoding='utf-8'))
        self.assertEqual(sorted(parsed['mcp_servers']), ['a', 'b'])

        # Trailing garbage on # END line is treated as tampered/malformed
        tampered = config_toml.read_text(encoding='utf-8').replace('# END uzime-brain:mcp\n', '# END uzime-brain:mcp extra\n')
        config_toml.write_text(tampered, encoding='utf-8')
        self.assertEqual(self.plan(spec)[1]['steps'][1]['action'], 'refuse')
        self.assertTrue(self.status(check_drift=True)['has_drift'])

    def test_stray_marker_alongside_valid_block_is_refused(self):
        config_toml = self.home / '.codex/config.toml'
        src = self.base / 'mcp.toml'
        src.write_text("[mcp_servers.a]\ncommand = 'a'\n", encoding='utf-8')
        spec = self.write_spec(
            'schema_version = 2\n\n[[item]]\nid = "mcp"\nkind = "block"\n'
            f'target = {json.dumps(str(config_toml))}\nsource = {json.dumps(str(src))}\n',
            'stray-alongside.toml',
        )
        self.assertEqual(self.apply(spec).returncode, 0)
        valid_text = config_toml.read_text(encoding='utf-8')
        # Add stray # BEGIN marker for the same id outside the valid block
        config_toml.write_text(valid_text + '# BEGIN uzime-brain:mcp sha256=deadbeef\n', encoding='utf-8')
        src.write_text("[mcp_servers.a]\ncommand = 'b'\n", encoding='utf-8')
        res, plan = self.plan(spec)
        self.assertEqual(res.returncode, 1)
        self.assertEqual(plan['steps'][0]['action'], 'refuse')
        self.assertIn('malformed or duplicate', plan['steps'][0]['reason'])
        self.assertTrue(self.status(check_drift=True)['has_drift'])
        self.assertFalse(self.status(check_drift=False)['runs'][-1]['items'][0]['present_and_unmodified'])
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 1)

    def test_check_drift_detects_broken_link_and_modified_html_block(self):
        skill_src = self.base / 'my-skill'
        skill_src.mkdir()
        (skill_src / 'SKILL.md').write_text('hello\n', encoding='utf-8')
        skills_dir = self.home / '.claude/skills'
        skills_dir.mkdir()
        link_target = skills_dir / 'my-skill'

        md_src = self.base / 'rules.md'
        md_src.write_text('rule one\n', encoding='utf-8')
        md_target = self.home / '.claude/CLAUDE.md'

        spec = self.write_spec(
            'schema_version = 2\n\n'
            '[[item]]\nid = "sk"\nkind = "link"\n'
            f'target = {json.dumps(str(link_target))}\nsource = {json.dumps(str(skill_src))}\n\n'
            '[[item]]\nid = "rl"\nkind = "block"\n'
            f'target = {json.dumps(str(md_target))}\nsource = {json.dumps(str(md_src))}\n'
        )
        self.assertEqual(self.apply(spec).returncode, 0)
        self.assertFalse(self.status(check_drift=True)['has_drift'])

        # Break link by removing source dir and edit HTML managed block
        shutil.rmtree(skill_src)
        md_target.write_text(md_target.read_text(encoding='utf-8').replace('rule one', 'rule TWO'), encoding='utf-8')

        st = self.status(check_drift=True)
        self.assertTrue(st['has_drift'])
        by_target = {item['target']: item for item in st['runs'][-1]['items']}
        self.assertTrue(by_target[str(link_target)]['drifted'])
        self.assertIn('broken_link', by_target[str(link_target)]['drift_reasons'])
        self.assertTrue(by_target[str(md_target)]['drifted'])
        self.assertIn('target_modified', by_target[str(md_target)]['drift_reasons'])

    def test_json_string_list_allowed_in_v2_and_rolls_back(self):
        mcp_json = self.home / '.claude/mcp.json'
        mcp_json.write_text(json.dumps({'mcpServers': {'existing': {'command': 'x'}}}, indent=2) + '\n', encoding='utf-8')
        spec = self.write_spec(
            'schema_version = 2\n\n'
            '[[item]]\nid = "mcp-claude"\nkind = "json"\n'
            f'target = {json.dumps(str(mcp_json))}\n'
            '[item.set]\n'
            '"mcpServers.uzime-brain.command" = "C:\\\\Python312\\\\python.exe"\n'
            '"mcpServers.uzime-brain.args" = ["-B", "C:\\\\brain\\\\core\\\\scripts\\\\mcp.py"]\n'
        )
        self.assertEqual(self.apply(spec).returncode, 0)
        data = json.loads(mcp_json.read_text(encoding='utf-8'))
        self.assertIn('existing', data['mcpServers'])
        self.assertEqual(data['mcpServers']['uzime-brain']['args'], ['-B', 'C:\\brain\\core\\scripts\\mcp.py'])
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertEqual(json.loads(mcp_json.read_text(encoding='utf-8')), {'mcpServers': {'existing': {'command': 'x'}}})

        bad = self.write_spec(
            'schema_version = 2\n\n[[item]]\nid = "bad"\nkind = "json"\n'
            f'target = {json.dumps(str(mcp_json))}\n[item.set]\n"a" = [1, 2]\n',
            'bad-list.toml',
        )
        self.assertEqual(self.run_install('plan', bad).returncode, 1)

    def test_json_nested_dict_opencode_object_allowed_in_v2_and_rolls_back(self):
        opencode_dir = self.home / '.config/opencode'
        opencode_dir.mkdir(parents=True)
        opencode_json = opencode_dir / 'opencode.json'
        original = json.dumps({'mcp': {'keep': {'type': 'local', 'command': ['echo'], 'enabled': True}}}, indent=2) + '\n'
        opencode_json.write_text(original, encoding='utf-8')

        entry = {
            'type': 'local',
            'command': ['C:\\Python312\\python.exe', '-B', 'C:\\brain\\core\\scripts\\mcp.py', '--vault', 'C:\\vault'],
            'enabled': True,
        }
        spec_text = _common.format_install_spec(
            [{'id': 'mcp-opencode', 'kind': 'json', 'target': opencode_json, 'set': {'mcp.uzime-brain': entry}}],
            schema_version=2,
        )
        spec = self.write_spec(spec_text, 'opencode.toml')
        self.assertEqual(self.apply(spec).returncode, 0)
        parsed = json.loads(opencode_json.read_text(encoding='utf-8'))
        self.assertIn('keep', parsed['mcp'])
        self.assertEqual(parsed['mcp']['uzime-brain'], entry)
        self.assertFalse(self.status(check_drift=True)['has_drift'])

        # Rollback restores exact pre-install bytes while preserving sibling keys
        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertEqual(opencode_json.read_text(encoding='utf-8'), original)

    def test_unquoted_toml_dotted_keys_flatten_preserve_siblings_and_rollback(self):
        claude_json = self.home / '.claude.json'
        original_claude = (
            json.dumps(
                {
                    'mcpServers': {
                        'existing': {'command': 'node', 'args': ['server.js']},
                        'github': {'command': 'gh-mcp'},
                    }
                },
                indent=2,
            )
            + '\n'
        )
        claude_json.write_text(original_claude, encoding='utf-8')

        opencode_dir = self.home / '.config/opencode'
        opencode_dir.mkdir(parents=True, exist_ok=True)
        opencode_json = opencode_dir / 'opencode.json'
        original_oc = json.dumps({'mcp': {'keep': {'type': 'local', 'command': ['echo'], 'enabled': True}}}, indent=2) + '\n'
        opencode_json.write_text(original_oc, encoding='utf-8')

        spec = self.write_spec(
            'schema_version = 2\n\n'
            '[[item]]\n'
            'id = "mcp-claude"\n'
            'kind = "json"\n'
            f'target = {json.dumps(str(claude_json))}\n'
            '[item.set]\n'
            'mcpServers.uzime-brain.type = "stdio"\n'
            'mcpServers.uzime-brain.command = "C:\\\\Python312\\\\python.exe"\n'
            'mcpServers.uzime-brain.args = ["-B", "C:\\\\brain\\\\core\\\\scripts\\\\mcp.py"]\n\n'
            '[[item]]\n'
            'id = "mcp-opencode"\n'
            'kind = "json"\n'
            f'target = {json.dumps(str(opencode_json))}\n'
            '[item.set]\n'
            '"mcp.uzime-brain" = { type = "local", command = ["python", "-B", "mcp.py"], enabled = true }\n',
            'unquoted-dotted.toml',
        )
        res, plan = self.plan(spec)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(
            [c['path'] for c in plan['steps'][0]['changes']],
            ['mcpServers.uzime-brain.type', 'mcpServers.uzime-brain.command', 'mcpServers.uzime-brain.args'],
        )
        self.assertEqual([c['path'] for c in plan['steps'][1]['changes']], ['mcp.uzime-brain'])

        self.assertEqual(self.apply(spec, plan['plan_hash']).returncode, 0)
        after_claude = json.loads(claude_json.read_text(encoding='utf-8'))
        self.assertEqual(after_claude['mcpServers']['existing'], {'command': 'node', 'args': ['server.js']})
        self.assertEqual(after_claude['mcpServers']['github'], {'command': 'gh-mcp'})
        self.assertEqual(after_claude['mcpServers']['uzime-brain']['command'], 'C:\\Python312\\python.exe')

        after_oc = json.loads(opencode_json.read_text(encoding='utf-8'))
        self.assertIn('keep', after_oc['mcp'])
        self.assertEqual(after_oc['mcp']['uzime-brain']['type'], 'local')
        self.assertFalse(self.status(check_drift=True)['has_drift'])

        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertEqual(claude_json.read_text(encoding='utf-8'), original_claude)
        self.assertEqual(opencode_json.read_text(encoding='utf-8'), original_oc)

        empty_tbl = self.write_spec(
            'schema_version = 2\n\n[[item]]\nid = "empty-tbl"\nkind = "json"\n'
            f'target = {json.dumps(str(claude_json))}\n[item.set.mcpServers]\n',
            'empty-tbl.toml',
        )
        self.assertEqual(self.run_install('plan', empty_tbl).returncode, 1)

    def test_utf8_bom_spec_ledger_json_target_and_line1_hash_block(self):
        claude_json = self.home / '.claude.json'
        claude_json.write_bytes(b'\xef\xbb\xbf{"mcpServers": {"keep": {"command": "x"}}}\n')

        config_toml = self.home / '.codex/config.toml'
        block_v1 = "[mcp_servers.uzime-brain]\ncommand = 'py1'\n"
        block_v2 = "[mcp_servers.uzime-brain]\ncommand = 'py2'\n"
        rendered_v1 = install_mod.render_block('mcp-codex', block_v1, style='hash')
        # Line-1 hash managed block prefixed directly by UTF-8 BOM
        config_toml.write_bytes(b'\xef\xbb\xbf' + rendered_v1.encode('utf-8'))

        block_src = self.base / 'codex-bom.toml'
        block_src.write_bytes(b'\xef\xbb\xbf' + block_v2.encode('utf-8'))

        spec = self.base / 'bom-spec.toml'
        spec_text = (
            'schema_version = 2\n\n'
            '[[item]]\nid = "mcp-claude"\nkind = "json"\n'
            f'target = {json.dumps(str(claude_json))}\n'
            '[item.set]\n'
            'mcpServers.uzime-brain.command = "python"\n\n'
            '[[item]]\nid = "mcp-codex"\nkind = "block"\n'
            f'target = {json.dumps(str(config_toml))}\n'
            f'source = {json.dumps(str(block_src))}\n'
        )
        spec.write_bytes(b'\xef\xbb\xbf' + spec_text.encode('utf-8'))

        res, plan = self.plan(spec)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual([s['action'] for s in plan['steps']], ['set_json', 'replace_block'])
        self.assertEqual(self.apply(spec, plan['plan_hash']).returncode, 0)

        # Prefix ledger.json with UTF-8 BOM and verify status & rollback still work cleanly
        ledger_path = self.state / 'ledger.json'
        ledger_path.write_bytes(b'\xef\xbb\xbf' + ledger_path.read_bytes())
        st = self.status(check_drift=True)
        self.assertFalse(st['has_drift'])

        self.assertEqual(self.run_install('rollback', '--state', self.state).returncode, 0)
        self.assertEqual(json.loads(claude_json.read_text(encoding='utf-8-sig')), {'mcpServers': {'keep': {'command': 'x'}}})
        self.assertEqual(tomllib.loads(config_toml.read_text(encoding='utf-8-sig'))['mcp_servers']['uzime-brain']['command'], 'py1')

    def test_windows_83_short_paths_canonicalized_and_symlink_parent_distinguished(self):
        long_dir = self.base / 'long_directory_name_client'
        long_dir.mkdir()
        src = self.base / 'agent-src.md'
        src.write_text('v1\n', encoding='utf-8')
        rule_a = self.base / 'rule-a.md'
        rule_b = self.base / 'rule-b.md'
        rule_a.write_text('Rule A.\n', encoding='utf-8')
        rule_b.write_text('Rule B.\n', encoding='utf-8')

        alt_dir = None
        if os.name == 'nt':
            import ctypes
            buf = ctypes.create_unicode_buffer(512)
            rc = ctypes.windll.kernel32.GetShortPathNameW(str(long_dir), buf, 512)
            if rc and buf.value and os.path.normcase(buf.value) != os.path.normcase(str(long_dir)):
                alt_dir = Path(buf.value)

        if alt_dir is not None:
            short_copy_target = alt_dir / 'agents/reviewer.md'
            long_copy_target = long_dir / 'agents/reviewer.md'
            spec_short = self.write_spec(
                'schema_version = 2\n\n[[item]]\nid = "rev"\nkind = "copy"\ncreate_folder = true\n'
                f'target = {json.dumps(str(short_copy_target))}\nsource = {json.dumps(str(src))}\n',
                'short-copy.toml',
            )
            self.assertEqual(self.apply(spec_short).returncode, 0)
            src.write_text('v2\n', encoding='utf-8')
            spec_long = self.write_spec(
                'schema_version = 2\n\n[[item]]\nid = "rev"\nkind = "copy"\ncreate_folder = true\n'
                f'target = {json.dumps(str(long_copy_target))}\nsource = {json.dumps(str(src))}\n',
                'long-copy.toml',
            )
            res_upd, plan_upd = self.plan(spec_long, use_state=True)
            self.assertEqual(res_upd.returncode, 0, res_upd.stderr)
            self.assertEqual(plan_upd['steps'][0]['action'], 'replace_copy')
            self.assertEqual(self.apply(spec_long, plan_upd['plan_hash'], use_state=True).returncode, 0)
            self.assertFalse(self.status(check_drift=True)['has_drift'])

            # Two block items targeting 8.3 and long spellings of the same file plan sequentially without symlink error
            spec_both = self.write_spec(
                'schema_version = 2\n\n'
                '[[item]]\nid = "ra"\nkind = "block"\n'
                f'target = {json.dumps(str(alt_dir / "CLAUDE.md"))}\nsource = {json.dumps(str(rule_a))}\n\n'
                '[[item]]\nid = "rb"\nkind = "block"\n'
                f'target = {json.dumps(str(long_dir / "CLAUDE.md"))}\nsource = {json.dumps(str(rule_b))}\n',
                'short-long-blocks.toml',
            )
            res_b, plan_b = self.plan(spec_both)
            self.assertEqual(res_b.returncode, 0, res_b.stderr)
            self.assertEqual([s['action'] for s in plan_b['steps']], ['create_file', 'append_block'])

        # An actual symlink/junction parent MUST still emit "via a symlinked parent directory"
        link_parent = self.base / 'linked-client'
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(long_dir), str(link_parent))
            self.addCleanup(lambda: os.rmdir(link_parent) if link_parent.is_junction() else None)
        else:
            try:
                link_parent.symlink_to(long_dir, target_is_directory=True)
            except (OSError, NotImplementedError):
                return
        spec_sym = self.write_spec(
            'schema_version = 2\n\n'
            '[[item]]\nid = "ra"\nkind = "block"\n'
            f'target = {json.dumps(str(long_dir / "AGENTS.md"))}\nsource = {json.dumps(str(rule_a))}\n\n'
            '[[item]]\nid = "rb"\nkind = "block"\n'
            f'target = {json.dumps(str(link_parent / "AGENTS.md"))}\nsource = {json.dumps(str(rule_b))}\n',
            'sym-parent.toml',
        )
        res_sym, plan_sym = self.plan(spec_sym)
        self.assertEqual(res_sym.returncode, 1)
        self.assertEqual(plan_sym['steps'][1]['action'], 'refuse')
        self.assertIn('via a symlinked parent directory', plan_sym['steps'][1]['reason'])

    def test_ledger_owned_link_relinks_across_wheel_venv_upgrades_and_refuses_foreign_link(self):
        venv1_skill = self.base / 'venv1/Lib/site-packages/core/skills/setup'
        venv2_skill = self.base / 'venv2/Lib/site-packages/core/skills/setup'
        venv3_skill = self.base / 'venv3/Lib/site-packages/core/skills/setup'
        for idx, folder in enumerate((venv1_skill, venv2_skill, venv3_skill), start=1):
            folder.mkdir(parents=True)
            (folder / 'SKILL.md').write_text(f'wheel v{idx}\n', encoding='utf-8')

        target = self.home / '.claude/skills/setup'
        self.addCleanup(lambda: install_mod.remove_link(target) if install_mod.is_link(target) else None)

        def make_spec(src, name):
            return self.write_spec(
                'schema_version = 2\n\n[[item]]\nid = "setup-claude"\nkind = "link"\ncreate_folder = true\n'
                f'target = {json.dumps(str(target))}\nsource = {json.dumps(str(src))}\n',
                name,
            )

        spec1 = make_spec(venv1_skill, 'venv1.toml')
        self.assertEqual(self.apply(spec1).returncode, 0)
        self.assertEqual((target / 'SKILL.md').read_text(encoding='utf-8'), 'wheel v1\n')

        # Without --state, non-git wheel source cannot prove ownership -> refused
        spec2 = make_spec(venv2_skill, 'venv2.toml')
        res_no_state, plan_no_state = self.plan(spec2, use_state=False)
        self.assertEqual(res_no_state.returncode, 1)
        self.assertEqual(plan_no_state['steps'][0]['action'], 'refuse')

        # With --state, ledger proves Brain installed target -> replace_link succeeds
        res_v2, plan_v2 = self.plan(spec2, use_state=True)
        self.assertEqual(res_v2.returncode, 0, res_v2.stderr)
        self.assertEqual(plan_v2['steps'][0]['action'], 'replace_link')
        self.assertEqual(self.apply(spec2, plan_v2['plan_hash'], use_state=True).returncode, 0)
        self.assertEqual((target / 'SKILL.md').read_text(encoding='utf-8'), 'wheel v2\n')
        self.assertFalse(self.status(check_drift=True)['has_drift'])

        # Simulate old venv2 deleted before venv3 upgrade (dangling link owned by ledger)
        shutil.rmtree(self.base / 'venv2')
        spec3 = make_spec(venv3_skill, 'venv3.toml')
        res_v3, plan_v3 = self.plan(spec3, use_state=True)
        self.assertEqual(res_v3.returncode, 0, res_v3.stderr)
        self.assertEqual(plan_v3['steps'][0]['action'], 'replace_link')
        self.assertEqual(self.apply(spec3, plan_v3['plan_hash'], use_state=True).returncode, 0)
        self.assertEqual((target / 'SKILL.md').read_text(encoding='utf-8'), 'wheel v3\n')

        # If user replaces the link with their own custom folder link, ledger ownership fails and refuses
        custom_skill = self.base / 'my-custom-setup'
        custom_skill.mkdir()
        install_mod.remove_link(target)
        install_mod.make_link(target, custom_skill, True)
        res_foreign, plan_foreign = self.plan(spec1, use_state=True)
        self.assertEqual(res_foreign.returncode, 1)
        self.assertEqual(plan_foreign['steps'][0]['action'], 'refuse')

    def test_state_subdir_junction_or_symlink_refuses_write_outside_state(self):
        target = self.home / '.claude/CLAUDE.md'
        target.write_text('# Existing\n', encoding='utf-8')
        rule_src = self.base / 'rule.md'
        rule_src.write_text('Stay concise.\n', encoding='utf-8')
        spec = self.write_spec(
            'schema_version = 2\n\n[[item]]\nid = "blk"\nkind = "block"\n'
            f'target = {json.dumps(str(target))}\nsource = {json.dumps(str(rule_src))}\n',
            'junc-state.toml',
        )
        plan_hash = self.plan(spec)[1]['plan_hash']

        outside = self.base / 'outside-victim'
        outside.mkdir()
        self.state.mkdir(parents=True)
        backups_link = self.state / 'backups'
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(outside), str(backups_link))
            self.addCleanup(lambda: os.rmdir(backups_link) if backups_link.is_junction() else None)
        else:
            try:
                backups_link.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest('symlinks unavailable')

        res = subprocess.run(
            [sys.executable, '-B', str(INSTALL), 'apply', str(spec), '--state', str(self.state), '--plan-hash', plan_hash],
            cwd=self.base,
            capture_output=True,
            text=True,
            encoding='utf-8',
        )
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertEqual(json.loads(res.stderr)['status'], 'refused')
        self.assertEqual(list(outside.iterdir()), [], 'must never write .bak outside state/')
        self.assertEqual(target.read_text(encoding='utf-8'), '# Existing\n')

    def test_status_check_drift_and_fail_on_drift_exit_code_contract(self):
        env = {
            **os.environ,
            'HOME': str(self.home),
            'USERPROFILE': str(self.home),
            'UZIME_BRAIN_MACHINES': str(self.base / 'machines.toml'),
        }
        src = self.base / 'agent.md'
        src.write_text('v1 reviewer\n', encoding='utf-8', newline='\n')
        target = self.home / '.claude/agents/brain-reviewer.md'
        spec = self.write_spec(
            'schema_version = 2\n\n'
            '[[item]]\n'
            'id = "agent-copy"\n'
            'kind = "copy"\n'
            f'target = {json.dumps(str(target))}\n'
            f'source = {json.dumps(str(src))}\n'
            'create_folder = true\n'
        )
        with patch.dict(os.environ, env, clear=False):
            self.assertEqual(self.apply(spec).returncode, 0)

            # Clean state: both --check-drift and --fail-on-drift exit 0 with has_drift=False
            clean_cd = self.run_install('status', '--state', self.state, '--check-drift')
            self.assertEqual(clean_cd.returncode, 0, clean_cd.stderr)
            self.assertIs(json.loads(clean_cd.stdout)['has_drift'], False)

            clean_both = self.run_install('status', '--state', self.state, '--check-drift', '--fail-on-drift')
            self.assertEqual(clean_both.returncode, 0, clean_both.stderr)
            self.assertIs(json.loads(clean_both.stdout)['has_drift'], False)

            clean_implied = self.run_install('status', '--state', self.state, '--fail-on-drift')
            self.assertEqual(clean_implied.returncode, 0, clean_implied.stderr)
            self.assertIs(json.loads(clean_implied.stdout)['has_drift'], False)

            # Drifted state: --check-drift alone still exits 0; --fail-on-drift (with or without --check-drift) exits 1
            target.write_text('drifted content\n', encoding='utf-8', newline='\n')

            drift_cd = self.run_install('status', '--state', self.state, '--check-drift')
            self.assertEqual(drift_cd.returncode, 0, drift_cd.stderr)
            self.assertIs(json.loads(drift_cd.stdout)['has_drift'], True)

            drift_both = self.run_install('status', '--state', self.state, '--check-drift', '--fail-on-drift')
            self.assertEqual(drift_both.returncode, 1, drift_both.stderr)
            self.assertIs(json.loads(drift_both.stdout)['has_drift'], True)

        drift_cli = subprocess.run(
            [sys.executable, '-B', str(INSTALL), 'status', '--state', str(self.state), '--fail-on-drift'],
            cwd=self.base,
            env=env,
            capture_output=True,
            text=True,
            encoding='utf-8',
        )
        self.assertEqual(drift_cli.returncode, 1, drift_cli.stderr)
        cli_payload = json.loads(drift_cli.stdout)
        self.assertIs(cli_payload['has_drift'], True)
        self.assertTrue(cli_payload['runs'][-1]['items'][0]['target_modified'])

        help_res = self.run_install('status', '--help')
        self.assertEqual(help_res.returncode, 0)
        self.assertIn('--fail-on-drift', help_res.stdout)

        guide = (ROOT / 'core/install.md').read_text(encoding='utf-8')
        self.assertIn('--fail-on-drift', guide)


class WindowsTimeZoneTests(unittest.TestCase):
    def test_cldr_mapping_covers_common_zones_and_valid_iana_names(self):
        self.assertEqual(_tz_win.WINDOWS_TO_IANA['Turkey Standard Time'], 'Europe/Istanbul')
        self.assertEqual(_tz_win.WINDOWS_TO_IANA['UTC'], 'UTC')
        self.assertEqual(_tz_win.WINDOWS_TO_IANA['Coordinated Universal Time'], 'UTC')
        self.assertEqual(_tz_win.WINDOWS_TO_IANA['Pacific Standard Time'], 'America/Los_Angeles')
        for win_name, iana in _tz_win.WINDOWS_TO_IANA.items():
            self.assertRegex(iana, setup_mod.TIME_ZONE, f'{win_name} -> {iana}')

    def test_detect_windows_time_zone_reads_registry_and_handles_errors(self):
        class FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        fake_winreg = types.SimpleNamespace(
            HKEY_LOCAL_MACHINE=1,
            OpenKey=lambda root, subkey: FakeKey(),
            QueryValueEx=lambda key, name: ('Turkey Standard Time', 1),
        )
        with patch.dict(sys.modules, {'winreg': fake_winreg}):
            self.assertEqual(_tz_win.detect_windows_time_zone(), 'Europe/Istanbul')

        fake_unknown = types.SimpleNamespace(
            HKEY_LOCAL_MACHINE=1,
            OpenKey=lambda root, subkey: FakeKey(),
            QueryValueEx=lambda key, name: ('Mars Standard Time', 1),
        )
        with patch.dict(sys.modules, {'winreg': fake_unknown}):
            self.assertIsNone(_tz_win.detect_windows_time_zone())

        result = setup_mod.detect_time_zone({}, '/nonexistent/localtime', '/nonexistent/timezone', fallback=lambda: 'Europe/Istanbul')
        self.assertEqual(result, {'value': 'Europe/Istanbul', 'source': 'Windows registry (TimeZoneKeyName)'})


if __name__ == '__main__':
    unittest.main()
