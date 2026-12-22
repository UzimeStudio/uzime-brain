import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / 'core/skills'
PROCESS = ROOT / 'core/skills/project-start/templates/docs/process.md'
NAMES = ('build-feature', 'brain-review', 'fix-bug')
BUILT_IN = {'plan', 'review', 'resume', 'verify', 'init', 'doctor', 'run', 'bug', 'build', 'analyze'}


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
            self.assertIn('taken from the request when started implicitly', read(SKILLS / name / 'SKILL.md'), name)

    def test_every_skill_respects_project_rules_and_works_in_brownfield_repos(self):
        for name in NAMES:
            text = ' '.join(read(SKILLS / name / 'SKILL.md').split())
            self.assertIn('`AGENTS.md`', text, name)
            self.assertIn('brownfield', text, name)
        for name in ('build-feature', 'fix-bug'):
            self.assertIn('`docs/process.md`', read(SKILLS / name / 'SKILL.md'), name)

    def test_adaptive_gates_and_revision_reset(self):
        build = read(SKILLS / 'build-feature/SKILL.md')
        for phrase in (
            'Trivial',
            'Small',
            'Large / `SA-n`',
            'Gate 1',
            'Silence is not approval',
            'clear `Approved by / on: —` and re-approve before resuming',
            'Gate 2',
            '`fix`',
            '`defer`',
            '`ignore`',
            'Ask one human ship decision',
        ):
            self.assertIn(phrase, build)

    def test_template_field_names_used_by_the_skills_exist_in_the_templates(self):
        spec = read(ROOT / 'core/skills/project-start/templates/specs/TEMPLATE.md')
        plan = read(ROOT / 'core/skills/project-start/templates/specs/plans/TEMPLATE.md')
        for field in ('Status: Draft', 'Sensitive area:', 'Self-check:'):
            self.assertIn(field, spec)
        for field in ('Approved by / on:', '## Build evidence', '## Triage', '## Criterion ↔ proof map'):
            self.assertIn(field, plan)
        joined = ''.join(read(SKILLS / name / 'SKILL.md') for name in NAMES)
        for field in ('Approved by / on:', '## Triage', 'Self-check: done', 'Status: Approved', 'Status: In progress', 'Status: Shipped'):
            self.assertIn(field, joined)

    def test_the_review_stays_independent_and_read_only(self):
        review = read(SKILLS / 'brain-review/SKILL.md')
        for phrase in (
            'Strictly read-only',
            'Never self-approve or review code authored in this same session',
            'brain-reviewer',
            'Stage 1',
            'Stage 2',
            'short-circuit',
            'never invent findings',
        ):
            self.assertIn(phrase, review)
        agent = frontmatter(ROOT / 'core/agents/brain-reviewer.md')
        tools = {tool.strip() for tool in agent['tools'].split(',')}
        self.assertEqual(agent['name'], 'brain-reviewer')
        self.assertTrue(tools.isdisjoint({'Edit', 'Write', 'MultiEdit', 'NotebookEdit'}), tools)
        self.assertIn('never change anything', read(ROOT / 'core/agents/brain-reviewer.md'))

    def test_build_never_weakens_tests_and_enforces_circuit_breaker(self):
        build = read(SKILLS / 'build-feature/SKILL.md')
        for phrase in (
            'Never weaken, skip, or delete an existing test',
            'staging **named paths only**',
            'Only its own exit code decides',
            '3-failure circuit breaker',
        ):
            self.assertIn(phrase, build)

    def test_bug_fix_starts_with_a_failing_test(self):
        text = read(SKILLS / 'fix-bug/SKILL.md')
        for phrase in (
            'No fix before this test is red',
            '/build-feature',
            '/brain-review',
            'Never weaken, skip, or delete an existing test',
            '3-failure circuit breaker',
        ):
            self.assertIn(phrase, text)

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
    """Safety invariants preserved across adaptive delivery skills and Full Governance templates."""

    def flat(self, name):
        return ' '.join(read(SKILLS / name / 'SKILL.md').split())

    def test_independent_review_and_verification_boundaries(self):
        self.assertIn('never self-review', self.flat('build-feature'))
        self.assertIn('Never self-approve or review code authored in this same session', self.flat('brain-review'))
        self.assertIn('session that built or fixed the change never verifies it', ' '.join(read(PROCESS).split()))

    def test_triage_lives_in_the_plan_with_severity_and_fix_commit(self):
        plan = read(ROOT / 'core/skills/project-start/templates/specs/plans/TEMPLATE.md')
        self.assertIn('| Finding | Severity | Verdict | Fixed in | Note |', plan)
        self.assertIn('| Criterion | Planned test | Proven by | Command | Broken on purpose |', plan)
        build = self.flat('build-feature')
        self.assertIn('record verdicts in the plan\'s `## Triage` table', build)
        self.assertIn('`Fixed in` commit SHA', build)

    def test_sensitive_area_invariants_and_negative_proof(self):
        build = self.flat('build-feature')
        for phrase in ('Upfront scope lock', 'Independent `brain-reviewer` per code fix round', 'Negative / breaking proof', 'No silent dropping'):
            self.assertIn(phrase, build)
        self.assertIn('negative proof', self.flat('fix-bug'))
        self.assertIn('reset to `—` whenever the plan is revised', read(PROCESS))
        self.assertIn("ANALYZE creates the work's branch", ' '.join(read(PROCESS).split()))

    def test_defects_are_reviewed_without_a_spec(self):
        self.assertIn('A defect needs no spec or plan', ' '.join(read(PROCESS).split()))
        self.assertIn('/brain-review', self.flat('fix-bug'))
        self.assertIn('for a defect: the report, the reproduction test and the diff', ' '.join(read(ROOT / 'core/agents/brain-reviewer.md').split()))

    def test_every_status_a_skill_writes_is_a_defined_value(self):
        fields = read(PROCESS)
        defined = set(re.findall(r'`(Draft|Approved|In progress|Shipped|Awaiting approval|Superseded|Proposed|Accepted)`', fields))
        written = set()
        for name in NAMES:
            written.update(re.findall(r'`Status: ([A-Za-z ]+?)`', read(SKILLS / name / 'SKILL.md')))
        self.assertTrue(written)
        self.assertLessEqual(written, defined, written - defined)

    def test_full_governance_spec_plan_headers_and_handoff_location(self):
        build = self.flat('build-feature')
        self.assertIn('Plan: specs/plans/NNNN-plan.md', build)
        process = read(PROCESS)
        self.assertIn('Claude Code, Codex and Cursor', process)
        self.assertIn('.brain-local/savepoints/', process)
        self.assertNotIn('specs/plans/<number>-handoff.md', process)


if __name__ == '__main__':
    unittest.main()
