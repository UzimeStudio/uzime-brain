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
         'Operations', 'Git and small changes', 'Working mode']
KNOWN_WORDS = {'AGENTS', 'README', 'TEMPLATE', 'NNNN', 'YYYY', 'UTC', 'INV', 'ANALYZE', 'PLAN', 'BUILD', 'REVIEW', 'TRIAGE', 'FIX', 'VERIFY', 'SHIP'}
SECTIONS = {
    'AGENTS.md': ('Mode: MODE', 'Language: chat=CHAT_LANGUAGE', 'PROJECT_NAME', 'PROJECT_SUMMARY', 'Verification command: `VERIFY_COMMAND`'),
    'docs/product.md': ('## Problem and users', '## Goal', '## First release', '## Languages', '## Out of scope', '## Success'),
    'docs/domain.md': ('## Terms', '## Business rules', '## Invariants', '## Sensitive areas'),
    'docs/architecture.md': ('## Stack and versions', '## What this machine needs', '## Overview', '## Modules', '## Communication',
                             '## Forbidden dependencies', '## Operations'),
    'docs/conventions.md': ('## Language', '## Naming', '## Error handling', '## Data rules', '## User interface', '## Enforced by tooling',
                            '## Known traps'),
    'docs/testing.md': ('## The verification command', '## Layers', '## What must be tested', '## Determinism'),
    'docs/security.md': ('## Secrets', '## Identity and access', '## Input and output', '## Dependencies', '## Data'),
    'docs/git.md': ('COMMIT_RULE', '## Small changes', 'TRIVIAL_POLICY'),
    'docs/decisions/README.md': ('| # | Decision | Status |',),
}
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
        self.assertIn('templates/quick/AGENTS.md', skill)


class InterviewTests(unittest.TestCase):
    def setUp(self):
        self.interview = read(FOLDER / 'references/interview.md')
        self.skill = read(FOLDER / 'SKILL.md')

    def test_steps_are_complete_and_in_order(self):
        found = re.findall(r'^## (\d+)\. (.+?)(?: \(.*\))?$', self.interview, re.MULTILINE)
        self.assertEqual([int(number) for number, _ in found], list(range(15)))
        self.assertEqual([name for _, name in found], STEPS)
        self.assertIn('Step n of 14', self.skill)
        self.assertIn('steps 1–14', self.skill)

    def test_every_asked_step_says_what_it_asks_recommends_and_where_it_writes(self):
        for number in range(1, 15):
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
        report = section(self.skill, '## Report')
        text = ''.join(read(path) for path in TEMPLATES.rglob('*.md'))
        for word in PLACEHOLDERS:
            self.assertRegex(text, rf'\b{word}\b', f'{word} is listed but no template uses it')
            self.assertIn(f'`{word}`', report if word == 'NEXT_COMMAND' else gate, word)
        tokens = set(re.findall(r'\b[A-Z][A-Z_]{2,}\b', text))
        self.assertEqual(tokens - set(PLACEHOLDERS) - KNOWN_WORDS, set(), 'templates use an all-caps word that is neither a placeholder nor known')

    def test_steps_write_into_sections_the_templates_have(self):
        for path, headings in SECTIONS.items():
            text = read(TEMPLATES / path)
            for heading in headings:
                self.assertIn(heading, text, f'{path} lacks {heading}, which an interview step writes to')

    def test_checks_run_in_the_order_the_skill_states(self):
        self.assertIn('Use before the write gate', read(FOLDER / 'references/completion-check.md'))
        order = [self.skill.index(heading) for heading in ('## Steps', '## Before the write gate', '## Write gate', '## After writing', '## Report')]
        self.assertEqual(order, sorted(order))
        before = section(self.skill, '## Before the write gate')
        decisions = ('**Gaps.**', '**This machine.**', '**Remote and CI.**', '**Phases.**', '**Deferred items.**')
        positions = [before.index(decision) for decision in decisions]
        self.assertEqual(positions, sorted(positions))

    def test_the_planning_topics_are_asked_and_written(self):
        product = section(self.interview, '## 2. ')
        self.assertIn('the languages its users see', product)
        self.assertIn('date, time, money and number formats', product)
        asks = lambda number: section(self.interview, f'## {number}. ').split('**Asks:**', 1)[1].split('\n', 1)[0]
        for phrase in ('loading, empty, error and success', 'screen sizes', 'the accessibility target', 'visual identity'):
            self.assertIn(phrase, asks(8))
        self.assertIn('none — no user interface', section(self.interview, '## 8. '))
        for phrase in ('development, test, production', 'deployed and undone', 'backed up, restored, kept and deleted',
                       'performance targets', 'limits and cost of outside services'):
            self.assertIn(phrase, asks(12))
        self.assertIn('Operations section of `docs/architecture.md`', section(self.interview, '## 12. Operations'))

    def test_step_numbers_agree_across_the_package(self):
        total = int(re.search(r'Step n of (\d+)', self.skill).group(1))
        self.assertEqual(total, len(STEPS) - 1)
        for path in FILES:
            for found in re.findall(r'Step \d+ of (\d+)', read(path)):
                self.assertEqual(int(found), total, path.relative_to(ROOT))
        for path in TEMPLATES.rglob('*.md'):
            match = re.search(r'Filled by Project Start, steps? ([\d, and]+)', read(path))
            if not match:
                continue
            target = path.relative_to(TEMPLATES).as_posix()
            for number in re.findall(r'\d+', match.group(1)):
                writes = section(self.interview, f'## {number}. ').split('**Writes to:**', 1)[1]
                self.assertIn(f'`{target}`', writes, f'{target} says step {number} fills it, but that step writes elsewhere')
        phases = section(self.skill, '## Before the write gate')
        self.assertIn('dependency order', phases)
        self.assertIn('Source: project-start <date>', phases.split('**Phases.**', 1)[1].split('**Deferred items.**', 1)[0])

    def test_the_report_is_written_only_after_its_gate_and_fixed_text_is_kept(self):
        gate = section(self.skill, '## Write gate')
        self.assertIn('The report file is not on this list', gate)
        self.assertIn('"Rules that always hold" block of `AGENTS.md`, `docs/process.md`', gate)
        flat = lambda value: ' '.join(value.split())
        self.assertIn('it asks nothing new except the single decision to accept the workspace', flat(section(self.skill, '## Report')))
        self.assertIn('it asks nothing new except whether to accept the workspace', flat(read(FOLDER / 'references/report.md')))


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
        for command in ('/build-feature', '/brain-review', '/fix-bug'):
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

    def test_delivery_documents_have_distinct_authorities_and_keep_code_gates(self):
        contract = read(FOLDER / 'references/delivery-planning.md')
        for target in ('docs/roadmap.md', 'docs/implementation-plan.md', 'specs/backlog.md', 'specs/plans/NNNN-plan.md'):
            self.assertIn(target, contract)
        self.assertIn('ANALYZE and PLAN', contract)
        self.assertIn('do not duplicate', contract)
        roadmap = read(TEMPLATES / 'docs/roadmap.md')
        for name in ('Goal:', 'Scope:', 'Deliverable:', 'Depends on:', 'Done when:', 'Out of scope:', 'Backlog:'):
            self.assertIn(name, roadmap)
        plan = read(TEMPLATES / 'docs/implementation-plan.md')
        for heading in ('## Approach', '## Current phase', '## Work packages', '## Risks and open questions',
                        '## Verification and replanning'):
            self.assertIn(heading, plan)
        self.assertIn('| Backlog | Outcome | Planned check |', plan)

    def test_domain_template_has_numbered_rules_and_sensitive_areas(self):
        domain = read(TEMPLATES / 'docs/domain.md')
        for phrase in ('BR-1', 'INV-1', 'SA-1', '- none'):
            self.assertIn(phrase, domain)

    def test_quick_start_templates_are_concise_and_self_contained(self):
        quick = TEMPLATES / 'quick'
        agents = read(quick / 'AGENTS.md')
        self.assertLessEqual(len(agents.splitlines()), 42)
        self.assertEqual(set(LINK.findall(agents)), {'docs/architecture.md', 'specs/backlog.md'})
        self.assertEqual(read(quick / 'CLAUDE.md').strip(), '@AGENTS.md')
        arch = read(quick / 'docs/architecture.md')
        for item in ('## Stack and overview', '## Business rules and invariants', '## Sensitive areas',
                     'SA-1', '- none', '## Known traps', '## Verification', 'VERIFY_COMMAND'):
            self.assertIn(item, arch)
        self.assertTrue((quick / 'specs/backlog.md').is_file())
        self.assertTrue((quick / 'specs/TEMPLATE.md').is_file())


