import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / 'core/skills'
PROCESS = ROOT / 'core/skills/project-start/templates/docs/process.md'
STAGES = ('feature-analyze', 'feature-plan', 'feature-build', 'feature-review', 'feature-verify')
NAMES = ('new-feature',) + STAGES + ('change-request', 'fix-bug')
BUILT_IN = {'plan', 'review', 'verify', 'init', 'doctor', 'run', 'bug', 'build', 'analyze'}


def read(path):
    return path.read_bytes().decode('utf-8').replace('\r\n', '\n')


def frontmatter(path):
    return yaml.safe_load(read(path).split('---', 2)[1])


class ProcessSkillTests(unittest.TestCase):
    def test_every_command_in_the_process_has_a_skill_and_back(self):
        commands = set(re.findall(r'`/([a-z-]+)', read(PROCESS)))
        self.assertEqual(commands, set(NAMES))
        for name in NAMES:
            self.assertTrue((SKILLS / name / 'SKILL.md').is_file(), name)

    def test_names_avoid_built_in_commands(self):
        self.assertEqual(set(NAMES) & BUILT_IN, set())

    def test_every_process_skill_is_explicit_only_in_both_agents(self):
        for name in NAMES:
            fields = frontmatter(SKILLS / name / 'SKILL.md')
            self.assertEqual(fields['name'], name)
            self.assertIs(fields.get('disable-model-invocation'), True, name)
            self.assertIn('explicitly invoked', fields['description'], name)
            policy = yaml.safe_load(read(SKILLS / name / 'agents/openai.yaml'))
            self.assertIs(policy['policy']['allow_implicit_invocation'], False, name)

    def test_every_skill_routes_to_the_project_rules_and_stops_without_them(self):
        for name in NAMES:
            text = ' '.join(read(SKILLS / name / 'SKILL.md').split())
            self.assertIn('`AGENTS.md`', text, name)
            self.assertIn('`docs/process.md`', text, name)
            self.assertIn('offer Project Start', text, name)

    def test_stages_end_with_a_handoff_and_stop(self):
        for name in STAGES + ('fix-bug',):
            text = read(SKILLS / name / 'SKILL.md')
            self.assertRegex(text, r'`Next: [A-Z]+ — ', name)
            self.assertIn('stop', text.rsplit('`Next:', 1)[1], name)

    def test_entry_checks_refuse_with_the_exact_messages(self):
        self.assertIn('"Spec not approved — run /feature-analyze or get the spec approved first."', read(SKILLS / 'feature-plan/SKILL.md'))
        self.assertIn('"Plan not approved — run /feature-plan and get the approval recorded first."', read(SKILLS / 'feature-build/SKILL.md'))
        self.assertIn('Mode is strict', read(SKILLS / 'new-feature/SKILL.md'))

    def test_template_field_names_used_by_the_skills_exist_in_the_templates(self):
        spec = read(ROOT / 'core/skills/project-start/templates/specs/TEMPLATE.md')
        plan = read(ROOT / 'core/skills/project-start/templates/specs/plans/TEMPLATE.md')
        for field in ('Status: Draft', 'Sensitive area:', 'Self-check:'):
            self.assertIn(field, spec)
        for field in ('Approved by / on:', '## Build evidence', '## Triage', '## Criterion ↔ proof map'):
            self.assertIn(field, plan)
        joined = ''.join(read(SKILLS / name / 'SKILL.md') for name in NAMES)
        for field in ('Approved by / on:', 'Build evidence', 'Triage', 'Self-check: done', 'Status: Approved', 'Status: In progress', 'Status: Shipped'):
            self.assertIn(field, joined)

    def test_the_review_stays_independent_and_read_only(self):
        review = read(SKILLS / 'feature-review/SKILL.md')
        for phrase in ('never the session that built the change', 'brain-reviewer', 'Change nothing', 'never invent findings'):
            self.assertIn(phrase, review)
        agent = frontmatter(ROOT / 'core/agents/brain-reviewer.md')
        tools = {tool.strip() for tool in agent['tools'].split(',')}
        self.assertEqual(agent['name'], 'brain-reviewer')
        self.assertTrue(tools.isdisjoint({'Edit', 'Write', 'MultiEdit', 'NotebookEdit'}), tools)
        self.assertIn('never change anything', read(ROOT / 'core/agents/brain-reviewer.md'))

    def test_build_never_weakens_tests_and_stops_on_drift(self):
        build = read(SKILLS / 'feature-build/SKILL.md')
        for phrase in ('Never weaken, skip or delete a test', 'propose an amendment', 'staging named paths only', 'Only its own exit code decides'):
            self.assertIn(phrase, build)

    def test_bug_fix_starts_with_a_failing_test(self):
        text = read(SKILLS / 'fix-bug/SKILL.md')
        self.assertIn('No fix before this test is red', text)
        self.assertIn('/change-request', text)

    def test_change_triage_runs_in_the_documented_order(self):
        text = read(SKILLS / 'change-request/SKILL.md')
        order = [text.index(word) for word in ('**defect**', 'criterion change', 'other features share', '**small change**')]
        self.assertEqual(order, sorted(order))

    def test_links_between_skills_resolve(self):
        for name in NAMES:
            path = SKILLS / name / 'SKILL.md'
            for target in re.findall(r'\]\(([^)#\s]+)\)', read(path)):
                self.assertTrue((path.parent / target).resolve().is_file(), f'{name}: {target}')

    def test_skills_are_english_and_portable(self):
        for name in NAMES:
            for path in (SKILLS / name).rglob('*'):
                if path.is_file():
                    text = read(path)
                    self.assertNotIn('/home/', text)
                    self.assertNotRegex(text, r'[çğıİöşüÇĞÖŞÜ]', path.name)


if __name__ == '__main__':
    unittest.main()
