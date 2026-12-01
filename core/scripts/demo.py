import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

from _common import PRODUCT, clean_git_env, split_frontmatter_raw


def run(command, cwd=None, env=None):
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True,
                            encoding='utf-8', errors='replace', timeout=30)
    if result.returncode:
        raise RuntimeError(f'Command failed: {command[0]}\n{result.stderr.strip()}\n{result.stdout.strip()}')
    return result.stdout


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
    prefix = ['git', '-c', 'user.name=Brain Demo', '-c', 'user.email=demo@example.invalid',
              '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false', '-c', f'core.hooksPath={hooks}']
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
    shutil.copytree(PRODUCT / 'examples/vault', root / 'vault')
    overview = root / 'vault/projects/demo/compiled/Demo - Overview.md'
    text = overview.read_text(encoding='utf-8')
    header, body, _ = split_frontmatter_raw(text, strict=True)
    fields = yaml.safe_load(header)
    fields.update(source_commit=baseline, verified_on=datetime.datetime.now(datetime.timezone.utc).date().isoformat())
    overview.write_text('---\n' + yaml.safe_dump(fields, sort_keys=False) + '---\n' + body, encoding='utf-8')
    config = root / 'vault.toml'
    scripts = PRODUCT / 'core/scripts'
    commands = {
        'config': ('config.py', config),
        'repo_map_and_links': ('lint.py', config, root / 'vault/projects'),
        'vault_links': ('links.py', root / 'vault'),
        'sources': ('sources.py', config, overview),
    }
    checks = {}
    for name, (script, *args) in commands.items():
        checks[name] = json.loads(run([sys.executable, '-B', str(scripts / script), *map(str, args)], cwd=root))
    return {'root': str(root), 'repository': str(repo), 'config': str(config), 'note': str(overview),
            'source_commit': baseline, 'checks': checks}


def main():
    parser = argparse.ArgumentParser(description='Create and check a new, isolated fictional Brain demo')
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    try:
        result = create_demo(args.destination)
    except ValueError as error:
        print(f'Cannot create demo: {error}', file=sys.stderr)
        return 2
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f'Demo failed; any partial sandbox is preserved: {error}', file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
