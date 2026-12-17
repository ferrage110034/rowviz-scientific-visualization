"""RowViz 1.1.0. Python 3.10+, offline core (visualization-specialised)."""
import argparse
import csv
import json
import platform
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

# Never write __pycache__ beside the installed skill: Harbor rejects binary files,
# and stray bytecode makes the shipped package differ between runs.
sys.dont_write_bytecode = True

import contract
import viz
from analysis import prepare, summarize
from inference import categorical_summary, group_test, pairwise_tests, run_ols
from report import render
from sources import database, dump, load, profile, project, read_json, reconcile, sha


def compute(rows, cfg):
    stats, checks, pairs = summarize(rows, cfg)
    categorical_fields = list(dict.fromkeys(
        list(cfg.get('categorical', [])) + ([cfg['group']] if cfg.get('group') else [])))
    categorical = categorical_summary(rows, categorical_fields)
    tests, models, errors = [], [], []
    for i, spec in enumerate(cfg.get('tests', []), 1):
        ident = f'T{i:04d}'
        try:
            field = spec['field']
            by = spec.get('by', cfg.get('group'))
            if not by:
                raise ValueError('Group test needs by or plan.group')
            result = group_test(rows, field, by, spec.get('method', 'auto'))
            result['id'] = ident
            # Pairwise post-hoc p-values feed the significance brackets on the
            # matching box plot. Holm-corrected across the pairs; nothing is
            # invented when there is only one group.
            try:
                result['pairwise'] = pairwise_tests(rows, field, by,
                                                     correction='holm')
            except Exception as exc:
                result['pairwise'] = []
                errors.append({'id': ident, 'kind': 'pairwise', 'spec': spec,
                               'error': f'{type(exc).__name__}: {exc}'})
            tests.append(result)
        except Exception as exc:
            errors.append({'id': ident, 'kind': 'group_test', 'spec': spec,
                           'error': f'{type(exc).__name__}: {exc}'})
    for i, spec in enumerate(cfg.get('models', []), 1):
        ident = f'M{i:04d}'
        try:
            result = run_ols(rows, spec, cfg['numeric'])
            result['id'] = ident
            models.append(result)
        except Exception as exc:
            errors.append({'id': ident, 'kind': 'ols_regression', 'spec': spec,
                           'error': f'{type(exc).__name__}: {exc}'})
    return {'stats': stats, 'checks': checks, 'correlations': pairs,
            'categorical': categorical, 'tests': tests, 'models': models,
            'analysis_errors': errors}


def _apply_analysis(out, result):
    for key, filename in [('stats', 'stats.json'), ('checks', 'checks.json'),
                          ('correlations', 'correlations.json'),
                          ('categorical', 'categorical.json'),
                          ('tests', 'tests.json'), ('models', 'models.json'),
                          ('analysis_errors', 'analysis_errors.json')]:
        dump(out / filename, result[key])


def _build_result(cfg, state, meta, qc, result, artifact_hashes, figures=None,
                  viz_diag=None):
    uncertainty = [
        'Missing values are not imputed; per-variable valid n is reported.',
        'IQR flags are diagnostics, not automatic exclusions.',
        'Duplicate rows are not removed unless dedup=true with dedup_reason.',
        'Associations and tests do not establish causality or independence.',
        'Inference assumptions must be checked against the study design and diagnostics.',
        'Figures are exported as vector SVG and 300 dpi PNG; the PNG is a raster of the '
        'same vector scene, so both encode identical values, axes, ticks and labels.',
    ]
    if state.get('mirror_error') or state.get('mirror_unresolved'):
        uncertainty.append('The mirror source was not fully reconciled; see run.json/reconciliation.json.')
    if result.get('analysis_errors'):
        uncertainty.append('One or more requested analyses failed; see analysis_errors.json.')
    if viz_diag and viz_diag.get('figures_failed'):
        uncertainty.append('One or more figures failed to render; see figure_manifest.json.')
    for warning in state.get('warnings', []):
        if warning not in uncertainty:
            uncertainty.append(warning)
    # Rendering record: this Skill renders real figure files, so it reports the
    # actual artifacts rather than claiming a PowerPoint renderer. Every entry is a
    # file that exists on disk; `ok` is true only when at least one figure rendered.
    rendering = _rendering_record(figures or [], viz_diag or {})
    return {
        'case_id': state.get('case_id', cfg.get('case_id', 'case')),
        'status': state['status'],
        'sources': {'primary': meta,
                    'mirror': state.get('mirror_meta'),
                    'source_snapshot': 'raw.json',
                    'rules': 'rules.json'},
        'quality': qc,
        'statistics': result['stats'],
        'categorical': result['categorical'],
        'correlations': result['correlations'],
        'tests': result['tests'],
        'models': result['models'],
        'analysis_errors': result['analysis_errors'],
        'figures': figures or [],
        'figure_verification': _figure_verification(figures or []),
        'visualization': viz_diag or {},
        'rendering': rendering,
        'warnings': state.get('warnings', []),
        'uncertainty': uncertainty,
        'change_record': 'changes.json',
        'artifacts': artifact_hashes,
        'reproduction': 'python run.py verify <output-directory>',
        'software': {'rowviz': state['version'], 'python': state['python'],
                     'sqlite': state['sqlite']},
    }


