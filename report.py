from collections import Counter
from html import escape
from xml.etree import ElementTree as ET


def fmt(v):
    return 'NA' if v is None else format(v, '.6g')


def pfmt(v):
    if v is None:
        return 'NA'
    if float(v) == 0.0:
        return '<1e-300'
    return fmt(v)


def cell(v):
    text = 'NA' if v is None else str(v)
    return escape(text).replace('|', '&#124;').replace('\n', ' ')


def label(s):
    if s['scope'] == 'all':
        return 'All'
    return 'Group: ' + ('(missing)' if s['group'] is None else str(s['group']))


def _canvas(path, width, height, title, subtitle):
    root = ET.Element('svg', xmlns='http://www.w3.org/2000/svg', width=str(width),
                      height=str(height), viewBox=f'0 0 {width} {height}',
                      style='font:14px sans-serif;fill:#152c38')
    def draw(tag, **attrs):
        return ET.SubElement(root, tag, {k.replace('_', '-'): str(v)
                                         for k, v in attrs.items()})
    draw('rect', width=width, height=height, fill='white')
    draw('text', x=16, y=25, font_weight='bold').text = title
    draw('text', x=16, y=49).text = subtitle
    return root, draw


def chart(path, records):
    """Distribution interval chart: full range, middle 50%, median, mean."""
    low = min(s['min'] for s in records if s['n'])
    high = max(s['max'] for s in records if s['n'])
    if low == high:
        low, high = low - 1, high + 1
    left = max(215, max(len(label(s)) for s in records) * 16 + 95)
    w, h = left + 690, 135 + 44 * len(records)
    def x(v):
        return left + (v - low) / (high - low) * 630
    s = records[0]
    root, draw = _canvas(path, w, h, s['field'] + '  ' + s['unit'],
                         'Range: min to max | Teal: Q1 to Q3 | Tick: median | Red: mean | Not a CI')
    for i in range(6):
        tick = low + (high - low) * i / 5
        draw('line', x1=x(tick), x2=x(tick), y1=85, y2=h - 22, stroke='#dae1e4')
        draw('text', x=x(tick), y=77, text_anchor='middle').text = fmt(tick)
    for i, s in enumerate(records):
        y = 110 + i * 44
        draw('text', x=16, y=y + 5).text = f"{label(s)}  n={s['n']}"
        if not s['n']:
            continue
        draw('line', x1=x(s['min']), x2=x(s['max']), y1=y, y2=y,
             stroke='#415666', stroke_width=2)
        draw('line', x1=x(s['q1']), x2=x(s['q3']), y1=y, y2=y,
             stroke='#41ac99', stroke_width=12)
        draw('line', x1=x(s['median']), x2=x(s['median']), y1=y - 11, y2=y + 11,
             stroke='#142331', stroke_width=3)
        draw('circle', id=s['id'], cx=x(s['mean']), cy=y, r=5,
             stroke='white', fill='#b32b21')
    ET.ElementTree(root).write(path, encoding='utf-8', xml_declaration=True)
    if len(ET.parse(path).findall('.//{*}circle')) != sum(bool(s['n']) for s in records):
        raise ValueError('SVG coverage mismatch')


