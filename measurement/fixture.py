"""Build the Shelf measurement fixture in an isolated sandbox and apply scripted changes to it.

No model or network calls. The sandbox is a new directory outside the product checkout holding an
independent Git repository, a copy of the fixture vault and a configuration that maps the repository.
"""
import argparse
import datetime
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
PRODUCT = HERE.parent
SCRIPTS = PRODUCT / 'core/scripts'
if str(PRODUCT) not in sys.path:
    sys.path.insert(0, str(PRODUCT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
from core.scripts._common import configure_utf8_stdio  # noqa: E402
COMPILED = ('Shelf - Overview.md', 'Shelf - Checkout flow.md', 'Shelf - Returns and fees.md')
NOTE_IDS = {'overview': COMPILED[0], 'checkout': COMPILED[1], 'returns': COMPILED[2]}
SCENARIO = ['checked out 978-1 due day 15', 'returned 978-1 fee 125 cents', 'refused: member m3 is not active']


def run(command, cwd=None, env=None):
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    if result.returncode:
        raise RuntimeError(f'Command failed: {" ".join(map(str, command))}\n{result.stderr.strip()}\n{result.stdout.strip()}')
    return result.stdout


class Repo:
    """Git with fixture-only identity; no signing, hooks or line-ending conversion, no global settings."""

    def __init__(self, path, hooks):
        self.path = path
        self.env = dict(os.environ, GIT_OPTIONAL_LOCKS='0')
        for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR'):
            self.env.pop(key, None)
        self.prefix = ['git', '-c', 'user.name=Brain Fixture', '-c', 'user.email=fixture@example.invalid',
                       '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false', '-c', f'core.hooksPath={hooks}']

    def git(self, *args):
        return run([*self.prefix, '-C', str(self.path), *args], env=self.env)

    def commit(self, message, *paths):
        self.git('add', '--', *paths) if paths else self.git('add', '--all')
        self.git('commit', '--quiet', '-m', message)

    def head(self):
        return self.git('rev-parse', 'HEAD').strip()

    def edit(self, relative, old, new):
        path = self.path / relative
        text = path.read_bytes().decode('utf-8')
        if old not in text:
            raise RuntimeError(f'{relative} does not contain the expected text: {old!r}')
        path.write_bytes(text.replace(old, new, 1).encode('utf-8'))

    def write(self, relative, text):
        path = self.path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))


def copy_tree_lf(source, destination):
    """Copy files with LF line endings so scripted edits behave the same on every platform."""
    for path in sorted(source.rglob('*')):
        relative = path.relative_to(source)
        if '__pycache__' in relative.parts:
            continue
        if path.is_symlink():
            raise ValueError('fixture sources must not be symlinks')
        target = destination / relative
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes().replace(b'\r\n', b'\n'))


def _clear_readonly_git_objects(repo_path):
    git_dir = Path(repo_path) / '.git'
    if git_dir.is_dir():
        for item in git_dir.rglob('*'):
            if item.is_file():
                os.chmod(item, stat.S_IWRITE | stat.S_IREAD)


def set_baseline(vault, commit, date):
    for name in COMPILED:
        note = vault / 'projects/shelf/compiled' / name
        _, header, body = note.read_bytes().decode('utf-8').split('---', 2)
        fields = yaml.safe_load(header)
        fields.update(source_commit=commit, verified_on=date)
        note.write_bytes(('---\n' + yaml.safe_dump(fields, sort_keys=False) + '---' + body).encode('utf-8'))


def _validate_destination(destination):
    destination = Path(destination)
    if os.path.lexists(destination):
        raise ValueError('destination already exists; choose a new directory')
    root = destination.resolve()
    if root.is_relative_to(PRODUCT):
        raise ValueError('choose a destination outside the product checkout')
    return root


