"""Visualization layer: turn analysis output into publication figures + manifest.

This is the module that makes RowViz a *visualization* skill rather than only a
statistics skill. It:

  * infers a defensible set of figures from the data shape and analysis intent
    (`figures.infer_figure_specs` + rules here), each with a rationale;
  * builds every figure in BOTH an editable vector SVG and a >=300 dpi PNG with a
    target column width, so it is print/ submission ready;
  * records a per-figure manifest (type, axis titles+units, ticks, legend mapping,
    error-bar definition, colorbar range, caption, source) that lets a reader check
    each visual element against the data;
  * writes a human-facing `figures_report.md` with embedded PNG previews.
"""
import math

import figures as fig
import reconcile
from sources import dump


# ---------------------------------------------------------------------------
# Normal quantile for Q-Q plots (Acklam's rational approximation)
# ---------------------------------------------------------------------------

def norm_ppf(p):
    if p <= 0.0:
        p = 1e-12
    if p >= 1.0:
        p = 1 - 1e-12
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow, phigh = 0.02425, 1 - 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / \
               ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    if p > phigh:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / \
                ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    q = p - 0.5
    r = q * q
    return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / \
           (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1)


# ---------------------------------------------------------------------------
# Context builders: turn clean rows into a figure scene's `ctx`
# ---------------------------------------------------------------------------

def _pairs(rows, x, y):
    return [(r[x], r[y]) for r in rows if r[x] is not None and r[y] is not None]


def _hist_ctx(rows, field, unit, case_id):
    vals = [r[field] for r in rows]
    n = sum(1 for v in vals if v is not None)
    return {'field': field, 'unit': unit or '', 'values': vals, 'n_rows': len(rows),
            'caption': f'Distribution of {field}' + (f' ({unit})' if unit else '') +
                       f'; n={n} valid of {len(rows)} rows. Bars are density; orange line is the ECDF.',
            'source_note': f'computed from clean.csv column "{field}"'}


def _qq_ctx(rows, field, unit):
    vals = sorted(r[field] for r in rows if r[field] is not None)
    n = len(vals)
    mean = sum(vals) / n if n else 0.0
    sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / (n - 1)) if n > 1 else 0.0
    pts = []
    if sd > 0:
        for i, v in enumerate(vals, 1):
            pts.append({'theoretical': norm_ppf((i - 0.5) / n) * sd + mean, 'sample': v})
    return {'points': pts, 'field': field, 'unit': unit or '', 'n': n,
            'caption': f'Normal Q-Q for {field}; n={n}. Points on the dashed diagonal imply approximate normality.',
            'source_note': f'standardised sample quantiles of "{field}"'}


def _box_ctx(rows, field, by, unit, test=None):
    groups = {}
    for r in rows:
        key = '(missing)' if r[by] is None else str(r[by])
        groups.setdefault(key, []).append(r[field])
    order = sorted(groups)
    caption = (f'{field}' + (f' ({unit})' if unit else '') + f' by {by}; '
               f'box=IQR, whiskers=1.5xIQR, triangle=mean.')
    # Significance brackets: only real pairwise p-values on THESE groups produce a
    # bracket. An omnibus p-value belongs to no pair, so it stays in the caption.
    sig = []
    for pair in ((test or {}).get('pairwise') or []):
        p = pair.get('p_value')
        if p is None or pair.get('a') not in groups or pair.get('b') not in groups:
            continue
        sig.append({'a': pair['a'], 'b': pair['b'], 'p': p,
                    'test': pair.get('method') or (test or {}).get('method')})
    if sig:
        caption += f' Brackets: {len(sig)} pairwise comparison(s) with p-values.'
    if test and test.get('method'):
        # Bind the figure to the actual test that was run, so caption and stats agree.
        extra = [f"{test['method']} on this figure's groups"]
        if test.get('p_value') is not None:
            extra.append(f"p={_fmt_p(test['p_value'])}")
        if test.get('effect_size') and test.get('effect_value') is not None:
            extra.append(f"{test['effect_size']}={test['effect_value']:.3f}")
        caption += ' Test: ' + ', '.join(extra) + '.'
    return {'field': field, 'unit': unit or '', 'by': by,
            'groups': [{'label': k, 'values': groups[k]} for k in order],
            'significance': sig,
            'caption': caption,
            'source_note': f'grouped from clean.csv "{field}" by "{by}"'}


def _fmt_p(p):
    """Format a p-value the way a reader expects, without over-claiming precision."""
    try:
        p = float(p)
    except (TypeError, ValueError):
        return 'NA'
    if p < 1e-16:
        return '<1e-16'
    if p < 0.001:
        return f'{p:.2e}'
    return f'{p:.4f}'


