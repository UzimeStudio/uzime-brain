import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / 'core/scripts/setup.py'
INSTALL = ROOT / 'core/scripts/install.py'
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _platform import skip_without_symlinks  # noqa: E402
sys.path.insert(0, str(ROOT / 'core/scripts'))
from config import load_config  # noqa: E402

ANSWERS = ['--name', 'Ada Lovelace', '--reading-language', 'en', '--reply-language', 'tr', '--time-zone', 'Europe/Istanbul',
           '--project-root', '~/Projects']


class SetupBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.vault = self.base / 'vault'
        self.vault.mkdir()

    def run_setup(self, *args):
        return subprocess.run([sys.executable, '-B', str(SETUP), *map(str, args)], cwd=self.base, capture_output=True, text=True)

    def run_install(self, *args):
        return subprocess.run([sys.executable, '-B', str(INSTALL), *map(str, args)], capture_output=True, text=True)


class InitTests(SetupBase):
    def init(self, *extra, answers=None):
        return self.run_setup('init', '--vault', self.vault, *(answers or ANSWERS), *extra)

    def test_dry_run_shows_the_draft_and_writes_nothing(self):
        result = self.init('--preference', 'Short answers')
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertFalse(report['applied'])
        self.assertEqual(sorted(report['draft']), ['Me.local.md', 'vault.toml'])
        self.assertEqual(list(self.vault.iterdir()), [])
        self.assertIn('no translated copy is kept', report['translation'])

    def test_apply_writes_a_valid_configuration_and_identity(self):
        result = self.init('--preference', 'Short answers', '--preference', 'Ask before refactoring', '--apply')
        self.assertEqual(result.returncode, 0, result.stderr)
        config = load_config(self.vault / 'vault.toml')
        self.assertEqual(config['preferences'], {'reading_language': 'en', 'reply_language': 'tr', 'time_zone': 'Europe/Istanbul'})
        self.assertEqual(config['project_root'], Path('~/Projects').expanduser().resolve())
        self.assertEqual(config['repos'], {})
        identity = (self.vault / 'Me.local.md').read_text(encoding='utf-8')
        for line in ('- Name: Ada Lovelace', '- Reading language: en', '- Reply language: tr', '- Time zone: Europe/Istanbul',
                     '- Working preferences:\n  - Short answers\n  - Ask before refactoring\n'):
            self.assertIn(line, identity)
        self.assertEqual(sorted(path.name for path in self.vault.iterdir()), ['Me.local.md', 'vault.toml'])

    def test_no_preferences_leaves_the_template_line(self):
        self.assertEqual(self.init('--apply').returncode, 0)
        identity = (self.vault / 'Me.local.md').read_text(encoding='utf-8')
        self.assertIn('- Working preferences:\n\n', identity)
        self.assertNotIn('  - ', identity)
        self.assertIn('Keep secrets', identity)

    def test_hostile_values_cannot_break_the_toml(self):
        answers = ['--name', 'Ada "Q" \\ Lovelace', '--reading-language', 'en', '--reply-language', 'en',
                   '--time-zone', 'UTC', '--project-root', 'C:\\Users\\ada\\My "Projects"']
        self.assertEqual(self.init('--apply', answers=answers).returncode, 0)
        parsed = tomllib.loads((self.vault / 'vault.toml').read_text(encoding='utf-8'))
        self.assertEqual(parsed['workspace']['project_root'], 'C:\\Users\\ada\\My "Projects"')
        self.assertEqual(list(parsed), ['schema_version', 'workspace', 'preferences', 'repos'])
        self.assertIn('- Name: Ada "Q" \\ Lovelace', (self.vault / 'Me.local.md').read_text(encoding='utf-8'))

    def test_existing_files_are_never_overwritten(self):
        for name in ('vault.toml', 'Me.local.md'):
            with self.subTest(name=name):
                for path in self.vault.iterdir():
                    path.unlink()
                (self.vault / name).write_text('mine\n', encoding='utf-8')
                result = self.init('--apply')
                self.assertEqual(result.returncode, 2)
                self.assertIn('never overwritten', result.stderr)
                self.assertEqual([p.name for p in self.vault.iterdir()], [name])
                self.assertEqual((self.vault / name).read_text(encoding='utf-8'), 'mine\n')

    def test_invalid_answers_are_refused_without_writing(self):
        bad = {
            'multi-line name': ['--name', 'Ada\nLovelace'],
            'empty name': ['--name', ' '],
            'bad language': ['--reply-language', 'turkish language'],
            'bad language start': ['--reading-language', '1en'],
            'empty root': ['--project-root', ''],
            'multi-line time zone': ['--time-zone', 'UTC\nx = 1'],
        }
        for name, override in bad.items():
            with self.subTest(name=name):
                answers = dict(zip(ANSWERS[::2], ANSWERS[1::2]))
                answers.update(dict(zip(override[::2], override[1::2])))
                flat = [item for pair in answers.items() for item in pair]
                self.assertEqual(self.init('--apply', answers=flat).returncode, 2, name)
                self.assertEqual(list(self.vault.iterdir()), [], name)
        self.assertEqual(self.run_setup('init', '--vault', self.base / 'nowhere', *ANSWERS).returncode, 2)

    def test_multiline_preference_is_refused(self):
        self.assertEqual(self.init('--preference', 'a\nb', '--apply').returncode, 2)
        self.assertEqual(list(self.vault.iterdir()), [])

    def test_failure_after_writing_removes_what_was_written(self):
        runner = self.base / 'run.py'
        runner.write_text(f'''import sys
sys.path.insert(0, {str(ROOT / "core/scripts")!r})
import setup
real = setup.load_config
calls = []
def fake(path):
    calls.append(1)
    if len(calls) > 1:
        raise ValueError("cannot resolve")
    return real(path)
setup.load_config = fake
sys.argv = ["setup.py", "init", "--vault", {str(self.vault)!r}, *{ANSWERS!r}, "--apply"]
sys.exit(setup.main())
''', encoding='utf-8')
        result = subprocess.run([sys.executable, '-B', str(runner)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(list(self.vault.iterdir()), [])

    def _isolated_env(self, machines_path=None):
        home = self.base / 'isolated-home'
        home.mkdir(exist_ok=True)
        machines = machines_path if machines_path is not None else (home / '.config/uzime-brain/machines.toml')
        env = dict(
            os.environ,
            HOME=str(home),
            USERPROFILE=str(home),
            UZIME_BRAIN_MACHINES=str(machines),
        )
        for key in ('UZIME_BRAIN_VAULT', 'UZIME_BRAIN_CONFIG', 'CODEX_HOME', 'XDG_CONFIG_HOME'):
            env.pop(key, None)
        return env

    def _run_setup_isolated(self, *args, env=None):
        return subprocess.run(
            [sys.executable, '-B', str(SETUP), *map(str, args)],
            cwd=self.base,
            env=env or self._isolated_env(),
            capture_output=True,
            text=True,
            encoding='utf-8',
        )

    def _make_dir_link_or_skip(self, target_dir: Path, link_path: Path):
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(target_dir), str(link_path))
            self.addCleanup(lambda p=link_path: os.rmdir(p) if os.path.lexists(p) and p.is_junction() else None)
        else:
            try:
                link_path.symlink_to(target_dir, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest('symbolic links are not available here')

    def test_init_v2_creates_missing_vault_directory_on_apply_and_reports_create_folder(self):
        new_vault = self.base / 'independent/nested/v2-vault'
        machines = self.base / 'local-cfg/uzime-brain/machines.toml'
        env = self._isolated_env(machines)
        v2_args = [
            'init', '--format', 'v2', '--vault', new_vault, '--vault-name', 'Portable Brain',
            '--machines', machines, *ANSWERS, '--preference', 'Concise notes',
        ]

        dry = self._run_setup_isolated(*v2_args, env=env)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_report = json.loads(dry.stdout)
        self.assertFalse(dry_report['applied'])
        self.assertEqual(dry_report['format'], 'v2')
        self.assertIs(dry_report['create_folder'], True)
        self.assertFalse(new_vault.exists())
        self.assertFalse(new_vault.parent.exists())
        self.assertFalse(machines.exists())

        applied = self._run_setup_isolated(*v2_args, '--apply', env=env)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        apply_report = json.loads(applied.stdout)
        self.assertTrue(apply_report['applied'])
        self.assertEqual(apply_report['format'], 'v2')
        self.assertIs(apply_report['create_folder'], True)
        self.assertTrue(new_vault.is_dir())
        self.assertTrue((new_vault / 'brain.toml').is_file())
        self.assertTrue((new_vault / 'Me.local.md').is_file())
        self.assertTrue((new_vault / 'Projects.base').is_file())
        self.assertTrue(machines.is_file())

        cfg = load_config(new_vault / 'brain.toml', machines_path=machines)
        self.assertEqual(cfg['schema_version'], 2)
        self.assertEqual(cfg['vault'], {'name': 'Portable Brain', 'id': 'portable-brain'})
        self.assertEqual(cfg['preferences'], {'reading_language': 'en', 'reply_language': 'tr', 'time_zone': 'Europe/Istanbul'})

        # Existing directory reports create_folder: False on both dry-run and --apply
        existing_vault = self.base / 'existing-v2-vault'
        existing_vault.mkdir()
        machines_existing = self.base / 'local-cfg-2/machines.toml'
        env_existing = self._isolated_env(machines_existing)
        ex_args = ['init', '--format', 'v2', '--vault', existing_vault, '--machines', machines_existing, *ANSWERS]

        ex_dry = self._run_setup_isolated(*ex_args, env=env_existing)
        self.assertEqual(ex_dry.returncode, 0, ex_dry.stderr)
        self.assertIs(json.loads(ex_dry.stdout)['create_folder'], False)

        ex_app = self._run_setup_isolated(*ex_args, '--apply', env=env_existing)
        self.assertEqual(ex_app.returncode, 0, ex_app.stderr)
        self.assertIs(json.loads(ex_app.stdout)['create_folder'], False)

        # v1 still rejects a non-existent vault directory
        v1_missing = self._run_setup_isolated('init', '--format', 'v1', '--vault', self.base / 'v1-missing', *ANSWERS, env=env)
        self.assertEqual(v1_missing.returncode, 2)

    def test_init_v2_refuses_link_or_file_ancestors_and_rolls_back_created_dirs_on_failure(self):
        env = self._isolated_env()

        # 1. Symlinked / junctioned parent directory is refused on both dry-run and --apply
        outside = self.base / 'outside-dir'
        outside.mkdir()
        link_parent = self.base / 'linked-parent'
        self._make_dir_link_or_skip(outside, link_parent)
        for extra in ((), ('--apply',)):
            res = self._run_setup_isolated('init', '--format', 'v2', '--vault', link_parent / 'sub/new-vault', *ANSWERS, *extra, env=env)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertEqual(json.loads(res.stderr)['status'], 'refused')
            self.assertEqual(list(outside.iterdir()), [])

        # 2. Broken link / junction at the target vault path itself is refused
        vanishing_target = self.base / 'vanishing-target'
        vanishing_target.mkdir()
        broken_vault = self.base / 'broken-vault'
        self._make_dir_link_or_skip(vanishing_target, broken_vault)
        vanishing_target.rmdir()
        for extra in ((), ('--apply',)):
            res_broken = self._run_setup_isolated('init', '--format', 'v2', '--vault', broken_vault, *ANSWERS, *extra, env=env)
            self.assertEqual(res_broken.returncode, 1, res_broken.stdout + res_broken.stderr)
            self.assertEqual(json.loads(res_broken.stderr)['status'], 'refused')

        # 3. Existing file at --vault or as an ancestor of --vault is refused on dry-run and --apply
        blocker = self.base / 'blocker-file.txt'
        blocker.write_text('not a dir\n', encoding='utf-8')
        for bad_vault in (blocker, blocker / 'child-vault', blocker / 'deep/child-vault'):
            for extra in ((), ('--apply',)):
                res_file = self._run_setup_isolated('init', '--format', 'v2', '--vault', bad_vault, *ANSWERS, *extra, env=env)
                self.assertNotEqual(res_file.returncode, 0, f'{bad_vault} {extra}')
        self.assertEqual(blocker.read_text(encoding='utf-8'), 'not a dir\n')

        # 4. Failure during --apply rolls back written files AND newly created vault/machines directories
        rb_parent = self.base / 'rb-tree'
        rb_vault = rb_parent / 'deep/v2-vault'
        rb_machines = self.base / 'rb-cfg/nested/machines.toml'
        runner = self.base / 'run_v2_rb.py'
        runner.write_text(f'''import sys
sys.path.insert(0, {str(ROOT / "core/scripts")!r})
import setup
real = setup.load_config
calls = []
def fake(*a, **kw):
    calls.append(1)
    if len(calls) > 1:
        raise ValueError("simulated post-write failure")
    return real(*a, **kw)
setup.load_config = fake
sys.argv = ["setup.py", "init", "--format", "v2", "--vault", {str(rb_vault)!r}, "--machines", {str(rb_machines)!r}, *{ANSWERS!r}, "--apply"]
sys.exit(setup.main())
''', encoding='utf-8')
        rb_res = subprocess.run([sys.executable, '-B', str(runner)], env=self._isolated_env(rb_machines), capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(rb_res.returncode, 2, rb_res.stderr)
        self.assertIn('simulated post-write failure', rb_res.stderr)
        self.assertFalse(rb_vault.exists())
        self.assertFalse(rb_parent.exists())
        self.assertFalse(rb_machines.exists())
        self.assertFalse((self.base / 'rb-cfg').exists())

    def test_init_v2_me_local_renders_v2_instructions_without_vault_toml_and_preserves_v1(self):
        v2_vault = self.base / 'clean-v2-vault'
        v2_vault.mkdir()
        v2_machines = self.base / 'v2-cfg/machines.toml'
        env = self._isolated_env(v2_machines)
        v2_args = [
            'init', '--format', 'v2', '--vault', v2_vault, '--machines', v2_machines,
            *ANSWERS, '--preference', 'Short answers',
        ]

        dry = self._run_setup_isolated(*v2_args, env=env)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        draft_me = json.loads(dry.stdout)['draft']['Me.local.md']

        applied = self._run_setup_isolated(*v2_args, '--apply', env=env)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        written_me = (v2_vault / 'Me.local.md').read_text(encoding='utf-8')
        self.assertEqual(draft_me, written_me)

        for expected in (
            '- Name: Ada Lovelace',
            '- Reading language: en',
            '- Reply language: tr',
            '- Time zone: Europe/Istanbul',
            '- Working preferences:\n  - Short answers\n',
            'Me.local.md',
            'brain.toml',
            'machines.toml',
            '[preferences]',
            'Keep them equal',
            'Keep secrets',
        ):
            self.assertIn(expected, written_me)
        self.assertNotIn('vault.toml', written_me)
        self.assertNotIn('vault/Me.local.md', written_me)

        cfg_check = subprocess.run(
            [sys.executable, '-B', str(ROOT / 'core/scripts/config.py'), str(v2_vault), '--machines', str(v2_machines)],
            env=env, capture_output=True, text=True, encoding='utf-8',
        )
        self.assertEqual(cfg_check.returncode, 0, cfg_check.stderr)
        self.assertNotIn('warnings', json.loads(cfg_check.stdout))

        # v1 init preserves vault/Me.local.md and vault/vault.toml wording
        v1_res = self._run_setup_isolated('init', '--format', 'v1', '--vault', self.vault, *ANSWERS, '--apply', env=env)
        self.assertEqual(v1_res.returncode, 0, v1_res.stderr)
        v1_me = (self.vault / 'Me.local.md').read_text(encoding='utf-8')
        self.assertIn('vault/vault.toml', v1_me)
        self.assertIn('vault/Me.local.md', v1_me)

    def test_init_v2_refuses_machines_path_inside_vault(self):
        env = self._isolated_env()
        existing_v2 = self.base / 'portable-existing-v2'
        existing_v2.mkdir()
        new_v2 = self.base / 'portable-new-v2'

        for target_vault, existed_before in ((existing_v2, True), (new_v2, False)):
            for bad_machines in (
                target_vault,
                target_vault / 'machines.toml',
                target_vault / 'brain.toml',
                target_vault / 'nested/machines.toml',
            ):
                for extra in ((), ('--apply',)):
                    with self.subTest(vault=target_vault.name, machines=str(bad_machines.relative_to(self.base)), extra=extra):
                        res = self._run_setup_isolated(
                            'init', '--format', 'v2', '--vault', target_vault, '--machines', bad_machines, *ANSWERS, *extra, env=env,
                        )
                        self.assertEqual(res.returncode, 1, f'stdout={res.stdout!r} stderr={res.stderr!r}')
                        payload = json.loads(res.stderr)
                        self.assertEqual(payload['status'], 'refused')
                        self.assertIn('machines.toml', payload['reason'])
                        self.assertIn('outside', payload['reason'])
                        if existed_before:
                            self.assertEqual(list(target_vault.iterdir()), [])
                        else:
                            self.assertFalse(target_vault.exists())


class SpecTests(SetupBase):
    def setUp(self):
        super().setUp()
        self.home = self.base / 'home'
        (self.home / '.claude/skills').mkdir(parents=True)
        (self.home / '.agents/skills').mkdir(parents=True)
        self.settings = self.home / '.claude/settings.json'
        self.spec = self.base / 'install.toml'

    def test_attribution_spec_previews_as_a_json_change_and_installs_nothing(self):
        self.settings.write_text('{"model": "x"}\n', encoding='utf-8')
        result = self.run_setup('attribution', '--target', f'claude={self.settings}', '--output', self.spec)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.settings.read_text(encoding='utf-8'), '{"model": "x"}\n')
        plan = json.loads(self.run_install('plan', self.spec).stdout)
        step = plan['steps'][0]
        self.assertEqual((step['id'], step['action']), ('claude-attribution-claude', 'set_json'))
        self.assertEqual([c['path'] for c in step['changes']], ['attribution.commit', 'attribution.pr'])
        self.assertTrue(all(c['to'] == '' for c in step['changes']))

    @skip_without_symlinks
    def test_skills_spec_links_every_skill_then_rolls_back(self):
        folders = ['--folder', f'claude={self.home / ".claude/skills"}', '--folder', f'codex={self.home / ".agents/skills"}']
        self.assertEqual(self.run_setup('skills', *folders, '--output', self.spec).returncode, 0)
        plan = json.loads(self.run_install('plan', self.spec).stdout)
        names = sorted(path.name for path in (ROOT / 'core/skills').iterdir() if (path / 'SKILL.md').is_file())
        self.assertEqual(len(plan['steps']), 2 * len(names))
        self.assertTrue(all(step['action'] == 'create_link' for step in plan['steps']))
        state = self.base / 'state'
        self.assertEqual(self.run_install('apply', self.spec, '--state', state, '--plan-hash', plan['plan_hash']).returncode, 0)
        for name in names:
            self.assertEqual((self.home / '.claude/skills' / name).resolve(), (ROOT / 'core/skills' / name).resolve())
            self.assertTrue((self.home / '.agents/skills' / name / 'SKILL.md').is_file())
        self.assertEqual(self.run_install('rollback', '--state', state).returncode, 0)
        self.assertEqual(list((self.home / '.claude/skills').iterdir()), [])

    @skip_without_symlinks
    def test_agents_spec_links_the_reviewer_file_then_rolls_back(self):
        agents = self.home / '.claude/agents'
        agents.mkdir(parents=True)
        result = self.run_setup('agents', '--folder', f'claude={agents}', '--output', self.spec)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['agents'], ['brain-reviewer'])
        plan = json.loads(self.run_install('plan', self.spec).stdout)
        self.assertEqual([(step['id'], step['action']) for step in plan['steps']], [('agent-brain-reviewer-claude', 'create_link')])
        state = self.base / 'state'
        self.assertEqual(self.run_install('apply', self.spec, '--state', state, '--plan-hash', plan['plan_hash']).returncode, 0)
        self.assertEqual((agents / 'brain-reviewer.md').resolve(), (ROOT / 'core/agents/brain-reviewer.md').resolve())
        self.assertEqual(self.run_install('rollback', '--state', state).returncode, 0)
        self.assertEqual(list(agents.iterdir()), [])

    def test_agents_spec_asks_for_the_missing_agents_folder_to_be_created(self):
        result = self.run_setup('agents', '--folder', f'claude={self.home / ".claude/agents"}', '--output', self.spec)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('create_folder = true', self.spec.read_text(encoding='utf-8'))

    def test_process_skills_are_linked_together_or_not_at_all(self):
        folder = f'claude={self.home / ".claude/skills"}'
        partial = self.run_setup('skills', '--skill', 'build-feature', '--folder', folder, '--output', self.base / 'partial.toml')
        self.assertEqual(partial.returncode, 2)
        self.assertIn('process skills', partial.stderr)
        family = ['build-feature', 'brain-review', 'fix-bug']
        args = [arg for name in family for arg in ('--skill', name)]
        self.assertEqual(self.run_setup('skills', *args, '--folder', folder, '--output', self.base / 'all.toml').returncode, 0)

    def test_agents_spec_refuses_a_relative_folder_and_an_existing_output(self):
        self.spec.write_text('taken', encoding='utf-8')
        for args in (['agents', '--folder', 'claude=agents', '--output', self.base / 'new.toml'],
                     ['agents', '--folder', f'claude={self.home}', '--output', self.spec]):
            self.assertEqual(self.run_setup(*args).returncode, 2, args)
        self.assertEqual(self.spec.read_text(encoding='utf-8'), 'taken')

    def test_skill_choice_and_refusals(self):
        folder = f'claude={self.home / ".claude/skills"}'
        self.assertEqual(self.run_setup('skills', '--skill', 'add-project', '--folder', folder, '--output', self.spec).returncode, 0)
        self.assertEqual(len(json.loads(self.run_install('plan', self.spec).stdout)['steps']), 1)
        other = self.base / 'other.toml'
        cases = {
            'unknown skill': ['skills', '--skill', 'nope', '--folder', folder, '--output', other],
            'relative folder': ['skills', '--folder', 'claude=skills', '--output', other],
            'duplicate label': ['skills', '--folder', folder, '--folder', f'claude={self.home}', '--output', other],
            'no folder': ['skills', '--output', other],
            'attribution without target': ['attribution', '--output', other],
            'attribution relative': ['attribution', '--target', 'claude=settings.json', '--output', other],
            'existing spec': ['skills', '--folder', folder, '--output', self.spec],
        }
        for name, args in cases.items():
            with self.subTest(name=name):
                self.assertEqual(self.run_setup(*args).returncode, 2, name)
        self.assertFalse(other.exists())



class DetectTests(SetupBase):
    SECRET = 'SECRET-MEMORY-CONTENT-do-not-read'

    def setUp(self):
        super().setUp()
        self.home = self.base / 'home'
        self.home.mkdir()
        gitconfig = self.base / 'gitconfig'
        gitconfig.write_text('[user]\n\tname = Ada Lovelace\n\temail = ada@example.invalid\n', encoding='utf-8')
        self.env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home), GIT_CONFIG_GLOBAL=str(gitconfig),
                        LANG='tr_TR.UTF-8', TZ='Europe/Istanbul')
        for key in ('LC_ALL', 'LC_MESSAGES', 'LANGUAGE', 'CODEX_HOME', 'XDG_CONFIG_HOME'):
            self.env.pop(key, None)

    def detect(self, **overrides):
        env = {**self.env, **overrides}
        result = subprocess.run([sys.executable, '-B', str(SETUP), 'detect'], cwd=self.base, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout), result.stdout

    def make_repos(self, folder, count):
        for index in range(count):
            (self.home / folder / f'repo{index}' / '.git').mkdir(parents=True)

    def test_proposes_values_with_their_sources(self):
        report, _ = self.detect()
        self.assertEqual(report['identity']['name'], {'value': 'Ada Lovelace', 'source': 'git config --global user.name'})
        self.assertEqual(report['languages']['reading']['value'], 'tr')
        self.assertIn('LANG', report['languages']['reading']['source'])
        self.assertEqual(report['languages']['reply'], report['languages']['reading'])
        self.assertEqual(report['time_zone']['value'], 'Europe/Istanbul')
        self.assertTrue(report['checks']['python_ok'])
        self.assertTrue(report['checks']['requirements_importable'])

    def test_email_is_never_reported(self):
        _, raw = self.detect()
        self.assertNotIn('ada@example.invalid', raw)

    def test_missing_fields_are_listed_together(self):
        empty = self.base / 'empty-gitconfig'
        empty.write_text('', encoding='utf-8')
        report, _ = self.detect(GIT_CONFIG_GLOBAL=str(empty), LANG='C.UTF-8')
        self.assertIsNone(report['identity']['name'])
        self.assertIn('name', report['missing'])
        if sys.platform != 'win32':  # Windows falls back to the display language
            self.assertIsNone(report['languages']['reading'])
            self.assertIn('languages', report['missing'])
        self.assertEqual(report['time_zone']['value'], 'Europe/Istanbul')
        self.assertNotIn('time_zone', report['missing'])

    def test_project_folder_candidates_are_ranked_by_repository_count(self):
        self.make_repos('Projects', 3)
        self.make_repos('code', 1)
        (self.home / 'dev').mkdir()
        (self.home / 'Code').mkdir(exist_ok=True)  # the same folder as 'code' on a case-insensitive file system
        report, _ = self.detect()
        counts = [(Path(item['path']).name, item['repositories']) for item in report['project_root_candidates']
                  if Path(item['path']).parent == self.home]
        self.assertEqual(counts, [('Projects', 3), ('code', 1)])

    def test_two_names_for_one_folder_are_listed_once(self):
        self.make_repos('Projects', 2)
        try:
            os.symlink(self.home / 'Projects', self.home / 'projects')
        except (OSError, NotImplementedError):
            self.skipTest('symbolic links are not available here')
        report, _ = self.detect()
        names = [Path(item['path']).name for item in report['project_root_candidates'] if Path(item['path']).parent == self.home]
        self.assertEqual(names, ['Projects'])

    def test_agent_folders_are_reported_by_existence_only(self):
        (self.home / '.claude/skills').mkdir(parents=True)
        (self.home / '.claude/CLAUDE.md').write_text(self.SECRET, encoding='utf-8')
        (self.home / '.claude/settings.json').write_text('{"secret": "%s"}' % self.SECRET, encoding='utf-8')
        (self.home / '.codex').mkdir()
        (self.home / '.codex/AGENTS.override.md').write_text(self.SECRET, encoding='utf-8')
        (self.home / '.cursor/skills').mkdir(parents=True)
        (self.home / '.config/opencode/skills').mkdir(parents=True)
        (self.home / '.pi/agent/skills').mkdir(parents=True)
        report, raw = self.detect()
        self.assertNotIn(self.SECRET, raw)
        claude, codex = report['agents']['claude'], report['agents']['codex']
        self.assertTrue(claude['home']['exists'] and claude['skills_folder']['exists'] and claude['instruction_file']['exists'])
        self.assertTrue(codex['home']['exists'])
        self.assertTrue(codex['override_file']['exists'])
        self.assertFalse(codex['instruction_file']['exists'])
        self.assertTrue(report['agents']['cursor']['home']['exists'] and report['agents']['cursor']['skills_folder']['exists'])
        self.assertTrue(report['agents']['opencode']['home']['exists'] and report['agents']['opencode']['skills_folder']['exists'])
        self.assertTrue(report['agents']['pi']['home']['exists'] and report['agents']['pi']['skills_folder']['exists'])

    def test_xdg_config_home_moves_opencode_and_cursor_agents_spec_works(self):
        xdg = self.base / 'custom-xdg'
        (xdg / 'opencode').mkdir(parents=True)
        report, _ = self.detect(XDG_CONFIG_HOME=str(xdg))
        self.assertEqual(Path(report['agents']['opencode']['home']['path']), xdg / 'opencode')
        self.assertTrue(report['agents']['opencode']['home']['exists'])

        cursor_spec = self.base / 'cursor-agents.toml'
        res = self.run_setup('agents', '--client', 'cursor', '--mode', 'copy', '--folder', f'cursor={self.home / ".cursor/agents"}', '--output', cursor_spec)
        self.assertEqual(res.returncode, 0, res.stderr)
        parsed = tomllib.loads(cursor_spec.read_text(encoding='utf-8'))
        self.assertEqual(parsed['item'][0]['id'], 'agent-brain-reviewer-cursor')
        self.assertTrue(parsed['item'][0]['target'].endswith('brain-reviewer.md'))

        # Non-existent POSIX-style Git Bash HOME falls back to valid USERPROFILE on Windows
        (self.home / '.cursor').mkdir(parents=True)
        report_win, _ = self.detect(HOME='/c/nonexistent-gitbash-home', USERPROFILE=str(self.home))
        if os.name == 'nt':
            self.assertTrue(report_win['agents']['cursor']['home']['exists'])

    def test_empty_codex_override_does_not_count(self):
        (self.home / '.codex').mkdir()
        (self.home / '.codex/AGENTS.override.md').write_text('', encoding='utf-8')
        report, _ = self.detect()
        self.assertFalse(report['agents']['codex']['override_file']['exists'])

    def test_codex_home_variable_moves_the_codex_folder(self):
        elsewhere = self.base / 'elsewhere'
        elsewhere.mkdir()
        report, _ = self.detect(CODEX_HOME=str(elsewhere))
        self.assertEqual(Path(report['agents']['codex']['home']['path']), elsewhere)
        self.assertTrue(report['agents']['codex']['home']['exists'])

    def test_detect_writes_nothing(self):
        (self.home / '.claude').mkdir()
        before = sorted(str(path.relative_to(self.base)) for path in self.base.rglob('*'))
        vault = {path: path.read_bytes() for path in (ROOT / 'vault').rglob('*') if path.is_file()}
        self.detect()
        self.assertEqual(sorted(str(path.relative_to(self.base)) for path in self.base.rglob('*')), before)
        self.assertEqual({path: path.read_bytes() for path in (ROOT / 'vault').rglob('*') if path.is_file()}, vault)

    def test_language_and_time_zone_helpers(self):
        import setup
        none = lambda: None
        self.assertEqual(setup.detect_languages({'LANG': 'en_US.UTF-8'}, none)['value'], 'en')
        self.assertEqual(setup.detect_languages({'LC_ALL': 'de_DE', 'LANG': 'en_US'}, none)['value'], 'de')
        self.assertEqual(setup.detect_languages({'LANGUAGE': 'tr:en'}, none)['value'], 'tr')
        for value in ('C', 'C.UTF-8', 'POSIX', ''):
            self.assertIsNone(setup.detect_languages({'LANG': value}, none), value)
        zone = self.base / 'timezone'
        zone.write_text('Europe/Istanbul\n', encoding='utf-8')
        missing = str(self.base / 'no-localtime')
        self.assertEqual(setup.detect_time_zone({}, missing, str(zone))['value'], 'Europe/Istanbul')
        self.assertEqual(setup.detect_time_zone({'TZ': ':UTC'}, missing, str(zone))['value'], 'UTC')
        self.assertEqual(setup.detect_time_zone({'TZ': 'rm -rf /'}, missing, str(zone))['value'], 'Europe/Istanbul')
        zone.write_text('../../etc/passwd; x\n', encoding='utf-8')
        self.assertIsNone(setup.detect_time_zone({}, missing, str(zone)))

    def test_detect_wheel_mode_guards_site_packages_and_reports_configured_vault(self):
        import setup as setup_mod

        fake_lib = self.base / 'venv-lib'
        fake_site_packages = fake_lib / 'site-packages'
        (fake_site_packages / 'vault').mkdir(parents=True)
        (fake_site_packages / 'vault/vault.toml').write_text('should not leak\n', encoding='utf-8')
        (fake_lib / 'stray-repo/.git').mkdir(parents=True)

        env = {k: v for k, v in self.env.items() if not k.startswith('UZIME_BRAIN_')}
        report_unconf = setup_mod.detect(self.home, env, fake_site_packages)
        self.assertIsNone(report_unconf['configured_vault'])
        self.assertFalse(report_unconf['existing_files']['vault_toml']['exists'])
        self.assertIsNone(report_unconf['existing_files']['vault_toml']['path'])
        candidate_paths = [Path(item['path']).resolve() for item in report_unconf['project_root_candidates']]
        self.assertNotIn(fake_lib.resolve(), candidate_paths)

        # Configure a v2 vault in ~/.config/uzime-brain/machines.toml
        v2_vault = self.base / 'portable-v2'
        v2_vault.mkdir()
        machines_file = self.home / '.config/uzime-brain/machines.toml'
        init_res = self.run_setup(
            'init', '--vault', v2_vault, '--format', 'v2', '--vault-name', 'Wheel Vault',
            '--machines', machines_file, *ANSWERS[:8], '--apply',
        )
        self.assertEqual(init_res.returncode, 0, init_res.stderr)

        report_conf = setup_mod.detect(self.home, env, fake_site_packages)
        cv = report_conf['configured_vault']
        self.assertIsNotNone(cv)
        self.assertEqual(Path(cv['vault_root']).resolve(), v2_vault.resolve())
        self.assertEqual(Path(cv['config_path']).resolve(), (v2_vault / 'brain.toml').resolve())
        self.assertEqual(Path(cv['machines_path']).resolve(), machines_file.resolve())
        self.assertEqual(cv['schema_version'], 2)
        self.assertTrue(report_conf['existing_files']['brain_toml']['exists'])
        self.assertTrue(report_conf['existing_files']['identity']['exists'])


if __name__ == '__main__':
    unittest.main()
