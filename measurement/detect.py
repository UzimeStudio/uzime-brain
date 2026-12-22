"""Part A of the measurement design: run the source checker over every fixture case and compare it with the labels.

Deterministic: no model, network or paid call. Each case gets its own sandbox, so no run sees another's changes.
"""
import argparse
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import fixture  # noqa: E402
from _common import configure_utf8_stdio  # noqa: E402

CHECKER = fixture.SCRIPTS / 'sources.py'


def check_case(case, work):
    sandbox = fixture.build_case(work / case['id'], case['id'])
    notes = sandbox['notes']
    result = subprocess.run([sys.executable, '-B', str(CHECKER), str(sandbox['config']), *map(str, notes.values())],
                            cwd=sandbox['root'], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    if result.returncode not in (0, 1):
        raise RuntimeError(f'{case["id"]}: checker failed with status {result.returncode}: {result.stderr.strip()}')
    by_note = {Path(item['note']).resolve(): item for item in json.loads(result.stdout)['results']}
    rows = []
    for key, label in case['labels'].items():
        item = by_note[notes[key].resolve()]
        rows.append({
            'case': case['id'], 'note': key, 'change': case['change'], 'description': case['description'],
            'expected_state': label['expected_state'], 'actual_state': item['state'],
            'reasons': item.get('reasons', []),
            'affected_paths': [f'{entry["path"]} ({", ".join(entry["changes"])})' for entry in item.get('affected_paths', [])],
            'true_impact': label['true_impact'],
        })
    return rows


def summarize(rows):
    counts = Counter()
    for row in rows:
        counts['rows'] += 1
        counts['agree' if row['actual_state'] == row['expected_state'] else 'disagree'] += 1
        if row['actual_state'] == 'review_needed' and row['true_impact'] == 'none':
            counts['false_alarms'] += 1
        if row['actual_state'] == 'no_tracked_source_change_detected' and row['true_impact'] == 'yes':
            counts['misses'] += 1
        if row['actual_state'] == 'cannot_verify':
            counts['cannot_verify'] += 1
    return {key: counts[key] for key in ('rows', 'agree', 'disagree', 'false_alarms', 'misses', 'cannot_verify')}


def main(argv=None):
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description='Run measurement Part A (source-checker detection) on the Shelf fixture')
    parser.add_argument('--case', action='append', help='run only this case id (repeatable)')
    args = parser.parse_args(argv)
    cases = [case for case in fixture.load_cases()['cases'] if not args.case or case['id'] in args.case]
    if not cases:
        print('No matching case', file=sys.stderr)
        return 2
    rows = []
    try:
        with tempfile.TemporaryDirectory() as temp:
            for case in cases:
                rows.extend(check_case(case, Path(temp)))
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        print(f'Detection run failed: {error}', file=sys.stderr)
        return 1
    print(json.dumps({'rows': rows, 'summary': summarize(rows)}, indent=2, ensure_ascii=False, sort_keys=True))
    return 0 if all(row['actual_state'] == row['expected_state'] for row in rows) else 1


if __name__ == '__main__':
    sys.exit(main())