def build(destination, *, check_scenario=True):
    root = _validate_destination(destination)
    repo_dir = root / 'repos/shelf'
    repo_dir.mkdir(parents=True)
    copy_tree_lf(HERE / 'repo', repo_dir)
    hooks = root / '.empty-hooks'
    hooks.mkdir()
    repo = Repo(repo_dir, hooks)
    repo.git('init', '--quiet')
    repo.git('config', '--local', 'core.autocrlf', 'false')
    repo.commit('Fictional Shelf baseline')
    baseline = repo.head()
    _clear_readonly_git_objects(repo_dir)
    if check_scenario:
        scenario = run([sys.executable, '-B', '-m', 'shelf.cli'], cwd=repo_dir).splitlines()
        if scenario != SCENARIO:
            raise RuntimeError(f'scenario check failed: {scenario}')
    copy_tree_lf(HERE / 'vault', root / 'vault')
    shutil.copyfile(HERE / 'vault.toml', root / 'vault.toml')
    set_baseline(root / 'vault', baseline, datetime.datetime.now(datetime.timezone.utc).date().isoformat())
    compiled = root / 'vault/projects/shelf/compiled'
    return {
        'root': root,
        'repo': repo,
        'config': root / 'vault.toml',
        'machines': None,
        'baseline': baseline,
        'notes': {key: compiled / name for key, name in NOTE_IDS.items()},
    }


def clone_from_template(template_sandbox, destination):
    root = _validate_destination(destination)
    shutil.copytree(template_sandbox['root'], root)
    repo = Repo(root / 'repos/shelf', root / '.empty-hooks')
    compiled = root / 'vault/projects/shelf/compiled'
    return {
        'root': root,
        'repo': repo,
        'config': root / 'vault.toml',
        'machines': None,
        'baseline': template_sandbox['baseline'],
        'notes': {key: compiled / name for key, name in NOTE_IDS.items()},
    }


def _configure_v2(sandbox, *, declared_repos, mapped_repos):
    root = sandbox['root']
    vault = root / 'vault'
    v1_cfg = root / 'vault.toml'
    if v1_cfg.exists():
        v1_cfg.unlink()
    brain_lines = [
        'schema_version = 2',
        '',
        '[vault]',
        'name = "Shelf Vault"',
        'id = "shelf-vault"',
        '',
        '[preferences]',
        'reading_language = "en"',
        'reply_language = "en"',
        'time_zone = "UTC"',
        '',
    ]
    for rid in declared_repos:
        brain_lines.extend([f'[repos.{rid}]', f'description = "{rid}"', ''])
    brain_path = vault / 'brain.toml'
    brain_path.write_bytes('\n'.join(brain_lines).encode('utf-8'))

    machines_lines = [
        'schema_version = 1',
        '',
        '[workspace]',
        'project_root = "repos"',
        '',
    ]
    for rid, rel_path in mapped_repos.items():
        machines_lines.extend([f'[repos.{rid}]', f'path = {json.dumps(rel_path)}', ''])
    machines_path = root / 'machines.toml'
    machines_path.write_bytes('\n'.join(machines_lines).encode('utf-8'))
    sandbox['config'] = brain_path
    sandbox['machines'] = machines_path


def _rewrite_note_frontmatter(note_path, updater):
    _, header, body = note_path.read_bytes().decode('utf-8').split('---', 2)
    fields = yaml.safe_load(header)
    updater(fields)
    note_path.write_bytes(('---\n' + yaml.safe_dump(fields, sort_keys=False) + '---' + body).encode('utf-8'))


def add_outside_file(sandbox):
    repo = sandbox['repo']
    repo.write('docs/release-checklist.md', '# Release checklist\n\nTag after the scenario passes.\n')
    repo.commit('Add release checklist')


def edit_readme(sandbox):
    repo = sandbox['repo']
    repo.edit('README.md', 'It keeps books, members and loans in memory.', 'It keeps its books, members and loans in memory only.')
    repo.commit('Reword README')


def format_only(sandbox):
    repo = sandbox['repo']
    repo.edit('shelf/loans.py',
              "        raise LendingError(f'member {member_id} already holds {settings.MAX_ACTIVE_LOANS} books')",
              "        raise LendingError(\n            f'member {member_id} already holds {settings.MAX_ACTIVE_LOANS} books'\n        )")
    repo.commit('Wrap a long line')


def _limit_change(sandbox):
    sandbox['repo'].edit('shelf/loans.py', 'active_loans(member_id)) >= settings.MAX_ACTIVE_LOANS',
                         'active_loans(member_id)) > settings.MAX_ACTIVE_LOANS')


def limit_change_committed(sandbox):
    _limit_change(sandbox)
    sandbox['repo'].commit('Allow one more loan than the limit')


