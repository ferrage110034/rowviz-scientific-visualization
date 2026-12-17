"""Case-driven entry point for RowLedger.

Usage (evaluation layout):
    python run_case.py --case /input/case.json --out /app/output

This reads the platform case file, resolves the dataset it points at, builds an
explicit plan, runs the auditable analysis pipeline, then rewrites ``result.json``
to satisfy the case's real ``output_contract`` (see contract.py). It never invents
values: a contract field that cannot be computed is reported as missing.

The Agent may prefer a hand-authored plan for a precise analysis; this automatic
path exists so the Skill still produces an honest, contract-covering result when
run without manual plan editing.
"""
import argparse
import json
import os
import sys
from pathlib import Path

import contract
import run as runner
from sources import load, profile, dump


def _resolve_dataset(case, case_dir):
    """Find the dataset file referenced by the case, else scan the case directory."""
    for key in ('data', 'dataset', 'dataset_path', 'source', 'file', 'csv'):
        value = case.get(key)
        if isinstance(value, str) and value:
            candidate = (case_dir / value)
            if candidate.exists():
                return candidate
        if isinstance(value, dict) and value.get('path'):
            candidate = case_dir / value['path']
            if candidate.exists():
                return candidate
    # fallback: first tabular data file alongside the case
    order = ['.csv', '.tsv', '.json', '.jsonl', '.db', '.sqlite', '.sqlite3']
    for ext in order:
        for path in sorted(case_dir.iterdir()):
            if path.is_file() and path.suffix.lower() == ext and path.name != 'case.json':
                return path
    raise FileNotFoundError('No dataset file referenced or found beside case.json')


def _sniff_headerless(path):
    """Return generated column names when a delimited text file has no header row.

    A header row is assumed absent when every cell in the first non-blank line
    parses as a finite number (or is empty) -- real UCI-style dumps often lack one.
    Works for any delimited text file (.csv/.tsv/.data/.txt/extensionless), because
    the same dataset can arrive under different extensions.
    """
    if path.suffix.lower() in {'.json', '.jsonl', '.db', '.sqlite', '.sqlite3'}:
        return None
    delim = '\t' if path.suffix.lower() == '.tsv' else ','
    try:
        text = path.read_text(encoding='utf-8-sig', errors='replace')
    except OSError:
        return None
    for line in text.splitlines():
        if not line.strip():
            continue
        # try comma first, fall back to tab / semicolon
        for d in (delim, '\t', ';'):
            cells = [c.strip() for c in line.split(d)]
            if len(cells) < 2:
                continue
            nonempty = [c for c in cells if c != '']
            if not nonempty:
                continue
            numeric_like = 0
            for c in nonempty:
                try:
                    float(c)
                    numeric_like += 1
                except ValueError:
                    pass
            # A real header row has no numeric cells. A data row usually has at
            # least half its cells numeric (a categorical label may sit among
            # numbers, e.g. iris "5.1,3.5,1.4,0.2,Iris-setosa").
            if numeric_like >= 1 and numeric_like * 2 >= len(nonempty):
                return [f'col{i + 1}' for i in range(len(cells))]
        return None
    return None