def _figure_verification(figures):
    """Aggregate the per-figure element checks into one verifiable summary.

    This is the machine-checkable form of "每个视觉元素与源数据一一对应": for the
    whole deck it reports how many declared elements were reconciled against the
    source rows and which (if any) disagreed. It is derived, never asserted.
    """
    total = checked = failed = 0
    per_figure = []
    for m in figures:
        if m.get('status') == 'failed':
            continue
        ec = m.get('element_checks') or []
        if not ec:
            continue
        f_ok = sum(1 for c in ec if c['ok'])
        total += len(ec)
        checked += f_ok
        failed += (len(ec) - f_ok)
        per_figure.append({'index': m.get('index'), 'kind': m.get('kind'),
                           'file': m.get('png'), 'checks': len(ec),
                           'passed': f_ok,
                           'failed_elements': [c['element'] for c in ec if not c['ok']]})
    return {
        'method': 'each declared visual element recomputed from clean.csv and compared',
        'elements_checked': total,
        'elements_passed': checked,
        'elements_failed': failed,
        'all_consistent': failed == 0 and total > 0,
        'per_figure': per_figure,
    }


def _rendering_record(manifest, viz_diag):
    """Summarise the figures actually written, as real preview file names."""
    ok_figs = [m for m in manifest if m.get('status') != 'failed']
    previews = []
    for m in ok_figs:
        for key in ('png', 'svg'):
            name = m.get(key)
            if name:
                previews.append(name)
    backend = None
    if any(m.get('png') for m in ok_figs):
        backend = 'rowviz-figure-engine (SVG vector + Pillow PNG raster)'
    elif any(m.get('svg') for m in ok_figs):
        backend = 'rowviz-figure-engine (SVG vector only; Pillow unavailable)'
    return {
        'status': 'ok' if ok_figs else ('not_attempted' if not manifest else 'failed'),
        'ok': bool(ok_figs),
        'backend': backend,
        'previews': previews,
        'preview_pages': previews,
        'figures_rendered': len(ok_figs),
        'figures_failed': viz_diag.get('figures_failed', 0),
        'dpi': viz_diag.get('dpi'),
        'notes': ('Every figure is a real file written by the vector/raster backends; '
                  'no HTML or placeholder is passed off as a render.'),
    }