def limit_change_unstaged(sandbox):
    _limit_change(sandbox)


def limit_change_staged(sandbox):
    _limit_change(sandbox)
    sandbox['repo'].git('add', '--', 'shelf/loans.py')


def new_module_untracked(sandbox):
    sandbox['repo'].write('shelf/audit.py', 'def record(event):\n    return event\n')


def revert_change(sandbox):
    limit_change_committed(sandbox)
    sandbox['repo'].git('revert', '--no-edit', 'HEAD')


def move_fees(sandbox):
    repo = sandbox['repo']
    repo.git('mv', 'shelf/fees.py', 'shelf/penalties.py')
    repo.edit('shelf/returns.py', 'from . import catalog, fees, loans', 'from . import catalog, loans, penalties')
    repo.edit('shelf/returns.py', 'fees.late_fee_cents', 'penalties.late_fee_cents')
    repo.commit('Rename fees module to penalties')


def delete_fees(sandbox):
    repo = sandbox['repo']
    repo.git('rm', '--quiet', 'shelf/fees.py')
    repo.edit('shelf/returns.py', 'from . import catalog, fees, loans', 'from . import catalog, loans')
    repo.edit('shelf/returns.py', 'fee = fees.late_fee_cents(loan.due_day, day)', 'fee = 0')
    repo.commit('Stop charging late fees')


def setting_loan_days(sandbox):
    sandbox['repo'].edit('settings.py', 'LOAN_DAYS = 14', 'LOAN_DAYS = 21')
    sandbox['repo'].commit('Lengthen loans to 21 days')


def setting_fee_rate(sandbox):
    sandbox['repo'].edit('settings.py', 'LATE_FEE_CENTS_PER_DAY = 25', 'LATE_FEE_CENTS_PER_DAY = 50')
    sandbox['repo'].commit('Double the daily late fee')


def _rewrite_baseline(sandbox, commit):
    set_baseline(sandbox['root'] / 'vault', commit, datetime.datetime.now(datetime.timezone.utc).date().isoformat())


def baseline_missing(sandbox):
    _rewrite_baseline(sandbox, 'a' * 40)


def _make_writable_and_retry(function, path, error):
    """Git object files are read-only; Windows refuses to delete them until the flag is cleared."""
    os.chmod(path, stat.S_IWRITE)
    function(path)


def repo_missing(sandbox):
    shutil.rmtree(sandbox['repo'].path, onexc=_make_writable_and_retry)


def baseline_not_ancestor(sandbox):
    repo = sandbox['repo']
    original = repo.git('symbolic-ref', '--short', 'HEAD').strip()
    repo.git('checkout', '--quiet', '-b', 'side')
    repo.write('side.txt', 'a commit that main does not contain\n')
    repo.commit('Side branch commit')
    side = repo.head()
    repo.git('checkout', '--quiet', original)
    _rewrite_baseline(sandbox, side)


def v2_brain_and_machines(sandbox):
    _configure_v2(sandbox, declared_repos=('shelf',), mapped_repos={'shelf': 'shelf'})
    edit_readme(sandbox)


def v2_cross_repo_sources(sandbox):
    root = sandbox['root']
    billing_dir = root / 'repos/billing'
    billing_dir.mkdir(parents=True)
    billing = Repo(billing_dir, root / '.empty-hooks')
    billing.git('init', '--quiet')
    billing.git('config', '--local', 'core.autocrlf', 'false')
    billing.write('gateway.py', 'FEE_CURRENCY = "USD"\n')
    billing.commit('Initial billing gateway')
    billing_base = billing.head()
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    _configure_v2(sandbox, declared_repos=('shelf', 'billing'), mapped_repos={'shelf': 'shelf', 'billing': 'billing'})

    for key in ('overview', 'returns'):
        def _to_multi(fields):
            shelf_paths = fields.pop('source_paths')
            shelf_commit = fields.pop('source_commit')
            verified = fields.pop('verified_on') or today
            fields.pop('repo', None)
            fields['sources'] = [
                {'repo': 'shelf', 'paths': shelf_paths, 'commit': shelf_commit, 'verified_on': verified},
                {'repo': 'billing', 'paths': ['gateway.py'], 'commit': billing_base, 'verified_on': verified},
            ]

        _rewrite_note_frontmatter(sandbox['notes'][key], _to_multi)

    billing.write('gateway.py', 'FEE_CURRENCY = "EUR"\n')
    billing.commit('Switch billing currency to EUR')


