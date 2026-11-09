import json
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / 'core/skills/project-start'
FILES = sorted(path for path in FOLDER.rglob('*') if path.is_file())


def read(path):
    return path.read_bytes().decode('utf-8').replace('\r\n', '\n')


class ProjectStartSkillTests(unittest.TestCase):
    def test_metadata_and_implicit_policy(self):
        fields = yaml.safe_load(read(FOLDER / 'SKILL.md').split('---', 2)[1])
        self.assertEqual(fields['name'], FOLDER.name)
        self.assertGreater(len(fields['description']), 40)
        self.assertIn('Do not use', fields['description'])
        policy = yaml.safe_load(read(FOLDER / 'agents/openai.yaml'))
        self.assertIs(policy['policy']['allow_implicit_invocation'], True)

    def test_package_is_portable_english(self):
        """The package must work outside the author's vault: no local paths, wikilinks or Turkish text."""
        for path in FILES:
            text = read(path)
            name = path.relative_to(ROOT).as_posix()
            self.assertNotIn('/home/', text, name)
            self.assertNotIn('[[', text, name)
            self.assertNotRegex(text, r'[çğıİöşüÇĞÖŞÜ]', name)
            self.assertNotRegex(text, r'(?i)\bkasa\b|obsidian', name)

    def test_every_helper_is_linked_and_links_resolve(self):
        skill = read(FOLDER / 'SKILL.md')
        for helper in sorted((FOLDER / 'references').glob('*.md')):
            self.assertIn(f'references/{helper.name}', skill, helper.name)
        for path in (p for p in FILES if p.suffix == '.md'):
            for target in re.findall(r'\]\(([^)#]+\.md)(?:#[^)]*)?\)', read(path)):
                self.assertTrue((path.parent / target).resolve().is_file(), f'{path.name}: {target}')

    def test_anchor_into_task_authority_exists(self):
        self.assertIn('../../project-notes.md#task-authority', read(FOLDER / 'SKILL.md'))
        self.assertIn('## Task authority', read(ROOT / 'core/project-notes.md'))

    def test_core_rules_survive_the_translation(self):
        text = read(FOLDER / 'SKILL.md')
        for needle in ('draft acceptance criteria', 'Assumption: ... / Question to confirm: ...',
                       'Plan approval is not permission to code', 'Frontend / Backend / Database',
                       'goal from a verified guarantee', 'not rewrite the whole plan'):
            self.assertIn(needle, text)

    def test_scenarios_are_declared_unrun_and_cover_both_trigger_outcomes(self):
        data = json.loads(read(FOLDER / 'evals/evals.json'))
        self.assertEqual(data['skill_name'], FOLDER.name)
        self.assertEqual(data['status'], 'pending')
        ids = [item['id'] for item in data['evals']]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual({item['should_trigger'] for item in data['evals']}, {True, False})
        for item in data['evals']:
            self.assertTrue(item['prompt'] and item['expected_output'] and item['assertions'], item['id'])

    def test_entry_file_routes_to_the_skill_without_overreach(self):
        entry = read(ROOT / 'AGENTS.md')
        self.assertIn('core/skills/project-start/SKILL.md', entry)
        self.assertIn('not permission to write code', entry)


if __name__ == '__main__':
    unittest.main()
