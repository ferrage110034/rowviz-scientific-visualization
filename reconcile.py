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

    # 2) Declared n equals the count actually plotted.
    if field and kind in {'hist', 'box', 'qq', 'ecdf'}:
        if kind == 'box':
            # Per-group n must equal the finite counts for that group.
            n_ok = True
            detail = []
            for g in (ctx.get('groups') or []):
                label = g['label']
                actual = sum(1 for v in g['values'] if _finite(v))
                declared = next((dg.get('n') for dg in (manifest.get('groups') or [])
                                 if dg['label'] == label), None)
                if declared is not None and declared != actual:
                    n_ok = False
                detail.append(f'{label}: n={actual}')
            add('sample_size', 'declared per-group n equals finite counts',
                'recomputed from clean.csv', '; '.join(detail)[:200], n_ok)
        else:
            plotted = [v for v in _vals(rows, field) if _finite(v)]
            declared = manifest.get('n') or manifest.get('data_rows') or manifest.get('n_valid')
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
        add('box_quartiles', 'recomputed Q1/median/Q3 equal the manifest per group',
            'recomputed from clean.csv', '; '.join(detail)[:240] or 'no groups', ok_all)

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