def _auto_plan(case, dataset, case_dir):
    """Build a defensible default plan from the real data profile."""
    spec = {'path': str(dataset.resolve())}
    inferred_names = _sniff_headerless(dataset)
    if inferred_names:
        spec['names'] = inferred_names
        spec['header'] = False
    if dataset.suffix.lower() in {'.db', '.sqlite', '.sqlite3'}:
        # A database needs an explicit read-only query; default to the first table.
        from sources import database
        meta = database(dataset)
        table = next(iter(meta))
        columns = [row[1] for row in meta[table]['fields']]
        spec['sql'] = f'SELECT * FROM "{table}"'
        names = columns
    elif dataset.suffix.lower() in {'.json', '.jsonl'}:
        names = list(load(spec, case_dir)[0][0].keys())
    else:
        names = list(load(spec, case_dir)[0][0].keys())

    raw, _ = load(spec, case_dir)
    prof = profile(raw)
    numeric, categorical = [], []
    for col in names:
        info = prof[col]
        nonblank = len(raw) - info['blank']
        if not nonblank:
            continue
        looks_numeric = info['numeric'] >= max(1, int(0.9 * nonblank))
        vals = [r[col] for r in raw]
        distinct = len({str(v).strip() for v in vals if v is not None and str(v).strip() != ''})
        # a low-cardinality integer column (e.g. a class/group code) is a grouping
        # label, not a measured quantity -- treat it as categorical, not numeric
        integer_label = looks_numeric and distinct <= 12 and all(
            _is_integer_like(v) for v in vals
            if v is not None and str(v).strip() != '')
        if integer_label and distinct <= max(2, min(12, nonblank // 2)):
            categorical.append(col)
        elif looks_numeric:
            numeric.append(col)
        elif distinct and distinct <= max(2, min(12, len(raw) // 3)):
            categorical.append(col)
    if not numeric:
        raise ValueError('No numeric column detected; supply an explicit plan.')

    plan = {
        'case_id': case.get('case_id', dataset.stem),
        'source': spec,
        'map': {col: col for col in numeric + categorical},
        'numeric': numeric,
        'categorical': categorical,
        'missing': ['NA', 'N/A', 'n/a', '-999', '', 'null', 'None'],
        'dedup': False,
    }
    # Prefer an explicit group column named by the case, else the first categorical.
    group = None
    for key in ('group', 'group_field', 'group_by'):
        if case.get(key) in categorical:
            group = case[key]
            break
    if group is None and categorical:
        group = categorical[0]
    if group:
        plan['group'] = group
        tests = case.get('tests')
        if isinstance(tests, list) and tests:
            plan['tests'] = tests
        else:
            plan['tests'] = [{'field': numeric[0], 'by': group, 'method': 'auto'}]
    charts = [{'kind': 'bar', 'field': group}] if group else []
    if len(numeric) >= 2:
        charts.insert(0, {'kind': 'scatter', 'x': numeric[0], 'y': numeric[1],
                          'group': group, 'trend': True})
    plan['charts'] = charts
    return plan


def _is_integer_like(value):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return False
    return f.is_integer()


def execute(case_path, out):
    case_path = Path(case_path).resolve()
    out = Path(out)
    case_dir = case_path.parent
    case = contract.load_case(case_path)

    plan = case.get('plan')
    if isinstance(plan, dict) and plan.get('source'):
        # resolve a plan-relative source against the case directory so the plan
        # file can live next to the output regardless of where it is written.
        plan = dict(plan, case_id=case.get('case_id', plan.get('case_id', 'case')))
        src = plan['source']
        if isinstance(src, dict) and src.get('path') and not os.path.isabs(src['path']):
            abs_src = (case_dir / src['path']).resolve()
            src = dict(src, path=str(abs_src))
            plan['source'] = src
    else:
        dataset = _resolve_dataset(case, case_dir)
        plan = _auto_plan(case, dataset, case_dir)

    plan_path = out.parent / (out.name + '_plan.json')
    out.mkdir(parents=True, exist_ok=True)
    dump(plan_path, plan)
    try:
        runner.run(plan_path, out)
    except Exception as exc:  # keep an honest failed result, never crash silently
        result_path = out / 'result.json'
        if not result_path.exists():
            dump(result_path, {'case_id': case.get('case_id', 'case'),
                               'status': 'failed',
                               'error': f'{type(exc).__name__}: {exc}',
                               'uncertainty': 'Analysis stopped before completion.'})
    coverage = contract.finalize(case_path, out / 'result.json')
    return coverage


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    cov = execute(args.case, args.out)
    print(json.dumps(cov, ensure_ascii=False, indent=2))
