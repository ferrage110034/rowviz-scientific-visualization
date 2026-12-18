"""Auditable descriptive statistics for independent records or descriptive counts only."""
import itertools
import math
import sqlite3
import statistics as st
from collections import defaultdict
from contextlib import closing

from inference import pearson_with_p, spearman_with_p


def describe(values):
    x = sorted(v for v in values if v is not None)
    n = len(x)
    def q(p):
        h = (n - 1) * p
        return x[int(h)] + (h % 1) * (x[math.ceil(h)] - x[int(h)])
    sd = st.stdev(x) if n > 1 else None
    mean = st.fmean(x) if n else None
    skew = kurtosis = None
    if n > 2 and sd and sd > 0:
        skew = n / ((n - 1) * (n - 2)) * sum(((v - mean) / sd) ** 3 for v in x)
    if n > 3 and sd and sd > 0:
        kurtosis = (n * (n + 1) / ((n - 1) * (n - 2) * (n - 3))
                    * sum(((v - mean) / sd) ** 4 for v in x)
                    - 3 * (n - 1) ** 2 / ((n - 2) * (n - 3)))
    return dict(n=n, missing=len(values) - n, mean=mean,
                sd=sd, median=st.median(x) if n else None,
                min=x[0] if n else None, q1=q(.25) if n else None,
                q3=q(.75) if n else None, max=x[-1] if n else None,
                skewness=skew, excess_kurtosis=kurtosis)


def duplicates(rows, fields):
    index = defaultdict(list)
    for r in rows:
        index[tuple(r[k] for k in fields)].append(r['_row'])
    return [v for v in index.values() if len(v) > 1]


def prepare(rows, cfg):
    fields = list(cfg['map'])
    cols = cfg['numeric']
    req = cfg.get('required', [])
    group = cfg.get('group')
    key = cfg.get('key', [])
    if not cols or len(set(cols)) != len(cols) or '_row' in fields:
        raise ValueError('Need distinct numeric fields and no reserved _row')
    unknown = set(cols + req + key + ([group] if group else [])) - set(fields)
    if unknown:
        raise ValueError(f'Unknown fields {unknown}')
    def dist(records):
        return {k: describe([r[k] for r in records]) for k in cols}
    info = {'before': dist(rows), 'n_input': len(rows), 'excluded': {}}
    if key:
        info['repeated_key'] = duplicates(rows, key)
        info['missing_key'] = [r['_row'] for r in rows if any(r[k] is None for k in key)]
    kept = []
    for r in rows:
        missing = [k for k in req if r[k] is None]
        if missing:
            info['excluded'][r['_row']] = {'missing_required': missing}
        else:
            kept.append(r)
    info.update(n_eligible=len(kept), eligible=dist(kept),
                duplicates_all=duplicates(rows, fields))
    sets = duplicates(kept, fields)
    extra = {i for s in sets for i in s[1:]}
    unique = [r for r in kept if r['_row'] not in extra]
    info.update(eligible_duplicate_sets=sets,
                sensitivity_first_only=dist(unique), n_first_only=len(unique))
    if cfg.get('dedup', False):
        if not cfg.get('dedup_reason'):
            raise ValueError('Explicit dedup_reason required before removing records')
        for s in sets:
            for i in s[1:]:
                info['excluded'][i] = {'duplicate_of': s[0]}
        kept = unique
    if not kept or len(kept) + len(info['excluded']) != len(rows):
        raise ValueError('No eligible data or inconsistent exclusion ledger')
    info.update(n_clean=len(kept), after=dist(kept))
    return kept, info


def summarize(rows, cfg):
    cols, group = cfg['numeric'], cfg.get('group')
    by = defaultdict(list)
    if group:
        for r in rows:
            by[r[group]].append(r)
    summaries, checks = [], []
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE TABLE obs (rid INTEGER, val REAL)')
        for scope, label, records in [('all', None, rows)] + [('group', k, v) for k, v in by.items()]:
            for col in cols:
                pairs = [(r['_row'], r[col]) for r in records]
                s = describe([v for _, v in pairs])
                db.execute('DELETE FROM obs')
                db.executemany('INSERT INTO obs VALUES (?,?)', pairs)
                n, avg, lo, hi = db.execute('SELECT count(val),avg(val),min(val),max(val) FROM obs').fetchone()
                ok = n == s['n'] and lo == s['min'] and hi == s['max']
                if n:
                    ok = ok and math.isclose(avg, s['mean'], rel_tol=1e-10, abs_tol=1e-12)
                if not ok:
                    raise ArithmeticError(f'SQL cross-check failed: {label} {col}')
                code = 'S%04d' % (1 + len(summaries))
                checks.append(dict(id=code, sql_n=n, sql_mean=avg, min=lo, max=hi))
                outliers = []
                fence = None
                if n >= 4:
                    w = 1.5 * (s['q3'] - s['q1'])
                    fence = [s['q1'] - w, s['q3'] + w]
                    outliers = [i for i, v in pairs
                                if v is not None and not fence[0] <= v <= fence[1]]
                summaries.append(dict(id=code, scope=scope, group=label, field=col,
                                      unit=cfg.get('units', {}).get(col, ''), **s,
                                      rows=[i for i, v in pairs if v is not None],
                                      fence=fence, flagged_rows=outliers))
    if group:
        for s in summaries[:len(cols)]:
            subsets = [d for d in summaries if d['scope'] == 'group' and d['field'] == s['field']]
            if sorted(i for d in subsets for i in d['rows']) != s['rows']:
                raise ArithmeticError('Group partition mismatch')
    pairs = []
    for x, y in itertools.combinations(cols, 2):
        valid = [r for r in rows if r[x] is not None and r[y] is not None]
        a, b = [r[x] for r in valid], [r[y] for r in valid]
        pr, pp, pci = pearson_with_p(a, b)
        sr, sp = spearman_with_p(a, b)
        pairs.append(dict(x=x, y=y, n=len(valid), rows=[r['_row'] for r in valid],
                          pearson_r=pr, pearson_p=pp, pearson_ci95=pci,
                          spearman_r=sr, spearman_p=sp,
                          reason=None if pr is not None else 'constant or fewer than two complete pairs'))
    return summaries, checks, pairs
