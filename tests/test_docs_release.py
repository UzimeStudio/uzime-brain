import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEADING = re.compile(r'^## \[(?:Unreleased|\d+\.\d+\.\d+)\](?: - \d{4}-\d{2}-\d{2})?$')


class ReleaseDocsTests(unittest.TestCase):
    def test_changelog_headings_are_unreleased_then_newest_first(self):
        text = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
        headings = [line for line in text.splitlines() if line.startswith('## ')]
        self.assertTrue(headings and headings[0] == '## [Unreleased]')
        for heading in headings:
            self.assertRegex(heading, HEADING)
        versions = [tuple(map(int, re.findall(r'\d+', h)[:3])) for h in headings[1:]]
        self.assertEqual(versions, sorted(versions, reverse=True))
        for heading in headings[1:]:
            self.assertRegex(heading, r' - \d{4}-\d{2}-\d{2}$')

    def test_every_documented_tool_exists_and_is_in_the_readme_table(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        scripts = sorted(path.name for path in (ROOT / 'core/scripts').glob('*.py'))
        for name in scripts:
            self.assertIn(f'core/scripts/{name}', readme, name)
        for path in re.findall(r'`(core/scripts/[a-z_]+\.py)`', readme):
            self.assertTrue((ROOT / path).is_file(), path)

    def test_readme_commands_name_real_files(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        for path in re.findall(r'(?:cp|python) (core/(?:templates|scripts)/[\w.-]+)', readme):
            self.assertTrue((ROOT / path).is_file(), path)
        self.assertIn('requirements.txt', readme)
        self.assertTrue((ROOT / 'requirements.txt').is_file())

    def test_update_guide_commands_match_the_installer(self):
        guide = (ROOT / 'core/updating.md').read_text(encoding='utf-8')
        installer = (ROOT / 'core/scripts/install.py').read_text(encoding='utf-8')
        for command in sorted(set(re.findall(r'install\.py (plan|apply|status|rollback)', guide))):
            self.assertIn(f'add_parser("{command}"', installer)
        for flag in sorted(set(re.findall(r'(--state|--plan-hash)', guide))):
            self.assertIn(f'"{flag}"', installer)


if __name__ == '__main__':
    unittest.main()
