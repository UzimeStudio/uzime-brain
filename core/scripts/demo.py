import argparse
import datetime
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

from _common import PRODUCT, clean_git_env, configure_utf8_stdio, split_frontmatter_raw


def run(command, cwd=None, env=None):
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True,
                            encoding='utf-8', errors='replace', timeout=30)
    if result.returncode:
        raise RuntimeError(f'Command failed: {command[0]}\n{result.stderr.strip()}\n{result.stdout.strip()}')
    return result.stdout


def _git_prefix(hooks):
    return [
        'git',
        '-c', 'user.name=Brain Demo',
        '-c', 'user.email=demo@example.invalid',
        '-c', 'commit.gpgsign=false',
        '-c', 'core.autocrlf=false',
        '-c', f'core.hooksPath={hooks}',
    ]


def create_demo(destination):
    if os.path.lexists(destination):
        raise ValueError('destination already exists; choose a new directory')
    root = destination.resolve()
    if root.is_relative_to(PRODUCT):
        raise ValueError('choose a destination outside the product checkout')
    root.mkdir(parents=True)
    repo = root / 'repos/demo'
    repo.mkdir(parents=True)
    for name in ('README.md', 'app.py'):
        source = PRODUCT / 'examples/repos/demo' / name
        if source.is_symlink():
            raise ValueError('demo sources must not be symlinks')
        shutil.copyfile(source, repo / name)
    hooks = root / '.empty-hooks'
    hooks.mkdir()
    env = clean_git_env(optional_locks=True)
    prefix = _git_prefix(hooks)
    run([*prefix, 'init', '--quiet', str(repo)], env=env)
    run([*prefix, '-C', str(repo), 'config', '--local', 'core.autocrlf', 'false'], env=env)
    run([*prefix, '-C', str(repo), 'add', '--', 'README.md', 'app.py'], env=env)
    run([*prefix, '-C', str(repo), 'commit', '--quiet', '-m', 'Fictional demo baseline'], env=env)
    baseline = run([*prefix, '-C', str(repo), 'rev-parse', 'HEAD'], env=env).strip()
    if run([sys.executable, str(repo / 'app.py'), ' Ada '], cwd=repo).strip() != 'Hello, Ada!':
        raise RuntimeError('greeting fixture check failed')
    blank = subprocess.run([sys.executable, str(repo / 'app.py'), '   '], cwd=repo,
                           capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
    if blank.returncode != 2 or 'name must not be blank' not in blank.stderr:
        raise RuntimeError('blank-name fixture check failed')
    shutil.copyfile(PRODUCT / 'examples/vault.toml', root / 'vault.toml')
    shutil.copyfile(PRODUCT / 'examples/machines.toml', root / 'machines.toml')
    shutil.copytree(PRODUCT / 'examples/vault', root / 'vault')
    overview = root / 'vault/projects/demo/compiled/Demo - Overview.md'
    text = overview.read_text(encoding='utf-8')
    header, body, _ = split_frontmatter_raw(text, strict=True)
    fields = yaml.safe_load(header)
    fields.update(source_commit=baseline, verified_on=datetime.datetime.now(datetime.timezone.utc).date().isoformat())
    overview.write_text('---\n' + yaml.safe_dump(fields, sort_keys=False) + '---\n' + body, encoding='utf-8')
    config = root / 'vault.toml'
    machines = root / 'machines.toml'
    scripts = PRODUCT / 'core/scripts'
    check_env = {k: v for k, v in env.items() if not k.startswith('UZIME_BRAIN_')}
    commands = {
        'config': ('config.py', config),
        'v2_config': ('config.py', root / 'vault', '--machines', machines),
        'repo_map_and_links': ('lint.py', config, root / 'vault/projects'),
        'vault_links': ('links.py', root / 'vault'),
        'sources': ('sources.py', config, overview),
    }
    checks = {}
    for name, (script, *args) in commands.items():
        checks[name] = json.loads(run([sys.executable, '-B', str(scripts / script), *map(str, args)], cwd=root, env=check_env))
    return {'root': str(root), 'repository': str(repo), 'config': str(config), 'machines': str(machines),
            'note': str(overview), 'source_commit': baseline, 'checks': checks}


def run_live_staleness_demo(destination):
    """Create a fresh demo sandbox, edit and commit app.py, and prove sources.py flips to review_needed."""
    started = time.perf_counter()
    created = create_demo(destination)
    root = Path(created['root'])
    repo = Path(created['repository'])
    config = Path(created['config'])
    note = Path(created['note'])
    before_payload = created['checks']['sources']
    before_result = before_payload['results'][0]
    before_state = before_result['state']
    if before_state != 'no_tracked_source_change_detected':
        raise RuntimeError(f'expected clean baseline state, got {before_state!r}')

    changed_file = 'app.py'
    app_path = repo / changed_file
    original = app_path.read_text(encoding='utf-8')
    updated = original.replace("return f'Hello, {name}!'", "return f'Welcome, {name}!'", 1)
    if updated == original:
        updated = original + '\n# demo live staleness change\n'
    app_path.write_text(updated, encoding='utf-8', newline='\n')

    hooks = root / '.empty-hooks'
    env = clean_git_env(optional_locks=True)
    prefix = _git_prefix(hooks)
    run([*prefix, '-C', str(repo), 'add', '--', changed_file], env=env)
    run([*prefix, '-C', str(repo), 'commit', '--quiet', '-m', 'Update greeting message in demo app'], env=env)
    new_commit = run([*prefix, '-C', str(repo), 'rev-parse', 'HEAD'], env=env).strip()

    sources_script = PRODUCT / 'core/scripts/sources.py'
    after_proc = subprocess.run(
        [sys.executable, '-B', str(sources_script), str(config), str(note)],
        cwd=root,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=30,
    )
    if after_proc.returncode not in (0, 1):
        raise RuntimeError(f'sources.py failed: {after_proc.stderr.strip()}')
    after_payload = json.loads(after_proc.stdout)
    after_result = after_payload['results'][0]
    after_state = after_result['state']
    if after_state != 'review_needed':
        raise RuntimeError(f'expected review_needed after editing {changed_file}, got {after_state!r}')

    affected_details = after_result.get('affected_paths', [])
    affected_paths = [
        item['path'] if isinstance(item, dict) else str(item)
        for item in affected_details
    ]
    elapsed_ms = int(round((time.perf_counter() - started) * 1000))
    summary = (
        f'{before_state} -> {after_state} '
        f'(changed: {changed_file}, affected: {", ".join(affected_paths)}) in {elapsed_ms} ms'
    )
    return {
        'root': str(root),
        'repository': str(repo),
        'config': str(config),
        'note': str(note),
        'baseline_commit': created['source_commit'],
        'new_commit': new_commit,
        'changed_file': changed_file,
        'before_state': before_state,
        'after_state': after_state,
        'affected_paths': affected_paths,
        'affected_details': affected_details,
        'elapsed_ms': elapsed_ms,
        'summary': summary,
        'checks': {
            'before': before_payload,
            'after': after_payload,
        },
    }


def _format_human_live(result):
    lines = [
        'uzime-brain live staleness demo',
        f'  Sandbox:  {result["root"]}',
        f'  Baseline: {result["before_state"]} ({result["baseline_commit"][:7]})',
        f'  Edit:     committed 1-line greeting change in {result["changed_file"]} ({result["new_commit"][:7]})',
        f'  Result:   {result["after_state"]} -> affected_paths={result["affected_paths"]}',
        f'  Elapsed:  {result["elapsed_ms"]} ms',
    ]
    return '\n'.join(lines)


def _rmtree_force(path):
    def _onexc(func, target, _exc):
        try:
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onexc=_onexc)


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description='Create and check a new, isolated fictional Brain demo')
    parser.add_argument('destination', type=Path, nargs='?', help='new directory outside the product checkout')
    parser.add_argument('--live-staleness', action='store_true',
                        help='edit and commit fictional app.py after creation to show sources.py flip to review_needed')
    parser.add_argument('--human', action='store_true',
                        help='print a short human-readable summary instead of JSON (with --live-staleness)')
    parser.add_argument('--keep-sandbox', action='store_true',
                        help='preserve the auto-allocated temporary directory when destination is omitted')
    args = parser.parse_args(argv)
    destination = args.destination
    auto_temp_dir = None
    if destination is None:
        if not args.live_staleness:
            parser.error('the following arguments are required: destination')
        auto_temp_dir = Path(tempfile.mkdtemp(prefix='uzime-brain-demo-'))
        destination = auto_temp_dir / 'sandbox'
    should_cleanup = auto_temp_dir is not None and not args.keep_sandbox
    try:
        try:
            if args.live_staleness:
                result = run_live_staleness_demo(destination)
            else:
                result = create_demo(destination)
        except ValueError as error:
            print(f'Cannot create demo: {error}', file=sys.stderr)
            return 2
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            if should_cleanup:
                print(f'Demo failed (temporary sandbox cleaned up): {error}', file=sys.stderr)
            else:
                print(f'Demo failed; any partial sandbox is preserved: {error}', file=sys.stderr)
            return 1
    finally:
        if should_cleanup and auto_temp_dir is not None and auto_temp_dir.exists():
            _rmtree_force(auto_temp_dir)
    if args.live_staleness and args.human:
        print(_format_human_live(result))
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