def _scatter_ctx(rows, x, y, group, xu, yu, trend=True):
    pts = [{'x': r[x], 'y': r[y],
            'group': (r[group] if group else None)} for r in rows]
    return {'x_title': x, 'y_title': y, 'x_title_full': x + (f' ({xu})' if xu else ''),
            'y_title_full': y + (f' ({yu})' if yu else ''), 'points': pts,
            'fields': [x, y], 'field': x, 'unit': xu or '',
            'group': group, 'trend': trend,
            'caption': f'{y} vs {x}' + (f' grouped by {group}' if group else '') +
                       '; each point is one row; dashed line is an OLS fit.',
            'source_note': f'complete pairs from "{x}" and "{y}"'}


def _bar_ctx(rows, field, levels):
    return {'field': field, 'levels': levels,
            'caption': f'Counts per level of {field}. Bar length encodes count; not a pie.',
            'source_note': f'frequency of "{field}" over clean rows'}


def _ecdf_ctx(rows, fields, units):
    series = [{'label': f, 'values': [r[f] for r in rows]} for f in fields]
    allv = [v for f in fields for r in rows for v in [r[f]] if v is not None]
    lo = min(allv) if allv else 0
    hi = max(allv) if allv else 1
    return {'series': series, 'fields': list(fields), 'field': fields[0],
            'unit': units.get(fields[0], ''), 'xlim': (lo, hi),
            'x_title_full': fields[0] + (f' ({units.get(fields[0])})' if units.get(fields[0]) else ''),
            'caption': 'Empirical CDF; the y value at x is the fraction of rows <= x.',
            'source_note': 'cumulative distribution of numeric columns'}


def _corr_heatmap_ctx(rows, corr_matrix):
    fields = corr_matrix['fields']
    matrix = corr_matrix['matrix']
    return {'matrix': matrix, 'xlabels': fields, 'ylabels': fields,
            'vmin': -1.0, 'vmax': 1.0, 'diverging': True,
            'cbar_label': 'Pearson r', 'x_title': '', 'y_title': '',
            'title': 'Pearson correlation matrix',
            'caption': 'Pearson correlation matrix; diverging colour scale -1 (blue) '
                       '.. 0 (white) .. +1 (red); diagonal is 1.',
            'source_note': 'pairwise complete observations'}


