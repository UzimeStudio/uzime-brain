import datetime
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


class AddProjectContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo = self.base / 'source'
        self.repo.mkdir()
        self.git('init')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'test@example.invalid')
        (self.repo / 'README.md').write_text('Fictional flow: a request produces a response.\n', encoding='utf-8')
        self.git('add', 'README.md')
        self.git('commit', '-m', 'fixture')
        self.baseline = self.git('rev-parse', 'HEAD').stdout.strip()
        self.vault = self.base / 'vault'
        self.project = self.vault / 'projects/demo'
        self.project.mkdir(parents=True)
        self.config = self.vault / 'vault.toml'
        self.config.write_text('''schema_version = 1
[workspace]
project_root = ".."
[preferences]
reading_language = "en"
reply_language = "en"
time_zone = "UTC"
[repos.demo]
path = "source"
''', encoding='utf-8')

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args], capture_output=True, text=True, check=True)

    def command(self, script, *args):
        return subprocess.run([sys.executable, '-B', str(ROOT / 'core/scripts' / script), *map(str, args)],
                              cwd=self.base, capture_output=True, text=True)

    def note(self, kind, path, body, verified=True):
        template = ROOT / 'core/templates/project-notes' / ('project-card.md' if kind == 'project' else 'compiled-note.md')
        fields = yaml.safe_load(template.read_text(encoding='utf-8').split('---', 2)[1])
        fields.update(title='Demo' if kind == 'project' else 'Demo - Flow', repo='demo', source_paths=['README.md'],
                      source_commit=self.baseline if verified else None,
                      verified_on=datetime.datetime.now(datetime.timezone.utc).date().isoformat() if verified else None)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('---\n' + yaml.safe_dump(fields) + '---\n' + body, encoding='utf-8')

    def test_light_template_output_passes_documented_commands(self):
        (self.repo / 'README.md').read_text(encoding='utf-8')
        card = self.project / 'demo.md'
        self.note('project', card, '# Demo\nFictional flow: request to response.\n')
        for script, args in (('config.py', [self.config]), ('lint.py', [self.config, self.project]),
                             ('links.py', [self.vault]), ('sources.py', [self.config, card])):
            with self.subTest(script=script):
                result = self.command(script, *args)
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(list(self.project.glob('*.md')), [card])

    def test_full_navigation_and_written_note_use_existing_checks(self):
        card = self.project / 'demo.md'
        flow = self.project / 'compiled/Demo - Flow.md'
        idea = self.project / 'notes/Demo - Idea.md'
        idea.parent.mkdir()
        original = '---\ntitle: Demo - Idea\ntype: written\nrepo: demo\n---\nMy existing idea.\n'
        idea.write_text(original, encoding='utf-8')
        self.note('project', card, '[Flow](compiled/Demo%20-%20Flow.md) [Idea](notes/Demo%20-%20Idea.md)\n')
        self.note('compiled', flow, '[Project](../demo.md)\nRequest produces a response; source: README.md.\n')
        result = self.command('lint.py', self.config, self.project)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = self.command('sources.py', self.config, card, flow, idea)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(len(report['results']), 2)
        self.assertEqual(len(report['skipped']), 1)
        self.assertEqual(idea.read_text(encoding='utf-8'), original)

    def test_unverified_draft_is_structurally_valid_not_source_verified(self):
        card = self.project / 'demo.md'
        self.note('project', card, 'Unverified draft; pending source inspection.\n', verified=False)
        self.assertEqual(self.command('lint.py', self.config, self.project).returncode, 0)
        result = self.command('sources.py', self.config, card)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)['results'][0]['state'], 'cannot_verify')

    def test_skill_metadata_and_implicit_policy_parse(self):
        folder = ROOT / 'core/skills/add-project'
        fields = yaml.safe_load((folder / 'SKILL.md').read_text(encoding='utf-8').split('---', 2)[1])
        self.assertEqual(fields['name'], folder.name)
        self.assertIsInstance(fields['description'], str)
        self.assertGreater(len(fields['description']), 0)
        policy = yaml.safe_load((folder / 'agents/openai.yaml').read_text(encoding='utf-8'))
        self.assertIs(policy['policy']['allow_implicit_invocation'], True)


if __name__ == '__main__':
    unittest.main()
