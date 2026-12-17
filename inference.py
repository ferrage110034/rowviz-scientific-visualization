"""Transparent, stdlib-only common inference for RowLedger.

The functions return every intermediate quantity needed to recheck a claim.
SciPy is optional and used only for diagnostic p-values, never as a hidden
substitute for a method or for deciding what a missing value means.
"""
import math
from collections import defaultdict
from itertools import combinations
from statistics import fmean

EPS = 1e-14


def _betacf(a, b, x):
    """Continued fraction for the incomplete beta function."""
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    d = 1.0 / max(abs(d), 1e-300) * (1 if d >= 0 else -1)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c
        c = c if abs(c) > 1e-300 else 1e-300
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c
        c = c if abs(c) > 1e-300 else 1e-300
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < EPS:
            break
    return h


def betai(a, b, x):
    """Regularized incomplete beta I_x(a,b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                     + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def t_two_sided_p(t_value, df):
    if df <= 0:
        raise ValueError('t distribution requires positive df')
    return betai(df / 2.0, 0.5, df / (df + t_value * t_value))


def f_upper_tail(f_value, df1, df2):
    if f_value <= 0:
        return 1.0
    return betai(df2 / 2.0, df1 / 2.0, df2 / (df2 + df1 * f_value))


def _gser(a, x):
    ap, total, delta = a, 1.0 / a, 1.0 / a
    for _ in range(1000):
        ap += 1.0
        delta *= x / ap
        total += delta
        if abs(delta) < abs(total) * EPS:
            break
    return total * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gcf(a, x):
    b = x + 1.0 - a
    c = 1.0 / 1e-300
    d = 1.0 / b if abs(b) > 1e-300 else 1e300
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = b + an / c
        c = c if abs(c) > 1e-300 else 1e-300
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < EPS:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def chi2_upper_tail(x, df):
    if x <= 0:
        return 1.0
    a, value = df / 2.0, x / 2.0
    if value < a + 1.0:
        return max(0.0, 1.0 - _gser(a, value))
    return max(0.0, _gcf(a, value))


def t_critical(df, alpha=0.05):
    """Two-sided critical value; bisection on the exact t tail."""
    lo, hi = 0.0, 1.0
    while t_two_sided_p(hi, df) > alpha and hi < 1e8:
        hi *= 2.0
    for _ in range(100):
        mid = (lo + hi) / 2.0
        if t_two_sided_p(mid, df) > alpha:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def normal_critical(alpha=0.05):
    lo, hi = 0.0, 10.0
    def tail(z):
        return math.erfc(z / math.sqrt(2.0))
    for _ in range(100):
        mid = (lo + hi) / 2.0
        if tail(mid) > alpha:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def pearson_with_p(x, y):
    n = len(x)
    if n < 2:
        return None, None, None
    mx, my = fmean(x), fmean(y)
    sxx = sum((v - mx) ** 2 for v in x)
    syy = sum((v - my) ** 2 for v in y)
    if sxx <= 0 or syy <= 0:
        return None, None, None
    r = sum((a - mx) * (b - my) for a, b in zip(x, y)) / math.sqrt(sxx * syy)
    r = max(-1.0, min(1.0, r))
    if abs(r) >= 1.0:
        p = 0.0
    else:
        t = r * math.sqrt((n - 2) / (1 - r * r))
        p = t_two_sided_p(t, n - 2)
    ci = None
    if n > 3 and abs(r) < 1:
        z = math.atanh(r)
        se = 1.0 / math.sqrt(n - 3)
        zc = normal_critical()
        ci = [math.tanh(z - zc * se), math.tanh(z + zc * se)]
    return r, p, ci


def _ranks(values):
    indexed = sorted(enumerate(values), key=lambda pair: pair[1])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(values):
        j = i + 1
        while j < len(values) and indexed[j][1] == indexed[i][1]:
            j += 1
        rank = (i + 1 + j) / 2.0
        for k in range(i, j):
            ranks[indexed[k][0]] = rank
        i = j
    return ranks


def spearman_with_p(x, y):
    if len(x) < 2:
        return None, None
    rx, ry = _ranks(x), _ranks(y)
    r, p, _ = pearson_with_p(rx, ry)
    return r, p


def assumptions(groups):
    """Optional SciPy diagnostics. Failure is reported, not hidden."""
    result = {'scipy_available': False, 'note':
              'Independence and sampling design cannot be established from a table alone.'}
    try:
        from scipy import stats
    except Exception as exc:  # absent dependency or broken installation
        result['reason'] = f'{type(exc).__name__}: {exc}'
        return result
    result['scipy_available'] = True
    result['shapiro'] = []
    for label, values in groups:
        if 3 <= len(values) <= 5000:
            try:
                w, p = stats.shapiro(values)
                result['shapiro'].append({'group': label, 'n': len(values),
                                          'w': float(w), 'p_value': float(p)})
            except Exception as exc:
                result['shapiro'].append({'group': label, 'n': len(values),
                                          'unavailable': f'{type(exc).__name__}: {exc}'})
        else:
            result['shapiro'].append({'group': label, 'n': len(values),
                                      'unavailable': 'n<3 or n>5000'})
    if len(groups) >= 2 and all(len(values) >= 2 for _, values in groups):
        try:
            w, p = stats.levene(*[values for _, values in groups], center='median')
            result['levene'] = {'center': 'median', 'w': float(w), 'p_value': float(p),
                                'df1': len(groups) - 1,
                                'df2': sum(len(values) for _, values in groups) - len(groups)}
        except Exception as exc:
            result['levene'] = {'unavailable': f'{type(exc).__name__}: {exc}'}
    result['note'] = ('Shapiro and Brown-Forsythe-Levene p-values are diagnostic only; '
                      'non-significance is not proof of normality or equal variance.')
    return result


def _level_summary(label, values):
    n = len(values)
    mean = fmean(values) if n else None
    sd = (sum((v - mean) ** 2 for v in values) / (n - 1)) ** 0.5 if n > 1 else None
    return {'group': label, 'n': n, 'mean': mean, 'sd': sd,
            'median': sorted(values)[n // 2] if n % 2 else
                      (sorted(values)[n // 2 - 1] + sorted(values)[n // 2]) / 2 if n else None,
            'min': min(values) if n else None, 'max': max(values) if n else None}


def _mean_ci(mean, se, df):
    if se is None or df <= 0:
        return None
    margin = t_critical(df) * se
    return [mean - margin, mean + margin]


def group_test(rows, field, by, method='auto'):
    grouped = defaultdict(list)
    group_missing, value_missing = [], []
    for row in rows:
        if row[by] is None:
            group_missing.append(row['_row'])
            continue
        if row[field] is None:
            value_missing.append(row['_row'])
            continue
        grouped[str(row[by])].append((row['_row'], float(row[field])))
    groups = [(label, [v for _, v in values]) for label, values in sorted(grouped.items())]
    if len(groups) < 2:
        raise ValueError(f'{field}: need at least two groups with valid observations')
    k = len(groups)
    names = [label for label, _ in groups]
    values = [values for _, values in groups]
    summaries = [_level_summary(label, vals) for label, vals in groups]
    check = assumptions(groups)
    requested = method
    if method == 'auto':
        if not check['scipy_available']:
            method = 'welch' if k == 2 else 'anova'
            selection = ('SciPy unavailable; using Welch for two groups and ANOVA for '
                         'three or more groups. Inspect group spreads before reporting.')
        else:
            shapiro_entries = check.get('shapiro', [])
            normal = bool(shapiro_entries) and all(
                entry.get('p_value') is not None and entry['p_value'] >= 0.05
                for entry in shapiro_entries)
            lev = check.get('levene', {}).get('p_value')
            if not normal:
                method = 'kruskal'
                selection = 'At least one Shapiro p < 0.05 or normality was not assessable.'
            elif lev is not None and lev < 0.05:
                method = 'welch' if k == 2 else 'welch_anova'
                selection = 'Levene p < 0.05; using a variance-unequal mean test.'
            else:
                method = 'student' if k == 2 else 'anova'
                selection = 'No Shapiro/Levene p < 0.05 at the 0.05 diagnostic threshold.'
    else:
        selection = 'Explicitly requested method; the caller is responsible for its assumptions.'
    if method not in {'student', 'welch', 'anova', 'welch_anova', 'kruskal'}:
        raise ValueError('Unknown group test method: ' + method)
    if method in {'student', 'welch'} and k != 2:
        raise ValueError('Student/Welch t-test requires exactly two groups')
    if method in {'student', 'welch'} and any(s['n'] < 2 for s in summaries):
        raise ValueError('Each group needs at least two observations for a t-test')
    if method in {'anova', 'welch_anova'} and any(s['n'] < 2 for s in summaries):
        raise ValueError('Each group needs at least two observations for ANOVA')
    result = {'kind': 'group_difference', 'field': field, 'by': by,
              'requested_method': requested, 'method': method,
              'method_selection': selection, 'groups': summaries,
              'n_total': sum(s['n'] for s in summaries),
              'excluded_group_missing': group_missing,
              'excluded_value_missing': value_missing,
              'assumptions': check}
    if method in {'student', 'welch'}:
        x, y = values
        n1, n2 = len(x), len(y)
        m1, m2 = fmean(x), fmean(y)
        s1, s2 = (sum((v - m1) ** 2 for v in x) / (n1 - 1)) ** 0.5, \
                 (sum((v - m2) ** 2 for v in y) / (n2 - 1)) ** 0.5
        if method == 'student':
            sp2 = ((n1 - 1) * s1 * s1 + (n2 - 1) * s2 * s2) / (n1 + n2 - 2)
            se, df = (sp2 * (1 / n1 + 1 / n2)) ** 0.5, n1 + n2 - 2
        else:
            a, b = s1 * s1 / n1, s2 * s2 / n2
            se = math.sqrt(a + b)
            df = (a + b) ** 2 / (a * a / (n1 - 1) + b * b / (n2 - 1))
        diff = m1 - m2
        stat = diff / se if se > 0 else None
        p = t_two_sided_p(stat, df) if stat is not None else (0.0 if diff else 1.0)
        pooled = math.sqrt(((n1 - 1) * s1 * s1 + (n2 - 1) * s2 * s2) /
                           (n1 + n2 - 2))
        result.update(mean_difference=diff, t_statistic=stat, df=df, p_value=p,
                      mean_difference_ci95=_mean_ci(diff, se, df),
                      effect_size='cohen_d',
                      effect_value=diff / pooled if pooled > 0 else None)
    elif method in {'anova', 'welch_anova'}:
        n_total = sum(len(v) for v in values)
        grand = fmean([v for vals in values for v in vals])
        if method == 'anova':
            ssb = sum(len(v) * (fmean(v) - grand) ** 2 for v in values)
            ssw = sum(sum((x - fmean(v)) ** 2 for x in v) for v in values)
            df1, df2 = k - 1, n_total - k
            F = (ssb / df1) / (ssw / df2) if ssw > 0 else (0.0 if ssb == 0 else None)
            p = f_upper_tail(F, df1, df2) if F is not None else (1.0 if ssb == 0 else 0.0)
            result.update(f_statistic=F, df1=df1, df2=df2, p_value=p,
                          ss_between=ssb, ss_within=ssw,
                          effect_size='eta_squared',
                          effect_value=ssb / (ssb + ssw) if ssb + ssw > 0 else None)
        else:
            weights = []
            for v in values:
                variance = sum((x - fmean(v)) ** 2 for x in v) / (len(v) - 1)
                weights.append(len(v) / variance if variance > 0 else None)
            if any(w is None or not math.isfinite(w) or w <= 0 for w in weights):
                raise ValueError('Welch ANOVA needs positive within-group variance')
            total_w = sum(weights)
            weighted_mean = sum(w * fmean(v) for w, v in zip(weights, values)) / total_w
            a_term = sum(w * (fmean(v) - weighted_mean) ** 2
                         for w, v in zip(weights, values)) / (k - 1)
            b_term = 1 + 2 * (k - 2) / (k * k - 1) * sum(
                (1 - w / total_w) ** 2 / (len(v) - 1)
                for w, v in zip(weights, values))
            F = a_term / b_term
            denom = 3 * sum((1 - w / total_w) ** 2 / (len(v) - 1)
                            for w, v in zip(weights, values))
            df2 = (k * k - 1) / denom if denom > 0 else None
            p = f_upper_tail(F, k - 1, df2) if df2 else None
            result.update(f_statistic=F, df1=k - 1, df2=df2, p_value=p,
                          weights=weights, weighted_mean=weighted_mean,
                          effect_size='eta_squared_descriptive',
                          effect_value=sum((fmean(v) - grand) ** 2 * len(v)
                                           for v in values) /
                          sum((x - grand) ** 2 for v in values for x in v)
                          if sum((x - grand) ** 2 for v in values for x in v) > 0 else None)
    else:
        flat = [(label, x) for label, vals in groups for x in vals]
        ranks = _ranks([x for _, x in flat])
        n_total = len(flat)
        sums = defaultdict(float)
        counts = defaultdict(int)
        for (label, _), rank in zip(flat, ranks):
            sums[label] += rank
            counts[label] += 1
        H = 12.0 / (n_total * (n_total + 1)) * sum(
            sums[label] ** 2 / counts[label] for label in names) - 3 * (n_total + 1)
        ties = defaultdict(int)
        for _, x in flat:
            ties[x] += 1
        correction = 1 - sum(t ** 3 - t for t in ties.values()) / (n_total ** 3 - n_total)
        H = H / correction if correction > 0 else 0.0
        df = k - 1
        p = chi2_upper_tail(H, df)
        eps = (H - k + 1) / (n_total - k) if n_total > k else None
        result.update(h_statistic=H, df=df, p_value=p,
                      effect_size='epsilon_squared',
                      effect_value=max(0.0, eps) if eps is not None else None,
                      tie_correction=correction)
    return result


def pairwise_tests(rows, field, by, method=None, correction='holm'):
    """Pairwise post-hoc comparisons for a grouped field.

    Returns a list of {a, b, p_value, p_adjusted, method, statistic} for every
    unordered pair of groups with valid observations. This is what feeds the
    significance brackets: only a real pairwise p-value ever becomes a mark.

    * method: 'mwu' (Mann-Whitney U, normal approx), 'welch' (Welch t), or None to
      fall back to 'welch' for continuous data (documented in the result).
    * correction: 'holm' (default) or 'none'. Holm keeps family-wise error honest
      across the pairs, and the result records which correction was applied.
    """
    grouped = defaultdict(list)
    for row in rows:
        if row[by] is None or row[field] is None:
            continue
        grouped[str(row[by])].append(float(row[field]))
    labels = sorted(grouped)
    if len(labels) < 2:
        return []
    method = method or 'welch'
    out = []
    for i, j in combinations(range(len(labels)), 2):
        a, b = labels[i], labels[j]
        x, y = grouped[a], grouped[b]
        if len(x) < 2 or len(y) < 2:
            continue
        if method == 'mwu':
            stat, p = _mann_whitney(x, y)
        else:
            stat, p, _df = _welch_components(x, y)
        out.append({'a': a, 'b': b, 'method': method, 'statistic': stat,
                    'p_value': p, 'n_a': len(x), 'n_b': len(y)})
    if correction == 'holm' and out:
        ordered = sorted(range(len(out)), key=lambda k: out[k]['p_value'])
        m = len(out)
        prev = 0.0
        for rank, idx in enumerate(ordered):
            adj = min(1.0, (m - rank) * out[idx]['p_value'])
            adj = max(adj, prev)
            out[idx]['p_adjusted'] = adj
            prev = adj
        for item in out:
            item['p_raw'] = item['p_value']
            item['p_value'] = item['p_adjusted']
    else:
        for item in out:
            item['p_adjusted'] = item['p_value']
    return out


def _welch_components(x, y):
    n1, n2 = len(x), len(y)
    m1, m2 = fmean(x), fmean(y)
    v1 = sum((v - m1) ** 2 for v in x) / (n1 - 1)
    v2 = sum((v - m2) ** 2 for v in y) / (n2 - 1)
    a, b = v1 / n1, v2 / n2
    se = math.sqrt(a + b)
    if se == 0:
        return 0.0, 1.0 if m1 == m2 else 0.0, n1 + n2 - 2
    t = (m1 - m2) / se
    df = (a + b) ** 2 / (a * a / (n1 - 1) + b * b / (n2 - 1)) if (a or b) else n1 + n2 - 2
    return t, t_two_sided_p(t, df), df


def _mann_whitney(x, y):
    """Two-sided Mann-Whitney U with tie-corrected normal approximation."""
    combined = [(v, 0) for v in x] + [(v, 1) for v in y]
    combined.sort(key=lambda t: t[0])
    ranks = [0.0] * len(combined)
    i = 0
    while i < len(combined):
        k = i
        while k + 1 < len(combined) and combined[k + 1][0] == combined[i][0]:
            k += 1
        avg = (i + k) / 2.0 + 1
        for m in range(i, k + 1):
            ranks[m] = avg
        i = k + 1
    n1, n2 = len(x), len(y)
    r1 = sum(r for r, (v, g) in zip(ranks, combined) if g == 0)
    u1 = r1 - n1 * (n1 + 1) / 2.0
    u = min(u1, n1 * n2 - u1)
    mean_u = n1 * n2 / 2.0
    # tie correction
    tie_term = 0.0
    i = 0
    while i < len(combined):
        k = i
        while k + 1 < len(combined) and combined[k + 1][0] == combined[i][0]:
            k += 1
        t = k - i + 1
        tie_term += t ** 3 - t
        i = k + 1
    n = n1 + n2
    var = n1 * n2 / 12.0 * ((n + 1) - tie_term / (n * (n - 1)))
    if var <= 0:
        return u, 1.0
    z = (u - mean_u) / math.sqrt(var)
    p = 2 * (1 - _norm_cdf(abs(z)))
    return u, max(0.0, min(1.0, p))


def _norm_cdf(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def categorical_summary(rows, fields):
    out = []
    for field in fields:
        bucket = defaultdict(list)
        for row in rows:
            label = '(missing)' if row[field] is None else str(row[field])
            bucket[label].append(row['_row'])
        levels = [{'value': label, 'count': len(ids), 'rows': ids}
                  for label, ids in sorted(bucket.items(), key=lambda kv: (-len(kv[1]), kv[0]))]
        out.append({'field': field, 'n': len(rows), 'distinct': len(levels),
                    'levels': levels})
    return out


def _inverse(matrix):
    n = len(matrix)
    aug = [list(map(float, row)) + [1.0 if i == j else 0.0 for j in range(n)]
           for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        scale = max(1.0, max(abs(aug[r][col]) for r in range(n)))
        if abs(aug[pivot][col]) <= 1e-12 * scale:
            return None
        aug[col], aug[pivot] = aug[pivot], aug[col]
        div = aug[col][col]
        aug[col] = [v / div for v in aug[col]]
        for row in range(n):
            if row != col and aug[row][col] != 0:
                factor = aug[row][col]
                aug[row] = [a - factor * b for a, b in zip(aug[row], aug[col])]
    return [row[n:] for row in aug]


def run_ols(rows, spec, numeric):
    y = spec['y']
    predictors = list(spec.get('predictors', []))
    categorical = list(spec.get('categorical', []))
    if y not in numeric:
        raise ValueError(f'Regression outcome {y!r} is not a numeric field')
    if not predictors and not categorical:
        raise ValueError('Regression needs at least one predictor')
    if any(p not in numeric for p in predictors):
        raise ValueError('Numeric predictors must be listed in plan numeric fields: ' + str(predictors))
    complete, dropped = [], []
    for row in rows:
        missing = [field for field in [y, *predictors, *categorical]
                   if row.get(field) is None]
        if missing:
            dropped.append({'row': row['_row'], 'missing': missing})
        else:
            complete.append(row)
    n = len(complete)
    terms = ['intercept']
    data_columns = [[1.0] * n]
    for field in predictors:
        terms.append(field)
        data_columns.append([float(row[field]) for row in complete])
    references = {}
    for field in categorical:
        levels = sorted({str(row[field]) for row in complete})
        references[field] = levels[0] if levels else None
        for level in levels[1:]:
            terms.append(f'{field}={level}')
            data_columns.append([1.0 if str(row[field]) == level else 0.0 for row in complete])
    p = len(terms)
    if n <= p:
        raise ValueError(f'Regression has {p} parameters but only {n} complete rows')
    X = [[data_columns[j][i] for j in range(p)] for i in range(n)]
    yv = [float(row[y]) for row in complete]
    xtx = [[sum(X[i][a] * X[i][b] for i in range(n)) for b in range(p)] for a in range(p)]
    xty = [sum(X[i][a] * yv[i] for i in range(n)) for a in range(p)]
    inv = _inverse(xtx)
    if inv is None:
        raise ValueError('Design matrix is singular/collinear; remove redundant predictors')
    beta = [sum(inv[a][b] * xty[b] for b in range(p)) for a in range(p)]
    fitted = [sum(X[i][j] * beta[j] for j in range(p)) for i in range(n)]
    residuals = [yv[i] - fitted[i] for i in range(n)]
    sse = sum(v * v for v in residuals)
    mean_y = fmean(yv)
    sst = sum((v - mean_y) ** 2 for v in yv)
    df_res = n - p
    df_model = p - 1
    sigma2 = sse / df_res
    r2 = 1 - sse / sst if sst > 0 else None
    adj = 1 - (1 - r2) * (n - 1) / df_res if r2 is not None else None
    rmse = math.sqrt(sigma2)
    f_stat = ((sst - sse) / df_model) / sigma2 if df_model > 0 and sigma2 > 0 else None
    f_p = f_upper_tail(f_stat, df_model, df_res) if f_stat is not None else None
    coefs = []
    for index, name in enumerate(terms):
        se = math.sqrt(max(0.0, sigma2 * inv[index][index]))
        tval = beta[index] / se if se > 0 else None
        pval = t_two_sided_p(tval, df_res) if tval is not None else None
        margin = t_critical(df_res) * se if se > 0 else None
        coefs.append({'term': name, 'estimate': beta[index], 'std_error': se,
                      't_statistic': tval, 'p_value': pval,
                      'ci95': [beta[index] - margin, beta[index] + margin]
                      if margin is not None else None})
    aic = n * math.log(sse / n) + 2 * p if sse > 0 else None
    bic = n * math.log(sse / n) + p * math.log(n) if sse > 0 else None
    return {'kind': 'ols_regression', 'outcome': y, 'predictors': predictors,
            'categorical': categorical, 'categorical_reference': references,
            'n_complete': n, 'n_excluded': len(dropped), 'excluded': dropped,
            'df_model': df_model, 'df_residual': df_res, 'r_squared': r2,
            'adjusted_r_squared': adj, 'rmse': rmse, 'sse': sse, 'sst': sst,
            'f_statistic': f_stat, 'f_p_value': f_p, 'aic': aic, 'bic': bic,
            'coefficients': coefs,
            'note': ('Complete-case OLS. R2 and p-values do not prove linearity, '
                     'independence, homoscedasticity or residual normality.')}
