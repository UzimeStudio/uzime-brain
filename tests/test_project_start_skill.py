import json
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / 'core/skills/project-start'
TEMPLATES = FOLDER / 'templates'
FILES = sorted(path for path in FOLDER.rglob('*') if path.is_file())
LINK = re.compile(r'\]\(([^)#\s]+)(?:#[^)]*)?\)')
STEPS = ['Inspect', 'Language', 'Product and goal', 'Domain terms and business rules', 'Sensitive areas', 'Stack',
         'Versions and environment', 'Architecture and boundaries', 'Conventions', 'Testing', 'Known traps', 'Security',
         'Git and small changes', 'Working mode']
PLACEHOLDERS = ('PROJECT_NAME', 'PROJECT_SUMMARY', 'MODE', 'CHAT_LANGUAGE', 'DOCS_LANGUAGE', 'VERIFY_COMMAND', 'COMMIT_RULE',
                'TRIVIAL_POLICY', 'NEXT_COMMAND')


def read(path):
    return path.read_bytes().decode('utf-8').replace('\r\n', '\n')


def section(text, heading):
    start = text.index(heading)
    following = re.search(r'^## ', text[start + len(heading):], re.MULTILINE)
    return text[start:start + len(heading) + following.start()] if following else text[start:]


class PackageTests(unittest.TestCase):
    def test_metadata_and_implicit_policy(self):
        fields = yaml.safe_load(read(FOLDER / 'SKILL.md').split('---', 2)[1])
        self.assertEqual(fields['name'], FOLDER.name)
        self.assertIn('interview', fields['description'])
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

    def test_every_link_resolves_inside_the_package(self):
        """Decision 0016: a skill that may be published on its own links nothing outside its folder."""
        for path in (p for p in FILES if p.suffix == '.md'):
            for target in LINK.findall(read(path)):
                if '://' in target:
                    continue
                resolved = (path.parent / target).resolve()
                self.assertTrue(resolved.exists(), f'{path.relative_to(ROOT)}: {target}')
                self.assertTrue(resolved.is_relative_to(FOLDER.resolve()), f'{path.relative_to(ROOT)} leaves the package: {target}')

    def test_skill_links_every_reference_and_the_templates(self):
        skill = read(FOLDER / 'SKILL.md')
        for helper in sorted((FOLDER / 'references').glob('*.md')):
            self.assertIn(f'references/{helper.name}', skill, helper.name)
        self.assertIn('templates/AGENTS.md', skill)


class InterviewTests(unittest.TestCase):
    def setUp(self):
        self.interview = read(FOLDER / 'references/interview.md')
        self.skill = read(FOLDER / 'SKILL.md')

    def test_steps_are_complete_and_in_order(self):
        found = re.findall(r'^## (\d+)\. (.+?)(?: \(.*\))?$', self.interview, re.MULTILINE)
        self.assertEqual([int(number) for number, _ in found], list(range(14)))
        self.assertEqual([name for _, name in found], STEPS)
        self.assertIn('Step n of 13', self.skill)

    def test_every_asked_step_says_what_it_asks_recommends_and_where_it_writes(self):
        for number in range(1, 14):
            body = section(self.interview, f'## {number}. ')
            for label in ('**Asks:**', '**Recommend:**', '**Writes to:**'):
                self.assertIn(label, body, f'step {number} lacks {label}')
            targets = re.findall(r'`((?:docs/|AGENTS\.md)[^`]*)`', body.split('**Writes to:**', 1)[1])
            self.assertTrue(targets, f'step {number} names no file to write')
            for target in targets:
                self.assertTrue((TEMPLATES / target).exists(), f'step {number} writes to {target}, which has no template')

    def test_interview_rules_are_stated(self):
        for phrase in ('One decision per message', 'Always recommend', 'Do not ask what is known', 'Never interpret an unclear answer',
                       'accept this and every remaining recommendation', 'Keep a running summary', 'Separate a goal from a guarantee'):
            self.assertIn(phrase, self.skill)

    def test_nothing_is_written_before_the_write_gate_and_nothing_is_overwritten(self):
        gate = section(self.skill, '## Write gate')
        for phrase in ('ask one decision: write them', 'Never overwrite an existing file', 'chore/project-start'):
            self.assertIn(phrase, gate)
        self.assertIn('not permission to write application code', self.skill)

    def test_every_placeholder_is_listed_and_used(self):
        gate = section(self.skill, '## Write gate')
        text = ''.join(read(path) for path in TEMPLATES.rglob('*.md'))
        self.assertEqual({word for word in PLACEHOLDERS if word in text}, set(PLACEHOLDERS))
        for word in PLACEHOLDERS:
            self.assertIn(f'`{word}`', gate, word)
        unknown = {word for word in re.findall(r'\b[A-Z]+(?:_[A-Z]+)+\b', text)} - set(PLACEHOLDERS)
        self.assertEqual(unknown, set(), 'templates use a placeholder the skill does not list')


