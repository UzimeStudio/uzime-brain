import json
import re
import subprocess
import sys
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

    def test_no_file_links_to_the_private_roadmap(self):
        tracked = subprocess.run(['git', 'ls-files'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
        for name in tracked:
            path = ROOT / name
            if path.suffix in {'.md', '.toml', '.py', '.json', '.yml', '.yaml'} and path.is_file() and path.name != 'test_docs_release.py':
                self.assertNotIn('github.com/UzimeStudio/roadmap', path.read_text(encoding='utf-8'), name)
                self.assertNotIn('in UzimeStudio/roadmap', path.read_text(encoding='utf-8'), name)

    def test_notice_keeps_the_adapted_licence(self):
        notice = (ROOT / 'NOTICE').read_text(encoding='utf-8')
        for phrase in ('Copyright (c) 2026 Engin Demiroğ', 'Permission is hereby granted', 'core/skills/project-start',
                       'github.com/engindemirog/ai-native-engineering-workspace'):
            self.assertIn(phrase, notice)
        self.assertIn('href="NOTICE"', (ROOT / 'README.md').read_text(encoding='utf-8'))

    def test_every_documented_tool_exists_and_is_in_the_readme_table(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        scripts = sorted(path.name for path in (ROOT / 'core/scripts').glob('*.py') if not path.name.startswith('_'))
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
        setup = (ROOT / 'core/scripts/setup.py').read_text(encoding='utf-8')
        commands = set(re.findall(r'setup\.py ([a-z]+)', guide))
        self.assertIn('skills', commands)
        for command in sorted(commands):
            self.assertIn(f'add_parser("{command}"', setup)
        for flag in sorted(set(re.findall(r'setup\.py skills( --[a-z-]+)', guide)) | {' --folder', ' --output'}):
            self.assertIn(f'"{flag.strip()}"', setup)
        self.assertIn('new skills as `create_link`', guide)


class FirstRunTests(unittest.TestCase):
    """The first-run path must work where a system-wide pip install is refused (PEP 668)."""

    def test_readme_creates_the_environment_before_installing(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8').replace('\r\n', '\n')
        start = readme.index('## Start in three steps')
        step_one = readme[start:readme.index('**2. Tell Brain')]
        self.assertIn('python -m venv .venv', step_one)
        self.assertLess(step_one.index('python -m venv .venv'), step_one.index('pip install -r requirements.txt'))
        self.assertIn('Activate.ps1', step_one)
        self.assertIn('externally managed', step_one)

    def test_setup_skill_uses_the_checkout_environment(self):
        skill = (ROOT / 'core/skills/setup/SKILL.md').read_text(encoding='utf-8')
        self.assertIn('.venv', skill)
        self.assertIn('externally managed environment', skill)

    def test_detect_runs_without_the_pinned_packages(self):
        """Setup's first command must report missing packages, not crash on importing them."""
        code = ("import sys, runpy\n"
                f"sys.path.insert(0, {str(ROOT / 'core/scripts')!r})\n"
                "sys.modules['yaml'] = None\nsys.modules['markdown_it'] = None\n"
                "sys.argv = ['setup.py', 'detect']\n"
                f"runpy.run_path({str(ROOT / 'core/scripts/setup.py')!r}, run_name='__main__')\n")
        result = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIs(json.loads(result.stdout)['checks']['requirements_importable'], False)


if __name__ == '__main__':
    unittest.main()
