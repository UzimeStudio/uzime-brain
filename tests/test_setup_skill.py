import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / 'core/skills/setup'
SKILL = (FOLDER / 'SKILL.md').read_text(encoding='utf-8')
SCRIPTS = ROOT / 'core/scripts'


class SetupSkillContractTests(unittest.TestCase):
    def test_metadata_and_explicit_only_policy(self):
        fields = yaml.safe_load(SKILL.split('---', 2)[1])
        self.assertEqual(fields['name'], FOLDER.name)
        self.assertTrue(fields['description'])
        policy = yaml.safe_load((FOLDER / 'agents/openai.yaml').read_text(encoding='utf-8'))
        self.assertIs(policy['policy']['allow_implicit_invocation'], False)

    def test_entry_routes_explicit_requests_only(self):
        entry = (ROOT / 'AGENTS.md').read_text(encoding='utf-8')
        self.assertIn('core/skills/setup/SKILL.md', entry)
        self.assertIn('explicitly asked', entry)

    def test_every_script_subcommand_and_flag_it_names_exists(self):
        names = set(re.findall(r'core/scripts/(\w+)\.py', SKILL))
        self.assertTrue(names >= {'setup', 'install', 'rules', 'pick', 'config'})
        for name in names:
            self.assertTrue((SCRIPTS / f'{name}.py').is_file(), name)
        pairs = set(re.findall(r'(setup|install|rules|pick)\.py ([a-z]+)\b', SKILL))
        self.assertTrue(pairs)
        for script, command in pairs:
            self.assertIn(f'add_parser("{command}"', (SCRIPTS / f'{script}.py').read_text(encoding='utf-8'), f'{script} {command}')
        source = ''.join((SCRIPTS / f'{name}.py').read_text(encoding='utf-8') for name in names)
        for flag in set(re.findall(r'--[a-z][a-z-]+', SKILL)):
            self.assertIn(f'"{flag}"', source, flag)

    def test_boundaries_are_stated(self):
        for phrase in ('Nothing is written before the developer approves the concrete draft', 'Never overwrite or replace',
                       'only through [install.py]', 'plan-hash', 'invoked on request only', 'not permission to run model calls'):
            self.assertIn(phrase, SKILL)

    def test_setup_ends_by_offering_add_project_or_project_start(self):
        finish = SKILL[SKILL.index('## 6. Finish'):SKILL.index('## Manual acceptance cases')]
        for phrase in ('one closing question', '[Add Project](../add-project/SKILL.md)', '[Project Start](../project-start/SKILL.md)',
                       'do not run it from the Brain checkout', '`/project-start`', '`$project-start`', 'without asking again'):
            self.assertIn(phrase, finish)
        for target in re.findall(r'\]\((\.\./[^)]+)\)', finish):
            self.assertTrue((FOLDER / target).resolve().is_file(), target)

    def test_documented_agent_locations_match_the_setup_tool_docs(self):
        tools = (ROOT / 'core/setup.md').read_text(encoding='utf-8')
        for path in ('~/.claude/skills', '~/.agents/skills'):
            self.assertIn(path, SKILL)
            self.assertIn(path, tools)

    def test_readme_names_the_skill_and_the_tool(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        self.assertIn('core/skills/setup/SKILL.md', readme)
        self.assertIn('core/scripts/setup.py', readme)


class PrefilledFormTests(unittest.TestCase):
    """Setup shows one prefilled form from read-only detection instead of asking every question."""

    def test_skill_detects_first_and_asks_once(self):
        for phrase in ('setup.py detect', 'Show one prefilled form, ask once',
                       'It opens no agent memory, settings, instruction file or transcript',
                       'the draft in step 3 is what gets approved', 'do not read one to prefill', 'Label every prefilled value'):
            self.assertIn(phrase, SKILL)
        self.assertLess(SKILL.index('## 1. Detect'), SKILL.index('## 2. Show one prefilled form'))

    def test_tool_doc_describes_detect_and_its_limits(self):
        tools = (ROOT / 'core/setup.md').read_text(encoding='utf-8')
        self.assertIn('## detect', tools)
        for phrase in ('Read-only', 'does not open any agent memory', 'not an approval to write'):
            self.assertIn(phrase, tools)


class SkillLinksDefaultTests(unittest.TestCase):
    """Skill links are pre-selected, but still a proposal that needs a previewed, approved plan."""

    def test_skill_links_are_pre_selected_and_everything_else_optional_still_skips(self):
        self.assertIn('Optional items default to skip, except skill links, which are pre-selected.', SKILL)
        item = next(line for line in SKILL.splitlines() if line.startswith('6. **Skill links**'))
        self.assertIn('pre-selected', item)
        self.assertNotIn('(optional)', item)
        for line in SKILL.splitlines():
            if line.startswith(('4. **Code rules**', '5. **Claude Code attribution**', '7. **Projects to add now**')):
                self.assertIn('(optional', line)

    def test_pre_selection_never_replaces_preview_and_approval(self):
        item = next(line for line in SKILL.splitlines() if line.startswith('6. **Skill links**'))
        for phrase in ('nothing is linked until step 4 previews the plan and the developer approves it', 'a developer who deselects the item gets no links',
                       'stop working if it is moved or deleted', 'install.py rollback'):
            self.assertIn(phrase, item)
        self.assertIn('Nothing is written before the developer approves the concrete draft', SKILL)

    def test_tool_doc_says_the_step_is_pre_selected_and_still_approved(self):
        tools = (ROOT / 'core/setup.md').read_text(encoding='utf-8')
        self.assertIn('Setup pre-selects this step', tools)
        self.assertIn('previewed and approved like every other write', tools)


class CodexInstructionPathTests(unittest.TestCase):
    """The verified Codex global-instruction discovery rules must stay in the Setup docs."""

    def test_skill_and_doc_state_override_and_codex_home(self):
        for rel in ('core/skills/setup/SKILL.md', 'core/setup.md'):
            text = (ROOT / rel).read_text(encoding='utf-8')
            for needle in ('~/.codex', 'CODEX_HOME', 'AGENTS.override.md'):
                self.assertIn(needle, text, f'{rel} lacks {needle}')


if __name__ == '__main__':
    unittest.main()