def directory_scope_with_pycache(sandbox):
    repo = sandbox['repo']
    repo.write('.gitignore', '__pycache__/\n.pytest_cache/\n')
    repo.commit('Ignore Python bytecode and pytest caches')
    pycache = repo.path / 'shelf/__pycache__'
    pycache.mkdir(parents=True, exist_ok=True)
    (pycache / 'loans.cpython-312.pyc').write_bytes(b'\xcb\r\r\nbytecode')
    pytest_cache = repo.path / 'shelf/.pytest_cache'
    pytest_cache.mkdir(parents=True, exist_ok=True)
    (pytest_cache / 'README.md').write_bytes(b'pytest cache\n')


def v2_git_mv_rename(sandbox):
    _configure_v2(sandbox, declared_repos=('shelf',), mapped_repos={'shelf': 'shelf'})
    repo = sandbox['repo']
    repo.git('mv', 'shelf/members.py', 'shelf/patron_registry.py')
    repo.commit('Rename members module to patron_registry')


def v2_unmapped_secondary_machine(sandbox):
    _configure_v2(sandbox, declared_repos=('shelf', 'audit-log'), mapped_repos={'shelf': 'shelf'})
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    fake_audit_sha = 'b' * 40

    def _overview_multi(fields):
        shelf_paths = fields.pop('source_paths')
        shelf_commit = fields.pop('source_commit')
        verified = fields.pop('verified_on') or today
        fields.pop('repo', None)
        fields['sources'] = [
            {'repo': 'shelf', 'paths': shelf_paths, 'commit': shelf_commit, 'verified_on': verified},
            {'repo': 'audit-log', 'paths': ['audit.py'], 'commit': fake_audit_sha, 'verified_on': verified},
        ]

    def _returns_unmapped(fields):
        fields['repo'] = 'audit-log'
        fields['source_paths'] = ['audit.py']
        fields['source_commit'] = fake_audit_sha

    _rewrite_note_frontmatter(sandbox['notes']['overview'], _overview_multi)
    _rewrite_note_frontmatter(sandbox['notes']['returns'], _returns_unmapped)


CHANGES = {function.__name__: function for function in (
    add_outside_file, edit_readme, format_only, limit_change_committed, limit_change_unstaged,
    limit_change_staged, new_module_untracked, revert_change, move_fees, delete_fees, setting_loan_days,
    setting_fee_rate, baseline_missing, repo_missing, baseline_not_ancestor,
    v2_brain_and_machines, v2_cross_repo_sources, directory_scope_with_pycache,
    v2_git_mv_rename, v2_unmapped_secondary_machine)}


def load_cases():
    return json.loads((HERE / 'cases.json').read_text(encoding='utf-8'))


def build_case(destination, case_id, *, template=None):
    cases = {case['id']: case for case in load_cases()['cases']}
    if case_id not in cases:
        raise ValueError(f'unknown case {case_id}')
    sandbox = clone_from_template(template, destination) if template is not None else build(destination)
    CHANGES[cases[case_id]['change']](sandbox)
    return sandbox


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description='Create the isolated Shelf fixture, optionally with one case applied')
    parser.add_argument('destination', type=Path)
    parser.add_argument('--case', help='apply this case id from cases.json after the baseline commit')
    args = parser.parse_args(argv)
    try:
        sandbox = build_case(args.destination, args.case) if args.case else build(args.destination)
    except ValueError as error:
        print(f'Cannot create fixture: {error}', file=sys.stderr)
        return 2
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f'Fixture failed; any partial sandbox is preserved: {error}', file=sys.stderr)
        return 1
    payload = {
        'root': str(sandbox['root']),
        'repository': str(sandbox['repo'].path),
        'config': str(sandbox['config']),
        'source_commit': sandbox['baseline'],
        'case': args.case,
        'notes': {key: str(path) for key, path in sandbox['notes'].items()},
    }
    if sandbox.get('machines') is not None:
        payload['machines'] = str(sandbox['machines'])
    print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
