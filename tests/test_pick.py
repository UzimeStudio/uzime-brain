import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PICK = ROOT / 'core/scripts/pick.py'
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _platform import skip_without_symlinks  # noqa: E402
sys.path.insert(0, str(ROOT / 'core/scripts'))
from config import load_config, load_machines  # noqa: E402


class PickerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.projects = self.base / 'projects'
        self.projects.mkdir()
        self.app = self.make_repo(self.projects / 'My App!', 'package.json', 'README.md')
        self.nested = self.make_repo(self.projects / 'org/Tool_Two', 'pyproject.toml')
        (self.projects / 'plain-folder').mkdir()
        (self.projects / 'notes.txt').write_text('x', encoding='utf-8')
        self.make_repo(self.projects / 'node_modules/dep')
        self.make_repo(self.projects / '.hidden')
        self.make_repo(self.projects / 'My App!/inside')
        self.vault = self.base / 'vault'
        self.vault.mkdir()
        self.config = self.vault / 'vault.toml'
        self.config.write_text('''# my notes
schema_version = 1

[workspace]
project_root = "../projects"

[preferences]
reading_language = "en"
reply_language = "en"
time_zone = "UTC"

[repos]
''', encoding='utf-8')

    def make_repo(self, path, *files):
        path.mkdir(parents=True)
        subprocess.run(['git', 'init', '--quiet', str(path)], check=True)
        for name in files:
            (path / name).write_text('x', encoding='utf-8')
        return path.resolve()

    def run_pick(self, *args):
        return subprocess.run([sys.executable, '-B', str(PICK), *map(str, args)], cwd=self.base, capture_output=True, text=True)

    def listing(self, *extra):
        result = self.run_pick('list', self.config, *extra)
        return result, (json.loads(result.stdout) if result.stdout else None)

    def digest(self):
        return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(self.base.rglob('*')) if p.is_file() and '.git' not in p.parts}

    def test_list_finds_repositories_with_safe_unique_ids_and_hints(self):
        before = self.digest()
        result, report = self.listing()
        self.assertEqual(result.returncode, 0, result.stderr)
        found = {item['folder']: item for item in report['candidates']}
        self.assertEqual(sorted(found), ['My App!', 'Tool_Two'])
        self.assertEqual(found['My App!']['suggested_id'], 'my-app')
        self.assertEqual(found['Tool_Two']['suggested_id'], 'tool-two')
        self.assertEqual(found['My App!']['found'], ['package.json', 'README.md'])
        self.assertEqual(found['Tool_Two']['found'], ['pyproject.toml'])
        self.assertEqual(self.digest(), before)

    def test_depth_one_skips_nested_and_never_lists_repos_inside_repos_hidden_or_vendor(self):
        _, report = self.listing('--depth', '1')
        self.assertEqual([item['folder'] for item in report['candidates']], ['My App!'])
        _, deep = self.listing('--depth', '4')
        folders = [item['folder'] for item in deep['candidates']]
        for hidden in ('dep', '.hidden', 'inside'):
            self.assertNotIn(hidden, folders)

    @skip_without_symlinks
    def test_symlinked_folders_are_not_followed(self):
        outside = self.make_repo(self.base / 'elsewhere/repo')
        (self.projects / 'link').symlink_to(outside)
        _, report = self.listing()
        self.assertNotIn('link', [item['folder'] for item in report['candidates']])

    def test_already_mapped_repository_is_marked_and_ids_do_not_collide(self):
        self.config.write_text(self.config.read_text(encoding='utf-8') + '[repos.tool-two]\npath = "org/Tool_Two"\n', encoding='utf-8')
        self.make_repo(self.projects / 'Tool Two')
        _, report = self.listing()
        found = {item['path']: item for item in report['candidates']}
        self.assertEqual(found[str(self.nested)]['already_mapped_as'], 'tool-two')
        ids = [item['suggested_id'] for item in report['candidates']]
        self.assertEqual(len(ids), len(set(ids)))
        other = [item for item in report['candidates'] if item['folder'] == 'Tool Two'][0]
        self.assertEqual(other['suggested_id'], 'tool-two-2')

    def test_missing_project_root_is_an_error(self):
        self.config.write_text(self.config.read_text(encoding='utf-8').replace('../projects', '../nowhere'), encoding='utf-8')
        self.assertEqual(self.listing()[0].returncode, 2)

    def test_map_dry_run_shows_the_entry_and_writes_nothing(self):
        before = self.digest()
        result = self.run_pick('map', self.config, '--id', 'my-app', '--path', self.app)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertFalse(report['applied'])
        self.assertEqual(report['would_append'], '[repos.my-app]\npath = "My App!"')
        self.assertEqual(self.digest(), before)

    def test_apply_appends_only_and_the_config_resolves(self):
        original = self.config.read_bytes()
        self.assertEqual(self.run_pick('map', self.config, '--id', 'my-app', '--path', self.app, '--apply').returncode, 0)
        self.assertTrue(self.config.read_bytes().startswith(original))
        self.assertIn(b'# my notes', self.config.read_bytes())
        self.assertEqual(load_config(self.config)['repos']['my-app'], self.app)
        self.assertEqual(self.run_pick('map', self.config, '--id', 'tool', '--path', self.nested, '--apply').returncode, 0)
        self.assertEqual(sorted(load_config(self.config)['repos']), ['my-app', 'tool'])

    def test_repository_outside_the_root_gets_an_absolute_path_and_missing_newline_is_added(self):
        outside = self.make_repo(self.base / 'elsewhere/lib')
        self.config.write_bytes(self.config.read_bytes().rstrip(b'\r\n'))
        result = self.run_pick('map', self.config, '--id', 'lib', '--path', outside, '--apply')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(load_config(self.config)['repos']['lib'], outside)
        self.assertIn(json.dumps(str(outside)).encode(), self.config.read_bytes())

    def test_refusals_leave_the_config_untouched(self):
        self.assertEqual(self.run_pick('map', self.config, '--id', 'my-app', '--path', self.app, '--apply').returncode, 0)
        before = self.config.read_bytes()
        plain = self.projects / 'plain-folder'
        (self.app / 'src').mkdir()
        cases = {
            'duplicate id': ['--id', 'my-app', '--path', self.nested],
            'same repo twice': ['--id', 'other', '--path', self.app],
            'not a git repo': ['--id', 'plain', '--path', plain],
            'subfolder of a repo': ['--id', 'sub', '--path', self.app / 'src'],
            'missing path': ['--id', 'gone', '--path', self.projects / 'gone'],
            'bad id': ['--id', 'Bad Id', '--path', self.nested],
        }
        for name, args in cases.items():
            with self.subTest(name=name):
                result = self.run_pick('map', self.config, *args, '--apply')
                self.assertEqual(result.returncode, 2, name + result.stdout)
                self.assertEqual(self.config.read_bytes(), before)
        duplicate = self.run_pick('map', self.config, '--id', 'my-app', '--path', self.nested, '--apply')
        self.assertIn('already mapped', duplicate.stderr)

    def test_a_config_that_does_not_resolve_afterwards_is_restored(self):
        original = self.config.read_bytes()
        runner = self.base / 'run.py'
        runner.write_text(f'''import sys
sys.path.insert(0, {str(ROOT / "core/scripts")!r})
import pick
real = pick.load_config
calls = []
def fake(path):
    calls.append(1)
    if len(calls) > 1:
        raise ValueError("cannot resolve")
    return real(path)
pick.load_config = fake
sys.exit(pick.main())
''', encoding='utf-8')
        result = subprocess.run([sys.executable, '-B', str(runner), 'map', str(self.config), '--id', 'my-app', '--path', str(self.app), '--apply'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.config.read_bytes(), original)

    def test_v2_map_auto_discovers_default_machines_declares_in_brain_toml_and_rolls_back_both(self):
        fake_home = self.base / 'fake-home'
        fake_home.mkdir()
        env = dict(os.environ, HOME=str(fake_home), USERPROFILE=str(fake_home))
        env.pop('UZIME_BRAIN_MACHINES', None)

        brain = self.vault / 'brain.toml'
        brain.write_text(
            'schema_version = 2\n\n[vault]\nname = "Studio"\nid = "studio-main"\n\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n\n'
            '[repos.existing]\ndescription = "Already declared"\n',
            encoding='utf-8',
        )
        default_machines = fake_home / '.config/uzime-brain/machines.toml'

        # 1) Dry run without --machines writes nothing and does NOT create ~/.config/uzime-brain
        dry = subprocess.run(
            [sys.executable, '-B', str(PICK), 'map', str(brain), '--id', 'my-app', '--path', str(self.app)],
            cwd=self.base, capture_output=True, text=True, env=env,
        )
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_payload = json.loads(dry.stdout)
        self.assertFalse(dry_payload['applied'])
        self.assertEqual(Path(dry_payload['machines']), default_machines.resolve())
        self.assertIn('default_vault =', dry_payload['would_append'])
        self.assertIn('[vaults.studio-main]', dry_payload['would_append'])
        self.assertEqual(dry_payload['would_append_brain'], '[repos.my-app]')
        self.assertFalse((fake_home / '.config').exists())

        # 2) --apply creates ~/.config/uzime-brain/machines.toml with default_vault + vaults.studio-main AND appends [repos.my-app] to brain.toml
        applied = subprocess.run(
            [sys.executable, '-B', str(PICK), 'map', str(brain), '--id', 'my-app', '--path', str(self.app), '--apply'],
            cwd=self.base, capture_output=True, text=True, env=env,
        )
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertTrue(default_machines.is_file())
        m_info = load_machines(default_machines)
        self.assertEqual(m_info['default_vault'], self.vault)
        self.assertEqual(m_info['vault_paths']['studio-main'], self.vault)
        cfg = load_config(brain, machines_path=default_machines)
        self.assertEqual(cfg['repos']['my-app'], self.app)
        self.assertIn('my-app', cfg['declared_repos'])

        # 3) Mapping a repo already declared in brain.toml leaves brain.toml untouched
        brain_bytes = brain.read_bytes()
        existing_res = subprocess.run(
            [sys.executable, '-B', str(PICK), 'map', str(brain), '--id', 'existing', '--path', str(self.nested), '--apply'],
            cwd=self.base, capture_output=True, text=True, env=env,
        )
        self.assertEqual(existing_res.returncode, 0, existing_res.stderr)
        self.assertEqual(brain.read_bytes(), brain_bytes)
        self.assertEqual(load_config(brain, machines_path=default_machines)['repos']['existing'], self.nested)

        # 4) UZIME_BRAIN_MACHINES env var overrides default path
        env_machines = self.base / 'env-dir/machines.toml'
        env_custom = dict(env, UZIME_BRAIN_MACHINES=str(env_machines))
        third_repo = self.make_repo(self.projects / 'Şahin Ödeme')
        env_res = subprocess.run(
            [sys.executable, '-B', str(PICK), 'map', str(brain), '--id', 'sahin-odeme', '--path', str(third_repo), '--apply'],
            cwd=self.base, capture_output=True, text=True, env=env_custom,
        )
        self.assertEqual(env_res.returncode, 0, env_res.stderr)
        self.assertTrue(env_machines.is_file())
        self.assertIn('sahin-odeme', load_config(brain, machines_path=env_machines)['declared_repos'])

        # 5) Rollback restores BOTH brain.toml and machines.toml when reload validation fails
        fourth_repo = self.make_repo(self.projects / 'fourth')
        before_b = brain.read_bytes()
        before_m = default_machines.read_bytes()
        runner = self.base / 'rollback_v2.py'
        runner.write_text(
            f'import sys\nsys.path.insert(0, {str(ROOT / "core/scripts")!r})\nimport pick\n'
            'real = pick.load_config\ncalls = []\n'
            'def fake(path, *, machines_path=None):\n'
            '    calls.append(machines_path)\n'
            '    if len(calls) >= 3:\n'
            '        raise ValueError("simulated reload failure")\n'
            '    return real(path, machines_path=machines_path)\n'
            'pick.load_config = fake\nsys.exit(pick.main())\n',
            encoding='utf-8',
        )
        failed = subprocess.run(
            [sys.executable, '-B', str(runner), 'map', str(brain), '--id', 'fourth', '--path', str(fourth_repo), '--apply'],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(failed.returncode, 2)
        self.assertEqual(brain.read_bytes(), before_b)
        self.assertEqual(default_machines.read_bytes(), before_m)

        # 6) Junctioned ~/.config/uzime-brain refused without writing outside
        if os.name == 'nt':
            import _winapi

            junc_home = self.base / 'junc-home'
            (junc_home / '.config').mkdir(parents=True)
            outside_dir = self.base / 'outside-machines'
            outside_dir.mkdir()
            junc_target = junc_home / '.config/uzime-brain'
            _winapi.CreateJunction(str(outside_dir), str(junc_target))
            self.addCleanup(lambda: os.rmdir(junc_target) if os.path.lexists(junc_target) else None)
            junc_env = dict(os.environ, HOME=str(junc_home), USERPROFILE=str(junc_home))
            junc_env.pop('UZIME_BRAIN_MACHINES', None)
            refused = subprocess.run(
                [sys.executable, '-B', str(PICK), 'map', str(brain), '--id', 'fourth', '--path', str(fourth_repo), '--apply'],
                capture_output=True, text=True, env=junc_env,
            )
            self.assertEqual(refused.returncode, 2)
            self.assertIn('symbolic link', refused.stderr)
            self.assertEqual(list(outside_dir.iterdir()), [])

    def test_uzime_brain_machines_empty_disables_default_and_worktree_resolve_and_bom(self):
        fake_home = self.base / 'fake-home-empty'
        default_machines = fake_home / '.config/uzime-brain/machines.toml'
        default_machines.parent.mkdir(parents=True)
        default_machines.write_text(
            f'schema_version = 1\n[repos.my-app]\npath = {json.dumps(self.app.as_posix())}\n',
            encoding='utf-8',
        )
        brain = self.vault / 'brain.toml'
        brain.write_bytes(
            b'\xef\xbb\xbf'
            + (
                'schema_version = 2\n\n[vault]\nname = "Studio"\nid = "studio-main"\n\n'
                '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n'
            ).encode('utf-8')
        )
        # 1) UZIME_BRAIN_MACHINES="" must NOT fall back to ~/.config/uzime-brain/machines.toml
        disabled_env = dict(os.environ, HOME=str(fake_home), USERPROFILE=str(fake_home), UZIME_BRAIN_MACHINES='')
        refused_empty = subprocess.run(
            [sys.executable, '-B', str(PICK), 'map', str(brain), '--id', 'extra', '--path', str(self.app)],
            cwd=self.base, capture_output=True, text=True, env=disabled_env,
        )
        self.assertEqual(refused_empty.returncode, 2)
        self.assertIn('UZIME_BRAIN_MACHINES', refused_empty.stderr)

        # 2) Explicit --machines with BOM machines.toml & BOM brain.toml succeeds and strips BOM on rewrite
        bom_machines = self.base / 'bom-machines.toml'
        bom_machines.write_bytes(b'\xef\xbb\xbfschema_version = 1\n')
        mapped = subprocess.run(
            [sys.executable, '-B', str(PICK), 'map', str(brain), '--machines', str(bom_machines), '--id', 'my-app', '--path', str(self.app), '--apply'],
            cwd=self.base, capture_output=True, text=True, env=disabled_env,
        )
        self.assertEqual(mapped.returncode, 0, mapped.stderr)
        self.assertFalse(bom_machines.read_bytes().startswith(b'\xef\xbb\xbf'))
        self.assertFalse(brain.read_bytes().startswith(b'\xef\xbb\xbf'))
        self.assertEqual(load_config(brain, machines_path=bom_machines)['repos']['my-app'], self.app)

        # 3) pick.py resolve inside a linked git worktree of a mapped repo resolves cleanly
        mapped_nested = subprocess.run(
            [sys.executable, '-B', str(PICK), 'map', str(brain), '--machines', str(bom_machines), '--id', 'tool-two', '--path', str(self.nested), '--apply'],
            cwd=self.base, capture_output=True, text=True, env=disabled_env,
        )
        self.assertEqual(mapped_nested.returncode, 0, mapped_nested.stderr)
        subprocess.run(
            ['git', '-C', str(self.nested), '-c', 'user.name=T', '-c', 'user.email=t@e.invalid', 'add', '-A'],
            check=True, capture_output=True,
        )
        subprocess.run(
            ['git', '-C', str(self.nested), '-c', 'user.name=T', '-c', 'user.email=t@e.invalid', 'commit', '-m', 'init'],
            check=True, capture_output=True,
        )
        wt = self.base / 'tool-worktree'
        subprocess.run(['git', '-C', str(self.nested), 'worktree', 'add', '--quiet', '-b', 'wt-br', str(wt)], check=True, capture_output=True)
        (wt / 'sub').mkdir()
        wt_res = subprocess.run(
            [sys.executable, '-B', str(PICK), 'resolve', str(brain), '--machines', str(bom_machines), '--cwd', str(wt / 'sub')],
            cwd=self.base, capture_output=True, text=True,
        )
        self.assertEqual(wt_res.returncode, 0, wt_res.stderr)
        wt_payload = json.loads(wt_res.stdout)
        self.assertEqual(wt_payload['id'], 'tool-two')
        self.assertEqual(wt_payload['relative'], 'sub')

    def test_resolve_cwd_emits_raw_utf8_for_turkish_repository_paths(self):
        fake_home = self.base / 'turkish-home'
        fake_home.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith('UZIME_BRAIN_')}
        env.update(
            {
                'HOME': str(fake_home),
                'USERPROFILE': str(fake_home),
                'PYTHONUTF8': '0',
                'PYTHONIOENCODING': 'cp1252',
            }
        )
        turkish_repo = self.make_repo(self.projects / 'Çağrı-Şirket-İğne')
        turkish_sub = turkish_repo / 'alt-klasör'
        turkish_sub.mkdir()

        mapped = subprocess.run(
            [sys.executable, '-B', str(PICK), 'map', str(self.config), '--id', 'cagri-sirket', '--path', str(turkish_repo), '--apply'],
            cwd=self.base, env=env, capture_output=True, text=True, encoding='utf-8',
        )
        self.assertEqual(mapped.returncode, 0, mapped.stderr)

        resolved = subprocess.run(
            [sys.executable, '-B', str(PICK), 'resolve', str(self.config), '--cwd', str(turkish_sub)],
            cwd=self.base, env=env, capture_output=True, text=True, encoding='utf-8',
        )
        self.assertEqual(resolved.returncode, 0, resolved.stderr)
        self.assertIn('Çağrı-Şirket-İğne', resolved.stdout)
        self.assertIn('alt-klasör', resolved.stdout)
        payload = json.loads(resolved.stdout)
        self.assertEqual(payload['id'], 'cagri-sirket')
        self.assertEqual(Path(payload['path']), turkish_repo)
        self.assertEqual(Path(payload['cwd']), turkish_sub)
        self.assertEqual(payload['relative'], 'alt-klasör')


if __name__ == '__main__':
    unittest.main()
