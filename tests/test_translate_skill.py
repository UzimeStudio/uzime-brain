import re
import tomllib
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / 'core/skills/translate'
SKILL = (FOLDER / 'SKILL.md').read_text(encoding='utf-8')


def section(heading):
    start = SKILL.index(heading)
    following = re.search(r'^## ', SKILL[start + len(heading):], re.MULTILINE)
    return SKILL[start:start + len(heading) + following.start()] if following else SKILL[start:]


class TranslateSkillTests(unittest.TestCase):
    def test_the_agent_may_choose_it_in_both_agents(self):
        fields = yaml.safe_load(SKILL.split('---', 2)[1])
        self.assertEqual(fields['name'], FOLDER.name)
        self.assertIn('Use when', fields['description'])
        self.assertNotIn('disable-model-invocation', fields)
        policy = yaml.safe_load((FOLDER / 'agents/openai.yaml').read_text(encoding='utf-8'))
        self.assertIs(policy['policy']['allow_implicit_invocation'], True)

    def test_the_target_language_comes_from_a_setting_that_exists(self):
        resolve = section('## Resolve the request')
        key = re.search(r'`(\w+_language)` in `vault/vault.toml`', resolve).group(1)
        template = tomllib.loads((ROOT / 'core/templates/vault.toml').read_text(encoding='utf-8'))
        self.assertIn(key, template['preferences'])
        self.assertIn('`brain.toml`', resolve)
        self.assertIn('ask once', resolve)

    def test_identifiers_and_technical_text_stay_unchanged(self):
        kept = section('## Translate')
        for phrase in ('code blocks and inline code', 'commands', 'paths', 'link targets', 'YAML frontmatter', '`BR-1`', 'Status values',
                       'Translate link text, not link targets', 'Do not summarize'):
            self.assertIn(phrase, kept)
        self.assertIn('The original is authoritative.', kept)

    def test_nothing_is_written_unless_a_file_is_asked_for_and_then_only_as_a_written_note(self):
        output = section('## Output')
        for phrase in ('By default, in the reply only.', 'Write nothing.', 'A file only when the developer asks for one.', 'wait for approval',
                       'never overwrite an existing file', '`type: written`', "`notes/` folder, never in `compiled/`", 'not updated when the original changes'):
            self.assertIn(phrase, output)

    def test_a_translation_never_counts_as_verification_or_leaves_the_machine(self):
        limits = section('## Boundaries')
        for phrase in ('Never edit the original.', '`source_commit`', '`verified_on`', 'never present translated content as freshly checked',
                       'Never send the content to an external translation service', 'No paired files, registry or automatic refresh'):
            self.assertIn(phrase, limits)

    def test_a_kept_translation_is_skipped_by_source_checks(self):
        report = (ROOT / 'core/pending-review.md').read_text(encoding='utf-8')
        self.assertIn('Written notes (including any translation kept as a written note)', report)

    def test_setup_explains_the_same_rule(self):
        for path in ('core/scripts/setup.py', 'core/setup.md', 'core/skills/setup/SKILL.md'):
            text = (ROOT / path).read_text(encoding='utf-8')
            self.assertRegex(text, r'not kept as a second copy unless a file is asked for|no translated copy is kept unless you ask for a file', path)

    def test_the_readme_routes_translation_requests_to_the_skill(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        self.assertIn('[Translate](core/skills/translate/SKILL.md)', readme)
        agents = (ROOT / 'AGENTS.md').read_text(encoding='utf-8')
        self.assertIn('core/skills/translate/SKILL.md', agents)

    def test_links_resolve(self):
        for target in re.findall(r'\]\((\.\./[^)#]+)\)', SKILL):
            self.assertTrue((FOLDER / target).resolve().is_file(), target)

    def test_manual_cases_are_not_permission_to_run_models(self):
        self.assertIn('not permission to run model calls', SKILL)


if __name__ == '__main__':
    unittest.main()
