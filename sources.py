"""Read-only, explicit tabular sources. No schema or dataset guessing."""
import csv
import hashlib
import json
import math
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path


def dump(path, obj):
    text = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)
    path.write_text(text + '\n', encoding='utf-8')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def database(path, sql=None, params=()):
    uri = Path(path).resolve(strict=True).as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        if sql is not None:
            if sql.strip().split(None, 1)[0].lower() not in ('select', 'with'):
                raise ValueError('Supply a single SELECT or WITH ... SELECT')
            cur = db.execute(sql, params)
            return [c[0] for c in cur.description], cur.fetchall()
        meta = {}
        for name, kind in db.execute("SELECT name,type FROM sqlite_master WHERE type IN ('table','view') ORDER BY name"):
            quoted = '"' + name.replace('"', '""') + '"'
            meta[name] = dict(kind=kind, fields=db.execute('PRAGMA table_info(' + quoted + ')').fetchall(),
                              foreign_keys=db.execute('PRAGMA foreign_key_list(' + quoted + ')').fetchall())
            if kind == 'table':
                meta[name]['n'] = db.execute('SELECT count(*) FROM ' + quoted).fetchone()[0]
        return meta


def load(spec, base):
    path = base / spec['path']
    meta = dict(path=spec['path'], sha256=sha(path))
    if 'sql' in spec:
        meta.update(schema=database(path), sql=spec['sql'], params=spec.get('params', []))
        names, records = database(path, spec['sql'], meta['params'])
    elif path.suffix.lower() in {'.json', '.jsonl'}:
        if path.suffix.lower() == '.jsonl':
            items = [json.loads(line) for line in path.read_text(encoding='utf-8-sig').splitlines()
                     if line.strip()]
        else:
            items = read_json(path)
        for key in spec.get('keys', []):
            items = items[key]
        if not isinstance(items, list) or not items or not all(isinstance(x, dict) for x in items):
            raise ValueError('Expected nonempty JSON list of objects; check keys')
        names = list(dict.fromkeys(k for r in items for k in r))
        records = [[r.get(k) for k in names] for r in items]
    elif path.suffix.lower() in {'.db', '.sqlite', '.sqlite3'}:
        raise ValueError('SQLite source requires an explicit read-only "sql" query')
    else:
        delim = spec.get('delimiter', '\t' if path.suffix.lower() == '.tsv' else ',')
        blank_lines = 0
        with path.open(encoding=spec.get('encoding', 'utf-8-sig'), newline='') as f:
            reader = csv.reader(f, delimiter=delim, strict=True)
            if 'names' in spec:
                if spec.get('header', False):
                    for row in reader:
                        if row:
                            break
                        blank_lines += 1
                names = spec['names']
            else:
                names = []
                for row in reader:
                    if row:
                        names = row
                        break
                    blank_lines += 1
            records = []
            for row in reader:
                if not row:
                    blank_lines += 1
                    continue
                records.append(row)
        meta['blank_lines_skipped'] = blank_lines
    if not names or len(set(names)) != len(names) or not all(str(n).strip() for n in names):
        raise ValueError(f'Empty or duplicate header: {names}; alias SQL columns explicitly')
    if not records:
        raise ValueError('Empty table or query; check filters and source')
    for i, row in enumerate(records, 1):
        if len(row) != len(names):
            raise ValueError(f'Record {i}: width {len(row)}, expected {len(names)}; inspect delimiter/header')
    meta.update(columns=names, records=len(records))
    return [dict(zip(names, row)) for row in records], meta


def profile(rows):
    result = {}
    for col in rows[0]:
        vals = [r[col] for r in rows]
        numbers = []
        for v in vals:
            try:
                if math.isfinite(float(v)):
                    numbers.append(float(v))
            except (ValueError, TypeError):
                pass
        result[col] = dict(blank=sum(v is None or str(v).strip() == '' for v in vals),
                           distinct=len(set(map(str, vals))), numeric=len(numbers),
                           min=min(numbers, default=None), max=max(numbers, default=None),
                           common=Counter(map(str, vals)).most_common(3))
    return result


def project(rows, mapping, numeric, missing, factors):
    absent = set(mapping.values()) - set(rows[0])
    if absent or not mapping:
        raise ValueError(f'Check field map; missing {sorted(absent)}; available {list(rows[0])}')
    out, issues = [], []
    for i, row in enumerate(rows, 1):
        rec = {'_row': i}
        for key, original in mapping.items():
            raw = row[original]
            val = str(raw).strip()
            reason = None
            if raw is None or val in missing or not val:
                reason = 'missing'
            elif key in numeric:
                try:
                    val = float(val) * factors.get(key, 1)
                    if not math.isfinite(val):
                        reason = 'nonfinite'
                except ValueError:
                    reason = 'not_numeric'
            if reason or str(raw) != str(val) or key in factors:
                issues.append(dict(row=i, field=key, raw=raw, value=None if reason else val,
                                   reason=reason or 'normalize'))
            rec[key] = None if reason else val
        out.append(rec)
    return out, issues


def reconcile(left, right, fields):
    # Use a multiset, not a set or positional zip: multiplicity matters.
    def index(rows):
        ix = defaultdict(list)
        for r in rows:
            ix[tuple(r[k] for k in fields)].append(r['_row'])
        return ix
    a, b = index(left), index(right)
    delta = []
    for key in dict.fromkeys([*a, *b]):
        if len(a[key]) != len(b[key]):
            delta.append(dict(values=key, primary=a[key], mirror=b[key]))
    return dict(fields=list(fields), primary_n=len(left), mirror_n=len(right),
                matched=sum(min(len(a[k]), len(b[k])) for k in a), differences=delta)
