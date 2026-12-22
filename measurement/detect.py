"""Part A of the measurement design: run the source checker over every fixture case and compare it with the labels.

Deterministic: no model, network or paid call. Each case gets its own sandbox, so no run sees another's changes.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

_HERE = str(Path(__file__).resolve().parent)
_PRODUCT = str(Path(__file__).resolve().parents[1])
for _p in (_PRODUCT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import fixture  # noqa: E402
from core.scripts._common import configure_utf8_stdio  # noqa: E402
from core.scripts.config import load_config  # noqa: E402
from core.scripts import sources as sources_mod  # noqa: E402

CHECKER = fixture.SCRIPTS / 'sources.py'
MAX_WORKERS = 4


def _format_affected_entry(entry):
    prefix = f'{entry["repo"]}:' if entry.get('repo') else ''
    path = f'{prefix}{entry["path"]}'
    if entry.get('renamed_to'):
        path = f'{path} -> {entry["renamed_to"]}'
    elif entry.get('renamed_from'):
        path = f'{entry["renamed_from"]} -> {path}'
    return f'{path} ({", ".join(entry["changes"])})'


def check_case(case, work, *, template=None):
    sandbox = fixture.build_case(work / case['id'], case['id'], template=template)
    notes = sandbox['notes']
    machines_arg = sandbox['machines'] if sandbox.get('machines') is not None else False
    config = load_config(sandbox['config'], machines_path=machines_arg)
    repo_cache = {}
    tl_cache = {}
    results = []
    for note_path in notes.values():
        res, _ = sources_mod.check_note(
            config,
            note_path.resolve(),
            repo_cache=repo_cache,
            toplevel_cache=tl_cache,
        )
        if res is None:
            raise RuntimeError(f'{case["id"]}: unexpected skipped note {note_path}')
        results.append(res)
    sources_mod.finalize_repo_cache(repo_cache, results)
    by_note = {Path(item['note']).resolve(): item for item in results}
    rows = []
    for key, label in case['labels'].items():
        item = by_note[notes[key].resolve()]
        rows.append({
            'case': case['id'],
            'note': key,
            'change': case['change'],
            'description': case['description'],
            'expected_state': label['expected_state'],
            'actual_state': item['state'],
            'reasons': item.get('reasons', []),
            'affected_paths': [_format_affected_entry(entry) for entry in item.get('affected_paths', [])],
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
    temp_dir = Path(tempfile.mkdtemp(prefix='brain-detect-'))
    try:
        if len(cases) == 1:
            rows.extend(check_case(cases[0], temp_dir, template=None))
        else:
            template = fixture.build(temp_dir / '_template', check_scenario=False)
            workers = min(MAX_WORKERS, len(cases))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for case_rows in pool.map(lambda c: check_case(c, temp_dir, template=template), cases):
                    rows.extend(case_rows)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        print(f'Detection run failed: {error}', file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(temp_dir, onexc=fixture._make_writable_and_retry)
    print(json.dumps({'rows': rows, 'summary': summarize(rows)}, indent=2, ensure_ascii=False, sort_keys=True))
    return 0 if all(row['actual_state'] == row['expected_state'] for row in rows) else 1


if __name__ == '__main__':
    sys.exit(main())
