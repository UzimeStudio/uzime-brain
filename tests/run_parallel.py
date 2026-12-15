"""Run the test modules in parallel, one process per module.

Same tests as `python -m unittest discover -s tests`, but modules run side by
side. Every test builds its own temporary folder, so modules do not share
state. Use the plain command when you need one ordered log.

    python tests/run_parallel.py            # all modules
    python tests/run_parallel.py -j 4       # at most four processes
"""
import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'tests'
HEAVY_MODULES = (
    'test_v2_e2e_workflow.py',
    'test_repo_map_lint.py',
    'test_pick.py',
    'test_cross_repo_sources.py',
    'test_measurement.py',
    'test_sources.py',
    'test_refresh.py',
    'test_savepoint.py',
    'test_common_and_scripts.py',
    'test_workspace_v2.py',
    'test_workspace_check.py',
    'test_cli.py',
    'test_bootstrap.py',
    'test_v2_integration.py',
    'test_install_v2.py',
    'test_search.py',
    'test_mcp.py',
    'test_setup.py',
)
DEFAULT_TIMEOUT = 180
MAX_DEFAULT_JOBS = 8


def _to_text(chunk):
    if chunk is None:
        return ''
    if isinstance(chunk, bytes):
        return chunk.decode('utf-8', errors='replace')
    return chunk


def discover_modules(tests_dir=TESTS, pattern='test_*.py'):
    heavy = set(HEAVY_MODULES)
    return sorted(
        Path(tests_dir).glob(pattern),
        key=lambda p: (0 if p.name in heavy else 1, -p.stat().st_size, p.name),
    )


def run_module(path, tests_dir=TESTS, cwd=ROOT, timeout=DEFAULT_TIMEOUT):
    started = time.monotonic()
    try:
        result = subprocess.run(
            [sys.executable, '-B', '-m', 'unittest', 'discover', '-s', str(tests_dir), '-p', path.name],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=timeout,
        )
        return path.name, result.returncode, result.stdout + result.stderr, time.monotonic() - started, False
    except subprocess.TimeoutExpired as exc:
        output = _to_text(exc.stdout) + _to_text(exc.stderr)
        output += f'\nTIMEOUT: {path.name} exceeded {timeout}s\n'
        return path.name, -1, output, time.monotonic() - started, True


def counts(output):
    ran = re.search(r'^Ran (\d+) tests?', output, re.MULTILINE)
    skipped = re.search(r'skipped=(\d+)', output)
    failures = re.search(r'failures=(\d+)', output)
    errors = re.search(r'errors=(\d+)', output)
    return (
        int(ran.group(1)) if ran else 0,
        int(skipped.group(1)) if skipped else 0,
        int(failures.group(1)) if failures else 0,
        int(errors.group(1)) if errors else 0,
    )


def main(argv=None, tests_dir=TESTS, cwd=ROOT):
    default_jobs = min(os.cpu_count() or 1, MAX_DEFAULT_JOBS)
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('-j', '--jobs', type=int, default=default_jobs)
    parser.add_argument('-p', '--pattern', default='test_*.py')
    parser.add_argument('--timeout', type=float, default=DEFAULT_TIMEOUT)
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error('--jobs must be at least 1')
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    modules = discover_modules(tests_dir, args.pattern)
    if not modules:
        print(f'No test modules matched {args.pattern!r} in {tests_dir}', file=sys.stderr)
        return 1
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(lambda p: run_module(p, tests_dir=tests_dir, cwd=cwd, timeout=args.timeout), modules))
    ran = skipped = failures = errors = 0
    failed = []
    for name, code, output, _, timed_out in results:
        module_ran, module_skipped, module_failures, module_errors = counts(output)
        ran += module_ran
        skipped += module_skipped
        failures += module_failures
        errors += module_errors
        if timed_out:
            failed.append(f'{name} (TIMEOUT)')
            print(f'==== {name} TIMEOUT ====\n{output}')
        elif code != 0 or module_ran == 0:
            failed.append(name)
            print(f'==== {name} FAILED ====\n{output}')
    slowest = sorted(results, key=lambda r: r[3], reverse=True)[:3]
    print('Slowest modules: ' + ', '.join(f'{n} {t:.0f}s' for n, _, _, t, _ in slowest))
    verdict = 'FAILED (' + ', '.join(failed) + ')' if failed else 'OK'
    extras = ''
    if failures or errors:
        extras = f', failures {failures}, errors {errors}'
    print(f'Ran {ran} tests in {time.monotonic() - started:.1f}s, skipped {skipped}{extras}: {verdict}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
