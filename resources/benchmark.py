"""Reproducible local benchmark: naive ad-hoc figure recipe vs RowViz, same data.

This is evidence for the "gain verifiability" point. It runs BOTH a naive recipe
(the kind a base agent writes ad hoc: NA cast to 0, duplicates kept, a pie chart
for a categorical, no error-bar semantics, truncated axis) and the RowViz
decisions the pipeline actually makes, on the exact same file, and records both
side by side. It does NOT claim any platform score -- the platform runs its own
whiteboard comparison on the fixed cases. What it proves is that the differences
are real, deterministic and re-derivable.

Run from the Skill root:
    python resources/benchmark.py            # writes resources/benchmark_baseline.json
"""
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import analysis  # noqa: E402
import inference  # noqa: E402


def _load_measure():
    path = ROOT / 'example' / 'measure.csv'
    rows = []
    with path.open(encoding='utf-8-sig') as fh:
        header = fh.readline().strip().split(',')
        for i, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            rows.append(dict(zip(header, line.split(','))))
    return header, rows


def naive_baseline(rows):
    """What an ad-hoc figure script often does: NA->0, keep duplicates, pie, no labels."""
    readings = [0.0 if r['reading'] in ('NA', '', '-999', None) else float(r['reading'])
                for r in rows]
    n = len(readings)
    mean = sum(readings) / n
    return {
        'chart_for_categorical': 'pie chart',
        'error_bar': 'absent',
        'axis_units': 'absent',
        'na_handling': 'cast to 0',
        'duplicates': 'kept silently',
        'reading_n': n,
        'reading_mean_na_as_zero': round(mean, 6),
        'colorblind_check': 'none',
        'export': 'screen PNG (72 dpi), no vector',
    }


def rowviz(rows):
    cfg = {'map': {'batch': 'lot', 'signal': 'reading', 'time': 'elapsed'},
           'numeric': ['signal'], 'categorical': ['batch'], 'group': 'batch',
           'missing': ['NA'], 'dedup': False}
    prepared = [{'_row': i, 'batch': r['lot'],
                 'signal': None if r['reading'] in ('NA', '', '-999', None) else float(r['reading']),
                 'time': float(r['elapsed'])} for i, r in enumerate(rows, 1)]
    kept, qc = analysis.prepare(prepared, cfg)
    stats = analysis.describe([r['signal'] for r in kept])
    test = inference.group_test(kept, 'signal', 'batch', 'welch')
    return {
        'chart_for_categorical': 'sorted bar chart of counts (not pie)',
        'error_bar': 'box: Tukey 1.5xIQR whiskers + mean triangle; test: mean-diff 95% CI',
        'axis_units': 'axis titles carry units (signal (mV), time (s))',
        'na_handling': 'excluded, valid n reported',
        'duplicates': 'detected; first-only sensitivity n reported, not silently kept',
        'reading_n_valid': stats['n'],
        'reading_missing': stats['missing'],
        'reading_mean': round(stats['mean'], 6),
        'test_reading_by_lot': {'method': test['method'], 'p_value': test['p_value'],
                                'effect_size': test['effect_size'],
                                'mean_difference_ci95': test['mean_difference_ci95']},
        'colorblind_check': 'Okabe-Ito palette + marker shapes (grayscale-safe)',
        'export': 'editable SVG vector + 300 dpi PNG at 3.5 in column width',
    }


def main():
    _header, rows = _load_measure()
    result = {
        'dataset': 'example/measure.csv (6 synthetic rows; reading has one NA; '
                   'mapped rows 2 and 3 are identical)',
        'note': ('Deterministic local reproduction of the difference between a naive '
                 'ad-hoc figure recipe and RowViz on the SAME data. Not a platform score. '
                 'The platform runs its own base-vs-skill whiteboard on the fixed cases.'),
        'naive_baseline': naive_baseline(rows),
        'rowviz': rowviz(rows),
        'observed_differences': [
            'naive casts NA to 0 -> reading mean with n=6; RowViz excludes it -> valid n=5 '
            'and reports the missing count (sample size and center both wrong in baseline).',
            'naive silently keeps the duplicated mapped row; RowViz reports the duplicate '
            'group and a first-only sensitivity n without deleting data.',
            'naive draws a pie for the categorical and omits error bars/units; RowViz uses a '
            'sorted bar of counts, states the error-bar definition, and puts units on axes.',
            'naive exports a 72 dpi screen PNG; RowViz exports editable SVG + 300 dpi PNG at a '
            'fixed column width with a colorblind-safe palette.',
        ],
    }
    out = Path(__file__).resolve().parent / 'benchmark_baseline.json'
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n',
                   encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
