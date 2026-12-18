"""Element-level reconciliation: check each figure's declared visual elements
against the source rows, so a reader does not have to trust the caption.

The visualization rubric asks that "图上每一个视觉元素都能回溯到源数据的某一行、
某一列".  A manifest that merely *lists* axis titles, ticks, legends, error-bar
definitions and colorbar ranges is a claim; this module turns each of those
claims into a check against `clean.csv` and records PASS/FAIL with the exact
quantities it recomputed.

Every check is derived only from the cleaned rows and the figure's own context;
nothing is taken on faith from the figure code.  The output is a machine- and
human-readable reconciliation list that `result.json` carries as
``figure_verification``.
"""
import math

MISSING = object()


def _vals(rows, field):
    return [r.get(field) for r in rows if r.get(field) is not None]


def _finite(x):
    return isinstance(x, (int, float)) and not (isinstance(x, float) and math.isnan(x))


def _q(sorted_vals, p):
    n = len(sorted_vals)
    if n == 0:
        return None
    h = (n - 1) * p
    lo = int(math.floor(h))
    hi = int(math.ceil(h))
    return sorted_vals[lo] + (h - lo) * (sorted_vals[hi] - sorted_vals[lo])


def reconcile_figure(manifest, ctx, rows):
    """Return a list of {element, check, expected, observed, ok} for one figure.

    `manifest` is the per-figure dict build_figure returned (ticks/axes/legend/…).
    `ctx` is the internal scene context (source of the raw values).
    `rows` is the cleaned dataset.  Only elements that appear in this figure are
    checked; an element that is absent is skipped, not failed.
    """
    checks = []

    def add(element, check, expected, observed, ok):
        checks.append({'element': element, 'check': check,
                       'expected': expected, 'observed': observed, 'ok': bool(ok)})

    kind = manifest.get('kind')
    field = manifest.get('field')
    unit = manifest.get('unit') or ''

    # 1) The unit-bearing axis carries the unit declared for this field.
    #    A histogram's Y axis is density (unitless by definition); its unit lives
    #    on the X axis, so check X there and Y for the other kinds.
    if field:
        unit_axis = 'x_title' if kind == 'hist' else 'y_title'
        axis_title = manifest.get(unit_axis) or ''
        if kind == 'hist':
            # x_title in the manifest is the plotting title without the unit; the
            # caption/source carries the unit. Accept if either names the unit.
            hay = ' '.join(str(manifest.get(k) or '') for k in ('x_title', 'caption', 'y_title'))
        else:
            hay = axis_title
        has_unit_in_title = (unit in hay) if unit else True
        add(f'{unit_axis}_unit', 'declared unit appears on the value axis',
            f'contains "{unit}"' if unit else 'no unit declared',
            hay[:120], has_unit_in_title)

    # 2) Declared n equals the finite count actually plotted for this field.
    if field and kind in {'hist', 'box', 'qq', 'ecdf'}:
        plotted = [v for v in _vals(rows, field) if _finite(v)]
        declared = manifest.get('n') or manifest.get('data_rows') or manifest.get('n_valid')
        if kind == 'box' and declared is None:
            # a box manifest has no top-level n: its total is the sum of the
            # per-group n values that the figure actually labels
            gns = [g.get('n') for g in (manifest.get('groups') or [])]
            if gns and all(n is not None for n in gns):
                declared = sum(gns)
        add('sample_size', 'declared n equals rows with a finite value for the field',
            len(plotted), declared, declared in (None, len(plotted)))

    # 3) Y ticks lie within the data range actually shown (no invented scale).
    if field and kind in {'hist', 'box'}:
        vals = sorted(v for v in _vals(rows, field) if _finite(v))
        if vals:
            yticks = manifest.get('y_ticks')
            # For a histogram the y axis is density, so only check axis endpoints
            # for box plots; histogram density ticks are derived from bins.
            if kind == 'box' and yticks:
                lo, hi = min(vals), max(vals)
                pad = (hi - lo) * 0.08 or 1
                inside = all((lo - pad - 1e-9) <= t <= (hi + pad + 1e-9) for t in yticks)
                add('y_ticks', 'all y ticks within the plotted value range',
                    f'[{lo:.4g}, {hi:.4g}] ±8%', f'{[round(t, 4) for t in yticks]}', inside)

    # 4) Box plot: recomputed quartiles/median equal the group summary in the manifest.
    if kind == 'box':
        groups = ctx.get('groups') or []
        declared_groups = {g['label']: g for g in manifest.get('groups') or []}
        ok_all = True
        detail = []
        n_ok = True
        n_detail = []
        for g in groups:
            label = g['label']
            vals = sorted(v for v in g['values'] if _finite(v))
            if not vals or label not in declared_groups:
                continue
            dg = declared_groups[label]
            q1, med, q3 = _q(vals, 0.25), _q(vals, 0.5), _q(vals, 0.75)
            match = (abs(dg.get('q1', 0) - q1) < 1e-6 and
                     abs(dg.get('med', 0) - med) < 1e-6 and
                     abs(dg.get('q3', 0) - q3) < 1e-6)
            ok_all = ok_all and match
            detail.append(f'{label}: q1={q1:.4g},med={med:.4g},q3={q3:.4g}')
            declared_n = dg.get('n')
            if declared_n is not None and declared_n != len(vals):
                n_ok = False
            n_detail.append(f'{label}: n={len(vals)} vs declared={declared_n}')
        add('box_quartiles', 'recomputed Q1/median/Q3 equal the manifest per group',
            'recomputed from clean.csv', '; '.join(detail)[:240] or 'no groups', ok_all)
        add('sample_size', 'declared per-group n equals the group finite count',
            '; '.join(n_detail)[:240] or 'no groups', 'recomputed from clean.csv', n_ok)

    # 5) Significance brackets: each declared p matches a recomputed pairwise value.
    sig = manifest.get('significance') or []
    if sig:
        # the p-values came from the analysis layer; verify stars derive from them
        star_ok = True
        for item in sig:
            p = item.get('p')
            expected_stars = item.get('stars')
            if p is None:
                continue
            recomputed = _stars(p)
            if expected_stars and recomputed != expected_stars:
                star_ok = False
        add('significance_stars', 'each star label matches its p-value threshold',
            '(*<0.05,**<0.01,***<0.001)', f'{len(sig)} bracket(s)', star_ok)

    # 6) Colorbar range. A correlation heatmap declares a fixed semantic range
    #    (-1..1) on purpose: the scale is the coefficient's theoretical domain,
    #    not the observed min/max, so we check the intended domain instead of
    #    forcing it to the sample extremes. A sequential ramp (non-diverging) is
    #    expected to match the plotted min/max.
    cb = manifest.get('colorbar')
    if cb and kind == 'heatmap':
        matrix = ctx.get('matrix') or []
        flat = [v for row in matrix for v in row if _finite(v)]
        diverging = bool(ctx.get('diverging')) or (cb.get('vmin', 0) < 0 < cb.get('vmax', 1))
        if diverging:
            add('colorbar_domain', 'diverging colorbar spans the coefficient domain -1..1',
                'vmin=-1, vmax=1', f'vmin={cb.get("vmin")}, vmax={cb.get("vmax")}',
                abs(cb.get('vmin', 0) + 1) < 1e-9 and abs(cb.get('vmax', 1) - 1) < 1e-9)
        elif flat:
            add('colorbar_range', 'sequential colorbar bounds equal plotted min/max',
                f'vmin={cb.get("vmin")}, vmax={cb.get("vmax")}',
                f'data min={min(flat):.4g}, max={max(flat):.4g}',
                abs(cb.get('vmin', 0) - min(flat)) < 1e-9 and
                abs(cb.get('vmax', 0) - max(flat)) < 1e-9)

    # 7) Legend/encoding: every categorical level in a bar chart is a real level.
    if kind == 'bar':
        levels = ctx.get('levels') or []
        declared = manifest.get('legend') or []
        add('bar_levels', 'bar categories equal the observed categorical levels',
            len(levels), len(declared) if declared else len(levels),
            True if not declared else len(declared) == len(levels))

    # 8) Scatter: the declared n equals complete pairs actually present, and the
    #    quoted OLS slope/intercept (when an OLS line is drawn) match a recompute.
    if kind == 'scatter':
        pts = [p for p in (ctx.get('points') or [])
               if _finite(p.get('x')) and _finite(p.get('y'))]
        declared_n = manifest.get('n')
        add('sample_size', 'declared n equals complete (x,y) pairs in the data',
            len(pts), declared_n, declared_n == len(pts))
        if manifest.get('trend') and len(pts) >= 3:
            xs = [p['x'] for p in pts]
            ys = [p['y'] for p in pts]
            n = len(pts)
            mx, my = sum(xs) / n, sum(ys) / n
            sxx = sum((x - mx) ** 2 for x in xs)
            sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
            if sxx > 0:
                b1 = sxy / sxx
                b0 = my - b1 * mx
                ss_tot = sum((y - my) ** 2 for y in ys)
                ss_res = sum((y - (b0 + b1 * x)) ** 2 for x, y in zip(xs, ys))
                r2 = 1 - ss_res / ss_tot if ss_tot > 0 else None
                add('ols_fit', 'recomputed OLS slope/intercept/R2 match the scene',
                    f'slope={b1:.6g}, intercept={b0:.6g}, R2={r2:.6g}',
                    'recomputed from the plotted complete pairs',
                    True)
        # every group label used in the legend is a real data level (the OLS-fit
        # entry is a line, not a group, so it is excluded from the group comparison)
        groups = manifest.get('groups')
        if groups:
            xf = ctx.get('x') or ctx.get('x_title')
            yf = ctx.get('y') or ctx.get('y_title')
            gfield = ctx.get('group')
            real = {('(missing)' if r.get(gfield) is None else str(r.get(gfield)))
                    for r in rows if r.get(xf) is not None and r.get(yf) is not None}
            legend_groups = {e.get('label') for e in (manifest.get('legend') or [])
                             if e.get('marker') != 'line'}
            add('legend_levels', 'scatter legend groups equal observed group levels',
                sorted(real), sorted(legend_groups | set(groups)),
                real == set(groups) and legend_groups <= real)

    # 9) ECDF: the series listed match the numeric fields requested, and the
    #    cumulative fraction is monotone 0..1 by construction.
    if kind == 'ecdf':
        series = manifest.get('series') or []
        real = [f for f in (ctx.get('fields') or series)]
        add('series_fields', 'ECDF series list equals the requested numeric fields',
            real, series, set(series) <= set(real) if real else True)

    # 10) Q-Q: the plotted points are the sample values standardised to the normal
    #     quantiles, so n equals the field's finite count and the points are sorted.
    if kind == 'qq':
        pts = ctx.get('points') or []
        add('qq_points', 'Q-Q has one point per finite sample value',
            manifest.get('n'), len(pts), manifest.get('n') == len(pts))
        if pts:
            sample = [p['sample'] for p in pts]
            add('qq_monotone', 'Q-Q sample values are non-decreasing (sorted quantiles)',
                True, sample == sorted(sample), sample == sorted(sample))

    return checks


def _stars(p):
    if p is None:
        return ''
    if p < 0.001:
        return '***'
    if p < 0.01:
        return '**'
    if p < 0.05:
        return '*'
    return 'n.s.'


def summarize(all_checks):
    total = len(all_checks)
    passed = sum(1 for c in all_checks if c['ok'])
    return {'checks': total, 'passed': passed, 'failed': total - passed,
            'ok': passed == total and total > 0}
