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


def run_module(path):
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, '-m', 'unittest', 'discover', '-s', str(TESTS), '-p', path.name],
        cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace')
    return path.name, result.returncode, result.stdout + result.stderr, time.monotonic() - started


def counts(output):
    ran = re.search(r'^Ran (\d+) tests?', output, re.MULTILINE)
    skipped = re.search(r'skipped=(\d+)', output)
    return (int(ran.group(1)) if ran else 0), (int(skipped.group(1)) if skipped else 0)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('-j', '--jobs', type=int, default=os.cpu_count() or 1)
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error('--jobs must be at least 1')
    modules = sorted(TESTS.glob('test_*.py'), key=lambda p: p.stat().st_size, reverse=True)
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(run_module, modules))
    ran = skipped = 0
    failed = []
    for name, code, output, _ in results:
        module_ran, module_skipped = counts(output)
        ran += module_ran
        skipped += module_skipped
        if code != 0 or module_ran == 0:
            failed.append(name)
            print(f'==== {name} FAILED ====\n{output}')
    slowest = sorted(results, key=lambda r: r[3], reverse=True)[:3]
    print('Slowest modules: ' + ', '.join(f'{n} {t:.0f}s' for n, _, _, t in slowest))
    verdict = 'FAILED (' + ', '.join(failed) + ')' if failed else 'OK'
    print(f'Ran {ran} tests in {time.monotonic() - started:.1f}s, skipped {skipped}: {verdict}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())