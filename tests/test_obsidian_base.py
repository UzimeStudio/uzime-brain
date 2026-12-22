import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


class ObsidianBaseTests(unittest.TestCase):
    def test_projects_base_is_valid_official_bases_yaml_with_three_views(self):
        base_path = ROOT / 'core/templates/vault/Projects.base'
        self.assertTrue(base_path.is_file(), 'Projects.base must exist')
        raw = base_path.read_text(encoding='utf-8')
        data = yaml.safe_load(raw)
        self.assertIsInstance(data, dict)
        self.assertIn('filters', data)
        self.assertIn('views', data)
        views = data['views']
        self.assertIsInstance(views, list)
        self.assertEqual(
            [v['name'] for v in views],
            ['Projects', 'Compiled Notes', 'Written, Wisdom & Savepoints', 'Review Due'],
        )
        for view in views:
            self.assertEqual(view.get('type'), 'table')
            self.assertIn('filters', view)
            self.assertIsInstance(view.get('order'), list)
            self.assertTrue(view['order'])

        by_name = {v['name']: v for v in views}
        self.assertIn('type == "project"', str(by_name['Projects']['filters']))
        compiled_filters = by_name['Compiled Notes']['filters']['and']
        self.assertIn('type == "compiled"', compiled_filters)
        self.assertIn('validity != "rejected"', compiled_filters)
        wws_and = by_name['Written, Wisdom & Savepoints']['filters']['and']
        self.assertIn('validity != "rejected"', wws_and)
        other_filters = next(item['or'] for item in wws_and if isinstance(item, dict) and 'or' in item)
        self.assertIn('type == "written"', other_filters)
        self.assertIn('type == "wisdom"', other_filters)
        self.assertIn('type == "savepoint"', other_filters)
        review_due = by_name['Review Due']
        self.assertEqual(review_due['filters']['and'], ['validity != "rejected"', 'review_at', 'date(review_at) <= today()'])
        self.assertEqual(review_due.get('sort'), [{'property': 'review_at', 'direction': 'ASC'}])
        self.assertIn('!file.inFolder("example")', data['filters']['and'])
        self.assertTrue(any('!file.inFolder(this.file.folder + "/example")' in expr for expr in data['filters']['and']))
        self.assertTrue(any('!file.inFolder(this.file.folder + "/templates")' in expr for expr in data['filters']['and']))
        self.assertTrue(any('file.inFolder(this.file.folder)' in expr for expr in data['filters']['and']))
        self.assertIn('formulas', data)
        self.assertIn('repo_display', data['formulas'])
        self.assertIn('sources', data['formulas']['repo_display'])
        self.assertIn('verified_on_display', data['formulas'])
        self.assertIn('sources', data['formulas']['verified_on_display'])
        self.assertIn('source_commit_display', data['formulas'])
        self.assertIn('sources', data['formulas']['source_commit_display'])
        # Zero community plugins (no Dataview queries)
        self.assertNotIn('dataview', raw.lower())


class PluginManifestTests(unittest.TestCase):
    def test_plugin_json_is_valid_and_avoids_broken_plugin_root_mcp(self):
        path = ROOT / '.claude-plugin/plugin.json'
        self.assertTrue(path.is_file())
        raw = path.read_text(encoding='utf-8')
        self.assertNotIn('${CLAUDE_PLUGIN_ROOT}', raw)
        data = json.loads(raw)
        self.assertEqual(data['name'], 'uzime-brain')
        self.assertEqual(data['version'], '0.2.0')
        self.assertEqual(data['skills'], './core/skills')
        self.assertEqual(data['agents'], './core/agents')
        self.assertNotIn('mcpServers', data)
        self.assertIn('bootstrap --with-mcp', data['description'])
        self.assertTrue((ROOT / data['skills']).is_dir())
        self.assertTrue((ROOT / data['agents']).is_dir())

    def test_marketplace_json_is_valid_and_matches_plugin_manifest(self):
        path = ROOT / '.claude-plugin/marketplace.json'
        self.assertTrue(path.is_file())
        raw = path.read_text(encoding='utf-8')
        self.assertNotIn('${CLAUDE_PLUGIN_ROOT}', raw)
        data = json.loads(raw)
        self.assertEqual(data['name'], 'uzime-brain')
        self.assertIsInstance(data.get('plugins'), list)
        self.assertEqual(len(data['plugins']), 1)
        entry = data['plugins'][0]
        self.assertEqual(entry['name'], 'uzime-brain')
        self.assertEqual(entry['version'], '0.2.0')
        self.assertEqual(entry['skills'], './core/skills')
        self.assertEqual(entry['agents'], './core/agents')
        self.assertNotIn('mcpServers', entry)


class InstallOnboardingDocTests(unittest.TestCase):
    def test_root_install_md_covers_single_prompt_flow_and_rollback(self):
        path = ROOT / 'install.md'
        self.assertTrue(path.is_file())
        text = path.read_text(encoding='utf-8')
        for needle in (
            'setup.py detect',
            'setup.py bootstrap',
            '--apply',
            '--plan-hash',
            'install.py status',
            'install.py rollback',
            '--check-drift',
            'WindowsApps',
            'Projects.base',
            '--live-staleness',
            'Claude Code',
            'Codex',
            'Cursor',
            'OpenCode',
            'Pi',
            'pip install -r requirements.txt -e .',
            'cli.py brief',
        ):
            self.assertIn(needle, text, needle)
        self.assertLessEqual(len(text.splitlines()), 140)

    def test_examples_vault_v2_config_and_wisdom_note_validate(self):
        with tempfile.TemporaryDirectory() as tmp:
            isolated = Path(tmp).resolve()
            env = {k: v for k, v in os.environ.items() if not k.startswith('UZIME_BRAIN_')}
            env.update(
                HOME=str(isolated),
                USERPROFILE=str(isolated),
                APPDATA=str(isolated / 'AppData'),
                XDG_CONFIG_HOME=str(isolated / '.config'),
            )
            cfg_proc = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(ROOT / 'core/scripts/config.py'),
                    str(ROOT / 'examples/vault'),
                    '--machines',
                    str(ROOT / 'examples/machines.toml'),
                ],
                cwd=isolated,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(cfg_proc.returncode, 0, cfg_proc.stderr + cfg_proc.stdout)
            cfg_payload = json.loads(cfg_proc.stdout)
            self.assertEqual(cfg_payload['repositories'], 1)
            self.assertEqual(cfg_payload['unmapped_repositories'], ['ledger'])

            cli_proc = subprocess.run(
                [
                    sys.executable,
                    '-B',
                    str(ROOT / 'core/scripts/cli.py'),
                    '--machines',
                    str(ROOT / 'examples/machines.toml'),
                    'status',
                ],
                cwd=isolated,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(cli_proc.returncode, 0, cli_proc.stderr + cli_proc.stdout)
            cli_payload = json.loads(cli_proc.stdout)
            self.assertTrue(cli_payload['configured'])
            self.assertEqual(cli_payload['mapped_repos'], ['demo'])

        wisdom_note = ROOT / 'examples/vault/wisdom/decisions/Demo - Blank Name Rule.md'
        self.assertTrue(wisdom_note.is_file())
        fm = yaml.safe_load(wisdom_note.read_text(encoding='utf-8').split('---', 2)[1])
        self.assertEqual(fm['type'], 'wisdom')
        self.assertEqual(fm['validity'], 'current')
        self.assertEqual(str(fm['review_at']), '2027-06-01')


if __name__ == '__main__':
    unittest.main()