def _corr_matrix(clean, numeric):
    fields = list(numeric)
    mat = []
    for i, a in enumerate(fields):
        row = []
        for j, b in enumerate(fields):
            if i == j:
                row.append(1.0 if any(r[a] is not None for r in clean) else None)
                continue
            pairs = _pairs(clean, a, b)
            xs = [p[0] for p in pairs]
            ys = [p[1] for p in pairs]
            n = len(pairs)
            if n < 2 or len(set(xs)) < 2 or len(set(ys)) < 2:
                row.append(None)
                continue
            mx, my = sum(xs) / n, sum(ys) / n
            sxx = sum((x - mx) ** 2 for x in xs)
            syy = sum((y - my) ** 2 for y in ys)
            sxy = sum((x - mx) * (y - my) for x, y in pairs)
            denom = math.sqrt(sxx * syy)
            row.append(round(sxy / denom, 6) if denom > 0 else None)
        mat.append(row)
    return {'fields': fields, 'matrix': mat}


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def render_figures(out, cfg, clean, profile, stats, categorical, correlations,
                   case_id, tests=None):
    """Create publication figures + figure_manifest.json + figures_report.md.

    Returns (manifest_list, diagnostics). Never raises for a single failed figure;
    the failure is recorded honestly in the manifest and diagnostics.
    """
    numeric = list(cfg['numeric'])
    units = cfg.get('units', {}) or {}
    group = cfg.get('group')
    # index computed tests by (field, by) so a box figure can cite its own test
    test_by_field = {}
    for t in (tests or []):
        if not isinstance(t, dict):
            continue
        test_by_field[(t.get('field'), t.get('by'))] = t
    cat_fields = list(dict.fromkeys(list(cfg.get('categorical', [])) +
                                    ([group] if group else [])))
    # categorical summaries already computed; index by field
    cat_by_field = {c['field']: c for c in (categorical or [])}
    corr_pairs = [(p['x'], p['y']) for p in (correlations or []) if p.get('pearson_r') is not None]

    plan = []  # (name_stub, kind, ctx)
    # distributions + Q-Q per numeric
    for col in numeric:
        plan.append((f'hist_{col}', 'hist', _hist_ctx(clean, col, units.get(col), case_id)))
        plan.append((f'qq_{col}', 'qq', _qq_ctx(clean, col, units.get(col))))
    # grouped box plots
    if group and group in cat_by_field and cat_by_field[group]['distinct'] <= 12:
        for col in numeric:
            plan.append((f'box_{col}_by_{group}', 'box',
                         _box_ctx(clean, col, group, units.get(col),
                                  test=test_by_field.get((col, group)))))
    # scatter for strongest pairs (cap at 4)
    for x, y in corr_pairs[:4]:
        plan.append((f'scatter_{x}_vs_{y}', 'scatter',
                     _scatter_ctx(clean, x, y, group, units.get(x), units.get(y))))
    # bar for non-group categoricals
    for cat in cfg.get('categorical', []):
        if cat == group:
            continue
        summary = cat_by_field.get(cat)
        if summary and 1 <= summary['distinct'] <= 20:
            plan.append((f'bar_{cat}', 'bar', _bar_ctx(clean, cat, summary['levels'])))
    # ECDF of all numeric together
    if len(numeric) >= 1:
        plan.append(('ecdf_all', 'ecdf', _ecdf_ctx(clean, numeric, units)))
    # correlation heatmap
    if len(numeric) >= 2:
        cm = _corr_matrix(clean, numeric)
        plan.append(('heatmap_correlations', 'heatmap', _corr_heatmap_ctx(clean, cm)))

    manifest = []
    diagnostics = {'figures_total': 0, 'figures_ok': 0, 'figures_failed': 0,
                   'errors': [], 'formats': {'svg': 0, 'png': 0},
                   'chart_type_rationale': {}, 'dpi': 300,
                   'palette_readability': fig.palette_readability(fig.CATEGORICAL[:6])}
    for idx, (stub, kind, ctx) in enumerate(plan, 1):
        safe = ''.join(ch if (ch.isalnum() or ch in '_-') else '_' for ch in stub)
        svg_name = f'fig_{idx:02d}_{safe}.svg'
        png_name = f'fig_{idx:02d}_{safe}.png'
        diagnostics['chart_type_rationale'][safe] = _rationale(kind)
        try:
            man = fig.build_figure(kind, ctx, out / svg_name, out / png_name,
                                   dpi=300, width_in=3.5)
            man['index'] = idx
            man['rationale'] = _rationale(kind)
            # Element-level reconciliation against the source rows: verify each
            # declared visual element (unit, n, ticks, quartiles, stars, colorbar,
            # bar levels) instead of only listing it. A failed check is recorded;
            # it never hides the figure but does surface in the verification report.
            try:
                man['element_checks'] = reconcile.reconcile_figure(man, ctx, clean)
                man['element_ok'] = reconcile.summarize(man['element_checks'])['ok']
            except Exception as exc:  # reconciliation must never sink a figure
                man['element_checks'] = []
                man['element_ok'] = None
                diagnostics['errors'].append({'figure': stub, 'kind': 'reconcile',
                                              'error': f'{type(exc).__name__}: {exc}'})
            manifest.append(man)
            diagnostics['figures_ok'] += 1
            diagnostics['formats']['svg'] += 1
            diagnostics['formats']['png'] += 1
        except Exception as exc:  # record, do not crash the whole run
            diagnostics['figures_failed'] += 1
            diagnostics['errors'].append({'figure': stub, 'kind': kind,
                                          'error': f'{type(exc).__name__}: {exc}'})
            manifest.append({'index': idx, 'kind': kind, 'status': 'failed',
                             'error': f'{type(exc).__name__}: {exc}',
                             'rationale': _rationale(kind)})
        diagnostics['figures_total'] += 1

    dump(out / 'figure_manifest.json', manifest)
    _write_report(out, case_id, manifest, diagnostics, cfg, units)
    _write_verification(out, manifest, diagnostics)
    return manifest, diagnostics


