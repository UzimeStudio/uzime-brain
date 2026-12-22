import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return (ROOT / path).read_bytes().decode('utf-8').replace('\r\n', '\n')


class FirstRunWelcomeTests(unittest.TestCase):
    def setUp(self):
        self.entry = read('AGENTS.md')
        self.welcome = re.search(r'\*\*First run\.\*\*.*', self.entry).group(0)

    def test_claude_code_gets_the_entry_file_through_an_import(self):
        """Claude Code reads CLAUDE.md in every version; AGENTS.md alone is not loaded by older ones."""
        self.assertEqual(read('CLAUDE.md').strip(), '@AGENTS.md')
        self.assertTrue((ROOT / 'AGENTS.md').is_file())

    def test_welcome_is_conditional_on_the_file_setup_creates(self):
        self.assertIn('If `vault/vault.toml` does not exist', self.welcome)
        self.assertIn('Once `vault/vault.toml` exists, do not greet this way', self.welcome)
        self.assertIn('~/.config/uzime-brain/machines.toml', self.welcome)
        self.assertIn('$UZIME_BRAIN_MACHINES', self.welcome)
        self.assertIn('$UZIME_BRAIN_VAULT', self.welcome)
        self.assertIn("'vault.toml'", read('core/scripts/setup.py').replace('"', "'"))

    def test_entry_routes_translate_and_independent_v2_vaults(self):
        self.assertIn('core/skills/translate/SKILL.md', self.entry)
        self.assertIn('~/.config/uzime-brain/machines.toml', self.entry.splitlines()[0])

    def test_welcome_offers_setup_in_one_question_and_never_starts_it_unasked(self):
        for phrase in ('Check only that, with no other tool call', 'Start Setup now?', 'A yes is the explicit request Setup needs',
                       'nothing is written anywhere until they approve a draft', 'If they say no, do not ask again in this session',
                       'answer that first'):
            self.assertIn(phrase, self.welcome)
        self.assertLess(self.welcome.index('Start Setup now?'), self.welcome.index('read core/skills/setup/SKILL.md'))

    def test_setup_stays_an_explicit_only_skill(self):
        self.assertIn('explicitly asked', self.entry)
        self.assertIn('allow_implicit_invocation: false', read('core/skills/setup/agents/openai.yaml'))

    def test_setup_tells_obsidian_users_which_folder_without_touching_obsidian(self):
        skill = read('core/skills/setup/SKILL.md')
        self.assertIn('open `<Brain>/vault` as the vault, not the checkout', skill)
        self.assertIn('Do not create or change any Obsidian setting', skill)

    def test_readme_describes_the_greeting_without_overclaiming(self):
        readme = read('README.md')
        step = readme[readme.index('**2. Tell Brain'):readme.index('**3. Import')]
        self.assertIn('ask the agent to greet you and offer Setup', step)
        self.assertIn('CLAUDE.md', step)
        self.assertIn('~/.config/uzime-brain/machines.toml', step)


class WorkingFolderTests(unittest.TestCase):
    def test_readme_tells_the_user_to_open_the_checkout_not_its_parent(self):
        readme = read('README.md')
        step = readme[readme.index('**2. Tell Brain'):readme.index('**3. Import')]
        for phrase in ('Open the `uzime-brain` folder itself', 'Do not open the folder above it',
                       'only from its working folder and the folders above it'):
            self.assertIn(phrase, step)

    def test_trial_form_and_guide_record_the_working_folder(self):
        self.assertIn('Folder the agent was opened in', read('measurement/pilot/observation-form.md'))
        self.assertIn('Record the folder the agent was opened in', read('measurement/pilot/README.md'))


if __name__ == '__main__':
    unittest.main()
