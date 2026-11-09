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

    def test_every_process_skill_may_be_chosen_by_the_agent_in_both_agents(self):
        for name in NAMES:
            fields = frontmatter(SKILLS / name / 'SKILL.md')
            self.assertEqual(fields['name'], name)
            self.assertNotIn('disable-model-invocation', fields, name)
            self.assertIn('Use when', fields['description'], name)
            self.assertNotIn('explicitly invoked', fields['description'], name)
            policy = yaml.safe_load(read(SKILLS / name / 'agents/openai.yaml'))
            self.assertIs(policy['policy']['allow_implicit_invocation'], True, name)
            self.assertIn('or taken from the request when the agent started this', read(SKILLS / name / 'SKILL.md'), name)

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


class ReviewRoundTwoTests(unittest.TestCase):
    """Rules added after the second independent review."""

    def flat(self, name):
        return ' '.join(read(SKILLS / name / 'SKILL.md').split())

    def test_verification_never_runs_in_the_building_session(self):
        verify = self.flat('feature-verify')
        self.assertIn('Verification never runs in the session that built or fixed the change', verify)
        self.assertIn('In a sensitive area always use a new session', verify)
        chain = self.flat('new-feature')
        self.assertIn('This session never verifies its own build', chain)
        self.assertIn('session that built or fixed the change never verifies it', ' '.join(read(PROCESS).split()))

    def test_triage_lives_in_the_plan_with_severity_and_fix_commit(self):
        plan = read(ROOT / 'core/skills/project-start/templates/specs/plans/TEMPLATE.md')
        self.assertIn('| Finding | Severity | Verdict | Fixed in | Note |', plan)
        self.assertIn('| Criterion | Planned test | Proven by | Command | Broken on purpose |', plan)
        build = self.flat('feature-build')
        self.assertIn('findings have no verdict yet, ask the person for each verdict first', build)
        self.assertIn('Fixed in column', build)
        self.assertIn('Low or Info findings', build)

    def test_a_revised_plan_loses_its_approval(self):
        plan = self.flat('feature-plan')
        self.assertIn('A revision sets `Status: Awaiting approval` and `Approved by / on: —`', plan)
        self.assertIn('`Self-check: done`', plan)
        self.assertIn('reset to `—` whenever the plan is revised', read(PROCESS))

    def test_each_stage_commits_its_file_on_the_branch(self):
        self.assertIn('Create the branch from `docs/git.md`', self.flat('feature-analyze'))
        self.assertIn('commit the spec by name on the branch', self.flat('feature-analyze'))
        self.assertIn('commit the plan by name on the branch', self.flat('feature-plan'))
        self.assertIn('ANALYZE creates the work\'s branch', ' '.join(read(PROCESS).split()))

    def test_defects_are_reviewed_without_a_spec(self):
        review = self.flat('feature-review')
        self.assertIn('**A `fix/` branch:** a report and a reproduction test exist on it.', review)
        self.assertIn('for a defect into the pull request description', review)
        self.assertIn('/feature-review fix/<report id>', self.flat('fix-bug'))
        self.assertIn('for a defect: the report, the reproduction test and the diff', ' '.join(read(ROOT / 'core/agents/brain-reviewer.md').split()))

    def test_the_chain_continues_after_an_approved_gate(self):
        self.assertIn('once the person approves, continue with the next stage in this same run', self.flat('new-feature'))

    def test_every_status_a_skill_writes_is_a_defined_value(self):
        fields = read(PROCESS)
        defined = set(re.findall(r'`(Draft|Approved|In progress|Shipped|Awaiting approval|Superseded|Proposed|Accepted)`', fields))
        written = set()
        for name in NAMES:
            written.update(re.findall(r'`Status: ([A-Za-z ]+?)`', read(SKILLS / name / 'SKILL.md')))
        self.assertTrue(written)
        self.assertLessEqual(written, defined, written - defined)


if __name__ == '__main__':
    unittest.main()