class TemplateTests(unittest.TestCase):
    def test_agents_template_is_a_short_signpost_with_the_rules(self):
        agents = read(TEMPLATES / 'AGENTS.md')
        self.assertLessEqual(len(agents.splitlines()), 45)
        for line in ('Mode: MODE', 'Language: chat=CHAT_LANGUAGE · docs=DOCS_LANGUAGE', 'Verification command: `VERIFY_COMMAND`'):
            self.assertIn(line, agents)
        self.assertEqual(len(re.findall(r'^\d\. ', section(agents, '## Rules that always hold'), re.MULTILINE)), 8)
        self.assertEqual(read(TEMPLATES / 'CLAUDE.md').strip(), '@AGENTS.md')

    def test_process_names_every_command_mode_and_gate(self):
        process = read(TEMPLATES / 'docs/process.md')
        for command in ('/new-feature', '/feature-analyze', '/feature-plan', '/feature-build', '/feature-review', '/feature-verify',
                        '/change-request', '/fix-bug'):
            self.assertIn(f'`{command}', process, command)
        for phrase in ('| lite | strict |', 'One decision per message', 'Sensitive areas', 'When things go wrong', 'brain-reviewer'):
            self.assertIn(phrase, process)

    def test_spec_and_plan_templates_carry_the_protocol_fields(self):
        spec = read(TEMPLATES / 'specs/TEMPLATE.md')
        for field in ('Status: Draft', 'Sensitive area: none', 'Self-check: pending', '## Acceptance criteria', '## User experience', 'AC-1'):
            self.assertIn(field, spec)
        mini = read(TEMPLATES / 'specs/TEMPLATE-mini.md')
        for field in ('Source:', 'Supersedes:', '## Changed behavior', '## Preserved behavior', 'CB-1', 'PB-1'):
            self.assertIn(field, mini)
        plan = read(TEMPLATES / 'specs/plans/TEMPLATE.md')
        for field in ('Status: Awaiting approval', 'Approved by / on: —', '## Criterion ↔ proof map', '## Build evidence', '## Triage'):
            self.assertIn(field, plan)

    def test_domain_template_has_numbered_rules_and_sensitive_areas(self):
        domain = read(TEMPLATES / 'docs/domain.md')
        for phrase in ('BR-1', 'INV-1', 'SA-1', '- none'):
            self.assertIn(phrase, domain)


class ReportTests(unittest.TestCase):
    def test_report_has_every_part_and_the_mode_specific_next_line(self):
        report = read(FOLDER / 'references/report.md')
        for part in ('**Decisions:**', '**Written files:**', '**Assumptions:**', '**Open decisions:**', '**This machine:**',
                     '**Remote and CI:**', '**First work:**', '**Next:**', 'walking skeleton', 'specs/backlog.md'):
            self.assertIn(part, report)
        self.assertIn('Next: /new-feature', report)
        self.assertIn('Next: /feature-analyze', report)
        template = read(TEMPLATES / 'docs/project-start-report.md')
        for heading in ('## Decisions', '## Written files', '## Assumptions', '## Open decisions', '## This machine', '## Remote and CI',
                        '## First work', 'Next: NEXT_COMMAND'):
            self.assertIn(heading, template)


class ScenarioTests(unittest.TestCase):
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