def scatter_chart(path, rows, x_field, y_field, group=None, trend=False):
    data = [r for r in rows if r[x_field] is not None and r[y_field] is not None]
    if not data:
        raise ValueError('Scatter chart has no complete pairs')
    xs, ys = [r[x_field] for r in data], [r[y_field] for r in data]
    xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
    if xmin == xmax:
        xmin, xmax = xmin - 1, xmax + 1
    if ymin == ymax:
        ymin, ymax = ymin - 1, ymax + 1
    w, h, left, right, top, bottom = 780, 490, 78, 170 if group else 30, 65, 62
    root, draw = _canvas(path, w, h, f'{y_field} vs {x_field}',
                         f'n={len(data)} complete pairs' + (' | OLS trend shown' if trend else ''))
    def sx(v):
        return left + (v - xmin) / (xmax - xmin) * (w - left - right)
    def sy(v):
        return top + (ymax - v) / (ymax - ymin) * (h - top - bottom)
    for i in range(6):
        tx = xmin + (xmax - xmin) * i / 5
        ty = ymin + (ymax - ymin) * i / 5
        draw('line', x1=sx(tx), x2=sx(tx), y1=top, y2=h - bottom, stroke='#e1e6e9')
        draw('line', x1=left, x2=w - right, y1=sy(ty), y2=sy(ty), stroke='#e1e6e9')
        draw('text', x=sx(tx), y=h - bottom + 22, text_anchor='middle').text = fmt(tx)
        draw('text', x=left - 9, y=sy(ty) + 5, text_anchor='end').text = fmt(ty)
    draw('line', x1=left, x2=w - right, y1=h - bottom, y2=h - bottom, stroke='#334958')
    draw('line', x1=left, x2=left, y1=top, y2=h - bottom, stroke='#334958')
    draw('text', x=left + (w - left - right) / 2, y=h - 17, text_anchor='middle').text = x_field
    draw('text', x=16, y=top + (h - top - bottom) / 2, transform=f'rotate(-90 16 {top + (h - top - bottom) / 2})', text_anchor='middle').text = y_field
    palette = ['#1f78b4', '#33a02c', '#e31a1c', '#ff7f00', '#6a3d9a', '#b15928', '#a6cee3', '#b2df8a']
    groups = sorted({('(missing)' if r[group] is None else str(r[group])) for r in data}) if group else []
    colors = {g: palette[i % len(palette)] for i, g in enumerate(groups)}
    for r in data:
        color = colors['(missing)' if r[group] is None else str(r[group])] if group else '#1f78b4'
        draw('circle', cx=sx(r[x_field]), cy=sy(r[y_field]), r=4,
             fill=color, fill_opacity='0.75', stroke='none')
    if group:
        for i, g in enumerate(groups):
            yy = top + 8 + i * 22
            draw('rect', x=w - right + 16, y=yy, width=11, height=11, fill=colors[g])
            draw('text', x=w - right + 32, y=yy + 11).text = g[:16]
    if trend:
        from inference import run_ols
        try:
            model = run_ols([{**r, '_row': i} for i, r in enumerate(data)],
                            {'y': y_field, 'predictors': [x_field]}, [x_field, y_field])
            b0, b1 = model['coefficients'][0]['estimate'], model['coefficients'][1]['estimate']
            draw('line', x1=sx(xmin), y1=sy(b0 + b1 * xmin),
                 x2=sx(xmax), y2=sy(b0 + b1 * xmax), stroke='#b32b21', stroke_width=2)
            draw('text', x=w - right - 6, y=top + 15, text_anchor='end',
                 fill='#b32b21').text = f'y = {fmt(b0)} + {fmt(b1)} x; R2={fmt(model["r_squared"])}'
        except (ValueError, KeyError):
            draw('text', x=w - right - 6, y=top + 15, text_anchor='end',
                 fill='#b32b21').text = 'Trend unavailable (collinear or too few rows)'
    ET.ElementTree(root).write(path, encoding='utf-8', xml_declaration=True)


def bar_chart(path, summary):
    levels = summary['levels']
    w, h = 800, max(150, 110 + 32 * len(levels))
    root, draw = _canvas(path, w, h, 'Frequency: ' + summary['field'],
                         f'n={summary["n"]} | distinct={summary["distinct"]} | missing level shown as (missing)')
    left, right, top, bottom = 190, 25, 68, 35
    highest = max([v['count'] for v in levels] or [1])
    for i, level in enumerate(levels):
        y = top + i * 32
        width = (w - left - right) * level['count'] / highest if highest else 0
        draw('text', x=left - 8, y=y + 17, text_anchor='end').text = level['value'][:22]
        draw('rect', x=left, y=y + 4, width=width, height=21, fill='#41ac99')
        draw('text', x=left + width + 5, y=y + 19).text = str(level['count'])
    draw('line', x1=left, x2=left, y1=top - 5, y2=h - bottom, stroke='#334958')
    ET.ElementTree(root).write(path, encoding='utf-8', xml_declaration=True)


