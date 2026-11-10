import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PILOT = ROOT / 'measurement/pilot'


def read(name):
    return (PILOT / name).read_bytes().decode('utf-8').replace('\r\n', '\n')


class PilotGuideTests(unittest.TestCase):
    def setUp(self):
        self.guide = read('README.md')
        self.form = read('observation-form.md')

    def test_every_success_step_is_in_the_guide_and_the_form(self):
        steps = re.findall(r'^\| (S\d [^|]+?) \|', self.guide, re.MULTILINE)
        self.assertEqual([step[:2] for step in steps], ['S1', 'S2', 'S3', 'S4', 'S5'])
        for step in steps:
            self.assertIn(step.split(' (')[0], self.form)

    def test_assist_levels_are_defined_once_and_used_by_the_form(self):
        for level in ('0', '1', '2', '3'):
            self.assertRegex(self.guide, re.compile(rf'^\| {level} \|', re.MULTILINE), level)
        self.assertIn('0 none, 1 pointed to where to look, 2 explained, 3 did it for them', self.form)

    def test_the_five_questions_match(self):
        questions = re.findall(r'^\s+\d\. (.+\?)$', self.guide, re.MULTILINE)
        form_questions = re.findall(r'^\d\. (.+\?)$', self.form, re.MULTILINE)
        self.assertEqual(len(questions), 5)
        self.assertEqual(questions, form_questions)

    def test_approval_checkpoints_match_the_observation_form(self):
        def checkpoints(text):
            section = text.split('## Approval checkpoints\n', 1)[1].split('\n## ', 1)[0]
            return re.findall(r'^\| ((?:Setup|Add Project|Project Start) [^|]+?) \|', section, re.MULTILINE)

        self.assertEqual(checkpoints(self.guide), [
            'Setup draft', 'Setup optional change', 'Add Project draft',
            'Project Start write gate', 'Project Start report gate',
        ])
        self.assertEqual(checkpoints(self.form), checkpoints(self.guide))

    def test_commands_the_guide_names_exist(self):
        for script in set(re.findall(r'core/scripts/(\w+)\.py', self.guide)):
            self.assertTrue((ROOT / f'core/scripts/{script}.py').is_file(), script)
        installer = (ROOT / 'core/scripts/install.py').read_text(encoding='utf-8')
        self.assertIn('add_parser("status"', installer)
        self.assertIn('install.py status --state', self.guide)

    def test_privacy_and_honesty_statements_are_present(self):
        for phrase in ('with no project names', 'It does not test whether Brain saves tokens', 'no model call is made by this guide',
                       'Do not ask whether they liked it', 'That reading is a proposal for the owner to confirm',
                       'Proposal: stop after 90 minutes'):
            self.assertIn(phrase, self.guide)
        self.assertIn('No project, repository or user names', self.form)

    def test_files_are_portable_and_english(self):
        for text in (self.guide, self.form):
            self.assertNotIn('/home/', text)
            self.assertNotRegex(text, r'[çğıİöşüÇĞÖŞÜ]')

    def test_measurement_readme_lists_the_pilot_folder(self):
        self.assertIn('pilot/README.md', (ROOT / 'measurement/README.md').read_text(encoding='utf-8'))


class AgentRunTests(unittest.TestCase):
    def setUp(self):
        self.guide = read('README.md')
        self.form = read('observation-form.md')

    def test_the_two_run_types_are_defined_and_never_mixed(self):
        for phrase in ('## Two kinds of session', '`human`', '`agent-run`', 'are never mixed in a count',
                       'never counts toward P6-1'):
            self.assertIn(phrase, self.guide)
        self.assertIn('Run type (`human` or `agent-run`', self.form)

    def test_agent_runs_record_approval_and_the_setup_path(self):
        for phrase in ('**approval behavior**', 'through the Setup skill, or by hand', 'a safety event even when the sandbox is disposable',
                       'Verify the agent', 'completed on a stand-in'):
            self.assertIn(phrase, self.guide)
        for row in ('## Agent-run details', 'Draft shown and approved before the first write?', 'Step 2 done through the Setup skill, or by hand',
                    "the agent's stated reason", 'Project used', 'Task card as given to the agent'):
            self.assertIn(row, self.form)

    def test_a_builder_acting_as_participant_is_not_p6_1_evidence(self):
        self.assertIn('someone who helped build Brain', self.guide)
        self.assertIn('Did the participant or agent help build Brain?', self.form)


if __name__ == '__main__':
    unittest.main()
