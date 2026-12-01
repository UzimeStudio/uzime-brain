import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _platform import skip_without_symlinks  # noqa: E402
sys.path.insert(0, str(ROOT / 'core/scripts'))
SPEC = importlib.util.spec_from_file_location('links', ROOT / 'core/scripts/links.py')
LINKS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LINKS)


class LinkChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.note = self.root / 'Index.md'
        (self.root / 'Topic name.md').write_text('# Heading\n', encoding='utf-8')
        (self.root / 'image.png').write_bytes(b'fixture')

    def check(self, text):
        self.note.write_text(text, encoding='utf-8')
        return LINKS.check_links(self.root)['findings']

    def test_markdown_reference_image_and_encoded_links(self):
        self.assertEqual(self.check('[topic](Topic%20name.md) ![image](image.png)\n\n[ref][topic]\n\n[topic]: <Topic name.md>\n'), [])

    def test_broken_link_and_image_have_note_and_target(self):
        findings = self.check('[missing](missing.md) ![missing image](missing.png)')
        self.assertEqual({item['target'] for item in findings}, {'missing.md', 'missing.png'})
        self.assertTrue(all(item['note'] == 'Index.md' and item['line'] == 1 for item in findings))

    def test_broken_reference_style_link(self):
        self.assertEqual(len(self.check('[label][ref]\n\n[ref]: gone.md\n')), 1)

    def test_wikilink_alias_heading_and_embed(self):
        self.assertEqual(self.check('[[Topic name#Heading|alias]] ![[image.png]] [[#local heading]]'), [])
        self.assertEqual(self.check('[[Missing|alias]]')[0]['target'], 'Missing')

    def test_ambiguous_short_wikilink_needs_path(self):
        (self.root / 'nested').mkdir()
        (self.root / 'nested/Topic name.md').write_text('another')
        self.assertIn('ambiguous', self.check('[[Topic name]]')[0]['reason'])
        self.assertEqual(self.check('[[nested/Topic name]]'), [])

    def test_nested_relative_markdown_and_root_wikilink(self):
        folder = self.root / 'nested'
        folder.mkdir()
        (folder / 'Nested.md').write_text('[relative](../Topic%20name.md) [[Topic name]]\n', encoding='utf-8')
        self.assertEqual(self.check('[nested](nested/)'), [])

    def test_code_blocks_inline_code_and_frontmatter_are_not_links(self):
        text = '---\ntitle: "[[Not a link]]"\n---\n`[[missing]]` `[x](missing.md)`\n\n```md\n[[missing]]\n[x](missing.md)\n```\n\n    [x](missing.md)\n'
        self.assertEqual(self.check(text), [])

    def test_external_and_anchor_links_are_not_fetched(self):
        self.assertEqual(self.check('[web](https://example.invalid/a) [mail](mailto:a@example.invalid) [anchor](#anything)'), [])

    def test_root_escape_and_machine_paths_are_findings(self):
        for target in ('../outside.md', '%2e%2e/outside.md', 'file:///tmp/file.md', 'C:/private/file.md'):
            with self.subTest(target=target):
                self.assertTrue(self.check(f'[outside]({target})'))

    def test_hidden_and_dependency_directories_not_scanned(self):
        for name in ('.git', '.venv', 'node_modules', '__pycache__'):
            folder = self.root / name
            folder.mkdir()
            (folder / 'Ignored.md').write_text('[missing](missing.md)')
        self.assertEqual(self.check('No links'), [])

    @skip_without_symlinks
    def test_external_symlink_target_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            outside = Path(directory) / 'Outside.md'
            outside.write_text('outside')
            (self.root / 'Linked.md').symlink_to(outside)
            findings = self.check('[linked](Linked.md)')
            self.assertTrue(any('escapes' in item['reason'] for item in findings))
            self.assertTrue(any('symlinked' in item['reason'] for item in findings))

    def test_cli_fails_for_broken_link_without_writing_files(self):
        self.check('[missing](missing.md)')
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'core/scripts/links.py'), str(self.root)], capture_output=True, text=True, cwd=self.root)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout)['findings'][0]['target'], 'missing.md')
        after = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.assertEqual(before, after)
        self.check('[good](Topic%20name.md)')
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'core/scripts/links.py'), str(self.root)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_bad_root_returns_operational_exit(self):
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'core/scripts/links.py'), str(self.root / 'absent')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)

    def test_repo_lint_also_fails_on_broken_link(self):
        self.check('[missing](missing.md)')
        (self.root / 'vault.toml').write_text('''schema_version = 1
[workspace]
project_root = "."
[preferences]
reading_language = "en"
reply_language = "en"
time_zone = "UTC"
[repos.demo]
path = "."
''', encoding='utf-8')
        subprocess.run(['git', 'init', str(self.root)], check=True, capture_output=True)
        for note in self.root.glob('*.md'):
            note.write_text('---\nrepo: demo\n---\n' + note.read_text(encoding='utf-8'), encoding='utf-8')
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'core/scripts/lint.py'), str(self.root / 'vault.toml'), str(self.root)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(len(report['resolved']), 2)
        self.assertTrue(any(item.get('target') == 'missing.md' for item in report['findings']))


if __name__ == '__main__':
    unittest.main()