class ReportTests(unittest.TestCase):
    def test_report_has_every_part_and_the_mode_specific_next_line(self):
        report = read(FOLDER / 'references/report.md')
        for part in ('**Decisions:**', '**Written files:**', '**Assumptions:**', '**Open decisions:**', '**This machine:**',
                     '**Remote and CI:**', '**First work:**', '**Phases:**', '**Next:**', 'walking skeleton', 'specs/backlog.md'):
            self.assertIn(part, report)
        template = read(TEMPLATES / 'docs/project-start-report.md')
        for heading in ('## Decisions', '## Written files', '## Assumptions', '## Open decisions', '## This machine', '## Remote and CI',
                        '## First work', '## Phases', 'Next: NEXT_COMMAND'):
            self.assertIn(heading, template)
        self.assertLess(template.index('## First work'), template.index('## Phases'))
        self.assertLess(template.index('## Phases'), template.index('Next: NEXT_COMMAND'))

    def test_next_lines_name_commands_the_process_defines(self):
        report = read(FOLDER / 'references/report.md')
        process_commands = set(re.findall(r'`/([a-z-]+)', read(TEMPLATES / 'docs/process.md')))
        named = set(re.findall(r'Next: /([a-z-]+)', report))
        self.assertEqual(named, {'build-feature'})
        self.assertLessEqual(named, process_commands)

    def test_process_defines_every_field_value_the_templates_use(self):
        fields = section(read(TEMPLATES / 'docs/process.md'), '## Fields')
        for value in ('`Draft`', '`Approved`', '`In progress`', '`Shipped`', '`Awaiting approval`', '`Superseded`', '`Proposed`', '`Accepted`',
                      '`Self-check:`', '`Mode:`', '`Sensitive area:`', '`Approved by / on:`', '`Source:`'):
            self.assertIn(value, fields)
        self.assertIn('Status: Draft', read(TEMPLATES / 'specs/TEMPLATE.md'))
        self.assertIn('Status: Awaiting approval', read(TEMPLATES / 'specs/plans/TEMPLATE.md'))
        self.assertIn('Status: Proposed | Accepted | Superseded by NNNN', read(TEMPLATES / 'docs/decisions/TEMPLATE.md'))
        self.assertIn('docs/process.md (Fields)', read(TEMPLATES / 'docs/conventions.md'))

    def test_rules_name_the_exceptions_that_the_process_allows(self):
        rules = section(read(TEMPLATES / 'AGENTS.md'), '## Rules that always hold')
        self.assertIn('small change under [docs/git.md]', rules)
        self.assertIn('a defect, which starts from a failing test', rules)
        self.assertIn('A defect needs no spec or plan', ' '.join(read(TEMPLATES / 'docs/process.md').split()))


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
