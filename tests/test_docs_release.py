import json
import re
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'core/scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import _common  # noqa: E402
import mcp as mcp_mod  # noqa: E402

HEADING = re.compile(r'^## \[(?:Unreleased|\d+\.\d+\.\d+)\](?: - \d{4}-\d{2}-\d{2})?$')
BINARY_SUFFIXES = frozenset({'.png', '.jpg', '.jpeg', '.gif', '.ico', '.pdf'})
REMOVED_V01_SKILLS = (
    'new-feature',
    'feature-analyze',
    'feature-plan',
    'feature-build',
    'feature-review',
    'feature-verify',
    'change-request',
)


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
        for phrase in ('Copyright (c) 2026 Uzime Studio (Abdüllatif Cengiz, Bilal Abiç) and Uzime Brain contributors',
                       'Ownership, vault data, and generated scaffolds',
                       'belong solely to the user',
                       'without including Brain\'s\n   copyright notice or `LICENSE` file',
                       'Copyright (c) 2026 Engin Demiroğ', 'Permission is hereby granted', 'core/skills/project-start',
                       'github.com/engindemirog/ai-native-engineering-workspace',
                       'build-feature', 'brain-review', 'fix-bug'):
            self.assertIn(phrase, notice)
        for old_skill in REMOVED_V01_SKILLS:
            self.assertNotIn(old_skill, notice)
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        self.assertIn('href="NOTICE"', readme)
        self.assertIn('href="LICENSE"', readme)
        self.assertNotIn('## License and attribution', readme)
        self.assertEqual(readme.count('Built by '), 1)
        self.assertIn('<a href="https://abdullatifcengiz.com/projeler/uzime-brain/">Project page</a>', readme)
        self.assertIn('<a href="https://github.com/AbdullatifCengiz">Abdüllatif Cengiz</a>', readme)
        self.assertIn('<a href="https://github.com/bilalabic">Bilal Abiç</a>', readme)
        self.assertIn('https://www.youtube.com/watch?v=qq-YVzf2JTA', readme)
        self.assertTrue((ROOT / 'assets/video-preview.jpg').is_file())
        self.assertIn('assets/video-preview.jpg', readme)

    def test_license_is_standard_spdx_mit_with_maintainers_and_contributors(self):
        license_text = (ROOT / 'LICENSE').read_text(encoding='utf-8')
        self.assertTrue(license_text.startswith('MIT License\n\nCopyright (c) 2026 Uzime Studio (Abdüllatif Cengiz, Bilal Abiç) and Uzime Brain contributors\n'))
        self.assertIn('Permission is hereby granted, free of charge, to any person obtaining a copy', license_text)
        self.assertIn('OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE\nSOFTWARE.', license_text)
        pyproject = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']
        self.assertEqual(pyproject.get('license'), 'MIT')
        self.assertEqual(pyproject.get('license-files'), ['LICENSE', 'NOTICE'])
        self.assertEqual(pyproject.get('authors'), [{'name': 'Abdüllatif Cengiz'}, {'name': 'Bilal Abiç'}])

    def test_tracked_text_files_use_strict_lf_without_bom_and_gitattributes_enforces_lf(self):
        gitattributes = ROOT / '.gitattributes'
        self.assertTrue(gitattributes.is_file(), '.gitattributes must exist')
        ga_text = gitattributes.read_text(encoding='utf-8')
        self.assertIn('* text=auto eol=lf', ga_text)

        tracked = subprocess.run(['git', 'ls-files'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertTrue(tracked)
        for name in tracked:
            path = ROOT / name
            if not path.is_file() or path.suffix.lower() in BINARY_SUFFIXES:
                continue
            raw = path.read_bytes()
            self.assertFalse(raw.startswith(b'\xef\xbb\xbf'), f'{name} starts with UTF-8 BOM')
            self.assertFalse(raw.startswith((b'\xff\xfe', b'\xfe\xff')), f'{name} starts with UTF-16 BOM')
            self.assertNotIn(b'\r', raw, f'{name} contains CR (\\r) line endings')

    def test_cross_file_version_parity(self):
        pyproject = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
        project = pyproject['project']
        version = project['version']
        self.assertEqual(version, '0.2.0')
        self.assertEqual(project.get('license'), 'MIT')
        self.assertEqual(project.get('urls', {}).get('Homepage'), 'https://github.com/UzimeStudio/uzime-brain')

        self.assertEqual(mcp_mod.SERVER_INFO['version'], version)
        if hasattr(_common, '__version__'):
            self.assertEqual(_common.__version__, version)

        plugin = json.loads((ROOT / '.claude-plugin/plugin.json').read_text(encoding='utf-8'))
        self.assertEqual(plugin['version'], version)

        marketplace = json.loads((ROOT / '.claude-plugin/marketplace.json').read_text(encoding='utf-8'))
        self.assertEqual(marketplace['metadata']['version'], version)
        self.assertEqual(marketplace['plugins'][0]['version'], version)

        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        self.assertIn(f'alt="Release: {version}"', readme)
        self.assertIn(f'release-{version}-', readme)
        self.assertIn(f'Brain {version} ', readme)
        self.assertIn(f'| {version} (', readme)

    def test_direct_dependencies_match_between_pyproject_and_requirements(self):
        pyproject = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
        deps = pyproject['project']['dependencies']
        req_lines = [
            line.strip() for line in (ROOT / 'requirements.txt').read_text(encoding='utf-8').splitlines()
            if line.strip() and not line.strip().startswith('#')
        ]
        pinned = {}
        for line in req_lines:
            m = re.fullmatch(r'([A-Za-z0-9_.-]+)==(\d+(?:\.\d+)*)', line)
            self.assertIsNotNone(m, f'unpinned line in requirements.txt: {line!r}')
            norm = re.sub(r'[-_.]+', '-', m.group(1)).lower()
            pinned[norm] = tuple(int(p) for p in m.group(2).split('.'))

        for spec in deps:
            m = re.fullmatch(r'([A-Za-z0-9_.-]+)>=(\d+(?:\.\d+)*),<(\d+(?:\.\d+)*)', spec.replace(' ', ''))
            self.assertIsNotNone(m, f'unexpected dependency specifier in pyproject.toml: {spec!r}')
            norm = re.sub(r'[-_.]+', '-', m.group(1)).lower()
            self.assertIn(norm, pinned, f'{m.group(1)} missing from requirements.txt')
            low = tuple(int(p) for p in m.group(2).split('.'))
            high = tuple(int(p) for p in m.group(3).split('.'))
            ver = pinned[norm]
            self.assertGreaterEqual(ver, low, f'{norm}=={ver} < {low}')
            self.assertLess(ver[:len(high)], high, f'{norm}=={ver} >= {high}')

    def test_every_documented_tool_exists_and_is_in_the_readme_table(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        scripts = sorted(path.name for path in (ROOT / 'core/scripts').glob('*.py') if not path.name.startswith('_'))
        for name in scripts:
            self.assertIn(f'core/scripts/{name}', readme, name)
        for path in re.findall(r'`(core/scripts/[a-z_]+\.py)`', readme):
            self.assertTrue((ROOT / path).is_file(), path)

    def test_readme_commands_name_real_files(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        for path in re.findall(r'(?:cp|python(?: -B)?) (core/(?:templates|scripts)/[\w.-]+)', readme):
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
