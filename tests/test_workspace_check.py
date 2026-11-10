import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / 'core/scripts/workspace.py'
TEMPLATES = ROOT / 'core/skills/project-start/templates'
ANSWERS = {'PROJECT_NAME': 'Leave Desk', 'PROJECT_SUMMARY': 'Leave requests for a small team.', 'MODE': 'lite',
           'CHAT_LANGUAGE': 'Turkish', 'DOCS_LANGUAGE': 'English', 'VERIFY_COMMAND': 'make check',
           'COMMIT_RULE': 'Conventional Commits.', 'TRIVIAL_POLICY': 'Typos in documentation only.'}
SPEC = '''# Spec 0001 — Request leave

Status: {status}
Mode: lite
Plan: specs/plans/0001-plan.md
Sensitive area: {area}
Self-check: {self_check}

## Acceptance criteria

- [ ] AC-1 — A request covers whole working days only.
'''
PLAN = '''# Plan 0001 — Request leave

Spec: 0001 (in specs/active/ until shipped, then in specs/done/)
Status: {status}
Approved by / on: {approver}

## Triage

### Review round 1 — reviewer, 2026-11-09
| Finding | Severity | Verdict | Fixed in | Note |
|---|---|---|---|---|
{rows}
'''
DECISION = '''# {number} · Store money as integer cents

Status: {status}
Date: 2026-11-09
'''


class WorkspaceCheckTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        shutil.copytree(TEMPLATES, self.root, dirs_exist_ok=True)
        (self.root / 'docs/project-start-report.md').unlink()
        for path in self.root.rglob('*.md'):
            text = path.read_text(encoding='utf-8')
            for name, value in ANSWERS.items():
                text = text.replace(name, value)
            path.write_text(text, encoding='utf-8')
        self.append('docs/domain.md', '\n- none\n')

    def append(self, name, text):
        path = self.root / name
        path.write_text(path.read_text(encoding='utf-8') + text, encoding='utf-8')

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def replace(self, name, old, new):
        path = self.root / name
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding='utf-8')

    def spec(self, folder='active', status='In progress', area='none', self_check='done'):
        self.write(f'specs/{folder}/0001-request-leave.md', SPEC.format(status=status, area=area, self_check=self_check))

    def plan(self, status='Approved', approver='Ayşe, 2026-11-09', rows=''):
        self.write('specs/plans/0001-plan.md', PLAN.format(status=status, approver=approver, rows=rows))

    def run_check(self):
        result = subprocess.run([sys.executable, str(CHECK), str(self.root)], capture_output=True, text=True, encoding='utf-8')
        self.assertTrue(result.stdout.isascii(), 'the report must survive any console encoding')
        report = json.loads(result.stdout) if result.stdout else None
        return result.returncode, report

    def reasons(self):
        code, report = self.run_check()
        self.assertEqual(code, 1, report)
        return [f"{item['file']}: {item['reason']}" for item in report['findings']]

    def assert_finding(self, fragment):
        reasons = self.reasons()
        self.assertTrue(any(fragment in reason for reason in reasons), reasons)

    def test_a_filled_workspace_has_no_findings(self):
        self.assertEqual(self.run_check(), (0, {'findings': []}))

    def test_a_workspace_mid_feature_has_no_findings(self):
        self.replace('docs/domain.md', '- none', '- SA-1 — Payroll — salaries — a wrong amount is paid')
        self.append('docs/domain.md', '- BR-1 — A request covers whole working days only.\n- BR-2 — Weekends are free.\n')
        self.spec(area='SA-1')
        self.plan(rows='| Rounding is wrong | High | real | abc1234 | |\n| Name is long | Low | noise | | style |')
        self.write('docs/decisions/0001-integer-cents.md', DECISION.format(number='0001', status='Accepted'))
        self.append('docs/decisions/README.md', '| 0001 | Store money as integer cents | Accepted |\n')
        self.assertEqual(self.run_check(), (0, {'findings': []}))

    def test_the_raw_templates_report_every_placeholder(self):
        shutil.rmtree(self.root)
        shutil.copytree(TEMPLATES, self.root)
        reasons = '\n'.join(self.reasons())
        listed = re.findall(r'`([A-Z_]{4,})`', (ROOT / 'core/skills/project-start/SKILL.md').read_text(encoding='utf-8'))
        for name in set(listed) | set(ANSWERS) | {'NEXT_COMMAND'}:
            self.assertIn(f'placeholder {name} was never replaced', reasons)

    def test_a_missing_file_is_reported(self):
        (self.root / 'docs/process.md').unlink()
        self.assert_finding('docs/process.md: missing')

    def test_agents_needs_its_mode_language_and_command_lines(self):
        for old, new, line in (('Mode: lite', 'Mode: fast', 'Mode'), ('Language: chat=Turkish · docs=English', 'Language: Turkish', 'Language'),
                               ('Verification command: `make check`', 'Verification command: none', 'Verification command')):
            with self.subTest(line=line):
                self.setUp()
                self.replace('AGENTS.md', old, new)
                self.assert_finding(f'AGENTS.md: needs a filled `{line}:` line')

    def test_domain_ids_run_without_gaps_or_repeats(self):
        for ids in (('BR-1', 'BR-3'), ('BR-1', 'BR-1'), ('BR-2',)):
            with self.subTest(ids=ids):
                self.setUp()
                self.append('docs/domain.md', ''.join(f'- {rule} — A rule.\n' for rule in ids))
                self.assert_finding('BR ids must run 1, 2, 3')

    def test_examples_inside_comments_are_not_rules(self):
        self.append('docs/domain.md', '<!--\n- BR-7 — An example only.\n- SA-3 — Example — none — none\n-->\n')
        self.assertEqual(self.run_check(), (0, {'findings': []}))

    def test_sensitive_areas_are_listed_or_exactly_none(self):
        self.replace('docs/domain.md', '- none', '')
        self.assert_finding('Sensitive areas must list SA-n lines')
        self.setUp()
        self.append('docs/domain.md', '- SA-1 — Payroll — salaries — a wrong amount is paid\n')
        self.assert_finding('Sensitive areas must list SA-n lines')

    def test_spec_fields_take_only_defined_values(self):
        for change, fragment in (({'status': 'Done'}, 'spec Status must be one of'),
                                 ({'self_check': 'maybe'}, 'Self-check must be pending or done'),
                                 ({'area': 'SA-9'}, 'Sensitive area must be none or SA-n ids')):
            with self.subTest(change=change):
                self.setUp()
                self.plan()
                self.spec(**change)
                self.assert_finding(fragment)
        self.setUp()
        self.plan()
        self.spec()
        self.replace('specs/active/0001-request-leave.md', 'Mode: lite', 'Mode: lite | strict')
        self.assert_finding('spec Mode must be lite or strict')

    def test_an_approved_spec_has_passed_its_self_check(self):
        self.spec(status='Approved', self_check='pending')
        self.assert_finding('a spec past Draft needs `Self-check: done`')

    def test_shipped_lives_only_in_done(self):
        self.plan()
        self.spec(folder='active', status='Shipped')
        self.assert_finding('a spec is Shipped exactly when it is in specs/done/')
        self.setUp()
        self.plan()
        self.spec(folder='done', status='In progress')
        self.assert_finding('a spec is Shipped exactly when it is in specs/done/')

    def test_work_starts_only_after_the_plan_is_approved(self):
        self.spec()
        self.assert_finding('needs its Plan file with `Status: Approved`')
        self.setUp()
        self.plan(status='Awaiting approval', approver='—')
        self.spec()
        self.assert_finding('needs its Plan file with `Status: Approved`')

    def test_plan_approval_is_recorded_with_name_and_date(self):
        self.plan(approver='—')
        self.assert_finding('an Approved plan needs `Approved by / on: <name>, <YYYY-MM-DD>`')
        self.setUp()
        self.plan(status='Awaiting approval', approver='Ayşe, 2026-11-09')
        self.assert_finding('a plan awaiting approval keeps `Approved by / on: —`')
        self.setUp()
        self.plan(status='Ready')
        self.assert_finding('plan Status must be one of')

    def test_triage_rows_use_the_defined_severities_and_verdicts(self):
        self.plan(rows='| Rounding is wrong | Severe | real | abc1234 | |')
        self.assert_finding('unknown severity or verdict')
        self.setUp()
        self.plan(rows='| Rounding is wrong | High | fixed | abc1234 | |')
        self.assert_finding('unknown severity or verdict')

    def test_shipping_needs_every_verdict_and_every_fix(self):
        for row in ('| Rounding is wrong | High |  |  | |', '| Rounding is wrong | High | real |  | |'):
            with self.subTest(row=row):
                self.setUp()
                self.plan(rows=row)
                self.spec(folder='done', status='Shipped')
                self.assert_finding("a Shipped spec's plan has a finding without a verdict")

    def test_shipped_spec_cannot_use_an_external_plan(self):
        self.spec(folder='done', status='Shipped')
        with tempfile.TemporaryDirectory() as outside:
            plan = Path(outside) / '0001-plan.md'
            plan.write_text(PLAN.format(status='Approved', approver='Ayşe, 2026-11-09', rows=''), encoding='utf-8')
            self.replace('specs/done/0001-request-leave.md', 'specs/plans/0001-plan.md', plan.as_posix())
            self.assert_finding('Plan must point to a local Markdown file directly in specs/plans/')

    def test_spec_cannot_use_a_plan_from_another_project_folder(self):
        self.spec()
        self.write('docs/0001-plan.md', PLAN.format(status='Approved', approver='Ayşe, 2026-11-09', rows=''))
        self.replace('specs/active/0001-request-leave.md', 'specs/plans/0001-plan.md', 'docs/0001-plan.md')
        self.assert_finding('Plan must point to a local Markdown file directly in specs/plans/')

    def test_spec_cannot_use_a_plan_symlink(self):
        self.spec()
        with tempfile.TemporaryDirectory() as outside:
            plan = Path(outside) / '0001-plan.md'
            plan.write_text(PLAN.format(status='Approved', approver='Ayşe, 2026-11-09', rows=''), encoding='utf-8')
            try:
                (self.root / 'specs/plans/0001-plan.md').symlink_to(plan)
            except (OSError, NotImplementedError):
                self.skipTest('symlinks unavailable')
            self.assert_finding('Plan must point to a local Markdown file directly in specs/plans/')

    def test_a_shipped_spec_requires_its_local_plan_approval(self):
        self.spec(folder='done', status='Shipped')
        self.plan(approver='—')
        self.assert_finding('an Approved plan needs `Approved by / on: <name>, <YYYY-MM-DD>`')

    def test_shipped_spec_cannot_leave_an_investigation_open(self):
        self.spec(folder='done', status='Shipped')
        self.plan(rows='| Rounding is wrong | High | investigate | | reproduce it |')
        self.assert_finding('a Shipped spec cannot have a finding still marked investigate')
        self.replace('specs/plans/0001-plan.md', '| investigate | | reproduce it |', '| real | abc1234 | reproduced and fixed |')
        self.assertEqual(self.run_check(), (0, {'findings': []}))

    def test_spec_numbers_are_not_reused(self):
        self.plan()
        self.spec(folder='done', status='Shipped')
        self.write('specs/active/0001-other.md', SPEC.format(status='Draft', area='none', self_check='pending'))
        self.assert_finding('spec number 0001 is also used by specs/')

    def test_decisions_have_a_status_an_index_row_and_a_real_successor(self):
        self.write('docs/decisions/0001-integer-cents.md', DECISION.format(number='0001', status='Superseded by 0002'))
        reasons = '\n'.join(self.reasons())
        self.assertIn('superseding record 0002 does not exist', reasons)
        self.assertIn('decision has no row in docs/decisions/README.md', reasons)
        self.setUp()
        self.write('docs/decisions/0001-integer-cents.md', DECISION.format(number='0001', status='Done'))
        self.assert_finding('decision Status must be Proposed, Accepted or Superseded by NNNN')

    def test_a_missing_folder_cannot_be_checked(self):
        result = subprocess.run([sys.executable, str(CHECK), str(self.root / 'absent')], capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('Cannot check the workspace', result.stderr)

    def test_the_skills_run_the_check_before_the_report_and_the_ship_gate(self):
        for name in ('project-start', 'feature-verify', 'new-feature'):
            text = (ROOT / f'core/skills/{name}/SKILL.md').read_text(encoding='utf-8')
            self.assertIn("workspace check", text, name)
            self.assertIn('`python <Brain>/core/scripts/workspace.py <project>`', text, name)

    def test_the_check_writes_nothing(self):
        before = {path: path.read_bytes() for path in self.root.rglob('*') if path.is_file()}
        self.run_check()
        after = {path: path.read_bytes() for path in self.root.rglob('*') if path.is_file()}
        self.assertEqual(before, after)


if __name__ == '__main__':
    unittest.main()