def _correlations_for_report(correlations, cfg):
    rows = list(correlations or [])
    requested = cfg.get('report_correlations')
    if isinstance(requested, list):
        wanted = {tuple(x) for x in requested if isinstance(x, list) and len(x) == 2}
        return [p for p in rows if (p['x'], p['y']) in wanted or (p['y'], p['x']) in wanted], ''
    if requested == 'all':
        return rows, ''
    if len(rows) <= 15:
        return rows, ''
    ranked = sorted(rows, key=lambda p: abs(p['pearson_r'] or 0), reverse=True)[:10]
    return ranked, '仅展示 |r| 最大的 10 对；完整相关矩阵见 correlations.json。'


def render(out, cfg, info, summaries, warnings, categorical=None,
           tests=None, models=None, correlations=None, rows=None, case_id=None):
    categorical = categorical or []
    tests = tests or []
    models = models or []
    correlations = correlations or []
    rows = rows or []
    case_id = case_id or cfg.get('case_id', 'case')
    reasons = Counter(k for d in info['excluded'].values() for k in d)
    text = [f'# {case_id} · 数据分析报告', '',
            f"状态：**{cfg.get('_status', 'computed')}**。输入 {info['n_input']} 行，"
            f"必填检查后 {info['n_eligible']} 行，分析表 {info['n_clean']} 行。",
            '数值按列排除缺失；SD 为样本标准差；NA 表示不可估；四分位数为线性插值。',
            '图中细线为全距，青色为中间 50%，竖线为中位数，红点为均值；它们不表示推断精度。',
            '编号对应 stats.json / tests.json / models.json，可通过原始行号回查。',
            '未证明独立性、随机化或因果关系；需结合实验设计核实缺失机制、批次和重复测量。', '']
    if reasons:
        text.append('排除记录：' + '，'.join(f'{k}={v}' for k, v in sorted(reasons.items())) + '。')
    text.append(f"重复检查：映射字段重复组 {len(info.get('duplicates_all', []))} 个；"
                f"仅保留首条后的敏感性 n={info.get('n_first_only', 'NA')}。")
    if warnings:
        text += ['', '## 警告与不确定性', '']
        text += ['- ' + w for w in warnings]
    for i, col in enumerate(cfg['numeric'], 1):
        ss = [s for s in summaries if s['field'] == col]
        if not ss:
            continue
        text += ['', '## ' + escape(col) + ' ' + escape(ss[0]['unit']), '',
                 '|ID|组|n|缺失|均值|SD|min|Q1|中位|Q3|max|偏度|异常数|',
                 '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
        for s in ss:
            data = [s['id'], cell(label(s))]
            data += [fmt(s[k]) for k in ('n', 'missing', 'mean', 'sd', 'min', 'q1',
                                         'median', 'q3', 'max', 'skewness')]
            text.append('|' + '|'.join(data + [str(len(s['flagged_rows']))]) + '|')
        if ss[0]['n']:
            filename = f'distribution_{i}.svg'
            chart(out / filename, ss)
            text += ['', f'![{escape(col)}]({filename})']
    if categorical:
        text += ['', '## 分类频数', '']
        for summary in categorical:
            text += [f"### {escape(summary['field'])} (n={summary['n']}, distinct={summary['distinct']})", '',
                     '|值|频数|行号|', '|---|---:|---|']
            listed = summary['levels'][:30]
            for level in listed:
                row_text = ','.join(str(x) for x in level['rows'][:20])
                if len(level['rows']) > 20:
                    row_text += ',…'
                text.append(f"|{cell(level['value'])}|{level['count']}|{row_text}|")
            if len(summary['levels']) > 30:
                text.append(f'仅列出前 30 类；全部 {summary["distinct"]} 类见 categorical.json。')
            text += ['']
    if correlations:
        selected, note = _correlations_for_report(correlations, cfg)
        if selected:
            text += ['', '## 相关', '']
            if note:
                text.append(note)
            text += ['|x|y|n|Pearson r|p|95% CI|Spearman r|p|',
                     '|---|---|---:|---:|---:|---|---:|---:|']
            for p in selected:
                text.append('|' + '|'.join([cell(p['x']), cell(p['y']), str(p['n']),
                                             fmt(p['pearson_r']), pfmt(p['pearson_p']),
                                             cell(p['pearson_ci95']), fmt(p['spearman_r']),
                                             pfmt(p['spearman_p'])]) + '|')
    if tests:
        text += ['', '## 组间检验', '',
                 '|ID|字段|分组|方法|统计量|df|p|效应量|效应值|',
                 '|---|---|---|---|---:|---|---:|---|---:|']
        for t in tests:
            stat = t.get('t_statistic', t.get('f_statistic', t.get('h_statistic')))
            df_value = t.get('df')
            if df_value is None and t.get('df1') is not None and t.get('df2') is not None:
                df_value = f"{fmt(t['df1'])} , {fmt(t['df2'])}"
            else:
                df_value = fmt(df_value if df_value is not None else t.get('df2'))
            text.append('|' + '|'.join([t['id'], cell(t['field']), cell(t['by']),
                                         cell(t['method']), fmt(stat), cell(df_value),
                                         pfmt(t.get('p_value')), cell(t.get('effect_size')),
                                         fmt(t.get('effect_value'))]) + '|')
            extra = []
            if t.get('mean_difference') is not None:
                extra.append(f"均值差 {fmt(t['mean_difference'])}，95% CI {cell(t.get('mean_difference_ci95'))}")
            if t.get('method_selection'):
                extra.append('选择依据：' + t['method_selection'])
            if extra:
                text.append('> ' + t['id'] + '：' + '；'.join(extra) + '。')
    if models:
        text += ['', '## 回归', '']
        for m in models:
            text += [f"### {m['id']}：{escape(m['outcome'])} ~ " +
                     escape(' + '.join(m['predictors'] + m.get('categorical', []))), '',
                     f"完整行 n={m['n_complete']}；排除 {m['n_excluded']} 行；"
                     f"R²={fmt(m['r_squared'])}；调整 R²={fmt(m['adjusted_r_squared'])}；"
                     f"RMSE={fmt(m['rmse'])}；F({m['df_model']},{m['df_residual']})="
                     f"{fmt(m['f_statistic'])}，p={pfmt(m['f_p_value'])}。",
                     '', '|项|估计|SE|t|p|95% CI|', '|---|---:|---:|---:|---:|---|']
            for c in m['coefficients']:
                text.append('|' + '|'.join([cell(c['term']), fmt(c['estimate']),
                                             fmt(c['std_error']), fmt(c['t_statistic']),
                                             pfmt(c['p_value']), cell(c['ci95'])]) + '|')
            text += ['', '> ' + m['note']]
    for i, spec in enumerate(cfg.get('charts', []), 1):
        kind = spec.get('kind')
        if kind == 'scatter':
            filename = f'scatter_{i}.svg'
            scatter_chart(out / filename, rows, spec['x'], spec['y'],
                          spec.get('group'), bool(spec.get('trend', False)))
            text += ['', f'![scatter {escape(spec["x"])} {escape(spec["y"])}]({filename})']
        elif kind == 'bar':
            field = spec['field']
            summary = next((s for s in categorical if s['field'] == field), None)
            if summary is None:
                text += ['', f'> 柱状图跳过：{escape(field)} 未在 categorical 中定义。']
                continue
            filename = f'bar_{i}.svg'
            bar_chart(out / filename, summary)
            text += ['', f'![bar {escape(field)}]({filename})']
        elif kind not in {'distribution', None}:
            # box/line/ecdf/heatmap/qq/hist 等发表级图型由 viz.py 统一渲染并记入
            # figure_manifest.json / figures_report.md；此处不重复绘制，跳过即可。
            continue
    text += ['', '## 复现与核对', '',
             '在输出目录运行 `python run.py verify .` 可重新核对清洗表、统计、检验、模型、图表与报告哈希。',
             '`raw.json` 保存导入行，`changes.json` 保存字段规范化和缺失记录，`quality.json` 保存筛选与重复敏感性。',
             '若本报告缺少正式任务要求的字段，应在不改变数值的前提下按契约扩展 result.json 与报告。']
    (out / 'report.md').write_text('\n'.join(text) + '\n', encoding='utf-8')