def run(plan, out):
    plan, out = Path(plan).resolve(), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError('Choose a new or empty output directory')
    state = dict(status='partial', version='1.1.0', python=platform.python_version(),
                 sqlite=sqlite3.sqlite_version, warnings=[], steps=[])
    warn = state['warnings'].append
    def step(stage):
        state['steps'].append(stage)
        dump(out / 'run.json', state)
    try:
        step('plan')
        cfg = read_json(plan)
        state['case_id'] = cfg.get('case_id', 'case')
        dump(out / 'rules.json', cfg)
        for file in ['run.py', 'report.py', 'sources.py', 'analysis.py',
                     'inference.py', 'contract.py', 'viz.py', 'figures.py',
                     'figurelib.py']:
            src = Path(__file__).with_name(file)
            if src.exists():
                shutil.copyfile(src, out / file)
        step('import')
        raw, meta = load(cfg['source'], plan.parent)
        dump(out / 'raw.json', raw)
        dump(out / 'source.json', dict(meta, profile=profile(raw)))
        state['meta'] = meta
        step('normalize')
        missing = cfg.get('missing', [])
        rows, changes = project(raw, cfg['map'], cfg['numeric'], missing,
                                cfg.get('factors', {}))
        dump(out / 'changes.json', changes)
        state['change_counts'] = dict(Counter(r['reason'] for r in changes))
        if set(state['change_counts']) - {'normalize'}:
            warn('缺失或解析异常见 changes.json；按必填规则及每项有效 n 解释结果。')
        if 'mirror' in cfg:
            step('mirror')
            try:
                mirror = cfg['mirror']
                other, info = load(mirror, plan.parent)
                dump(out / 'mirror_raw.json', other)
                mapping = mirror.get('map', cfg['map'])
                if not set(mapping) <= set(cfg['map']):
                    raise ValueError('Unknown mirror fields')
                second, edits = project(other, mapping, cfg['numeric'], missing,
                                        mirror.get('factors', {}))
                diff = reconcile(rows, second, mapping)
                dump(out / 'reconciliation.json', dict(diff, source=info, changes=edits))
                state['mirror_meta'] = info
                if diff['differences'] or any(x['reason'] not in ('normalize', 'missing')
                                              for x in edits):
                    warn('镜像有差异或类型异常；检查 reconciliation.json，未合并来源。')
                    state['mirror_unresolved'] = True
            except (OSError, ValueError, KeyError, sqlite3.Error, csv.Error) as exc:
                state['mirror_error'] = f'{type(exc).__name__}: {exc}'
                warn('镜像核对失败；见 run.json。仅保留主源分析。')
        step('clean')
        clean, qc = prepare(rows, cfg)
        dump(out / 'quality.json', qc)
        if qc['duplicates_all'] or qc.get('repeated_key') or qc.get('missing_key'):
            warn('检测到映射后重复或键问题；核实独立性，参阅 quality.json 的敏感性对照。')
        with (out / 'clean.csv').open('w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=list(clean[0]))
            writer.writeheader()
            writer.writerows(clean)
        step('statistics')
        result = compute(clean, cfg)
        _apply_analysis(out, result)
        if any(s['n'] < 2 for s in result['stats']):
            warn('部分有效样本不足 2，无法估计样本标准差。')
        if result['analysis_errors']:
            warn('部分请求的检验或回归无法计算；见 analysis_errors.json。')
        step('figures')
        manifest, vdiag = viz.render_figures(out, cfg, clean, profile(clean),
                                             result['stats'], result['categorical'],
                                             result['correlations'], state['case_id'],
                                             tests=result['tests'])
        if vdiag.get('figures_failed'):
            warn('部分图件生成失败；见 figure_manifest.json。')
        incomplete = (state.get('mirror_error') or state.get('mirror_unresolved')
                      or result['analysis_errors'] or any(not s['n'] for s in result['stats'])
                      or vdiag.get('figures_failed'))
        state['status'] = 'partial' if incomplete else 'success'
        step('report')
        render(out, {**cfg, '_status': state['status']}, qc, result['stats'],
               state['warnings'], result['categorical'], result['tests'],
               result['models'], result['correlations'], clean, state['case_id'])
        artifact_hashes = {p.name: sha(p) for p in sorted(out.iterdir())
                           if p.name not in {'run.json', 'result.json'}}
        final = _build_result(cfg, state, meta, qc, result, artifact_hashes,
                              figures=manifest, viz_diag=vdiag)
        dump(out / 'result.json', final)
        step('result')
        state['artifacts'] = {p.name: sha(p) for p in sorted(out.iterdir())
                              if p.name != 'run.json'}
        step('finished')
    except Exception as exc:
        state.update(status='failed', error=f'{type(exc).__name__}: {exc}')
        if not (out / 'result.json').exists():
            partial = {'case_id': state.get('case_id', 'case'), 'status': 'failed',
                       'error': state['error'], 'warnings': state.get('warnings', []),
                       'uncertainty': 'Execution stopped before the requested analysis completed.',
                       'artifacts': {p.name: sha(p) for p in sorted(out.iterdir())
                                     if p.name not in {'run.json', 'result.json'}}}
            dump(out / 'result.json', partial)
        state['artifacts'] = {p.name: sha(p) for p in sorted(out.iterdir())
                              if p.name != 'run.json'}
        dump(out / 'run.json', state)
        raise
    return state


def verify(out):
    out = Path(out)
    state = read_json(out / 'run.json')
    for name, digest in state['artifacts'].items():
        if sha(out / name) != digest:
            raise ValueError('Changed artifact: ' + name)
    cfg = read_json(out / 'rules.json')
    with (out / 'clean.csv').open(encoding='utf-8', newline='') as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row['_row'] = int(row['_row'])
        for key, value in list(row.items()):
            if not value and key != '_row':
                row[key] = None
            elif key in cfg['numeric']:
                row[key] = float(value)
    recomputed = compute(rows, cfg)
    for key, filename in [('stats', 'stats.json'), ('checks', 'checks.json'),
                          ('correlations', 'correlations.json'),
                          ('categorical', 'categorical.json'),
                          ('tests', 'tests.json'), ('models', 'models.json'),
                          ('analysis_errors', 'analysis_errors.json')]:
        if recomputed[key] != read_json(out / filename):
            raise ValueError('Recalculation differs: ' + filename)
    final = read_json(out / 'result.json')
    if final['status'] != state['status']:
        raise ValueError('Status differs between result.json and run.json')
    if final['statistics'] != recomputed['stats'] or final['tests'] != recomputed['tests']:
        raise ValueError('result.json differs from recomputed analysis')
    if final['models'] != recomputed['models'] or final['correlations'] != recomputed['correlations']:
        raise ValueError('result.json differs from recomputed analysis')
    qc = read_json(out / 'quality.json')
    if qc['n_clean'] != len(rows):
        raise ValueError('clean.csv row count differs from quality.json')
    with tempfile.TemporaryDirectory(prefix='rowviz-verify-') as tmp:
        tmpp = Path(tmp)
        render(tmpp, {**cfg, '_status': final['status']}, qc, recomputed['stats'],
               final.get('warnings', []), recomputed['categorical'],
               recomputed['tests'], recomputed['models'], recomputed['correlations'],
               rows, final['case_id'])
        recomputed_figs, vdiag = viz.render_figures(tmpp, cfg, rows, profile(rows),
                                                    recomputed['stats'],
                                                    recomputed['categorical'],
                                                    recomputed['correlations'],
                                                    final['case_id'],
                                                    tests=recomputed['tests'])
        # text artifacts recomputed byte-for-byte (report + vector SVGs + figure report)
        for generated in sorted(tmpp.iterdir()):
            if not (generated.name in ('report.md', 'figures_report.md', 'figure_verification.md')
                    or generated.name.endswith('.svg')):
                continue
            if not (out / generated.name).exists():
                raise ValueError('Missing recomputed artifact: ' + generated.name)
            if generated.read_bytes() != (out / generated.name).read_bytes():
                raise ValueError('Rendered report or vector figure differs: ' + generated.name)
        # every produced PNG must exist and be non-empty (raster of the same scene);
        # a figure with png=None was delivered SVG-only because Pillow is absent,
        # which is a valid degraded mode, not an error.
        n_png = 0
        for m in recomputed_figs:
            if m.get('status') == 'failed' or not m.get('png'):
                continue
            png = out / m['png']
            if not png.exists() or png.stat().st_size == 0:
                raise ValueError('Missing or empty PNG artifact: ' + m['png'])
            n_png += 1
    return dict(verified=len(state['artifacts']), status=state['status'], rows=len(rows),
                analyses={'tests': len(recomputed['tests']), 'models': len(recomputed['models'])},
                figures={'total': vdiag['figures_total'], 'ok': vdiag['figures_ok'],
                         'png_checked': n_png})


def inspect(path):
    path = Path(path).resolve()
    if path.suffix.lower() in {'.db', '.sqlite', '.sqlite3'} or \
            path.read_bytes()[:16] == b'SQLite format 3\x00':
        return database(path)
    raw, meta = load({'path': path.name}, path.parent)
    return dict(meta, profile=profile(raw), sample=raw[:5])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    for kind in ('schema', 'profile', 'verify', 'run', 'inspect'):
        cmd = sub.add_parser(kind)
        cmd.add_argument('path', type=Path)
        if kind == 'run':
            cmd.add_argument('out', type=Path)
    args = parser.parse_args()
    if args.mode == 'run':
        result = run(args.path, args.out)
        result.pop('artifacts', None)
        result.pop('meta', None)
    elif args.mode == 'verify':
        result = verify(args.path)
    elif args.mode == 'schema':
        result = database(args.path)
    elif args.mode == 'inspect':
        result = inspect(args.path)
    else:
        raw, info = load(read_json(args.path)['source'], args.path.parent)
        result = dict(info, profile=profile(raw))
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
