import json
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
            ['Projects', 'Compiled Notes', 'Written, Wisdom & Savepoints'],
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
        other_filters = by_name['Written, Wisdom & Savepoints']['filters']['or']
        self.assertIn('type == "written"', other_filters)
        self.assertIn('type == "wisdom"', other_filters)
        self.assertIn('type == "savepoint"', other_filters)
        self.assertIn('!file.inFolder("example")', data['filters']['and'])
        self.assertTrue(any('file.inFolder(this.file.folder)' in expr for expr in data['filters']['and']))
        self.assertIn('formulas', data)
        self.assertIn('repo_display', data['formulas'])
        self.assertIn('sources', data['formulas']['repo_display'])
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
        ):
            self.assertIn(needle, text, needle)
        self.assertLessEqual(len(text.splitlines()), 140)


if __name__ == '__main__':
    unittest.main()