def _write_verification(out, manifest, diagnostics):
    """Human-readable element-by-element reconciliation, one section per figure."""
    lines = ['# 逐元素与源数据核对（element reconciliation）', '',
             '每张图声明的视觉元素（单位、样本量 n、刻度、四分位数、显著性星号、色标范围、'
             '分类水平）都由 `clean.csv` 重新计算并与 manifest 比较，而不是只做文字声明。', '']
    total = passed = 0
    for m in manifest:
        if m.get('status') == 'failed':
            continue
        ec = m.get('element_checks') or []
        if not ec:
            continue
        fok = sum(1 for c in ec if c['ok'])
        total += len(ec)
        passed += fok
        mark = '✅' if fok == len(ec) else '⚠️'
        lines.append(f"## 图 {m.get('index')} ({m.get('kind')}) — {mark} {fok}/{len(ec)}")
        lines.append('')
        lines.append('|元素|检查|期望|实测|结果|')
        lines.append('|-|-|-|-|-|')
        for c in ec:
            res = 'PASS' if c['ok'] else 'FAIL'
            exp = str(c.get('expected', ''))[:60].replace('|', '/')
            obs = str(c.get('observed', ''))[:60].replace('|', '/')
            lines.append(f"|{c['element']}|{c['check']}|{exp}|{obs}|{res}|")
        lines.append('')
    lines.insert(3, f'总览：{passed}/{total} 个元素通过核对。\n')
    (out / 'figure_verification.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def _rationale(kind):
    return {
        'hist': 'continuous distribution -> histogram (shape/center/spread); ECDF overlaid for exact quantiles',
        'qq': 'normality assessment -> Q-Q against the normal line',
        'box': 'continuous value split by category -> box plot (IQR + Tukey outliers), avoids hiding tails',
        'scatter': 'two continuous variables -> scatter (+OLS) to show association direction/strength',
        'bar': 'single categorical variable -> bar of counts (not pie), sorted lengths comparable',
        'line': 'ordered continuous series -> line for trend',
        'ecdf': 'distribution comparison -> ECDF to read quantiles without binning',
        'heatmap': 'numeric matrix -> heatmap with sequential colour scale and labeled range',
    }.get(kind, kind)


def _write_report(out, case_id, manifest, diagnostics, cfg, units):
    lines = [f'# {case_id} · 科研图表交付（figure manifest）', '',
             f'共生成 {diagnostics["figures_total"]} 张图，成功 {diagnostics["figures_ok"]}，'
             f'失败 {diagnostics["figures_failed"]}。',
             '每张图同时输出可编辑 SVG 矢量图与 300 dpi PNG（3.5 in 单栏宽）。',
             'PNG 便于投稿/报告直接排版；SVG 便于二次编辑。图注与数据来源见下表。', '']
    if diagnostics['errors']:
        lines.append('## 生成失败')
        for e in diagnostics['errors']:
            lines.append(f'- {e["figure"]} ({e["kind"]}): {e["error"]}')
        lines.append('')
    lines.append('## 图表清单')
    lines.append('')
    lines.append('|#|类型|文件|尺寸(px)|DPI|图注|选型理由|')
    lines.append('|---:|---|---|---|---:|---|---|')
    for m in manifest:
        if m.get('status') == 'failed':
            lines.append(f"|{m.get('index','')}|{m['kind']}|(failed)|-|-|{m.get('error','')}|-|")
            continue
        cap = (m.get('caption') or '').replace('|', '/')
        rat = (m.get('rationale') or '').replace('|', '/')
        lines.append(f"|{m['index']}|{m['kind']}|{m['png']}|"
                     f"{m.get('png_width_px','')}x{m.get('png_height_px','')}|{m.get('dpi','')}|"
                     f"{cap}|{rat}|")
    lines.append('')
    lines.append('## 逐图预览与要素')
    for m in manifest:
        if m.get('status') == 'failed':
            continue
        lines.append('')
        lines.append(f"### 图 {m['index']}：{m['kind']} — {m.get('caption','')}")
        lines.append('')
        lines.append(f"![{m['kind']}]({m['png']})")
        lines.append('')
        if m.get('x_title'):
            lines.append(f"- X 轴：{m['x_title']}")
        if m.get('y_title'):
            lines.append(f"- Y 轴：{m['y_title']}")
        if m.get('error_bar'):
            lines.append(f"- 误差表示：{m['error_bar']}")
        if m.get('legend'):
            lines.append(f"- 图例：{'; '.join(str(x.get('label')) for x in m['legend'])}")
        if m.get('colorbar'):
            cb = m['colorbar']
            lines.append(f"- 色标：{cb.get('label')} 范围 {cb.get('vmin')}..{cb.get('vmax')}")
        if m.get('source_note'):
            lines.append(f"- 数据来源：{m['source_note']}")
        lines.append(f"- 选型理由：{m.get('rationale','')}")
        lines.append(f"- 导出：SVG `{m['svg']}`（矢量，可编辑）+ PNG `{m['png']}`（{m.get('dpi')} dpi, {m.get('width_in')} in 宽）")
    (out / 'figures_report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
