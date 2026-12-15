import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github/workflows/checks.yml'
SHA_PIN = re.compile(r'^[^@]+@[0-9a-f]{40}$')


def load_workflow():
    data = yaml.safe_load(WORKFLOW.read_text(encoding='utf-8'))
    if True in data and 'on' not in data:
        data['on'] = data.pop(True)
    return data


class CIWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = load_workflow()
        self.jobs = self.workflow['jobs']

    def test_permissions_are_read_only(self):
        self.assertEqual(self.workflow.get('permissions'), {'contents': 'read'})

    def test_every_action_is_sha_pinned(self):
        uses = []
        for job_name, job in self.jobs.items():
            for step in job.get('steps', []):
                if 'uses' in step:
                    uses.append((job_name, step['uses']))
                    self.assertRegex(step['uses'], SHA_PIN, f'{job_name}: {step["uses"]} is not 40-hex SHA-pinned')
        self.assertGreaterEqual(len(uses), 4)

    def test_push_triggers_do_not_ignore_markdown_or_skip_release_tags(self):
        push = self.workflow['on']['push']
        self.assertIn('main', push.get('branches', []))
        self.assertIn('v*', push.get('tags', []))
        self.assertNotIn('paths-ignore', push)
        self.assertNotIn('paths', push)

    def test_linux_and_platforms_run_all_core_checks_and_parallel_runner(self):
        required_commands = (
            'core/scripts/setup.py detect',
            'core/scripts/cli.py --version',
            'core/scripts/config.py examples/vault.toml',
            'core/scripts/config.py examples/vault/brain.toml --machines examples/machines.toml',
            'core/scripts/links.py .',
            'core/scripts/demo.py',
            '--live-staleness',
            'tests/run_parallel.py',
            'pip wheel --no-deps',
            '/evals/',
            'import core.scripts.',
            'setup scaffold --example --apply',
        )
        for job_name in ('linux', 'platforms', 'platforms-py314'):
            self.assertIn(job_name, self.jobs)
            steps = self.jobs[job_name].get('steps', [])
            runs = '\n'.join(step.get('run', '') for step in steps)
            for command in required_commands:
                self.assertIn(command, runs, f'{job_name} missing {command}')

            # Pre-pip zero-dep check must run BEFORE installing requirements.txt
            zero_dep_idx = next(i for i, s in enumerate(steps) if 'core/scripts/setup.py detect' in s.get('run', ''))
            pip_idx = next(i for i, s in enumerate(steps) if 'pip install -r requirements.txt' in s.get('run', ''))
            self.assertLess(zero_dep_idx, pip_idx, f'{job_name}: zero-dep step must run before pip install')

    def test_setup_python_uses_pip_cache_and_platforms_timeout_has_headroom(self):
        for job_name in ('linux', 'platforms', 'platforms-py314'):
            setup_steps = [
                step for step in self.jobs[job_name].get('steps', [])
                if step.get('uses', '').startswith('actions/setup-python@')
            ]
            self.assertEqual(len(setup_steps), 1, job_name)
            self.assertEqual(setup_steps[0].get('with', {}).get('cache'), 'pip', job_name)
        self.assertGreaterEqual(self.jobs['platforms']['timeout-minutes'], 8)
        self.assertGreaterEqual(self.jobs['platforms-py314']['timeout-minutes'], 8)

    def test_platforms_matrix_covers_windows_and_macos_with_py312_and_py314(self):
        base_entries = {(item['os'], str(item['python'])) for item in self.jobs['platforms']['strategy']['matrix']['include']}
        self.assertEqual(base_entries, {('windows-latest', '3.12'), ('macos-15-intel', '3.12')})
        latest_entries = {(item['os'], str(item['python'])) for item in self.jobs['platforms-py314']['strategy']['matrix']['include']}
        self.assertEqual(latest_entries, {('windows-latest', '3.14'), ('macos-15-intel', '3.14')})

    def test_dependent_jobs_respect_cancellation_and_change_detection_avoids_sigpipe(self):
        for job_name in ('platforms', 'platforms-py314'):
            condition = self.jobs[job_name].get('if', '')
            self.assertIn('!cancelled()', condition, job_name)
            self.assertNotIn('always()', condition, job_name)
        changes = next(step for step in self.jobs['linux']['steps'] if step.get('id') == 'changes')
        self.assertEqual(set(changes.get('env', {})), {'EVENT_NAME', 'REF', 'BEFORE', 'SHA'})
        run = changes['run']
        self.assertNotIn('${{', run)
        self.assertNotIn('^docs/', run)
        self.assertNotRegex(run, r'git\s+diff[^\n]*\|\s*grep')


if __name__ == '__main__':
    unittest.main()
